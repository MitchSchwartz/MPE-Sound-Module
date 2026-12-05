"""MIDI routing: send each connected controller to Surge, Sampler A, Sampler B, or several.

The rows are what the router daemon says is connected (`midi_routing.
LIVE_DEVICES_FILE`), so the menu can never offer a port the daemon would not
bind. A tap saves the choice (`midi_routing.set_route`); the daemon notices the
file change within its reconnect poll and moves only that device. The modal
does not talk to the daemon and does not decide anything: which target a device
really takes is `midi_router.sampler_targets`.

Each row has a mode toggle at its left. One (the default): a tap moves the
controller to that slot. Mix: taps tick and untick slots, and the last one stays
ticked (`midi_routing.toggled`). The mode is saved per device.

With the sampler off on this unit the rows are still shown, Surge only, with
one line saying why: the choice is not offered rather than hidden. The same
goes for Sampler B while it is empty. The sheet opens from Settings and from the
controller line of the active slot tab, and Done goes back to whichever it was.
"""

from __future__ import annotations

import pygame

from patch_browser import engine_slots, midi_routing
from patch_browser.geometry import Rect
from patch_browser.touch_ui_constants import SETTINGS_ROW_GAP, SETTINGS_ROW_H, TAP_MOVE_THRESHOLD_PX
from patch_browser.touch_ui_enums import Screen

EMPTY_TEXT = "No MIDI controllers connected"
HINT_TEXT = "Tap a slot to move a controller. Mix: tap to layer."
LAST_SLOT_TOAST = "A controller always plays at least one slot"
MODE_LABELS = {False: "One", True: "Mix"}
KIND_LABELS = {"mpe": "MPE controller", "classic": "Classic keyboard"}
SEGMENT_LABELS = {
    midi_routing.TARGET_SURGE: "Surge",
    midi_routing.TARGET_SAMPLER_A: "Smp A",
    midi_routing.TARGET_SAMPLER_B: "Smp B",
}

ROW_H_MAX = 64
ROW_H_MIN = 48
SEGMENT_W = 78
SEGMENT_H = 40
MODE_W = 56
PANEL_W = 640


class TouchBrowserMidiRoutingModalMixin:
    """Mixin — expects TouchPatchBrowser host attributes."""

    def _open_midi_routing_modal(self, from_browser: bool = False) -> None:
        self._midi_routing_origin = Screen.BROWSER if from_browser else Screen.SETTINGS
        self._midi_routing_segment_rects: list[tuple[str, str, Rect]] = []
        self._midi_routing_mode_rects: list[tuple[str, Rect]] = []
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
            new = midi_routing.toggled(current, target)
            if new is None or not any(self._midi_routing_enabled(t) for t in new):
                # Nothing left that can play: an empty Sampler B, or a Sampler
                # that is off, would leave the controller silent.
                self._toast(LAST_SLOT_TOAST, 2.0)
                return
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

    def _toggle_midi_mode(self, key: str) -> None:
        """One <-> Mix for a row. The targets are kept as they are; the next tap
        moves (One) or ticks (Mix)."""
        multi = not self._midi_routing_multi.get(key, False)
        targets = self._midi_routing_targets(key)
        if not targets:
            return
        try:
            midi_routing.set_route(key, targets, multi=multi)
        except (OSError, ValueError):
            self._toast("Could not save MIDI routing", 3.0)
            return
        self._midi_routing_pending[key] = targets
        if multi:
            self._midi_routing_multi[key] = True
        else:
            self._midi_routing_multi.pop(key, None)

    def _draw_midi_routing_segment(
        self, rect: Rect, label: str, *, selected: bool, enabled: bool, pressed: bool, outlined: bool = False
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
        self.screen.blit(
            surf,
            (rect.x + (rect.w - surf.get_width()) // 2, rect.y + (rect.h - surf.get_height()) // 2),
        )

    def _draw_midi_routing_modal(self) -> None:
        self._refresh_midi_routing_rows()
        self._draw_modal_backdrop(legacy_alpha=150)

        rows = self._midi_routing_rows
        sampler_on = self._midi_routing_sampler_on
        self._midi_routing_selected = {row["key"]: self._midi_routing_targets(row["key"]) for row in rows}

        panel_w = min(PANEL_W, self.width - 32)
        inner_pad = 24
        inner_w = panel_w - inner_pad * 2
        hint_h = self.font_sm.get_height() + 8
        title_h = self.font_md.get_height() + 8
        chrome = inner_pad + title_h + hint_h + 4 + 16 + SETTINGS_ROW_H + inner_pad
        avail = self.height - 24 - chrome
        row_h = max(ROW_H_MIN, min(ROW_H_MAX, (avail + SETTINGS_ROW_GAP) // max(1, len(rows)) - SETTINGS_ROW_GAP))
        max_rows = max(1, (avail + SETTINGS_ROW_GAP) // (row_h + SETTINGS_ROW_GAP))
        shown = rows[:max_rows]
        hidden = len(rows) - len(shown)
        body_rows = max(1, len(shown))
        grid_h = body_rows * row_h + (body_rows - 1) * SETTINGS_ROW_GAP + (hint_h if hidden else 0)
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
        self._midi_routing_mode_rects = []
        if not rows:
            self.screen.blit(self.font_md.render(EMPTY_TEXT, True, self.theme.muted), (inner_x, y + 12))
        for index, row in enumerate(shown):
            rect = Rect(inner_x, y + index * (row_h + SETTINGS_ROW_GAP), inner_w, row_h)
            self._draw_midi_routing_row(rect, row)
        if hidden:
            more = f"+{hidden} more connected"
            self.screen.blit(
                self.font_sm.render(more, True, self.theme.muted),
                (inner_x, y + body_rows * (row_h + SETTINGS_ROW_GAP)),
            )

        done_y = panel.y + panel.h - inner_pad - SETTINGS_ROW_H
        self._midi_routing_done_rect = Rect(inner_x, done_y, inner_w, SETTINGS_ROW_H)
        self._draw_button(self._midi_routing_done_rect, "Done", pressed=self._pressed("done"))

    def _draw_midi_routing_row(self, rect: Rect, row: dict) -> None:
        pygame.draw.rect(self.screen, self.theme.surface_alt, rect.pygame_rect, border_radius=10)
        key = row["key"]
        selected = self._midi_routing_selected[key]
        multi = bool(self._midi_routing_multi.get(key))
        seg_w = SEGMENT_W
        seg_h = min(SEGMENT_H, rect.h - 8)
        seg_y = rect.y + (rect.h - seg_h) // 2
        targets = midi_routing.TARGETS
        seg_x = rect.right - 8 - (seg_w * len(targets) + 6 * (len(targets) - 1))
        mode_rect = Rect(rect.x + 8, seg_y, MODE_W, seg_h)

        text_x = mode_rect.right + 10
        text_w = seg_x - text_x - 8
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

        self._midi_routing_mode_rects.append((key, mode_rect))
        self._draw_midi_routing_segment(
            mode_rect, MODE_LABELS[multi], selected=multi, enabled=True, pressed=self._pressed(f"mode:{key}"),
        )
        for index, target in enumerate(targets):
            seg = Rect(seg_x + index * (seg_w + 6), seg_y, seg_w, seg_h)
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
                outlined=multi,
            )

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
        for key, rect in getattr(self, "_midi_routing_mode_rects", []):
            if rect.contains(*pos):
                return f"mode:{key}"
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
        elif hit.startswith("mode:"):
            self._toggle_midi_mode(hit.removeprefix("mode:"))
        elif hit.startswith("route:"):
            # The key itself contains colons (client:port); the target is last.
            key, target = hit[len("route:"):].rsplit(":", 1)
            self._select_midi_route(key, target)
