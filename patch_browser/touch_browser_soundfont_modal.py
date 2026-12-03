"""SoundFont picker: choose what the sampler plays.

Opened by tapping the SAMPLER slot in the top bar. Two levels:

  fonts     the "Off" row, then the .sf2/.sf3 files `engine_slots.list_soundfonts`
            finds (the walk happens once, when the modal opens)
  presets   the tapped font's presets, grouped as `soundfont_presets` decides
            (flat for a small font; a General MIDI-style one shows its groups
            first, and a group opens onto its presets)

A preset tap saves font + preset. Only a different FONT restarts the sampler
unit; a preset on the font already playing restarts nothing (the router applies
it over MIDI). A font whose presets cannot be read is chosen straight from the
first level. Nothing here decides which file is in effect, how the engine is
restarted or how presets are grouped: that is `engine_slots` and
`soundfont_presets`.
"""

from __future__ import annotations

from pathlib import Path

import pygame

from patch_browser import engine_slots as slots
from patch_browser import soundfont_presets as presets
from patch_browser.geometry import Rect
from patch_browser.touch_ui_constants import SETTINGS_ROW_GAP, SETTINGS_ROW_H, TAP_MOVE_THRESHOLD_PX
from patch_browser.touch_ui_enums import Screen

EMPTY_TEXT = "No SoundFonts found"
OFF_ROW = None  # the picker's first entry: stop the sampler
HINT_TEXT = "Pick a SoundFont. The sampler restarts when it changes."
PRESET_HINT_TEXT = "Pick a sound."
ROW_H = 48
PAGE_BTN_W = 96


def source_label(path: Path) -> str:
    """The small line under a row: which folder holds the file."""
    if any(d in path.parents for d in slots.SYSTEM_SF_DIRS):
        return "System"
    return path.parent.name or str(path.parent)


class TouchBrowserSoundfontModalMixin:
    """Mixin — expects TouchPatchBrowser host attributes."""

    def _open_soundfont_modal(self) -> None:
        self._soundfont_files = slots.list_soundfonts()
        self._soundfont_page = 0
        self._soundfont_font: Path | None = None  # the font whose presets are shown
        self._soundfont_group: int | None = None  # the open group, if it has groups
        self._soundfont_row_rects: list[tuple[object, Rect]] = []
        self._soundfont_row_keys: list[str] = []
        self._soundfont_back_rect = None
        self._soundfont_done_rect = None
        self._soundfont_prev_rect = None
        self._soundfont_next_rect = None
        self.screen_state = Screen.SOUNDFONT_MODAL

    def _close_soundfont_modal(self) -> None:
        self.screen_state = Screen.BROWSER

    def _select_sampler_off(self) -> None:
        if not self.sampler_off:
            if not slots.stop_sampler():
                self._toast("Could not stop the sampler", 3.0)
                return
            self.sampler_off = True
            self._refresh_engine_slots(force=True)
            self._toast("Sampler off", 2.0)
        self._close_soundfont_modal()

    def _select_soundfont(self, path: Path, preset: presets.Preset | None = None) -> None:
        """Save font (+ preset) and make it play. The unit restarts only when the
        font is not the one already running."""
        current = slots.effective_soundfont()
        running = not self.sampler_off and not current.fallback and current.path == path
        if running and (preset is None or preset == current.preset):
            self._close_soundfont_modal()
            return
        try:
            slots.set_choice(path, preset=preset)
        except OSError:
            self._toast("Could not save the SoundFont choice", 3.0)
            return
        if not running and not slots.restart_sampler():
            self._toast("Could not restart the sampler", 3.0)
            return
        self.sampler_off = False
        self._refresh_engine_slots(force=True)
        self._set_active_engine(slots.ENGINE_SAMPLER)
        self._toast(f"Sampler: {preset.name if preset else slots.soundfont_display_name(path)}", 2.5)
        self._close_soundfont_modal()

    # --- navigation ----------------------------------------------------------

    def _soundfont_groups(self) -> tuple[presets.Group, ...]:
        return presets.group_presets(presets.read_presets(self._soundfont_font) or ())

    def _open_soundfont_font(self, path: Path) -> None:
        """First level -> second. A font with no readable presets is chosen."""
        if not presets.read_presets(path):
            self._select_soundfont(path)
            return
        self._soundfont_font = path
        self._soundfont_group = None
        self._soundfont_page = 0

    def _soundfont_back(self) -> None:
        if self._soundfont_group is not None:
            self._soundfont_group = None
        else:
            self._soundfont_font = None
        self._soundfont_page = 0

    def _soundfont_entries(self) -> list[tuple[object, str]]:
        """What the current view lists: (value, key). Values are None (the Off
        row) or a Path at the first level, a Group or a Preset at the second."""
        if self._soundfont_font is None:
            return [(f, "sf_off" if f is None else f"sf:{f}") for f in (OFF_ROW, *self._soundfont_files)]
        groups = self._soundfont_groups()
        if len(groups) == 1:
            return [(p, f"pr:{p.bank}:{p.program}") for p in groups[0].presets]
        if self._soundfont_group is None:
            return [(g, f"grp:{i}") for i, g in enumerate(groups)]
        return [(p, f"pr:{p.bank}:{p.program}") for p in groups[self._soundfont_group].presets]

    def _soundfont_title(self) -> str:
        if self._soundfont_font is None:
            return "SoundFont"
        if self._soundfont_group is not None:
            return self._soundfont_groups()[self._soundfont_group].name or "SoundFont"
        return slots.soundfont_display_name(self._soundfont_font)

    # --- drawing -------------------------------------------------------------

    def _soundfont_page_size(self) -> int:
        panel_h = self.height - 24
        chrome = 24 + (self.font_md.get_height() + 8) + (self.font_sm.get_height() + 8) + 4 + 16 + SETTINGS_ROW_H + 24
        return max(1, (panel_h - chrome + SETTINGS_ROW_GAP) // (ROW_H + SETTINGS_ROW_GAP))

    def _draw_soundfont_modal(self) -> None:
        self._draw_modal_backdrop(legacy_alpha=150)
        entries = self._soundfont_entries()
        per_page = self._soundfont_page_size()
        pages = max(1, -(-len(entries) // per_page))
        self._soundfont_page = max(0, min(self._soundfont_page, pages - 1))
        shown = entries[self._soundfont_page * per_page:(self._soundfont_page + 1) * per_page]

        panel_w = min(560, self.width - 48)
        inner_pad = 24
        inner_w = panel_w - inner_pad * 2
        title_h = self.font_md.get_height() + 8
        hint_h = self.font_sm.get_height() + 8
        rows = max(1, per_page if pages > 1 else len(shown))
        grid_h = rows * ROW_H + (rows - 1) * SETTINGS_ROW_GAP
        panel_h = inner_pad + title_h + hint_h + 4 + grid_h + 12 + SETTINGS_ROW_H + inner_pad
        panel_h = min(panel_h, self.height - 24)
        panel = Rect((self.width - panel_w) // 2, (self.height - panel_h) // 2, panel_w, panel_h)
        self._draw_modal_shell(panel, border_radius=16)

        inner_x = panel.x + inner_pad
        y = panel.y + inner_pad
        self.screen.blit(self.font_md.render(self._soundfont_title(), True, self.theme.text), (inner_x, y))
        y += title_h
        self.screen.blit(self.font_sm.render(
            HINT_TEXT if self._soundfont_font is None else PRESET_HINT_TEXT, True, self.theme.muted), (inner_x, y))
        y += hint_h + 4

        current = slots.effective_soundfont()
        self._soundfont_row_rects = []
        self._soundfont_row_keys = []
        if not shown:
            self.screen.blit(self.font_md.render(EMPTY_TEXT, True, self.theme.muted), (inner_x, y + 12))
        for index, (value, key) in enumerate(shown):
            rect = Rect(inner_x, y + index * (ROW_H + SETTINGS_ROW_GAP), inner_w, ROW_H)
            self._soundfont_row_rects.append((value, rect))
            self._soundfont_row_keys.append(key)
            if value is None:
                playing = self.sampler_off
                label, small = slots.OFF_TITLE, ""
            elif isinstance(value, presets.Preset):
                playing = (
                    not self.sampler_off and not current.fallback and current.path == self._soundfont_font
                    and current.preset == value
                )
                label, small = value.name, ""
            elif isinstance(value, presets.Group):
                label, small = value.name or "", f"{len(value.presets)} presets"
                playing = (
                    not self.sampler_off and not current.fallback and current.path == self._soundfont_font
                    and current.preset in value.presets
                )
            else:
                playing = value == current.path and not current.fallback and not self.sampler_off
                label, small = slots.soundfont_display_name(value), source_label(value)
            pressed = self._pressed(key)
            bg = self.theme.accent if (playing or pressed) else self.theme.surface_alt
            fg = self.theme.bg if (playing or pressed) else self.theme.text
            sub = self.theme.bg if (playing or pressed) else self.theme.muted
            pygame.draw.rect(self.screen, bg, rect.pygame_rect, border_radius=10)
            name_surf = self.font_md.render(self._fit_soundfont_text(label, inner_w - 28, self.font_md), True, fg)
            if small:
                self.screen.blit(name_surf, (rect.x + 14, rect.y + 3))
                self.screen.blit(
                    self.font_xs.render(small, True, sub),
                    (rect.x + 14, rect.y + 3 + name_surf.get_height()),
                )
            else:
                self.screen.blit(name_surf, (rect.x + 14, rect.y + (rect.h - name_surf.get_height()) // 2))

        buttons_y = panel.y + panel.h - inner_pad - SETTINGS_ROW_H
        self._soundfont_back_rect = self._soundfont_prev_rect = self._soundfont_next_rect = None
        left, right = inner_x, inner_x + inner_w
        if self._soundfont_font is not None:
            self._soundfont_back_rect = Rect(left, buttons_y, PAGE_BTN_W, SETTINGS_ROW_H)
            self._draw_button(self._soundfont_back_rect, "Back", pressed=self._pressed("sf_back"))
            left += PAGE_BTN_W + 8
        if pages > 1:
            self._soundfont_prev_rect = Rect(left, buttons_y, PAGE_BTN_W, SETTINGS_ROW_H)
            self._soundfont_next_rect = Rect(right - PAGE_BTN_W, buttons_y, PAGE_BTN_W, SETTINGS_ROW_H)
            left += PAGE_BTN_W + 8
            right -= PAGE_BTN_W + 8
            self._draw_button(self._soundfont_prev_rect, "Prev", muted=self._soundfont_page == 0,
                              pressed=self._pressed("sf_prev"))
            self._draw_button(self._soundfont_next_rect, "Next", muted=self._soundfont_page >= pages - 1,
                              pressed=self._pressed("sf_next"))
        self._soundfont_done_rect = Rect(left, buttons_y, right - left, SETTINGS_ROW_H)
        self._draw_button(self._soundfont_done_rect, "Done", pressed=self._pressed("done"))

    def _fit_soundfont_text(self, text: str, max_w: int, font) -> str:
        if max_w <= 0 or font.size(text)[0] <= max_w:
            return text
        while len(text) > 1 and font.size(text + "…")[0] > max_w:
            text = text[:-1]
        return text + "…"

    # --- input ---------------------------------------------------------------

    def _soundfont_modal_hit_at(self, pos: tuple[int, int]) -> str | None:
        for key, rect in (
            ("done", self._soundfont_done_rect),
            ("sf_back", self._soundfont_back_rect),
            ("sf_prev", self._soundfont_prev_rect),
            ("sf_next", self._soundfont_next_rect),
        ):
            if rect is not None and rect.contains(*pos):
                return key
        for (_value, rect), key in zip(self._soundfont_row_rects, self._soundfont_row_keys):
            if rect.contains(*pos):
                return key
        return None

    def _handle_soundfont_modal_pointer_down(self, pos: tuple[int, int]) -> None:
        self._clear_modal_pointer()
        self._modal_press_hit(pos, self._soundfont_modal_hit_at(pos))

    def _handle_soundfont_modal_pointer_up(self, pos: tuple[int, int]) -> None:
        if (
            self._modal_pending_key is None
            or self._pointer_move_distance(self._modal_pointer_down_pos, pos) > TAP_MOVE_THRESHOLD_PX
        ):
            self._clear_modal_pointer()
            return
        hit = self._modal_pending_key
        self._clear_modal_pointer()
        if hit == "done":
            self._close_soundfont_modal()
        elif hit == "sf_back":
            self._soundfont_back()
        elif hit == "sf_prev":
            self._soundfont_page = max(0, self._soundfont_page - 1)
        elif hit == "sf_next":
            self._soundfont_page += 1
        elif hit == "sf_off":
            self._select_sampler_off()
        elif hit.startswith("sf:"):
            self._open_soundfont_font(Path(hit[3:]))
        elif hit.startswith("grp:"):
            self._soundfont_group = int(hit[4:])
            self._soundfont_page = 0
        elif hit.startswith("pr:"):
            bank, program = (int(n) for n in hit[3:].split(":"))
            self._select_soundfont(
                self._soundfont_font,
                presets.find_preset(presets.read_presets(self._soundfont_font), bank, program),
            )
