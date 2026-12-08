"""The Sampler's per-preset settings: the same sidecar stores Surge keeps per
patch, in files of their own and keyed by the preset's `stable_key`
(`sampler_items.preset_key`, unique per preset: `path` is only the font).

  fx    which effects are on, their levels, the one depth, the mod-wheel target
        (`patch_fx.PatchFxStore`, as Surge's)
  hold  the Tail multiplier (`patch_hold.PatchHoldStore`, as Surge's)
  norm  the Norm level in dB (`SamplerNormStore`, below)

Surge's own files are never opened here, and a Surge control is never handed
these stores (`mixer_controls`), so neither engine can write the other's
sidecar under the wrong key. Nothing here knows about the engine's MIDI: the
UI-side policy (`sampler_fx_policy`) publishes what these hold.
"""

from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from patch_browser.json_store import atomic_write_json, read_json_dict
from patch_browser.patch_fx import PatchFxStore
from patch_browser.patch_hold import PatchHoldStore
from patch_browser.patch_sidecar_store import SidecarKeyMixin

#: Norm's range in dB: Surge's +/-30, 0 (the calibrated baseline) at the centre.
#: The real top of the fader is per preset (`sampler_calibration.norm_fader_top_db`):
#: the lower of its peak ceiling and CC 7's own (127, about +4.15 dB over unity).
NORM_MIN_DB = -30.0
NORM_MAX_DB = 30.0

#: Marks a trim written since the calibration: plain dB on top of it. A row
#: without the mark, for a preset that now has a calibration, is an old by-ear
#: trim that counted the correction the calibration now makes (`trim_db_legacy`).
TRIM_LAW_KEY = "trim_law"
TRIM_LAW = "fluid-cc7-v1"
LEGACY_KEY = "trim_db_legacy"


def _path(env: str, name: str) -> Path:
    value = os.environ.get(env, "").strip()
    return Path(value).expanduser() if value else Path.home() / name


def fx_path() -> Path:
    return _path("MPE_SAMPLER_PRESET_FX_FILE", ".patch_browser_sampler_preset_fx.json")


def hold_path() -> Path:
    return _path("MPE_SAMPLER_PRESET_HOLD_FILE", ".patch_browser_sampler_preset_hold.json")


def norm_path() -> Path:
    return _path("MPE_SAMPLER_PRESET_NORM_FILE", ".patch_browser_sampler_preset_norm.json")


class SamplerNormStore(SidecarKeyMixin):
    """Each preset's Norm trim in dB; none stored is 0 dB, the calibrated level.

    A trim is on top of the preset's calibration. A trim set by ear before the
    preset had one is migrated once, on the read (D6): the old value moves to
    `trim_db_legacy` and the trim reads 0. `calibrated(stable_key)`, set by the
    provider, says whether the preset now has a valid calibration; without it
    nothing migrates."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path or norm_path()
        self._data: dict[str, dict[str, Any]] = {}
        #: stable_key -> whether that preset has a valid calibration right now.
        self.calibrated = None
        #: stable_key -> whether the calibration file holds a valid row for it,
        #: hash known or not (a trim set meanwhile is on top of it).
        self.has_row = None
        self._migrated: list[dict[str, Any]] = []
        self.load()

    def load(self) -> None:
        self._data = {}
        if self.path.exists():
            for key, entry in read_json_dict(self.path, label="sampler norm file").items():
                if isinstance(entry, dict):
                    self._data[key] = dict(entry)

    def save(self) -> None:
        atomic_write_json(self.path, self._data)

    def get_trim_db(self, name: str, *, patch_path: str | None = None, stable_key: str | None = None) -> float:
        entry, key = self._lookup(name, patch_path=patch_path, stable_key=stable_key)
        if entry is not None and key is not None and self._should_migrate(entry, stable_key):
            entry = self._migrate(key, entry)
        value = (entry or {}).get("trim_db")
        if isinstance(value, bool) or not isinstance(value, (int, float)) or value != value:
            return 0.0
        return max(NORM_MIN_DB, min(NORM_MAX_DB, float(value)))

    def _is_calibrated(self, stable_key: str | None) -> bool:
        if self.calibrated is None or not stable_key:
            return False
        try:
            return bool(self.calibrated(stable_key))
        except Exception:
            return False

    def _has_row(self, stable_key: str | None) -> bool:
        if self.has_row is None or not stable_key:
            return False
        try:
            return bool(self.has_row(stable_key))
        except Exception:
            return False

    def _should_migrate(self, entry: dict[str, Any], stable_key: str | None) -> bool:
        if self.calibrated is None or not stable_key or LEGACY_KEY in entry or TRIM_LAW_KEY in entry:
            return False
        value = entry.get("trim_db")
        if isinstance(value, bool) or not isinstance(value, (int, float)) or value != value or value == 0:
            return False
        return self._is_calibrated(stable_key)

    def _migrate(self, key: str, entry: dict[str, Any]) -> dict[str, Any]:
        """Once per row: the by-ear trim moves to `trim_db_legacy`, the trim is 0."""
        old = float(entry["trim_db"])
        migrated = {LEGACY_KEY: old, TRIM_LAW_KEY: TRIM_LAW}
        self._data[key] = migrated
        print(f"Sampler Norm migrated for {key}: {old} dB -> 0.0 (kept as {LEGACY_KEY})")
        self._migrated.append({"key": key, "old": old, "old_trim_db": old, "new": 0.0})
        try:
            self.save()
            self._write_report()
        except OSError as exc:
            print(f"Warning: could not save the Norm migration ({exc})")
        return migrated

    def _write_report(self) -> None:
        """A dated report beside the Norm store (it survives a reboot, unlike the
        run dir) for the owner's review: key, old trim, new. Each row's old trim
        is also the "got louder because the trim was reset" list."""
        path = self.path.parent / f"sampler-trim-migration-{time.strftime('%Y-%m-%d')}.json"
        try:
            loaded = json.loads(path.read_text())
            rows = loaded if isinstance(loaded, list) else []
        except (OSError, ValueError):
            rows = []
        seen = {r.get("key") for r in rows if isinstance(r, dict)}
        rows += [r for r in self._migrated if r["key"] not in seen]
        atomic_write_json(path, rows)

    def set_trim_db(
        self, name: str, db: float, *, persist: bool = True,
        patch_path: str | None = None, stable_key: str | None = None,
    ) -> None:
        key = self._storage_key(name, patch_path=patch_path, stable_key=stable_key)
        db = max(NORM_MIN_DB, min(NORM_MAX_DB, float(db)))
        old = self._data.get(key) or {}
        legacy = {LEGACY_KEY: old[LEGACY_KEY]} if LEGACY_KEY in old else {}
        # A trim set while the preset is calibrated is on top of that calibration:
        # marked, so a later read never takes it for an old by-ear one.
        # A row already marked keeps its mark, as does one set while the file holds
        # a row for the preset but its font's hash is not known yet.
        marked = TRIM_LAW_KEY in old or bool(legacy) or self._is_calibrated(stable_key) or self._has_row(stable_key)
        mark = {TRIM_LAW_KEY: TRIM_LAW} if marked else {}
        if abs(db) < 0.05:
            if legacy:
                self._data[key] = {**legacy, **mark}  # undo stays possible
            else:
                self._data.pop(key, None)
        else:
            self._data[key] = {"trim_db": db, **mark, **legacy}
        if persist:
            self.save()

    def clear_trim_db(self, name: str, *, persist: bool = True, **kw) -> None:
        self.set_trim_db(name, 0.0, persist=persist, **kw)


@dataclass
class SamplerStores:
    fx: PatchFxStore
    hold: PatchHoldStore
    norm: SamplerNormStore

    @classmethod
    def default(cls) -> "SamplerStores":
        return cls(PatchFxStore(fx_path()), PatchHoldStore(hold_path()), SamplerNormStore(norm_path()))
