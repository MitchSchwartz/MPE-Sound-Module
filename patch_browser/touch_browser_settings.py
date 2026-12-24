"""Grouped System settings panel — sections, drill-ins, collapsible Advanced."""

from __future__ import annotations

import time

import pygame

from patch_browser.audio_profile import profile_settings_label
from patch_browser.audio_output import output_settings_label
from patch_browser.draw_primitives import draw_chevron
from patch_browser.fx_policy import mod_wheel_target_label
from patch_browser.geometry import Rect
from patch_browser.scroll_widgets import draw_vertical_scroll_edge_hints
from patch_browser.midi_sync_settings import settings_summary_lines
from patch_browser.surge_audio import (
    current_sample_rate,
    graph_buffer_option_label,
    sample_rate_option_label,
)
from patch_browser.touch_ui_constants import (
    SETTINGS_DRILL_SUBTITLE_GAP,
    SETTINGS_DRILL_VIEWS,
    SETTINGS_PANEL_FOOTER_H,
    SETTINGS_PANEL_HEADER_H,
    SETTINGS_ROW_GAP,
    SETTINGS_ROW_H,
    SETTINGS_SECTION_GAP,
    SETTINGS_SECTION_HEADER_H,
    SETTINGS_TOGGLE_W,
)
from patch_browser.touch_ui_enums import Screen
from patch_browser.progress_bar import PROGRESS_BAR_H, PROGRESS_BAR_ROOM, draw_progress_bar
from patch_browser.update_card import Indicator, Phase, finish_hit_name, finish_text
from patch_browser.update_status import DEV_MODE_REFUSAL, fingerprint_groups
from patch_browser.ui_text import (
    blit_text_block,
    wrap_text_lines,
    draw_wrapped_text_in_rect,
    normalize_settings_detail,
    settings_detail_height,
    settings_detail_lines,
    settings_wrapped_detail,
    text_block_height,
)


LOOPER_TEMPO_LABEL = "Show tempo bar"  # the row's height and its draw read one string
SOFTWARE_SPINNER_ROOM = 40  # px kept at the right of the check row for its spinner
SOFTWARE_BRAND_H = 52  # px for the logo and name above the version

SETTINGS_LABEL_SPACING = 2  # px between wrapped label lines

# Width a settings row keeps for something other than text: the left pad plus
# whatever sits at the right (a chevron, a switch, the spinner). The one place
# a row kind's text width comes from, so its height and its draw cannot differ.
SETTINGS_ROW_CHROME = {
    "chevron": 16 + 34,  # drill and chevron rows
    "info": 32,  # a card of text with nothing at its right
    "action": 32,  # a centred button label
    "check": 32 + SOFTWARE_SPINNER_ROOM,  # the check row keeps room for its spinner
    "toggle": 16 + SETTINGS_TOGGLE_W + 16,  # the switch keeps 13 px from the edge: 3 px to spare
    "expand": 16 + 40,  # a collapsible row and its mark
    "header": 8,  # a section header
    "header_expand": 36,  # a section header and its mark
}


class TouchBrowserSettingsMixin:
    """Mixin — layout/draw for grouped System settings (Sound first)."""

    def _reset_settings_navigation(self) -> None:
        self._settings_view = "root"
        self._settings_advanced_open = False

    def _audio_settings_summary_lines(self) -> list[str]:
        return settings_detail_lines(
            # The summary has no row title of its own, so the device keeps its name.
            f"Audio device — {output_settings_label()}",
            profile_settings_label(),
            graph_buffer_option_label(),
            sample_rate_option_label(current_sample_rate()),
        )

    # -- Settings rows wrap their own text -----------------------------------
    #
    # A caller passes plain text (a string, or a list of paragraphs) and the
    # row's kind. These helpers wrap the label and the subtitle to the width
    # that kind leaves for text, never truncate, and are what both the height
    # and the draw of every row read. tests/test_settings_text_fits.py draws
    # every settings view and fails if any text runs past its card.

    def _settings_text_width(self, kind: str, row_w: int) -> int:
        return max(1, row_w - SETTINGS_ROW_CHROME[kind])

    def _settings_row_lines(
        self, kind: str, label: str, detail: str | list[str] | None, row_w: int
    ) -> tuple[list[str], list[str]]:
        """(label lines, subtitle lines) of a row of *kind* that is *row_w* wide."""
        width = self._settings_text_width(kind, row_w)
        return (
            wrap_text_lines(self.font_md, label, width),
            settings_wrapped_detail(self.font_sm, detail, width),
        )

    def _settings_row_height_for(
        self, kind: str, label: str, detail: str | list[str] | None, row_w: int
    ) -> int:
        label_lines, detail_lines = self._settings_row_lines(kind, label, detail, row_w)
        label_h = max(
            SETTINGS_ROW_H,
            text_block_height(self.font_md, len(label_lines), line_spacing=SETTINGS_LABEL_SPACING) + 12,
        )
        if not detail_lines:
            return label_h
        sub_h = settings_detail_height(self.font_sm, detail_lines, line_spacing=SETTINGS_DRILL_SUBTITLE_GAP)
        return max(SETTINGS_ROW_H, 12 + label_h + SETTINGS_DRILL_SUBTITLE_GAP + sub_h + 12)

    def _draw_settings_row_text(
        self,
        rect: Rect,
        kind: str,
        label: str,
        detail: str | list[str] | None,
        label_color: tuple[int, int, int],
        detail_color: tuple[int, int, int],
        *,
        center_alone: bool = False,
    ) -> None:
        """The label, then the subtitle under it, wrapped as the height was."""
        label_lines, detail_lines = self._settings_row_lines(kind, label, detail, rect.w)
        label_h = text_block_height(self.font_md, len(label_lines), line_spacing=SETTINGS_LABEL_SPACING)
        if center_alone and not detail_lines:
            y = rect.y + max(0, (rect.h - label_h) // 2)
        else:
            y = rect.y + 12
        bottom = blit_text_block(
            self.screen,
            self.font_md,
            label_lines,
            rect.x + 16,
            y,
            label_color,
            line_spacing=SETTINGS_LABEL_SPACING,
        )
        if detail_lines:
            blit_text_block(
                self.screen,
                self.font_sm,
                detail_lines,
                rect.x + 16,
                bottom + SETTINGS_DRILL_SUBTITLE_GAP,
                detail_color,
                line_spacing=SETTINGS_DRILL_SUBTITLE_GAP,
            )

    def _draw_settings_toggle_row(
        self, rect: Rect, enabled: bool, *, label: str, has_gain: bool = True
    ) -> None:
        """A switch row: the label wraps to the width `_settings_row_height` used."""
        self._draw_normalize_toggle(
            rect,
            enabled,
            has_gain=has_gain,
            label=label,
            label_max_w=self._settings_text_width("toggle", rect.w),
            max_lines=None,
        )

    def _settings_row_height(self, label: str, inner_w: int, *, toggle: bool = False) -> int:
        return self._settings_row_height_for("toggle" if toggle else "action", label, None, inner_w)

    def _settings_drill_row_height(self, label: str, subtitle: str | list[str], inner_w: int) -> int:
        return self._settings_row_height_for("chevron", label, subtitle, inner_w)

    def _settings_chevron_row_height(
        self,
        label: str,
        value: str | list[str] | None,
        inner_w: int,
    ) -> int:
        return self._settings_row_height_for("chevron", label, value, inner_w)

    def _settings_section_header_lines(self, label: str, row_w: int, *, expandable: bool) -> list[str]:
        width = self._settings_text_width("header_expand" if expandable else "header", row_w)
        return wrap_text_lines(self.font_sm, label.upper(), width)

    def _layout_settings_section_header(
        self,
        pad: int,
        inner_w: int,
        y: int,
        label: str,
        *,
        expandable: bool = False,
    ) -> int:
        lines = self._settings_section_header_lines(label, inner_w, expandable=expandable)
        # One line keeps the fixed header height; only a wrapped header grows.
        h = SETTINGS_SECTION_HEADER_H if len(lines) <= 1 else text_block_height(self.font_sm, len(lines), line_spacing=2) + 8
        rect = Rect(pad, y, inner_w, h)
        self._settings_section_headers.append((rect, label, expandable))
        return y + h + SETTINGS_SECTION_GAP

    def _layout_settings_root_content(self, pad: int, inner_w: int) -> int:
        y = SETTINGS_ROW_GAP
        self._settings_section_headers = []
        self._zero_software_rects(pad, y)

        y = self._layout_settings_section_header(pad, inner_w, y, "Sound")
        audio_h = self._settings_drill_row_height("Audio", self._audio_settings_summary_lines(), inner_w)
        self.settings_audio_drill_rect = Rect(pad, y, inner_w, audio_h)
        y += audio_h + SETTINGS_ROW_GAP

        routing_h = self._settings_chevron_row_height("MIDI routing", None, inner_w)
        self.midi_routing_row_rect = Rect(pad, y, inner_w, routing_h)
        y += routing_h + SETTINGS_ROW_GAP

        self.mod_wheel_row_rect = Rect(pad, y, 0, 0)
        wheel_policies = self._mod_wheel_policies()
        if wheel_policies:
            wheel_h = self._settings_chevron_row_height(
                "Mod wheel",
                mod_wheel_target_label(wheel_policies[0].global_target),
                inner_w,
            )
            self.mod_wheel_row_rect = Rect(pad, y, inner_w, wheel_h)
            y += wheel_h + SETTINGS_ROW_GAP

        # Each engine's own switch (the Sampler's, the Looper's), as declared.
        self.engine_toggle_rects = {}
        for engine, toggle in self._engine_toggles():
            engine_h = self._settings_row_height(toggle.label, inner_w, toggle=True)
            self.engine_toggle_rects[engine] = Rect(pad, y, inner_w, engine_h)
            y += engine_h + SETTINGS_ROW_GAP


        y = self._layout_settings_section_header(pad, inner_w, y, "Display")
        brightness_h = self._settings_chevron_row_height(
            "Brightness",
            f"{self.brightness_percent}%",
            inner_w,
        )
        self.brightness_row_rect = Rect(pad, y, inner_w, brightness_h)
        y += brightness_h + SETTINGS_ROW_GAP
        theme_h = self._settings_chevron_row_height("Theme", None, inner_w)
        self.theme_btn_rect = Rect(pad, y, inner_w, theme_h)
        y += theme_h + SETTINGS_ROW_GAP

        y = self._layout_settings_section_header(pad, inner_w, y, "Network")
        wifi_subtitle = self.wifi_settings_row_label().removeprefix("Wi‑Fi — ")
        wifi_h = self._settings_drill_row_height("Wi‑Fi", wifi_subtitle, inner_w)
        self.wifi_row_rect = Rect(pad, y, inner_w, wifi_h)
        y += wifi_h + SETTINGS_ROW_GAP

        y = self._layout_settings_section_header(pad, inner_w, y, "Looper")
        sync_h = self._settings_drill_row_height("Sync & timing", settings_summary_lines(), inner_w)
        self.looper_sync_row_rect = Rect(pad, y, inner_w, sync_h)
        y += sync_h + SETTINGS_ROW_GAP

        tempo_h = self._settings_row_height(LOOPER_TEMPO_LABEL, inner_w, toggle=True)
        self.looper_hud_toggle_rect = Rect(pad, y, inner_w, tempo_h)
        y += tempo_h + SETTINGS_ROW_GAP

        y = self._layout_settings_section_header(pad, inner_w, y, "Software")
        software_h = self._settings_drill_row_height(
            "Software", self._software_root_subtitle(), inner_w
        )
        self.settings_software_drill_rect = Rect(pad, y, inner_w, software_h)
        y += software_h + SETTINGS_ROW_GAP

        advanced_h = self._settings_row_height_for("expand", "Advanced", None, inner_w)
        self.settings_advanced_header_rect = Rect(pad, y, inner_w, advanced_h)
        y += advanced_h + SETTINGS_ROW_GAP

        self.cpu_meter_toggle_rect = Rect(pad, y, 0, 0)
        self.peak_meter_toggle_rect = Rect(pad, y, 0, 0)
        self.norm_global_toggle_rect = Rect(pad, y, 0, 0)
        self._surge_restart_btn = None
        self._restart_bench_btn = None
        self._calibrate_missing_btn = Rect(pad, y, 0, 0)
        self._calibrate_force_btn = Rect(pad, y, 0, 0)

        if getattr(self, "_settings_advanced_open", False):
            cpu_h = self._settings_row_height("CPU meter", inner_w, toggle=True)
            self.cpu_meter_toggle_rect = Rect(pad, y, inner_w, cpu_h)
            y += cpu_h + SETTINGS_ROW_GAP

            peak_h = self._settings_row_height("Output meter", inner_w, toggle=True)
            self.peak_meter_toggle_rect = Rect(pad, y, inner_w, peak_h)
            y += peak_h + SETTINGS_ROW_GAP

            status = self.surge_monitor.get_status_summary()
            if status.get("can_restart"):
                restart_h = self._settings_row_height("Restart Surge", inner_w)
                self._surge_restart_btn = Rect(pad, y, inner_w, restart_h)
                y += restart_h + SETTINGS_ROW_GAP

            # Deliberately NOT gated on surge_monitor: this is the catch-all, so
            # it has to be reachable precisely when the thing that reports
            # health is itself the thing that is broken.
            bench_h = self._settings_row_height("Restart everything", inner_w)
            self._restart_bench_btn = Rect(pad, y, inner_w, bench_h)
            y += bench_h + SETTINGS_ROW_GAP

        self.audio_profile_row_rect = Rect(pad, y, 0, 0)
        self.audio_output_row_rect = Rect(pad, y, 0, 0)
        self.poly_governor_toggle_rect = Rect(pad, y, 0, 0)
        self.surge_buffer_row_rect = Rect(pad, y, 0, 0)
        self.surge_sample_rate_row_rect = Rect(pad, y, 0, 0)
        return y

    def _layout_settings_audio_content(self, pad: int, inner_w: int) -> int:
        y = SETTINGS_ROW_GAP
        self._settings_section_headers = []
        self._zero_software_rects(pad, y)
        self.settings_audio_drill_rect = Rect(pad, y, 0, 0)
        self.midi_routing_row_rect = Rect(pad, y, 0, 0)
        self.engine_toggle_rects = {}
        self.mod_wheel_row_rect = Rect(pad, y, 0, 0)
        self.settings_advanced_header_rect = Rect(pad, y, 0, 0)
        self.brightness_row_rect = Rect(pad, y, 0, 0)
        self.theme_btn_rect = Rect(pad, y, 0, 0)
        self.wifi_row_rect = Rect(pad, y, 0, 0)
        self.cpu_meter_toggle_rect = Rect(pad, y, 0, 0)
        self.peak_meter_toggle_rect = Rect(pad, y, 0, 0)
        self._surge_restart_btn = None
        self._restart_bench_btn = None

        from patch_browser.audio_profile import profile_settings_label
        from patch_browser.surge_audio import buffer_settings_label, sample_rate_settings_label

        # "Output mode" (analog vs USB) and "Audio device" (WHICH DAC) are two
        # different questions. Both rows used to be reachable only as "Audio
        # output", which is how you get a menu nobody can predict.
        audio_h = self._settings_chevron_row_height(
            "Output mode",
            profile_settings_label(),
            inner_w,
        )
        self.audio_profile_row_rect = Rect(pad, y, inner_w, audio_h)
        y += audio_h + SETTINGS_ROW_GAP

        from patch_browser.audio_output import output_settings_label as _out_label

        output_h = self._settings_chevron_row_height(
            "Audio device",
            _out_label(),
            inner_w,
        )
        self.audio_output_row_rect = Rect(pad, y, inner_w, output_h)
        y += output_h + SETTINGS_ROW_GAP

        buffer_h = self._settings_chevron_row_height(
            "Buffer",
            buffer_settings_label().split(" — ", 1)[-1],
            inner_w,
        )
        self.surge_buffer_row_rect = Rect(pad, y, inner_w, buffer_h)
        y += buffer_h + SETTINGS_ROW_GAP

        rate_h = self._settings_chevron_row_height(
            "Sample rate",
            sample_rate_settings_label().split(" — ", 1)[-1],
            inner_w,
        )
        self.surge_sample_rate_row_rect = Rect(pad, y, inner_w, rate_h)
        y += rate_h + SETTINGS_ROW_GAP

        poly_h = self._settings_row_height("Dynamic voice limit", inner_w, toggle=True)
        self.poly_governor_toggle_rect = Rect(pad, y, inner_w, poly_h)
        y += poly_h + SETTINGS_ROW_GAP

        norm_h = self._settings_row_height("Patch normalization", inner_w, toggle=True)
        self.norm_global_toggle_rect = Rect(pad, y, inner_w, norm_h)
        y += norm_h + SETTINGS_ROW_GAP

        cal_missing_h = self._settings_row_height("Calibrate missing patches", inner_w)
        self._calibrate_missing_btn = Rect(pad, y, inner_w, cal_missing_h)
        y += cal_missing_h + SETTINGS_ROW_GAP

        cal_force_h = self._settings_row_height("Force full re-calibration", inner_w)
        self._calibrate_force_btn = Rect(pad, y, inner_w, cal_force_h)
        y += cal_force_h + SETTINGS_ROW_GAP
        return y

    def _layout_settings_content(self) -> None:
        """Compute scrollable settings rows and fixed footer hit targets (panel-local coords)."""
        pad = 20
        inner_w = self.settings_panel_rect.w - pad * 2

        view = getattr(self, "_settings_view", "root")
        if view == "audio":
            y = self._layout_settings_audio_content(pad, inner_w)
        elif view == "software":
            y = self._layout_settings_software_content(pad, inner_w)
        else:
            y = self._layout_settings_root_content(pad, inner_w)

        self._settings_content_height = y

        header_bottom = SETTINGS_PANEL_HEADER_H
        footer_top = self.settings_panel_rect.h - SETTINGS_PANEL_FOOTER_H
        scroll_h = max(80, footer_top - header_bottom)
        self._settings_scroll_viewport = Rect(0, header_bottom, self.settings_panel_rect.w, scroll_h)
        self._settings_content_scroll.viewport = Rect(
            self.settings_panel_rect.x,
            self.settings_panel_rect.y + header_bottom,
            self.settings_panel_rect.w,
            scroll_h,
        )
        self._settings_content_scroll.content_height = self._settings_content_height

        self._power_btn = Rect(pad, footer_top + 12, inner_w, SETTINGS_ROW_H)
        self._close_settings_btn = Rect(self.settings_panel_rect.w - 48, 10, 40, 40)
        self._settings_back_btn = Rect(0, 0, 120, SETTINGS_PANEL_HEADER_H)

    def _draw_settings_drill_row(
        self,
        rect: Rect,
        label: str,
        subtitle: str | list[str],
        *,
        muted: bool = False,
        pressed: bool = False,
    ) -> None:
        if pressed:
            bg = self.theme.accent
            text_color = self.theme.bg
            sub_color = self.theme.bg
        else:
            bg = self.theme.surface_alt if muted else self.theme.surface
            text_color = self.theme.muted if muted else self.theme.text
            sub_color = self.theme.muted
        pygame.draw.rect(self.screen, bg, rect.pygame_rect, border_radius=10)
        self._draw_settings_row_text(rect, "chevron", label, subtitle, text_color, sub_color)
        chevron_rect = Rect(rect.right - 34, rect.y + (rect.h - 22) // 2, 22, 22)
        draw_chevron(self.screen, chevron_rect, sub_color if pressed else self.theme.muted, direction="right")

    def _draw_settings_section_header(
        self,
        rect: Rect,
        label: str,
        *,
        expandable: bool = False,
        expanded: bool = False,
    ) -> None:
        lines = self._settings_section_header_lines(label, rect.w, expandable=expandable)
        block_h = text_block_height(self.font_sm, len(lines), line_spacing=2)
        blit_text_block(
            self.screen,
            self.font_sm,
            lines,
            rect.x + 4,
            rect.y + max(0, (rect.h - block_h) // 2),
            self.theme.muted,
            line_spacing=2,
        )
        if expandable:
            mark_surf = self.font_sm.render("▾" if expanded else "▸", True, self.theme.muted)
            mark_y = rect.y + (rect.h - mark_surf.get_height()) // 2
            self.screen.blit(mark_surf, (rect.right - mark_surf.get_width() - 8, mark_y))

    def _draw_settings_chevron_row(
        self,
        rect: Rect,
        label: str,
        value: str | list[str] | None = None,
        *,
        muted: bool = False,
        pressed: bool = False,
    ) -> None:
        if pressed:
            bg = self.theme.accent
            text_color = self.theme.bg
            chevron_color = self.theme.bg
            value_color = self.theme.bg
        else:
            bg = self.theme.surface_alt if muted else self.theme.surface
            text_color = self.theme.muted if muted else self.theme.text
            chevron_color = self.theme.muted
            value_color = self.theme.muted
        pygame.draw.rect(self.screen, bg, rect.pygame_rect, border_radius=10)
        self._draw_settings_row_text(
            rect, "chevron", label, value, text_color, value_color, center_alone=True
        )
        chevron_rect = Rect(rect.right - 34, rect.y + (rect.h - 22) // 2, 22, 22)
        draw_chevron(self.screen, chevron_rect, chevron_color, direction="right")

    def _draw_settings_expand_row(
        self,
        rect: Rect,
        label: str,
        *,
        expanded: bool,
        pressed: bool = False,
    ) -> None:
        """Full-height tappable row for collapsible sections (e.g. Advanced)."""
        if pressed:
            bg = self.theme.accent
            text_color = self.theme.bg
            mark_color = self.theme.bg
        else:
            bg = self.theme.surface
            text_color = self.theme.text
            mark_color = self.theme.muted
        pygame.draw.rect(self.screen, bg, rect.pygame_rect, border_radius=10)
        self._draw_settings_row_text(
            rect, "expand", label, None, text_color, text_color, center_alone=True
        )
        mark = "▾" if expanded else "▸"
        mark_surf = self.font_md.render(mark, True, mark_color)
        self.screen.blit(
            mark_surf,
            (rect.right - mark_surf.get_width() - 16, rect.y + (rect.h - mark_surf.get_height()) // 2),
        )

    def _draw_settings_panel(self) -> None:
        panel = self._settings_panel_screen_rect()
        alpha = self._settings_overlay_alpha()
        overlay = pygame.Surface((self.width, self.height), pygame.SRCALPHA)
        overlay.fill((0, 0, 0, alpha))
        self.screen.blit(overlay, (0, 0))

        self._draw_elevated_panel(panel, border_radius=16)
        if self.theme.backdrop_alpha is None:
            shadow = pygame.Surface((panel.w, panel.h), pygame.SRCALPHA)
            shadow.fill((0, 0, 0, 40))
            self.screen.blit(shadow, (panel.x - 4, panel.y + 2))

        header_rect = Rect(panel.x, panel.y, panel.w, SETTINGS_PANEL_HEADER_H)

        view = getattr(self, "_settings_view", "root")
        drill_view = view in SETTINGS_DRILL_VIEWS
        title = SETTINGS_DRILL_VIEWS.get(view, "System")

        scroll_vp = self._settings_scroll_viewport_screen()
        clip = self.screen.get_clip()
        self.screen.set_clip(scroll_vp.pygame_rect)

        service_busy = getattr(self, "_audio_profile_switching", False) or getattr(
            self, "_surge_audio_switching", False
        )

        if view == "software":
            self._draw_settings_section_headers()
            self._draw_settings_software_rows()
        elif view == "audio":
            profile_row = self._panel_local_to_screen(self.audio_profile_row_rect, scrolled=True)
            self._draw_settings_chevron_row(
                profile_row,
                "Output mode",
                profile_settings_label(),
                muted=service_busy,
                pressed=self._pressed("settings:audio_profile"),
            )

            output_row = self._panel_local_to_screen(self.audio_output_row_rect, scrolled=True)
            self._draw_settings_chevron_row(
                output_row,
                "Audio device",
                output_settings_label(),
                muted=service_busy,
                pressed=self._pressed("settings:audio_output"),
            )

            from patch_browser.surge_audio import buffer_settings_label, sample_rate_settings_label

            buffer_row = self._panel_local_to_screen(self.surge_buffer_row_rect, scrolled=True)
            self._draw_settings_chevron_row(
                buffer_row,
                "Buffer",
                buffer_settings_label().split(" — ", 1)[-1],
                muted=service_busy,
                pressed=self._pressed("settings:surge_buffer"),
            )

            rate_row = self._panel_local_to_screen(self.surge_sample_rate_row_rect, scrolled=True)
            self._draw_settings_chevron_row(
                rate_row,
                "Sample rate",
                sample_rate_settings_label().split(" — ", 1)[-1],
                muted=service_busy,
                pressed=self._pressed("settings:surge_sample_rate"),
            )

            poly_toggle = self._panel_local_to_screen(self.poly_governor_toggle_rect, scrolled=True)
            self._draw_settings_toggle_row(
                poly_toggle,
                self.poly_governor_enabled,
                has_gain=True,
                label="Dynamic voice limit",
            )

            norm_toggle = self._panel_local_to_screen(self.norm_global_toggle_rect, scrolled=True)
            self._draw_settings_toggle_row(
                norm_toggle,
                self.loader.normalization.is_globally_enabled(),
                has_gain=True,
                label="Patch normalization",
            )

            cal_missing = self._panel_local_to_screen(self._calibrate_missing_btn, scrolled=True)
            self._draw_settings_action_row(
                cal_missing,
                "Calibrate missing patches",
                pressed=self._pressed("settings:cal_missing"),
            )

            cal_force = self._panel_local_to_screen(self._calibrate_force_btn, scrolled=True)
            self._draw_settings_action_row(
                cal_force,
                "Force full re-calibration",
                muted=True,
                pressed=self._pressed("settings:cal_force"),
            )
        else:
            self._draw_settings_section_headers()

            audio_row = self._panel_local_to_screen(self.settings_audio_drill_rect, scrolled=True)
            self._draw_settings_drill_row(
                audio_row,
                "Audio",
                self._audio_settings_summary_lines(),
                pressed=self._pressed("settings:audio_drill"),
            )

            self._draw_settings_chevron_row(
                self._panel_local_to_screen(self.midi_routing_row_rect, scrolled=True),
                "MIDI routing",
                None,
                pressed=self._pressed("settings:midi_routing"),
            )

            for engine, toggle in self._engine_toggles():
                rect = self.engine_toggle_rects.get(engine)
                if rect is None or rect.h <= 0:
                    continue
                self._draw_settings_toggle_row(
                    self._panel_local_to_screen(rect, scrolled=True),
                    toggle.on(),
                    has_gain=True,
                    label=toggle.label,
                )

            wheel_rect = getattr(self, "mod_wheel_row_rect", None)
            if wheel_rect is not None and wheel_rect.h > 0:
                self._draw_settings_chevron_row(
                    self._panel_local_to_screen(wheel_rect, scrolled=True),
                    "Mod wheel",
                    mod_wheel_target_label(self._mod_wheel_policies()[0].global_target),
                    pressed=self._pressed("settings:mod_wheel"),
                )

            brightness_row = self._panel_local_to_screen(self.brightness_row_rect, scrolled=True)
            self._draw_settings_chevron_row(
                brightness_row,
                "Brightness",
                f"{self.brightness_percent}%",
                pressed=self._pressed("settings:brightness"),
            )

            theme_row = self._panel_local_to_screen(self.theme_btn_rect, scrolled=True)
            self._draw_settings_chevron_row(
                theme_row,
                "Theme",
                pressed=self._pressed("settings:theme"),
            )

            wifi_row = self._panel_local_to_screen(self.wifi_row_rect, scrolled=True)
            self._draw_settings_drill_row(
                wifi_row,
                "Wi‑Fi",
                self.wifi_settings_row_label().removeprefix("Wi‑Fi — "),
                muted=getattr(self, "_wifi_busy", False),
                pressed=self._pressed("settings:wifi"),
            )

            looper_sync_row = self._panel_local_to_screen(self.looper_sync_row_rect, scrolled=True)
            self._draw_settings_drill_row(
                looper_sync_row,
                "Sync & timing",
                settings_summary_lines(),
                pressed=self._pressed("settings:looper_sync"),
            )

            looper_toggle = self._panel_local_to_screen(self.looper_hud_toggle_rect, scrolled=True)
            self._draw_settings_toggle_row(
                looper_toggle,
                getattr(self, "show_looper_hud", True),
                has_gain=True,
                label=LOOPER_TEMPO_LABEL,
            )

            software_row = self._panel_local_to_screen(self.settings_software_drill_rect, scrolled=True)
            self._draw_settings_drill_row(
                software_row,
                "Software",
                self._software_root_subtitle(),
                pressed=self._pressed("settings:software_drill"),
            )
            if self._update_status_reader().view.badge:
                pygame.draw.circle(
                    self.screen,
                    self.theme.accent,
                    (software_row.right - 48, software_row.y + software_row.h // 2),
                    4,
                )

            advanced_row = self._panel_local_to_screen(
                self.settings_advanced_header_rect,
                scrolled=True,
            )
            self._draw_settings_expand_row(
                advanced_row,
                "Advanced",
                expanded=getattr(self, "_settings_advanced_open", False),
                pressed=self._pressed("settings:advanced_toggle"),
            )

            if getattr(self, "_settings_advanced_open", False):
                cpu_toggle = self._panel_local_to_screen(self.cpu_meter_toggle_rect, scrolled=True)
                if cpu_toggle.h > 0:
                    self._draw_settings_toggle_row(
                        cpu_toggle,
                        self.show_cpu_meter,
                        has_gain=True,
                        label="CPU meter",
                    )

                peak_toggle = self._panel_local_to_screen(self.peak_meter_toggle_rect, scrolled=True)
                if peak_toggle.h > 0:
                    self._draw_settings_toggle_row(
                        peak_toggle,
                        self.show_peak_meter,
                        has_gain=True,
                        label="Output meter",
                    )

                if self._surge_restart_btn and self._surge_restart_btn.h > 0:
                    restart = self._panel_local_to_screen(self._surge_restart_btn, scrolled=True)
                    self._draw_settings_action_row(
                        restart,
                        "Restart Surge",
                        pressed=self._pressed("settings:surge_restart"),
                    )

                if self._restart_bench_btn and self._restart_bench_btn.h > 0:
                    bench = self._panel_local_to_screen(self._restart_bench_btn, scrolled=True)
                    self._draw_settings_action_row(
                        bench,
                        "Restart everything",
                        muted=True,
                        pressed=self._pressed("settings:restart_bench"),
                    )

        self.screen.set_clip(clip)

        draw_vertical_scroll_edge_hints(
            self.screen,
            scroll_vp,
            self._settings_content_scroll,
            self.theme,
        )

        pygame.draw.rect(self.screen, self.theme.surface, header_rect.pygame_rect)
        self._draw_divider_line(
            header_rect.x + 16,
            header_rect.bottom - 1,
            header_rect.right - 16,
        )
        title_x = panel.x + 20
        if drill_view:
            back_screen = self._panel_local_to_screen(self._settings_back_btn)
            if self._pressed("settings:settings_back"):
                pygame.draw.rect(
                    self.screen,
                    self.theme.accent,
                    back_screen.pygame_rect,
                    border_radius=8,
                )
            chevron_rect = Rect(
                back_screen.x + 10,
                back_screen.y + (back_screen.h - 24) // 2,
                24,
                24,
            )
            draw_chevron(self.screen, chevron_rect, self.theme.text, direction="left")
            title_x = back_screen.x + 38
        self.screen.blit(self.font_md.render(title, True, self.theme.text), (title_x, panel.y + 16))
        close_screen = self._panel_local_to_screen(self._close_settings_btn)
        self._draw_icon_button(
            close_screen,
            "×",
            muted=True,
            pressed=self._pressed("settings:close"),
        )

        footer_y = panel.y + self.settings_panel_rect.h - SETTINGS_PANEL_FOOTER_H
        self._draw_divider_line(panel.x + 16, footer_y, panel.right - 16)
        power = self._panel_local_to_screen(self._power_btn)
        power_pressed = self._pressed("settings:power")
        power_bg = self.theme.accent if power_pressed else self.theme.surface_alt
        power_text = self.theme.bg if power_pressed else self._semantic_color("danger")
        pygame.draw.rect(self.screen, power_bg, power.pygame_rect, border_radius=10)
        draw_wrapped_text_in_rect(
            self.screen,
            self.font_md,
            "Power…",
            power.x,
            power.y,
            power.w,
            power.h,
            power_text,
            pad_x=16,
            max_lines=1,
        )

    # -- Software view (update status, install warning) ---------------------

    def _update_status_reader(self):
        """The reader of the update files; built on first use."""
        reader = getattr(self, "_update_reader", None)
        if reader is None:
            from patch_browser.update_status import UpdateStatusReader

            reader = self._update_reader = UpdateStatusReader()
        return reader

    def _update_card_controller(self):
        """The card's transient state, on the reader's clock. Rebuilt if the reader is swapped."""
        from patch_browser.update_card import UpdateCardController

        reader = self._update_status_reader()
        ctl = getattr(self, "_update_card_ctl", None)
        if ctl is None or getattr(self, "_update_card_ctl_reader", None) is not reader:
            ctl = self._update_card_ctl = UpdateCardController(reader.now)
            self._update_card_ctl_reader = reader
        return ctl

    def _software_card(self):
        """The primary card as it is right now: the one description layout, draw and taps share."""
        return self._update_card_controller().card(self._update_status_reader())

    def _software_root_subtitle(self) -> str:
        """The Software row's subtitle on the Settings root."""
        view = self._update_status_reader().view
        if view.is_image and self._software_card().phase.busy:
            return "Installing update…"
        return view.root_subtitle

    def _update_panel_visible(self) -> bool:
        """The settings panel is on screen (or sliding), so its rows can be seen."""
        return self.screen_state == Screen.SETTINGS or self._settings_slide > 0.004

    def _update_text_signature(self) -> tuple:
        """The time-driven text of the update rows: it can change with no file change."""
        card = self._software_card()
        return (card.phase, card.label, card.detail, card.indicator)

    def _poll_update_status(self) -> bool:
        """Frame-loop hook: a clock compare, with a few stat() calls every 2 s.

        The rows are laid out with their text, so a file change or a clock tick
        that changes the text must lay them out again. Returns True when the
        frame should run at the active rate (a re-layout, or the spinner).
        """
        reader = self._update_status_reader()
        rebuilt = reader.poll(
            software_open=getattr(self, "_settings_view", "root") == "software"
            and self.screen_state in (Screen.SETTINGS, Screen.CALIBRATE_CONFIRM)
        )
        ctl = self._update_card_controller()
        ctl.observe(reader.view)
        ctl.sync_confirm_screen(
            self.screen_state == Screen.CALIBRATE_CONFIRM
            and str(getattr(self, "_pending_confirm_kind", "")).startswith("update_install")
        )
        rebuilt = self._resolve_install_verify() or rebuilt
        signature = self._update_text_signature()
        if rebuilt or signature != getattr(self, "_update_text_sig", None):
            self._update_text_sig = signature
            self._update_layout_stale = True
        busy = bool(rebuilt)
        if not self._update_panel_visible():
            return busy
        if getattr(self, "_update_layout_stale", False):
            self._update_layout_stale = False
            if getattr(self, "_settings_view", "root") in ("root", "software"):
                self._layout_settings_content()
                self._sync_settings_scroll_viewport()
            busy = True
        # The spinner's and the bar's motion need frames at the active rate while they can be seen.
        card = self._software_card()
        moving = card.indicator is not Indicator.NONE and getattr(self, "_settings_view", "root") == "software"
        return busy or reader.checking or moving

    def _zero_software_rects(self, pad: int, y: int) -> None:
        self.settings_software_drill_rect = Rect(pad, y, 0, 0)
        self.software_version_rect = Rect(pad, y, 0, 0)
        self.software_check_rect = Rect(pad, y, 0, 0)
        self.software_cancel_rect = Rect(pad, y, 0, 0)
        self.software_outcome_rect = Rect(pad, y, 0, 0)
        self.software_beta_rect = Rect(pad, y, 0, 0)
        self.software_unsigned_rect = Rect(pad, y, 0, 0)
        self.software_usb_rect = Rect(pad, y, 0, 0)
        self.software_key_rect = Rect(pad, y, 0, 0)
        self.software_dev_rect = Rect(pad, y, 0, 0)

    def _layout_settings_software_content(self, pad: int, inner_w: int) -> int:
        y = SETTINGS_ROW_GAP
        self._settings_section_headers = []
        self._zero_software_rects(pad, y)
        for name in (
            "settings_audio_drill_rect", "midi_routing_row_rect", "mod_wheel_row_rect",
            "settings_advanced_header_rect", "brightness_row_rect", "theme_btn_rect",
            "wifi_row_rect", "cpu_meter_toggle_rect", "peak_meter_toggle_rect",
            "audio_profile_row_rect", "audio_output_row_rect", "poly_governor_toggle_rect",
            "surge_buffer_row_rect", "surge_sample_rate_row_rect", "norm_global_toggle_rect",
            "_calibrate_missing_btn", "_calibrate_force_btn",
        ):
            setattr(self, name, Rect(pad, y, 0, 0))
        self.engine_toggle_rects = {}
        self._surge_restart_btn = None
        self._restart_bench_btn = None

        reader = self._update_status_reader()
        view = reader.view
        self._software_lines = {}
        self._software_kinds = {}

        def place(attr: str, kind: str, label: str, detail: str | list[str], *, bar: bool = False) -> None:
            nonlocal y
            h = self._settings_row_height_for(kind, label, detail, inner_w) + (PROGRESS_BAR_ROOM if bar else 0)
            setattr(self, attr, Rect(pad, y, inner_w, h))
            self._software_kinds[attr] = kind
            self._software_lines[attr] = (label, self._settings_row_lines(kind, label, detail, inner_w)[1])
            y += h + SETTINGS_ROW_GAP

        self.software_brand_rect = Rect(pad, y, inner_w, SOFTWARE_BRAND_H)
        y += SOFTWARE_BRAND_H + SETTINGS_ROW_GAP
        place("software_version_rect", "info", "Version", list(view.version_lines))
        if view.dev_mode:
            place("software_dev_rect", "info", "Dev mode", list(view.dev_lines))
        if view.is_image:
            # ONE primary card, always in this slot. Its label, detail, indicator
            # and action all come from the card description (update_card.py).
            card = self._software_card()
            self._software_card_laid = card
            bar = card.indicator.is_bar
            place("software_check_rect", "info" if bar else "check", card.label, list(card.detail), bar=bar)
            if card.phase is Phase.RESTARTING and view.can_cancel:
                h = self._settings_row_height("Cancel", inner_w)
                self.software_cancel_rect = Rect(pad, y, inner_w, h)
                y += h + SETTINGS_ROW_GAP
            if not card.phase.busy:
                if view.finish_pending and view.finish_via == "usb":
                    # The row the user tapped changes state in place.
                    place("software_usb_rect", "info", *finish_text(view))
                elif view.usb_offer is not None:
                    offer = view.usb_offer
                    paragraphs = ["Unsigned"] if view.usb_offer_unsigned else []
                    summary = str(offer.get("summary") or "")
                    if summary:
                        paragraphs.append(summary)
                    place("software_usb_rect", "info", view.usb_offer_label, paragraphs)
                if view.usb_key is not None:
                    place(
                        "software_key_rect",
                        "info",
                        "Trust key from USB",
                        fingerprint_groups(str(view.usb_key["fingerprint"])),
                    )
                if view.outcome and not view.finish_pending and card.phase is not Phase.FAILED:
                    place("software_outcome_rect", "info", "Last update", list(view.outcome_lines))
            y = self._layout_settings_section_header(pad, inner_w, y, "Advanced")
            for attr, label in (
                ("software_beta_rect", "Beta updates"),
                ("software_unsigned_rect", "Allow unsigned updates"),
            ):
                h = self._settings_row_height(label, inner_w, toggle=True)
                setattr(self, attr, Rect(pad, y, inner_w, h))
                y += h + SETTINGS_ROW_GAP
        return y

    def _draw_settings_info_row(
        self,
        rect: Rect,
        label: str,
        lines: str | list[str],
        *,
        kind: str = "info",
        pressed: bool = False,
    ) -> None:
        """A row of text with no chevron (drill rows have one)."""
        bg = self.theme.accent if pressed else self.theme.surface
        text_color = self.theme.bg if pressed else self.theme.text
        sub_color = self.theme.bg if pressed else self.theme.muted
        pygame.draw.rect(self.screen, bg, rect.pygame_rect, border_radius=10)
        self._draw_settings_row_text(rect, kind, label, lines, text_color, sub_color)

    def _draw_software_brand(self, rect: Rect) -> None:
        """The logo and name above the version, straight on the panel."""
        from patch_browser import brand_logo

        x = rect.x + 16
        mark = brand_logo.small_mark(tuple(self.theme.accent))
        if mark is not None:
            self.screen.blit(mark, (x, rect.y + (rect.h - mark.get_height()) // 2))
            x += mark.get_width() + 12
        name = brand_logo.name_font(28).render(brand_logo.NAME, True, self.theme.accent)
        self.screen.blit(name, (x, rect.y + (rect.h - name.get_height()) // 2))

    def _draw_check_spinner(self, rect: Rect) -> None:
        """The splash's rotating-dot spinner, small, at the right of the row."""
        from patch_browser.dsi_splash import _draw_spinner, spinner_animation_phase

        _draw_spinner(
            self.screen,
            self.theme,
            rect.right - 16 - SOFTWARE_SPINNER_ROOM // 2,
            rect.y + rect.h // 2,
            spinner_animation_phase(time.monotonic(), period=1.2),
            radius=9,
            dot=3,
        )

    def _draw_install_bar(self, rect: Rect, fraction: float | None) -> None:
        """The progress bar along the bottom of the Installing card, full text width."""
        track = Rect(
            rect.x + 16,
            rect.bottom - 12 - PROGRESS_BAR_H,
            self._settings_text_width("info", rect.w),
            PROGRESS_BAR_H,
        )
        draw_progress_bar(
            self.screen, self.theme, track, fraction, time.monotonic()
        )

    def _draw_settings_section_headers(self) -> None:
        """Every section header the current view's layout placed."""
        for section_rect, label, expandable in getattr(self, "_settings_section_headers", []):
            screen_rect = self._panel_local_to_screen(section_rect, scrolled=True)
            self._draw_settings_section_header(
                screen_rect,
                label,
                expandable=expandable,
                expanded=False,
            )

    def _draw_settings_software_rows(self) -> None:
        lines = getattr(self, "_software_lines", {})
        view = self._update_status_reader().view
        self._draw_software_brand(self._panel_local_to_screen(self.software_brand_rect, scrolled=True))
        for attr, hit in (
            ("software_version_rect", None),
            ("software_dev_rect", None),
            ("software_check_rect", getattr(self, "_software_card_laid", None) and self._software_card_laid.action),
            ("software_usb_rect", self._software_usb_hit_name()),
            ("software_key_rect", "software_usb_key"),
            ("software_outcome_rect", None),
        ):
            rect = getattr(self, attr)
            if rect.h <= 0 or attr not in lines:
                continue
            label, detail = lines[attr]
            tappable = hit in (
                "software_check", "software_install", "software_usb_install", "software_usb_key",
                "software_outcome", "software_finish_wait", "software_retry",
            )
            screen_rect = self._panel_local_to_screen(rect, scrolled=True)
            self._draw_settings_info_row(
                screen_rect,
                label,
                detail,
                kind=getattr(self, "_software_kinds", {}).get(attr, "info"),
                pressed=bool(tappable and self._pressed(f"settings:{hit}")),
            )
            laid = getattr(self, "_software_card_laid", None)
            if attr == "software_check_rect" and laid is not None:
                if laid.indicator is Indicator.SPINNER:
                    self._draw_check_spinner(screen_rect)
                elif laid.indicator.is_bar:
                    self._draw_install_bar(screen_rect, laid.fraction)
        for attr, label, on in (
            ("software_beta_rect", "Beta updates", view.beta),
            ("software_unsigned_rect", "Allow unsigned updates", view.allow_unsigned),
        ):
            rect = getattr(self, attr)
            if rect.h > 0:
                self._draw_settings_toggle_row(
                    self._panel_local_to_screen(rect, scrolled=True), on, has_gain=True, label=label
                )
        if self.software_cancel_rect.h > 0:
            self._draw_settings_action_row(
                self._panel_local_to_screen(self.software_cancel_rect, scrolled=True),
                "Cancel",
                muted=True,
                pressed=self._pressed("settings:software_cancel"),
            )

    def _software_usb_hit_name(self) -> str:
        view = self._update_status_reader().view
        if view.finish_pending and view.finish_via == "usb":
            return finish_hit_name(view)
        return "software_usb_install"

    def _software_hit_at(self, local_pos: tuple[int, int]) -> str | None:
        card = self._software_card()
        for rect, name in (
            (self.software_check_rect, card.action),
            (self.software_cancel_rect, "software_cancel"),
            (self.software_usb_rect, self._software_usb_hit_name()),
            (self.software_key_rect, "software_usb_key"),
            (self.software_beta_rect, "software_beta"),
            (self.software_unsigned_rect, "software_unsigned"),
        ):
            if name is not None and self._settings_rect_hit(rect, local_pos):
                return name
        return None

    def _execute_software_hit(self, hit: str) -> None:
        from patch_browser import update_actions

        reader = self._update_status_reader()
        view = reader.view
        paths = reader.paths
        ctl = self._update_card_controller()
        card = ctl.card(reader)
        if hit in ("software_check", "software_install", "software_retry") and hit != card.action:
            # The card changed since the tap landed (a check finished, an install
            # began): the control that was tapped is no longer there.
            if hit == "software_install" and view.dev_mode:
                self._toast(DEV_MODE_REFUSAL, 3.0)
            return
        if hit == "software_check":
            self._start_manual_check()
        elif hit == "software_retry":
            # Leave FAILED with a fresh look at the network: the card goes
            # CHECKING, then AVAILABLE or IDLE.
            ctl.retry()
            self._start_manual_check()
        elif hit == "software_install":
            # Ask the network again first (Mitch, 2026-12-16): a newer build may
            # have been published since the one on screen was found. The warning
            # opens from the poll once the answer is in.
            ctl.begin_verify(
                _int_or_zero(view.available.get("build")), str(view.available.get("version", ""))
            )
            if self._start_manual_check():
                ctl.verify_requested(reader._tap_id)
            else:
                ctl.abandon_verify()
                self._open_install_warning()
        elif hit == "software_usb_install":
            offer = view.usb_offer
            if view.dev_mode and offer is not None:
                self._toast(DEV_MODE_REFUSAL, 3.0)
                return
            if view.installing or offer is None or not view.is_image:
                return
            unsigned = view.usb_offer_unsigned
            self._pending_update = {
                "version": str(offer.get("version", "")),
                "build": _int_or_zero(offer.get("build")),
                "payload_bytes": _int_or_zero(offer.get("payload_bytes")),
                "manifest_sha256": str(offer.get("manifest_sha256", "")),
                "source": "usb",
                "location": str(offer["path"]),
                "unsigned": unsigned,
            }
            self._pending_confirm_kind = "update_install_unsigned" if unsigned else "update_install_usb"
            self.screen_state = Screen.CALIBRATE_CONFIRM
        elif hit == "software_usb_key":
            key = view.usb_key
            if view.installing or key is None or not view.is_image:
                return
            self._pending_key = {"path": str(key["path"]), "fingerprint": str(key["fingerprint"])}
            self._pending_confirm_kind = "trust_key"
            self.screen_state = Screen.CALIBRATE_CONFIRM
        elif hit == "software_cancel":
            ok, message = update_actions.request_cancel(paths)
            if not ok:
                self._toast(message, 3.0)
        elif hit == "software_beta":
            if self._set_update_toggle("beta", not view.beta) and view.is_image and not view.installing:
                # The last answer came from the other channel: ask now.
                self._start_manual_check()
        elif hit == "software_unsigned":
            if view.allow_unsigned:
                self._set_update_toggle("allow-unsigned", False)
            else:
                # Turning it on asks first; nothing runs until confirmed.
                self._pending_confirm_kind = "unsigned_toggle"
                self.screen_state = Screen.CALIBRATE_CONFIRM
        elif hit == "software_finish_wait":
            self._toast("Remove the USB stick first", 3.0)
        elif hit == "software_outcome":
            ok, message = update_actions.request_finish(paths)
            self._toast("Finishing the update…" if ok else message, 3.0)
            reader.refresh_now()

    def _open_install_warning(self) -> None:
        """Only the warning opens. Nothing is requested or started until "Install now"."""
        view = self._update_status_reader().view
        if view.installing or not view.update_ready:
            return
        self._pending_update = {
            "version": str(view.available.get("version", "")),
            "build": _int_or_zero(view.available.get("build")),
            "payload_bytes": _int_or_zero(view.available.get("payload_bytes")),
            "manifest_sha256": str(view.available.get("manifest_sha256", "")),
            "source": "online",
            "location": str(view.available.get("mpeu_url", "")),
            "unsigned": False,
        }
        self._pending_confirm_kind = "update_install"
        self._update_card_controller().open_confirm()
        self.screen_state = Screen.CALIBRATE_CONFIRM

    def _resolve_install_verify(self) -> bool:
        """Finish the check an Install tap started. Returns True when it did."""
        reader = self._update_status_reader()
        outcome = self._update_card_controller().resolve_verify(reader.view, reader.checking)
        if outcome in (None, "wait"):
            return False
        if outcome == "confirm" and (
            # Only while the Software view is still on screen: a warning must not
            # take over the screen after the player has gone back to playing.
            self.screen_state == Screen.SETTINGS
            and getattr(self, "_settings_view", "root") == "software"
        ):
            self._open_install_warning()
        self._update_layout_stale = True
        return True

    def _start_manual_check(self) -> bool:
        """Ask for a check now and show "Checking…". The tap and the beta toggle share it."""
        from patch_browser import update_actions

        reader = self._update_status_reader()
        ok, message, request_id = update_actions.request_check(reader.paths)
        if ok:
            reader.note_check_tap(request_id)
            reader.refresh_now()
            self._layout_settings_content()
        else:
            self._toast(message, 3.0)
        return ok

    def _set_update_toggle(self, name: str, on: bool) -> bool:
        from patch_browser import update_actions

        ok, message = update_actions.set_toggle(name, on)
        if not ok:
            self._toast(message, 3.0)
        reader = self._update_status_reader()
        reader.refresh_now()
        reader.poll(software_open=True)
        self._layout_settings_content()
        return ok

    def _trust_usb_key(self) -> None:
        """Trust key from USB: one root call, after the fingerprint was shown."""
        from patch_browser import update_actions

        pending = self._pending_key
        self._pending_key = None
        if not pending:
            return
        ok, message = update_actions.trust_key(pending["path"])
        if ok:
            self._toast("Key trusted", 3.0)
        else:
            self._toast(message, 4.0)
        reader = self._update_status_reader()
        reader.refresh_now()
        reader.poll(software_open=True)
        self._layout_settings_content()

    def _start_update_install(self) -> None:
        """Install now: write request v2, then start the install unit."""
        from patch_browser import update_actions

        pending = self._pending_update
        if not pending:
            return
        reader = self._update_status_reader()
        ctl = self._update_card_controller()
        ok, message = update_actions.request_install(
            reader.paths,
            source=pending["location"],
            build=pending["build"],
            manifest_sha256=pending["manifest_sha256"],
        )
        self._pending_update = None
        if ok:
            # STARTING until the installer writes its first progress record.
            ctl.install_requested(pending["version"], reader.view.progress)
            reader.refresh_now()
            self._layout_settings_content()
        else:
            ctl.install_not_requested()
            self._toast(message, 4.0)


def _int_or_zero(value) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0
