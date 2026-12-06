"""Per-patch Hold multiplier — scales AEG sustain, decay, and release."""

from __future__ import annotations

import math
import os
import re
from pathlib import Path
from typing import Any

from patch_browser.json_store import atomic_write_json, read_json_dict
from patch_browser.patch_sidecar_store import SidecarKeyMixin

# Multiplier range for the Hold mixer fader (1.0 = patch-as-loaded).
HOLD_MULT_MIN = 0.25
HOLD_MULT_MAX = 4.0
DEFAULT_HOLD_MULT = 1.0

# Tail fader UI: bipolar offset from 1.0× (0 = center). Same ±50 *display range* as Touch, different zero semantics — see docs/TOUCH_PATCH_BROWSER.md §Mixer faders.
HOLD_OFFSET_MIN = -0.50
HOLD_OFFSET_MAX = 0.50
HOLD_OFFSET_SPAN = 0.50
HOLD_OFFSET_CLEAR_EPSILON = 0.01

# Surge OSC amp envelope params are normalized 0..1.
AEG_PARAM_MIN = 0.0
AEG_PARAM_MAX = 1.0

# Scene × stage keys captured at patch load (attack excluded — not part of Hold).
AEG_HOLD_STAGES = ("sustain", "decay", "release")
AEG_HOLD_SCENES = ("a", "b")


def default_hold_path() -> Path:
    env = os.environ.get("MPE_HOLD_FILE", "").strip()
    if env:
        return Path(env).expanduser()
    return Path.home() / ".patch_browser_hold.json"


def osc_aeg_path(scene: str, stage: str) -> str:
    """OSC set path for an amp envelope stage."""
    return f"/param/{scene}/aeg/{stage}"


def iter_hold_osc_paths() -> list[tuple[str, str, str]]:
    """Yield (scene, stage, osc_path) for all Hold-controlled params."""
    out: list[tuple[str, str, str]] = []
    for scene in AEG_HOLD_SCENES:
        for stage in AEG_HOLD_STAGES:
            out.append((scene, stage, osc_aeg_path(scene, stage)))
    return out


def patch_file_signature(patch_path: str | os.PathLike | None) -> list[int] | None:
    """(mtime_ns, size) of the patch file, or None when it cannot be read.

    A baseline is the patch as it is on disk, so it is captured once per
    version of the file: the signature recorded with it says which version.
    """
    if not patch_path:
        return None
    try:
        st = os.stat(patch_path)
    except (OSError, TypeError, ValueError):
        return None
    return [int(st.st_mtime_ns), int(st.st_size)]


#: Surge's envelope-time range for the amp EG's decay and release (`ct_envtime`,
#: `ct_envtime_deformable`, Parameter.cpp): log2 seconds, -8..5. The patch XML
#: holds that plain value; OSC `/param` and `/q/param` use the normalized one,
#: (value - min) / (max - min) (`Parameter::value_to_normalized`). Sustain is
#: `ct_percent`, 0..1, so the same either way.
ENVTIME_MIN = -8.0
ENVTIME_MAX = 5.0

#: One amp-EG stage in the patch XML: scene a or b, envelope 1 (the amp EG; 2
#: is the filter EG), e.g. `<a_env1_release type="2" value="-0.68457" />`.
_AEG_XML_RE = re.compile(rb'<([ab])_env1_(sustain|decay|release)\b[^>]*?\bvalue="([^"]*)"')


def aeg_normalized(stage: str, value: float) -> float:
    """A stage's plain patch-file value as the normalized value OSC uses."""
    if stage != "sustain":
        value = (value - ENVTIME_MIN) / (ENVTIME_MAX - ENVTIME_MIN)
    return max(AEG_PARAM_MIN, min(AEG_PARAM_MAX, value))


def read_patch_aeg_baseline(patch_path: str | os.PathLike | None) -> dict[str, dict[str, float]] | None:
    """The amp EG's sustain, decay and release of both scenes as the patch file
    holds them, normalized as Surge's OSC reports them; None when the file
    cannot be read or lacks any of the six.

    This is the Tail baseline: the patch as authored on disk. A Surge .fxp is a
    binary header, the patch XML, then optional wavetable data; only the XML up
    to `</patch>` is searched. Never Surge's live values, which may still be
    the outgoing patch's, or this patch's already stretched by the Tail.
    """
    if not patch_path:
        return None
    try:
        raw = Path(patch_path).read_bytes()
    except (OSError, TypeError, ValueError):
        return None
    start = raw.find(b"<patch")
    end = raw.find(b"</patch>", start if start >= 0 else 0)
    if start < 0 or end < 0:
        return None
    found: dict[str, dict[str, float]] = {scene: {} for scene in AEG_HOLD_SCENES}
    for match in _AEG_XML_RE.finditer(raw, start, end):
        scene, stage = match.group(1).decode(), match.group(2).decode()
        if stage in found[scene]:
            continue  # the first is the parameter itself
        try:
            value = float(match.group(3))
        except ValueError:
            return None
        if not math.isfinite(value):
            return None
        found[scene][stage] = aeg_normalized(stage, value)
    if any(set(found[scene]) != set(AEG_HOLD_STAGES) for scene in AEG_HOLD_SCENES):
        return None
    return found


def empty_baseline() -> dict[str, dict[str, float]]:
    return {scene: {stage: 0.0 for stage in AEG_HOLD_STAGES} for scene in AEG_HOLD_SCENES}


def effective_aeg_value(baseline: float, mult: float) -> float:
    """Scale a captured baseline by Hold multiplier, clamped to Surge range."""
    return max(AEG_PARAM_MIN, min(AEG_PARAM_MAX, float(baseline) * float(mult)))


def clamp_hold_offset(offset: float) -> float:
    return max(HOLD_OFFSET_MIN, min(HOLD_OFFSET_MAX, float(offset)))


def hold_offset_to_mult(offset: float) -> float:
    """Map bipolar Tail fader position to Hold multiplier (log2, ±2 octaves)."""
    offset = clamp_hold_offset(offset)
    mult = 2.0 ** (offset / HOLD_OFFSET_SPAN * 2.0)
    return max(HOLD_MULT_MIN, min(HOLD_MULT_MAX, mult))


def hold_mult_to_offset(mult: float) -> float:
    """Map stored Hold multiplier to bipolar Tail fader position."""
    mult = max(HOLD_MULT_MIN, min(HOLD_MULT_MAX, float(mult)))
    return clamp_hold_offset(math.log2(mult) * HOLD_OFFSET_SPAN / 2.0)


class PatchHoldStore(SidecarKeyMixin):
    """Persist per-patch AEG baselines and optional user Hold multiplier."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path or default_hold_path()
        self._data: dict[str, dict[str, Any]] = {}
        self.load()

    def load(self) -> None:
        self._data = {}
        if self.path.exists():
            for key, entry in read_json_dict(self.path, label="hold file").items():
                if isinstance(entry, dict):
                    self._data[key] = dict(entry)

    def save(self) -> None:
        atomic_write_json(self.path, self._data)

    def get_entry(
        self,
        patch_name: str,
        *,
        patch_path: str | None = None,
        stable_key: str | None = None,
    ) -> dict[str, Any] | None:
        entry, _key = self._lookup(
            patch_name, patch_path=patch_path, stable_key=stable_key
        )
        return entry

    def get_baseline(
        self,
        patch_name: str,
        *,
        patch_path: str | None = None,
        stable_key: str | None = None,
    ) -> dict[str, dict[str, float]] | None:
        entry = self.get_entry(
            patch_name, patch_path=patch_path, stable_key=stable_key
        )
        if not entry:
            return None
        raw = entry.get("baseline")
        if not isinstance(raw, dict):
            return None
        baseline = empty_baseline()
        ok = False
        for scene in AEG_HOLD_SCENES:
            scene_raw = raw.get(scene)
            if not isinstance(scene_raw, dict):
                continue
            for stage in AEG_HOLD_STAGES:
                val = scene_raw.get(stage)
                if isinstance(val, (int, float)):
                    baseline[scene][stage] = float(val)
                    ok = True
        return baseline if ok else None

    def set_baseline(
        self,
        patch_name: str,
        baseline: dict[str, dict[str, float]],
        *,
        patch_path: str | None = None,
        stable_key: str | None = None,
        source: list[int] | None = None,
    ) -> None:
        """Record the patch's envelope as loaded from disk. ``source`` is the
        file's `patch_file_signature`, so a later load can tell whether the
        file changed since (and only then capture again)."""
        key = self._storage_key(
            patch_name, patch_path=patch_path, stable_key=stable_key
        )
        entry, matched = self._lookup(
            patch_name, patch_path=patch_path, stable_key=stable_key
        )
        entry = dict(entry or {})
        entry["baseline"] = {
            scene: {stage: float(baseline[scene][stage]) for stage in AEG_HOLD_STAGES}
            for scene in AEG_HOLD_SCENES
        }
        if source is not None:
            entry["baseline_source"] = [int(v) for v in source]
        else:
            entry.pop("baseline_source", None)
        if matched and matched != key:
            self._data.pop(matched, None)
        self._data[key] = entry
        self.save()

    def get_baseline_source(
        self,
        patch_name: str,
        *,
        patch_path: str | None = None,
        stable_key: str | None = None,
    ) -> list[int] | None:
        """The file signature the stored baseline was captured from; None for
        a baseline from before signatures were kept."""
        entry = self.get_entry(
            patch_name, patch_path=patch_path, stable_key=stable_key
        )
        raw = (entry or {}).get("baseline_source")
        if isinstance(raw, list) and len(raw) == 2 and all(isinstance(v, int) for v in raw):
            return [int(v) for v in raw]
        return None

    def set_baseline_source(
        self,
        patch_name: str,
        source: list[int],
        *,
        patch_path: str | None = None,
        stable_key: str | None = None,
    ) -> None:
        """Adopt ``source`` for the stored baseline without capturing again
        (a baseline kept from before signatures were recorded)."""
        key = self._storage_key(
            patch_name, patch_path=patch_path, stable_key=stable_key
        )
        entry, matched = self._lookup(
            patch_name, patch_path=patch_path, stable_key=stable_key
        )
        if not entry or "baseline" not in entry:
            return
        entry = dict(entry)
        entry["baseline_source"] = [int(v) for v in source]
        if matched and matched != key:
            self._data.pop(matched, None)
        self._data[key] = entry
        self.save()

    def get_user_hold_mult(
        self,
        patch_name: str,
        *,
        patch_path: str | None = None,
        stable_key: str | None = None,
    ) -> float | None:
        entry = self.get_entry(
            patch_name, patch_path=patch_path, stable_key=stable_key
        )
        if not entry:
            return None
        val = entry.get("user_hold_mult")
        if isinstance(val, (int, float)):
            return float(val)
        return None

    def get_effective_hold_mult(
        self,
        patch_name: str,
        *,
        patch_path: str | None = None,
        stable_key: str | None = None,
    ) -> float:
        user = self.get_user_hold_mult(
            patch_name, patch_path=patch_path, stable_key=stable_key
        )
        if user is None:
            return DEFAULT_HOLD_MULT
        return max(HOLD_MULT_MIN, min(HOLD_MULT_MAX, user))

    def set_user_hold_mult(
        self,
        patch_name: str,
        mult: float,
        *,
        persist: bool = True,
        patch_path: str | None = None,
        stable_key: str | None = None,
    ) -> None:
        key = self._storage_key(
            patch_name, patch_path=patch_path, stable_key=stable_key
        )
        entry, matched = self._lookup(
            patch_name, patch_path=patch_path, stable_key=stable_key
        )
        entry = dict(entry or {})
        entry["user_hold_mult"] = max(HOLD_MULT_MIN, min(HOLD_MULT_MAX, float(mult)))
        if matched and matched != key:
            self._data.pop(matched, None)
        self._data[key] = entry
        if persist:
            self.save()

    def clear_user_hold_mult(
        self,
        patch_name: str,
        *,
        persist: bool = True,
        patch_path: str | None = None,
        stable_key: str | None = None,
    ) -> None:
        entry, key = self._lookup(
            patch_name, patch_path=patch_path, stable_key=stable_key
        )
        if not entry or "user_hold_mult" not in entry or not key:
            return
        entry = dict(entry)
        entry.pop("user_hold_mult", None)
        storage = self._storage_key(
            patch_name, patch_path=patch_path, stable_key=stable_key
        )
        if key != storage:
            self._data.pop(key, None)
        if entry:
            self._data[storage] = entry
        else:
            self._data.pop(storage, None)
        if persist:
            self.save()

    def format_hold_offset(self, offset: float) -> str:
        """Bipolar Tail fader label — 0 at center, ±50 scale."""
        pts = round(clamp_hold_offset(offset) * 100)
        if pts > 0:
            return f"+{pts}"
        return str(pts)
