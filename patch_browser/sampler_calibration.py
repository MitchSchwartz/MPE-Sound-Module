"""Sampler loudness calibration, the runtime half.

`scripts/calibrate-sampler-presets.py` measures every preset offline and writes
`sampler-calibration.json`; this module reads it and turns it into the one CC 7
a slot is sent. The formula is Surge's stage formula (`patch_normalization.
stage_db`); only the last step differs: Surge's result goes to the FX host, the
Sampler's becomes CC 7 (FluidSynth's channel volume, a squared law: 100 is
unity and 127 is `CC7_MAX_DB` above it).

  measured file   rows keyed by the preset's `stable_key`, plus per-font
                  fingerprints (`SamplerCalibration`). Read-only here.
  unmeasured      no row, an invalid row, `unmeasurable`, a font whose whole-file
                  hash differs from the measured one (or is not known yet), or a
                  breath row measured at another CC 2: its gain reads 0 and
                  nothing louder than a measured neighbour is ever played.
  engine gain     rows are at the reference gain (`REFERENCE_GAIN`); the engine
                  runs at the `sampler-gain` its start script wrote, and the
                  difference is applied in dB (`engine_gain`).
"""

from __future__ import annotations

import hashlib
import math
import os
import sys
import threading
import time
from pathlib import Path

from patch_browser import patch_normalization as pn
from patch_browser.json_store import read_json_dict
from patch_browser.mpe_run_dir import run_dir
from patch_browser.patch_scanner import resolve_personal_repo
from patch_browser.sampler_items import parse_key
from patch_browser.soundfont_presets import is_breath_preset

CAL_PATH = "fluid-cc7-v1"
#: The `synth.gain` every row was rendered at (the tool's render settings table).
REFERENCE_GAIN = 0.2
#: `start-sampler.sh`'s own default for `MPE_SAMPLER_GAIN` (a test holds the two together).
DEFAULT_ENGINE_GAIN = 0.2
GAIN_ENV = "MPE_SAMPLER_GAIN"
MAX_ENGINE_GAIN = 10.0
#: A row's gain beyond this is not believed (the tool halts on it too).
MAX_ABS_GAIN_DB = 40.0

#: FluidSynth's power-on CC 7, and the Sampler's unity (`sampler_fx.UNITY_CC7`).
UNITY_CC7 = 100
#: What CC 7's top, 127, adds over unity: 40 x log10(127 / 100) = +4.15 dB.
CC7_MAX_DB = 40.0 * math.log10(127 / UNITY_CC7)

ENV_FILE = "MPE_SAMPLER_CALIBRATION_FILE"
FILE_NAME = "sampler-calibration.json"
GAIN_FILE_NAME = "sampler-gain"
RELOAD_INTERVAL_S = 1.0


def default_path() -> Path:
    """The measured file: the personal library repo's `assets/soundfonts`, beside
    the fonts it describes; `MPE_SAMPLER_CALIBRATION_FILE` overrides."""
    env = os.environ.get(ENV_FILE, "").strip()
    if env:
        return Path(env).expanduser()
    personal = resolve_personal_repo(None)
    if personal is None:
        return Path.home() / f".{FILE_NAME}"  # nowhere a library could hold one: reads as absent
    return personal / "assets" / "soundfonts" / FILE_NAME


# --- the engine's gain ---------------------------------------------------------------------------

_gain_cache: dict[str, tuple[tuple[int, int], float]] = {}


def _parse_gain(text: str) -> float:
    """The shell's validation (`start-sampler.sh`): a plain number from 0 to 10,
    else the default."""
    text = text.strip()
    if not text or any(c not in "0123456789." for c in text) or text.count(".") > 1:
        return DEFAULT_ENGINE_GAIN
    try:
        value = float(text)
    except ValueError:
        return DEFAULT_ENGINE_GAIN
    return value if 0.0 <= value <= MAX_ENGINE_GAIN else DEFAULT_ENGINE_GAIN


def configured_gain() -> float:
    """The gain `start-sampler.sh` would start the engine with now: `MPE_SAMPLER_GAIN`
    from the environment, else the appliance env file (what systemd loads), else
    the script's default, validated the way the script does."""
    from patch_browser.engine_switch import _appliance_env_value

    raw = _appliance_env_value(GAIN_ENV, os.environ)
    return _parse_gain(raw) if raw else DEFAULT_ENGINE_GAIN


def engine_gain(run: Path | None = None) -> float:
    """The `synth.gain` the running engine started with, from `<run dir>/sampler-gain`
    (stat-gated). No file (an engine started before this file was written) means
    the gain the start script would use now, not an assumed 0.2: a guess below the
    real gain turns a measured level up."""
    path = (Path(run) if run is not None else run_dir()) / GAIN_FILE_NAME
    try:
        st = path.stat()
    except OSError:
        return configured_gain()
    ident = (st.st_ino, st.st_mtime_ns)
    hit = _gain_cache.get(str(path))
    if hit is not None and hit[0] == ident:
        return hit[1]
    try:
        value = _parse_gain(path.read_text())
    except (OSError, ValueError):
        return configured_gain()
    _gain_cache[str(path)] = (ident, value)
    return value


def gain_shift_db(gain: float) -> float:
    """dB of the engine at `gain` above the reference render (linear, so exact)."""
    return 20.0 * math.log10(gain / REFERENCE_GAIN)


# --- the font fingerprint ------------------------------------------------------------------------------

#: SHA-256 of the whole file: a pdta-only hash would miss a sample edit of equal
#: length, which is exactly the edit that changes loudness. Computed on a
#: background thread, never the UI's, and cached on (path, mtime_ns, size).
_lock = threading.Condition()
_cache: dict[tuple[str, int, int], str | None] = {}
_pending: set[tuple[str, int, int]] = set()
_generation = 0


def _hash_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return "sha256:" + h.hexdigest()


def _hash_in_background(path: Path, key: tuple[str, int, int]) -> None:
    global _generation
    try:
        os.setpriority(os.PRIO_PROCESS, threading.get_native_id(), 19)  # this thread only, on Linux
    except (AttributeError, OSError):
        pass
    try:
        value: str | None = _hash_file(path)
    except OSError:
        value = None
    with _lock:
        _cache[key] = value
        _pending.discard(key)
        _generation += 1
        _lock.notify_all()


def font_fingerprint(path: Path) -> str | None:
    """The font's whole-file SHA-256, or None until it is known (the first call
    starts the hash and never waits for it) or when the file cannot be read."""
    path = Path(path)
    try:
        st = path.stat()
    except OSError:
        return None
    key = (str(path), st.st_mtime_ns, st.st_size)
    with _lock:
        if key in _cache:
            return _cache[key]
        if key in _pending:
            return None
        _pending.add(key)
    threading.Thread(target=_hash_in_background, args=(path, key), daemon=True, name="font-fingerprint").start()
    return None


def wait_for_fingerprints(timeout: float = 10.0) -> bool:
    """Block until no hash is running (tests, and a caller that must know)."""
    deadline = time.monotonic() + timeout
    with _lock:
        while _pending:
            left = deadline - time.monotonic()
            if left <= 0:
                return False
            _lock.wait(left)
    return True


# --- the measured file -----------------------------------------------------------------------------------------

def _finite(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def valid_row(row) -> bool:
    """A row is used only when its `cal_path` is the Sampler's, its gain is finite
    and within +/-40 dB, and every unity peak is finite. Anything else reads as
    unmeasured, never as a number. Unknown fields (`velocity`, later ones) are
    not looked at."""
    if not isinstance(row, dict) or row.get("unmeasurable"):
        return False
    if not pn.is_calibrated(row, cal_path=CAL_PATH):
        return False
    gain = row.get("gain_db")
    if not _finite(gain) or abs(gain) > MAX_ABS_GAIN_DB:
        return False
    peaks = row.get("true_peak_unity_dbtp")
    return isinstance(peaks, dict) and bool(peaks) and all(_finite(v) for v in peaks.values())


class SamplerCalibration:
    """The measured file, read when its (st_ino, st_mtime_ns) changes and checked
    at most once a second: a library pull takes effect without a restart."""

    def __init__(self, path: Path | None = None, *, clock=time.monotonic) -> None:
        self._path = path
        self.clock = clock
        self._ident: tuple | None = None
        self._next_check = 0.0
        self._rows: dict = {}
        self._fonts: dict = {}
        self._reads = 0
        self._logged: set[tuple[str, str]] = set()

    @property
    def generation(self) -> tuple[int, int]:
        """Moves when the file was re-read or a font's hash landed: what the UI
        compares to know a published level may be out of date. Asking is the
        once-a-second stat of the file."""
        self._maybe_reload()
        return (self._reads, _generation)

    def _maybe_reload(self) -> None:
        now = self.clock()
        if now < self._next_check:
            return
        self._next_check = now + RELOAD_INTERVAL_S
        path = self._path if self._path is not None else default_path()
        try:
            st = path.stat()
            ident = (str(path), st.st_ino, st.st_mtime_ns)
        except OSError:
            ident = (str(path), None, None)
        if ident == self._ident:
            return
        self._ident = ident
        self._reads += 1
        data = read_json_dict(path) if ident[1] is not None else {}
        fonts = data.get("_fonts")
        self._fonts = fonts if isinstance(fonts, dict) else {}
        self._rows = {k: v for k, v in data.items() if k != "_fonts" and isinstance(k, str)}
        self._logged.clear()

    def _log_once(self, font_key: str, kind: str, message: str) -> None:
        if (font_key, kind) not in self._logged:
            self._logged.add((font_key, kind))
            print(f"Sampler calibration: {message}")

    def entry(self, stable_key: str, font: Path, *, breath_fixed: int | None) -> dict | None:
        """The preset's row when it is measured and current; None when unmeasured (D5)."""
        self._maybe_reload()
        row = self._rows.get(stable_key)
        if not valid_row(row):
            return None
        parsed = parse_key(stable_key)
        if parsed is None:
            return None
        root, relpath, bank, program = parsed
        font_key = f"{root}/{relpath}"
        actual = font_fingerprint(font)
        if actual is None:
            return None  # not known yet: the safe side, until it is
        meta = self._fonts.get(font_key)
        expected = meta.get("fingerprint") if isinstance(meta, dict) else None
        if expected != actual:
            self._log_once(font_key, "fingerprint",
                           f"{font_key} changed since it was measured (measured {expected}, on disk {actual}); "
                           "its presets play unmeasured until the tool is run again")
            return None
        measured_at = row.get("breath_cc2")
        if is_breath_preset(font, bank, program):
            current = breath_fixed is not None and _finite(measured_at) and measured_at == breath_fixed
        else:
            current = measured_at is None
        if not current:
            self._log_once(font_key, "breath",
                           f"{font_key} {bank}:{program} was measured at CC 2 = {measured_at} but breath status or "
                           f"the CC 2 in force ({breath_fixed}) differs; it plays unmeasured until re-measured")
            return None
        return row

    def has_row(self, stable_key: str) -> bool:
        """The file holds a valid row for the preset, whether or not its font's
        hash is known yet (a trim set now is on top of that calibration)."""
        self._maybe_reload()
        return valid_row(self._rows.get(stable_key))

    def is_calibrated(self, stable_key: str, font: Path, *, breath_fixed: int | None) -> bool:
        return self.entry(stable_key, font, breath_fixed=breath_fixed) is not None

    def gain_db(self, stable_key: str, font: Path, engine_gain: float, *, breath_fixed: int | None) -> float:
        """The row's gain at the engine's gain; 0.0 when unmeasured."""
        if not (engine_gain > 0 and math.isfinite(engine_gain)):
            return 0.0
        row = self.entry(stable_key, font, breath_fixed=breath_fixed)
        return 0.0 if row is None else float(row["gain_db"]) - gain_shift_db(engine_gain)

    def ceiling_db(self, stable_key: str, font: Path, engine_gain: float, *, breath_fixed: int | None) -> float | None:
        """The most gain + trim may be at the engine's gain (the gesture's peak
        at 0 dBTP, `patch_normalization.norm_ceiling_db`); None when unmeasured."""
        if not (engine_gain > 0 and math.isfinite(engine_gain)):
            return None
        row = self.entry(stable_key, font, breath_fixed=breath_fixed)
        if row is None:
            return None
        ceiling = pn.norm_ceiling_db(row, cal_path=CAL_PATH)
        return None if ceiling is None else ceiling - gain_shift_db(engine_gain)


def breath_fixed() -> int | None:
    """The CC 2 an Expr. preset is measured and played at without a breath
    controller: the router's `BREATH_FIXED`, read where it lives. None when the
    router module cannot be imported (an Expr. row then reads as unmeasured)."""
    try:
        import midi_router
    except ImportError:
        scripts = str(Path(__file__).resolve().parent.parent / "scripts")
        if scripts not in sys.path:
            sys.path.insert(0, scripts)
        try:
            import midi_router
        except Exception:
            return None
    value = getattr(midi_router, "BREATH_FIXED", None)
    return value if isinstance(value, int) and not isinstance(value, bool) else None


# --- the level ---------------------------------------------------------------------------------------------------

def cc7_for_level_db(level_db: float) -> int:
    """CC 7 for a level in dB over unity, FluidSynth's law: 100 x 10^(dB / 40)."""
    if level_db == -math.inf or level_db != level_db:
        return 0
    # Held to a range where 10^(dB/40) cannot overflow: CC 7 is 0 or 127 well
    # inside it, so a wild level (a corrupt file) is the top or silence, never
    # an exception in the UI loop.
    level_db = max(-200.0, min(200.0, float(level_db)))
    return max(0, min(127, int(round(UNITY_CC7 * 10 ** (level_db / 40.0)))))


def sampler_level_cc(*, gain_db: float, trim_db: float, ceiling_db: float | None, headroom_db: float,
                     vol_db: float | None, engine_gain: float) -> int:
    """The slot's CC 7. `gain_db` and `ceiling_db` are already at the engine's gain
    (`SamplerCalibration.gain_db`, 0.0 and None when unmeasured); `engine_gain` is
    here only for the engine that runs muted (gain 0), which no CC 7 can unmute.
    The rest is Surge's `stage_db`."""
    if not (engine_gain > 0):
        return 0
    level = pn.stage_db(norm_db=gain_db + trim_db, ceiling_db=ceiling_db, headroom_db=headroom_db, vol_db=vol_db)
    return cc7_for_level_db(level)


def norm_fader_top_db(*, gain_db: float, ceiling_db: float | None, headroom_db: float, vol_db: float | None) -> float:
    """The highest Norm trim that still acts: the lower of the peak ceiling and
    CC 7's own ceiling (127). The second depends on the mode and on Vol, so the
    caller recomputes it on every Vol move and mode switch."""
    vol = 0.0 if vol_db is None else min(0.0, float(vol_db))
    top = CC7_MAX_DB - min(0.0, float(headroom_db)) - vol - float(gain_db)
    if ceiling_db is not None:
        top = min(top, float(ceiling_db) - float(gain_db))
    return min(top, pn.NORM_TRIM_DB_MAX)


def louder_than_today(rows: dict, *, engine_gain: float, headroom_db: float) -> list[tuple[str, float, int]]:
    """(key, dB over today's CC 7, new CC 7) for every measured row that plays
    louder than today's 100 at no trim, for the owner's ear check (A9). The rise
    is bounded by CC 7's ceiling, so it is never above `CC7_MAX_DB`."""
    out = []
    for key, row in rows.items():
        if key == "_fonts" or not valid_row(row):
            continue
        gain = float(row["gain_db"]) - gain_shift_db(engine_gain)
        peaks = [float(v) for v in row["true_peak_unity_dbtp"].values()]
        ceiling = pn.PEAK_CEILING_DBTP - max(peaks) - gain_shift_db(engine_gain)
        cc = sampler_level_cc(gain_db=gain, trim_db=0.0, ceiling_db=ceiling, headroom_db=headroom_db,
                              vol_db=0.0, engine_gain=engine_gain)
        if cc > UNITY_CC7:
            out.append((key, 40.0 * math.log10(cc / UNITY_CC7), cc))
    return sorted(out)
