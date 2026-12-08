"""The top bar's engine slots: one per registered engine the unit has.

`engine_slots` decides how wide they are and each provider what its slot says;
this mixin reads the small state files on change (an mtime stamp, no forks),
lays the slots out beside the looper HUD, draws them, takes the taps, and shows
what a provider answers to a tap or a Settings switch (its toast, its loader).

With no second engine the bar is exactly the old single title block: no slot chrome,
no rects, no tap targets.
"""

from __future__ import annotations

import time
from dataclasses import replace

import pygame

from patch_browser import engine_slots as slots
from patch_browser import engine_switch
from patch_browser import midi_routing
from patch_browser.context_menu import ContextTarget
from patch_browser.engine_provider import LoadWatch, ToggleResult
from patch_browser.geometry import Rect
from patch_browser.rack_home import VIEW_RACK
from patch_browser.touch_ui_constants import (
    HEADER_ITEM_H,
    HEADER_ITEM_INSET,
    LONG_PRESS_S,
    LOOPER_HUD_MIN_W,
    LOOPER_HUD_TITLE_GAP,
    TAP_MOVE_THRESHOLD_PX,
)
from patch_browser.touch_ui_enums import Screen
from patch_browser.ui_text import ellipsize_text

ACTIVE_BG = (0x2A, 0x13, 0x40)
ACTIVE_EDGE = (0xA4, 0x3B, 0xE6)
DIM_BG = (0x1C, 0x1C, 0x1C)
EDGE_W = 2  # drawn inset; 1.5 px rounds up so it reads on the 800x480 panel
SLOT_PAD_X = 8
#: The tab of Sampler B while its font list is open from the Rack's "+".
CHOOSE_TITLE = "Choose preset"
STAT_INTERVAL_S = 0.5


class TouchBrowserEngineSlotsMixin:
    """Mixin — expects TouchPatchBrowser host attributes."""

    def _init_engine_slots(self) -> None:
        self.engine_slot_rects: dict[str, Rect] = {}
        self._tab_font = self.font_md  # what the Rack-on tabs draw their name in
        self._engine_slot_list: list[slots.Slot] = []
        #: What the Patch screen's tabs show: every slot with the Rack off; with
        #: it on, the slots in use plus the slot being browsed (`_tab_slots`).
        self._engine_tab_slots: list[slots.Slot] = []
        self._engine_slot_key = None
        self._engine_slot_checked_at = -1e9
        #: What each engine that opts in (`EngineProvider.playing`) played last.
        self._engine_playing: dict[str, tuple] = {}
        #: The Settings rows engines declare, by engine; laid out by the settings panel.
        self.engine_toggle_rects: dict[str, Rect] = {}
        #: (what is loading, deadline) while an engine loads what a tap asked for.
        self._engine_load: tuple[LoadWatch, float] | None = None
        #: A finger down on a slot tab, until it is lifted (see `_tick_engine_slot_press`).
        self._engine_slot_press: dict | None = None

    # --- state -------------------------------------------------------------

    def _refresh_engine_slots(self, *, force: bool = False, relayout: bool = True) -> None:
        """Rebuild the slot text when something it shows changed. The stat calls
        are throttled; the JSON reads happen only after a stamp moved."""
        now = time.monotonic()
        if not force and now - self._engine_slot_checked_at < STAT_INTERVAL_S:
            return
        self._engine_slot_checked_at = now
        # Before the stamp gate: a font hash landing or a calibration/gain file
        # change moves no slot stamp, and the published level must still follow.
        for provider in self.providers.values():
            level = getattr(provider, "refresh_level", None)
            if level is not None:
                level()
        failure = slots.take_failure()
        if failure:
            self._toast(f"Engine switch failed ({failure})", 4.0)
        from patch_browser.usb_audio_recovery import status_subtitle

        providers = list(self.providers.values())
        off_stamp = engine_switch.off_stamp()
        key = (
            midi_routing.store_stamp(),
            midi_routing.store_stamp(midi_routing.LIVE_DEVICES_FILE),
            status_subtitle() or None,
            off_stamp,
            tuple(p.slot_stamp() for p in providers),
            # A Level move changes no slot text, but the scene dot compares it.
            self.level_pins.stamp() if getattr(self, "level_pins", None) is not None else (),
            # So does an Oct step (and an empty slot shows no Oct: a relayout).
            self.slot_octaves.stamp() if getattr(self, "slot_octaves", None) is not None else (),
        )
        if key == self._engine_slot_key and not force:
            return
        self._engine_slot_key = key
        for provider in providers:
            seen = provider.playing()
            if seen is None:
                continue
            if seen != self._engine_playing.get(provider.engine, seen):
                # A patch loaded (or restored at boot): that engine is what is being played.
                self._set_active_engine(provider.engine)
            self._engine_playing[provider.engine] = seen
        live = midi_routing.read_live_devices()
        hint = status_subtitle() or None
        for switch in self.switches.values():
            switch.refresh(live)
        old = [(s.title, s.subtitle) for s in self._engine_slot_list]
        rack_before = self._rack_slots
        for provider in providers:
            provider.refresh(live)
        self._rack_slots = slots.rack_slots(providers, live)  # after refresh: it reads each slot's font
        self._engine_slot_list = slots.build_slots(providers, live, hint)
        # Only here, after a stamp moved: the scene compare costs nothing per frame.
        self._refresh_scene_modified()
        new = [(s.title, s.subtitle) for s in self._engine_slot_list]
        if self.active_engine not in {s.engine for s in self._engine_slot_list}:
            self._set_active_engine(providers[0].engine)  # this tab's slot is gone: leave it
        elif self.rack_home_on and not self._browsable_slot(self.active_engine):
            # The Sampler was turned off from the Rack (or B emptied while not
            # browsed): the Patch screen's slot is no longer one that can be shown.
            self._set_active_engine(providers[0].engine)
        # With one engine the old bar is untouched: no relayout on a patch
        # change. With more, slot text sets the slot widths, so it relays out.
        if relayout and old != new and (len(old) != len(new) or len(new) > 1):
            self._layout()
        elif relayout and self.home_view == VIEW_RACK and (rack_before != self._rack_slots or old != new):
            self._layout()  # the Rack's cards follow the slots in use and their text
        if relayout:
            self._relayout_if_looper_tab_moved()  # the Looper switch's stamp moved

    def _browsable_slot(self, engine: str) -> bool:
        """With the Rack on: a slot in use, or the Sampler slot the "+" offers
        while its font list is open (it is not in use until a preset is tapped)."""
        if engine in self._rack_slots.engines:
            return True
        return slots.ADD_ENGINE.get(self._rack_slots.add) == engine

    def _tab_slots(self) -> list[slots.Slot]:
        """The Patch screen's tabs (decision 5). Rack off: release 1's, every
        slot, "Off" and "Empty" included. Rack on: the slots in use plus the one
        being browsed; none reads "Off", and the browsed slot that is not in use
        reads "Choose" until a preset is tapped, since "+" is how a slot comes back."""
        if not self.rack_home_on:
            return list(self._engine_slot_list)
        tabs = []
        for slot in self._engine_slot_list:
            if slot.engine in self._rack_slots.engines:
                tabs.append(slot)
            elif slot.engine == self.active_engine and self._browsable_slot(slot.engine):
                tabs.append(replace(slot, title=CHOOSE_TITLE))
        return tabs

    def _set_active_engine(self, engine: str) -> None:
        """The play screen and the navigator follow the engine: the tab's own
        session (folder, selection, scroll) comes back as it was left, and the
        mixer strip and the mod-wheel switch are laid out for it."""
        if engine == self.active_engine:
            return
        self.session.scroll_pixels = float(self.nav_list.scroll_pixels)
        self.active_engine = engine
        self._follow_expanded(engine)
        first_visit = not self.session.categories
        if first_visit:
            self._sync_session_catalog(engine)
        self._layout()
        # Opening a tab for the first time scrolls to its playing row, as the boot restore does.
        self._refresh_lists(scroll_to_selection=first_visit)
        if not first_visit:
            self.nav_list.set_scroll_pixels(self.session.scroll_pixels)

    # --- loading feedback ------------------------------------------------------

    def _begin_engine_load(self, watch: LoadWatch) -> None:
        """The existing loader toast, "Loading <font>" with its dots; the right
        panel is untouched and nothing waits on it."""
        self._engine_load = (watch, time.monotonic() + watch.timeout_s)
        self._start_loader_toast(watch.label)

    def _poll_engine_load(self) -> None:
        """One check a frame while an engine loads; the toast becomes a short
        "Ready" when the engine says it has what was asked (`LoadWatch.ready`)."""
        if self._engine_load is None:
            return
        watch, deadline = self._engine_load
        if watch.ready():
            self._engine_load = None
            self._stop_loader_toast()
            self._toast("Ready", 1.2)
        elif time.monotonic() > deadline:
            self._engine_load = None
            self._stop_loader_toast()
            self._toast(watch.timeout_message, 3.0)

    # --- layout --------------------------------------------------------------

    def _layout_engine_slots(self, right_cursor: int) -> int | None:
        """Place the slots left of `right_cursor`. Returns the x where the
        slots end (the looper HUD starts after it), or None with only one engine."""
        self._refresh_engine_slots(force=True, relayout=False)
        self.engine_slot_rects = {}
        self._engine_tab_slots = self._tab_slots()
        if len(self._engine_tab_slots) < 2 or self.home_view == VIEW_RACK:
            return None  # one engine, or the Rack: no tabs, no tab targets
        x = self.status_title_x
        hud_on = self._looper_tab_on()
        reserve = (LOOPER_HUD_MIN_W + LOOPER_HUD_TITLE_GAP) if hud_on else 0
        # Rack on: a tab is the patch name alone, so only the name sets its width,
        # in the smaller font when the names do not all fit in the bigger one.
        self._tab_font = self.font_md
        pad = SLOT_PAD_X * 2
        room = right_cursor - x - reserve - slots.SLOT_GAP * (len(self._engine_tab_slots) - 1)
        if self.rack_home_on and sum(self.font_md.size(s.title)[0] + pad for s in self._engine_tab_slots) > room:
            self._tab_font = self.font_sm
        naturals = [
            max(self._tab_font.size(s.title)[0], 0 if self.rack_home_on else self.font_xs.size(s.subtitle)[0]) + pad
            for s in self._engine_tab_slots
        ]
        widths = slots.slot_widths(right_cursor - x, naturals, reserve=reserve)
        for slot, w in zip(self._engine_tab_slots, widths):
            self.engine_slot_rects[slot.engine] = Rect(
                x, self.status_rect.y + HEADER_ITEM_INSET, w, HEADER_ITEM_H
            )
            x += w + slots.SLOT_GAP
        return x - slots.SLOT_GAP

    # --- draw ------------------------------------------------------------------

    def _engine_slots_visible(self) -> bool:
        return bool(self.engine_slot_rects)

    def _slot_tab_rects(self) -> list[Rect]:
        """The slot tabs' rects, for drawing between them (no engine named)."""
        return list(self.engine_slot_rects.values())

    def _draw_engine_slots(self) -> None:
        for slot in self._engine_tab_slots:
            rect = self.engine_slot_rects.get(slot.engine)
            if rect is None:
                continue
            active = slot.engine == self.active_engine
            self._draw_tab_face(rect, active)
            inner_w = max(1, rect.w - SLOT_PAD_X * 2)
            title_color = self._tab_text_colour(active, self._slot_accent(slot.engine))
            # Cut with an ellipsis: word-wrapping to one line kept only the words
            # that fit ("Bass" for "Bass Ocarina") and gave no sign of the rest.
            font = self._tab_font if self.rack_home_on else self.font_md
            title = ellipsize_text(font, slot.title, inner_w)
            title_surf = font.render(title, True, title_color)
            if self.rack_home_on:
                # The patch name alone, on one line, centred in the tab: the
                # controllers are the chip on the Patch screen's card.
                self.screen.blit(title_surf, (rect.x + SLOT_PAD_X, rect.centery - title_surf.get_height() // 2))
                continue
            self.screen.blit(title_surf, (rect.x + SLOT_PAD_X, rect.y + 1))
            sub = self._slot_line_text(slot, inner_w)
            self.screen.blit(
                self.font_xs.render(sub, True, self.theme.muted),
                (rect.x + SLOT_PAD_X, rect.y + rect.h - self.font_xs.get_height() - 1),
            )
            label_colour = (
                (self._tab_text_colour(True, self._slot_accent(slot.engine)) if self.theme.soft else ACTIVE_EDGE)
                if active else self.theme.muted
            )
            label = self.font_xs.render(slot.label, True, label_colour)
            if title_surf.get_width() + label.get_width() + SLOT_PAD_X * 3 <= rect.w:
                self.screen.blit(label, (rect.right - SLOT_PAD_X - label.get_width(), rect.y + 3))

    def _slot_line_text(self, slot: slots.Slot, inner_w: int) -> str:
        """The small line. When it ends with the controllers it is shortened from
        the front part, so the controllers, which the line opens the routing
        sheet for, are the last thing to be cut."""
        ctl = slot.controllers
        if not ctl or not slot.subtitle.endswith(ctl):
            return ellipsize_text(self.font_xs, slot.subtitle, inner_w)
        detail = slot.subtitle[: len(slot.subtitle) - len(ctl)].rstrip(" \u00b7")
        tail = f" \u00b7 {ctl}" if detail else ctl
        room = inner_w - self.font_xs.size(tail)[0]
        if not detail or room < 24:
            return ellipsize_text(self.font_xs, ctl, inner_w)
        return ellipsize_text(self.font_xs, detail, room) + tail

    # --- taps ------------------------------------------------------------------

    def _slot_controller_rect(self, engine: str) -> Rect | None:
        """The controller line's target on a tab, release 1 only (Rack off): the
        tab's lower part, below the title. With the Rack on a tab opens nothing
        but itself: the routing sheet is the chip on the Patch screen's card."""
        rect = self.engine_slot_rects.get(engine)
        if rect is None or self.rack_home_on:
            return None
        top = rect.y + self.font_md.get_height() + 2
        return Rect(rect.x, top, rect.w, rect.bottom - top)

    def _controller_line_hit(self, engine: str, pos: tuple[int, int]) -> bool:
        """On the active tab only, and only while the line names controllers."""
        if engine != self.active_engine:
            return False
        slot = next((s for s in self._engine_slot_list if s.engine == engine), None)
        line = self._slot_controller_rect(engine)
        return bool(slot and slot.controllers and line is not None and line.contains(*pos))

    def _engine_slot_hit(self, pos: tuple[int, int]) -> str | None:
        if self._rack_view_up():
            return None  # a card's heading is no target: the X empties a slot
        for engine, rect in self.engine_slot_rects.items():
            if rect.contains(*pos):
                return engine
        return None

    def _engine_slot_tap(self, pos: tuple[int, int]) -> bool:
        """True when the tap landed on a slot (and was handled)."""
        engine = self._engine_slot_hit(pos)
        press, self._engine_slot_press = self._engine_slot_press, None
        if engine is None:
            return False
        if press is not None and press["fired"]:
            return True  # the finger that opened the slot's menu, lifted late: not a tab tap
        if self._controller_line_hit(engine, pos):
            self._open_midi_routing_modal(from_browser=True)
            return True
        self._set_active_engine(engine)
        return True

    # --- long-press on a tab -----------------------------------------------------

    def _engine_slot_pointer_down(self, pos: tuple[int, int]) -> None:
        engine = self._engine_slot_hit(pos)
        self._engine_slot_press = None if engine is None else {
            "engine": engine, "started": time.time(), "origin": pos, "fired": False, "released": False,
        }

    def _engine_slot_pointer_move(self, pos: tuple[int, int]) -> None:
        press = self._engine_slot_press
        if press is not None and not press["fired"]:
            if self._pointer_move_distance(press["origin"], pos) > TAP_MOVE_THRESHOLD_PX:
                self._engine_slot_press = None

    def _engine_slot_pointer_up(self) -> None:
        if self._engine_slot_press is not None:
            self._engine_slot_press["released"] = True

    def _tick_engine_slot_press(self) -> None:
        """A tab held for LONG_PRESS_S opens its menu, if its provider has one
        (`empty_slot`: Sampler B). Any other tab stays a plain tab press."""
        press = self._engine_slot_press
        if press is None or press["fired"] or press["released"]:
            return
        if not self._patch_view_up():
            return  # tabs only: the Rack's cards have the X
        if time.time() - press["started"] < LONG_PRESS_S:
            return
        engine = press["engine"]
        if self.rack_home_on:
            if engine not in slots.SAMPLER_ENGINES:
                return  # Surge has no menu: it cannot be removed
        elif not hasattr(self.providers.get(engine), "empty_slot"):
            return
        press["fired"] = True
        self._open_slot_menu(engine)
        self._ignore_release_of_long_press()

    def _open_slot_menu(self, engine: str | None = None) -> None:
        """A long press on a slot, or the X on a Rack card. With the Rack on it
        opens the empty confirmation (the only action a slot has; the Sampler's
        on/off stays in Settings); with it off, B's tab keeps release 1's one-row
        menu."""
        engine = engine or self.active_engine
        if self.rack_home_on:
            self._open_empty_confirm(engine)
            return
        self._open_context_menu(ContextTarget(kind="slot", category=engine))

    def _slot_menu_title(self, engine: str) -> str:
        slot = next((s for s in self._engine_slot_list if s.engine == engine), None)
        return slot.label.title() if slot else "Slot"

    def _run_slot_action(self, action_id: str, engine: str) -> None:
        """Release 1's menu row (Rack off): empty B."""
        if action_id == "empty_slot":
            self._show_toggle(self.providers[engine].empty_slot())
        self._close_context_menu()

    # --- engine switches (Settings) -----------------------------------------------

    def _engine_toggles(self) -> list:
        """(engine, SettingsToggle) for each engine that has a Settings row: the
        providers', then the tabless switches' (the Looper)."""
        found = ((e.engine, e.settings_toggle()) for e in (*self.providers.values(), *self.switches.values()))
        return [(engine, toggle) for engine, toggle in found if toggle is not None]

    def _toggle_engine(self, engine: str) -> None:
        """A Settings engine row was tapped: the engine switches, the browser
        shows what it answers."""
        toggle = {**self.providers, **self.switches}[engine].settings_toggle()
        if toggle is None:
            return
        self._show_toggle(toggle.toggle())

    def _show_toggle(self, result: ToggleResult) -> None:
        if result.message:
            self._toast(result.message, 3.0 if result.failed else 1.5)
        if result.cancel_load:
            self._engine_load = None
            self._stop_loader_toast()
        if result.load is not None:
            self._begin_engine_load(result.load)
        self._engine_slot_key = None
