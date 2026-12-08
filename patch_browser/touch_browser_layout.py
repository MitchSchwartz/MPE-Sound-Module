"""Touch patch browser — layout mixin."""

from __future__ import annotations

from patch_browser.touch_browser_octave import OCTAVE_COLUMN_W, OCTAVE_MIN_GAP, octave_stepper, row_columns
from patch_browser.geometry import Rect
from patch_browser.mixer import MixerChannel
from patch_browser.patch_identity import patch_browse_subtitle
from patch_browser.jump_strip import thumb_height
from patch_browser.scroll_widgets import ScrollList
from patch_browser.touch_ui_constants import (
    ALL_PATCHES_ROW_HEIGHT,
    AUDIO_BADGE_PAD_X,
    BROWSE_FILTER_W,
    BROWSE_PATCH_W,
    LOOPER_HUD_COUNTER_GAP,
    LOOPER_HUD_H,
    LOOPER_HUD_MIN_W,
    LOOPER_HUD_TITLE_GAP,
    LOOPER_HUD_TITLE_MAX_FRAC,
    LOOPER_HUD_TOP_PAD,
    LOOPER_HUD_PAD_X,
    AZ_RAIL_WIDTH,
    BROWSER_BOTTOM_MARGIN,
    CPU_METER_BAR_W,
    CPU_METER_LABEL_GAP,
    DETAIL_HEADER_MIN_H,
    DETAIL_MIXER_GAP,
    DETAIL_TITLE_GAP,
    DETAIL_TITLE_PAD_TOP,
    DETAIL_TITLE_PAD_X,
    FADER_COLUMN_W,
    FADER_TRACK_H,
    FADER_TRACK_W,
    FAVORITES_BTN_SIZE,
    LEFT_NAV_COLLAPSED_WIDTH,
    LEFT_NAV_WIDTH,
    MIXER_BOTTOM_GAP,
    MIXER_LABEL_H,
    MOD_WHEEL_LABEL_GAP,
    MOD_WHEEL_SWITCH_W,
    JUMP_STRIP_GAP,
    JUMP_STRIP_THUMB_MIN_H,
    JUMP_STRIP_W,
    NAV_FOLDER_TITLE_H,
    NORM_ROW_H,
    NORM_ROW_W,
    PATCHES_ROW_HEIGHT,
    SETTINGS_PANEL_ANIM_SPEED,
    SETTINGS_PANEL_FOOTER_H,
    SETTINGS_PANEL_HEADER_H,
    SETTINGS_PANEL_W,
    SETTINGS_ROW_GAP,
    SETTINGS_ROW_H,
    SETTINGS_TOGGLE_W,
    STATUS_BAR_ITEM_GAP,
    STATUS_SETTINGS_BTN_W,
    HEADER_ITEM_H,
    HEADER_ITEM_INSET,
)
from patch_browser.audio_profile import header_badge_label
from patch_browser.rack_home import (
    CARD_PAD,
    RACK_BACK_GAP,
    RACK_BACK_LABEL,
    RACK_BACK_PAD_X,
    MIN_TARGET,
    RACK_GAP,
    VIEW_PATCH,
    VIEW_RACK,
)
from patch_browser.audio_engine import engine_hud_label, engine_hud_should_show
from patch_browser.all_patches_index import AZ_RAIL_LETTERS
from patch_browser.touch_ui_enums import LeftNavMode, Screen, audio_profile_display
from patch_browser.ui_text import text_block_height, wrap_text_lines, wrapped_row_height


LOOPER_TAB_MIN_W = 76
#: Soft: the gap from the header's items to the cards is the gap between cards.
SOFT_HEADER_GAP = RACK_GAP
#: Room the Soft patch card's raise (`soft_skin.CARD_RAISE`, wider than it is
#: offset) needs on its left and top, so its light falls on empty page instead
#: of the nav's scrollbar and the patch title. Measured by
#: tests/test_soft_card_room.py.
SOFT_CARD_ROOM_X = RACK_GAP + 4
SOFT_CARD_ROOM_Y = RACK_GAP + 4
#: The routing chip's width on the Patch screen (plug, controller names, caret).
PATCH_CHIP_W = 150


class TouchBrowserLayoutMixin:
    """Mixin — expects TouchPatchBrowser host attributes."""

    def _left_nav_width(self) -> int:
        if self.left_nav_mode == LeftNavMode.ALL_PATCHES:
            margin = 16
            gap = 10
            return self.width - margin * 2 - self._browser_side_rail_width() - gap
        return LEFT_NAV_COLLAPSED_WIDTH if self.left_nav_collapsed else LEFT_NAV_WIDTH

    def _browser_side_rail_width(self) -> int:
        """A–Z scrub rail (All patches view only)."""
        if self.left_nav_mode == LeftNavMode.ALL_PATCHES:
            return AZ_RAIL_WIDTH
        return 0

    def _cpu_meter_text_size(self) -> tuple[int, int]:
        return self.font_sm.size("CPU")

    def _cpu_meter_width(self) -> int:
        label_w, _label_h = self._cpu_meter_text_size()
        return label_w + CPU_METER_LABEL_GAP + CPU_METER_BAR_W

    def _cpu_meter_height(self) -> int:
        _label_w, label_h = self._cpu_meter_text_size()
        return label_h

    def _peak_meter_text_size(self) -> tuple[int, int]:
        return self.font_sm.size("OUT")

    def _peak_meter_width(self) -> int:
        label_w, _label_h = self._peak_meter_text_size()
        return label_w + CPU_METER_LABEL_GAP + CPU_METER_BAR_W

    def _peak_meter_height(self) -> int:
        _label_w, label_h = self._peak_meter_text_size()
        return label_h

    def _audio_badge_shown(self) -> bool:
        """The audio badge ("Analog") is in the top bar except on the Rack's
        Patch screen, where the slot tabs take its width (Mitch, 2026-12-06).
        The Rack and release 1 keep it."""
        return not (self.rack_home_on and self.home_view != VIEW_RACK)

    def _content_top(self) -> int:
        """Where the content under the header starts. Soft: the header's
        items are the bar's height less their inset, and the cards sit one card
        gap below them. Flat: below the bar."""
        if self.theme.soft:
            return self.status_rect.y + HEADER_ITEM_INSET + HEADER_ITEM_H + SOFT_HEADER_GAP
        return self.status_rect.bottom + 10

    def _audio_badge_width(self) -> int:
        label_w = self.font_sm.size(header_badge_label())[0]
        return label_w + AUDIO_BADGE_PAD_X * 2

    def _looper_hud_width(self) -> int:
        """Counter plus enough track for the sweep to move through.

        The old width fit only the text badge. A sweep needs pixels: below
        ~100 px the leading edge quantizes into visible steps, which is the
        bug f069648 fixed the first time round.
        """
        label_w = self.font_sm.size("4/4")[0]
        return max(
            LOOPER_HUD_MIN_W,
            label_w + LOOPER_HUD_COUNTER_GAP + LOOPER_HUD_PAD_X * 2 + 72,
        )

    def _engine_hud_width(self) -> int:
        state = self.engine_monitor.snapshot()
        label = engine_hud_label(state) or "JACK"
        label_w = self.font_sm.size(label)[0]
        return label_w + AUDIO_BADGE_PAD_X * 2

    def _layout(self) -> None:
        margin = 16
        gap = 10
        status_h = 44
        nav_header_h = 36

        self.status_rect = Rect(margin, margin, self.width - margin * 2, status_h)
        self.status_title_x = self.status_rect.x + 12
        self.rack_back_btn = Rect(0, 0, 0, 0)
        if self.rack_home_on and self.home_view == VIEW_PATCH:
            # "‹ Rack" opens the Patch screen's bar; the slot tabs start after it.
            # One line, so as wide as its text (the tabs need the room) and no wider.
            back_w = max(MIN_TARGET, self.font_sm.size(RACK_BACK_LABEL)[0] + 2 * RACK_BACK_PAD_X)
            self.rack_back_btn = Rect(self.status_rect.x + 4, self.status_rect.y + HEADER_ITEM_INSET, back_w, HEADER_ITEM_H)
            self.status_title_x = self.rack_back_btn.right + RACK_BACK_GAP
        self.system_settings_btn = Rect(
            self.status_rect.right - STATUS_SETTINGS_BTN_W,
            self.status_rect.y,
            STATUS_SETTINGS_BTN_W,
            status_h,
        )
        right_cursor = self.system_settings_btn.x - STATUS_BAR_ITEM_GAP
        if self.show_cpu_meter:
            meter_w = self._cpu_meter_width()
            right_cursor -= meter_w
            meter_h = self._cpu_meter_height()
            self.cpu_meter_rect = Rect(
                right_cursor,
                self.status_rect.y + (status_h - meter_h) // 2,
                meter_w,
                meter_h,
            )
            right_cursor -= STATUS_BAR_ITEM_GAP
        else:
            self.cpu_meter_rect = Rect(right_cursor, self.status_rect.y + 6, 0, 0)
        self.vol_chip_rect = Rect(0, 0, 0, 0)
        if self.rack_home_on:
            # The OUT meter is the master Vol's chip (`vol_chip`): same slot in
            # the bar, same height as the slot tabs, and it stays when the meter
            # bar is hidden, because the chip is how Vol is reached on the Rack.
            chip_w = self._vol_chip_width()
            right_cursor -= chip_w
            self.vol_chip_rect = Rect(right_cursor, self.status_rect.y + HEADER_ITEM_INSET, chip_w, HEADER_ITEM_H)
            self.peak_meter_rect = self._vol_chip_bar_rect()
            right_cursor -= STATUS_BAR_ITEM_GAP
        elif self.show_peak_meter:
            meter_w = self._peak_meter_width()
            right_cursor -= meter_w
            meter_h = self._peak_meter_height()
            self.peak_meter_rect = Rect(
                right_cursor,
                self.status_rect.y + (status_h - meter_h) // 2,
                meter_w,
                meter_h,
            )
            right_cursor -= STATUS_BAR_ITEM_GAP
        else:
            self.peak_meter_rect = Rect(right_cursor, self.status_rect.y + 6, 0, 0)
        if self._audio_badge_shown():
            audio_badge_w = self._audio_badge_width()
            right_cursor -= audio_badge_w
            badge_y, badge_h = (
                (self.status_rect.y + HEADER_ITEM_INSET, HEADER_ITEM_H) if self.theme.soft else (self.status_rect.y + 10, 24)
            )
            self.audio_profile_badge_rect = Rect(right_cursor, badge_y, audio_badge_w, badge_h)
            right_cursor -= STATUS_BAR_ITEM_GAP
        else:
            self.audio_profile_badge_rect = Rect(right_cursor, self.status_rect.y + 10, 0, 0)
        slots_right = self._layout_engine_slots(right_cursor)
        self.scenes_btn_rect = Rect(0, 0, 0, 0)
        if self.home_view == VIEW_RACK:
            # Release 3's Scenes button: the bar's left edge, as tall as the tabs.
            self.scenes_btn_rect = Rect(self.status_rect.x + 4, self.status_rect.y + HEADER_ITEM_INSET,
                                          self._scenes_button_natural_w(), HEADER_ITEM_H)
            self._scenes_btn_laid_w = self.scenes_btn_rect.w
        if self._looper_tab_on():
            # Elastic: the sweep takes everything between the patch title and
            # the badge to its right. More pixels is strictly better here — the
            # leading edge has more room to move, which is the whole reason
            # f069648 went to a single sweep in the first place.
            info = getattr(self, "loaded_patch_info", None) or {}
            title_w = max(
                self.font_md.size(info.get("name") or "No patch loaded")[0],
                self.font_sm.size(info.get("category") or "")[0],
            )
            title_w = min(title_w, int(self.status_rect.w * LOOPER_HUD_TITLE_MAX_FRAC))
            hud_left = self.status_title_x + title_w + LOOPER_HUD_TITLE_GAP
            if self.home_view == VIEW_RACK:
                # The Rack's top left is the Scenes button; the tab starts after it.
                hud_left = self.scenes_btn_rect.right + STATUS_BAR_ITEM_GAP
            elif slots_right is not None:
                # Engine slots replace the title block; the sweep takes the rest.
                hud_left = slots_right + LOOPER_HUD_TITLE_GAP
            looper_w = max(0, right_cursor - hud_left)
            min_w = LOOPER_TAB_MIN_W if self.rack_home_on else LOOPER_HUD_MIN_W
            if looper_w < min_w:
                # Long title: fall back to the reserved minimum and let the
                # title truncate instead of starving the sweep. The Rack's
                # tab is a glyph and a short sweep, so three slot tabs and
                # the tab fit side by side on the Patch screen.
                looper_w = min_w
                hud_left = right_cursor - looper_w
            self.looper_hud_rect = Rect(
                hud_left,
                self.status_rect.y + LOOPER_HUD_TOP_PAD,
                looper_w,
                LOOPER_HUD_H,
            )
            if self.rack_home_on:
                # The HUD is a tab: as tall as the slot tabs, and it takes taps.
                self.looper_hud_rect = Rect(hud_left, self.status_rect.y + HEADER_ITEM_INSET, looper_w, HEADER_ITEM_H)
            right_cursor = hud_left - STATUS_BAR_ITEM_GAP
        else:
            self.looper_hud_rect = Rect(right_cursor, self.status_rect.y + 10, 0, 0)
        if self.home_view == VIEW_RACK and self.scenes_btn_rect.right + STATUS_BAR_ITEM_GAP > (
            self.looper_hud_rect.x if self.looper_hud_rect.w > 0 else right_cursor + STATUS_BAR_ITEM_GAP
        ):
            # The Looper tab keeps its minimum: the Scenes button gives up the width.
            limit = self.looper_hud_rect.x if self.looper_hud_rect.w > 0 else right_cursor + STATUS_BAR_ITEM_GAP
            self.scenes_btn_rect = Rect(
                self.scenes_btn_rect.x, self.scenes_btn_rect.y,
                max(MIN_TARGET, limit - STATUS_BAR_ITEM_GAP - self.scenes_btn_rect.x), self.scenes_btn_rect.h,
            )
        right_cursor -= STATUS_BAR_ITEM_GAP
        # Engine HUD retired: it read "JACK" permanently, which is not news, and
        # it occupied the space left of Analog where the beat counter belongs.
        self.engine_hud_rect = Rect(right_cursor, self.status_rect.y + 10, 0, 0)
        content_top = self._content_top()
        content_bottom = self.height - BROWSER_BOTTOM_MARGIN
        left_w = self._left_nav_width()

        carousel_active = self._browse_carousel_active()
        if carousel_active:
            track_x = self._browse_track_offset_px()
            nav_x = track_x + BROWSE_FILTER_W
            filter_pane_rect = Rect(track_x, content_top, BROWSE_FILTER_W, content_bottom - content_top)
        else:
            nav_x = margin
            filter_pane_rect = Rect(0, 0, 0, 0)

        self.left_panel_rect = Rect(nav_x, content_top, left_w, content_bottom - content_top)
        self.nav_toggle_btn = Rect(nav_x, content_top, left_w, content_bottom - content_top)
        nav_header_w = left_w if self.left_nav_mode == LeftNavMode.ALL_PATCHES else LEFT_NAV_WIDTH
        self.nav_header_rect = Rect(nav_x, content_top, nav_header_w, nav_header_h)
        self._layout_browse_filter_pane(pane=filter_pane_rect)
        self._update_nav_list_geometry(content_top, content_bottom, nav_header_h, margin, nav_x=nav_x)

        rail_x = nav_x + left_w + gap
        rail_w = self._browser_side_rail_width()

        if self.left_nav_mode == LeftNavMode.ALL_PATCHES:
            self.az_rail_rect = Rect(
                rail_x,
                content_top,
                AZ_RAIL_WIDTH,
                content_bottom - content_top,
            )
            self._layout_az_rail_letters()
            self.main_rect = Rect(rail_x + rail_w, content_top, 0, 0)
        else:
            self.az_rail_rect = Rect(0, 0, 0, 0)
            self.az_rail_letter_rects = []
            if carousel_active:
                main_x = nav_x + left_w
                self.main_rect = Rect(main_x, content_top, BROWSE_PATCH_W, content_bottom - content_top)
            else:
                main_x = margin + left_w + gap + rail_w
                main_w = self.width - margin * 2 - left_w - gap - rail_w
                self.main_rect = Rect(main_x, content_top, main_w, content_bottom - content_top)
        if self.theme.soft and self.main_rect.w > 0:
            # The card's raise spills left of its edge: leave it room (see SOFT_CARD_ROOM_X).
            self.main_rect = Rect(self.main_rect.x + SOFT_CARD_ROOM_X, self.main_rect.y,
                                  self.main_rect.w - SOFT_CARD_ROOM_X, self.main_rect.h)
        self._layout_detail_panel()

        self._layout_nav_buttons()

        panel_w = min(SETTINGS_PANEL_W, self.width - margin)
        self.settings_panel_rect = Rect(self.width - panel_w, margin, panel_w, self.height - margin * 2)
        self._layout_settings_content()
        self._layout_vol_popover()
        if self.home_view == VIEW_RACK:
            self._layout_rack()
    def _layout_detail_panel(self) -> None:
        """The fader pane's layout, everything that follows `main_rect`: the
        the fader strip, the favourite star, Norm., the
        mod-knob switch. The Patch screen calls it with its own `main_rect`; the
        Rack's expanded slot calls it with `main_rect` set to the card's panel."""
        action_row_h = max(NORM_ROW_H, FAVORITES_BTN_SIZE)
        bottom_row_y = self._detail_bottom_row_y()
        self._layout_mixer_strip()
        # The control section's card: under the title on the Patch screen; the
        # whole pane in the open Rack card (its header has the name).
        header_h = self._detail_header_height() + (0 if self._detail_title_hidden() else 4)
        if self.theme.soft and not self._detail_title_hidden():
            header_h += SOFT_CARD_ROOM_Y
        self.control_card_rect = Rect(
            self.main_rect.x, self.main_rect.y + header_h, self.main_rect.w, self.main_rect.h - header_h
        )
        self.favorites_btn = Rect(
            self.main_rect.right - FAVORITES_BTN_SIZE - 8,
            bottom_row_y + (action_row_h - FAVORITES_BTN_SIZE) // 2,
            FAVORITES_BTN_SIZE,
            FAVORITES_BTN_SIZE,
        )
        self.normalize_btn = Rect(
            self.favorites_btn.x - NORM_ROW_W - 10,
            bottom_row_y + (action_row_h - NORM_ROW_H) // 2,
            NORM_ROW_W,
            NORM_ROW_H,
        )
        # The routing chip: the Rack card's controller control, at the control
        # card's bottom left. Patch screen with the Rack on only; the open Rack
        # card has its own (the card's), and release 1 keeps the tab's line.
        self.patch_controller_rect = Rect(0, 0, 0, 0)
        lone = getattr(self, "rack_single", False) and self.home_view == VIEW_RACK and self.rack_expanded_card is not None
        if self.rack_home_on and ((self.home_view == VIEW_PATCH and not self._detail_title_hidden()) or lone):
            chip_w = max(0, min(PATCH_CHIP_W, self.favorites_btn.x - self.main_rect.x - CARD_PAD * 2))
            self.patch_controller_rect = Rect(self.main_rect.x + CARD_PAD, bottom_row_y, chip_w, action_row_h)
        self._layout_mod_wheel_row(bottom_row_y, action_row_h)

    def _layout_mod_wheel_row(self, bottom_row_y: int | None = None, action_row_h: int | None = None) -> None:
        """Mod-knob switch left of Norm. Only with MPE_FX_HOST on. The label is
        chosen against the full-width slot (`mod_wheel_slot_rect`), then the row
        shrinks to the label and its switch with a normal gap between them, so
        the touch target (`mod_wheel_switch_rect`) is the label and the switch."""
        if bottom_row_y is None:
            bottom_row_y, action_row_h = self._mod_row_args
        self._mod_row_args = (bottom_row_y, action_row_h)
        policy = getattr(self, "fx_model", None)
        left = self.main_rect.x + DETAIL_TITLE_PAD_X
        chip = getattr(self, "patch_controller_rect", None)
        if chip is not None and chip.w > 0:
            left = chip.right + 10  # the routing chip holds the row's left end
        right = self.normalize_btn.x - 10
        width = min(MOD_WHEEL_SWITCH_W, right - left)
        self.mod_wheel_switch_rect = Rect(0, 0, 0, 0)
        self.mod_wheel_slot_rect = self.mod_wheel_switch_rect
        self._mod_wheel_label_w = 0
        if policy is None or not policy.enabled or width <= 0:
            return
        slot = Rect(right - width, bottom_row_y + (action_row_h - NORM_ROW_H) // 2, width, NORM_ROW_H)
        self.mod_wheel_slot_rect = self.mod_wheel_switch_rect = slot
        compact = slot.w < 180
        font, budget = self._toggle_label_budget(slot)
        label_w = min(budget, self._text_px(font, self._mod_knob_switch_label()))
        toggle = self._toggle_switch_rect(slot, compact=compact)
        pad_l = 12 if compact else 16
        pad_r = slot.right - toggle.right
        row_w = min(slot.w, pad_l + label_w + MOD_WHEEL_LABEL_GAP + toggle.w + pad_r)
        self._mod_wheel_label_w = label_w
        self.mod_wheel_switch_rect = Rect(slot.right - row_w, slot.y, row_w, slot.h)
    def _settings_panel_x(self) -> int:
        """Animated X offset — panel slides in from the right edge."""
        hidden_x = self.width
        shown_x = self.settings_panel_rect.x
        return int(hidden_x + (shown_x - hidden_x) * self._settings_slide)
    def _settings_toggle_label_width(self, inner_w: int) -> int:
        return max(1, inner_w - 16 - SETTINGS_TOGGLE_W - 16)
    def _settings_action_label_width(self, inner_w: int) -> int:
        return max(1, inner_w - 32)
    def _settings_row_height(self, label: str, inner_w: int, *, toggle: bool = False) -> int:
        max_w = (
            self._settings_toggle_label_width(inner_w)
            if toggle
            else self._settings_action_label_width(inner_w)
        )
        return wrapped_row_height(self.font_md, label, max_w)
    def _open_settings_panel(self, *, focus: str | None = None) -> None:
        self._reset_settings_navigation()
        if focus == "audio_profile":
            self._settings_view = "audio"
        self._layout_settings_content()
        self._settings_content_scroll.reset()
        self._sync_settings_scroll_viewport()
        self.screen_state = Screen.SETTINGS
    def _close_settings_panel(self) -> None:
        self._reset_settings_navigation()
        self.screen_state = Screen.BROWSER
        self._relayout_if_looper_tab_moved()  # Settings > Looper may have switched it

    def _relayout_if_looper_tab_moved(self) -> None:
        """The Looper tab's rect is laid out only in `_layout`: when the switch
        (or Show tempo bar) no longer agrees with it, lay out again, so an
        invisible tab takes no tap and a shown one has a target."""
        if (self.looper_hud_rect.w > 0) != self._looper_tab_on():
            self._layout()
    def _panel_local_to_screen(self, rect: Rect, *, scrolled: bool = False) -> Rect:
        px = self._settings_panel_x()
        py = self.settings_panel_rect.y
        scroll = int(self._settings_content_scroll.scroll_pixels) if scrolled else 0
        content_top = SETTINGS_PANEL_HEADER_H if scrolled else 0
        return Rect(rect.x + px, rect.y + py + content_top - scroll, rect.w, rect.h)
    def _settings_scroll_viewport_screen(self) -> Rect:
        px = self._settings_panel_x()
        vp = self._settings_scroll_viewport
        return Rect(vp.x + px, vp.y + self.settings_panel_rect.y, vp.w, vp.h)
    def _settings_panel_screen_rect(self) -> Rect:
        return Rect(
            self._settings_panel_x(),
            self.settings_panel_rect.y,
            self.settings_panel_rect.w,
            self.settings_panel_rect.h,
        )
    def _settings_panel_contains(self, pos: tuple[int, int]) -> bool:
        return self._settings_panel_screen_rect().contains(*pos)
    def _sync_settings_scroll_viewport(self) -> None:
        self._settings_content_scroll.viewport = self._settings_scroll_viewport_screen()
    def _tick_settings_animation(self, dt: float) -> None:
        target = 1.0 if self.screen_state == Screen.SETTINGS else 0.0
        if abs(self._settings_slide - target) < 0.004:
            self._settings_slide = target
        else:
            step = min(1.0, SETTINGS_PANEL_ANIM_SPEED * dt)
            self._settings_slide += (target - self._settings_slide) * step
        if self._settings_slide > 0.004 or self.screen_state == Screen.SETTINGS:
            self._sync_settings_scroll_viewport()
    def _update_nav_list_geometry(
        self,
        content_top: int | None = None,
        content_bottom: int | None = None,
        nav_header_h: int = 36,
        margin: int = 16,
        nav_x: int | None = None,
    ) -> None:
        if content_top is None:
            content_top = self._content_top()
            content_bottom = self.height - BROWSER_BOTTOM_MARGIN
        if nav_x is None:
            nav_x = (
                self._browse_track_offset_px() + BROWSE_FILTER_W
                if self._browse_carousel_active()
                else margin
            )

        show_folder_title = (
            not self.left_nav_collapsed
            and self.left_nav_mode in (LeftNavMode.PATCHES, LeftNavMode.ALL_PATCHES)
        )
        folder_title_h = NAV_FOLDER_TITLE_H if show_folder_title else 0
        list_top = content_top + nav_header_h + 4 + folder_title_h

        if show_folder_title:
            title_w = (
                self._left_nav_width()
                if self.left_nav_mode == LeftNavMode.ALL_PATCHES
                else LEFT_NAV_WIDTH
            )
            self.nav_folder_title_rect = Rect(
                nav_x,
                content_top + nav_header_h + 4,
                title_w,
                folder_title_h,
            )
        else:
            self.nav_folder_title_rect = None

        list_w = (
            self._left_nav_width()
            if self.left_nav_mode == LeftNavMode.ALL_PATCHES
            else LEFT_NAV_WIDTH
        )
        list_rect = Rect(nav_x, list_top, list_w, content_bottom - list_top)
        if self.left_nav_mode == LeftNavMode.ALL_PATCHES:
            row_height = ALL_PATCHES_ROW_HEIGHT
        elif self.left_nav_mode == LeftNavMode.PATCHES:
            row_height = PATCHES_ROW_HEIGHT
        else:
            row_height = 44
        self._nav_list_full_rect = list_rect
        if not hasattr(self, "nav_list"):
            self.nav_list = ScrollList(list_rect, row_height=row_height)
        else:
            self.nav_list.rect = list_rect
            self.nav_list.row_height = row_height
            self.nav_list._clamp_scroll()
        self._layout_jump_strip()

    def _layout_jump_strip(self) -> None:
        """Give a patch list that overflows a jump strip at its right edge.

        The strip's width comes out of the list rect, so a row tap can never land
        on the strip and the strip never covers a row. Re-run whenever the items
        or the list geometry change (it depends on both).
        """
        full = getattr(self, "_nav_list_full_rect", None)
        if full is None or not hasattr(self, "nav_list"):
            self.jump_strip_rect = Rect(0, 0, 0, 0)
            return
        nav = self.nav_list
        inner_h = full.h - nav.padding * 2
        show = (
            self.left_nav_mode == LeftNavMode.PATCHES
            and not self.left_nav_collapsed
            and nav.content_height() > inner_h
        )
        if not show:
            self.jump_strip_rect = Rect(0, 0, 0, 0)
            nav.rect = full
        else:
            self.jump_strip_rect = Rect(
                full.right - JUMP_STRIP_W, full.y, JUMP_STRIP_W, full.h
            )
            nav.rect = Rect(full.x, full.y, full.w - JUMP_STRIP_W - JUMP_STRIP_GAP, full.h)
        nav._clamp_scroll()

    def _jump_strip_thumb_h(self) -> int:
        rect = self.jump_strip_rect
        nav = self.nav_list
        return thumb_height(
            rect.h,
            nav.rect.h - nav.padding * 2,
            nav.content_height(),
            JUMP_STRIP_THUMB_MIN_H,
        )
    def _layout_az_rail_letters(self) -> None:
        letters = AZ_RAIL_LETTERS
        count = len(letters)
        if count == 0 or self.az_rail_rect.h <= 0:
            self.az_rail_letter_rects = []
            return
        cell_h = max(8, self.az_rail_rect.h // count)
        rects: list[tuple[str, Rect]] = []
        y = self.az_rail_rect.y
        for letter in letters:
            h = min(cell_h, self.az_rail_rect.bottom - y)
            if h <= 0:
                break
            rects.append(
                (
                    letter,
                    Rect(self.az_rail_rect.x, y, self.az_rail_rect.w, h),
                )
            )
            y += h
        self.az_rail_letter_rects = rects

    def _layout_nav_buttons(self) -> None:
        y = self.nav_header_rect.y + 4
        btn_h = 28
        icon_w = 32
        all_w = 40
        x = self.nav_header_rect.x + 6
        if self.left_nav_mode in (LeftNavMode.PATCHES, LeftNavMode.ALL_PATCHES):
            self.nav_back_btn = Rect(x, y, 36, btn_h)
            x += 42
        else:
            self.nav_back_btn = Rect(0, 0, 0, 0)
        self.nav_current_btn = Rect(x, y, icon_w, btn_h)
        x += icon_w + 6
        self.nav_all_btn = Rect(x, y, all_w, btn_h)
        self.browse_filter_open_btn = Rect(0, 0, 0, 0)
        self.browse_looper_open_btn = Rect(0, 0, 0, 0)
        if self.left_nav_mode != LeftNavMode.ALL_PATCHES:
            self.nav_collapse_btn = Rect(self.nav_header_rect.right - 38, y, 32, btn_h)
            if self._browse_carousel_active():
                self.browse_filter_open_btn = Rect(self.nav_header_rect.right - 76, y, 32, btn_h)
                if not self.rack_home_on:
                    # With the Rack on the Looper tab in the top bar replaces this
                    # icon: its 38 px stay empty.
                    self.browse_looper_open_btn = Rect(self.nav_header_rect.right - 114, y, 32, btn_h)
        else:
            self.nav_collapse_btn = Rect(0, 0, 0, 0)

    def _az_rail_letter_at(self, pos: tuple[int, int]) -> str | None:
        for letter, rect in self.az_rail_letter_rects:
            if rect.contains(*pos):
                return letter
        return None
    def _mixer_channel_defs(self) -> list[dict]:
        from patch_browser.mixer_controls import mixer_controls_for_browser

        defs: list[dict] = []
        for control in mixer_controls_for_browser(self):
            if not control.visible(self):
                continue
            spec = control.spec
            defs.append(
                {
                    "id": spec.channel_id,
                    "label": self._mixer_control_label(control),
                    "min": spec.min_value,
                    "max": spec.max_value,
                    "enabled": True,
                }
            )
        return defs

    def _detail_title_block(self) -> tuple[list[str], list[str], int, int, int]:
        """Patch name/category lines and y positions (name_y, cat_y, header_bottom).
        Empty while a Rack card is open: its header already carries the name."""
        if self._detail_title_hidden():
            y = self.main_rect.y
            return [], [], y, y, y
        text_w = max(1, self.main_rect.w - DETAIL_TITLE_PAD_X * 2)
        name_y = self.main_rect.y + DETAIL_TITLE_PAD_TOP
        if not getattr(self, "detail_patch", None):
            header_bottom = self.main_rect.y + DETAIL_HEADER_MIN_H
            return [], [], name_y, name_y, header_bottom

        name_lines = wrap_text_lines(
            self.font_lg,
            self.detail_patch["name"],
            text_w,
            max_lines=2,
        )
        name_block_h = text_block_height(self.font_lg, len(name_lines), line_spacing=4)
        cat_y = name_y + name_block_h + DETAIL_TITLE_GAP
        cat_lines = wrap_text_lines(
            self.font_sm,
            patch_browse_subtitle(self.detail_patch)
            if self.detail_patch.get("inner_segments")
            else self.detail_patch["category"],
            text_w,
            max_lines=2,
        )
        cat_block_h = text_block_height(self.font_sm, len(cat_lines), line_spacing=2)
        header_bottom = cat_y + cat_block_h
        return name_lines, cat_lines, name_y, cat_y, header_bottom

    def _detail_title_hidden(self) -> bool:
        """The open Rack card's header holds the patch name, so the pane under it
        has no title of its own (the Patch screen's pane does)."""
        return self._rack_view_up() and getattr(self, "rack_expanded_card", None) is not None

    def _detail_header_height(self) -> int:
        if self._detail_title_hidden():
            return 0
        _, _, _name_y, _, header_bottom = self._detail_title_block()
        return max(DETAIL_HEADER_MIN_H, header_bottom - self.main_rect.y)

    def _detail_bottom_row_y(self) -> int:
        action_row_h = max(NORM_ROW_H, FAVORITES_BTN_SIZE)
        return self.main_rect.bottom - action_row_h - BROWSER_BOTTOM_MARGIN

    def _layout_mixer_strip(self) -> None:
        defs = self._mixer_channel_defs()
        self.pane_steppers = []
        self._pane_octave_laid = self._pane_octave_sig()
        # The Oct stepper is a column of the row, right after Level.
        octave_at = self._octave_column_index([d["id"] for d in defs], self._pane_octave_engine())
        if not defs:
            self.mixer_channels = []
            return

        strip_top = self.main_rect.y + self._detail_header_height() + DETAIL_MIXER_GAP
        bottom_row_y = self._detail_bottom_row_y()
        available = bottom_row_y - strip_top - MIXER_BOTTOM_GAP
        track_h = max(FADER_TRACK_H, available - MIXER_LABEL_H)
        pad_x = DETAIL_TITLE_PAD_X
        inner_w = max(FADER_COLUMN_W, self.main_rect.w - pad_x * 2)
        strip_x = self.main_rect.x + pad_x
        widths = [FADER_COLUMN_W] * len(defs)
        if octave_at is not None:
            widths.insert(octave_at, OCTAVE_COLUMN_W)
        xs = row_columns(strip_x, inner_w, widths, 16 if octave_at is None else OCTAVE_MIN_GAP)

        self.mixer_channels = []
        if octave_at is not None:
            col_x = xs.pop(octave_at)
            self.pane_steppers = [octave_stepper(
                self._pane_octave_engine(), Rect(col_x, strip_top, OCTAVE_COLUMN_W, track_h + MIXER_LABEL_H),
                Rect(col_x, strip_top, OCTAVE_COLUMN_W, track_h))]
        for i, spec in enumerate(defs):
            col_x = xs[i]
            track_x = col_x + (FADER_COLUMN_W - FADER_TRACK_W) // 2
            column_rect = Rect(col_x, strip_top, FADER_COLUMN_W, track_h + MIXER_LABEL_H)
            track_rect = Rect(track_x, strip_top, FADER_TRACK_W, track_h)
            self.mixer_channels.append(
                MixerChannel(
                    channel_id=spec["id"],
                    label=spec["label"],
                    min_value=spec["min"],
                    max_value=spec["max"],
                    enabled=spec["enabled"],
                    column_rect=column_rect,
                    track_rect=track_rect,
                )
            )
    def _relayout(self) -> None:
        self._layout()
        self._refresh_lists()
