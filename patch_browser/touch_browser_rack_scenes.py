"""Rack scenes in the browser: what the Rack plays now, and bringing a scene back.

`rack_scenes` holds the record and the store; this mixin reads the live state
(`_capture_scene_state`) and applies a scene (`_apply_scene`) by doing what the
existing taps do: Surge's patch load, the Sampler's choice files and runtime
font swap (or one restart when it was off), the routing file, the Sampler's
on/off. Nothing here starts a process or polls a file: the store is read once
at UI start, the routing file only when its stamp moved.

Order on load (decision 9), so no wrong sound plays:

  1. checks, with no writes: a load in progress, the memory check (`font_memory.fit`
     with `wait=True`, for the arriving and the held fonts), missing files
  2. Surge's patch, if it differs from the loaded one
  3. both Sampler choice files, A then B
  4. the engine: on to off, off to on (one restart), or one swap request
  5. the routing file, in one write (the router applies presets before routes
     in each cycle, so routes go last)
  6. each slot's Level pin and Oct (a patch swap above cleared the slot's
     old ones; a Sampler pin applies once the slot follows its new preset), then the
     scenes file (`current`, `used`)

A step that fails (Surge's load, a choice write, the engine start or stop,
the routing write) stops the load there: the later steps do not run, the
scene is not made current, and the toast names the step. What was already
written stays; there is no rollback.

Scenes exist on the Rack only: with `MPE_RACK_HOME=0` none of this is reached.
"""

from __future__ import annotations

import time
from pathlib import Path

import pygame

from patch_browser import engine_slots, engine_switch, font_memory, midi_routing, rack_levels
from patch_browser import rack_scenes as rs
from patch_browser import soft_skin
from patch_browser.engine_provider import LoadWatch
from patch_browser.geometry import Rect
from patch_browser.rack_home import (
    SCENES_HEADER_H,
    SCENES_HEADER_Y,
    SCENES_LABEL,
    SCENES_W,
    SCENES_MARGIN,
    VIEW_RACK,
    card_fill,
    expanded_fill,
    scene_tile_rect,
    scenes_content_height,
    scenes_done_rect,
    scenes_viewport,
)
from patch_browser.scroll_widgets import ContentScrollArea
from patch_browser.context_menu import ContextTarget
from patch_browser.touch_ui_constants import LONG_PRESS_S, TAP_MOVE_THRESHOLD_PX
from patch_browser.touch_ui_enums import Screen
from patch_browser.ui_text import ellipsize_text, wrap_text_lines
from patch_browser.ui_theme import INSTRUMENT, accent_tones, soft_tone

#: What the refusal of a tap during a load says, before the font's name.
STILL_LOADING = "Still loading"
#: A save refused: the scenes file is from a newer version (never written over).
NEWER_FILE = "Scenes file is from a newer version"
#: Rename refuses a name another scene already has (Mitch, 2026-12-06).
NAME_TAKEN = "Another scene has that name"
#: Added to a failed step's toast: the load stopped there.
NOT_LOADED = "Scene not loaded"
#: The Scenes screen's words.
SCENES_TITLE = "Scenes"
SCENES_SUBTITLE = "most recently used first"
SAVE_NEW_LABEL = "+ Save current as scene"
REVERT_TITLE = "Revert to {name}?"
REVERT_LINE = "Changes since it was saved will be lost."
REVERT_OK = "Revert"
EMPTY_HINT = "Saves what the Rack plays now."
LOADED_LABEL = "loaded"
SAVED_NEAR_LIMIT = "Saved. Close to the memory limit: it may not load later."
#: A tile's slot lines: what an empty slot and a Sampler that is off read.
EMPTY_SLOT = "\u2014"
SAMPLER_OFF = "off"
#: Tile kinds, in the order they are listed.
TILE_SAVE_NEW, TILE_SCENE = "save_new", "scene"
TILE_PAD = 12
CARET_W = 8
DOT_R = 4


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
        self._scenes_scroll = ContentScrollArea(Rect(0, 0, 0, 0))
        #: A finger down on the Scenes screen: where, on which tile (by its key,
        #: `_scene_tile_key`, never its index: the list can shift mid-press) or
        #: "done" (✓), when.
        self._scenes_press: dict | None = None
        #: The rename prompt: the scene it renames and the text typed so far.
        self._scene_name_target: str | None = None
        self._scene_name_text = ""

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

    #: Which engine plays each Sampler slot (its Level pin is that engine's).
    _SLOT_ENGINES = {engine_slots.SLOT_A: engine_switch.ENGINE_SAMPLER, engine_slots.SLOT_B: engine_slots.ENGINE_SAMPLER_B}

    def _scene_level(self, engine: str, patch_id: str | None) -> float | None:
        """A slot's live Level pin, when it is for the patch the slot plays."""
        pins = getattr(self, "level_pins", None)
        pin = pins.get(engine) if pins is not None and patch_id is not None else None
        return pin.db if pin is not None and rack_levels.same_patch(pin.patch, patch_id) else None

    def _scene_octave(self, engine: str, patch_id: str | None) -> int:
        """A slot's live Oct, when it was set on the patch the slot plays."""
        octaves = getattr(self, "slot_octaves", None)
        return octaves.for_patch(engine, patch_id) if octaves is not None and patch_id is not None else 0

    def _slot_preset(self, slot: str) -> rs.SlotPreset | None:
        sf = engine_slots.effective_soundfont(slot=slot)
        if sf is None:
            return None
        preset = sf.preset
        bank = None if preset is None else preset.bank
        program = None if preset is None else preset.program
        patch_id = rack_levels.sampler_patch_id(sf.path, bank, program)
        level = self._scene_level(self._SLOT_ENGINES[slot], patch_id)
        return rs.SlotPreset(
            str(sf.path),
            bank,
            program,
            preset.name if preset is not None else engine_slots.soundfont_display_name(sf.path),
            level,
            self._scene_octave(self._SLOT_ENGINES[slot], patch_id),
        )

    def _capture_scene_state(self) -> rs.SceneState:
        """What the Rack plays now, in a scene's fields."""
        info = self.surge_session.loaded_patch_info or {}
        surge = None
        if info.get("path"):
            patch_id = rack_levels.surge_patch_id(info["path"])
            level = self._scene_level(engine_switch.ENGINE_SURGE, patch_id)
            surge = rs.SurgePatch(str(info["path"]), info.get("stable_key"),
                                  str(info.get("name") or ""), str(info.get("category") or ""), level,
                                  self._scene_octave(engine_switch.ENGINE_SURGE, patch_id))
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

    def _refresh_scene_modified(self) -> None:
        """The dot: whether the Rack still plays the loaded scene. Called by
        `_refresh_engine_slots` only after one of its stamps moved (the routing
        file, the live devices, the switch, each slot's choice or Surge's
        patch), so it reads nothing on a quiet frame. At boot the first refresh
        compares against `current` from the file (decision 15)."""
        current = self.scene_store.get(self.scene_store.current) if self.rack_home_on else None
        self.scene_modified = current is not None and not rs.matches(current, self._capture_scene_state())

    def _scene_saved_slot(self, engine: str) -> rs.SurgePatch | rs.SlotPreset | None:
        """The loaded scene's entry for `engine`'s slot (its Level pin and Oct),
        when a scene is loaded, it holds that slot, and the slot still plays
        the scene's patch there. None otherwise: a double-tap on Level or Oct
        then goes back to the plain default (`mixer_controls`)."""
        current = self.scene_store.get(self.scene_store.current) if self.rack_home_on else None
        if current is None:
            return None
        want, have = current.state, self._capture_scene_state()
        if engine == engine_switch.ENGINE_SURGE:
            return want.surge if want.surge is not None and rs._same_surge_patch(want.surge, have.surge) else None
        slot = {e: s for s, e in self._SLOT_ENGINES.items()}.get(engine)
        if slot is None or not want.sampler_on:
            return None
        mine, theirs = (want.a, have.a) if slot == engine_slots.SLOT_A else (want.b, have.b)
        return mine if mine is not None and theirs is not None and mine.key() == theirs.key() else None

    # --- bringing a scene back -------------------------------------------------------

    def _scene_load_busy(self) -> str | None:
        """The font still loading (a scene tap is refused until it is in): the
        loader toast's font, a font swap, or a sampler restart not finished
        yet. None when nothing is loading."""
        if self._engine_load is not None:
            label = self._engine_load[0].label
            return label[len("Loading "):] if label.startswith("Loading ") else label
        if engine_slots._swap_running or engine_slots.restart_in_progress():
            return "the Sampler"  # a swap, or a restart (a swap failure falls back to one)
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
        """The memory check on load, judged, never skipped: both the arriving
        fonts and the held ones (what a swap gives back) are estimated with
        `wait=True`, so an sf3 not parsed yet is parsed now (spec step 5 accepts
        the moment it takes; opening the Scenes screen starts these estimates).
        Only the save warning treats an unknown size as no warning."""
        if not fonts:
            return None
        held = list(engine_slots.marker_offsets() or ()) if sampler_running else []
        reason, font = font_memory.fit([Path(f) for f in fonts], free=font_memory.available_bytes(),
                                       held=held, wait=True)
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
        was refused (a load in progress, not enough memory: nothing changed) or
        a step failed (the steps after it did not run, and the scene is not
        current).

        An open card stays open on its slot: the patch a scene loads makes its
        engine "what is being played" in the refresh, which moves the active
        slot and, with it, the open card. A scene is not a pick on a slot."""
        open_card = getattr(self, "rack_expanded", None)
        try:
            return self._apply_scene_steps(scene)
        finally:
            if open_card is not None and self.rack_expanded != open_card:
                if open_card in self._rack_slots.engines:
                    self._expand_slot(open_card)
                elif self.rack_expanded is not None:
                    self._collapse_rack()  # the scene emptied its slot: back to the Rack, not another slot

    def _apply_scene_steps(self, scene: rs.RackScene) -> bool:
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
        if any(midi_routing.normalize_targets(v) is None for v in state.routes.values()):
            self._toast(f"The scene's controller routes cannot be read. {NOT_LOADED}", 3.0)
            return False

        # From here each step runs only when the one before it worked: a failed
        # write stops the load, and the scene is not made current.
        # 2. Surge's patch, only when it differs (the same path: no reload, no blip).
        if surge_row is not None:
            loaded = (self.surge_session.loaded_patch_info or {}).get("path")
            if loaded is None or str(Path(loaded)) != str(Path(surge_row["path"])):
                if not self._load_surge_patch(surge_row):
                    return self._scene_failed(f"Surge did not load {surge_row.get('name') or 'the patch'}")

        # 3 and 4. The Sampler's choices, then the engine.
        if provider is not None:
            samplers = [p for p in (provider, self.providers.get(engine_slots.ENGINE_SAMPLER_B)) if p is not None]
            if state.sampler_on:
                held = set(engine_slots.marker_offsets() or ()) if sampler_was_on else set()
                requested_at = time.time()
                changed, error = engine_slots.apply_choices(
                    choices.get(engine_slots.SLOT_A), choices.get(engine_slots.SLOT_B),
                    sampler_off=not sampler_was_on,
                )
                for p in samplers:
                    p._sf = None  # a choice file may have moved, even on a failure
                if error:
                    return self._scene_failed(error)
                load: LoadWatch | None = None
                if not sampler_was_on:
                    if not engine_slots.restart_sampler():
                        return self._scene_failed("Could not start the sampler")
                    start = [Path(f) for f in fonts] or [provider._start_font()]
                    load = self._scene_load_watch(start, requested_at)
                elif changed:
                    arriving = [Path(f) for f in fonts if f not in held]
                    if arriving:
                        load = self._scene_load_watch(arriving, requested_at)
                for p in samplers:
                    p.off = False
                if load is not None:
                    self._begin_engine_load(load)
            elif sampler_was_on:
                if not engine_slots.stop_sampler():
                    return self._scene_failed("Could not stop the sampler")
                for p in samplers:
                    p.off = True
                self._engine_load = None
                self._stop_loader_toast()

        # 5. The routes, in one write, last.
        if state.routes or state.multi:
            try:
                midi_routing.set_routes(state.routes, state.multi)
            except (OSError, ValueError):
                return self._scene_failed("Could not save the controller routes")

        # 6. The Level pins and each slot's Oct, then the store.
        self._apply_scene_levels(state, surge_row, choices)
        self._apply_scene_octaves(state, surge_row, choices)
        self._scene_mark_used(scene, current=True)

        if missing:
            self._toast("Missing: " + ", ".join(missing), 3.0)
        self._refresh_engine_slots(force=True)
        return True

    def _apply_scene_levels(self, state: rs.SceneState, surge_row: dict | None,
                            choices: dict[str, engine_slots.Choice | None]) -> None:
        """Each slot the scene set takes the scene's Level pin (None: follows
        Norm, which is every slot of a scene saved before Level). A slot the
        scene left alone (Surge's patch not found, a Sampler font that is gone)
        keeps its own. Written to the live pins file once."""
        pins = getattr(self, "level_pins", None)
        if pins is None:
            return
        if surge_row is not None and state.surge is not None:
            provider = self.providers.get(engine_switch.ENGINE_SURGE)
            if provider is not None:
                provider.set_level_pin(rack_levels.surge_patch_id(surge_row["path"]), state.surge.level_db)
        if state.sampler_on and self._scene_sampler_provider() is not None:
            for slot, saved in ((engine_slots.SLOT_A, state.a), (engine_slots.SLOT_B, state.b)):
                provider = self.providers.get(self._SLOT_ENGINES[slot])
                chosen = choices.get(slot)
                if provider is None:
                    continue
                if saved is None:
                    pins.put(provider.engine, None, persist=False)  # emptied: nothing to pin
                elif chosen is not None and str(Path(chosen.font)) == str(Path(saved.font)):
                    patch_id = rack_levels.sampler_patch_id(saved.font, saved.bank, saved.program)
                    provider.set_level_pin(patch_id, saved.level_db)
        pins.save()

    def _apply_scene_octaves(self, state: rs.SceneState, surge_row: dict | None,
                             choices: dict[str, engine_slots.Choice | None]) -> None:
        """Each slot the scene set takes the scene's Oct (0 for a scene saved
        before Oct), on the patch the scene brought in, so the swap that
        follows (a Sampler slot taking its new preset) keeps it. A slot the
        scene left alone keeps its own. Written to the live file once."""
        octaves = getattr(self, "slot_octaves", None)
        if octaves is None:
            return
        if surge_row is not None and state.surge is not None:
            octaves.set(engine_switch.ENGINE_SURGE, state.surge.octave,
                        rack_levels.surge_patch_id(surge_row["path"]), persist=False)
        if state.sampler_on and self._scene_sampler_provider() is not None:
            for slot, saved in ((engine_slots.SLOT_A, state.a), (engine_slots.SLOT_B, state.b)):
                engine, chosen = self._SLOT_ENGINES[slot], choices.get(slot)
                if saved is None:
                    octaves.set(engine, 0, None, persist=False)
                elif chosen is not None and str(Path(chosen.font)) == str(Path(saved.font)):
                    octaves.set(engine, saved.octave,
                                rack_levels.sampler_patch_id(saved.font, saved.bank, saved.program), persist=False)
        octaves.save()

    def _scene_failed(self, what: str) -> bool:
        """A step of a load failed: say which, and stop. What was already
        written stays (no rollback); the scene is not made current and the
        scenes file is not written."""
        self._toast(f"{what}. {NOT_LOADED}", 3.0)
        self._refresh_engine_slots(force=True)
        return False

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

    def _scene_store_locked(self) -> bool:
        """The store was loaded read-only (a newer version's file): say so and
        refuse, before anything in memory changes."""
        if self.scene_store.read_only:
            self._toast(NEWER_FILE, 3.0)
            return True
        return False

    def _save_scene_store(self) -> None:
        try:
            rs.save_store(self.scene_store)
        except rs.StoreReadOnly:
            self._toast(NEWER_FILE, 3.0)
        except OSError as exc:
            self._toast(f"Could not save the scenes ({type(exc).__name__})", 3.0)

    # --- the Scenes screen -----------------------------------------------------------

    def _scene_tiles(self) -> list[tuple[str, rs.RackScene | None]]:
        """The tiles in order: "+ Save current as scene" first, then the scenes,
        most recently used first. Saving over a scene is its long-press menu
        only: a tile for it was one stray tap from losing the saved version."""
        tiles: list[tuple[str, rs.RackScene | None]] = [(TILE_SAVE_NEW, None)]
        tiles.extend((TILE_SCENE, scene) for scene in rs.mru(self.scene_store.scenes))
        return tiles

    def _scenes_viewport(self) -> Rect:
        return scenes_viewport(self.width, self.height)

    def _open_scenes_screen(self) -> None:
        """The Rack bar's Scenes button: the list, opened at the top. The fonts of
        every listed scene, and the fonts the engine holds now, start their
        estimate now (`wait=False`), so a tap rarely waits on an sf3 parse."""
        self._refresh_engine_slots(force=True)
        self._scenes_scroll = ContentScrollArea(self._scenes_viewport())
        self._scenes_scroll.content_height = scenes_content_height(len(self._scene_tiles()))
        self._scenes_press = None
        self._touch_press.cancel()
        warm = [Path(font) for scene in self.scene_store.scenes for font in scene.state.fonts()]
        warm += [Path(font) for font in engine_slots.marker_offsets() or ()]
        for font in dict.fromkeys(warm):
            font_memory.estimate_bytes(font, wait=False)
        self.screen_state = Screen.SCENES

    def _close_scenes_screen(self) -> None:
        self._scenes_press = None
        self._touch_press.cancel()
        self.screen_state = Screen.BROWSER
        self.home_view = VIEW_RACK
        self._layout()

    @staticmethod
    def _scene_tile_key(kind: str, scene: rs.RackScene | None) -> str:
        """A tile's identity: its kind for the save tile, `scene:<id>` for a
        scene. A press holds this, so a tile that moves under the finger (a
        reorder) is not mistaken for another."""
        return f"{TILE_SCENE}:{scene.id}" if kind == TILE_SCENE and scene is not None else kind

    def _scene_tile_by_key(self, key: object) -> tuple[str, rs.RackScene | None] | None:
        """The tile a press's key names, as it is listed now, or None."""
        if not isinstance(key, str):
            return None
        for kind, scene in self._scene_tiles():
            if self._scene_tile_key(kind, scene) == key:
                return kind, scene
        return None

    def _scene_tile_at(self, pos: tuple[int, int]) -> str | None:
        """The key of the tile under `pos`, or None."""
        viewport = self._scenes_viewport()
        if not viewport.contains(*pos):
            return None
        scroll = self._scenes_scroll.scroll_pixels
        for index, (kind, scene) in enumerate(self._scene_tiles()):
            if scene_tile_rect(index, viewport, scroll).contains(*pos):
                return self._scene_tile_key(kind, scene)
        return None

    def _scenes_pointer(self, kind: str, pos: tuple[int, int]) -> None:
        """One press logic for both input paths: a tap acts on finger-up over
        the tile it went down on; a drag scrolls the list. A finger that lands
        while the list still coasts only stops it: no tap, no hold."""
        if kind == "down":
            target: str | None
            if scenes_done_rect(self.width).contains(*pos):
                target = "done"
            elif self._scenes_scroll.is_interacting():
                target = None  # this press stops the fling, and does nothing else
            else:
                target = self._scene_tile_at(pos)
            self._scenes_press = {"target": target, "origin": pos, "started": time.time(), "fired": False}
            if target != "done":
                self._scenes_scroll.viewport = self._scenes_viewport()
                self._scenes_scroll.content_height = scenes_content_height(len(self._scene_tiles()))
                self._scenes_scroll.pointer_down(pos)
            # The highlight is the shared press state's: a tile waits out the press
            # delay inside the list; Done sits outside it and shows at once.
            self._touch_press.set(target, delayed=self._scroll_delays_press(self._scenes_scroll, pos))
            return
        press = self._scenes_press
        if kind == "motion":
            if press is None:
                return
            self._scenes_scroll.pointer_move(pos)
            if self._scenes_scroll.scroll_gesture_active:
                self._touch_press.cancel()  # the press became a scroll: never shown
            if self._pointer_move_distance(press["origin"], pos) > TAP_MOVE_THRESHOLD_PX:
                press["target"] = None  # a drag, not a tap
                self._touch_press.cancel()
            return
        self._scenes_press = None
        scrolled = self._scenes_scroll.pointer_up(pos)
        if press is None or press["fired"] or scrolled:
            self._touch_press.cancel()
            return
        target = press["target"]
        if target == "done":
            self._touch_press.clear()
            if scenes_done_rect(self.width).contains(*pos):
                self._close_scenes_screen()
            return
        if target is not None and self._scene_tile_at(pos) == target:
            self._touch_press.release()  # a quick tap still flashes
            self._scene_tile_tap(target)
        else:
            self._touch_press.cancel()

    def _tick_scenes_screen(self, dt: float) -> bool:
        """The list's momentum, and a scene tile held for LONG_PRESS_S (its
        menu). True while either is in progress (the frame rate stays up)."""
        if self.screen_state != Screen.SCENES:
            return False
        press = self._scenes_press
        if press is not None and not press["fired"] and press["target"] not in (None, "done"):
            if time.time() - press["started"] >= LONG_PRESS_S:
                self._scene_long_press(press)
                return True
        return bool(self._scenes_scroll.tick(dt)) or press is not None

    def _scene_long_press(self, press: dict) -> None:
        """A scene tile held: the shared context menu with its three rows,
        closing back to the Scenes screen. The hold's own lift presses nothing."""
        tile = self._scene_tile_by_key(press["target"])
        if tile is None or tile[0] != TILE_SCENE or tile[1] is None:
            return  # the action tiles have no menu (nor a tile no longer listed)
        press["fired"] = True
        self._touch_press.cancel()
        self._scenes_press = None  # the lift goes to the menu, which ignores it
        self._scenes_scroll.pointer_up(press["origin"])
        scene = tile[1]
        self._open_context_menu(ContextTarget(kind="scene", category=scene.id, folder_name=scene.name),
                                return_screen=Screen.SCENES)
        self._ignore_release_of_long_press()

    def _scenes_beneath(self) -> bool:
        """The overlay up is one of the Scenes screen's own (its long-press menu,
        the rename keyboard, the delete confirmation), drawn over the list."""
        state = self.screen_state
        if state == Screen.SCENE_NAME:
            return True
        if state == Screen.CONTEXT_MENU:
            target = getattr(self, "_context_target", None)
            return target is not None and target.kind == "scene"
        if state == Screen.EMPTY_CONFIRM:
            return getattr(self, "_empty_confirm_return", Screen.BROWSER) == Screen.SCENES
        return False

    # --- the long-press menu: overwrite, rename, delete --------------------------------

    def _run_scene_action(self, action_id: str, scene_id: str) -> None:
        scene = self.scene_store.get(scene_id)
        self._close_context_menu()  # back to the Scenes screen
        if scene is None:
            return
        if action_id == "scene_overwrite":
            self._overwrite_scene(scene)  # picked from a menu: runs at once
        elif action_id == "scene_rename":
            self._open_scene_name_prompt(scene)
        elif action_id == "scene_delete":
            self._open_confirm_popup(f"Delete {scene.name}?", "This can't be undone.", ok_label="Delete",
                                     action=lambda: self._delete_scene(scene.id), return_screen=Screen.SCENES)

    def _delete_scene(self, scene_id: str) -> None:
        """Remove a scene. The loaded one takes the button back to "Scenes ▾"."""
        scene = self.scene_store.get(scene_id)
        if scene is None or self._scene_store_locked() or not self.scene_store.remove(scene_id):
            return
        if self.scene_store.current is None:
            self.scene_modified = False
        self._save_scene_store()
        self._toast(f"Deleted {scene.name}", 1.5)

    def _open_scene_name_prompt(self, scene: rs.RackScene) -> None:
        self._scene_name_target = scene.id
        self._scene_name_text = scene.name
        self._clear_modal_pointer()
        self.screen_state = Screen.SCENE_NAME

    def _draw_scene_name_modal(self) -> None:
        """The looper songs' keyboard prompt, for a scene's name."""
        self._draw_name_entry_modal("Scene name", "Rename this scene", self._scene_name_text, "Save",
                                    prefix="scene:name:")

    def _handle_scene_name_pointer_down(self, pos: tuple[int, int]) -> None:
        self._name_entry_pointer_down(getattr(self, "_name_entry_panel", None), "scene:name:", pos)

    def _handle_scene_name_pointer_up(self, pos: tuple[int, int]) -> None:
        # A tap outside is Back, as the looper's.
        self._name_entry_pointer_up(getattr(self, "_name_entry_panel", None), pos,
                                    apply_hit=self._apply_scene_name_hit, back=self._close_scene_name_prompt)

    def _close_scene_name_prompt(self) -> None:
        self._scene_name_target = None
        self.screen_state = Screen.SCENES

    def _apply_scene_name_hit(self, hit: str) -> None:
        prefix = "scene:name:"
        if not hit.startswith(prefix):
            return
        key = hit[len(prefix):]
        if key == "save":
            name = self._scene_name_text.strip()
            if not name:
                self._toast("Name required", 2.0)  # as the looper's prompt
                return
            scene = self.scene_store.get(self._scene_name_target)
            if any(s.name == name for s in self.scene_store.scenes if scene is None or s.id != scene.id):
                self._toast(NAME_TAKEN, 2.0)  # the keyboard stays open to change it
                return
            if scene is not None and not self._scene_store_locked():
                # A renamed scene keeps its name from now on; its place in the list is unchanged.
                self.scene_store.put(rs.RackScene(scene.id, name, scene.state, False, scene.used))
                self._save_scene_store()
            self._close_scene_name_prompt()
        elif key == "cancel":
            self._close_scene_name_prompt()
        else:
            self._scene_name_text = self._name_entry_typed(self._scene_name_text, key)

    def _scene_tile_tap(self, key: str) -> None:
        tile = self._scene_tile_by_key(key)
        if tile is None:
            return
        kind, scene = tile
        if kind == TILE_SAVE_NEW:
            self._save_current_as_scene()
        elif kind == TILE_SCENE and scene is not None:
            if scene.id == self.scene_store.current and self.scene_modified:
                # Tapping the loaded scene would throw away what changed since
                # its save: ask. Any other scene loads without a question.
                self._open_confirm_popup(REVERT_TITLE.format(name=scene.name), REVERT_LINE,
                                         ok_label=REVERT_OK, action=lambda: self._load_scene_and_close(scene),
                                         return_screen=Screen.SCENES)
                return
            self._load_scene_and_close(scene)

    def _load_scene_and_close(self, scene: rs.RackScene) -> None:
        if self._apply_scene(scene):
            self._close_scenes_screen()

    def _scene_memory_toast(self, state: rs.SceneState, saved: str) -> None:
        """After a save: the one-line warning when the scene's fonts are close
        to the budget (decision 6: saving never refuses), else `saved`."""
        running = self._scene_sampler_provider() is not None and not engine_switch.is_off(engine_switch.ENGINE_SAMPLER)
        held = list(engine_slots.marker_offsets() or ()) if running else []
        headroom = font_memory.margin([Path(f) for f in state.fonts()], free=font_memory.available_bytes(),
                                      held=held, wait=False)
        if font_memory.close_to_limit(headroom):
            self._toast(SAVED_NEAR_LIMIT, 3.5)
        else:
            self._toast(saved, 1.5)

    def _save_current_as_scene(self) -> rs.RackScene | None:
        """"+ Save current as scene": what the Rack plays, auto-named, first in
        the list, and current. None when the store is read-only."""
        if self._scene_store_locked():
            return None
        state = self._capture_scene_state()
        store = self.scene_store
        name = rs.unique_name(rs.auto_name(state), (s.name for s in store.scenes))
        scene = rs.RackScene(store.new_id(), name, state, True, store.take_use())
        store.put(scene)
        store.current = scene.id
        self.scene_modified = False
        self._save_scene_store()
        self._scenes_scroll.content_height = scenes_content_height(len(self._scene_tiles()))
        self._scene_memory_toast(state, f"Saved {name}")
        return scene

    def _overwrite_scene(self, scene: rs.RackScene) -> rs.RackScene | None:
        """The long-press "Overwrite with current": the
        scene takes what the Rack plays now, goes to the top and is the loaded
        scene. An auto-named
        scene is renamed from its new contents; a renamed one keeps its name.
        None when the store is read-only."""
        if self._scene_store_locked():
            return None
        state = self._capture_scene_state()
        store = self.scene_store
        name = scene.name
        if scene.auto_name:
            name = rs.unique_name(rs.auto_name(state), (s.name for s in store.scenes if s.id != scene.id))
        updated = rs.RackScene(scene.id, name, state, scene.auto_name, store.take_use())
        store.put(updated)
        # The Rack plays exactly this scene now: it is the loaded one, with no dot.
        store.current = updated.id
        self.scene_modified = False
        self._save_scene_store()
        self._scene_memory_toast(state, f"Saved {name}")
        return updated

    # --- draw -------------------------------------------------------------------------

    def _scenes_button_text(self) -> str | None:
        """The loaded scene's name, or None when none is loaded ("Scenes ▾")."""
        current = self.scene_store.get(self.scene_store.current)
        return None if current is None else current.name

    def _draw_caret(self, x: int, cy: int, color) -> None:
        half = CARET_W // 2
        pygame.draw.polygon(self.screen, color, [(x, cy - 2), (x + CARET_W, cy - 2), (x + half, cy + half - 2)])

    def _scenes_button_parts(self) -> tuple[str, bool]:
        """What the button holds: its label (the scene's name, or "Scenes") and
        whether the modified dot shows. The caret is always there."""
        name = self._scenes_button_text()
        return (SCENES_LABEL if name is None else name), self._scene_dot_shown()

    @staticmethod
    def _scenes_button_tail_w(dot: bool) -> int:
        """Width after the label: the dot (if shown), the caret and their gaps.
        These are never cut: the label ellipsizes instead."""
        return (6 + DOT_R * 2 if dot else 0) + 6 + CARET_W

    def _scenes_button_natural_w(self) -> int:
        """The width the button wants: label, dot, caret and padding, never
        below the old fixed `SCENES_W`. The layout lets it grow until the Looper
        tab would drop below its minimum."""
        from patch_browser.touch_browser_engine_slots import SLOT_PAD_X

        label, dot = self._scenes_button_parts()
        wanted = self.font_md.size(label)[0] + self._scenes_button_tail_w(dot) + SLOT_PAD_X * 2
        return max(SCENES_W, wanted)

    def _draw_scenes_button(self) -> None:
        """The Rack bar's top left: the label ("Scenes", or the loaded scene's
        name), then the modified dot when anything changed, then the caret. The
        caret and dot are never cut; the name is ellipsized to make room."""
        rect = self.scenes_btn_rect
        if rect.w <= 0:
            return
        from patch_browser.touch_browser_engine_slots import SLOT_PAD_X

        self._draw_tab_face(rect, False, "header:scenes")
        cy = rect.centery
        label, dot = self._scenes_button_parts()
        inner = rect.w - SLOT_PAD_X * 2
        # The soft look's scene name is in the accent's light tone (the mockup's).
        ink = accent_tones(self.theme.accent).text if self.theme.soft else self.theme.text
        text = ellipsize_text(self.font_md, label, max(1, inner - self._scenes_button_tail_w(dot)))
        surf = self.font_md.render(text, True, ink)
        self.screen.blit(surf, (rect.x + SLOT_PAD_X, cy - surf.get_height() // 2))
        x = rect.x + SLOT_PAD_X + surf.get_width()
        if dot:
            pygame.draw.circle(self.screen, self.theme.accent, (x + 6 + DOT_R, cy), DOT_R)
            x += 6 + DOT_R * 2
        self._draw_caret(x + 6, cy, self.theme.muted)

    def _scene_dot_shown(self) -> bool:
        return bool(self.scene_store.current) and self.scene_modified

    def _draw_check(self, rect: Rect, color) -> None:
        cx, cy = rect.centerx, rect.centery
        pygame.draw.lines(self.screen, color, False, [(cx - 9, cy), (cx - 3, cy + 6), (cx + 9, cy - 7)], 3)

    def _draw_dashed_rect(self, rect: Rect, color, dash: int = 8, gap: int = 6, radius: int = 10) -> None:
        """A dashed outline along the straight edges; the corners stay open."""
        x0, x1, y0, y1 = rect.x + radius, rect.right - radius, rect.y + radius, rect.bottom - radius
        x = x0
        while x < x1:
            end = min(x + dash, x1)
            pygame.draw.line(self.screen, color, (x, rect.y), (end, rect.y), 2)
            pygame.draw.line(self.screen, color, (x, rect.bottom - 2), (end, rect.bottom - 2), 2)
            x += dash + gap
        y = y0
        while y < y1:
            end = min(y + dash, y1)
            pygame.draw.line(self.screen, color, (rect.x, y), (rect.x, end), 2)
            pygame.draw.line(self.screen, color, (rect.right - 2, y), (rect.right - 2, end), 2)
            y += dash + gap

    def _name_lines(self, name: str, width: int, max_lines: int) -> list[str]:
        """A name wrapped to `max_lines`, the last line ellipsized when cut."""
        lines = wrap_text_lines(self.font_md, name, width, max_lines=max_lines + 1)
        if len(lines) > max_lines:
            lines = lines[:max_lines]
            lines[-1] = ellipsize_text(self.font_md, lines[-1].rstrip() + "\u2026", width)
        return lines

    def _scene_tile_lines(self, scene: rs.RackScene) -> list[tuple[str, str]]:
        """One line per slot: S, A, B and what it plays."""
        st = scene.state
        surge = (st.surge.name or Path(st.surge.path).stem) if st.surge is not None else EMPTY_SLOT
        if not st.sampler_on:
            return [("S", surge), ("A", SAMPLER_OFF), ("B", SAMPLER_OFF)]
        return [("S", surge),
                ("A", st.a.name if st.a is not None else EMPTY_SLOT),
                ("B", st.b.name if st.b is not None else EMPTY_SLOT)]

    def _draw_scene_tile(self, rect: Rect, kind: str, scene: rs.RackScene | None, pressed: bool) -> None:
        theme = self.theme
        inner_w = rect.w - TILE_PAD * 2
        if kind == TILE_SAVE_NEW:
            if pressed and theme.soft:
                soft_skin.draw_recessed(self.screen, rect, fill=card_fill(theme.bg), radius=14, style=soft_skin.WELL_INSET)
            elif pressed:
                pygame.draw.rect(self.screen, card_fill(theme.bg), rect.pygame_rect, border_radius=10)
            self._draw_dashed_rect(rect, theme.accent if pressed else theme.muted)
            lines = wrap_text_lines(self.font_md, SAVE_NEW_LABEL, inner_w, max_lines=2)
            h = len(lines) * (self.font_md.get_height() + 2)
            y = rect.centery - h // 2
            for line in lines:
                surf = self.font_md.render(line, True, theme.accent if pressed else theme.text)
                self.screen.blit(surf, (rect.centerx - surf.get_width() // 2, y))
                y += self.font_md.get_height() + 2
            return
        loaded = scene is not None and scene.id == self.scene_store.current
        fill = expanded_fill(theme.bg) if loaded else card_fill(theme.bg)
        if theme.soft:  # raised like a Rack card; pressed in under a finger
            if pressed:
                soft_skin.draw_recessed(self.screen, rect, fill=fill, radius=14, style=soft_skin.WELL_INSET)
            else:
                soft_skin.draw_card(self.screen, rect, fill=fill, radius=14)
        else:
            if pressed:
                fill = theme.surface_alt
            pygame.draw.rect(self.screen, fill, rect.pygame_rect, border_radius=10)
        x, y = rect.x + TILE_PAD, rect.y + TILE_PAD
        for line in self._name_lines(scene.name, inner_w, 2):
            surf = self.font_md.render(line, True, theme.text)
            self.screen.blit(surf, (x, y))
            y += surf.get_height() + 2
        y += 6
        label_w = self.font_sm.size("M")[0] + 10
        for label, text in self._scene_tile_lines(scene):
            lab = self.font_sm.render(label, True, theme.muted)
            self.screen.blit(lab, (x, y))
            value = ellipsize_text(self.font_sm, text, max(1, inner_w - label_w))
            dim = text in (EMPTY_SLOT, SAMPLER_OFF)
            self.screen.blit(self.font_sm.render(value, True, theme.muted if dim else theme.text), (x + label_w, y))
            y += self.font_sm.get_height() + 4
        if loaded:
            text = self.font_sm.render(LOADED_LABEL, True, theme.accent)
            ty = rect.bottom - TILE_PAD - text.get_height()
            pygame.draw.circle(self.screen, theme.accent, (x + DOT_R, ty + text.get_height() // 2), DOT_R)
            self.screen.blit(text, (x + DOT_R * 2 + 6, ty))

    def _draw_scenes_screen(self) -> None:
        """The full-screen list over the Rack (decision 12)."""
        self._refresh_engine_slots()  # keeps the dot current
        theme = self.theme
        self.screen.fill(theme.bg)
        title = self.font_md.render(SCENES_TITLE, True, theme.text)
        ty = SCENES_HEADER_Y + (SCENES_HEADER_H - title.get_height()) // 2
        self.screen.blit(title, (SCENES_MARGIN, ty))
        sub = self.font_sm.render(SCENES_SUBTITLE, True, theme.muted)
        self.screen.blit(sub, (SCENES_MARGIN + title.get_width() + 12, ty + title.get_height() - sub.get_height() - 1))
        done = scenes_done_rect(self.width)
        press = self._scenes_press
        pressed = self._touch_press.pressed_id  # the shared state: delayed inside the list
        done_pressed = pressed == "done"
        if theme.soft:
            if done_pressed:  # bare at rest, an icon button; pressed in under a finger
                self._draw_soft_button_face(done, INSTRUMENT.button, pressed=True)
            self._draw_check(done, accent_tones(theme.accent).text if done_pressed else soft_tone("pill_text"))
        else:
            pygame.draw.rect(self.screen, theme.accent if done_pressed else theme.surface_alt, done.pygame_rect,
                             border_radius=8)
            self._draw_check(done, theme.bg if done_pressed else theme.text)

        tiles = self._scene_tiles()
        viewport = self._scenes_viewport()
        self._scenes_scroll.viewport = viewport
        self._scenes_scroll.content_height = scenes_content_height(len(tiles))
        scroll = self._scenes_scroll.scroll_pixels
        clip = self.screen.get_clip()
        self.screen.set_clip(viewport.pygame_rect)
        for index, (kind, scene) in enumerate(tiles):
            rect = scene_tile_rect(index, viewport, scroll)
            if rect.bottom < viewport.y or rect.y > viewport.bottom:
                continue  # only the visible rows are drawn
            self._draw_scene_tile(rect, kind, scene, self._scene_tile_key(kind, scene) == pressed)
        if not self.scene_store.scenes:
            first = scene_tile_rect(len(tiles), viewport, scroll)
            hint = self.font_sm.render(EMPTY_HINT, True, theme.muted)
            self.screen.blit(hint, (first.x + 4, first.centery - hint.get_height() // 2))
        self.screen.set_clip(clip)
        self._draw_scenes_scroll_chrome(viewport)

    def _draw_scenes_scroll_chrome(self, viewport: Rect) -> None:
        """A fade at the bottom edge while more is below, and a thin thumb."""
        scroll = self._scenes_scroll
        content = scroll.content_height
        if content <= viewport.h:
            return
        if scroll.scroll_pixels < content - viewport.h - 1:
            fade_h = 28
            r, g, b = self.theme.bg
            fade = pygame.Surface((viewport.w, fade_h), pygame.SRCALPHA)
            for row in range(fade_h):
                fade.fill((r, g, b, int(255 * row / fade_h)), pygame.Rect(0, row, viewport.w, 1))
            self.screen.blit(fade, (viewport.x, viewport.bottom - fade_h))
        thumb_h = max(24, int(viewport.h * viewport.h / content))
        travel = viewport.h - thumb_h
        top = viewport.y + int(travel * scroll.scroll_pixels / max(1, content - viewport.h))
        pygame.draw.rect(self.screen, self.theme.muted,
                         pygame.Rect(self.width - SCENES_MARGIN // 2 - 2, top, 3, thumb_h), border_radius=2)
