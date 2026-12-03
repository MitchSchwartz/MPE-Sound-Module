"""Which presets a SoundFont has and how they are grouped: the one decision.

A SoundFont is a list of presets, each a (bank, program, name). The sampler
plays one preset on one channel; the touch picker lists them. This module
reads that list from the file and decides the picker's grouping:

    a small font             presets flat, in bank/program order
    a General MIDI-style one  by GM family (program // 8), a variation bank's
                              preset inside its own family, and every bank-128
                              preset under "Drum kits"

It also owns "is this preset a drum kit" (`is_drum_kit`), which the router asks
to decide the swell, and "which instrument is it" (`instrument_for`): the one
answer the sampler's catalog, its favourites sections and the Set instrument
menu all use. Only the `phdr` (preset header) chunk is read; the sample
data, which is most of the file, is seeked over. SF3 uses the same layout.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from patch_browser.patch_metadata import INSTRUMENT_DISPLAY_ORDER, classify_patch_instruments

DRUM_BANK = 128
DRUM_GROUP = "Drum kits"
#: A font with this many presets or fewer is listed flat.
SMALL_FONT_MAX = 16
#: General MIDI's sixteen instrument families, eight programs each.
GM_FAMILIES = (
    "Piano", "Chromatic Perc", "Organ", "Guitar", "Bass", "Strings", "Ensemble", "Brass",
    "Reed", "Pipe", "Synth Lead", "Synth Pad", "Synth FX", "Ethnic", "Percussive", "SFX",
)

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


@dataclass(frozen=True)
class Group:
    """One picker section. `name` is None for the flat list of a small font."""

    name: str | None
    presets: tuple[Preset, ...]


def is_drum_kit(bank: int) -> bool:
    return bank == DRUM_BANK


# --- reading -------------------------------------------------------------------

_cache: dict[tuple[str, int, int], tuple[Preset, ...] | None] = {}


def read_presets(path: Path) -> tuple[Preset, ...] | None:
    """Every real preset in the file in (bank, program) order; None when the
    file is not a SoundFont. Cached on (path, mtime, size): callers may ask
    every frame."""
    try:
        st = Path(path).stat()
    except OSError:
        return None
    key = (str(path), st.st_mtime_ns, st.st_size)
    if key not in _cache:
        if len(_cache) > 32:
            _cache.clear()
        found = _parse(Path(path))
        _cache[key] = None if found is None else tuple(sorted(found, key=lambda p: p.key))
    return _cache[key]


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


# --- grouping ------------------------------------------------------------------

def group_presets(presets: tuple[Preset, ...]) -> tuple[Group, ...]:
    if len(presets) <= SMALL_FONT_MAX:
        return (Group(None, tuple(presets)),)
    families: dict[str, list[Preset]] = {}
    drums: list[Preset] = []
    for preset in presets:
        if is_drum_kit(preset.bank):
            drums.append(preset)
        else:
            families.setdefault(GM_FAMILIES[min(preset.program // 8, 15)], []).append(preset)
    groups = [
        Group(name, tuple(sorted(families[name], key=lambda p: (p.program, p.bank))))
        for name in GM_FAMILIES
        if name in families
    ]
    if drums:
        groups.append(Group(DRUM_GROUP, tuple(drums)))
    return tuple(groups)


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

#: GM family (program // 8) -> the instrument vocabulary of
#: `patch_metadata.INSTRUMENT_VOCAB`, the one Surge patches are filed under.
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

    Bank 128 is a drum kit in any font. In a General MIDI-shaped font the
    program number decides. Any other font falls back to the name heuristic
    Surge patches use (`classify_patch_instruments`), because its numbers carry
    no meaning."""
    if is_drum_kit(preset.bank):
        return "percussion"
    if is_gm_shaped(tuple(font_presets)):
        program = preset.program % 128
        return _PROGRAM_INSTRUMENT.get(program) or _FAMILY_INSTRUMENT[program // 8]
    return classify_patch_instruments({"name": preset.name})[0]
