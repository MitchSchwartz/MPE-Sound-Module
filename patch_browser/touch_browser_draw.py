"""Touch patch browser — draw mixin."""

from __future__ import annotations

import time

import math
import pygame

from patch_browser.draw_primitives import (
    draw_all_patches_icon,
    draw_chevron,
    draw_current_patch_icon,
    draw_filter_icon,
    draw_looper_icon,
    draw_sidebar_panel_icon,
    draw_x,
)
from patch_browser import soft_skin
from patch_browser.fx_policy import MOD_WHEEL_EFFECT
from patch_browser.touch_browser_fx_effect_modal import EFFECT_CHANNEL_ID
from patch_browser.peak_meter_math import peak_meter_color_dbfs
from patch_browser.geometry import Rect
from patch_browser.rack_home import CARD_PAD, RACK_BACK_LABEL, VIEW_RACK
from patch_browser.mixer import FADER_NAME_DY, FADER_VALUE_DY, MixerChannel
from patch_browser.patch_identity import (
    patch_browse_instrument_subtitle,
    patch_browse_subtitle,
    patch_list_subtitle,
)
from patch_browser.dsi_splash import shutdown_animation_phase
from patch_browser.favorites_sections import HEADER_KIND, section_tag
from patch_browser.jump_strip import section_cell_bounds, thumb_top
from patch_browser.touch_browser_engine_slots import ACTIVE_BG, ACTIVE_EDGE, DIM_BG, EDGE_W
from patch_browser.touch_ui_constants import (
    HEADER_ITEM_H,
    HEADER_ITEM_INSET,
    CPU_METER_BAR_W,
    CPU_METER_LABEL_GAP,
    PEAK_METER_ORANGE_RGB,
    PEAK_METER_YELLOW_RGB,
    FADER_HANDLE_H,
    FADER_HANDLE_W,
    LONG_PRESS_S,
    LOOPER_HUD_COUNTER_GAP,
    LOOPER_HUD_H,
    LOOPER_HUD_PAD_X,
    LOOPER_HUD_V_PAD,
    SETTINGS_PANEL_FOOTER_H,
    SETTINGS_PANEL_HEADER_H,
    SETTINGS_ROW_GAP,
    SETTINGS_ROW_H,
    TOAST_ACTION_H,
    TOAST_ACTION_HIT_PAD_PX,
    TOAST_ACTION_PAD_X,
)
from patch_browser.audio_profile import header_badge_label
from patch_browser.audio_engine import engine_hud_label, engine_hud_semantic, engine_hud_should_show
from patch_browser.midi_clock import (
    looper_hud_label as clock_tempo_label,
    looper_hud_should_show as clock_tempo_should_show,
)
from patch_browser.looper_hud import (
    bar_progress as looper_bar_progress,
    beat_label as looper_beat_label,
    current_beat_index as looper_beat_index,
    health_badge as looper_health_badge,
    is_running as looper_is_running,
    segment_count as looper_segment_count,
    should_show as looper_should_show,
)
from patch_browser.touch_ui_enums import (
    CalibrateMode,
    LeftNavMode,
    Screen,
)
from patch_browser.ui_text import (
    blit_text_block,
    draw_wrapped_text_in_rect,
    ellipsize_text,
    text_block_height,
    wrap_text_lines,
)
from patch_browser.scroll_widgets import draw_vertical_scroll_edge_hints
from patch_browser.ui_theme import (
    ACCENT_PRESETS,
    ACCENT_STYLE_MINIMAL,
    ACCENT_STYLE_MONOCHROME,
    THEME_MODE_OLED_BLACK,
    THEME_MODE_SOFT,
    THEME_MODE_STANDARD,
    THEME_VIEW_COLORS,
    THEME_VIEW_MAIN,
    THEME_VIEW_PICKER,
    INSTRUMENT,
    accent_tones,
    soft_tone,
    rgb_to_hex,
    theme_semantic_color,
)



#: The crosshatch on the Norm track above the patch's ceiling: a dim neutral
#: grey, so it reads as "not available" without outshining the panel.
OUT_OF_REACH_HATCH = (46, 46, 52)
OUT_OF_REACH_HATCH_STEP = 6
#: The pinned mark after a fader's value: its radius and its gap from the value.
PIN_MARK_R = 3
PIN_MARK_GAP = 4
#: The Theme sheet's "Base theme" row, left to right: (theme_mode, label).
THEME_BASE_OPTIONS = (
    (THEME_MODE_SOFT, "Soft"),
    (THEME_MODE_STANDARD, "Flat"),
    (THEME_MODE_OLED_BLACK, "Black"),
)
#: The soft look's button and pill corner radius (rounder than the flat 8).
SOFT_BUTTON_RADIUS = 14
#: The Theme popup's header: its title row, above every view's content. A toast
#: raised in the popup goes here, clear of the swatches and the buttons.
THEME_HEADER_H = 56
#: The strip's dividers are this tall.
HEADER_DIVIDER_H = 20
#: Between two slot tabs it spans the tab's height less this much top and bottom:
#: a tab holds two lines of text, and a short groove beside them reads as nothing.
TAB_DIVIDER_INSET = 4


def crosshatch_segments(x: int, y: int, w: int, h: int,
                        step: int = OUT_OF_REACH_HATCH_STEP) -> list[tuple[tuple[int, int], tuple[int, int]]]:
    """Both diagonals every `step` px, each line clipped to the rectangle."""
    segments: list[tuple[tuple[int, int], tuple[int, int]]] = []
    if w <= 0 or h <= 0:
        return segments
    bottom = y + h - 1
    for c in range(0, w + h, step):
        # One "/" line (x + y = c) and its mirror about the middle row.
        t0, t1 = max(0, c - (w - 1)), min(c, h - 1)
        if t0 <= t1:
            segments.append(((x + c - t0, y + t0), (x + c - t1, y + t1)))
            segments.append(((x + c - t0, bottom - t0), (x + c - t1, bottom - t1)))
    return segments

class TouchBrowserDrawMixin:
    """Mixin — expects TouchPatchBrowser host attributes."""

    def _semantic_color(self, kind: str) -> tuple[int, int, int]:
        return theme_semantic_color(self.theme, kind)

    def _draw_soft_button_face(self, rect: Rect, fill, *, pressed: bool = False, radius: int = 14) -> None:
        """The soft look's button: raised, or pressed in."""
        if pressed:
            soft_skin.draw_recessed(self.screen, rect, fill=fill, radius=radius, style=soft_skin.WELL_INSET)
        else:
            soft_skin.draw_raised(self.screen, rect, fill=fill, radius=radius)

    def _note_header_item(self, rect: Rect) -> None:
        """Remember a header item's rect (for the strip's dividers)."""
        items = getattr(self, "_header_items", None)
        if items is not None and rect.w > 0:
            items.append(rect)

    def _draw_header_face(self, rect: Rect, pressed: bool = False) -> None:
        """A tappable header item's face. Quiet header (A): a low-relief pill,
        pressed in under a finger. Display strip (B): no face of its own, the
        item presses into the strip."""
        self._note_header_item(rect)
        if pressed:
            fill = INSTRUMENT.slot if soft_skin.HEADER_VARIANT == "B" else INSTRUMENT.button  # B: deeper than the strip
            soft_skin.draw_recessed(self.screen, rect, fill=fill, radius=SOFT_BUTTON_RADIUS, style=soft_skin.WELL_INSET)
        elif soft_skin.HEADER_VARIANT != "B":
            soft_skin.draw_raised(self.screen, rect, fill=INSTRUMENT.button, radius=SOFT_BUTTON_RADIUS,
                                  style=soft_skin.HEADER_RAISE)

    def _draw_header_strip(self) -> None:
        """Variant B: one shallow well behind the whole header."""
        bar = self.status_rect
        well = Rect(bar.x, bar.y + HEADER_ITEM_INSET, bar.w, HEADER_ITEM_H)
        soft_skin.draw_recessed(self.screen, well, fill=INSTRUMENT.slot, radius=SOFT_BUTTON_RADIUS,
                                style=soft_skin.STRIP_INSET)

    def _draw_header_dividers(self) -> None:
        """Variant B: a thin groove between neighbouring items."""
        items = sorted(self._header_items, key=lambda r: r.x)
        bar = self.status_rect
        cy = bar.y + bar.h // 2
        tabs = self._slot_tab_rects()
        for left, right in zip(items, items[1:]):
            if right.x < left.right:
                continue
            x = (left.right + right.x) // 2
            height = HEADER_DIVIDER_H
            if left in tabs and right in tabs:
                height = max(height, min(left.h, right.h) - TAB_DIVIDER_INSET * 2)
            top, bottom = cy - height // 2, cy + height // 2
            pygame.draw.line(self.screen, INSTRUMENT.slot_dark, (x, top), (x, bottom))
            pygame.draw.line(self.screen, soft_skin.STRIP_INSET.light, (x + 1, top), (x + 1, bottom))

    def _header_press_id(self, pos: tuple[int, int]) -> str | None:
        """Which header item a finger is on (`header:<name>`), for its pressed look."""
        looper = self.looper_hud_rect if self.rack_home_on and self._looper_tab_on() else Rect(0, 0, 0, 0)
        scenes = self.scenes_btn_rect if self._rack_view_up() else Rect(0, 0, 0, 0)
        for name, rect in (("vol", self.vol_chip_rect), ("badge", self.audio_profile_badge_rect),
                           ("settings", self.system_settings_btn), ("looper", looper), ("scenes", scenes)):
            if rect.w > 0 and rect.contains(*pos):
                return f"header:{name}"
        return None

    def _draw_button_face(self, rect: Rect, fill, *, radius: int = 8, pressed: bool = False) -> None:
        """A button's face: flat, or in the soft look raised (pressed in while
        `pressed`). Accent and danger faces stay their colour either way."""
        if self.theme.soft:
            self._draw_soft_button_face(rect, fill, pressed=pressed, radius=max(radius, SOFT_BUTTON_RADIUS))
        else:
            pygame.draw.rect(self.screen, fill, rect.pygame_rect, border_radius=radius)

    def _draw_tab_face(self, rect: Rect, active: bool, press_id: str | None = None) -> None:
        """A top-bar tab or pill (slot tabs, Scenes, Looper, the Vol chip).
        Flat: the dim fill, or the accent fill and edge when active. Soft: the
        header's treatment (`_draw_header_face`); pressed in while active or
        under a finger (`press_id`)."""
        if self.theme.soft:
            self._draw_header_face(rect, active or bool(press_id and self._pressed(press_id)))
            return
        pygame.draw.rect(self.screen, ACTIVE_BG if active else DIM_BG, rect.pygame_rect, border_radius=8)
        if active:
            pygame.draw.rect(
                self.screen, ACTIVE_EDGE,
                Rect(rect.x + 1, rect.y + 1, rect.w - 2, rect.h - 2).pygame_rect,
                width=EDGE_W, border_radius=7,
            )

    def _tab_text_colour(self, active: bool, accent=None) -> tuple[int, int, int]:
        """A tab's main text: in the soft look the light tone of `accent` (the
        base accent by default) when active and the pill text at rest; flat,
        text or muted."""
        if self.theme.soft:
            return accent_tones(accent or self.theme.accent).text if active else soft_tone("pill_text")
        return self.theme.text if active else self.theme.muted

    def _draw_heart_icon(self, rect: Rect, filled: bool) -> None:
        font = self.font_lg
        if self.theme.soft:
            # An icon button is the icon: no face (Mitch 2026-12-08).
            font = self.font_md
        else:
            self._draw_button_face(rect, self.theme.surface_alt)
        symbol = "♥" if filled else "♡"
        color = self.theme.accent if filled else self.theme.muted
        text = font.render(symbol, True, color)
        tx = rect.x + (rect.w - text.get_width()) // 2
        ty = rect.y + (rect.h - text.get_height()) // 2
        self.screen.blit(text, (tx, ty))
    def _draw_icon_button(
        self,
        rect: Rect,
        icon: str,
        *,
        accent: bool = False,
        muted: bool = False,
        pressed: bool = False,
    ) -> None:
        if pressed:
            color = self.theme.accent
            icon_color = self.theme.bg
        elif muted:
            color = self.theme.surface
            icon_color = self.theme.text
        elif accent:
            color = self.theme.accent
            icon_color = self.theme.bg
        else:
            color = self.theme.surface_alt
            icon_color = self.theme.text
        if self.theme.soft and not (accent or pressed):
            icon_color = soft_tone("icon") if not muted else self.theme.text
            color = INSTRUMENT.button
        if self.theme.soft and (accent or pressed):
            # Pressed in, the icon in the accent's light tone.
            self._draw_soft_button_face(rect, INSTRUMENT.button, pressed=True)
            icon_color = accent_tones(self.theme.accent).text
        elif self.theme.soft:
            pass  # an icon button is its icon: no face at rest (Mitch, 2026-12-08)
        else:
            self._draw_button_face(rect, color)
        if icon == "back":
            draw_chevron(self.screen, rect, icon_color, direction="left")
        elif icon == "panel_close":
            draw_sidebar_panel_icon(self.screen, rect, icon_color, panel_open=True)
        elif icon == "panel_open":
            draw_sidebar_panel_icon(self.screen, rect, icon_color, panel_open=False)
        elif icon == "filter":
            draw_filter_icon(self.screen, rect, icon_color)
        elif icon == "looper":
            draw_looper_icon(self.screen, rect, icon_color)
        elif icon == "favorites":
            glyph = self.font_md.render("♥", True, icon_color)
            self.screen.blit(
                glyph,
                (rect.x + (rect.w - glyph.get_width()) // 2, rect.y + (rect.h - glyph.get_height()) // 2),
            )
        elif icon == "×" and self.theme.soft:
            # The Settings close button. Soft only: Flat's face is the panel's
            # own colour and never showed a mark, and Flat stays as it was.
            draw_x(self.screen, rect.centerx, rect.centery, icon_color)
    def _draw_modal_backdrop(self, legacy_alpha: int = 150) -> None:
        alpha = self.theme.backdrop_alpha if self.theme.backdrop_alpha is not None else legacy_alpha
        overlay = pygame.Surface((self.width, self.height), pygame.SRCALPHA)
        overlay.fill((0, 0, 0, alpha))
        self.screen.blit(overlay, (0, 0))
    def _settings_overlay_alpha(self) -> int:
        if self.theme.backdrop_alpha is not None:
            slide = self._settings_slide
            return int(self.theme.backdrop_alpha * (0.35 + 0.65 * slide))
        return int(140 + 60 * self._settings_slide)
    def _draw_hairline(self, y: int, x_left: int, x_right: int) -> None:
        if self.theme.hairline_alpha <= 0 or x_right <= x_left:
            return
        line = pygame.Surface((x_right - x_left, 1), pygame.SRCALPHA)
        r, g, b = self.theme.accent
        line.fill((r, g, b, self.theme.hairline_alpha))
        self.screen.blit(line, (x_left, y))
    def _draw_divider_line(self, x_left: int, y: int, x_right: int) -> None:
        if self.theme.hairline_alpha > 0:
            self._draw_hairline(y, x_left, x_right)
        else:
            pygame.draw.line(
                self.screen,
                self.theme.surface_alt,
                (x_left, y),
                (x_right, y),
                1,
            )
    def _draw_elevated_panel(self, rect: Rect, *, border_radius: int = 16) -> None:
        color = self.theme.panel_surface()
        if self.theme.soft:
            soft_skin.draw_card(self.screen, rect, fill=color, radius=border_radius)
            return
        pygame.draw.rect(self.screen, color, rect.pygame_rect, border_radius=border_radius)
        if self.theme.elevated_top_highlight:
            inset = min(border_radius, max(0, rect.w // 4))
            highlight = tuple(min(255, channel + 14) for channel in color)
            pygame.draw.line(
                self.screen,
                highlight,
                (rect.x + inset, rect.y),
                (rect.right - inset, rect.y),
                1,
            )

    def _draw_modal_shell(self, panel: Rect, *, border_radius: int = 16) -> None:
        """Draw a centered modal panel and track its rect for backdrop dismiss."""
        self._modal_panel_rect = panel
        self._draw_elevated_panel(panel, border_radius=border_radius)
    def _nav_icon_colors(
        self,
        *,
        selected: bool,
        disabled: bool,
    ) -> tuple[tuple[int, int, int], tuple[int, int, int]]:
        if disabled:
            return self.theme.surface, self.theme.muted
        if selected:
            return self.theme.surface_alt, self.theme.accent
        return self.theme.surface_alt, self.theme.text

    def _draw_nav_icon_button(
        self,
        rect: Rect,
        *,
        selected: bool,
        disabled: bool = False,
        draw_icon,
    ) -> None:
        bg, icon_color = self._nav_icon_colors(selected=selected, disabled=disabled)
        if self.theme.soft:
            if selected:
                icon_color = accent_tones(self.theme.accent).text
            elif not disabled:
                icon_color = soft_tone("icon")
            self._draw_soft_button_face(rect, INSTRUMENT.button, pressed=selected)
        else:
            pygame.draw.rect(self.screen, bg, rect.pygame_rect, border_radius=8)
        draw_icon(self.screen, rect, icon_color)

    def _draw_nav_current_button(self, rect: Rect, *, selected: bool, disabled: bool) -> None:
        self._draw_nav_icon_button(
            rect,
            selected=selected,
            disabled=disabled,
            draw_icon=draw_current_patch_icon,
        )

    def _draw_nav_all_button(self, rect: Rect, *, selected: bool) -> None:
        def _draw(surface, icon_rect, icon_color):
            draw_all_patches_icon(surface, icon_rect, icon_color, self.font_sm)

        self._draw_nav_icon_button(rect, selected=selected, draw_icon=_draw)

    def _draw_nav_header(self) -> None:
        pygame.draw.rect(self.screen, self.theme.surface, self.nav_header_rect.pygame_rect)

        if self.left_nav_mode in (LeftNavMode.PATCHES, LeftNavMode.ALL_PATCHES):
            self._draw_icon_button(self.nav_back_btn, "back", muted=True)
        all_selected = self._all_is_open()
        current_selected = (
            self.left_nav_mode == LeftNavMode.PATCHES
            and self.loaded_patch_info is not None
            and self.browse_folder_index == self.loaded_folder_index
            and self._browse_inner_segments() == self.loaded_inner_segments
        )
        current_disabled = self.loaded_patch_info is None
        self._draw_nav_current_button(
            self.nav_current_btn,
            selected=current_selected,
            disabled=current_disabled,
        )
        self._draw_nav_all_button(self.nav_all_btn, selected=all_selected)
        if self.nav_favorites_btn.w > 0:
            self._draw_icon_button(self.nav_favorites_btn, "favorites", accent=self._favorites_is_open())
        if self.browse_filter_open_btn.w > 0:
            filter_view_open = (
                self._browse_carousel_active()
                and self._browse_carousel.stop == "filter"
                and getattr(self, "_browse_left_pane_mode", "filter") == "filter"
            )
            self._draw_icon_button(
                self.browse_filter_open_btn,
                "filter",
                accent=filter_view_open or self._instrument_filter_active(),
            )
        if getattr(self, "browse_looper_open_btn", None) and self.browse_looper_open_btn.w > 0:
            looper_view_open = (
                self._browse_carousel_active()
                and self._browse_carousel.stop == "filter"
                and getattr(self, "_browse_left_pane_mode", "filter") == "looper"
            )
            self._draw_icon_button(
                self.browse_looper_open_btn,
                "looper",
                accent=looper_view_open,
            )
        if self.left_nav_mode != LeftNavMode.ALL_PATCHES:
            self._draw_icon_button(self.nav_collapse_btn, "panel_close", muted=True)
    def _draw_folder_title_bar(self) -> None:
        if self.nav_folder_title_rect is None:
            return
        rect = self.nav_folder_title_rect
        if self.theme.soft:
            pass  # a label, not a control: no well (a well reads as touchable)
        else:
            pygame.draw.rect(self.screen, self.theme.surface_alt, rect.pygame_rect, border_radius=8)
            pygame.draw.line(
                self.screen,
                self.theme.muted,
                (rect.x + 10, rect.bottom - 1),
                (rect.right - 10, rect.bottom - 1),
                1,
            )
        folder_name = self._browse_folder_title()
        if self.left_nav_mode == LeftNavMode.ALL_PATCHES:
            count = len(self._all_patches_display_flat)
            folder_name = f"All patches ({count})"
        max_w = max(1, rect.w - 24)
        clipped = ellipsize_text(self.font_sm, folder_name, max_w)
        label = self.font_sm.render(clipped, True, self.theme.text)
        self.screen.blit(label, (rect.x + 12, rect.y + (rect.h - label.get_height()) // 2))

    def _row_touch_feedback(self, index: int) -> tuple[bool, float]:
        """Pressed highlight + long-press progress (0–1) for nav list row index."""
        pending = getattr(self, "_long_press_pending", None)
        if (
            pending
            and pending.get("index") == index
            and self.nav_list.pressed_index == index  # not before the press delay
            and not getattr(self.nav_list, "_pointer_scrolled", False)
        ):
            elapsed = time.time() - pending["started"]
            return True, min(1.0, elapsed / LONG_PRESS_S)
        if (
            self.nav_list.pressed_index == index
            and not getattr(self.nav_list, "_pointer_scrolled", False)
        ):
            return True, 0.0
        return False, 0.0

    def _draw_row_touch_chrome(self, row_rect: pygame.Rect, index: int) -> None:
        pressed, progress = self._row_touch_feedback(index)
        if not pressed:
            return
        pygame.draw.rect(self.screen, self.theme.surface_alt, row_rect, border_radius=8)
        if progress > 0:
            bar_h = 3
            bar_w = max(4, int(row_rect.w * progress))
            pygame.draw.rect(
                self.screen,
                self.theme.accent,
                (row_rect.x, row_rect.bottom - bar_h - 2, bar_w, bar_h),
                border_radius=2,
            )

    def _draw_button(
        self,
        rect: Rect,
        label: str,
        accent: bool = False,
        small: bool = False,
        muted: bool = False,
        danger: bool = False,
        pressed: bool = False,
    ) -> None:
        """Modal/action button. accent=primary commit; danger=destructive; default=dismiss/secondary."""
        if pressed:
            bg = self.theme.accent
            text_color = self.theme.bg
        elif muted:
            bg = self.theme.surface
            text_color = self.theme.muted
        elif danger:
            bg = self.theme.danger
            text_color = self.theme.bg
        elif accent:
            bg = self.theme.accent
            text_color = self.theme.bg
        else:
            bg = self.theme.surface_alt
            text_color = self.theme.text
        if self.theme.soft:
            if pressed:
                bg, text_color = INSTRUMENT.button, accent_tones(self.theme.accent).text
            elif muted:
                bg, text_color = INSTRUMENT.button, soft_tone("icon")
            elif not (accent or danger):
                text_color = soft_tone("pill_text")
        self._draw_button_face(rect, bg, pressed=pressed)
        font = self.font_sm if small else self.font_md
        max_w = max(1, rect.w - 16)
        lines = wrap_text_lines(font, label, max_w, max_lines=2)
        block_h = text_block_height(font, len(lines), line_spacing=2)
        start_y = rect.y + max(0, (rect.h - block_h) // 2)
        for i, line in enumerate(lines):
            surf = font.render(line, True, text_color)
            tx = rect.x + (rect.w - surf.get_width()) // 2
            ty = start_y + i * (font.get_linesize() + 2)
            self.screen.blit(surf, (tx, ty))
    def _draw_rack_back_button(self) -> None:
        """"‹ Rack" on one line, as wide as its text: a wrapped two-line label
        in a narrow button read as two tiny lines."""
        rect = self.rack_back_btn
        if self.theme.soft:
            self._draw_header_face(rect)
        else:
            self._draw_button_face(rect, self.theme.surface)
        surf = self.font_sm.render(RACK_BACK_LABEL, True, soft_tone("icon") if self.theme.soft else self.theme.muted)
        self.screen.blit(surf, (rect.centerx - surf.get_width() // 2, rect.centery - surf.get_height() // 2))

    def _draw_vertical_fader(self, channel: MixerChannel) -> None:
        value = self._mixer_value(channel)
        handle_y = self._value_to_handle_y(channel, value)
        handle_x = channel.column_rect.x + (channel.column_rect.w - FADER_HANDLE_W) // 2
        enabled = self._mixer_channel_enabled(channel)
        if self.theme.soft:
            self._draw_soft_fader(channel, value, handle_y, enabled)
            return

        # Greyed out as a locked toggle is (`_draw_normalize_toggle`, disabled):
        # a hollow handle (surface fill, muted border) and muted text, on a
        # dimmed track. Not the toggle's muted track: a muted bar the length
        # of the fader reads as a full level, the opposite of 0.
        track_color = self.theme.surface_alt if enabled else self.theme.surface
        pygame.draw.rect(self.screen, track_color, channel.track_rect.pygame_rect, border_radius=5)
        limit_y = self._mixer_limit_y(channel) if enabled else None
        if limit_y is not None:
            # The part of the scale this patch can't reach: a dim crosshatch on
            # the track (a solid grey fill was the brightest thing on the
            # panel). The handle stops at its lower edge.
            track = channel.track_rect
            for start, end in crosshatch_segments(track.x, track.y, track.w, limit_y - track.y):
                pygame.draw.line(self.screen, OUT_OF_REACH_HATCH, start, end, 1)

        steps = self._fader_steps(channel)
        if steps is not None:
            # A stepped fader (Oct): a notch across the track at each step.
            self._draw_fader_steps(channel, steps, enabled=enabled)
        else:
            # Tick marks for mixing-board feel
            for tick in range(5):
                ty = channel.track_rect.y + int(channel.track_rect.h * tick / 4)
                pygame.draw.line(
                    self.screen,
                    self.theme.muted,
                    (channel.track_rect.right + 3, ty),
                    (channel.track_rect.right + 8, ty),
                    1,
                )

        handle_color = self.theme.accent if enabled else self.theme.surface
        handle_rect = pygame.Rect(handle_x, handle_y, FADER_HANDLE_W, FADER_HANDLE_H)
        pygame.draw.rect(self.screen, handle_color, handle_rect, border_radius=6)
        pygame.draw.rect(
            self.screen, self.theme.text if enabled else self.theme.muted, handle_rect, width=1, border_radius=6
        )
        pygame.draw.line(
            self.screen,
            self.theme.bg if enabled else self.theme.muted,
            (handle_rect.x + 8, handle_rect.centery),
            (handle_rect.right - 8, handle_rect.centery),
            2,
        )

        control = self._channel_control(channel)
        if control is not None:
            format_for = getattr(control, "format_for", None)
            value_label = (
                format_for(self._channel_target(channel), value) if format_for else control.format(value)
            )
        else:
            value_label = "—"
        val_s = self.font_sm.render(value_label, True, self.theme.muted)
        val_x = channel.column_rect.x + (channel.column_rect.w - val_s.get_width()) // 2
        self.screen.blit(val_s, (val_x, channel.track_rect.bottom + FADER_VALUE_DY))
        self._draw_pin_mark(channel, val_x + val_s.get_width() + PIN_MARK_GAP,
                            channel.track_rect.bottom + FADER_VALUE_DY + val_s.get_height() // 2, self.theme.accent)

        # The Effect fader's label opens the picker even while the fader is
        # greyed out (no effect ticked), so it keeps the live colour.
        label_live = enabled or channel.channel_id == EFFECT_CHANNEL_ID
        label_color = self.theme.text if label_live else self.theme.muted
        label_s = self.font_sm.render(self._mixer_channel_label(channel), True, label_color)
        label_x = channel.column_rect.x + (channel.column_rect.w - label_s.get_width()) // 2
        label_y = channel.track_rect.bottom + FADER_NAME_DY
        self.screen.blit(label_s, (label_x, label_y))
        self._draw_effect_caret(channel, label_color)
    def _draw_pin_mark(self, channel: MixerChannel, x: int, cy: int, color) -> None:
        """A small dot after the value while the control says it is pinned (a
        slot's Level moved off Norm, `LevelControl.pinned`). Nothing otherwise."""
        control = self._channel_control(channel)
        pinned = getattr(control, "pinned", None)
        if pinned is None or not pinned(self._channel_target(channel)):
            return
        pygame.draw.circle(self.screen, color, (x + PIN_MARK_R, cy), PIN_MARK_R)

    def _fader_value_label(self, channel: MixerChannel, value: float) -> str:
        control = self._channel_control(channel)
        if control is None:
            return "—"
        format_for = getattr(control, "format_for", None)
        return format_for(self._channel_target(channel), value) if format_for else control.format(value)

    def _draw_soft_fader(self, channel: MixerChannel, value: float, handle_y: int, enabled: bool) -> None:
        """The soft look's fader: a recessed slot filled from its foot up to the
        cap with the accent gradient, a raised cap with a lit accent line, the
        value in a small well under the slot, and the name. Greyed out, the
        slot is empty and the cap's line is dim. The touch geometry is the flat
        fader's: only the drawing differs."""
        track = channel.track_rect
        soft_skin.draw_recessed(self.screen, track, fill=INSTRUMENT.slot, radius=6)
        cap_mid = handle_y + FADER_HANDLE_H // 2
        accent = self._channel_accent(channel)  # the slot's own shade
        steps = self._fader_steps(channel)
        if enabled and steps is None:
            # A stepped fader (Oct) has no fill: it names a position, not an amount.
            soft_skin.draw_fader_fill(self.screen, track, cap_mid, accent)
        limit_y = self._mixer_limit_y(channel) if enabled else None
        if limit_y is not None:
            for start, end in crosshatch_segments(track.x, track.y, track.w, limit_y - track.y):
                pygame.draw.line(self.screen, OUT_OF_REACH_HATCH, start, end, 1)
        if steps is not None:
            self._draw_fader_steps(channel, steps, enabled=enabled)  # Oct's notches, under the cap
        bar = accent if enabled else soft_tone("font_line")
        soft_skin.draw_fader_cap(self.screen, channel.column_rect.centerx, handle_y, bar)

        value_label = self._fader_value_label(channel, value)
        tones = accent_tones(accent)
        val_s = self.font_xs.render(value_label, True, tones.lcd_text if enabled else soft_tone("font_line"))
        well_w = min(channel.column_rect.w, val_s.get_width() + 12)
        well_h = val_s.get_height() + 2
        well = Rect(channel.column_rect.centerx - well_w // 2, track.bottom + FADER_VALUE_DY - 1, well_w, well_h)
        soft_skin.draw_lcd(self.screen, well)
        self.screen.blit(val_s, (well.centerx - val_s.get_width() // 2, well.y + 1))
        self._draw_pin_mark(channel, well.right + PIN_MARK_GAP, well.centery, accent)

        label_live = enabled or channel.channel_id == EFFECT_CHANNEL_ID
        label_color = soft_tone("icon") if label_live else soft_tone("font_line")
        label_s = self.font_sm.render(self._mixer_channel_label(channel), True, label_color)
        label_x = channel.column_rect.x + (channel.column_rect.w - label_s.get_width()) // 2
        self.screen.blit(label_s, (label_x, track.bottom + FADER_NAME_DY))
        self._draw_effect_caret(channel, label_color)

    def _draw_mixer_strip(self) -> None:
        if getattr(self, "_pane_octave_laid", None) != self._pane_octave_sig():
            self._layout_mixer_strip()  # a patch came into (or left) the slot: Oct shows (or goes)
        for channel in self.mixer_channels:
            self._draw_vertical_fader(channel)
    def _draw_slider(self, rect: Rect, ratio: float, label: str) -> None:
        pygame.draw.rect(self.screen, self.theme.surface_alt, rect.pygame_rect, border_radius=10)
        fill_w = int(rect.w * max(0.0, min(1.0, ratio)))
        if fill_w > 0:
            fill_rect = pygame.Rect(rect.x, rect.y, fill_w, rect.h)
            pygame.draw.rect(self.screen, self.theme.accent, fill_rect, border_radius=10)
        text = self.font_sm.render(label, True, self.theme.muted)
        self.screen.blit(text, (rect.x, rect.y - 22))
    def _peak_meter_color(self, dbfs: float | None):
        bucket = peak_meter_color_dbfs(dbfs)
        if bucket == "ok":
            return self.theme.ok
        if bucket == "warn":
            return PEAK_METER_YELLOW_RGB
        if bucket == "orange":
            return PEAK_METER_ORANGE_RGB
        if bucket == "hot":
            return self.theme.danger
        return self.theme.muted

    def _draw_peak_meter(self, rect: Rect) -> None:
        snap = self.peak_monitor.snapshot()
        label = self.font_sm.render("OUT", True, self.theme.muted)
        label_x = rect.x
        label_y = rect.y + (rect.h - label.get_height()) // 2
        self.screen.blit(label, (label_x, label_y))

        bar_h = label.get_height()
        bar_x = rect.x + label.get_width() + CPU_METER_LABEL_GAP
        bar_y = label_y
        bar_rect = pygame.Rect(bar_x, bar_y, CPU_METER_BAR_W, bar_h)
        self._draw_peak_bar(bar_rect, snap)

    def _draw_peak_bar(self, bar_rect: pygame.Rect, snap: dict) -> None:
        """The OUT meter's bar, in `bar_rect`: the OUT label's own, or the Vol chip's."""
        pygame.draw.rect(self.screen, self.theme.surface_alt, bar_rect, border_radius=3)

        if not snap["online"]:
            dash = self.font_sm.render("—", True, self.theme.muted)
            dash_x = bar_rect.x + (bar_rect.w - dash.get_width()) // 2
            dash_y = bar_rect.y + (bar_rect.h - dash.get_height()) // 2
            self.screen.blit(dash, (dash_x, dash_y))
            return

        clip = bool(snap.get("clip"))
        if clip:
            # The compiled meter's latch: a post-FX sample reached full scale in
            # the last ~1.6 s. Outlined so it reads even after the bar decays.
            pygame.draw.rect(self.screen, self.theme.danger, bar_rect, width=1, border_radius=3)
        ratio = max(0.0, min(1.0, float(snap["ratio"] or 0.0)))
        if ratio <= 0.0:
            return
        fill_h = max(1, int(bar_rect.h * ratio))
        fill_rect = pygame.Rect(bar_rect.x, bar_rect.bottom - fill_h, bar_rect.w, fill_h)
        pygame.draw.rect(
            self.screen,
            self.theme.danger if clip else self._peak_meter_color(snap["dbfs"]),
            fill_rect,
            border_radius=3,
        )

    def _cpu_meter_color(self, percent: float) -> tuple[int, int, int]:
        if percent < 40.0:
            return self.theme.ok
        if percent < 75.0:
            return self.theme.playing
        return self.theme.danger
    def _draw_cpu_meter(self, rect: Rect) -> None:
        snap = self.cpu_monitor.snapshot()
        self._note_header_item(rect)  # plain: not a control, so no face
        label = self.font_sm.render("CPU", True, self.theme.muted)
        label_x = rect.x
        label_y = rect.y + (rect.h - label.get_height()) // 2
        self.screen.blit(label, (label_x, label_y))

        bar_h = label.get_height()
        bar_x = rect.x + label.get_width() + CPU_METER_LABEL_GAP
        bar_y = label_y
        bar_rect = pygame.Rect(bar_x, bar_y, CPU_METER_BAR_W, bar_h)
        pygame.draw.rect(self.screen, self.theme.surface_alt, bar_rect, border_radius=3)

        if not snap["online"] or snap["percent"] is None:
            dash = self.font_sm.render("—", True, self.theme.muted)
            dash_x = bar_rect.x + (bar_rect.w - dash.get_width()) // 2
            dash_y = bar_rect.y + (bar_rect.h - dash.get_height()) // 2
            self.screen.blit(dash, (dash_x, dash_y))
            return

        percent = max(0.0, min(100.0, float(snap["percent"])))
        fill_h = max(1, int(bar_rect.h * (percent / 100.0)))
        fill_rect = pygame.Rect(bar_rect.x, bar_rect.bottom - fill_h, bar_rect.w, fill_h)
        pygame.draw.rect(
            self.screen,
            self._cpu_meter_color(percent),
            fill_rect,
            border_radius=3,
        )

    def _draw_engine_hud(self, rect: Rect) -> None:
        if rect.w <= 0:
            return
        state = self.engine_monitor.snapshot()
        if not engine_hud_should_show(state):
            return
        label = engine_hud_label(state)
        if not label:
            return
        semantic = engine_hud_semantic(state)
        fill = self.theme.surface_alt
        text_color = self._semantic_color(semantic)
        pygame.draw.rect(self.screen, fill, rect.pygame_rect, border_radius=8)
        badge = self.font_sm.render(label, True, text_color)
        self.screen.blit(
            badge,
            (
                rect.x + (rect.w - badge.get_width()) // 2,
                rect.y + (rect.h - badge.get_height()) // 2,
            ),
        )

    def _draw_looper_sweep(self, track, progress: float, color) -> None:
        """Fill the track, blending the leading edge by its fractional pixel.

        Truncating to whole pixels quantizes the sweep into steps you can see:
        the header affords only a few dozen pixels, so the edge would move once
        every ~30 ms. Carrying the remainder as alpha restores the motion.
        """
        span = max(0.0, min(1.0, progress)) * track.w
        whole = int(span)
        if whole > 0:
            pygame.draw.rect(
                self.screen, color,
                pygame.Rect(track.x, track.y, whole, track.h), border_radius=3,
            )
        remainder = span - whole
        if remainder > 0.0 and whole < track.w:
            rgb = pygame.Color(color)
            edge = pygame.Surface((1, track.h), pygame.SRCALPHA)
            edge.fill((rgb.r, rgb.g, rgb.b, int(remainder * 255)))
            self.screen.blit(edge, (track.x + whole, track.y))

    def _looper_pane_open(self) -> bool:
        """The looper songs pane is the carousel's current stop."""
        return (
            self._browse_carousel_active()
            and self._browse_carousel.stop == "filter"
            and getattr(self, "_browse_left_pane_mode", "filter") == "looper"
        )

    def _draw_looper_tab(self, rect: Rect) -> None:
        """The Looper tab (Rack on): the HUD in a tab like the slot tabs, with a
        looper glyph; the accent edge shows the songs pane is open. The sweep,
        the count and the clock tempo are the HUD's own, drawn inside it."""
        if rect.w <= 0:
            return
        open_ = self._looper_pane_open()
        self._draw_tab_face(rect, open_, "header:looper")
        glyph = Rect(rect.x + 4, rect.y + (rect.h - 28) // 2, 28, 28)
        if self.theme.soft:
            glyph_colour = accent_tones(self.theme.accent).text if open_ else soft_tone("icon")
        else:
            glyph_colour = self.theme.accent if open_ else self.theme.text
        draw_looper_icon(self.screen, glyph, glyph_colour)
        inner_x = glyph.right + 2
        self._draw_looper_hud(
            Rect(inner_x, rect.y + (rect.h - LOOPER_HUD_H) // 2, max(0, rect.right - inner_x), LOOPER_HUD_H)
        )

    def _draw_looper_hud(self, rect: Rect) -> None:
        if rect.w <= 0:
            return
        snap = self.looper_monitor.snapshot() or {}
        sl = snap.get("sl") or {}
        enabled = getattr(self, "show_looper_hud", True)
        if not looper_should_show(sl, user_enabled=enabled):
            # No looper grid to sweep. Fall back to the plain tempo readout —
            # the badge's ORIGINAL meaning, orphaned when the sweep landed
            # (f069648) and dead in production until 2026-08-26: the sweep needs
            # sl["bpm"], which only mpe-looper-session publishes, and that unit
            # is deliberately not started at boot. So with the looper off the
            # badge vanished with no explanation even while a clock was synced.
            if clock_tempo_should_show(snap, user_enabled=enabled):
                self._draw_tempo_readout(rect, clock_tempo_label(snap))
            return

        accent = self.theme.accent
        muted = self.theme.muted
        track = self.theme.surface

        progress = looper_bar_progress(sl)
        label = looper_beat_label(sl)
        running = looper_is_running(sl)
        segments = looper_segment_count(sl)
        live_seg = looper_beat_index(sl) if running else None

        pad_x = LOOPER_HUD_PAD_X
        bar_y = rect.y + LOOPER_HUD_V_PAD
        bar_h = max(10, rect.h - LOOPER_HUD_V_PAD * 2)

        # Dropped periods outrank the bar counter when the graph is in trouble.
        badge = looper_health_badge(sl)
        if badge is not None:
            label, severity = badge
            frac_color = self.theme.danger if severity == "danger" else self.theme.playing
        else:
            frac_color = accent if running else self.theme.text

        frac_surf = self.font_sm.render(label, True, frac_color) if label else None
        frac_w = frac_surf.get_width() if frac_surf else 0

        bar_x = rect.x + pad_x
        bar_w = max(0, rect.w - pad_x * 2 - frac_w - (LOOPER_HUD_COUNTER_GAP if frac_w else 0))
        if bar_w > 0:
            track_rect = pygame.Rect(bar_x, bar_y, bar_w, bar_h)
            pygame.draw.rect(self.screen, track, track_rect, border_radius=3)
            if running and progress is not None:
                self._draw_looper_sweep(track_rect, progress, accent)
            # Discrete beat marker. The sweep gives continuous position but not
            # the exact instant a beat lands; lighting the live segment changes
            # on the beat, so the eye gets both.
            if live_seg is not None:
                seg_x0 = bar_x + round(bar_w * live_seg / segments)
                seg_x1 = bar_x + round(bar_w * (live_seg + 1) / segments)
                pulse = pygame.Surface((max(1, seg_x1 - seg_x0), bar_h), pygame.SRCALPHA)
                c = pygame.Color(self.theme.text)
                pulse.fill((c.r, c.g, c.b, 60))
                self.screen.blit(pulse, (seg_x0, bar_y))
            # Bar lines are heavier than beat lines: the bar is what you count.
            for i in range(1, segments):
                tick_x = bar_x + round(bar_w * i / segments)
                on_bar = i % 4 == 0
                if not on_bar and segments > 8:
                    continue  # too dense to read once the phrase is long
                pygame.draw.line(
                    self.screen,
                    muted if on_bar else self.theme.surface_alt,
                    (tick_x, bar_y),
                    (tick_x, bar_y + bar_h - 1),
                )
            pygame.draw.rect(self.screen, muted, track_rect, width=1, border_radius=3)

        if frac_surf is not None:
            self.screen.blit(
                frac_surf,
                (rect.right - pad_x - frac_w,
                 rect.y + (rect.h - frac_surf.get_height()) // 2),
            )

    def _draw_tempo_readout(self, rect: Rect, label: str) -> None:
        """Right-aligned BPM text where the sweep would be. No bar: without a
        loop length there is no phrase to draw a position within, and a bar
        that never moves reads as a broken sweep rather than as 'no loop'."""
        if not label or rect.w <= 0:
            return
        surf = self.font_sm.render(f"{label} BPM", True, self.theme.muted)
        self.screen.blit(
            surf,
            (rect.right - LOOPER_HUD_PAD_X - surf.get_width(),
             rect.y + (rect.h - surf.get_height()) // 2),
        )

    def _draw_audio_profile_badge(self, rect: Rect) -> None:
        label = header_badge_label()
        from patch_browser.usb_audio_recovery import is_recovering

        recovering = label == "Sync"
        usb = label == "USB" or recovering
        fill = self.theme.surface_alt
        if recovering:
            text_color = self.theme.accent
        else:
            text_color = self.theme.accent if usb else self.theme.muted
        if self.theme.soft:
            text_color = accent_tones(self.theme.accent).text if (usb or recovering) else soft_tone("pill_text")
        if self.theme.soft:
            self._draw_header_face(rect, self._pressed("header:badge"))
        else:
            self._draw_button_face(rect, fill)
        badge = self.font_sm.render(label, True, text_color)
        self.screen.blit(
            badge,
            (
                rect.x + (rect.w - badge.get_width()) // 2,
                rect.y + (rect.h - badge.get_height()) // 2,
            ),
        )

    def _draw_status_bar(self) -> None:
        self._header_items = []
        if not self.theme.soft:  # the soft look's pills sit on the page itself
            pygame.draw.rect(self.screen, self.theme.surface, self.status_rect.pygame_rect, border_radius=10)
        elif soft_skin.HEADER_VARIANT == "B":
            self._draw_header_strip()
        if self.loaded_patch_info:
            title = self.loaded_patch_info["name"]
            subtitle = self.loaded_patch_info["category"]
        else:
            title = "No patch loaded"
            subtitle = "Select a patch from the left list"

        from patch_browser.usb_audio_recovery import status_subtitle

        recovery_hint = status_subtitle()
        if recovery_hint:
            subtitle = recovery_hint

        self._refresh_engine_slots()
        if self.home_view == VIEW_RACK:
            if self._scenes_button_natural_w() != getattr(self, "_scenes_btn_laid_w", None):
                self._layout()  # the scene's name or its dot changed what the button wants
            self._draw_scenes_button()
            self._draw_status_bar_widgets()
            return
        if self.rack_back_btn.w > 0:
            self._draw_rack_back_button()
        if self._engine_slots_visible():
            self._draw_engine_slots()
            self._draw_status_bar_widgets()
            return
        title_x = getattr(self, "status_title_x", self.status_rect.x + 12)
        widget_left = getattr(self, "looper_hud_rect", self.audio_profile_badge_rect).x
        if widget_left <= title_x or getattr(self, "looper_hud_rect", Rect(0, 0, 0, 0)).w <= 0:
            widget_left = getattr(self, "looper_hud_rect", self.audio_profile_badge_rect).x
        if widget_left <= title_x:
            widget_left = self.audio_profile_badge_rect.x
        title_max_w = max(1, widget_left - title_x - 12)
        title_lines = wrap_text_lines(self.font_md, title, title_max_w, max_lines=1)
        self.screen.blit(
            self.font_md.render(title_lines[0], True, self.theme.text),
            (title_x, self.status_rect.y + 6),
        )
        sub_lines = wrap_text_lines(self.font_sm, subtitle, title_max_w, max_lines=1)
        sub_color = self.theme.accent if recovery_hint else self.theme.muted
        self.screen.blit(
            self.font_sm.render(sub_lines[0], True, sub_color),
            (title_x, self.status_rect.y + 26),
        )
        self._draw_status_bar_widgets()

    def _draw_overflow_glyph(self, rect: Rect, pressed: bool) -> None:
        """Soft: the "⋯" alone, no face. The whole `rect` is still its target."""
        self._note_header_item(rect)
        colour = accent_tones(self.theme.accent).text if pressed else soft_tone("icon")
        glyph = self.font_sm.render("⋯", True, colour)
        self.screen.blit(glyph, (rect.centerx - glyph.get_width() // 2, rect.centery - glyph.get_height() // 2))

    def _draw_update_badge(self, rect: Rect) -> None:
        """An update is waiting: an accent dot at the top right of the Settings button.
        The only notice there is. Hidden while an install is running."""
        if self._update_status_reader().view.badge:
            pygame.draw.circle(self.screen, self.theme.accent, (rect.right - 9, rect.y + 9), 4)

    def _draw_status_bar_widgets(self) -> None:
        if self.rack_home_on:
            if self._looper_tab_on():
                self._draw_looper_tab(self.looper_hud_rect)
        elif getattr(self, "show_looper_hud", True):
            self._draw_looper_hud(self.looper_hud_rect)
        if self.audio_profile_badge_rect.w > 0:
            self._draw_audio_profile_badge(self.audio_profile_badge_rect)
        if self.vol_chip_rect.w > 0:
            self._draw_vol_chip()  # the OUT meter, as the master Vol's chip
        elif self.show_peak_meter:
            self._draw_peak_meter(self.peak_meter_rect)
        if self.show_cpu_meter:
            self._draw_cpu_meter(self.cpu_meter_rect)
        if self.theme.soft:
            self._draw_overflow_glyph(self.system_settings_btn, self._pressed("header:settings"))
            if soft_skin.HEADER_VARIANT == "B":
                self._draw_header_dividers()
        else:
            self._draw_button(
                self.system_settings_btn,
                "⋯",
                small=True,
                muted=True,
                pressed=self._pressed("header:settings"),
            )
        self._draw_update_badge(self.system_settings_btn)
        self._draw_hairline(
            self.status_rect.bottom - 1,
            self.status_rect.x + 12,
            self.status_rect.right - 12,
        )
    def _draw_left_nav_collapsed(self) -> None:
        pygame.draw.rect(self.screen, self.theme.surface, self.left_panel_rect.pygame_rect, border_radius=10)
        expand_rect = Rect(
            self.left_panel_rect.x + 4,
            self.left_panel_rect.y + 8,
            self.left_panel_rect.w - 8,
            32,
        )
        self._draw_icon_button(expand_rect, "panel_open", muted=True)
    def _draw_all_patches_list(self) -> None:
        pygame.draw.rect(self.screen, self.theme.surface, self.nav_list.rect.pygame_rect, border_radius=10)
        clip = self.screen.get_clip()
        self.screen.set_clip(self.nav_list.rect.pygame_rect)

        patches = self._all_patches_display_flat
        if not patches:
            self.screen.set_clip(clip)
            return

        row_h = self.nav_list.row_height
        start = int(self.nav_list._scroll_pixels // row_h)
        sub_pixel = self.nav_list._scroll_pixels - start * row_h
        end = min(len(patches), start + self.nav_list.visible_count() + 3)
        y = self.nav_list.rect.y + self.nav_list.padding - int(sub_pixel)

        for index in range(start, end):
            patch = patches[index]
            row_rect = pygame.Rect(
                self.nav_list.rect.x + 4,
                y,
                self.nav_list.rect.w - 8,
                row_h - 2,
            )
            is_loaded = self.nav_list.loaded_marker_index == index
            self._draw_row_touch_chrome(row_rect, index)
            if is_loaded:
                pygame.draw.rect(self.screen, self.theme.surface_alt, row_rect, border_radius=8)

            favorited = self._patch_is_favorited(patch)
            heart = "♥" if favorited else "♡"
            heart_color = self.theme.accent if favorited else self.theme.muted
            heart_s = self.font_sm.render(heart, True, heart_color)
            self.screen.blit(heart_s, (row_rect.x + 6, row_rect.y + 8))

            name_max_w = max(1, row_rect.w - 34)
            name_clipped = ellipsize_text(self.font_md, patch["name"], name_max_w)
            name_color = self.theme.text if is_loaded else self.theme.muted
            name_s = self.font_md.render(name_clipped, True, name_color)
            self.screen.blit(name_s, (row_rect.x + 26, row_rect.y + 6))

            folder_clipped = ellipsize_text(
                self.font_sm,
                patch_list_subtitle(patch),
                name_max_w,
            )
            folder_s = self.font_sm.render(folder_clipped, True, self.theme.muted)
            self.screen.blit(folder_s, (row_rect.x + 26, row_rect.y + 26))

            if is_loaded:
                pygame.draw.circle(
                    self.screen,
                    self.theme.accent,
                    (row_rect.right - 12, row_rect.centery),
                    4,
                )

            y += row_h

        self.screen.set_clip(clip)

    def _draw_browse_patches_list(self) -> None:
        pygame.draw.rect(self.screen, self.theme.surface, self.nav_list.rect.pygame_rect, border_radius=10)
        clip = self.screen.get_clip()
        self.screen.set_clip(self.nav_list.rect.pygame_rect)

        entries = self._browse_nav_entries
        if not entries:
            self.screen.set_clip(clip)
            return

        for index, y, row_h in self.nav_list.visible_rows():
            entry = entries[index]
            row_rect = pygame.Rect(
                self.nav_list.rect.x + 4,
                y,
                self.nav_list.rect.w - 8,
                row_h - 2,
            )
            if entry["kind"] == HEADER_KIND:
                self._draw_section_header(row_rect, entry)
                continue
            is_highlight = self.nav_list.highlight_index == index
            is_loaded = self.nav_list.loaded_marker_index == index
            self._draw_row_touch_chrome(row_rect, index)
            if is_highlight or is_loaded:
                pygame.draw.rect(self.screen, self.theme.surface_alt, row_rect, border_radius=8)

            text_color = self.theme.text if is_highlight or is_loaded else self.theme.muted
            if entry["kind"] == "patch" and (entry["patch"].get("missing") or entry.get("blocked")):
                text_color = self.theme.muted  # greyed: nothing to load, or no room for it
            name_max_w = max(1, row_rect.w - 28)
            if entry["kind"] == "folder":
                clipped = ellipsize_text(self.font_md, entry["label"], name_max_w)
                name_s = self.font_md.render(clipped, True, text_color)
                ty = row_rect.y + (row_rect.h - name_s.get_height()) // 2
                self.screen.blit(name_s, (row_rect.x + 10, ty))
            else:
                patch = entry["patch"]
                if patch.get("missing"):
                    subtitle = "Missing - hold to remove"
                elif entry.get("blocked"):
                    subtitle = entry["blocked"]
                elif entry.get("sectioned"):
                    # Under a section header the instrument line would repeat
                    # the header (Mitch, 2026-10-13): the name alone, centred
                    # in the unchanged 58 px row so the tap target stays put.
                    # A provider may name one to tell repeated rows apart.
                    subtitle = entry.get("subtitle", "")
                elif self._instrument_filter_active():
                    subtitle = patch_browse_subtitle(patch)
                else:
                    subtitle = patch_browse_instrument_subtitle(patch)
                name_clipped = ellipsize_text(self.font_md, patch["name"], name_max_w)
                name_s = self.font_md.render(name_clipped, True, text_color)
                if subtitle:
                    self.screen.blit(name_s, (row_rect.x + 10, row_rect.y + 6))
                    inst_clipped = ellipsize_text(self.font_sm, subtitle, name_max_w)
                    inst_s = self.font_sm.render(
                        inst_clipped, True, text_color if patch.get("missing") else self.theme.muted
                    )
                    self.screen.blit(inst_s, (row_rect.x + 10, row_rect.y + 26))
                else:
                    ty = row_rect.y + (row_rect.h - name_s.get_height()) // 2
                    self.screen.blit(name_s, (row_rect.x + 10, ty))

            if is_loaded:
                pygame.draw.circle(
                    self.screen,
                    self.theme.accent,
                    (row_rect.right - 16, row_rect.centery),
                    5,
                )

        self.screen.set_clip(clip)

    def _draw_section_header(self, row_rect: pygame.Rect, entry: dict) -> None:
        """Favorites section heading: accent caps, count, rule. No row chrome:
        it is not a button."""
        count_s = self.font_sm.render(str(entry["count"]), True, self.theme.muted)
        label_w = max(1, row_rect.w - 12 - count_s.get_width() - 10)
        label = ellipsize_text(self.font_sm, entry["label"].upper(), label_w)
        label_s = self.font_sm.render(label, True, self.theme.accent)
        ty = row_rect.bottom - label_s.get_height() - 4
        self.screen.blit(label_s, (row_rect.x + 6, ty))
        self.screen.blit(count_s, (row_rect.right - 6 - count_s.get_width(), ty))
        pygame.draw.line(
            self.screen,
            self.theme.muted,
            (row_rect.x + 6, row_rect.bottom),
            (row_rect.right - 6, row_rect.bottom),
            1,
        )

    def _draw_jump_strip(self) -> None:
        rect = self.jump_strip_rect
        if rect.w <= 0:
            return
        sections = self._jump_strip_sections()
        capturing = getattr(self, "_jump_strip_capture", False)
        if sections or not self.theme.soft:  # Soft's plain scroll slot needs no panel behind it
            pygame.draw.rect(self.screen, self.theme.surface_alt, rect.pygame_rect, border_radius=8)
        if sections:
            top_index = self.nav_list.index_at_content_y(self.nav_list.scroll_pixels) or 0
            current = 0
            for i, (_group, header_index) in enumerate(sections):
                if header_index <= top_index:
                    current = i
            pressed = getattr(self, "_jump_strip_cell", None) if capturing else None
            count = len(sections)
            for i, (group, _header_index) in enumerate(sections):
                y0, y1 = section_cell_bounds(i, rect.y, rect.h, count)
                pill = pygame.Rect(rect.x + 3, y0 + 1, rect.w - 6, max(4, y1 - y0 - 2))
                # The section at the top of the list is filled (inverted text),
                # so it reads in every accent style, Monochrome included, where
                # accent and text are one colour.
                if i == current:
                    pygame.draw.rect(self.screen, self.theme.accent, pill, border_radius=6)
                if i == pressed:
                    pygame.draw.rect(self.screen, self.theme.text, pill, width=2, border_radius=6)
                color = self.theme.bg if i == current else self.theme.text
                tag = self.font_xs.render(section_tag(group), True, color)
                tx = rect.x + (rect.w - tag.get_width()) // 2
                ty = y0 + max(0, (y1 - y0 - tag.get_height()) // 2)
                self.screen.blit(tag, (tx, ty))
            return
        nav = self.nav_list
        thumb_h = self._jump_strip_thumb_h()
        max_scroll = nav.max_scroll_pixels()
        fraction = nav.scroll_pixels / max_scroll if max_scroll > 0 else 0.0
        track_x = rect.centerx
        if self.theme.soft:
            # A quiet recessed slot and a small raised thumb, like a fader's:
            # neutral at rest, the accent only while a finger holds it.
            slot_w = 6
            slot = Rect(track_x - slot_w // 2, rect.y + 8, slot_w, max(1, rect.h - 16))
            soft_skin.draw_recessed(self.screen, slot, fill=INSTRUMENT.slot, radius=slot_w // 2,
                                    style=soft_skin.STRIP_INSET)
            ty = thumb_top(fraction, rect.y, rect.h, thumb_h)
            thumb_w = min(12, max(6, rect.w - 16))
            fill = self.theme.accent if capturing else (0x3E, 0x3F, 0x45)  # quiet grey, a step above a cap
            soft_skin.draw_raised(self.screen, Rect(track_x - thumb_w // 2, ty, thumb_w, thumb_h), fill=fill,
                                  radius=thumb_w // 2, style=soft_skin.BUTTON_RAISE)
            return
        pygame.draw.line(
            self.screen,
            self.theme.muted,
            (track_x, rect.y + 8),
            (track_x, rect.bottom - 8),
            1,
        )
        ty = thumb_top(fraction, rect.y, rect.h, thumb_h)
        thumb = pygame.Rect(rect.x + 8, ty, rect.w - 16, thumb_h)
        pygame.draw.rect(
            self.screen,
            self.theme.accent if capturing else self.theme.muted,
            thumb,
            border_radius=6,
        )

    def _draw_az_rail(self) -> None:
        if self.az_rail_rect.w <= 0:
            return
        pygame.draw.rect(
            self.screen,
            self.theme.surface,
            self.az_rail_rect.pygame_rect,
            border_radius=8,
        )
        now = time.time()
        active_letter = getattr(self, "_az_rail_active_letter", None)
        active_until = getattr(self, "_az_rail_active_until", 0.0)
        scrub_letter = getattr(self, "_az_rail_scrub_letter", None)
        capturing = getattr(self, "_az_rail_capture", False)
        for letter, rect in self.az_rail_letter_rects:
            has_patches = letter in self._all_patches_display_letter_index
            is_active = letter == active_letter and now < active_until
            is_pressed = capturing and letter == scrub_letter
            if is_active or is_pressed:
                pill = pygame.Rect(
                    rect.x - 8,
                    rect.y + 1,
                    rect.w + 10,
                    max(rect.h - 2, 10),
                )
                pygame.draw.rect(self.screen, self.theme.surface_alt, pill, border_radius=6)
                pygame.draw.rect(self.screen, self.theme.accent, pill, width=2, border_radius=6)
            label = "#" if letter == "#" else letter
            if is_active or is_pressed:
                color = self.theme.accent
            elif has_patches:
                color = self.theme.text
            else:
                color = self.theme.muted
            text = self.font_sm.render(label, True, color)
            tx = rect.x + (rect.w - text.get_width()) // 2
            ty = rect.y + max(0, (rect.h - text.get_height()) // 2)
            self.screen.blit(text, (tx, ty))

    def _draw_left_nav_expanded(self) -> None:
        pygame.draw.rect(self.screen, self.theme.surface, self.left_panel_rect.pygame_rect, border_radius=10)

        self._draw_nav_header()
        self._draw_folder_title_bar()

        if self.left_nav_mode == LeftNavMode.ALL_PATCHES:
            self._draw_all_patches_list()
            self._draw_az_rail()
        elif self.left_nav_mode == LeftNavMode.PATCHES:
            self._draw_browse_patches_list()
            self._draw_jump_strip()
        else:
            font = self.font_sm
            self.nav_list.row_touch_feedback = self._row_touch_feedback
            self.nav_list.draw(self.screen, font, self.theme)
            self.nav_list.row_touch_feedback = None
    def _main_detail_fill(self) -> tuple[int, int, int]:
        """The fader pane's canvas: the Rack card's own fill on the Patch screen
        (the control section is a card, like a Rack slot), and the open card's
        fill inside the Rack's open card, or the card would show only its header."""
        if self._detail_title_hidden():
            from patch_browser.rack_home import expanded_fill

            return expanded_fill(self.theme.bg)
        from patch_browser.rack_home import card_fill

        return card_fill(self.theme.bg)

    def _draw_main_detail(self) -> None:
        """The patch title on the page, and the controls in a rounded card under
        it (the Rack's card fill and radius). The open Rack card's pane is the
        whole card, with no title: its header has the name."""
        if self._detail_title_hidden() or not self.detail_patch:
            card = self.main_rect
        else:
            card = self.control_card_rect
        if self.theme.soft:
            # No card: on the Patch screen the controls sit on the page itself
            # (Mitch 2026-12-08: minimal, and the faders no longer overhang a
            # card edge); inside the open Rack card they sit on that card.
            pass
        else:
            pygame.draw.rect(self.screen, self._main_detail_fill(), card.pygame_rect, border_radius=10)
        self._draw_patch_controller_chip()

        if not self.detail_patch:
            hint = self.font_md.render("Select a patch", True, self.theme.muted)
            sub = self.font_sm.render("Patch controls appear here", True, self.theme.muted)
            self.screen.blit(
                hint,
                (self.main_rect.x + 24, self.main_rect.centery - 30),
            )
            self.screen.blit(
                sub,
                (self.main_rect.x + 24, self.main_rect.centery),
            )
            return

        name_lines, cat_lines, name_y, cat_y, _header_bottom = self._detail_title_block()
        title_x = self.main_rect.x + CARD_PAD + 2  # lined up with a Rack card's text
        blit_text_block(
            self.screen,
            self.font_lg,
            name_lines,
            title_x,
            name_y,
            self.theme.text,
            line_spacing=4,
        )

        blit_text_block(
            self.screen,
            self.font_sm,
            cat_lines,
            title_x,
            cat_y,
            self.theme.muted,
            line_spacing=2,
        )

        self._draw_mixer_strip()
        if self._normalize_toggle_shown():
            self._draw_normalize_toggle(
                self.normalize_btn,
                self._normalization_enabled_for_detail(),
                has_gain=self._normalization_has_gain(),
                disabled=not self.loader.normalization.is_globally_enabled(),
            )
        self._draw_heart_icon(self.favorites_btn, self._patch_is_favorited(self.detail_patch))
        self._draw_mod_wheel_row()
    def _draw_mod_wheel_row(self) -> None:
        """The switch is the setting (on = Effect); its label is where the knob
        goes now. Not drawn for a patch with no mod-wheel routing
        (`_mod_wheel_switch_shown`): the knob goes to the effect regardless."""
        if not self._mod_wheel_switch_shown():
            return
        self._layout_mod_wheel_row()  # the label may have changed (effects ticked): the row follows it
        self._draw_normalize_toggle(
            self.mod_wheel_switch_rect,
            self.fx_model.target == MOD_WHEEL_EFFECT,
            has_gain=True,
            label=self._mod_knob_switch_label(),
            compact=self.mod_wheel_slot_rect.w < 180,
            label_max_w=max(1, self._mod_wheel_label_w),
        )
    def _draw_browser(self) -> None:
        self.screen.fill(self.theme.bg)
        self._draw_status_bar()
        if self.home_view == VIEW_RACK:
            self._draw_rack()
            self._draw_vol_popover()
            return
        self._draw_browse_filter_pane()

        if self.left_nav_collapsed:
            self._draw_left_nav_collapsed()
        else:
            self._draw_left_nav_expanded()

        if self.left_nav_mode != LeftNavMode.ALL_PATCHES:
            self._draw_main_detail()
        self._draw_vol_popover()

    def _draw_settings_action_row(
        self,
        rect: Rect,
        label: str,
        *,
        muted: bool = False,
        pressed: bool = False,
    ) -> None:
        if pressed:
            bg = self.theme.accent
            text_color = self.theme.bg
        else:
            bg = self.theme.surface_alt if muted else self.theme.surface
            text_color = self.theme.muted if muted else self.theme.text
        pygame.draw.rect(self.screen, bg, rect.pygame_rect, border_radius=10)
        self._draw_settings_row_text(rect, "action", label, None, text_color, text_color, center_alone=True)

    def _draw_settings(self) -> None:
        self._draw_browser()
        self._draw_settings_panel()

    def _draw_audio_profile_switch_overlay(self) -> None:
        """Blocking overlay while set-audio-profile.sh runs off the main thread."""
        self._draw_modal_backdrop(legacy_alpha=170)
        panel_w = min(420, self.width - 48)
        panel_h = 160
        panel = Rect((self.width - panel_w) // 2, (self.height - panel_h) // 2, panel_w, panel_h)
        self._draw_elevated_panel(panel, border_radius=16)

        elapsed = time.monotonic() - getattr(self, "_audio_profile_switch_started", time.monotonic())
        title = self.font_md.render("Switching audio…", True, self.theme.text)
        self.screen.blit(title, (panel.x + 24, panel.y + 28))

        from patch_browser.audio_profile import profile_switch_overlay_hint

        target = getattr(self, "_audio_profile_switch_target", None)
        progress = getattr(self, "_audio_switch_progress_hint", "") or ""
        static = profile_switch_overlay_hint(target) if target else "Restarting Surge for new audio route"
        hint = progress or static
        draw_wrapped_text_in_rect(
            self.screen,
            self.font_sm,
            hint,
            panel.x + 24,
            panel.y + 64,
            panel.w - 48,
            48,
            self.theme.muted,
            max_lines=2,
        )

        spin_y = panel.y + panel.h - 44
        phase = shutdown_animation_phase(elapsed)
        dot_count = 8
        radius = 14
        cx = panel.x + panel.w // 2
        cy = spin_y
        for i in range(dot_count):
            angle = (phase + i / dot_count) * 6.28318
            x = int(cx + radius * math.cos(angle))
            y = int(cy + radius * math.sin(angle))
            alpha = int(40 + 215 * (i / dot_count))
            color = tuple(min(255, int(c * alpha / 255)) for c in self.theme.accent)
            pygame.draw.circle(self.screen, color, (x, y), 4)

    def _draw_surge_audio_switch_overlay(self) -> None:
        """Blocking overlay while set-surge-audio.sh runs off the main thread."""
        self._draw_modal_backdrop(legacy_alpha=170)
        panel_w = min(420, self.width - 48)
        panel_h = 160
        panel = Rect((self.width - panel_w) // 2, (self.height - panel_h) // 2, panel_w, panel_h)
        self._draw_elevated_panel(panel, border_radius=16)

        elapsed = time.monotonic() - getattr(self, "_surge_audio_switch_started", time.monotonic())
        title = self.font_md.render("Applying audio settings…", True, self.theme.text)
        self.screen.blit(title, (panel.x + 24, panel.y + 28))

        hint = getattr(self, "_surge_audio_switch_hint", "") or "Restarting Surge"
        draw_wrapped_text_in_rect(
            self.screen,
            self.font_sm,
            hint,
            panel.x + 24,
            panel.y + 64,
            panel.w - 48,
            48,
            self.theme.muted,
            max_lines=2,
        )

        spin_y = panel.y + panel.h - 44
        phase = shutdown_animation_phase(elapsed)
        dot_count = 8
        radius = 14
        cx = panel.x + panel.w // 2
        cy = spin_y
        for i in range(dot_count):
            angle = (phase + i / dot_count) * 6.28318
            x = int(cx + radius * math.cos(angle))
            y = int(cy + radius * math.sin(angle))
            alpha = int(40 + 215 * (i / dot_count))
            color = tuple(min(255, int(c * alpha / 255)) for c in self.theme.accent)
            pygame.draw.circle(self.screen, color, (x, y), 4)

    def _draw_power_menu(self) -> None:
        self._draw_modal_backdrop(legacy_alpha=120)

        panel_w = min(360, self.width - 48)
        panel_h = 280
        panel = Rect((self.width - panel_w) // 2, (self.height - panel_h) // 2, panel_w, panel_h)
        self._draw_modal_shell(panel, border_radius=16)

        self.screen.blit(self.font_md.render("Power", True, self.theme.text), (panel.x + 24, panel.y + 20))

        self._power_option_rects = []
        y = panel.y + 70
        power_ids = ("power:shutdown", "power:restart", "power:cancel")
        for i, option in enumerate(["Shut down", "Restart", "Cancel"]):
            rect = Rect(panel.x + 24, y, panel.w - 48, SETTINGS_ROW_H)
            self._power_option_rects.append(rect)
            self._draw_touch_row(
                rect,
                option,
                pressed=self._pressed(power_ids[i]),
                danger=option != "Cancel",
            )
            y += SETTINGS_ROW_H + SETTINGS_ROW_GAP
    def _draw_power_confirm(self) -> None:
        self._draw_modal_backdrop(legacy_alpha=150)

        panel_w = min(420, self.width - 48)
        panel_h = 220
        panel = Rect((self.width - panel_w) // 2, (self.height - panel_h) // 2, panel_w, panel_h)
        self._draw_modal_shell(panel, border_radius=16)

        action = "Shut down?" if self.power_action == "shutdown" else "Restart?"
        self.screen.blit(
            self.font_md.render(action, True, self._semantic_color("danger")),
            (panel.x + 24, panel.y + 24),
        )

        self._confirm_no = Rect(panel.x + 24, panel.y + 100, (panel.w - 60) // 2, 52)
        self._confirm_yes = Rect(self._confirm_no.x + self._confirm_no.w + 12, panel.y + 100, (panel.w - 60) // 2, 52)
        self._draw_button(self._confirm_no, "Cancel", pressed=self._pressed("confirm:cancel"))
        self._draw_button(self._confirm_yes, "Confirm", danger=True, pressed=self._pressed("confirm:yes"))

    def _draw_theme_section_label(self, x: int, y: int, label: str) -> None:
        self.screen.blit(self.font_sm.render(label, True, self.theme.muted), (x, y))

    def _draw_touch_row(
        self,
        rect: Rect,
        label: str,
        *,
        pressed: bool = False,
        selected: bool = False,
        danger: bool = False,
        muted: bool = False,
    ) -> None:
        if pressed:
            bg = self.theme.accent
            text_color = self.theme.bg
        elif muted:
            bg = self.theme.surface_alt
            text_color = self.theme.muted
        else:
            bg = self.theme.surface_alt
            text_color = self.theme.danger if danger else self.theme.text
        pygame.draw.rect(self.screen, bg, rect.pygame_rect, border_radius=10)
        if selected and not pressed:
            pygame.draw.rect(self.screen, self.theme.accent, rect.pygame_rect, width=2, border_radius=10)
            text_color = self.theme.accent
        self.screen.blit(
            self.font_md.render(label, True, text_color),
            (rect.x + 16, rect.y + (rect.h - self.font_md.get_height()) // 2),
        )

    def _draw_theme_choice(
        self,
        rect: Rect,
        label: str,
        *,
        selected: bool,
        pressed: bool = False,
    ) -> None:
        if pressed:
            bg = self.theme.accent
            label_color = self.theme.bg
        else:
            bg = self.theme.surface_alt
            label_color = self.theme.accent if selected else self.theme.text
        pygame.draw.rect(self.screen, bg, rect.pygame_rect, border_radius=10)
        if selected and not pressed:
            pygame.draw.rect(self.screen, self.theme.accent, rect.pygame_rect, width=2, border_radius=10)
        self.screen.blit(
            self.font_sm.render(label, True, label_color),
            (rect.x + 12, rect.y + (rect.h - self.font_sm.get_height()) // 2),
        )

    def _draw_theme_swatch(
        self,
        rect: Rect,
        rgb: tuple[int, int, int],
        *,
        selected: bool,
        pressed: bool = False,
    ) -> None:
        pygame.draw.rect(self.screen, rgb, rect.pygame_rect, border_radius=8)
        if pressed:
            pygame.draw.rect(self.screen, self.theme.accent, rect.pygame_rect, width=3, border_radius=8)
        elif selected:
            pygame.draw.rect(self.screen, self.theme.text, rect.pygame_rect, width=2, border_radius=8)

    def _draw_theme_add_swatch(self, rect: Rect) -> None:
        pygame.draw.rect(self.screen, self.theme.surface_alt, rect.pygame_rect, border_radius=8)
        pygame.draw.rect(self.screen, self.theme.muted, rect.pygame_rect, width=1, border_radius=8)
        label = self.font_md.render("+", True, self.theme.text)
        self.screen.blit(
            label,
            (rect.x + (rect.w - label.get_width()) // 2, rect.y + (rect.h - label.get_height()) // 2),
        )

    def _theme_swatch_grid_layout(
        self,
        *,
        y: int,
        inner_w: int,
        entries: list[tuple[str, tuple[int, int, int], bool]],
        swatch_size: int = 40,
        swatch_gap: int = 10,
        cols: int = 4,
    ) -> tuple[int, list[tuple[Rect, tuple[int, int, int], str]], list[tuple[Rect, str]]]:
        swatch_rects: list[tuple[Rect, tuple[int, int, int], str]] = []
        delete_rects: list[tuple[Rect, str]] = []
        delete_size = 18
        for index, (hit_id, rgb, deletable) in enumerate(entries):
            row = index // cols
            col = index % cols
            total_row_w = cols * swatch_size + (cols - 1) * swatch_gap
            row_x = max(0, (inner_w - total_row_w) // 2)
            rect = Rect(
                row_x + col * (swatch_size + swatch_gap),
                y + row * (swatch_size + swatch_gap),
                swatch_size,
                swatch_size,
            )
            swatch_rects.append((rect, rgb, hit_id))
            if deletable:
                delete_rect = Rect(rect.right - delete_size + 4, rect.y - 4, delete_size, delete_size)
                delete_rects.append((delete_rect, hit_id.removeprefix("custom:")))
        rows = (len(entries) + cols - 1) // cols if entries else 0
        next_y = y + rows * swatch_size + max(0, rows - 1) * swatch_gap
        return next_y, swatch_rects, delete_rects

    def _draw_theme_swatch_grid(
        self,
        *,
        origin_x: int,
        origin_y: int,
        scroll: int,
        swatch_rects: list[tuple[Rect, tuple[int, int, int], str]],
        delete_rects: list[tuple[Rect, str]],
        draft_rgb: tuple[int, int, int],
    ) -> None:
        for rect, rgb, hit_id in swatch_rects:
            screen_rect = Rect(origin_x + rect.x, origin_y + rect.y - scroll, rect.w, rect.h)
            selected = draft_rgb == rgb
            pressed = self._pressed(hit_id)
            if hit_id == "custom_new":
                if pressed:
                    pygame.draw.rect(self.screen, self.theme.accent, screen_rect.pygame_rect, border_radius=8)
                    label = self.font_md.render("+", True, self.theme.bg)
                else:
                    self._draw_theme_add_swatch(screen_rect)
                    label = None
                if label is not None:
                    self.screen.blit(
                        label,
                        (
                            screen_rect.x + (screen_rect.w - label.get_width()) // 2,
                            screen_rect.y + (screen_rect.h - label.get_height()) // 2,
                        ),
                    )
            else:
                self._draw_theme_swatch(screen_rect, rgb, selected=selected, pressed=pressed)
        for delete_rect, color_id in delete_rects:
            delete_hit = f"delete:{color_id}"
            screen_rect = Rect(
                origin_x + delete_rect.x,
                origin_y + delete_rect.y - scroll,
                delete_rect.w,
                delete_rect.h,
            )
            pressed = self._pressed(delete_hit)
            bg = self.theme.accent if pressed else self.theme.surface
            text_color = self.theme.bg if pressed else self.theme.text
            pygame.draw.rect(self.screen, bg, screen_rect.pygame_rect, border_radius=9)
            pygame.draw.rect(self.screen, self.theme.muted, screen_rect.pygame_rect, width=1, border_radius=9)
            cross = self.font_sm.render("×", True, text_color)
            self.screen.blit(
                cross,
                (
                    screen_rect.x + (screen_rect.w - cross.get_width()) // 2,
                    screen_rect.y + (screen_rect.h - cross.get_height()) // 2 - 1,
                ),
            )

    def _draw_theme_main_panel(self, panel: Rect) -> None:
        draft = self._theme_draft()
        inner_x = panel.x + 24
        inner_w = panel.w - 48
        gap = SETTINGS_ROW_GAP
        option_h = 44
        col_gap = 10
        col_w = (inner_w - col_gap) // 2
        y = panel.y + THEME_HEADER_H

        self._draw_theme_section_label(inner_x, y, "Base theme")
        y += self.font_sm.get_height() + 8
        base_w = (inner_w - col_gap * 2) // 3
        self._theme_base_option_rects = [
            Rect(inner_x + i * (base_w + col_gap), y, base_w, option_h) for i in range(len(THEME_BASE_OPTIONS))
        ]
        for i, (mode, label) in enumerate(THEME_BASE_OPTIONS):
            self._draw_theme_choice(
                self._theme_base_option_rects[i],
                label,
                selected=draft.theme_mode == mode,
                pressed=self._pressed(f"base:{i}"),
            )
        y += option_h + gap + 8

        self._draw_theme_section_label(inner_x, y, "Accent style")
        y += self.font_sm.get_height() + 8
        self._theme_style_option_rects = [
            Rect(inner_x, y, col_w, option_h),
            Rect(inner_x + col_w + col_gap, y, col_w, option_h),
        ]
        self._draw_theme_choice(
            self._theme_style_option_rects[0],
            "Monochrome",
            selected=draft.accent_style == ACCENT_STYLE_MONOCHROME,
            pressed=self._pressed("style:0"),
        )
        self._draw_theme_choice(
            self._theme_style_option_rects[1],
            "Minimal accent",
            selected=draft.accent_style == ACCENT_STYLE_MINIMAL,
            pressed=self._pressed("style:1"),
        )
        y += option_h + gap + 8

        self._draw_theme_section_label(inner_x, y, "Accent color")
        y += self.font_sm.get_height() + 8
        preview_h = 52
        self._theme_accent_preview_rect = Rect(inner_x, y, preview_h, preview_h)
        self._draw_theme_swatch(self._theme_accent_preview_rect, draft.accent_rgb, selected=True)
        hex_label = self.font_md.render(rgb_to_hex(draft.accent_rgb), True, self.theme.text)
        self.screen.blit(
            hex_label,
            (self._theme_accent_preview_rect.right + 16, y + (preview_h - hex_label.get_height()) // 2),
        )
        # On the swatch's own row, right-aligned: below it, the button all but
        # touched Cancel and Done on the 480-px panel.
        choose_h = 44
        choose_w = min(inner_w // 2, self.font_md.size("Choose color…")[0] + 48)
        self._theme_choose_color_btn = Rect(
            inner_x + inner_w - choose_w, y + (preview_h - choose_h) // 2, choose_w, choose_h
        )
        self._draw_button(
            self._theme_choose_color_btn,
            "Choose color…",
            pressed=self._pressed("choose_colors"),
        )

        self._theme_color_swatch_rects = []
        self._theme_color_delete_rects = []

        btn_h = 52
        btn_gap = 12
        btn_y = panel.bottom - btn_h - 20
        self._theme_cancel_rect = Rect(inner_x, btn_y, (inner_w - btn_gap) // 2, btn_h)
        self._theme_done_rect = Rect(
            self._theme_cancel_rect.right + btn_gap,
            btn_y,
            (inner_w - btn_gap) // 2,
            btn_h,
        )
        self._draw_button(self._theme_cancel_rect, "Cancel", pressed=self._pressed("cancel"))
        self._draw_button(self._theme_done_rect, "Done", accent=True, pressed=self._pressed("done"))

    def _draw_theme_colors_panel(self, panel: Rect) -> None:
        draft = self._theme_draft()
        inner_x = panel.x + 24
        inner_w = panel.w - 48
        label_h = self.font_sm.get_height()
        section_gap = 8
        block_gap = 12

        back_h = 52
        footer_y = panel.bottom - back_h - 20
        self._theme_colors_back_rect = Rect(inner_x, footer_y, inner_w, back_h)

        scroll_top = panel.y + THEME_HEADER_H
        scroll_h = max(80, footer_y - scroll_top - 8)
        scroll_vp = Rect(inner_x, scroll_top, inner_w, scroll_h)
        self._theme_colors_scroll.viewport = scroll_vp

        sections: list[tuple[int, str]] = []
        cy = 0
        sections.append((cy, "Presets"))
        cy += label_h + section_gap
        preset_entries = [(f"preset:{i}", rgb, False) for i, (_name, rgb) in enumerate(ACCENT_PRESETS)]
        cy, preset_rects, _preset_delete = self._theme_swatch_grid_layout(
            y=cy,
            inner_w=inner_w,
            entries=preset_entries,
        )
        cy += block_gap

        custom_colors = getattr(self, "_custom_accent_colors", [])
        saved_rects: list[tuple[Rect, tuple[int, int, int], str]] = []
        saved_delete: list[tuple[Rect, str]] = []
        if custom_colors:
            sections.append((cy, "Saved"))
            cy += label_h + section_gap
            saved_entries = [(f"custom:{color.color_id}", color.rgb, True) for color in custom_colors]
            cy, saved_rects, saved_delete = self._theme_swatch_grid_layout(
                y=cy,
                inner_w=inner_w,
                entries=saved_entries,
            )
            cy += 8

        sections.append((cy, "Custom"))
        cy += label_h + section_gap
        cy, custom_rects, custom_delete = self._theme_swatch_grid_layout(
            y=cy,
            inner_w=inner_w,
            entries=[("custom_new", draft.accent_rgb, False)],
            cols=1,
        )

        self._theme_colors_scroll.content_height = cy
        self._theme_color_swatch_rects_content = preset_rects + saved_rects + custom_rects
        self._theme_color_delete_rects_content = saved_delete + custom_delete
        self._theme_color_swatch_rects = []
        self._theme_color_delete_rects = []
        self._theme_base_option_rects = []
        self._theme_style_option_rects = []

        scroll = int(self._theme_colors_scroll.scroll_pixels)
        clip = self.screen.get_clip()
        self.screen.set_clip(scroll_vp.pygame_rect)
        for section_y, title in sections:
            self._draw_theme_section_label(inner_x, scroll_top + section_y - scroll, title)
        all_swatch_rects = preset_rects + saved_rects + custom_rects
        all_delete_rects = saved_delete + custom_delete
        self._draw_theme_swatch_grid(
            origin_x=inner_x,
            origin_y=scroll_top,
            scroll=scroll,
            swatch_rects=all_swatch_rects,
            delete_rects=all_delete_rects,
            draft_rgb=draft.accent_rgb,
        )
        self.screen.set_clip(clip)

        draw_vertical_scroll_edge_hints(
            self.screen,
            scroll_vp,
            self._theme_colors_scroll,
            self.theme,
        )
        self._draw_button(self._theme_colors_back_rect, "Back", pressed=self._pressed("colors_back"))
        self._theme_cancel_rect = None
        self._theme_done_rect = None

    def _draw_theme_picker_panel(self, panel: Rect) -> None:
        inner_x = panel.x + 24
        inner_w = panel.w - 48
        rgb = getattr(self, "_picker_rgb", self._theme_draft().accent_rgb)
        y = panel.y + THEME_HEADER_H

        preview_h = 64
        self._picker_preview_rect = Rect(inner_x, y, inner_w, preview_h)
        pygame.draw.rect(self.screen, rgb, self._picker_preview_rect.pygame_rect, border_radius=12)
        hex_surf = self.font_md.render(rgb_to_hex(rgb), True, self.theme.bg if sum(rgb) > 382 else self.theme.text)
        self.screen.blit(
            hex_surf,
            (
                self._picker_preview_rect.x + 16,
                self._picker_preview_rect.y + (preview_h - hex_surf.get_height()) // 2,
            ),
        )
        y += preview_h + 20

        slider_h = 36
        slider_gap = 28
        self._picker_slider_rects = {}
        for channel, label, value in (
            ("r", "Red", rgb[0]),
            ("g", "Green", rgb[1]),
            ("b", "Blue", rgb[2]),
        ):
            slider = Rect(inner_x, y + 18, inner_w, slider_h)
            self._picker_slider_rects[channel] = slider
            self._draw_slider(slider, value / 255.0, f"{label}  {value}")
            y += slider_h + slider_gap

        btn_h = 44
        btn_gap = 10
        btn_y = panel.bottom - btn_h - 20
        btn_w = (inner_w - btn_gap * 2) // 3
        self._picker_back_rect = Rect(inner_x, btn_y, btn_w, btn_h)
        self._picker_save_rect = Rect(self._picker_back_rect.right + btn_gap, btn_y, btn_w, btn_h)
        self._picker_delete_rect = Rect(self._picker_save_rect.right + btn_gap, btn_y, btn_w, btn_h)
        self._draw_button(self._picker_back_rect, "Back", pressed=self._pressed("picker_back"))
        self._draw_button(self._picker_save_rect, "Save", accent=True, pressed=self._pressed("picker_save"))
        can_delete = getattr(self, "_picker_editing_id", None) is not None
        self._draw_button(
            self._picker_delete_rect,
            "Delete",
            danger=can_delete,
            muted=not can_delete,
            pressed=self._pressed("picker_delete"),
        )

        self._theme_color_swatch_rects = []
        self._theme_color_delete_rects = []
        self._theme_base_option_rects = []
        self._theme_style_option_rects = []
        self._theme_cancel_rect = None
        self._theme_done_rect = None

    def _theme_panel_rect(self) -> Rect:
        """The Theme popup's panel, for its draw and for where a toast goes."""
        panel_w = min(520, self.width - 48)
        panel_h = min(456, self.height - 32)
        return Rect((self.width - panel_w) // 2, (self.height - panel_h) // 2, panel_w, panel_h)

    def _draw_theme_modal(self) -> None:
        self._draw_modal_backdrop(legacy_alpha=150)

        draft = self._theme_draft()
        view = self._theme_view()
        panel = self._theme_panel_rect()
        self._draw_modal_shell(panel, border_radius=16)

        if view == THEME_VIEW_PICKER:
            title = "Custom color"
        elif view == THEME_VIEW_COLORS:
            title = "Accent color"
        else:
            title = "Theme"
        self.screen.blit(self.font_md.render(title, True, self.theme.text), (panel.x + 24, panel.y + 18))

        if view == THEME_VIEW_PICKER:
            self._draw_theme_picker_panel(panel)
        elif view == THEME_VIEW_COLORS:
            self._draw_theme_colors_panel(panel)
        else:
            self._draw_theme_main_panel(panel)

    def _picker_channel_from_x(self, x: int, rect: Rect) -> int:
        if rect.w <= 0:
            return 0
        ratio = (x - rect.x) / rect.w
        return max(0, min(255, round(ratio * 255)))

    def _draw_calibrate_confirm(self) -> None:
        """Shared action-confirm panel.

        Serves calibration and the whole-stack restart (#112); the shell, the
        buttons and every pointer handler are already action-agnostic, so the
        kind only selects text and the confirm label. Screen.CALIBRATE_CONFIRM
        is now a misnomer — renaming it touches eight dispatch sites and is
        deferred rather than bundled into a recovery feature.
        """
        self._draw_modal_backdrop(legacy_alpha=150)

        kind = getattr(self, "_pending_confirm_kind", "calibrate")
        mode = self._pending_calibrate_mode
        targets, total = self._calibration_scope_stats(mode)

        panel_w = min(520, self.width - 48)
        if kind == "terminal":
            title = "Open terminal"
            body_raw = (
                "Opens a shell on this panel. Audio keeps running — the browser "
                "is not part of the audio graph.",
                "Type exit, or press Ctrl+D, to come back.",
                "Closes itself after 5 minutes with no typing.",
            )
            confirm_label = "Open"
            confirm_disabled = False
        elif kind.startswith("update_install") and self._pending_update:
            from patch_browser.update_status import confirmation_text

            pending = self._pending_update
            title, body_raw = confirmation_text(
                pending["version"],
                pending["payload_bytes"],
                pending["source"],
                unsigned=kind == "update_install_unsigned" or pending.get("unsigned", False),
            )
            confirm_label = "Install now"
            confirm_disabled = False
        elif kind == "trust_key" and self._pending_key:
            from patch_browser.update_status import trust_key_text

            title, body_raw = trust_key_text(self._pending_key["fingerprint"])
            confirm_label = "Trust"
            confirm_disabled = False
        elif kind == "unsigned_toggle":
            from patch_browser.update_status import UNSIGNED_WARNING

            title = "Allow unsigned updates"
            body_raw = (UNSIGNED_WARNING,)
            confirm_label = "Allow"
            confirm_disabled = False
        elif kind == "restart_bench":
            title = "Restart everything"
            body_raw = (
                "Restarts the audio stack in order: MIDI, JACK, Surge, looper, "
                "meters, governor, then this browser.",
                "Audio stops for about 15 seconds. Your patch reloads afterwards.",
                "Use this instead of a full shutdown when something is stuck.",
            )
            confirm_label = "Restart"
            confirm_disabled = False
        else:
            title = self._calibration_mode_label(mode)
            body_raw = (
                self._calibration_mode_description(mode, targets, total),
                self._calibration_duration_hint(targets),
                "A progress screen takes over while it runs. Don't touch the screen or play until it's done.",
            )
            confirm_label = "Start"
            confirm_disabled = mode == CalibrateMode.MISSING_ONLY and targets == 0
        body_max_w = panel_w - 48
        body_lines: list[str] = []
        for paragraph in body_raw:
            if body_lines and (kind.startswith("update_install") or kind == "trust_key"):
                body_lines.append("")  # a visible gap between the ideas
            body_lines.extend(wrap_text_lines(self.font_sm, paragraph, body_max_w))

        # A calibration confirm carries its button's label as is; the others ask.
        title_text = title if kind == "calibrate" else f"{title}?"
        title_surf = self.font_md.render(title_text, True, self.theme.text)
        body_h = text_block_height(self.font_sm, len(body_lines), line_spacing=6)
        btn_h = 52
        btn_gap = 12
        panel_h = 18 + title_surf.get_height() + 16 + body_h + 20 + btn_h + 24
        panel = Rect((self.width - panel_w) // 2, (self.height - panel_h) // 2, panel_w, panel_h)
        self._draw_modal_shell(panel, border_radius=16)

        self.screen.blit(title_surf, (panel.x + 24, panel.y + 18))

        body_y = panel.y + 18 + title_surf.get_height() + 16
        blit_text_block(
            self.screen,
            self.font_sm,
            body_lines,
            panel.x + 24,
            body_y,
            self.theme.muted,
            line_spacing=6,
        )

        btn_y = body_y + body_h + 20
        self._calibrate_confirm_no = Rect(panel.x + 24, btn_y, (panel.w - 60) // 2, btn_h)
        self._calibrate_confirm_yes = Rect(
            self._calibrate_confirm_no.x + self._calibrate_confirm_no.w + btn_gap,
            btn_y,
            (panel.w - 60) // 2,
            btn_h,
        )
        start_disabled = confirm_disabled
        self._draw_button(self._calibrate_confirm_no, "Cancel", pressed=self._pressed("cal:cancel"))
        self._draw_button(
            self._calibrate_confirm_yes,
            confirm_label,
            accent=not start_disabled,
            muted=start_disabled,
            pressed=self._pressed("cal:start"),
        )
    def _toast_action_live(self) -> bool:
        """The toast offers its button now: an action, still in time, not a
        loader toast, and on the browser screen (modals take their own
        touches, so the button is neither drawn nor hit there)."""
        return (
            self.toast_action is not None
            and bool(self.toast_message)
            and time.time() <= self.toast_until
            and not getattr(self, "_loader_toast_active", False)
            and self.screen_state == Screen.BROWSER
        )

    def _toast_region(self) -> tuple[int, int, int | None]:
        """(left x, width, top y or None) a toast is centred in; None puts it
        at its usual height near the bottom.

        With the settings panel open, that's the strip to its left: a toast
        centred on the whole screen landed on the panel's footer and hid
        **Power…**. With the Theme popup open, it's the popup's header, right
        of the title: near the bottom it covered the popup's buttons."""
        if self.screen_state == Screen.THEME:
            panel = self._theme_panel_rect()
            left = panel.x + panel.w // 3
            return left, panel.right - 24 - left, panel.y + 10
        if self.screen_state == Screen.SETTINGS:
            panel_x = self._settings_panel_x()
            if panel_x >= 240:
                return 0, panel_x, None
        return 0, self.width, None

    def _toast_layout(self):
        """(toast rect, text lines, button rect or None): the one geometry the
        draw and the hit test share."""
        button = self._toast_action_live()
        pad_x, pad_y = 16, 10
        button_w = 0
        if button:
            button_w = self.font_sm.size(self.toast_action[0])[0] + TOAST_ACTION_PAD_X * 2
        region_x, region_w, region_top = self._toast_region()
        max_w = min(560, region_w - 48) - button_w
        lines = wrap_text_lines(self.font_sm, self.toast_message, max_w, max_lines=3)
        text_w = max(self.font_sm.size(line)[0] for line in lines)
        block_h = text_block_height(self.font_sm, len(lines), line_spacing=2)
        h = block_h + pad_y * 2
        if button:
            h = max(h, TOAST_ACTION_H)
        w = text_w + pad_x * 2 + button_w
        y = self.height - 80 - max(0, h - 40) if region_top is None else region_top
        rect = Rect(region_x + (region_w - w) // 2, y, w, h)
        button_rect = Rect(rect.right - button_w, rect.y, button_w, rect.h) if button else None
        return rect, lines, button_rect

    def _toast_action_rect(self) -> Rect | None:
        """Where a tap reaches the toast's button: the button and a margin."""
        if not self._toast_action_live():
            return None
        _rect, _lines, button = self._toast_layout()
        pad = TOAST_ACTION_HIT_PAD_PX
        return Rect(button.x - pad, button.y - pad, button.w + 2 * pad, button.h + 2 * pad)

    def _draw_toast(self) -> None:
        if time.time() > self.toast_until:
            return
        if getattr(self, "_loader_toast_active", False) and self._loader_toast_base:
            self._draw_loader_toast()
            return
        if not self.toast_message:
            return
        rect, lines, button = self._toast_layout()
        pad_x = 16
        block_h = text_block_height(self.font_sm, len(lines), line_spacing=2)
        pygame.draw.rect(self.screen, self.theme.surface_alt, rect.pygame_rect, border_radius=10)
        blit_text_block(
            self.screen,
            self.font_sm,
            lines,
            rect.x + pad_x,
            rect.y + (rect.h - block_h) // 2,
            self.theme.text,
            line_spacing=2,
        )
        if button is None:
            return
        pressed = getattr(self, "_toast_action_down", False)
        inner = pygame.Rect(button.x + 4, button.y + 4, button.w - 8, button.h - 8)
        pygame.draw.rect(
            self.screen, self.theme.accent if pressed else self.theme.surface, inner, border_radius=8
        )
        pygame.draw.rect(self.screen, self.theme.accent, inner, width=1, border_radius=8)
        label = self.font_sm.render(self.toast_action[0], True, self.theme.bg if pressed else self.theme.accent)
        self.screen.blit(
            label,
            (inner.x + (inner.w - label.get_width()) // 2, inner.y + (inner.h - label.get_height()) // 2),
        )

    def _draw_loader_toast(self) -> None:
        from patch_browser.audio_engine import LOADER_DOT_WIDTH, loader_dot_count

        base = self._loader_toast_base
        pad_x, pad_y = 16, 10
        color = self.theme.text
        if "paused" in base.lower():
            base_surf = self.font_sm.render(base, True, color)
            w = base_surf.get_width() + pad_x * 2
            h = base_surf.get_height() + pad_y * 2
            region_x, region_w, region_top = self._toast_region()
            y = self.height - 80 if region_top is None else region_top
            rect = pygame.Rect(region_x + (region_w - w) // 2, y, w, h)
            pygame.draw.rect(self.screen, self.theme.surface_alt, rect, border_radius=10)
            self.screen.blit(base_surf, (rect.x + pad_x, rect.y + pad_y))
            return

        tick = int(time.monotonic() * 2.5)
        dot_count = loader_dot_count(tick=tick, width=LOADER_DOT_WIDTH)
        layout_w = self.font_sm.size(f"{base}{'.' * LOADER_DOT_WIDTH}")[0]
        base_surf = self.font_sm.render(base, True, color)
        dots_surf = self.font_sm.render("." * dot_count, True, color)
        w = layout_w + pad_x * 2
        h = max(base_surf.get_height(), dots_surf.get_height()) + pad_y * 2
        region_x, region_w, region_top = self._toast_region()
        y = self.height - 80 if region_top is None else region_top
        rect = pygame.Rect(region_x + (region_w - w) // 2, y, w, h)
        pygame.draw.rect(self.screen, self.theme.surface_alt, rect, border_radius=10)
        text_y = rect.y + pad_y
        text_x = rect.x + pad_x
        self.screen.blit(base_surf, (text_x, text_y))
        self.screen.blit(dots_surf, (text_x + base_surf.get_width(), text_y))
