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

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from patch_browser.json_store import atomic_write_json, read_json_dict
from patch_browser.patch_fx import PatchFxStore
from patch_browser.patch_hold import PatchHoldStore
from patch_browser.patch_sidecar_store import SidecarKeyMixin

#: Norm's range in dB. FluidSynth's volume is MIDI CC 7 and its top, 127, is
#: `NORM_MAX_DB` above the engine's own default of 100 (`sampler_preset_midi`),
#: so unlike Surge's +/-30 the Sampler's Norm can cut a lot and boost a little.
NORM_MIN_DB = -30.0
NORM_MAX_DB = 4.0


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
    """Each preset's Norm trim in dB; none stored is 0 dB, the engine's default."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path or norm_path()
        self._data: dict[str, dict[str, Any]] = {}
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
        entry, _key = self._lookup(name, patch_path=patch_path, stable_key=stable_key)
        value = (entry or {}).get("trim_db")
        if isinstance(value, bool) or not isinstance(value, (int, float)) or value != value:
            return 0.0
        return max(NORM_MIN_DB, min(NORM_MAX_DB, float(value)))

    def set_trim_db(
        self, name: str, db: float, *, persist: bool = True,
        patch_path: str | None = None, stable_key: str | None = None,
    ) -> None:
        key = self._storage_key(name, patch_path=patch_path, stable_key=stable_key)
        db = max(NORM_MIN_DB, min(NORM_MAX_DB, float(db)))
        if abs(db) < 0.05:
            self._data.pop(key, None)
        else:
            self._data[key] = {"trim_db": db}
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
