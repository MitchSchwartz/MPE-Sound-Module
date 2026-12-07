"""The master Vol, behind the top bar's OUT meter (Rack home switch on).

The OUT meter becomes a chip styled like the slot tabs: a bordered rounded rect
with a flat speaker icon (drawn from shapes, never a glyph), the Vol value, and
the meter bar. A tap opens a popover under it with one vertical Vol fader, the
existing `VolumeControl` (DAC or stage gain, looper master and every trim:
`_apply_volume`, unchanged). A tap anywhere else closes it. The Patch screen
keeps its own Vol fader.

While the popover is up it owns the touch: nothing under it takes a press, so
the tap that closes it cannot also open a card or move a fader.
"""

from __future__ import annotations

import pygame

from patch_browser.geometry import Rect
from patch_browser.mixer import MixerChannel
from patch_browser.mixer_controls import VolumeControl
from patch_browser import soft_skin
from patch_browser.touch_browser_engine_slots import ACTIVE_BG, ACTIVE_EDGE, DIM_BG
from patch_browser.ui_theme import accent_tones, soft_tone
from patch_browser.touch_ui_constants import (
    CPU_METER_BAR_W,
    FADER_COLUMN_W,
    FADER_TRACK_W,
    MIXER_LABEL_H,
    VOLUME_MAX,
    VOLUME_MIN,
)
from patch_browser.touch_ui_enums import Screen

CHIP_PAD_X = 8
ICON_W = 26
ICON_H = 18
CHIP_GAP = 6
POPOVER_W = FADER_COLUMN_W + 32
POPOVER_PAD = 12
POPOVER_TRACK_H = 200
POPOVER_GAP = 4
#: The widest things the value reads, so the chip does not change width as it moves.
VALUE_SAMPLES = ("-∞", "-60", "0", "?")


def draw_speaker(surface, color, x: int, cy: int) -> None:
    """A flat speaker: a filled cone-and-box polygon and two arcs of sound,
    `ICON_W` wide, centred on `cy`, from `x`."""
    pygame.draw.polygon(
        surface,
        color,
        [(x, cy - 3), (x + 4, cy - 3), (x + 9, cy - 8), (x + 9, cy + 8), (x + 4, cy + 3), (x, cy + 3)],
    )
    pygame.draw.arc(surface, color, pygame.Rect(x + 6, cy - 5, 10, 10), -0.9, 0.9, 2)
    pygame.draw.arc(surface, color, pygame.Rect(x + 6, cy - 9, 18, 18), -0.9, 0.9, 2)


class TouchBrowserVolChipMixin:
    """Mixin — expects TouchPatchBrowser host attributes."""

    def _init_vol_chip(self) -> None:
        self.vol_chip_rect = Rect(0, 0, 0, 0)
        self.vol_popover_open = False
        self.vol_popover_rect = Rect(0, 0, 0, 0)
        self.vol_channel = MixerChannel(
            channel_id="volume",
            label="Vol",
            min_value=VOLUME_MIN,
            max_value=VOLUME_MAX,
            enabled=True,
            column_rect=Rect(0, 0, 0, 0),
            track_rect=Rect(0, 0, 0, 0),
        )

    # --- layout ------------------------------------------------------------------

    def _vol_chip_value(self) -> str:
        """The Vol fader's own label for the level now."""
        return VolumeControl().format_for(self, self.volume_level)

    def _vol_chip_bar_visible(self) -> bool:
        return bool(self.show_peak_meter)

    def _vol_chip_width(self) -> int:
        text_w = max(self.font_sm.size(s)[0] for s in VALUE_SAMPLES)
        width = CHIP_PAD_X * 2 + ICON_W + CHIP_GAP + text_w
        if self._vol_chip_bar_visible():
            width += CHIP_GAP + CPU_METER_BAR_W
        return width

    def _vol_chip_bar_rect(self) -> Rect:
        """The meter bar's place inside the chip (empty when the bar is hidden)."""
        chip = self.vol_chip_rect
        if not self._vol_chip_bar_visible():
            return Rect(chip.right - CHIP_PAD_X, chip.y, 0, 0)
        h = self.font_sm.size("OUT")[1]
        return Rect(chip.right - CHIP_PAD_X - CPU_METER_BAR_W, chip.y + (chip.h - h) // 2, CPU_METER_BAR_W, h)

    def _layout_vol_popover(self) -> None:
        chip = self.vol_chip_rect
        if chip.w <= 0:
            self.vol_popover_rect = Rect(0, 0, 0, 0)
            return
        w = POPOVER_W
        h = POPOVER_PAD * 2 + POPOVER_TRACK_H + MIXER_LABEL_H
        x = max(8, min(chip.right - w, self.width - w - 8))
        rect = Rect(x, self.status_rect.bottom + POPOVER_GAP, w, h)
        self.vol_popover_rect = rect
        col_x = rect.x + (w - FADER_COLUMN_W) // 2
        top = rect.y + POPOVER_PAD
        self.vol_channel.column_rect = Rect(col_x, top, FADER_COLUMN_W, POPOVER_TRACK_H + MIXER_LABEL_H)
        self.vol_channel.track_rect = Rect(
            col_x + (FADER_COLUMN_W - FADER_TRACK_W) // 2, top, FADER_TRACK_W, POPOVER_TRACK_H
        )

    # --- state -------------------------------------------------------------------

    def _vol_popover_up(self) -> bool:
        """The popover is open on the home screen. Leaving the home screen (a
        modal, Settings) closes it."""
        if not self.vol_popover_open:
            return False
        if self.screen_state != Screen.BROWSER or self.vol_chip_rect.w <= 0:
            self.vol_popover_open = False
            return False
        return True

    def _open_vol_popover(self) -> None:
        self._layout_vol_popover()
        self.vol_popover_open = True

    def _close_vol_popover(self) -> None:
        self.vol_popover_open = False

    def _toggle_vol_popover(self) -> None:
        if self._vol_popover_up():
            self._close_vol_popover()
        else:
            self._open_vol_popover()

    # --- touch -------------------------------------------------------------------

    def _vol_popover_intercept(self, kind: str, pos: tuple[int, int]) -> bool:
        """While the popover is up, it owns the gesture. True when it took it."""
        if not self._vol_popover_up():
            return False
        if kind == "down":
            if self.vol_popover_rect.contains(*pos):
                self._handle_mixer_down(pos)  # (the Vol channel is the only live one)
        elif kind == "motion":
            self._handle_mixer_motion(pos)
        elif kind == "up":
            self._mixer_press_taken = False
            if self._dragging_mixer_id is not None:
                self._persist_mixer_drag()
                self._dragging_mixer_id = None
                self._mixer_drag_origin = None
                self._mixer_drag_moved = False
            elif not self.vol_popover_rect.contains(*pos) or self.vol_chip_rect.contains(*pos):
                self._close_vol_popover()  # outside, or the chip again
            # (a tap inside the popover's margin does nothing)
        return True

    # --- draw --------------------------------------------------------------------

    def _draw_vol_chip(self) -> None:
        chip = self.vol_chip_rect
        open_ = self._vol_popover_up()
        if self.theme.soft:
            self._draw_tab_face(chip, open_, "header:vol")
        else:
            pygame.draw.rect(self.screen, ACTIVE_BG if open_ else DIM_BG, chip.pygame_rect, border_radius=8)
            pygame.draw.rect(
                self.screen,
                ACTIVE_EDGE if open_ else self.theme.muted,
                chip.pygame_rect,
                width=2 if open_ else 1,
                border_radius=8,
            )
        cy = chip.y + chip.h // 2
        x = chip.x + CHIP_PAD_X
        ink = self.theme.text
        if self.theme.soft:
            tones = accent_tones(self.theme.accent)
            draw_speaker(self.screen, soft_tone("icon"), x, cy)
            ink = tones.text  # the mockup's accent value on the pill
        else:
            draw_speaker(self.screen, ink, x, cy)
        value = self.font_sm.render(self._vol_chip_value(), True, ink)
        self.screen.blit(value, (x + ICON_W + CHIP_GAP, cy - value.get_height() // 2))
        bar = self.peak_meter_rect
        if bar.w > 0:
            self._draw_peak_bar(bar.pygame_rect, self.peak_monitor.snapshot())

    def _draw_vol_popover(self) -> None:
        if not self._vol_popover_up():
            return
        rect = self.vol_popover_rect
        if self.theme.soft:
            soft_skin.draw_card(self.screen, rect, fill=self.theme.panel_surface(), radius=14)
        else:
            pygame.draw.rect(self.screen, self.theme.panel_surface(), rect.pygame_rect, border_radius=10)
            pygame.draw.rect(self.screen, ACTIVE_EDGE, rect.pygame_rect, width=1, border_radius=10)
        self._draw_vertical_fader(self.vol_channel)
