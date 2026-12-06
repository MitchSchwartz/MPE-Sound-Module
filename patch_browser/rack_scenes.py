"""Rack scenes: a whole setup saved under a name, and brought back with one tap.

A scene is what the Rack plays (`SceneState`): Surge's patch, whether the
Sampler is on and, while it is, Sampler A's and B's preset with its font, and
the controller routes with each row's Layer flag. It never holds master Vol,
the looper or fader values: faders are stored per patch already and come back
with the patch.

"Scene" alone already names Surge's scenes A/B and the APC's scene buttons, so
everything here says `rack_scenes` / `RackScene`.

The store is one JSON file, read once at UI start and kept in memory; the UI is
the only writer, so nothing polls it. Version 1:

    {"version": 1, "current": "s7", "next_use": 12, "scenes": [
        {"id": "s7", "name": "Bass Ocarina + Jazz Kit", "auto_name": true, "used": 11,
         "surge": {"path": ..., "stable_key": ..., "name": ..., "category": ...},
         "sampler": {"on": true, "a": {"font": ..., "bank": 128, "program": 25, "name": ...},
                     "b": null},
         "routes": {"Seaboard RISE 2": ["surge"]},
         "multi": {"Seaboard RISE 2": true}}]}

A slot saved empty is null. A scene saved with the Sampler off has `"on":
false` and no slots. Routes are stored normalized, always as lists.

Order is a use counter, not a clock (the Pi's clock can jump at boot before
NTP): `used` takes `next_use` on save, overwrite and load, and the list sorts by
it, highest first.

Pure: no pygame, no engine, no browser. The browser's side is
`touch_browser_rack_scenes`.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Iterable, Mapping

from patch_browser.json_store import atomic_write_json, read_json_dict
from patch_browser.midi_routing import normalize_targets

VERSION = 1
SCENES_FILE_ENV = "MPE_SCENES_FILE"
NAME_JOIN = " + "
#: The name of a scene whose Rack plays nothing nameable (no Surge patch, no preset).
FALLBACK_NAME = "Scene"


def scenes_path() -> Path:
    """`~/.patch_browser_scenes.json`, or `MPE_SCENES_FILE`."""
    override = (os.environ.get(SCENES_FILE_ENV) or "").strip()
    return Path(override) if override else Path.home() / ".patch_browser_scenes.json"


# --- what a scene holds ----------------------------------------------------------

@dataclass(frozen=True)
class SlotPreset:
    """One Sampler slot's preset: its font, bank and program, and the preset's
    name (for the tile and the auto-name)."""

    font: str
    bank: int | None = None
    program: int | None = None
    name: str = ""

    def key(self) -> tuple[str, int | None, int | None]:
        """What `matches` compares: the font as a normalized path, the preset."""
        return (str(Path(self.font)), self.bank, self.program)


@dataclass(frozen=True)
class SurgePatch:
    path: str
    stable_key: str | None = None
    name: str = ""
    category: str = ""


@dataclass(frozen=True)
class SceneState:
    """What the Rack plays: the same fields a scene saves."""

    surge: SurgePatch | None = None
    sampler_on: bool = False
    a: SlotPreset | None = None
    b: SlotPreset | None = None
    routes: Mapping[str, tuple[str, ...]] = field(default_factory=dict)
    multi: Mapping[str, bool] = field(default_factory=dict)

    def saved(self) -> "SceneState":
        """As a scene keeps it: the Sampler off keeps no slots (the Rack shows no
        Sampler slot then, so there is nothing to save for A or B); only true
        Layer flags; routes as tuples in slot order."""
        routes = {k: t for k, v in self.routes.items() for t in (normalize_targets(v),) if t}
        multi = {k: True for k, v in self.multi.items() if v is True}
        if not self.sampler_on:
            return replace(self, a=None, b=None, routes=routes, multi=multi)
        return replace(self, routes=routes, multi=multi)

    def fonts(self) -> list[str]:
        """The fonts this state plays, A's first, each file once."""
        out: list[str] = []
        if self.sampler_on:
            for slot in (self.a, self.b):
                if slot is not None and str(Path(slot.font)) not in out:
                    out.append(str(Path(slot.font)))
        return out


@dataclass(frozen=True)
class RackScene:
    id: str
    name: str
    state: SceneState
    auto_name: bool = True
    used: int = 0


@dataclass
class SceneStore:
    scenes: list[RackScene] = field(default_factory=list)
    current: str | None = None
    next_use: int = 1

    def get(self, scene_id: str | None) -> RackScene | None:
        return next((s for s in self.scenes if s.id == scene_id), None) if scene_id else None

    def put(self, scene: RackScene) -> None:
        """Replace the scene with this id, or add it."""
        for i, have in enumerate(self.scenes):
            if have.id == scene.id:
                self.scenes[i] = scene
                return
        self.scenes.append(scene)

    def remove(self, scene_id: str) -> bool:
        before = len(self.scenes)
        self.scenes = [s for s in self.scenes if s.id != scene_id]
        if self.current == scene_id:
            self.current = None
        return len(self.scenes) != before

    def take_use(self) -> int:
        """The next value of the use counter (save, overwrite, load)."""
        used = self.next_use
        self.next_use += 1
        return used

    def new_id(self) -> str:
        taken = {s.id for s in self.scenes}
        n = 1 + max((int(s.id[1:]) for s in self.scenes if s.id[:1] == "s" and s.id[1:].isdigit()), default=0)
        while f"s{n}" in taken:
            n += 1
        return f"s{n}"


# --- names -------------------------------------------------------------------------

def auto_name(state: SceneState) -> str:
    """The names of what plays, in slot order (Surge, A, B), joined with " + ".
    An empty slot or a Sampler that is off adds nothing."""
    names = []
    if state.surge is not None and state.surge.name:
        names.append(state.surge.name)
    if state.sampler_on:
        for slot in (state.a, state.b):
            if slot is not None and slot.name:
                names.append(slot.name)
    return NAME_JOIN.join(names) or FALLBACK_NAME


def unique_name(name: str, taken: Iterable[str]) -> str:
    """`name`, or `name 2`, `name 3`, ... when it is taken."""
    taken = set(taken)
    if name not in taken:
        return name
    n = 2
    while f"{name} {n}" in taken:
        n += 1
    return f"{name} {n}"


def mru(scenes: Iterable[RackScene]) -> list[RackScene]:
    """Most recently used first."""
    return sorted(scenes, key=lambda s: s.used, reverse=True)


# --- is the Rack the scene ---------------------------------------------------------

def named_devices(scene: RackScene) -> set[str]:
    """The controllers a scene names: its routes and its Layer flags."""
    return set(scene.state.routes) | set(scene.state.multi)


def matches(scene: RackScene, state: SceneState) -> bool:
    """The Rack plays `scene` (decision 6): Surge's patch path; the Sampler on or
    off; with it on, A's and B's font, bank and program, or empty; the routes and
    Layer flags of the devices the scene names. Faders, master Vol, the looper,
    and devices the scene does not name are not compared. A scene saved with
    no Surge patch asks nothing of Surge (loading it leaves Surge as it is),
    so whatever Surge plays matches it."""
    want, have = scene.state, state.saved()
    if want.surge is not None:
        have_path = None if have.surge is None else str(Path(have.surge.path))
        if str(Path(want.surge.path)) != have_path:
            return False
    if want.sampler_on != have.sampler_on:
        return False
    if want.sampler_on:
        for mine, theirs in ((want.a, have.a), (want.b, have.b)):
            if (None if mine is None else mine.key()) != (None if theirs is None else theirs.key()):
                return False
    for key in named_devices(scene):
        if want.routes.get(key) != have.routes.get(key):
            return False
        if bool(want.multi.get(key)) != bool(have.multi.get(key)):
            return False
    return True


# --- the file ----------------------------------------------------------------------

def _int_or_none(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _slot_from(raw: object) -> SlotPreset | None:
    if raw is None:
        return None
    if not isinstance(raw, dict) or not isinstance(raw.get("font"), str) or not raw["font"]:
        raise ValueError("bad slot")
    return SlotPreset(raw["font"], _int_or_none(raw.get("bank")), _int_or_none(raw.get("program")),
                      str(raw.get("name") or ""))


def _slot_to(slot: SlotPreset | None) -> dict | None:
    if slot is None:
        return None
    return {"font": slot.font, "bank": slot.bank, "program": slot.program, "name": slot.name}


def _surge_from(raw: object) -> SurgePatch | None:
    if raw is None:
        return None
    if not isinstance(raw, dict) or not isinstance(raw.get("path"), str) or not raw["path"]:
        raise ValueError("bad surge patch")
    key = raw.get("stable_key")
    return SurgePatch(raw["path"], key if isinstance(key, str) else None,
                      str(raw.get("name") or ""), str(raw.get("category") or ""))


def _surge_to(patch: SurgePatch | None) -> dict | None:
    if patch is None:
        return None
    return {"path": patch.path, "stable_key": patch.stable_key, "name": patch.name, "category": patch.category}


def scene_from_dict(raw: object) -> RackScene:
    """One scene from the file; ValueError when it is not one."""
    if not isinstance(raw, dict):
        raise ValueError("not an object")
    scene_id, name = raw.get("id"), raw.get("name")
    if not isinstance(scene_id, str) or not scene_id or not isinstance(name, str) or not name.strip():
        raise ValueError("no id or name")
    sampler = raw.get("sampler") or {}
    if not isinstance(sampler, dict):
        raise ValueError("bad sampler")
    on = sampler.get("on") is True
    routes_raw = raw.get("routes") or {}
    multi_raw = raw.get("multi") or {}
    if not isinstance(routes_raw, dict) or not isinstance(multi_raw, dict):
        raise ValueError("bad routes")
    routes = {k: t for k, v in routes_raw.items() if isinstance(k, str) for t in (normalize_targets(v),) if t}
    multi = {k: True for k, v in multi_raw.items() if isinstance(k, str) and v is True}
    state = SceneState(
        surge=_surge_from(raw.get("surge")),
        sampler_on=on,
        a=_slot_from(sampler.get("a")) if on else None,
        b=_slot_from(sampler.get("b")) if on else None,
        routes=routes,
        multi=multi,
    )
    return RackScene(scene_id, name, state, raw.get("auto_name") is not False, _int_or_none(raw.get("used")) or 0)


def scene_to_dict(scene: RackScene) -> dict:
    state = scene.state.saved()
    sampler: dict[str, object] = {"on": state.sampler_on}
    if state.sampler_on:
        sampler["a"] = _slot_to(state.a)
        sampler["b"] = _slot_to(state.b)
    return {
        "id": scene.id,
        "name": scene.name,
        "auto_name": scene.auto_name,
        "used": scene.used,
        "surge": _surge_to(state.surge),
        "sampler": sampler,
        "routes": {k: list(v) for k, v in state.routes.items()},
        "multi": dict(state.multi),
    }


def load_store(path: Path | None = None) -> SceneStore:
    """The scenes file. A missing, corrupt or unknown-version file is an empty
    store; one bad scene is skipped, the others kept."""
    raw = read_json_dict(path or scenes_path(), label="Rack scenes")
    if raw.get("version", VERSION) != VERSION or not isinstance(raw.get("scenes", []), list):
        return SceneStore()
    scenes: list[RackScene] = []
    for item in raw.get("scenes", []):
        try:
            scene = scene_from_dict(item)
        except ValueError:
            continue
        if all(s.id != scene.id for s in scenes):
            scenes.append(scene)
    current = raw.get("current")
    current = current if isinstance(current, str) and any(s.id == current for s in scenes) else None
    next_use = _int_or_none(raw.get("next_use")) or 1
    next_use = max(next_use, 1 + max((s.used for s in scenes), default=0))
    return SceneStore(scenes, current, next_use)


def save_store(store: SceneStore, path: Path | None = None) -> None:
    """Write the whole store, atomically (temp file + rename)."""
    atomic_write_json(path or scenes_path(), {
        "version": VERSION,
        "current": store.current,
        "next_use": store.next_use,
        "scenes": [scene_to_dict(s) for s in store.scenes],
    }, sort_keys=False)
