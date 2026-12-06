"""Rack scenes in the browser: what the Rack plays now, and bringing a scene back.

`rack_scenes` holds the record and the store; this mixin reads the live state
(`_capture_scene_state`) and applies a scene (`_apply_scene`) by doing what the
existing taps do: Surge's patch load, the Sampler's choice files and runtime
font swap (or one restart when it was off), the routing file, the Sampler's
on/off. Nothing here starts a process or polls a file: the store is read once
at UI start, the routing file only when its stamp moved.

Order on load (decision 9), so no wrong sound plays:

  1. checks, with no writes: a load in progress, the memory check (`font_memory.fit`),
     missing files
  2. Surge's patch, if it differs from the loaded one
  3. both Sampler choice files, A then B
  4. the engine: on to off, off to on (one restart), or one swap request
  5. the routing file, in one write (the router applies presets before routes
     in each cycle, so routes go last)
  6. the scenes file (`current`, `used`)

Scenes exist on the Rack only: with `MPE_RACK_HOME=0` none of this is reached.
"""

from __future__ import annotations

import time
from pathlib import Path

from patch_browser import engine_slots, engine_switch, font_memory, midi_routing
from patch_browser import rack_scenes as rs
from patch_browser.engine_provider import LoadWatch

#: What the refusal of a tap during a load says, before the font's name.
STILL_LOADING = "Still loading"


class TouchBrowserRackScenesMixin:
    """Mixin — expects TouchPatchBrowser host attributes."""

    def _init_rack_scenes(self) -> None:
        #: The scenes, read once; the UI is the only writer.
        self.scene_store = rs.load_store() if self.rack_home_on else rs.SceneStore()
        #: The loaded scene no longer matches what the Rack plays (the dot).
        self.scene_modified = False
        #: (routing stamp, routes, multi): the routing file is read again only
        #: when its stamp moved.
        self._scene_routes_cache: tuple | None = None

    # --- what the Rack plays ---------------------------------------------------------

    def _scene_routes(self) -> tuple[dict, dict]:
        stamp = midi_routing.store_stamp()
        cached = self._scene_routes_cache
        if cached is None or cached[0] != stamp:
            cached = (stamp, midi_routing.load_routes(), midi_routing.load_multi())
            self._scene_routes_cache = cached
        return cached[1], cached[2]

    def _scene_sampler_provider(self):
        provider = self.providers.get(engine_switch.ENGINE_SAMPLER)
        return provider if provider is not None and getattr(provider, "provisioned", False) else None

    @staticmethod
    def _slot_preset(slot: str) -> rs.SlotPreset | None:
        sf = engine_slots.effective_soundfont(slot=slot)
        if sf is None:
            return None
        preset = sf.preset
        return rs.SlotPreset(
            str(sf.path),
            None if preset is None else preset.bank,
            None if preset is None else preset.program,
            preset.name if preset is not None else engine_slots.soundfont_display_name(sf.path),
        )

    def _capture_scene_state(self) -> rs.SceneState:
        """What the Rack plays now, in a scene's fields."""
        info = self.surge_session.loaded_patch_info or {}
        surge = None
        if info.get("path"):
            surge = rs.SurgePatch(str(info["path"]), info.get("stable_key"),
                                  str(info.get("name") or ""), str(info.get("category") or ""))
        on = self._scene_sampler_provider() is not None and not engine_switch.is_off(engine_switch.ENGINE_SAMPLER)
        routes, multi = self._scene_routes()
        return rs.SceneState(
            surge=surge,
            sampler_on=on,
            a=self._slot_preset(engine_slots.SLOT_A) if on else None,
            b=self._slot_preset(engine_slots.SLOT_B) if on else None,
            routes=dict(routes),
            multi=dict(multi),
        ).saved()

    # --- bringing a scene back -------------------------------------------------------

    def _scene_load_busy(self) -> str | None:
        """The font still loading (a scene tap is refused until it is in), or None."""
        if self._engine_load is not None:
            label = self._engine_load[0].label
            return label[len("Loading "):] if label.startswith("Loading ") else label
        if engine_slots._swap_running:
            return "the Sampler"
        return None

    def _scene_surge_target(self, patch: rs.SurgePatch) -> dict | None:
        """The row to load for a scene's Surge patch: by path, else by
        `stable_key` through the scanner's index; None when neither is found."""
        scanner = self.surge_scanner
        if Path(patch.path).is_file():
            found = scanner.get_patch_by_path(patch.path) if scanner is not None else None
            if isinstance(found, dict):
                return found
            return {"name": patch.name or Path(patch.path).stem, "category": patch.category,
                    "path": patch.path, "stable_key": patch.stable_key}
        if patch.stable_key and scanner is not None:
            found = scanner.get_patch_by_stable_key(patch.stable_key)
            if isinstance(found, dict) and found.get("path") and Path(found["path"]).is_file():
                return found
        return None

    @staticmethod
    def _current_choice(slot: str) -> engine_slots.Choice | None:
        """A slot's choice as it stands, to write back unchanged (a scene font
        that is gone leaves its slot as it is). None for an empty slot."""
        if engine_slots.effective_soundfont(slot=slot) is None:
            return None
        chosen = engine_slots.load_choice(slot=slot)
        if chosen is None:  # A with no file plays the default font
            return engine_slots.Choice(engine_slots.default_soundfont())
        return chosen

    def _scene_memory_refusal(self, fonts: list[str], sampler_running: bool) -> str | None:
        if not fonts:
            return None
        held = list(engine_slots.marker_offsets() or ()) if sampler_running else []
        reason, font = font_memory.fit([Path(f) for f in fonts], free=font_memory.available_bytes(),
                                       held=held, wait=False)
        if reason is None or font is None:
            return None
        name = engine_slots.soundfont_display_name(font)
        if reason == font_memory.TOO_LARGE:
            return f"{name} is too large for the memory"
        return f"Not enough memory for {name}"

    def _scene_load_watch(self, fonts: list[Path], requested_at: float) -> LoadWatch:
        marker = engine_slots.ready_path()  # once: the UI asks every frame
        label = engine_slots.soundfont_display_name(fonts[0]) if len(fonts) == 1 else "the Sampler"
        return LoadWatch(
            f"Loading {label}",
            lambda: all(engine_slots.font_ready(f, requested_at, marker) for f in fonts),
            engine_slots.LOAD_TIMEOUT_S,
            "The sampler did not finish loading",
        )

    def _apply_scene(self, scene: rs.RackScene) -> bool:
        """Make the Rack play `scene`, in the order of decision 9. False when it
        was refused (a load in progress, not enough memory): nothing changed."""
        state = scene.state
        busy = self._scene_load_busy()
        if busy:
            self._toast(f"{STILL_LOADING} {busy}", 2.5)
            return False
        provider = self._scene_sampler_provider()
        sampler_was_on = provider is not None and not engine_switch.is_off(engine_switch.ENGINE_SAMPLER)
        missing: list[str] = []
        surge_row = None
        if state.surge is not None:
            surge_row = self._scene_surge_target(state.surge)
            if surge_row is None:
                missing.append(state.surge.name or Path(state.surge.path).stem)
        choices: dict[str, engine_slots.Choice | None] = {}
        fonts: list[str] = []
        if provider is not None and state.sampler_on:
            for slot, saved in ((engine_slots.SLOT_A, state.a), (engine_slots.SLOT_B, state.b)):
                if saved is None:
                    choices[slot] = None
                elif Path(saved.font).is_file():
                    choices[slot] = engine_slots.Choice(Path(saved.font), saved.bank, saved.program)
                    if saved.font not in fonts:
                        fonts.append(saved.font)
                else:
                    missing.append(f"{saved.name or Path(saved.font).stem} font")
                    choices[slot] = self._current_choice(slot)
                    kept = choices[slot]
                    if kept is not None and str(kept.font) not in fonts and Path(kept.font).is_file():
                        fonts.append(str(kept.font))
        refusal = self._scene_memory_refusal(fonts, sampler_was_on)
        if refusal:
            self._toast(refusal, 3.0)
            return False

        # 2. Surge's patch, only when it differs (the same path: no reload, no blip).
        if surge_row is not None:
            loaded = (self.surge_session.loaded_patch_info or {}).get("path")
            if loaded is None or str(Path(loaded)) != str(Path(surge_row["path"])):
                self._load_surge_patch(surge_row)

        # 3 and 4. The Sampler's choices, then the engine.
        load: LoadWatch | None = None
        cancel_load = False
        if provider is not None:
            if state.sampler_on:
                held = set(engine_slots.marker_offsets() or ()) if sampler_was_on else set()
                requested_at = time.time()
                changed, error = engine_slots.apply_choices(
                    choices.get(engine_slots.SLOT_A), choices.get(engine_slots.SLOT_B),
                    sampler_off=not sampler_was_on,
                )
                if error:
                    self._toast(error, 3.0)
                elif not sampler_was_on:
                    if engine_slots.restart_sampler():
                        start = [Path(f) for f in fonts] or [provider._start_font()]
                        load = self._scene_load_watch(start, requested_at)
                    else:
                        self._toast("Could not start the sampler", 3.0)
                elif changed:
                    arriving = [Path(f) for f in fonts if f not in held]
                    if arriving:
                        load = self._scene_load_watch(arriving, requested_at)
                for p in (provider, self.providers.get(engine_slots.ENGINE_SAMPLER_B)):
                    if p is not None:
                        p.off = False
                        p._sf = None
            elif sampler_was_on:
                if engine_slots.stop_sampler():
                    cancel_load = True
                    for p in (provider, self.providers.get(engine_slots.ENGINE_SAMPLER_B)):
                        if p is not None:
                            p.off = True
                else:
                    self._toast("Could not stop the sampler", 3.0)

        # 5. The routes, in one write, last.
        if state.routes or state.multi:
            try:
                midi_routing.set_routes(state.routes, state.multi)
            except (OSError, ValueError):
                self._toast("Could not save the controller routes", 3.0)

        # 6. The store.
        self._scene_mark_used(scene, current=True)

        if cancel_load:
            self._engine_load = None
            self._stop_loader_toast()
        if load is not None:
            self._begin_engine_load(load)
        if missing:
            self._toast("Missing: " + ", ".join(missing), 3.0)
        self._refresh_engine_slots(force=True)
        return True

    # --- the store -------------------------------------------------------------------

    def _scene_mark_used(self, scene: rs.RackScene, *, current: bool) -> rs.RackScene:
        """Give the scene the next use (it goes to the top of the list), make it
        current if asked, and write the store."""
        store = self.scene_store
        updated = rs.RackScene(scene.id, scene.name, scene.state, scene.auto_name, store.take_use())
        store.put(updated)
        if current:
            store.current = updated.id
        self._save_scene_store()
        return updated

    def _save_scene_store(self) -> None:
        try:
            rs.save_store(self.scene_store)
        except OSError as exc:
            self._toast(f"Could not save the scenes ({type(exc).__name__})", 3.0)
