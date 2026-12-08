"""Which presets a SoundFont has, and which instrument each is.

A SoundFont is a list of presets, each a (bank, program, name). The sampler
plays one preset on one channel; the navigator lists them. This module reads
that list from the file.

It owns "is this preset a drum kit" (`is_drum_kit`), which the router asks
to decide the swell, and "which instrument is it" (`instrument_for`): the one
answer the sampler's catalog, its favourites sections and the Set instrument
menu all use. Only the `phdr` (preset header) chunk is read; the sample
data, which is most of the file, is seeked over. SF3 uses the same layout.
"""

from __future__ import annotations

import struct
import threading
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from patch_browser.patch_metadata import INSTRUMENT_DISPLAY_ORDER, classify_patch_instruments

DRUM_BANK = 128

_PHDR_RECORD = 38  # SoundFont 2 `sfPresetHeader`
_MAX_CHUNK_WALK = 64


@dataclass(frozen=True)
class Preset:
    bank: int
    program: int
    name: str

    @property
    def key(self) -> tuple[int, int]:
        return (self.bank, self.program)


def is_drum_kit(bank: int) -> bool:
    return bank == DRUM_BANK


# --- reading -------------------------------------------------------------------

#: Header cache. The catalog's scan thread and the UI thread both read it, so
#: every access holds `_cache_lock`; it holds more fonts than a scan lists
#: (`engine_slots.MAX_LISTED`), so a full scan does not thrash it.
_CACHE_MAX = 512
_cache: dict[tuple[str, int, int], tuple[Preset, ...] | None] = {}
_cache_lock = threading.Lock()


def read_presets(path: Path) -> tuple[Preset, ...] | None:
    """Every real preset in the file in (bank, program) order; None when the
    file is not a SoundFont. Cached on (path, mtime, size): callers may ask
    every frame."""
    try:
        st = Path(path).stat()
    except OSError:
        return None
    key = (str(path), st.st_mtime_ns, st.st_size)
    with _cache_lock:
        if key in _cache:
            return _cache[key]
    found = _parse(Path(path))  # off the lock: it reads the file
    value = None if found is None else tuple(sorted(found, key=lambda p: p.key))
    with _cache_lock:
        if len(_cache) >= _CACHE_MAX:
            _cache.clear()
        _cache[key] = value
    return value


def _parse(path: Path) -> list[Preset] | None:
    try:
        with open(path, "rb") as f:
            head = f.read(12)
            if len(head) < 12 or head[:4] != b"RIFF" or head[8:12] != b"sfbk":
                return None
            for _ in range(_MAX_CHUNK_WALK):
                chunk = f.read(8)
                if len(chunk) < 8:
                    return None
                tag, size = struct.unpack("<4sI", chunk)
                if tag == b"LIST":
                    kind = f.read(4)
                    if kind == b"pdta":
                        return _read_phdr(f, size - 4)
                    f.seek(size - 4, 1)
                else:
                    f.seek(size + (size & 1), 1)
    except (OSError, struct.error):
        return None
    return None


def _read_phdr(f, remaining: int) -> list[Preset] | None:
    while remaining >= 8:
        chunk = f.read(8)
        if len(chunk) < 8:
            return None
        tag, size = struct.unpack("<4sI", chunk)
        remaining -= 8 + size + (size & 1)
        if tag == b"phdr":
            data = f.read(size)
            # The last record is the terminal "EOP" entry, not a preset.
            count = len(data) // _PHDR_RECORD - 1
            presets = []
            for i in range(max(0, count)):
                base = i * _PHDR_RECORD
                name = data[base:base + 20].split(b"\0", 1)[0].decode("latin-1").strip()
                program, bank = struct.unpack_from("<HH", data, base + 20)
                presets.append(Preset(bank, program, name or f"Preset {bank}:{program}"))
            return presets
        f.seek(size + (size & 1), 1)
    return None


# --- breath presets --------------------------------------------------------------
#
# A preset is a breath preset when any modulator in its zones takes CC 2 as its
# source (or amount source) and drives the level or the filter. Such a preset is
# silent or muffled until CC 2 moves, and the engine's CC 2 powers on at 0. The
# UI decides this and tells the router (the voice file); the router never parses
# a font. Pressure becomes CC 2 for these presets only.

BREATH_CC = 2
#: SoundFont generators: initialAttenuation, initialFilterFc.
BREATH_DESTINATIONS = (48, 8)

_CC_FLAG = 0x0080          # SoundFont 2.04 section 8.2.1: bit 7 of a source operator
_SOURCE_INDEX = 0x007F
_GEN_INSTRUMENT = 41
_PBAG_RECORD = 4          # genNdx, modNdx (ibag is the same)
_MOD_RECORD = 10          # src, dest, amount, amount src, transform
_GEN_RECORD = 4           # operator, amount
_INST_RECORD = 22         # name, first zone
_PDTA_CHUNKS = (b"phdr", b"pbag", b"pmod", b"pgen", b"inst", b"ibag", b"imod", b"igen")


@dataclass(frozen=True)
class _Scan:
    breath: frozenset
    other: dict  # (bank, program) -> frozenset of non-breath destinations CC 2 drives


_scan_cache: dict[tuple[str, int, int], _Scan | None] = {}
_scan_lock = threading.Lock()


def _scan(path: Path) -> _Scan | None:
    try:
        st = Path(path).stat()
    except OSError:
        return None
    key = (str(path), st.st_mtime_ns, st.st_size)
    with _scan_lock:
        if key in _scan_cache:
            return _scan_cache[key]
    value = _scan_file(Path(path))  # off the lock: it reads the file
    with _scan_lock:
        if len(_scan_cache) >= _CACHE_MAX:
            _scan_cache.clear()
        _scan_cache[key] = value
    return value


def read_breath_presets(path: Path) -> frozenset[tuple[int, int]] | None:
    """(bank, program) of every breath preset; None when the file is not a
    SoundFont. Cached on (path, mtime, size)."""
    found = _scan(path)
    return None if found is None else found.breath


def read_cc2_other_destinations(path: Path) -> dict[tuple[int, int], frozenset[int]] | None:
    """Presets with CC 2 routed to a destination outside BREATH_DESTINATIONS
    (pitch, pan, LFO depth). They are not breath presets: this lists them so the
    stale CC 2 a preset change leaves behind is known, not assumed harmless."""
    found = _scan(path)
    return None if found is None else dict(found.other)


def is_breath_preset(path: Path, bank: int, program: int) -> bool:
    """False for an unreadable font: a preset is never treated as breath on a guess."""
    breath = read_breath_presets(path)
    return breath is not None and (bank, program) in breath


def _scan_file(path: Path) -> _Scan | None:
    try:
        with open(path, "rb") as f:
            head = f.read(12)
            if len(head) < 12 or head[:4] != b"RIFF" or head[8:12] != b"sfbk":
                return None
            for _ in range(_MAX_CHUNK_WALK):
                chunk = f.read(8)
                if len(chunk) < 8:
                    return None
                tag, size = struct.unpack("<4sI", chunk)
                if tag == b"LIST":
                    kind = f.read(4)
                    if kind == b"pdta":
                        return _scan_pdta(_read_pdta_chunks(f, size - 4))
                    f.seek(size - 4, 1)
                else:
                    f.seek(size + (size & 1), 1)
    except (OSError, struct.error, IndexError, ValueError):
        return None
    return None


def _read_pdta_chunks(f, remaining: int) -> dict[bytes, bytes]:
    chunks: dict[bytes, bytes] = {}
    while remaining >= 8:
        chunk = f.read(8)
        if len(chunk) < 8:
            raise ValueError("truncated pdta")
        tag, size = struct.unpack("<4sI", chunk)
        remaining -= 8 + size + (size & 1)
        if tag in _PDTA_CHUNKS:
            data = f.read(size)
            if len(data) < size:
                raise ValueError("truncated pdta")
            chunks[tag] = data
            if size & 1:
                f.seek(1, 1)
        else:
            f.seek(size + (size & 1), 1)
    if b"phdr" not in chunks:
        raise ValueError("no preset headers")
    return chunks


def _cc2_destinations(mods: bytes, first: int, end: int) -> set[int]:
    """The destinations of the modulators in records [first, end) that read CC 2
    (as source or as amount source)."""
    found = set()
    for i in range(first, end):
        src, dest, _amount, amt_src, _transform = struct.unpack_from("<HHhHH", mods, i * _MOD_RECORD)
        for operator in (src, amt_src):
            if operator & _CC_FLAG and operator & _SOURCE_INDEX == BREATH_CC:
                found.add(dest)
    return found


def _scan_pdta(c: dict[bytes, bytes]) -> _Scan:
    if any(tag not in c for tag in _PDTA_CHUNKS):
        return _Scan(frozenset(), {})  # headers only (a hand-made list): no zones, no modulators
    n_phdr = len(c[b"phdr"]) // _PHDR_RECORD
    n_inst = len(c[b"inst"]) // _INST_RECORD
    pbag, ibag, pgen = c[b"pbag"], c[b"ibag"], c[b"pgen"]

    def zone_ranges(bags: bytes, first: int, end: int):
        for z in range(first, end):
            mod_first, = struct.unpack_from("<H", bags, z * _PBAG_RECORD + 2)
            mod_end, = struct.unpack_from("<H", bags, (z + 1) * _PBAG_RECORD + 2)
            yield z, mod_first, mod_end

    def instrument_dests(index: int, memo: dict[int, set[int]]) -> set[int]:
        if index not in memo:
            first, = struct.unpack_from("<H", c[b"inst"], index * _INST_RECORD + 20)
            end, = struct.unpack_from("<H", c[b"inst"], (index + 1) * _INST_RECORD + 20)
            dests: set[int] = set()
            for _z, mod_first, mod_end in zone_ranges(ibag, first, end):
                dests |= _cc2_destinations(c[b"imod"], mod_first, mod_end)
            memo[index] = dests
        return memo[index]

    breath: set[tuple[int, int]] = set()
    other: dict[tuple[int, int], set[int]] = {}
    memo: dict[int, set[int]] = {}
    for i in range(n_phdr - 1):  # the last record is the terminal EOP
        program, bank, first = struct.unpack_from("<HHH", c[b"phdr"], i * _PHDR_RECORD + 20)
        end, = struct.unpack_from("<H", c[b"phdr"], (i + 1) * _PHDR_RECORD + 24)
        dests: set[int] = set()
        for z, mod_first, mod_end in zone_ranges(pbag, first, end):
            dests |= _cc2_destinations(c[b"pmod"], mod_first, mod_end)
            gen_first, = struct.unpack_from("<H", pbag, z * _PBAG_RECORD)
            gen_end, = struct.unpack_from("<H", pbag, (z + 1) * _PBAG_RECORD)
            for g in range(gen_first, gen_end):
                operator, amount = struct.unpack_from("<HH", pgen, g * _GEN_RECORD)
                if operator == _GEN_INSTRUMENT and amount < n_inst - 1:
                    dests |= instrument_dests(amount, memo)
        key = (bank, program)
        if dests & set(BREATH_DESTINATIONS):
            breath.add(key)
        elsewhere = dests - set(BREATH_DESTINATIONS)
        if elsewhere:
            other.setdefault(key, set()).update(elsewhere)
    return _Scan(frozenset(breath), {k: frozenset(v) for k, v in other.items()})


def default_preset(presets: tuple[Preset, ...] | None) -> Preset | None:
    """What plays when nothing was chosen: the font's first preset."""
    return presets[0] if presets else None


def find_preset(presets: tuple[Preset, ...] | None, bank: int | None, program: int | None) -> Preset | None:
    for preset in presets or ():
        if preset.key == (bank, program):
            return preset
    return None


# --- instrument ----------------------------------------------------------------

#: A font with this many distinct bank-0 programs follows General MIDI's layout,
#: so a program number means what the standard says. Fewer (a piano-only font,
#: a hand-made kit) leave the numbers arbitrary.
GM_SHAPED_MIN_PROGRAMS = 64

#: GM family (program // 8) -> the instrument names of
#: `patch_metadata` (the vocabulary Surge patches are filed under).
_FAMILY_INSTRUMENT = (
    "piano", "percussion", "organ", "pluck", "bass", "strings", "strings", "brass",
    "woodwind", "woodwind", "lead", "pad", "fx", "pluck", "percussion", "fx",
)
#: Programs whose family says otherwise: the electric pianos, harpsichord and
#: clavinet are keys; the harp plucks and the timpani is a drum.
_PROGRAM_INSTRUMENT = {4: "keys", 5: "keys", 6: "keys", 7: "keys", 46: "pluck", 47: "percussion"}

assert all(name in INSTRUMENT_DISPLAY_ORDER for name in _FAMILY_INSTRUMENT)
assert all(name in INSTRUMENT_DISPLAY_ORDER for name in _PROGRAM_INSTRUMENT.values())


@lru_cache(maxsize=8)
def is_gm_shaped(presets: tuple[Preset, ...]) -> bool:
    return len({p.program for p in presets if p.bank == 0}) >= GM_SHAPED_MIN_PROGRAMS


def instrument_for(preset: Preset, font_presets: tuple[Preset, ...]) -> str:
    """The instrument a preset is filed under, from the font's own list.

    Bank 128 is a drum kit in any font, filed under "kits" so full kits sit
    apart from the single percussion sounds. In a General MIDI-shaped font the
    program number decides. Any other font falls back to the name heuristic
    Surge patches use (`classify_patch_instruments`), because its numbers carry
    no meaning."""
    if is_drum_kit(preset.bank):
        return "kits"
    if is_gm_shaped(tuple(font_presets)):
        program = preset.program % 128
        return _PROGRAM_INSTRUMENT.get(program) or _FAMILY_INSTRUMENT[program // 8]
    return classify_patch_instruments({"name": preset.name})[0]
