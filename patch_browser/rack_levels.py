"""Each slot's Level pin: the slot's own output level, set by its Level fader.

Norm is per patch and permanent. Level is per slot and belongs to the setup:
untouched it follows the patch's Norm; moved, it is pinned, and the pin is the
slot's total gain in dB (what Norm's total, calibration plus user trim, would
be). A pin carries the patch it was set on, so it applies to that patch only:
a slot that plays anything else follows Norm (a patch swap clears it).

The live pins survive a restart in their own file,
`~/.patch_browser_rack_levels.json` (or `MPE_RACK_LEVELS_FILE`), beside the
other live Rack state and never in the per-patch normalization store:

    {"version": 1, "pins": {"surge": {"level_db": -4.5, "patch": "/p/Lead.fxp", "limit_db": 0.0}}}

Keys are engine ids (`engine_switch.ENGINE_SURGE`, `ENGINE_SAMPLER`,
`ENGINE_SAMPLER_B`). A Surge pin's patch is its file path; a Sampler pin's is
the preset key the router uses (`<font key>@<bank>:<program>`).

A pin never adds a boost Norm itself would not give. With a peak ceiling
measured, the ceiling holds it. With none (an uncalibrated patch, a stale entry,
normalization off), it is held to its `limit_db`: the louder of 0 dB (as
authored) and Norm's level the first time the pin played without a ceiling.
The limit is fixed then and stored with the pin, so a later Norm move cannot
move a pinned slot, and a pin can never be louder than what was already heard
(`capped`).

Read once at UI start; the UI is the only writer, and it writes at the end of a
drag, on a patch swap and on a scene load, never per frame.
"""

from __future__ import annotations

import json
import math
import os
from dataclasses import dataclass, replace
from pathlib import Path

from patch_browser.json_store import atomic_write_json

VERSION = 1
LEVELS_FILE_ENV = "MPE_RACK_LEVELS_FILE"
#: The Level fader's travel around Norm, in dB: Norm's own (+/-30).
LEVEL_MIN_DB = -30.0
LEVEL_MAX_DB = 30.0
#: Two pins this close are the same level (the scene compare).
SAME_LEVEL_DB = 0.05
#: The range a stored pin can hold, in total dB: Norm's own travel around the
#: calibration plus the fader's around Norm. Anything a file says beyond it is
#: brought back to it, so no number read from disk can overflow the level maths.
PIN_MIN_DB = LEVEL_MIN_DB * 2
PIN_MAX_DB = LEVEL_MAX_DB * 2


def levels_path() -> Path:
    override = (os.environ.get(LEVELS_FILE_ENV) or "").strip()
    return Path(override) if override else Path.home() / ".patch_browser_rack_levels.json"


def finite_db(value: object) -> float | None:
    """A level read from a file: a finite number held to PIN_MIN_DB..PIN_MAX_DB,
    else None (follows Norm)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    value = float(value)
    return max(PIN_MIN_DB, min(PIN_MAX_DB, value)) if math.isfinite(value) else None


def capped(db: float, ceiling_db: float | None, limit_db: float | None) -> float:
    """The level a pin plays at: under the peak ceiling when one is measured,
    else under its fixed limit (0 dB, as authored, until the limit is fixed)."""
    if ceiling_db is not None:
        return min(float(db), float(ceiling_db))
    return min(float(db), 0.0 if limit_db is None else float(limit_db))


def same_patch(a: object, b: object) -> bool:
    """Two pin patch ids name the same patch: compared as normalized paths, as
    the loader compares Surge's (a Sampler id is a path with `@bank:program`)."""
    if not a or not b:
        return False
    return os.path.normpath(str(a)) == os.path.normpath(str(b))


def same_level(a: float | None, b: float | None) -> bool:
    """Unpinned equals unpinned; two pins are equal within SAME_LEVEL_DB."""
    if a is None or b is None:
        return a is None and b is None
    return abs(float(a) - float(b)) < SAME_LEVEL_DB


def surge_patch_id(path: object) -> str | None:
    """A Surge pin's patch: its file, normalized (the loader compares the whole path)."""
    return os.path.normpath(str(path)) if path else None


def sampler_patch_id(font: object, bank: object, program: object) -> str | None:
    """A Sampler pin's patch: the router's preset key, `<font key>@<bank>:<program>`."""
    from patch_browser import engine_slots

    try:
        return f"{engine_slots.font_key(font)}@{int(bank)}:{int(program)}"
    except (TypeError, ValueError):
        return None


@dataclass(frozen=True)
class LevelPin:
    """`db` is the slot's total; `limit_db` the no-ceiling cap, None until the
    pin first plays without a ceiling (see the module docstring)."""

    db: float
    patch: str
    limit_db: float | None = None

    def __post_init__(self) -> None:
        db = finite_db(self.db)
        if db is None:
            raise ValueError(f"not a level: {self.db!r}")
        object.__setattr__(self, "db", db)
        object.__setattr__(self, "limit_db", finite_db(self.limit_db))


class LevelPins:
    """The live pins by engine. `path=None` keeps them in memory only (a provider
    built outside the UI, a test)."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path
        self._pins: dict[str, LevelPin] = {}
        self._unsaved = False
        if path is not None:
            self._pins = _read(path)

    @classmethod
    def default(cls) -> "LevelPins":
        return cls(levels_path())

    def get(self, engine: str) -> LevelPin | None:
        return self._pins.get(engine)

    def put(self, engine: str, pin: LevelPin | None, *, persist: bool = True) -> bool:
        """Set or clear one slot's pin. True when it changed."""
        before = self._pins.get(engine)
        if pin is None:
            self._pins.pop(engine, None)
        else:
            self._pins[engine] = pin
        changed = before != pin
        if changed and persist:
            self.save()
        return changed

    def pin(self, engine: str, db: float | None, patch: str | None, *, persist: bool = True) -> bool:
        """Pin `engine` at `db` on `patch` (None: unpin). A move on the patch
        already pinned keeps its fixed limit; a pin on another patch starts
        without one. A level that is not a number is ignored."""
        if patch is None:
            return False
        if db is None:
            return self.put(engine, None, persist=persist)
        value = finite_db(db)
        if value is None:
            return False
        before = self._pins.get(engine)
        limit = before.limit_db if before is not None and same_patch(before.patch, patch) else None
        return self.put(engine, LevelPin(value, patch, limit), persist=persist)

    def fix_limit(self, engine: str, pin: LevelPin, limit_db: float) -> LevelPin:
        """The pin plays without a ceiling for the first time: fix its limit at
        `limit_db`. The pin's own level is kept: `capped` holds it under the
        limit at play time, so a ceiling that comes back (a font still being
        fingerprinted, normalization switched back on) plays the pin as set.
        Not written here (this can be the first frame of a drag): the next save
        takes it, or `flush`."""
        limit = finite_db(limit_db)
        limit = 0.0 if limit is None else limit
        fixed = replace(pin, limit_db=limit)
        if self.put(engine, fixed, persist=False):
            self._unsaved = True
        return fixed

    def flush(self) -> None:
        """Write a limit fixed since the last save (once; nothing to do after)."""
        if self._unsaved:
            self.save()

    def stamp(self) -> tuple:
        """What changes whenever a pin does (the scene dot's refresh key)."""
        return tuple(sorted((k, round(v.db, 3), v.patch, v.limit_db) for k, v in self._pins.items()))

    def save(self) -> None:
        self._unsaved = False
        if self.path is None:
            return
        data = {"version": VERSION,
                "pins": {k: _pin_to(v) for k, v in sorted(self._pins.items())}}
        try:
            atomic_write_json(self.path, data, sort_keys=False)
        except OSError as exc:
            print(f"Warning: could not save the Rack levels {self.path}: {exc}")


def _pin_to(pin: LevelPin) -> dict:
    out = {"level_db": round(pin.db, 3), "patch": pin.patch}
    if pin.limit_db is not None:
        out["limit_db"] = round(pin.limit_db, 3)
    return out


def _read(path: Path) -> dict[str, LevelPin]:
    """The pins in the file; anything unreadable is no pin (every slot follows Norm)."""
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as exc:
        print(f"Warning: could not read the Rack levels {path}: {exc}")
        return {}
    pins = raw.get("pins") if isinstance(raw, dict) and raw.get("version", VERSION) == VERSION else None
    out: dict[str, LevelPin] = {}
    if isinstance(pins, dict):
        for engine, item in pins.items():
            if not isinstance(engine, str) or not isinstance(item, dict):
                continue
            db, patch = finite_db(item.get("level_db")), item.get("patch")
            if db is not None and isinstance(patch, str) and patch:
                limit = finite_db(item.get("limit_db"))
                # A limit is Norm's level when it was fixed, so it is never above
                # Norm's own top; a hand-edited file gets no more than that.
                if limit is not None:
                    limit = min(limit, LEVEL_MAX_DB)
                out[engine] = LevelPin(db, patch, limit)
    return out
