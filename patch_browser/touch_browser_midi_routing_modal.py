"""MIDI routing: send each connected controller to Surge, Sampler A, Sampler B, or several.

The rows are what the router daemon says is connected (`midi_routing.
LIVE_DEVICES_FILE`), so the menu can never offer a port the daemon would not
bind. A tap saves the choice (`midi_routing.set_route`); the daemon notices the
file change within its reconnect poll and moves only that device. The modal
does not talk to the daemon and does not decide anything: which target a device
really takes is `midi_router.sampler_targets`.

Each row ends with a Layer switch. Off (the default): a tap moves the
controller to that slot. On: each slot shows a checkbox and taps tick and untick
slots (`midi_routing.toggled`). Unticking the last one leaves the controller
unassigned: it plays nothing, and the row shows no slot selected. Turning
Layer off with several ticked keeps the first one that can play, in Surge, A,
B order; off on an unassigned row leaves it unassigned until a slot is tapped.
The switch is saved per device (the route's `multi` flag).

With the sampler off on this unit the rows are still shown, Surge only, with
one line saying why: the choice is not offered rather than hidden. The same
goes for Sampler B while it is empty. The sheet opens from Settings and from the
controller line of the active slot tab, and Done goes back to whichever it was.
"""

from __future__ import annotations

import pygame

from patch_browser import engine_slots, midi_routing, rack_scenes
from patch_browser.draw_primitives import draw_toggle_switch
from patch_browser.geometry import Rect
from patch_browser.touch_ui_constants import SETTINGS_ROW_GAP, SETTINGS_ROW_H, TAP_MOVE_THRESHOLD_PX
from patch_browser.touch_ui_enums import Screen

EMPTY_TEXT = "No MIDI controllers connected"
HINT_TEXT = "Tap a slot to move a controller. Layer on: tick several."
LAYER_LABEL = "Layer"
ABSENT_NOTE = "In this scene · not connected"
KIND_LABELS = {"mpe": "MPE controller", "classic": "Classic keyboard"}
SEGMENT_LABELS = {
    midi_routing.TARGET_SURGE: "Surge",
    midi_routing.TARGET_SAMPLER_A: "A",
    midi_routing.TARGET_SAMPLER_B: "B",
}

ROW_H_MAX = 64
ROW_H_MIN = 48
SEGMENT_W = 92  # room for the checkbox in front of the name
SEGMENT_H = 40
SEGMENT_GAP = 6
LAYER_W = 104  # label + switch: the whole area is the touch target
LAYER_SWITCH_W = 48
LAYER_SWITCH_H = 26
CHECKBOX = 18
NAME_COL_MIN = 90
PANEL_W = 720


class TouchBrowserMidiRoutingModalMixin:
    """Mixin — expects TouchPatchBrowser host attributes."""

    def _open_midi_routing_modal(self, from_browser: bool = False) -> None:
        self._midi_routing_origin = Screen.BROWSER if from_browser else Screen.SETTINGS
        self._midi_routing_segment_rects: list[tuple[str, str, Rect]] = []
        self._midi_routing_layer_rects: list[tuple[str, Rect]] = []
        self._midi_routing_absent_rects: list[tuple[str, Rect]] = []
        self._midi_routing_done_rect = None
        self._midi_routing_pending: dict[str, tuple[str, ...]] = {}
        self._midi_routing_selected: dict[str, tuple[str, ...]] = {}
        self._midi_routing_multi: dict[str, bool] = midi_routing.load_multi()
        self._midi_routing_stamp = None
        self._load_midi_routing_rows()
        self.screen_state = Screen.MIDI_ROUTING_MODAL

    def _close_midi_routing_modal(self) -> None:
        """Back to the screen that opened it."""
        self.screen_state = getattr(self, "_midi_routing_origin", Screen.SETTINGS)

    def _load_midi_routing_rows(self) -> None:
        """One small tmpfs read per change of the file, not per frame."""
        self._midi_routing_stamp = midi_routing.store_stamp(midi_routing.LIVE_DEVICES_FILE)
        live = midi_routing.read_live_devices()
        self._midi_routing_rows = list(live.devices)
        self._midi_routing_sampler_on = live.sampler_enabled
        self._midi_routing_sampler_present = live.sampler_provisioned
        self._midi_routing_b_empty = engine_slots.effective_soundfont(slot=engine_slots.SLOT_B) is None
        self._midi_routing_a_empty = engine_slots.effective_soundfont(slot=engine_slots.SLOT_A) is None

    def _refresh_midi_routing_rows(self) -> None:
        stamp = midi_routing.store_stamp(midi_routing.LIVE_DEVICES_FILE)
        if stamp != getattr(self, "_midi_routing_stamp", None):
            self._load_midi_routing_rows()

    def _midi_routing_absent_keys(self) -> list[str]:
        """The controllers the loaded scene names that are not connected now, in
        name order. None without the Rack or a loaded scene."""
        store = getattr(self, "scene_store", None)
        scene = store.get(store.current) if store is not None and getattr(self, "rack_home_on", False) else None
        if scene is None:
            return []
        connected = {row["key"] for row in self._midi_routing_rows}
        return sorted(rack_scenes.named_devices(scene) - connected)

    def _midi_routing_targets(self, key: str) -> tuple[str, ...]:
        """What a row plays now: the tap not yet confirmed by the daemon, else
        what the daemon published."""
        if key in self._midi_routing_pending:
            return self._midi_routing_pending[key]
        row = next((r for r in self._midi_routing_rows if r["key"] == key), None)
        return midi_routing.row_targets(row) if row else ()

    def _midi_routing_enabled(self, target: str) -> bool:
        """Whether a slot can take a controller now (a control that cannot gets
        no hit rect)."""
        if target == midi_routing.TARGET_SURGE:
            return True
        if not self._midi_routing_sampler_on:
            return False
        if target == midi_routing.TARGET_SAMPLER_A:
            return not self._midi_routing_a_empty  # A emptied from the Rack: nothing plays it
        return target != midi_routing.TARGET_SAMPLER_B or not self._midi_routing_b_empty

    def _select_midi_route(self, key: str, target: str) -> None:
        if not self._midi_routing_enabled(target):
            return
        current = self._midi_routing_targets(key)
        if self._midi_routing_multi.get(key):
            # Unticking the last slot, or leaving only slots that cannot play
            # now, is allowed: a silent controller is a legitimate state.
            new = midi_routing.toggled(current, target)
        else:
            new = (target,)
            if new == current:
                return
        try:
            midi_routing.set_route(key, new)
        except (OSError, ValueError):
            self._toast("Could not save MIDI routing", 3.0)
            return
        self._midi_routing_pending[key] = new

    def _toggle_midi_layer(self, key: str) -> None:
        """Layer on or off for a row. On keeps the route and lets taps tick
        slots. Off with several ticked keeps one: the first that can play (else
        the first ticked), the others are dropped like any rebind, and the router
        releases what they were holding. An unassigned row stays unassigned
        either way."""
        layer = not self._midi_routing_multi.get(key, False)
        targets = self._midi_routing_targets(key)
        if not layer and len(targets) > 1:
            keep = next((t for t in targets if self._midi_routing_enabled(t)), targets[0])
            targets = (keep,)
        try:
            midi_routing.set_route(key, targets, multi=layer)
        except (OSError, ValueError):
            self._toast("Could not save MIDI routing", 3.0)
            return
        self._midi_routing_pending[key] = targets
        if layer:
            self._midi_routing_multi[key] = True
        else:
            self._midi_routing_multi.pop(key, None)

    def _draw_midi_routing_segment(
        self, rect: Rect, label: str, *, selected: bool, enabled: bool, pressed: bool, outlined: bool = False,
        checkbox: bool | None = None,
    ) -> None:
        if not enabled:
            bg, fg = self.theme.surface, self.theme.muted
        elif pressed:
            bg, fg = self.theme.accent, self.theme.bg
        elif selected:
            bg, fg = self.theme.accent, self.theme.bg
        else:
            bg, fg = self.theme.surface_alt, self.theme.text
        pygame.draw.rect(self.screen, bg, rect.pygame_rect, border_radius=8)
        if outlined and enabled and not selected:
            pygame.draw.rect(self.screen, self.theme.accent, rect.pygame_rect, width=2, border_radius=8)
        surf = self.font_sm.render(label, True, fg)
        if checkbox is None:
            self.screen.blit(
                surf,
                (rect.x + (rect.w - surf.get_width()) // 2, rect.y + (rect.h - surf.get_height()) // 2),
            )
            return
        # Layer on: a box before the name, ticked = filled with a check.
        gap = 8
        width = CHECKBOX + gap + surf.get_width()
        x = rect.x + max(6, (rect.w - width) // 2)
        box = pygame.Rect(x, rect.y + (rect.h - CHECKBOX) // 2, CHECKBOX, CHECKBOX)
        if checkbox:
            pygame.draw.rect(self.screen, fg, box, border_radius=4)
            check = [(box.x + 4, box.centery), (box.x + 8, box.bottom - 5), (box.right - 4, box.y + 5)]
            pygame.draw.lines(self.screen, bg, False, check, 2)
        else:
            pygame.draw.rect(self.screen, fg, box, width=2, border_radius=4)
        self.screen.blit(surf, (box.right + gap, rect.y + (rect.h - surf.get_height()) // 2))

    def _draw_midi_routing_modal(self) -> None:
        self._refresh_midi_routing_rows()
        self._draw_modal_backdrop(legacy_alpha=150)

        rows = self._midi_routing_rows
        sampler_on = self._midi_routing_sampler_on
        self._midi_routing_selected = {row["key"]: self._midi_routing_targets(row["key"]) for row in rows}

        absent = self._midi_routing_absent_keys()
        panel_w = min(PANEL_W, self.width - 32)
        inner_pad = 24
        inner_w = panel_w - inner_pad * 2
        hint_h = self.font_sm.get_height() + 8
        title_h = self.font_md.get_height() + 8
        chrome = inner_pad + title_h + hint_h + 4 + 16 + SETTINGS_ROW_H + inner_pad
        avail = self.height - 24 - chrome
        total = len(rows) + len(absent)
        row_h = max(ROW_H_MIN, min(ROW_H_MAX, (avail + SETTINGS_ROW_GAP) // max(1, total) - SETTINGS_ROW_GAP))
        max_rows = max(1, (avail + SETTINGS_ROW_GAP) // (row_h + SETTINGS_ROW_GAP))
        shown = rows[:max_rows]
        hidden = len(rows) - len(shown)
        absent_shown = absent[: max(0, max_rows - len(shown))]
        absent_hidden = len(absent) - len(absent_shown)
        body_rows = max(1, len(shown) + len(absent_shown))
        grid_h = body_rows * row_h + (body_rows - 1) * SETTINGS_ROW_GAP + (hint_h if hidden or absent_hidden else 0)
        panel_h = chrome + grid_h
        panel = Rect((self.width - panel_w) // 2, (self.height - panel_h) // 2, panel_w, panel_h)
        self._draw_modal_shell(panel, border_radius=16)

        inner_x = panel.x + inner_pad
        y = panel.y + inner_pad
        self.screen.blit(self.font_md.render("MIDI routing", True, self.theme.text), (inner_x, y))
        y += title_h
        if sampler_on:
            note = HINT_TEXT
        elif self._midi_routing_sampler_present:
            note = midi_routing.SAMPLER_OFF_NOTE
        else:
            note = midi_routing.SAMPLER_ABSENT_NOTE
        if sampler_on and self._midi_routing_b_empty:
            note = midi_routing.SAMPLER_B_EMPTY_NOTE
        self.screen.blit(self.font_sm.render(note, True, self.theme.muted), (inner_x, y))
        y += hint_h + 4

        self._midi_routing_segment_rects = []
        self._midi_routing_layer_rects = []
        self._midi_routing_absent_rects = []
        if not rows and not absent:
            self.screen.blit(self.font_md.render(EMPTY_TEXT, True, self.theme.muted), (inner_x, y + 12))
        for index, row in enumerate(shown):
            rect = Rect(inner_x, y + index * (row_h + SETTINGS_ROW_GAP), inner_w, row_h)
            self._draw_midi_routing_row(rect, row)
        for offset, key in enumerate(absent_shown):
            rect = Rect(inner_x, y + (len(shown) + offset) * (row_h + SETTINGS_ROW_GAP), inner_w, row_h)
            self._draw_midi_routing_absent_row(rect, key)
        if hidden or absent_hidden:
            parts = ([f"+{hidden} more connected"] if hidden else []) + (
                [f"+{absent_hidden} more in this scene"] if absent_hidden else []
            )
            more = " · ".join(parts)
            self.screen.blit(
                self.font_sm.render(more, True, self.theme.muted),
                (inner_x, y + body_rows * (row_h + SETTINGS_ROW_GAP)),
            )

        done_y = panel.y + panel.h - inner_pad - SETTINGS_ROW_H
        self._midi_routing_done_rect = Rect(inner_x, done_y, inner_w, SETTINGS_ROW_H)
        self._draw_button(self._midi_routing_done_rect, "Done", pressed=self._pressed("done"))

    def _draw_midi_routing_row(self, rect: Rect, row: dict) -> None:
        if not self.theme.soft:  # Soft: the row sits on the panel, no card
            pygame.draw.rect(self.screen, self.theme.surface_alt, rect.pygame_rect, border_radius=10)
        key = row["key"]
        selected = self._midi_routing_selected[key]
        layer = bool(self._midi_routing_multi.get(key))
        seg_w = SEGMENT_W
        seg_h = min(SEGMENT_H, rect.h - 8)
        seg_y = rect.y + (rect.h - seg_h) // 2
        targets = midi_routing.TARGETS
        layer_rect = Rect(rect.right - 6 - LAYER_W, rect.y, LAYER_W, rect.h)
        seg_x = layer_rect.x - 14 - (seg_w * len(targets) + SEGMENT_GAP * (len(targets) - 1))

        text_x = rect.x + 14
        text_w = max(NAME_COL_MIN, seg_x - text_x - 8)
        name = self._fit_midi_routing_text(self.font_md, str(row.get("name", key)), text_w)
        kind = KIND_LABELS.get(str(row.get("kind")), "MIDI controller")
        if not row.get("bound", True):
            kind += " · not played"
        name_surf = self.font_md.render(name, True, self.theme.text)
        self.screen.blit(name_surf, (text_x, rect.y + 6))
        self.screen.blit(
            self.font_sm.render(self._fit_midi_routing_text(self.font_sm, kind, text_w), True, self.theme.muted),
            (text_x, rect.y + 6 + name_surf.get_height() + 1),
        )

        for index, target in enumerate(targets):
            seg = Rect(seg_x + index * (seg_w + SEGMENT_GAP), seg_y, seg_w, seg_h)
            enabled = self._midi_routing_enabled(target)
            # A control that cannot be used gets NO hit rect, so a tap cannot
            # land on it (the same rule as the audio device menu).
            if enabled:
                self._midi_routing_segment_rects.append((key, target, seg))
            self._draw_midi_routing_segment(
                seg,
                SEGMENT_LABELS[target],
                selected=target in selected,
                enabled=enabled,
                pressed=self._pressed(f"route:{key}:{target}"),
                checkbox=(target in selected) if layer else None,
            )

        self._midi_routing_layer_rects.append((key, layer_rect))
        label_surf = self.font_sm.render(LAYER_LABEL, True, self.theme.accent if layer else self.theme.muted)
        self.screen.blit(label_surf, (layer_rect.x, layer_rect.centery - label_surf.get_height() // 2))
        switch = Rect(
            layer_rect.right - LAYER_SWITCH_W, layer_rect.centery - LAYER_SWITCH_H // 2,
            LAYER_SWITCH_W, LAYER_SWITCH_H,
        )
        if self.theme.soft:
            self._draw_soft_layer_switch(switch, on=layer, enabled=True)
            return
        draw_toggle_switch(
            self.screen, switch, on=layer,
            track_on=self.theme.accent, track_off=self.theme.surface,
            knob_color=self.theme.bg if layer else self.theme.text,
            border_color=None if layer else self.theme.muted,
        )

    def _draw_midi_routing_absent_row(self, rect: Rect, key: str) -> None:
        """A controller the loaded scene names that is not connected: greyed, its
        saved route shown, no hit rect on its segments or Layer switch (editing an
        absent controller is a later step); a tap on the row says why."""
        theme = self.theme
        if not theme.soft:
            pygame.draw.rect(self.screen, theme.surface_alt, rect.pygame_rect, border_radius=10)
        scene = self.scene_store.get(self.scene_store.current)
        saved = scene.state.routes.get(key, ()) if scene is not None else ()
        layer = bool(scene.state.multi.get(key)) if scene is not None else False
        seg_w, seg_h = SEGMENT_W, min(SEGMENT_H, rect.h - 8)
        seg_y = rect.y + (rect.h - seg_h) // 2
        targets = midi_routing.TARGETS
        layer_rect = Rect(rect.right - 6 - LAYER_W, rect.y, LAYER_W, rect.h)
        seg_x = layer_rect.x - 14 - (seg_w * len(targets) + SEGMENT_GAP * (len(targets) - 1))
        text_x = rect.x + 14
        text_w = max(NAME_COL_MIN, seg_x - text_x - 8)
        name_surf = self.font_md.render(self._fit_midi_routing_text(self.font_md, midi_routing.device_display_name(key), text_w), True, theme.muted)
        self.screen.blit(name_surf, (text_x, rect.y + 6))
        note = self._fit_midi_routing_text(self.font_sm, ABSENT_NOTE, text_w)
        self.screen.blit(self.font_sm.render(note, True, theme.muted), (text_x, rect.y + 6 + name_surf.get_height() + 1))
        for index, target in enumerate(targets):
            seg = Rect(seg_x + index * (seg_w + SEGMENT_GAP), seg_y, seg_w, seg_h)
            self._draw_midi_routing_segment(
                seg, SEGMENT_LABELS[target], selected=False, enabled=False, pressed=False,
                checkbox=(target in saved) if layer else None,
            )
            if target in saved:
                pygame.draw.rect(self.screen, theme.muted, seg.pygame_rect, width=2, border_radius=8)
        label_surf = self.font_sm.render(LAYER_LABEL, True, theme.muted)
        self.screen.blit(label_surf, (layer_rect.x, layer_rect.centery - label_surf.get_height() // 2))
        switch = Rect(layer_rect.right - LAYER_SWITCH_W, layer_rect.centery - LAYER_SWITCH_H // 2,
                      LAYER_SWITCH_W, LAYER_SWITCH_H)
        if theme.soft:
            self._draw_soft_layer_switch(switch, on=layer, enabled=False)
        else:
            draw_toggle_switch(
                self.screen, switch, on=layer, track_on=theme.muted, track_off=theme.surface,
                knob_color=theme.surface_alt, border_color=theme.muted,
            )
        self._midi_routing_absent_rects.append((key, rect))

    def _draw_soft_layer_switch(self, switch: Rect, *, on: bool, enabled: bool) -> None:
        """The Layer switch in Soft: the same recessed track and raised knob as
        every other toggle. Imported here: engine code imports this module."""
        from patch_browser import soft_skin
        from patch_browser.ui_theme import INSTRUMENT, soft_tone

        if enabled:
            track = self.theme.accent if on else INSTRUMENT.slot
            knob = self.theme.bg if on else soft_tone("icon")
        else:
            track, knob = INSTRUMENT.slot, self.theme.muted
        soft_skin.draw_toggle(self.screen, switch, on=on, track=track, knob=knob)

    def _fit_midi_routing_text(self, font, text: str, max_w: int) -> str:
        if max_w <= 0 or font.size(text)[0] <= max_w:
            return text
        while len(text) > 1 and font.size(text + "…")[0] > max_w:
            text = text[:-1]
        return text + "…"

    def _midi_routing_modal_hit_at(self, pos: tuple[int, int]) -> str | None:
        done = getattr(self, "_midi_routing_done_rect", None)
        if done is not None and done.contains(*pos):
            return "done"
        for key, rect in getattr(self, "_midi_routing_absent_rects", []):
            if rect.contains(*pos):
                return f"absent:{key}"
        for key, rect in getattr(self, "_midi_routing_layer_rects", []):
            if rect.contains(*pos):
                return f"layer:{key}"
        for key, target, rect in getattr(self, "_midi_routing_segment_rects", []):
            if rect.contains(*pos):
                return f"route:{key}:{target}"
        return None

    def _handle_midi_routing_modal_pointer_down(self, pos: tuple[int, int]) -> None:
        self._clear_modal_pointer()
        self._modal_press_hit(pos, self._midi_routing_modal_hit_at(pos))

    def _handle_midi_routing_modal_pointer_up(self, pos: tuple[int, int]) -> None:
        if (
            self._modal_pending_key is None
            or self._pointer_move_distance(self._modal_pointer_down_pos, pos) > TAP_MOVE_THRESHOLD_PX
        ):
            self._clear_modal_pointer()
            return
        hit = self._modal_pending_key
        self._clear_modal_pointer()
        if hit == "done":
            self._close_midi_routing_modal()
        elif hit.startswith("absent:"):
            self._toast(f"{midi_routing.device_display_name(hit.removeprefix('absent:'))} is in this scene but not connected", 2.5)
        elif hit.startswith("layer:"):
            self._toggle_midi_layer(hit.removeprefix("layer:"))
        elif hit.startswith("route:"):
            # The key itself contains colons (client:port); the target is last.
            key, target = hit[len("route:"):].rsplit(":", 1)
            self._select_midi_route(key, target)
