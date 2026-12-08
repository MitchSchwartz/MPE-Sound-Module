"""The Looper tab: the top bar's looper HUD becomes a tab that exists only while
the Looper is on, takes taps, and replaces the nav header's Looper icon."""

from __future__ import annotations

import os
import unittest
from unittest import mock

from tests.fake_pygame import install_fake_pygame

install_fake_pygame()

from patch_browser import engine_slots as slots  # noqa: E402
from patch_browser import rack_home  # noqa: E402
from patch_browser.touch_ui_enums import LeftNavMode, Screen  # noqa: E402
from tests.test_rack_home import _RackCase, center  # noqa: E402

SYNCED = {"connected": True, "bpm": 120, "sl": {}}  # a MIDI clock, no loop


class _TabCase(_RackCase):
    LOOPER_ON = True

    def make(self, fx_enabled=True):
        b = super().make(fx_enabled)
        b.switches["looper"].off = not self.LOOPER_ON
        b._layout()
        return b

    def patch_view(self, **kw):
        b = self.make(**kw)
        b._show_patch_view()
        return b

    def pane_open(self, b):
        return b._browse_carousel.stop == "filter" and b._browse_left_pane_mode == "looper"


class LooperOff(_TabCase):
    LOOPER_ON = False

    def test_there_is_no_tab_rect_on_either_view(self):
        b = self.make()
        self.assertEqual(b.looper_hud_rect.w, 0)
        b._show_patch_view()
        self.assertEqual(b.looper_hud_rect.w, 0)

    def test_a_tap_where_the_tab_would_be_does_nothing(self):
        b = self.patch_view()
        spot = (b.audio_profile_badge_rect.x - 40, b.status_rect.y + 20)
        with mock.patch.object(b, "_looper_tab_tap") as tap:
            b._handle_browser_tap(spot)
        tap.assert_not_called()

    def test_nothing_is_drawn_there_not_even_the_clock_tempo_readout(self):
        for view in ("rack", "patch"):
            b = self.make()
            if view == "patch":
                b._show_patch_view()
            b.looper_monitor.snapshot = lambda: SYNCED
            with mock.patch.object(b, "_draw_tempo_readout") as readout, \
                    mock.patch.object(b, "_draw_looper_tab") as tab:
                b._draw_status_bar()
            with self.subTest(view=view):
                readout.assert_not_called()
                tab.assert_not_called()

    def test_with_the_looper_on_the_same_clock_does_show_its_tempo_in_the_tab(self):
        b = self.make()
        b.switches["looper"].off = False
        b._layout()
        b.looper_monitor.snapshot = lambda: SYNCED
        with mock.patch.object(b, "_draw_tempo_readout") as readout:
            b._draw_status_bar()
        readout.assert_called_once()

    def test_the_slot_tabs_get_the_width_the_tab_would_have_held(self):
        reserves = []
        real = slots.slot_widths

        def spy(available, naturals, *, reserve):
            reserves.append(reserve)
            return real(available, naturals, reserve=reserve)

        from tests.test_rack_home import ProviderCase  # noqa: F401  (three slots need a sampler)
        from tests.test_engine_provider import ProviderCase as Providers

        class Case(Providers):
            def runTest(self):
                pass

        case = Case()
        case.setUp()
        try:
            with mock.patch.dict(os.environ, {rack_home.RACK_HOME_ENV: "1"}):
                b = case.sampler_browser()
                b.screen_state = Screen.BROWSER
                b._show_patch_view()
                for on in (True, False):
                    b.switches["looper"].off = not on
                    with mock.patch.object(slots, "slot_widths", side_effect=spy):
                        b._layout()
                    with self.subTest(looper_on=on):
                        self.assertEqual(b.looper_hud_rect.w > 0, on)
                self.assertGreater(reserves[-2], 0)
                self.assertEqual(reserves[-1], 0)
        finally:
            case.doCleanups()

    def test_the_nav_header_keeps_no_looper_icon_either_way(self):
        b = self.patch_view()
        self.assertEqual(b.browse_looper_open_btn.w, 0)


class LooperOn(_TabCase):
    def test_the_tab_is_in_the_bar_left_of_the_badge_and_a_real_target(self):
        for view in ("rack", "patch"):
            b = self.make()
            if view == "patch":
                b._show_patch_view()
            r = b.looper_hud_rect
            with self.subTest(view=view):
                self.assertGreaterEqual(r.w, 76)
                self.assertGreaterEqual(r.h, 40)
                self.assertTrue(b.status_rect.y <= r.y and r.bottom <= b.status_rect.bottom)
                self.assertLessEqual(r.right, b.audio_profile_badge_rect.x)
                if view == "rack":
                    # The Scenes button holds the bar's left edge; the tab starts after it.
                    self.assertEqual(b.scenes_btn_rect.x, b.status_rect.x + 4)
                    self.assertLessEqual(b.scenes_btn_rect.right, r.x)

    def test_the_tab_never_overlaps_a_slot_tab_on_the_patch_screen(self):
        # Slots in use fill the bar: the slot tabs and the Looper tab must fit.
        from tests.test_rack_faders import _FadersCase

        class Case(_FadersCase):
            def runTest(self):
                pass

        case = Case()
        case.setUp()
        try:
            with mock.patch.dict(os.environ, {rack_home.RACK_HOME_ENV: "1"}):
                b = case.rack()
                b.screen_state = Screen.BROWSER
                b.switches["looper"].off = False
                b._show_patch_view()
                b._layout()
                self.assertEqual(len(b.engine_slot_rects), 3)
                for name, r in b.engine_slot_rects.items():
                    with self.subTest(slot=name):
                        self.assertLessEqual(r.right, b.looper_hud_rect.x)
        finally:
            case.doCleanups()

    def test_it_is_drawn_with_a_glyph_and_the_rack_draws_it_too(self):
        from patch_browser import touch_browser_draw as draw

        for view in ("rack", "patch"):
            b = self.make()
            if view == "patch":
                b._show_patch_view()
            with mock.patch.object(draw, "draw_looper_icon") as glyph:
                b._draw_status_bar()
            with self.subTest(view=view):
                glyph.assert_called_once()

    def test_show_tempo_bar_off_hides_the_sweep_but_the_tab_stays(self):
        b = self.make()
        b.show_looper_hud = False
        b._layout()
        self.assertGreater(b.looper_hud_rect.w, 0)
        b.looper_monitor.snapshot = lambda: SYNCED
        with mock.patch.object(b, "_draw_tempo_readout") as readout, \
                mock.patch.object(b, "_draw_looper_tab", wraps=b._draw_looper_tab) as tab:
            b._draw_status_bar()
        tab.assert_called_once()
        readout.assert_not_called()

    def test_with_the_switch_off_the_hud_is_release_1s_and_there_is_no_tap(self):
        os.environ.pop(rack_home.RACK_HOME_ENV, None)
        with mock.patch.dict(os.environ, {rack_home.RACK_HOME_ENV: "0"}):
            b = self.make()
            with mock.patch.object(b, "_looper_tab_tap") as tap:
                b._handle_browser_tap(center(b.looper_hud_rect))
            tap.assert_not_called()
            self.assertGreater(b.browse_looper_open_btn.w, 0, "release 1 keeps the nav header icon")


class SwitchedWhileUp(_RackCase):
    """The tab's rect is laid out in `_layout` only. Switched the way the player
    does it (Settings > Looper, then Settings closed), or by the switch's own
    stamp moving, the rect must follow at once: an invisible tab took the tap
    (opening the songs pane) and a switched-on Looper had no tab."""

    def toggle_via_settings(self, b):
        b._open_settings_panel()
        with mock.patch.object(slots, "set_looper", return_value=True):
            b._toggle_engine("looper")
        b._close_settings_panel()

    def make_with(self, looper_on, view="rack"):
        b = self.make()
        b.switches["looper"].off = not looper_on
        b._layout()
        if view == "patch":
            b._show_patch_view()
        return b

    def test_looper_off_from_settings_removes_the_tab_and_its_target(self):
        for view in ("rack", "patch"):
            with self.subTest(view=view):
                b = self.make_with(True, view)
                tab = b.looper_hud_rect
                self.assertGreater(tab.w, 0)
                self.toggle_via_settings(b)
                self.assertTrue(b.switches["looper"].off)
                self.assertEqual(b.looper_hud_rect.w, 0, "Looper off but its tab rect is still laid out")
                with mock.patch.object(b, "_looper_tab_tap") as tap:
                    self.tap("pygame", b, center(tab))
                tap.assert_not_called()

    def test_looper_on_from_settings_shows_the_tab(self):
        for view in ("rack", "patch"):
            with self.subTest(view=view):
                b = self.make_with(False, view)
                self.assertEqual(b.looper_hud_rect.w, 0)
                self.toggle_via_settings(b)
                self.assertFalse(b.switches["looper"].off)
                self.assertGreater(b.looper_hud_rect.w, 0, "Looper on but its tab has no rect")

    def test_a_switch_stamp_move_relays_out_the_tab(self):
        b = self.make_with(True)
        self.assertGreater(b.looper_hud_rect.w, 0)
        switch = b.switches["looper"]

        def refresh(live, _s=switch):
            _s.off = True  # the Looper was switched off elsewhere: its stamp moved

        with mock.patch.object(switch, "refresh", side_effect=refresh):
            b._refresh_engine_slots(force=True)
        self.assertEqual(b.looper_hud_rect.w, 0)


class TapOnThePatchScreen(_TabCase):
    def test_a_tap_opens_the_songs_pane_and_a_second_tap_closes_it(self):
        b = self.patch_view()
        self.assertFalse(self.pane_open(b))
        b._handle_browser_tap(center(b.looper_hud_rect))
        self.assertTrue(self.pane_open(b))
        self.assertEqual(b.home_view, "patch")
        b._handle_browser_tap(center(b.looper_hud_rect))
        self.assertFalse(self.pane_open(b))
        self.assertEqual(b.home_view, "patch")

    def test_a_collapsed_navigator_is_expanded_first(self):
        b = self.patch_view()
        b._toggle_nav_collapsed()
        self.assertTrue(b.left_nav_collapsed)
        b._handle_browser_tap(center(b.looper_hud_rect))
        self.assertFalse(b.left_nav_collapsed)
        self.assertTrue(self.pane_open(b))

    def test_the_all_list_returns_to_the_folder_list_first(self):
        b = self.patch_view()
        with mock.patch.object(b, "_go_back_from_all_patches", wraps=b._go_back_from_all_patches) as back:
            b.left_nav_mode = LeftNavMode.ALL_PATCHES
            b._handle_browser_tap(center(b.looper_hud_rect))
        back.assert_called_once()
        self.assertNotEqual(b.left_nav_mode, LeftNavMode.ALL_PATCHES)

    def test_the_songs_pane_still_closes_with_rack_back(self):
        b = self.patch_view()
        b._handle_browser_tap(center(b.looper_hud_rect))
        b._handle_browser_tap(center(b.rack_back_btn))
        self.assertEqual(b.home_view, "rack")
        b._show_patch_view()
        self.assertFalse(self.pane_open(b))


class TapOnTheRack(_TabCase):
    def test_a_tap_opens_the_active_slots_patch_screen_with_the_pane_open(self):
        b = self.make()
        self.assertEqual(b.home_view, "rack")
        b._handle_browser_tap(center(b.looper_hud_rect))
        self.assertEqual((b.home_view, b.screen_state), ("patch", Screen.BROWSER))
        self.assertTrue(self.pane_open(b))

    def test_closing_the_pane_from_the_tab_returns_to_the_rack(self):
        b = self.make()
        b._handle_browser_tap(center(b.looper_hud_rect))
        b._handle_browser_tap(center(b.looper_hud_rect))
        self.assertEqual(b.home_view, "rack")
        self.assertFalse(self.pane_open(b))

    def test_a_pane_opened_on_the_patch_screen_does_not_send_the_next_close_to_the_rack(self):
        b = self.make()
        b._handle_browser_tap(center(b.looper_hud_rect))  # from the Rack
        b._handle_browser_tap(center(b.rack_back_btn))  # back by the button
        b._show_patch_view()
        b._handle_browser_tap(center(b.looper_hud_rect))  # opened here
        b._handle_browser_tap(center(b.looper_hud_rect))  # closed here
        self.assertEqual(b.home_view, "patch")


class OutChipPopoverOwnsTheTouch(_TabCase):
    def test_while_the_vol_popover_is_open_a_tab_tap_only_closes_it(self):
        import pygame

        b = self.make()
        b._open_vol_popover()
        self.assertTrue(b._vol_popover_up())
        pos = center(b.looper_hud_rect)
        with mock.patch.object(b, "_looper_tab_tap") as tap:
            b._handle_event(pygame.event.Event(pygame.MOUSEBUTTONDOWN, {"pos": pos, "button": 1}))
            b._handle_event(pygame.event.Event(pygame.MOUSEBUTTONUP, {"pos": pos, "button": 1}))
        tap.assert_not_called()
        self.assertFalse(b._vol_popover_up())
        with mock.patch.object(b, "_looper_tab_tap") as tap:
            b._handle_event(pygame.event.Event(pygame.MOUSEBUTTONDOWN, {"pos": pos, "button": 1}))
            b._handle_event(pygame.event.Event(pygame.MOUSEBUTTONUP, {"pos": pos, "button": 1}))
        tap.assert_called_once()


if __name__ == "__main__":
    unittest.main()
