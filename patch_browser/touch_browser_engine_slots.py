"""The top bar's engine slots: Surge and, when the unit has one, the sampler.

`engine_slots` decides what they say and how wide they are; this mixin reads
the three small state files on change (an mtime stamp, no forks), lays the
slots out beside the looper HUD, draws them and takes the taps.

With no sampler the bar is exactly the old single title block: no slot chrome,
no rects, no tap targets.
"""

from __future__ import annotations

import time
from pathlib import Path

import pygame

from patch_browser import engine_slots as slots
from patch_browser import engine_switch
from patch_browser import midi_routing
from patch_browser.geometry import Rect
from patch_browser.sampler_items import is_sampler_item
from patch_browser.soundfont_presets import Preset
from patch_browser.touch_ui_constants import (
    LOOPER_HUD_MIN_W,
    LOOPER_HUD_TITLE_GAP,
)
from patch_browser.ui_text import wrap_text_lines

ACTIVE_BG = (0x2A, 0x13, 0x40)
ACTIVE_EDGE = (0xA4, 0x3B, 0xE6)
DIM_BG = (0x1C, 0x1C, 0x1C)
EDGE_W = 2  # drawn inset; 1.5 px rounds up so it reads on the 800x480 panel
SLOT_PAD_X = 8
STAT_INTERVAL_S = 0.5


class TouchBrowserEngineSlotsMixin:
    """Mixin — expects TouchPatchBrowser host attributes."""

    def _init_engine_slots(self) -> None:
        self.engine_slot_rects: dict[str, Rect] = {}
        self._engine_slot_list: list[slots.Slot] = []
        self._engine_slot_key = None
        self._engine_slot_checked_at = -1e9
        self._engine_slot_patch = None
        # The owner's Off switches, from the file the unit gates read: correct
        # from the first frame after boot or a UI restart.
        self.sampler_off = engine_switch.is_off(engine_switch.ENGINE_SAMPLER)
        #: The unit has a sampler at all (the router's published answer): Settings
        #: shows its switch only then.
        self.sampler_provisioned = False
        #: (font, wall-clock request time, deadline) while a font is loading.
        self._font_load: tuple[Path, float, float] | None = None
        self.looper_off = engine_switch.is_off(engine_switch.ENGINE_LOOPER)
        self._engine_off_stamp = engine_switch.off_stamp()

    # --- state -------------------------------------------------------------

    def _engine_slot_inputs(self):
        from patch_browser.usb_audio_recovery import status_subtitle

        info = self.surge_session.loaded_patch_info or None
        live = midi_routing.read_live_devices()
        return info, live, slots.effective_soundfont(), status_subtitle() or None

    def _refresh_engine_slots(self, *, force: bool = False, relayout: bool = True) -> None:
        """Rebuild the slot text when something it shows changed. The stat calls
        are throttled; the JSON reads happen only after a stamp moved."""
        now = time.monotonic()
        if not force and now - self._engine_slot_checked_at < STAT_INTERVAL_S:
            return
        self._engine_slot_checked_at = now
        failure = slots.take_failure()
        if failure:
            self._toast(f"Engine switch failed ({failure})", 4.0)
        info = self.surge_session.loaded_patch_info or {}
        from patch_browser.usb_audio_recovery import status_subtitle

        key = (
            midi_routing.store_stamp(),
            midi_routing.store_stamp(midi_routing.LIVE_DEVICES_FILE),
            slots.choice_stamp(),
            info.get("name"),
            info.get("category"),
            status_subtitle() or None,
            engine_switch.off_stamp(),
        )
        if key == self._engine_slot_key and not force:
            return
        self._engine_slot_key = key
        if key[-1] != self._engine_off_stamp:
            self._engine_off_stamp = key[-1]
            self.sampler_off = engine_switch.is_off(engine_switch.ENGINE_SAMPLER)
            self.looper_off = engine_switch.is_off(engine_switch.ENGINE_LOOPER)
        patch = (info.get("name"), info.get("category"), info.get("path"))
        if patch != self._engine_slot_patch:
            # A patch loaded (or restored at boot): Surge is what is being played.
            seen_before = self._engine_slot_patch is not None
            self._engine_slot_patch = patch
            if seen_before:
                self._set_active_engine(slots.ENGINE_SURGE)
        info, live, sf, hint = self._engine_slot_inputs()
        old = [(s.title, s.subtitle) for s in self._engine_slot_list]
        self.sampler_provisioned = bool(live.sampler_provisioned)
        self._engine_slot_list = slots.build_slots(info, live, sf, hint, self.sampler_off)
        if live.sampler_provisioned:
            self.providers[slots.ENGINE_SAMPLER].follow(sf)
        new = [(s.title, s.subtitle) for s in self._engine_slot_list]
        if len(new) < 2 and self.active_engine != slots.ENGINE_SURGE:
            self._set_active_engine(slots.ENGINE_SURGE)  # the Sampler slot is gone: leave its tab
        # Without a sampler the old bar is untouched: no relayout on a patch
        # change. With one, slot text sets the slot widths, so it relays out.
        if relayout and old != new and (len(old) != len(new) or len(new) > 1):
            self._layout()

    def _set_active_engine(self, engine: str) -> None:
        """The play screen and the navigator follow the engine: the tab's own
        session (folder, selection, scroll) comes back as it was left, and the
        mixer strip and the mod-wheel switch are laid out for it."""
        if engine == self.active_engine:
            return
        self.session.scroll_pixels = float(self.nav_list.scroll_pixels)
        self.active_engine = engine
        if not self.session.categories:
            self._sync_session_catalog(engine)
        self._layout()
        self._refresh_lists()
        self.nav_list.set_scroll_pixels(self.session.scroll_pixels)

    def _load_sampler_item(self, patch: dict) -> bool:
        """SamplerProvider.activate: select a SoundFont preset. The font restarts
        the unit only when it is not the one playing."""
        if not is_sampler_item(patch):
            self._toast("Not a sampler preset", 3.0)  # the backstop, as Surge's
            return False
        preset = Preset(int(patch["bank"]), int(patch["program"]), str(patch["name"]))
        font = Path(patch["path"])
        loads_font = not slots.font_running(font, sampler_off=self.sampler_off)
        requested_at = time.time()
        applied, error = slots.select_preset(font, preset, sampler_off=self.sampler_off)
        if error:
            self._toast(error, 3.0)
            return False
        if applied and loads_font:
            self._begin_font_load(font, requested_at)
        self.sampler_off = False
        session = self.sessions[slots.ENGINE_SAMPLER]
        session.loaded_patch_info = {
            key: patch.get(key)
            for key in ("name", "category", "path", "stable_key", "bank", "program", "engine")
        } | {"inner_segments": list(patch.get("inner_segments") or ())}
        session.detail_patch = dict(session.loaded_patch_info)
        try:
            session.loaded_folder_index = session.categories.index(patch["category"])
        except ValueError:
            pass
        session.loaded_inner_segments = ()
        self._refresh_engine_slots(force=True)
        self._layout()
        return True

    # --- loading feedback ------------------------------------------------------

    FONT_LOAD_TIMEOUT_S = slots.LOAD_TIMEOUT_S  # not shorter than start-sampler.sh waits

    def _begin_font_load(self, font: Path, requested_at: float) -> None:
        """The existing loader toast, "Loading <font>" with its dots; the right
        panel is untouched and nothing waits on it."""
        self._font_load = (font, requested_at, time.monotonic() + self.FONT_LOAD_TIMEOUT_S)
        self._start_loader_toast(f"Loading {slots.soundfont_display_name(font)}")

    def _poll_font_load(self) -> None:
        """One stat() a frame while a font loads; the toast becomes a short
        "Ready" when the engine says the font is in memory (`slots.font_ready`)."""
        if self._font_load is None:
            return
        font, since, deadline = self._font_load
        if slots.font_ready(font, since):
            self._font_load = None
            self._stop_loader_toast()
            self._toast("Ready", 1.2)
        elif time.monotonic() > deadline:
            self._font_load = None
            self._stop_loader_toast()
            self._toast("The sampler did not finish loading", 3.0)

    # --- layout --------------------------------------------------------------

    def _layout_engine_slots(self, right_cursor: int) -> int | None:
        """Place the slots left of `right_cursor`. Returns the x where the
        slots end (the looper HUD starts after it), or None with no sampler."""
        self._refresh_engine_slots(force=True, relayout=False)
        self.engine_slot_rects = {}
        if len(self._engine_slot_list) < 2:
            return None
        x = self.status_title_x
        hud_on = getattr(self, "show_looper_hud", True)
        reserve = (LOOPER_HUD_MIN_W + LOOPER_HUD_TITLE_GAP) if hud_on else 0
        naturals = [
            max(self.font_md.size(s.title)[0], self.font_xs.size(s.subtitle)[0]) + SLOT_PAD_X * 2
            for s in self._engine_slot_list
        ]
        widths = slots.slot_widths(right_cursor - x, naturals, reserve=reserve)
        for slot, w in zip(self._engine_slot_list, widths):
            self.engine_slot_rects[slot.engine] = Rect(
                x, self.status_rect.y + 2, w, self.status_rect.h - 4
            )
            x += w + slots.SLOT_GAP
        return x - slots.SLOT_GAP

    # --- draw ------------------------------------------------------------------

    def _engine_slots_visible(self) -> bool:
        return bool(self.engine_slot_rects)

    def _draw_engine_slots(self) -> None:
        for slot in self._engine_slot_list:
            rect = self.engine_slot_rects.get(slot.engine)
            if rect is None:
                continue
            active = slot.engine == self.active_engine
            pygame.draw.rect(
                self.screen, ACTIVE_BG if active else DIM_BG, rect.pygame_rect, border_radius=8
            )
            if active:
                pygame.draw.rect(
                    self.screen, ACTIVE_EDGE,
                    Rect(rect.x + 1, rect.y + 1, rect.w - 2, rect.h - 2).pygame_rect,
                    width=EDGE_W, border_radius=7,
                )
            inner_w = max(1, rect.w - SLOT_PAD_X * 2)
            title_color = self.theme.text if active else self.theme.muted
            title = wrap_text_lines(self.font_md, slot.title, inner_w, max_lines=1)[0]
            title_surf = self.font_md.render(title, True, title_color)
            self.screen.blit(title_surf, (rect.x + SLOT_PAD_X, rect.y + 1))
            sub = wrap_text_lines(self.font_xs, slot.subtitle, inner_w, max_lines=1)[0]
            self.screen.blit(
                self.font_xs.render(sub, True, self.theme.muted),
                (rect.x + SLOT_PAD_X, rect.y + rect.h - self.font_xs.get_height() - 1),
            )
            label = self.font_xs.render(slot.label, True, ACTIVE_EDGE if active else self.theme.muted)
            if title_surf.get_width() + label.get_width() + SLOT_PAD_X * 3 <= rect.w:
                self.screen.blit(label, (rect.right - SLOT_PAD_X - label.get_width(), rect.y + 3))

    # --- taps ------------------------------------------------------------------

    def _engine_slot_hit(self, pos: tuple[int, int]) -> str | None:
        for engine, rect in self.engine_slot_rects.items():
            if rect.contains(*pos):
                return engine
        return None

    def _engine_slot_tap(self, pos: tuple[int, int]) -> bool:
        """True when the tap landed on a slot (and was handled)."""
        engine = self._engine_slot_hit(pos)
        if engine is None:
            return False
        self._set_active_engine(engine)
        return True

    # --- sampler switch ----------------------------------------------------------

    def _toggle_sampler_engine(self) -> None:
        """Settings > Sampler, beside Looper. Off stops the unit and keeps it off
        through a reboot (`engine_slots.stop_sampler`). On restarts it onto the
        saved font, with the loader toast; tapping a preset while off does the
        same, through `_load_sampler_item`."""
        if self.sampler_off:
            requested_at = time.time()
            if not slots.restart_sampler():
                self._toast("Could not start the sampler", 3.0)
                return
            self.sampler_off = False
            self._engine_slot_key = None
            self._begin_font_load(slots.effective_soundfont().path, requested_at)
            return
        if not slots.stop_sampler():
            self._toast("Could not stop the sampler", 3.0)
            return
        self.sampler_off = True
        self._font_load = None
        self._stop_loader_toast()
        self._engine_slot_key = None
        self._toast("Sampler off", 1.5)

    # --- looper switch -----------------------------------------------------------

    def _toggle_looper_engine(self) -> None:
        """Settings > Looper. Persisted and applied by `engine_slots.set_looper`."""
        turning_on = self.looper_off
        if not slots.set_looper(turning_on):
            self._toast("Could not switch the looper", 3.0)
            return
        self.looper_off = not turning_on
        self._engine_slot_key = None
        self._toast("Looper on" if turning_on else "Looper off", 1.5)
