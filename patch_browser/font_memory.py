"""How much memory a SoundFont takes once the engine has loaded it, and whether a
font fits.

FluidSynth holds every loaded font's samples decoded, as 16-bit frames:

  sf2   the samples are stored as they are held, so the file size is the
        estimate (measured on the device: within a few percent; +5% for the
        presets and the engine's own tables)
  sf3   the samples are stored as Ogg Vorbis and decoded on load, about 6x the
        file. The estimate is the decoded frames x 2 bytes, the frames read from
        the last Ogg page of each sample (its granule position); a file that
        cannot be parsed is estimated as 6 x its size

The budget is what the engine could hold after a restart: MemAvailable, plus
what the fonts it holds now use (a restart frees them), less a reserve for
everything else. A font is refused when it does not fit beside the font the
other Sampler slot keeps (`OVER_MEMORY`), or does not fit at all (`TOO_LARGE`).

One file is one font, however it is spelled: the library reaches fonts through
linked roots and the ready marker may list a font under another path, so fonts
are compared and counted once by `engine_slots.font_key` (the resolved path),
as the engine counts them.

Estimates are cached per (path, mtime, size). An sf2 costs a stat; an sf3 is
parsed once on a daemon thread, and counts as unknown (never refused) until it
has been. Nothing here starts a process.
"""

from __future__ import annotations

import struct
import threading
import time
from pathlib import Path

from patch_browser.engine_slots import font_key

MB = 1024 * 1024
#: Left for the OS, the UI, Surge and the looper.
RESERVE_BYTES = 400 * MB
SF2_FACTOR = 1.05
#: What a font that cannot be parsed is assumed to decode to, as a multiple of its size.
SF3_FALLBACK_FACTOR = 6
BYTES_PER_FRAME = 2

OVER_MEMORY = "over memory"
TOO_LARGE = "too large"
#: A scene whose fonts leave less than this under the budget still saves, with a
#: warning that it may not load once memory is tighter (release 3, decision 16).
WARN_MARGIN_BYTES = 300 * MB

MEMINFO = Path("/proc/meminfo")
#: A meminfo read is shared by every row of a list rebuild.
MEMINFO_MAX_AGE_S = 2.0

_SHDR_RECORD = 46
_SAMPLE_TYPE_VORBIS = 0x10
_OGG_PAGE_MAX = 65307
_MAX_CHUNK_WALK = 64

_cache: dict[tuple[str, int, int], int] = {}
_pending: set[tuple[str, int, int]] = set()
_lock = threading.Lock()


# --- the estimate ----------------------------------------------------------------

def _frames_of_last_page(f, start: int, end: int) -> int | None:
    """The decoded length of the Ogg stream in bytes [start, end) of the file:
    the granule position of its last page. None when no page is found."""
    window = 4096
    while True:
        size = min(end - start, window)
        f.seek(end - size)
        data = f.read(size)
        at = data.rfind(b"OggS")
        if at >= 0 and at + 14 <= len(data):
            return struct.unpack_from("<q", data, at + 6)[0]
        if size >= end - start or window >= _OGG_PAGE_MAX:
            return None
        window *= 4


def _sf3_bytes(path: Path) -> int | None:
    """Decoded size of an sf3 from its sample headers, or None if the file does
    not parse. Samples flagged as Vorbis give their stream's frame count; any
    other sample counts as its own frames (start/end are in frames then)."""
    with open(path, "rb") as f:
        head = f.read(12)
        if len(head) < 12 or head[:4] != b"RIFF" or head[8:12] != b"sfbk":
            return None
        smpl_at = shdr = None
        for _ in range(_MAX_CHUNK_WALK):
            chunk = f.read(8)
            if len(chunk) < 8:
                break
            tag, size = struct.unpack("<4sI", chunk)
            if tag != b"LIST":
                f.seek(size + (size & 1), 1)
                continue
            kind = f.read(4)
            body_start, body_len = f.tell(), size - 4
            if kind in (b"sdta", b"pdta"):
                found = _walk_list(f, body_start, body_len)
                if kind == b"sdta":
                    smpl_at = found.get(b"smpl")
                else:
                    shdr = found.get(b"shdr")
            f.seek(body_start + body_len + (body_len & 1))
        if smpl_at is None or shdr is None:
            return None
        f.seek(shdr[0])
        records = f.read(shdr[1])
        count = len(records) // _SHDR_RECORD - 1  # the last record is the terminal "EOS"
        if count < 1:
            return None
        frames = 0
        for i in range(count):
            start, end = struct.unpack_from("<II", records, i * _SHDR_RECORD + 20)
            sample_type = struct.unpack_from("<H", records, i * _SHDR_RECORD + 44)[0]
            if sample_type & _SAMPLE_TYPE_VORBIS:
                if end <= start or smpl_at[0] + end > smpl_at[0] + smpl_at[1]:
                    return None
                got = _frames_of_last_page(f, smpl_at[0] + start, smpl_at[0] + end)
                if got is None or got < 0:
                    return None
                frames += got
            else:
                frames += max(0, end - start)
        return frames * BYTES_PER_FRAME


def _walk_list(f, start: int, length: int) -> dict[bytes, tuple[int, int]]:
    """{chunk id: (data offset, size)} of the chunks inside a LIST."""
    found: dict[bytes, tuple[int, int]] = {}
    pos, stop = start, start + length
    while pos + 8 <= stop:
        f.seek(pos)
        tag, size = struct.unpack("<4sI", f.read(8))
        found[tag] = (pos + 8, size)
        pos += 8 + size + (size & 1)
    return found


def _compute(path: Path, size: int) -> int:
    if path.suffix.lower() != ".sf3":
        return int(size * SF2_FACTOR)
    try:
        parsed = _sf3_bytes(path)
    except (OSError, struct.error):
        parsed = None
    return parsed if parsed is not None else size * SF3_FALLBACK_FACTOR


def estimate_bytes(path: Path, *, wait: bool = True) -> int | None:
    """Memory the engine needs for the font, cached on (path, mtime, size). None
    when the file cannot be stat'ed, or, with `wait=False`, while an sf3 is still
    being parsed in the background."""
    path = Path(path)
    try:
        st = path.stat()
    except OSError:
        return None
    key = (str(path), st.st_mtime_ns, st.st_size)
    with _lock:
        if key in _cache:
            return _cache[key]
    if path.suffix.lower() != ".sf3" or wait:
        value = _compute(path, st.st_size)
        with _lock:
            _cache[key] = value
        return value
    with _lock:
        if key in _pending:
            return None
        _pending.add(key)

    def work() -> None:
        value = _compute(path, st.st_size)
        with _lock:
            _cache[key] = value
            _pending.discard(key)

    threading.Thread(target=work, name="FontMemory", daemon=True).start()
    return None


# --- the budget ------------------------------------------------------------------

def available_bytes(meminfo: Path | str = MEMINFO) -> int | None:
    """MemAvailable, in bytes; None when it cannot be read. `meminfo` is a path,
    or the file's text (a test's)."""
    try:
        text = meminfo if isinstance(meminfo, str) and "\n" in meminfo else Path(meminfo).read_text()
    except OSError:
        return None
    for line in text.splitlines():
        if line.startswith("MemAvailable:"):
            try:
                return int(line.split()[1]) * 1024
            except (IndexError, ValueError):
                return None
    return None


def budget_bytes(available: int, loaded: int) -> int:
    """What the engine can hold after a restart: what is free, plus what its
    current fonts give back, less the reserve."""
    return available + loaded - RESERVE_BYTES


def verdict(font: int, other: int, budget: int) -> str | None:
    """None when the font fits beside the other slot's, else why not. `other` is
    0 when the other slot has no font or the same one (loaded once)."""
    if font > budget:
        return TOO_LARGE
    if font + other > budget:
        return OVER_MEMORY
    return None


def _each_file_once(fonts) -> list[Path]:
    """The fonts with each file once (by `font_key`), in order, each under the
    first spelling given."""
    seen: set[str] = set()
    unique: list[Path] = []
    for font in fonts:
        key = font_key(font)
        if key not in seen:
            seen.add(key)
            unique.append(Path(font))
    return unique


def _need(fonts, held, wait: bool):
    """(the fonts each once, what they need in all, what the held fonts give
    back), or None when any estimate is unknown (an sf3 still being parsed, or a
    file that cannot be stat'ed): unknown is never refused, as the guard's rule."""
    unique = _each_file_once(fonts)
    held_paths = _each_file_once(held)
    sizes: dict[Path, int] = {}
    for font in unique:
        size = estimate_bytes(font, wait=wait)
        if size is None:
            return None
        sizes[font] = size
    held_bytes = sum(estimate_bytes(p, wait=wait) or 0 for p in held_paths)
    return unique, sizes, held_bytes, held_paths


def fit(fonts, *, free: int | None, held=(), wait: bool = False) -> tuple[str | None, Path | None]:
    """Whether a set of fonts (a scene's two Sampler slots) fits, judged together.

    `free` is MemAvailable, `held` the fonts the engine holds now (a restart or
    a swap gives their memory back). The budget is `budget_bytes(free, held)`;
    the fonts' estimates are summed, each file once. Returns (reason, font):
    reason is `verdict`'s for font, the largest font not loaded yet, the one a
    refusal names (`TOO_LARGE` when it alone does not fit, `OVER_MEMORY` when
    the set does not). (None, None) when the set fits, when every font is
    already loaded (it plays now), or when anything is unknown.

    Unlike `MemoryGuard.hold_reason`, a loaded font does not end the check: one
    font loaded and the other not is still judged as a pair."""
    if free is None:
        return None, None
    need = _need(fonts, held, wait)
    if need is None:
        return None, None
    unique, sizes, held_bytes, held_paths = need
    held_keys = {font_key(p) for p in held_paths}
    arriving = [font for font in unique if font_key(font) not in held_keys]
    if not arriving:
        return None, None
    # The refusal names the largest font not loaded yet, and its reason is
    # that font's own: `TOO_LARGE` only when it alone breaks the budget. A big
    # font that stays loaded beside a small arriving one makes the set over
    # memory, never the small one too large.
    named = max(arriving, key=lambda f: sizes[f])
    total = sum(sizes.values())
    reason = verdict(sizes[named], total - sizes[named], budget_bytes(free, held_bytes))
    if reason is None:
        return None, None
    return reason, named


def margin(fonts, *, free: int | None, held=(), wait: bool = False) -> int | None:
    """What a set of fonts leaves under the budget, in bytes (negative when it
    does not fit); None when anything is unknown, or there are no fonts. The
    save warning is a margin under `WARN_MARGIN_BYTES`."""
    if free is None:
        return None
    need = _need(fonts, held, wait)
    if need is None or not need[0]:
        return None
    _unique, sizes, held_bytes, _held = need
    return budget_bytes(free, held_bytes) - sum(sizes.values())


def close_to_limit(headroom: int | None) -> bool:
    """The save warning: known, and under `WARN_MARGIN_BYTES`."""
    return headroom is not None and headroom < WARN_MARGIN_BYTES


class MemoryGuard:
    """Answers "may this font be loaded into a slot" from the current memory.
    Meminfo and the ready marker are re-read at most every `MEMINFO_MAX_AGE_S`,
    so a list rebuild with hundreds of rows reads each once."""

    def __init__(self, *, available=available_bytes, loaded_fonts=None, clock=time.monotonic) -> None:
        self._available = available
        #: () -> the paths the engine holds now (the ready marker's fonts).
        self._loaded_fonts = loaded_fonts or (lambda: ())
        self._clock = clock
        self._read_at = -1e9
        self._free: int | None = None
        self._loaded: list[Path] = []
        self._loaded_keys: set[str] = set()
        #: `font_key` by spelling, for this refresh: hold_reason runs for every
        #: patch row and a realpath is several lstats. Cleared with the rest of
        #: the state, so a link that moved is seen within MEMINFO_MAX_AGE_S.
        self._keys: dict[str, str] = {}

    def _state(self) -> tuple[int | None, list[Path]]:
        """Free memory and the fonts the engine holds, read together at most
        every `MEMINFO_MAX_AGE_S`."""
        now = self._clock()
        if now - self._read_at >= MEMINFO_MAX_AGE_S:
            self._read_at = now
            self._keys = {}
            self._free = self._available()
            self._loaded = _each_file_once(self._loaded_fonts())
            self._loaded_keys = {self._key(p) for p in self._loaded}
        return self._free, self._loaded

    def _key(self, path: str | Path) -> str:
        spelling = str(path)
        key = self._keys.get(spelling)
        if key is None:
            key = self._keys[spelling] = font_key(path)
        return key

    def hold_reason(self, font: Path, other: Path | None) -> str | None:
        """Why `font` cannot go into a slot whose neighbour keeps `other`
        (None for no font); None when it fits, or when it is already loaded
        (a pick is then instant and needs no memory), or when nothing is known."""
        free, loaded = self._state()
        key = self._key(font)
        if key in self._loaded_keys:
            return None
        wanted = estimate_bytes(font, wait=False)
        if free is None or wanted is None:
            return None
        held = sum(estimate_bytes(p, wait=False) or 0 for p in loaded)
        beside = 0
        if other is not None and self._key(other) != key:
            beside = estimate_bytes(other, wait=False) or 0
        return verdict(wanted, beside, budget_bytes(free, held))
