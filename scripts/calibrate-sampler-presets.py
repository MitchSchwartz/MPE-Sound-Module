#!/usr/bin/env python3
"""
Offline loudness calibration of SoundFont presets for the Sampler.

Renders a fixed gesture per preset through libfluidsynth (ctypes; no audio
device, no JACK), measures integrated LUFS and true peak with the same ffmpeg
`loudnorm` meter Surge's calibration uses, and writes one gain offset per
preset to a JSON file the runtime reads. The gain comes from Surge's own
`compute_gain_db_dual_anchor` against Surge's own targets, imported, never
copied.

Run it on a dev machine, never on the appliance:

    calibrate-sampler-presets.py --root-label system=/usr/share/sounds/sf2 \\
        --root-label library=PATH/assets/soundfonts \\
        --out PATH/assets/soundfonts/sampler-calibration.json --sample-rate 48000

The render window is Surge's anchor capture (2.5 s, note at 0.40 s), read from
Surge's script, so the two tools' readings are comparable. A preset with no zone
at an anchor's velocity is measured at the first velocity that sounds; the row
records the velocity used per anchor.

`--root-label LABEL=DIR` names the directories the catalog scans, with the
label its preset keys carry (`sf:<label>/<font relpath>@<bank>:<program>`), so
the key is the same on this machine and on the appliance when the layout
matches. `--out` is wherever the file should be written.

Rows are kept between runs. Missing only (the default) measures rows that are
absent, `unmeasurable`, stale by font fingerprint, stale by `breath_cc2`, or
taken at another sample rate or engine version; `--force` measures everything.

Exit status: 0 measured (unmeasurable presets are reported, not failures),
2 an impossible reading halted a preset (the other rows are still written),
3 the instrument controls failed (nothing measured, nothing written),
4 the instrument itself failed (no font, a preset the font lacks, no ffmpeg).

Requires libfluidsynth and ffmpeg.
"""

from __future__ import annotations

import argparse
import ctypes
import ctypes.util
import hashlib
import importlib.util
import json
import math
import os
import struct
import sys
import tempfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from patch_browser.patch_normalization import (  # noqa: E402
    SAFE_PEAK_DBTP,
    TARGET_LUFS,
    compute_gain_db_dual_anchor,
)
from patch_browser.sampler_items import parse_key, preset_key  # noqa: E402
from patch_browser.soundfont_presets import DRUM_BANK, read_breath_presets, read_presets  # noqa: E402

sys.path.insert(0, str(REPO_ROOT / "scripts"))
#: The CC 2 a keyboard without aftertouch plays an Expr. preset at: the router's
#: constant, imported, so the calibration and the runtime cannot disagree.
from midi_router import BREATH_FIXED  # noqa: E402


def _surge_meter():
    """Surge's calibration script, for its meter and its silence floor: one
    meter, one floor, shared. Loaded by path (the file name has hyphens)."""
    path = Path(__file__).resolve().parent / "calibrate-patch-normalization.py"
    name = "calibrate_patch_normalization"
    loaded = sys.modules.get(name)
    if loaded is None:
        spec = importlib.util.spec_from_file_location(name, path)
        assert spec and spec.loader
        loaded = importlib.util.module_from_spec(spec)
        sys.modules[name] = loaded
        spec.loader.exec_module(loaded)
    return loaded


_surge = _surge_meter()
MIN_VALID_TRUE_PEAK_DBTP = _surge.MIN_VALID_TRUE_PEAK_DBTP

TOOL_VERSION = 1
CAL_PATH = "fluid-cc7-v1"

# --- the render settings table (one table: this tool, C4, the CC 2 spec's T5) ---
REFERENCE_GAIN = 0.2
RENDER_SETTINGS = {
    "synth.gain": REFERENCE_GAIN,
    "synth.polyphony": 16,
    "synth.reverb.active": 0,
    "synth.chorus.active": 0,
    "synth.midi-bank-select": "mma",
}
RENDER_CCS = {7: 100, 11: 127, 91: 0, 93: 0}

# --- the gesture: Surge's, adapted only where FluidSynth forces it ---
MELODIC_NOTE = 60
DRUM_NOTE = 38  # the GM snare: note 60 on a kit is a bongo
#: The render window is Surge's anchor capture, read from Surge's script so the
#: two tools cannot drift: the note lands LEAD_S into the file (ffmpeg's head
#: start plus the pre-roll) and the file is WINDOW_S long, so a 1.5 s hold
#: leaves the same tail. Ruling 2026-12-06: Sampler and Surge readings come
#: from one window, so they are comparable.
LEAD_S = _surge.CAPTURE_START_DELAY_SECONDS + _surge.ANCHOR_PRE_ROLL_SECONDS
WINDOW_S = _surge.ANCHOR_GESTURE_SECONDS
#: anchor -> (velocity, hold seconds)
ANCHORS = {"strike": (127, 1.5), "sustain": (80, 1.7)}
#: Tried, in order, when an anchor's own velocity is outside every zone of the
#: preset (a velocity-split preset): the first one that sounds is used.
VELOCITY_LADDER = (127, 100, 80, 64, 40, 20, 1)
BLOCK = 64  # FluidSynth's internal block, in frames
FLUSH_FRAMES = 8 * BLOCK
REPORT_ENGINE_GAIN = 1.0  # the Pi's MPE_SAMPLER_GAIN; the report's louder-than-today list is at this gain

# --- impossible readings ---
MAX_SUSTAIN_OVER_STRIKE_DB = 6.0
MAX_ABS_GAIN_DB = 40.0

# --- the controls ---
CC7_LAW_DB = 7.75  # 40*log10(100/64)
CC7_LAW_TOLERANCE_DB = 0.3
CC7_LOW = 64

PRESET_SECONDS_ESTIMATE = 0.5  # two renders and two ffmpeg calls, laptop pilot

EXIT_OK, EXIT_HALTED, EXIT_CONTROLS, EXIT_INSTRUMENT = 0, 2, 3, 4


class InstrumentError(RuntimeError):
    """The render instrument failed (no font, a preset the font lacks, no
    meter). Halts the run: no number from a broken instrument."""


class ImpossibleReading(RuntimeError):
    """A reading that cannot be real. Halts that preset; never written."""


# --- the engine ------------------------------------------------------------------

_V = ctypes.c_void_p
_I = ctypes.c_int


def _load_library() -> ctypes.CDLL:
    name = ctypes.util.find_library("fluidsynth")
    if not name:
        raise InstrumentError("libfluidsynth not found")
    lib = ctypes.CDLL(name)
    lib.new_fluid_settings.restype = _V
    lib.new_fluid_synth.restype = _V
    lib.new_fluid_synth.argtypes = [_V]
    lib.delete_fluid_synth.argtypes = [_V]
    lib.delete_fluid_settings.argtypes = [_V]
    lib.fluid_settings_setnum.argtypes = [_V, ctypes.c_char_p, ctypes.c_double]
    lib.fluid_settings_setint.argtypes = [_V, ctypes.c_char_p, _I]
    lib.fluid_settings_setstr.argtypes = [_V, ctypes.c_char_p, ctypes.c_char_p]
    lib.fluid_settings_getnum.argtypes = [_V, ctypes.c_char_p, ctypes.POINTER(ctypes.c_double)]
    lib.fluid_settings_getint.argtypes = [_V, ctypes.c_char_p, ctypes.POINTER(_I)]
    lib.fluid_settings_copystr.argtypes = [_V, ctypes.c_char_p, ctypes.c_char_p, _I]
    lib.fluid_synth_sfload.argtypes = [_V, ctypes.c_char_p, _I]
    lib.fluid_synth_sfunload.argtypes = [_V, _I, _I]
    lib.fluid_synth_program_select.argtypes = [_V, _I, _I, _I, _I]
    lib.fluid_synth_cc.argtypes = [_V, _I, _I, _I]
    lib.fluid_synth_noteon.argtypes = [_V, _I, _I, _I]
    lib.fluid_synth_noteoff.argtypes = [_V, _I, _I]
    lib.fluid_synth_all_sounds_off.argtypes = [_V, _I]
    lib.fluid_synth_system_reset.argtypes = [_V]
    lib.fluid_synth_write_float.argtypes = [_V, _I, _V, _I, _I, _V, _I, _I]
    lib.fluid_version_str.restype = ctypes.c_char_p
    return lib


def fluidsynth_version() -> str:
    return _load_library().fluid_version_str().decode()


class Renderer:
    """One FluidSynth instance configured from the settings table. Holds one
    font at a time. `render_wav` writes a 32-bit float stereo file, so a loud
    preset cannot clip the file and hide its peak."""

    def __init__(self, sample_rate: int):
        self._lib = _load_library()
        self.sample_rate = int(sample_rate)
        self._settings = self._lib.new_fluid_settings()
        lib, s = self._lib, self._settings
        lib.fluid_settings_setnum(s, b"synth.sample-rate", float(self.sample_rate))
        for name, value in RENDER_SETTINGS.items():
            key = name.encode()
            if isinstance(value, str):
                lib.fluid_settings_setstr(s, key, value.encode())
            elif isinstance(value, float):
                lib.fluid_settings_setnum(s, key, value)
            else:
                lib.fluid_settings_setint(s, key, value)
        self._synth = lib.new_fluid_synth(s)
        self._sfid: int | None = None
        #: True from the start, so the first render takes the same path as every
        #: later one (a fresh engine and a reset one differ in a few frames).
        self._dirty = True

    def close(self) -> None:
        if self._synth:
            self._lib.delete_fluid_synth(self._synth)
            self._lib.delete_fluid_settings(self._settings)
            self._synth = self._settings = None

    def settings_readback(self) -> dict:
        """The settings the engine is actually running with."""
        lib, s = self._lib, self._settings
        got: dict = {}
        num, whole = ctypes.c_double(), _I()
        for name in ("synth.gain", "synth.sample-rate"):
            lib.fluid_settings_getnum(s, name.encode(), ctypes.byref(num))
            got[name] = num.value
        for name in ("synth.polyphony", "synth.reverb.active", "synth.chorus.active"):
            lib.fluid_settings_getint(s, name.encode(), ctypes.byref(whole))
            got[name] = whole.value
        buf = ctypes.create_string_buffer(64)
        lib.fluid_settings_copystr(s, b"synth.midi-bank-select", buf, len(buf))
        got["synth.midi-bank-select"] = buf.value.decode()
        got["synth.sample-rate"] = int(got["synth.sample-rate"])
        return got

    def load_font(self, path: Path) -> int:
        if self._sfid is not None:
            self._lib.fluid_synth_sfunload(self._synth, self._sfid, 1)
            self._sfid = None
        sfid = self._lib.fluid_synth_sfload(self._synth, str(path).encode(), 0)
        if sfid < 0:
            raise InstrumentError(f"FluidSynth could not load {path}")
        self._sfid = sfid
        self._warm_up(path)
        return sfid

    def _warm_up(self, path: Path) -> None:
        """Play and discard one note. A voice that has never sounded starts a
        few frames differently from one that has (its first attack block), so
        without this the first render of a font would differ from every later
        one. After it, every render starts from the same state."""
        presets = read_presets(path) or ()
        if not presets:
            return
        self._dirty = True
        self._quiesce()
        first = presets[0]
        self._lib.fluid_synth_program_select(self._synth, 0, self._sfid, first.bank, first.program)
        self._lib.fluid_synth_noteon(self._synth, 0, DRUM_NOTE if first.bank == DRUM_BANK else MELODIC_NOTE, 100)
        scratch = (ctypes.c_float * (2 * 8 * BLOCK))()
        self._write(scratch, 8 * BLOCK, 0)
        self._dirty = True

    def cc(self, channel: int, number: int, value: int) -> None:
        self._lib.fluid_synth_cc(self._synth, channel, number, value)

    def _write(self, buf, frames: int, offset: int) -> None:
        """Render `frames` into the interleaved buffer at frame `offset`."""
        base = ctypes.addressof(buf) + offset * 2 * ctypes.sizeof(ctypes.c_float)
        self._lib.fluid_synth_write_float(self._synth, frames, base, 0, 2, base, 1, 2)

    def _quiesce(self) -> None:
        """Stop every voice and let the engine apply it. `all_sounds_off` takes
        effect at the next render, so a render follows it: without this the tail
        of the last preset leaks into the next one's file."""
        if not self._dirty:
            return
        self._lib.fluid_synth_all_sounds_off(self._synth, -1)
        scratch = (ctypes.c_float * (2 * FLUSH_FRAMES))()
        self._write(scratch, FLUSH_FRAMES, 0)
        self._lib.fluid_synth_system_reset(self._synth)
        self._dirty = False

    def render_wav(self, dest: Path, bank: int, program: int, note: int, velocity: int,
                   hold_s: float, *, breath_cc2: int | None = None) -> None:
        if self._sfid is None:
            raise InstrumentError("no font loaded")
        self._quiesce()
        channel = 0
        if self._lib.fluid_synth_program_select(self._synth, channel, self._sfid, bank, program) != 0:
            raise InstrumentError(f"the font has no preset {bank}:{program}")
        self._dirty = True
        for number, value in RENDER_CCS.items():
            self.cc(channel, number, value)
        if breath_cc2 is not None:
            self.cc(channel, 2, breath_cc2)
        rate = self.sample_rate
        pre, hold = _blocks(rate * LEAD_S), _blocks(rate * hold_s)
        total = round(rate * WINDOW_S)
        rest = _blocks(total - pre - hold)
        buf = (ctypes.c_float * (2 * (pre + hold + rest)))()
        self._write(buf, pre, 0)
        self._lib.fluid_synth_noteon(self._synth, channel, note, velocity)
        self._write(buf, hold, pre)
        self._lib.fluid_synth_noteoff(self._synth, channel, note)
        self._write(buf, rest, pre + hold)
        write_float_wav(dest, buf, total, rate)


def _blocks(frames: float) -> int:
    """Round up to whole 64-frame blocks. FluidSynth renders in blocks and
    starts a note at a block boundary: a render that stops mid-block shifts the
    next one, and two renders of one preset then differ (C3). Every write is a
    whole number of blocks, so every render starts aligned."""
    return -(-round(frames) // BLOCK) * BLOCK


def write_float_wav(dest: Path, interleaved, frames: int, rate: int) -> None:
    data = bytes(memoryview(interleaved).cast("B"))[: frames * 8]
    header = (b"RIFF" + struct.pack("<I", 36 + len(data)) + b"WAVEfmt "
              + struct.pack("<IHHIIHH", 16, 3, 2, rate, rate * 8, 8, 32)
              + b"data" + struct.pack("<I", len(data)))
    Path(dest).write_bytes(header + data)


# --- the meter ---------------------------------------------------------------------

def measure_wav(path: Path) -> tuple[float, float]:
    """(integrated LUFS, true peak dBTP) from ffmpeg loudnorm: Surge's meter."""
    try:
        return _surge.measure_lufs(Path(path))
    except FileNotFoundError as exc:
        raise InstrumentError("ffmpeg not found") from exc
    except RuntimeError as exc:
        raise InstrumentError(str(exc)) from exc


def is_silent(lufs: float, true_peak: float) -> bool:
    """Surge's validity rule: nothing audible, or an unusable reading."""
    return bool(_surge.is_invalid_measurement(lufs, true_peak))


# --- a font's key ranges ------------------------------------------------------------

_GEN_KEY_RANGE, _GEN_INSTRUMENT = 43, 41


def _riff_chunks(data: bytes, start: int, end: int):
    pos = start
    while pos + 8 <= end:
        tag, size = data[pos:pos + 4], struct.unpack_from("<I", data, pos + 4)[0]
        yield tag, pos + 8, size
        pos += 8 + size + (size & 1)


def _pdta(path: Path) -> dict[bytes, bytes]:
    """The pdta sub-chunks of an sf2/sf3, reading around the sample data."""
    with open(path, "rb") as f:
        head = f.read(12)
        if head[:4] != b"RIFF" or head[8:12] != b"sfbk":
            return {}
        while True:
            hdr = f.read(8)
            if len(hdr) < 8:
                return {}
            tag, size = hdr[:4], struct.unpack("<I", hdr[4:])[0]
            if tag == b"LIST":
                kind = f.read(4)
                if kind == b"pdta":
                    body = f.read(size - 4)
                    return {t: body[o:o + s] for t, o, s in _riff_chunks(body, 0, len(body))}
                f.seek(size - 4, 1)
            else:
                f.seek(size, 1)
            if size & 1:
                f.seek(1, 1)


def _zones(bag: bytes, gen: bytes, first: int, last: int):
    """For bags first..last-1: each zone's {oper: (lo, hi, amount)} generators."""
    bags = [struct.unpack_from("<HH", bag, 4 * i)[0] for i in range(len(bag) // 4)]
    for index in range(first, last):
        g0, g1 = bags[index], bags[index + 1]
        zone = {}
        for g in range(g0, g1):
            oper, lo, hi = struct.unpack_from("<HBB", gen, 4 * g)
            zone[oper] = (lo, hi, lo | (hi << 8))
        yield zone


def _intersect(a, b):
    lo, hi = max(a[0], b[0]), min(a[1], b[1])
    return (lo, hi) if lo <= hi else None


def _union(ranges):
    merged: list[list[int]] = []
    for lo, hi in sorted(ranges):
        if merged and lo <= merged[-1][1] + 1:
            merged[-1][1] = max(merged[-1][1], hi)
        else:
            merged.append([lo, hi])
    return [(lo, hi) for lo, hi in merged]


def read_key_ranges(path: Path) -> dict[tuple[int, int], list[tuple[int, int]]]:
    """(bank, program) -> the keys a preset sounds on, as the union of its
    zones' key ranges (generator 43), preset and instrument zones intersected.
    A zone with no key range spans the keyboard."""
    pd = _pdta(path)
    need = (b"phdr", b"pbag", b"pgen", b"inst", b"ibag", b"igen")
    if any(k not in pd for k in need):
        return {}
    phdr, pbag, pgen, inst, ibag, igen = (pd[k] for k in need)
    presets = [struct.unpack_from("<20sHHH", phdr, 38 * i) for i in range(len(phdr) // 38)]
    insts = [struct.unpack_from("<20sH", inst, 22 * i)[1] for i in range(len(inst) // 22)]
    out: dict[tuple[int, int], list[tuple[int, int]]] = {}
    full = (0, 127)
    for i in range(len(presets) - 1):
        _name, program, bank, first = presets[i]
        last = presets[i + 1][3]
        spans: list[tuple[int, int]] = []
        p_global = None
        for zone in _zones(pbag, pgen, first, last):
            if _GEN_INSTRUMENT not in zone:
                p_global = zone.get(_GEN_KEY_RANGE, (0, 127, 0))[:2]
                continue
            p_range = zone.get(_GEN_KEY_RANGE, (*(p_global or full), 0))[:2]
            inst_index = zone[_GEN_INSTRUMENT][2]
            if inst_index + 1 >= len(insts):
                continue
            i_global = None
            for izone in _zones(ibag, igen, insts[inst_index], insts[inst_index + 1]):
                if 53 not in izone:  # no sampleID: the instrument's global zone
                    i_global = izone.get(_GEN_KEY_RANGE, (0, 127, 0))[:2]
                    continue
                i_range = izone.get(_GEN_KEY_RANGE, (*(i_global or full), 0))[:2]
                hit = _intersect(p_range, i_range)
                if hit:
                    spans.append(hit)
        out[(bank, program)] = _union(spans)
    return out


def fallback_note(ranges: list[tuple[int, int]]) -> int | None:
    """The key nearest the middle of the union of a preset's zones, or None
    when it has no zone. Always a key some zone covers."""
    if not ranges:
        return None
    middle = (min(lo for lo, _ in ranges) + max(hi for _, hi in ranges)) // 2
    best = None
    for lo, hi in ranges:
        candidate = min(max(middle, lo), hi)
        if best is None or abs(candidate - middle) < abs(best - middle):
            best = candidate
    return best


def font_fingerprint(path: Path) -> str:
    """SHA-256 of the whole file: a pdta-only hash would miss a sample edit of
    equal length, which is exactly the edit that changes loudness."""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return "sha256:" + h.hexdigest()


# --- measuring a preset ------------------------------------------------------------

def _anchor_readings(renderer: Renderer, bank: int, program: int, note: int, workdir: Path,
                     breath_cc2: int | None) -> tuple[dict[str, tuple[float, float]], dict[str, int]]:
    """Both anchors at `note`: their readings and the velocity each was taken
    at. An anchor that does not sound at its own velocity is retried down the
    VELOCITY_LADDER, since a velocity-split preset has no zone there; one that
    sounds at none keeps its first reading (silent) at its own velocity."""
    readings: dict[str, tuple[float, float]] = {}
    used: dict[str, int] = {}
    for name, (velocity, hold_s) in ANCHORS.items():
        for v in [velocity] + [x for x in VELOCITY_LADDER if x != velocity]:
            wav = Path(workdir) / f"{bank}_{program}_{name}.wav"
            try:
                renderer.render_wav(wav, bank, program, note, v, hold_s, breath_cc2=breath_cc2)
                reading = measure_wav(wav)
            finally:
                wav.unlink(missing_ok=True)
            if v == velocity:
                readings[name], used[name] = reading, velocity
            if not _anchor_silent(name, reading):
                readings[name], used[name] = reading, v
                break
    return readings, used


def _anchor_silent(name: str, reading: tuple[float, float]) -> bool:
    """A strike is silent under the floor; a sustain only when it is not a
    number at all. A sustain that is real but under the floor is a quiet
    preset, not silence: GeneralUser's Breath Noise strikes at -39 dBTP and its
    softer sustain reads -46."""
    return is_silent(*reading) if name == "strike" else not all(math.isfinite(x) for x in reading)


def _check_possible(key: str, readings: dict[str, tuple[float, float]], gain: float) -> None:
    for name, (lufs, peak) in readings.items():
        if peak < lufs:
            raise ImpossibleReading(f"{key}: {name} true peak {peak:.2f} dBTP is below its "
                                    f"integrated {lufs:.2f} LUFS")
    over = readings["sustain"][0] - readings["strike"][0]
    if over > MAX_SUSTAIN_OVER_STRIKE_DB:
        raise ImpossibleReading(f"{key}: sustain anchor is {over:.1f} dB louder than the strike")
    if not math.isfinite(gain) or abs(gain) > MAX_ABS_GAIN_DB:
        raise ImpossibleReading(f"{key}: gain {gain:.2f} dB is outside +-{MAX_ABS_GAIN_DB:.0f} dB")


def _silent(readings: dict[str, tuple[float, float]]) -> bool:
    return any(_anchor_silent(name, r) for name, r in readings.items())


def measure_preset(renderer: Renderer, bank: int, program: int, *, workdir: Path,
                   ranges: list[tuple[int, int]] | None = None, breath_cc2: int | None = None,
                   key: str = "") -> dict:
    """One preset's row. Note 60 (38 on a kit); if that is silent at every
    velocity, the middle of the preset's zones; if that is silent too,
    `unmeasurable`, never a number. The row records the velocity each anchor
    was taken at. Raises ImpossibleReading for a reading that cannot be real."""
    key = key or f"{bank}:{program}"
    note = DRUM_NOTE if bank == DRUM_BANK else MELODIC_NOTE
    readings, used = _anchor_readings(renderer, bank, program, note, workdir, breath_cc2)
    if _silent(readings):
        other = fallback_note(ranges or [])
        if other is not None and other != note:
            note = other
            readings, used = _anchor_readings(renderer, bank, program, note, workdir, breath_cc2)
        if _silent(readings):
            return {"cal_path": CAL_PATH, "unmeasurable": True, "note": note, "breath_cc2": breath_cc2}
    lufs = {n: round(r[0], 2) for n, r in readings.items()}
    peak = {n: round(r[1], 2) for n, r in readings.items()}
    gain = compute_gain_db_dual_anchor(lufs["strike"], peak["strike"], lufs["sustain"], peak["sustain"],
                                       target_lufs=TARGET_LUFS, safe_peak_dbtp=SAFE_PEAK_DBTP)
    _check_possible(key, {n: (lufs[n], peak[n]) for n in readings}, gain)
    return {"cal_path": CAL_PATH, "gain_db": round(gain, 2), "lufs_unity": lufs,
            "true_peak_unity_dbtp": peak, "note": note, "velocity": used, "breath_cc2": breath_cc2}


# --- the controls (C1-C3) -----------------------------------------------------------

@dataclass
class ControlResult:
    name: str
    passed: bool
    detail: str
    values: dict = field(default_factory=dict)


def _render_measure(renderer: Renderer, workdir: Path, bank: int, program: int, note: int,
                    velocity: int, hold_s: float, tag: str) -> tuple[float, float]:
    wav = Path(workdir) / f"control_{tag}.wav"
    try:
        renderer.render_wav(wav, bank, program, note, velocity, hold_s)
        return measure_wav(wav)
    finally:
        wav.unlink(missing_ok=True)


def run_controls(renderer: Renderer, font: Path, bank: int, program: int,
                 workdir: Path) -> list[ControlResult]:
    """C1 positive, C2 negative, C3 repeatability, on one reference preset."""
    velocity, hold_s = ANCHORS["strike"]
    note = DRUM_NOTE if bank == DRUM_BANK else MELODIC_NOTE
    results = []

    # C1: CC 7 100 -> 64 reads the CC 7 law, on LUFS and on true peak.
    unity = _render_measure(renderer, workdir, bank, program, note, velocity, hold_s, "c1a")
    original = renderer.cc
    lowered = {}

    def low_cc(channel, number, value):
        original(channel, number, CC7_LOW if number == 7 else value)

    renderer.cc = low_cc  # type: ignore[method-assign]
    try:
        lowered = _render_measure(renderer, workdir, bank, program, note, velocity, hold_s, "c1b")
    finally:
        renderer.cc = original  # type: ignore[method-assign]
    d_lufs, d_peak = unity[0] - lowered[0], unity[1] - lowered[1]
    ok = all(abs(d - CC7_LAW_DB) <= CC7_LAW_TOLERANCE_DB for d in (d_lufs, d_peak))
    results.append(ControlResult(
        "C1", ok, f"CC 7 100 -> {CC7_LOW}: {d_lufs:.2f} dB LUFS, {d_peak:.2f} dB peak "
                  f"(expected {CC7_LAW_DB} +-{CC7_LAW_TOLERANCE_DB})",
        {"lufs_delta": d_lufs, "peak_delta": d_peak}))

    # C2: a note outside every key range must read as silent, not as a number.
    # Any preset of the font will do; the reference is tried first.
    ranges = read_key_ranges(font)
    candidates = [(bank, program)] + [k for k in ranges if k != (bank, program)]
    target = None
    for b, p in candidates:
        covered = ranges.get((b, p), [])
        free = next((n for n in range(128) if not any(lo <= n <= hi for lo, hi in covered)), None)
        if free is not None:
            target = (b, p, free)
            break
    if target is None:
        results.append(ControlResult("C2", False, "no preset in the font has a note outside its key "
                                                  "ranges to test", {}))
    else:
        b, p, outside = target
        reading = _render_measure(renderer, workdir, b, p, outside, velocity, hold_s, "c2")
        results.append(ControlResult(
            "C2", is_silent(*reading),
            f"preset {b}:{p} note {outside} outside every key range read "
            f"{reading[0]:.2f} LUFS / {reading[1]:.2f} dBTP", {"note": outside}))

    # C3: the same preset twice reads identically (offline rendering is deterministic).
    first = _render_measure(renderer, workdir, bank, program, note, velocity, hold_s, "c3a")
    second = _render_measure(renderer, workdir, bank, program, note, velocity, hold_s, "c3b")
    results.append(ControlResult("C3", first == second,
                                 f"repeat read {first[0]:.4f} then {second[0]:.4f} LUFS", {}))
    return results


# --- the run ------------------------------------------------------------------------

def find_fonts(roots: list[tuple[str, Path]]) -> list[tuple[str, Path, Path]]:
    """(font key `label/relpath`, path, root dir), sorted within each root; one
    entry per real file, the first found, as the catalog lists them."""
    found, seen = [], set()
    for label, directory in roots:
        if not Path(directory).is_dir():
            continue
        for path in sorted(Path(directory).rglob("*")):
            if path.suffix.lower() in (".sf2", ".sf3") and path.is_file() and path.resolve() not in seen:
                seen.add(path.resolve())
                found.append((f"{label}/{path.relative_to(directory).as_posix()}", path, Path(directory)))
    return found


def _font_key_of_row(key: str) -> str | None:
    parsed = parse_key(key)
    return f"{parsed[0]}/{parsed[1]}" if parsed else None


def _row_is_current(row, breath_cc2: int | None) -> bool:
    return (isinstance(row, dict) and row.get("cal_path") == CAL_PATH and not row.get("unmeasurable")
            and isinstance(row.get("gain_db"), (int, float)) and math.isfinite(row["gain_db"])
            and row.get("breath_cc2") == breath_cc2)


def _matches_only(only: str | None, font_key: str) -> bool:
    return only is None or only in (font_key, font_key.split("/", 1)[1], Path(font_key).name)


def _write_atomic(out: Path, data: dict) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=out.name + ".", suffix=".tmp", dir=out.parent)
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(data, f, indent=2)
            f.write("\n")
        os.chmod(tmp, 0o644)  # mkstemp makes 0600; this is data other users read
        os.replace(tmp, out)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def _load_existing(out: Path) -> dict:
    if not out.exists():
        return {}
    try:
        data = json.loads(out.read_text())
    except (OSError, ValueError) as exc:
        raise InstrumentError(f"cannot read the existing {out}: {exc}") from exc
    return data if isinstance(data, dict) else {}


def _reference_preset(fonts) -> tuple[Path, int, int] | None:
    for key, path, _root in fonts:
        if Path(key).name == "FluidR3_GM.sf2":
            return path, 0, 0
    for _key, path, _root in fonts:
        presets = read_presets(path)
        if presets:
            return path, presets[0].bank, presets[0].program
    return None


def _report_louder(out: Path, log) -> None:
    """A9: every preset that plays louder than today in device mode at the Pi's
    engine gain, with how much, for an ear check. CC 7 caps the rise at 4.15 dB."""
    import patch_browser.sampler_calibration as sc
    from patch_browser.device_volume import DEVICE_MODE_SURGE_TRIM_DB

    try:
        rows = _load_existing(out)
    except InstrumentError:
        return
    louder = sc.louder_than_today(rows, engine_gain=REPORT_ENGINE_GAIN, headroom_db=DEVICE_MODE_SURGE_TRIM_DB)
    log(f"louder than today in device mode at engine gain {REPORT_ENGINE_GAIN} ({len(louder)}):")
    for key, rise, cc in louder:
        log(f"  {key}  +{rise:.1f} dB  CC 7 {cc}")


def detector_breath_for(fonts, breath_fixed: int):
    """The CC 2 a preset is measured at: `breath_fixed` for a breath preset
    (CC 2 spec D1, `read_breath_presets`), None for every other. A font the
    detector cannot read raises: read_presets read it, so the detector is
    broken, and a breath preset recorded as normal would be a wrong row."""
    paths = {key: path for key, path, _root in fonts}
    cache: dict[str, frozenset] = {}

    def breath_for(font_key: str, preset) -> int | None:
        if font_key not in cache:
            found = read_breath_presets(paths[font_key])
            if found is None:
                raise InstrumentError(f"the breath detector cannot read {font_key}")
            cache[font_key] = found
        return breath_fixed if (preset.bank, preset.program) in cache[font_key] else None

    return breath_for


def _plan(fonts, rows, fonts_meta, version, sample_rate: int, force: bool, breath_for) -> list:
    """Per font: its presets, fingerprint, whether it is stale, and the rows to measure."""
    plan = []
    for font_key, path, _root_dir in fonts:
        presets = read_presets(path) or ()
        fingerprint = font_fingerprint(path)
        meta = fonts_meta.get(font_key) or {}
        stale_font = force or any((
            meta.get("fingerprint") != fingerprint, meta.get("sample_rate") != sample_rate,
            meta.get("fluidsynth_version") != version, meta.get("tool_version") != TOOL_VERSION,
            meta.get("render_gain") != REFERENCE_GAIN))
        label, relpath = font_key.split("/", 1)
        todo = []
        for preset in presets:
            key = preset_key(label, relpath, preset.bank, preset.program)
            breath = breath_for(font_key, preset)
            if stale_font or not _row_is_current(rows.get(key), breath):
                todo.append((preset, key, breath))
        plan.append((font_key, path, presets, fingerprint, stale_font, todo))
    return plan


def calibrate(*, roots, out: Path, sample_rate: int, breath_cc2_for=None, breath_fixed: int = BREATH_FIXED,
              only: str | None = None, force: bool = False, dry_run: bool = False, controls: bool = False,
              log=print, err=None) -> int:
    err = err or (lambda msg: print(msg, file=sys.stderr))
    out = Path(out)
    fonts = [f for f in find_fonts(roots) if _matches_only(only, f[0])]
    if not fonts:
        err("no SoundFont found under the given roots")
        return EXIT_INSTRUMENT
    breath_for = breath_cc2_for or detector_breath_for(fonts, breath_fixed)
    try:
        data = _load_existing(out)
        version = fluidsynth_version()
    except InstrumentError as exc:
        err(f"HALT: {exc}")
        return EXIT_INSTRUMENT
    rows = {k: v for k, v in data.items() if k != "_fonts"}
    fonts_meta = dict(data.get("_fonts") or {})

    try:
        plan = _plan(fonts, rows, fonts_meta, version, sample_rate, force, breath_for)
    except InstrumentError as exc:
        err(f"HALT: {exc}")
        return EXIT_INSTRUMENT

    total_todo = sum(len(p[5]) for p in plan)
    total = sum(len(p[2]) for p in plan)
    if dry_run:
        for font_key, _path, presets, _fp, _stale, todo in plan:
            log(f"{font_key}: {len(presets)} presets, {len(todo)} to measure")
        log(f"total: {total} presets, {total_todo} to measure, "
            f"estimate ~{round(total_todo * PRESET_SECONDS_ESTIMATE)} s")
        return EXIT_OK

    status = EXIT_OK
    with tempfile.TemporaryDirectory(prefix="sampler-cal-") as work:
        workdir = Path(work)
        if controls:
            ref = _reference_preset(fonts)
            if ref is None:
                err("HALT: controls need a reference preset and no font has one")
                return EXIT_CONTROLS
            renderer = Renderer(sample_rate)
            try:
                renderer.load_font(ref[0])
                results = run_controls(renderer, ref[0], ref[1], ref[2], workdir)
            except InstrumentError as exc:
                err(f"HALT: controls: {exc}")
                return EXIT_CONTROLS
            finally:
                renderer.close()
            for c in results:
                log(f"{c.name} {'pass' if c.passed else 'FAIL'}: {c.detail}")
            if not all(c.passed for c in results):
                err("HALT: instrument controls failed; nothing measured, nothing written")
                return EXIT_CONTROLS

        unmeasurable: list[str] = []
        halted: list[str] = []
        for font_key, path, presets, fingerprint, stale_font, todo in plan:
            label, relpath = font_key.split("/", 1)
            if stale_font:
                for key in [k for k in rows if _font_key_of_row(k) == font_key]:
                    del rows[key]
            if not todo:
                continue
            log(f"{font_key}: measuring {len(todo)} of {len(presets)} presets")
            ranges = read_key_ranges(path)
            renderer = Renderer(sample_rate)
            try:
                renderer.load_font(path)
                for preset, key, breath in todo:
                    try:
                        row = measure_preset(renderer, preset.bank, preset.program, workdir=workdir,
                                             ranges=ranges.get((preset.bank, preset.program)),
                                             breath_cc2=breath, key=key)
                    except ImpossibleReading as exc:
                        err(f"HALT preset: {exc}")
                        halted.append(key)
                        rows.pop(key, None)
                        status = EXIT_HALTED
                        continue
                    rows[key] = row
                    if row.get("unmeasurable"):
                        unmeasurable.append(f"{key} ({preset.name})")
            except InstrumentError as exc:
                err(f"HALT: {exc}")
                return EXIT_INSTRUMENT
            finally:
                renderer.close()
            fonts_meta[font_key] = {
                "fingerprint": fingerprint, "size": Path(path).stat().st_size, "presets": len(presets),
                "fluidsynth_version": version, "render_gain": REFERENCE_GAIN, "sample_rate": sample_rate,
                "measured_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "tool_version": TOOL_VERSION}
            _write_atomic(out, {**rows, "_fonts": fonts_meta})

        if not out.exists():
            _write_atomic(out, {**rows, "_fonts": fonts_meta})
        if unmeasurable:
            log(f"unmeasurable ({len(unmeasurable)}):")
            for item in unmeasurable:
                log(f"  {item}")
        if halted:
            log(f"halted on an impossible reading ({len(halted)}): " + ", ".join(halted))
        _report_louder(out, log)
    return status


def _label_dir(value: str) -> tuple[str, Path]:
    label, sep, directory = value.partition("=")
    if not (sep and label and directory):
        raise argparse.ArgumentTypeError("expected LABEL=DIR")
    return label, Path(directory).expanduser()


def _cc_value(value: str) -> int:
    n = int(value)
    if not 0 <= n <= 127:
        raise argparse.ArgumentTypeError("expected 0-127")
    return n


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--root-label", action="append", type=_label_dir, required=True, metavar="LABEL=DIR",
                   help="a SoundFont directory and the label its preset keys carry (repeatable)")
    p.add_argument("--out", type=Path, required=True, help="the calibration JSON to write")
    p.add_argument("--sample-rate", type=int, required=True, help="the appliance's JACK rate, in Hz")
    p.add_argument("--breath-fixed", type=_cc_value, default=BREATH_FIXED, metavar="N",
                   help=f"CC 2 for breath (Expr.) presets; default the router's BREATH_FIXED ({BREATH_FIXED})")
    p.add_argument("--only", help="one font: its basename, its path under the root, or label/path")
    p.add_argument("--force", action="store_true", help="measure every preset, not only the missing")
    p.add_argument("--dry-run", action="store_true", help="count and estimate; render nothing")
    p.add_argument("--controls", action="store_true", help="run C1-C3 first; halt on any failure")
    return p


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    return calibrate(roots=args.root_label, out=args.out, sample_rate=args.sample_rate, only=args.only,
                     breath_fixed=args.breath_fixed, force=args.force, dry_run=args.dry_run,
                     controls=args.controls)


if __name__ == "__main__":
    sys.exit(main())
