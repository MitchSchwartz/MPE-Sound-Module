"""Each slot's Level pin: the slot's own output level, set by its Level fader.

Norm is per patch and permanent. Level is per slot and belongs to the setup:
untouched it follows the patch's Norm; moved, it is pinned, and the pin is the
slot's total gain in dB (what Norm's total, calibration plus user trim, would
be). A pin carries the patch it was set on, so it applies to that patch only:
a slot that plays anything else follows Norm (a patch swap clears it).

The live pins survive a restart in their own file,
`~/.patch_browser_rack_levels.json` (or `MPE_RACK_LEVELS_FILE`), beside the
other live Rack state and never in the per-patch normalization store:

    {"version": 1, "pins": {"surge": {"level_db": -4.5, "patch": "/p/Lead.fxp"}}}

Keys are engine ids (`engine_switch.ENGINE_SURGE`, `ENGINE_SAMPLER`,
`ENGINE_SAMPLER_B`). A Surge pin's patch is its file path; a Sampler pin's is
the preset key the router uses (`<font key>@<bank>:<program>`).

Read once at UI start; the UI is the only writer, and it writes at the end of a
drag, on a patch swap and on a scene load, never per frame.
"""

from __future__ import annotations

import json
import math
import os
from dataclasses import dataclass
from pathlib import Path

from patch_browser.json_store import atomic_write_json

VERSION = 1
LEVELS_FILE_ENV = "MPE_RACK_LEVELS_FILE"
#: The Level fader's travel around Norm, in dB: Norm's own (+/-30).
LEVEL_MIN_DB = -30.0
LEVEL_MAX_DB = 30.0
#: Two pins this close are the same level (the scene compare).
SAME_LEVEL_DB = 0.05


def levels_path() -> Path:
    override = (os.environ.get(LEVELS_FILE_ENV) or "").strip()
    return Path(override) if override else Path.home() / ".patch_browser_rack_levels.json"


def finite_db(value: object) -> float | None:
    """A level read from a file: a finite number, else None (follows Norm)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    value = float(value)
    return value if math.isfinite(value) else None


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
    db: float
    patch: str


class LevelPins:
    """The live pins by engine. `path=None` keeps them in memory only (a provider
    built outside the UI, a test)."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path
        self._pins: dict[str, LevelPin] = {}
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

    def stamp(self) -> tuple:
        """What changes whenever a pin does (the scene dot's refresh key)."""
        return tuple(sorted((k, round(v.db, 3), v.patch) for k, v in self._pins.items()))

    def save(self) -> None:
        if self.path is None:
            return
        data = {"version": VERSION,
                "pins": {k: {"level_db": round(v.db, 3), "patch": v.patch} for k, v in sorted(self._pins.items())}}
        try:
            atomic_write_json(self.path, data, sort_keys=False)
        except OSError as exc:
            print(f"Warning: could not save the Rack levels {self.path}: {exc}")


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
                out[engine] = LevelPin(db, patch)
    return out
