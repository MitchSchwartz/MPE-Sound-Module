"""The Rack home screen: the view switch, and that the Patch screen's controls
are dead while the Rack is up."""

from __future__ import annotations

import os
import unittest
from unittest import mock

from tests.fake_pygame import install_fake_pygame

install_fake_pygame()

from patch_browser import rack_home  # noqa: E402
from patch_browser.context_menu import ContextTarget  # noqa: E402
from patch_browser.touch_ui_enums import Screen  # noqa: E402
from tests.test_fx_touch_ui import _BrowserCase  # noqa: E402


def center(rect):
    return rect.x + rect.w // 2, rect.y + rect.h // 2


class _RackCase(_BrowserCase):
    SWITCH = "1"

    def setUp(self):
        super().setUp()
        env = {} if self.SWITCH is None else {rack_home.RACK_HOME_ENV: self.SWITCH}
        patcher = mock.patch.dict(os.environ, env)
        patcher.start()
        self.addCleanup(patcher.stop)
        if self.SWITCH is None:
            os.environ.pop(rack_home.RACK_HOME_ENV, None)

    def make(self, fx_enabled=True):
        b = self._make_browser(fx_enabled=fx_enabled)
        b.screen_state = Screen.BROWSER
        b.nav_list.set_items(["One", "Two", "Three"])
        b._touch_list_capture = b._touch_browse_capture = False
        b._az_rail_capture = b._jump_strip_capture = False
        b._layout()
        return b

    # Both input paths, as the fader tests do: SDL events into _handle_event,
    # and the evdev queue drained as the main loop does.
    def tap(self, path, b, pos, end=None, hold=None):
        import pygame

        if path == "pygame":
            b._handle_event(pygame.event.Event(pygame.MOUSEBUTTONDOWN, {"pos": pos, "button": 1}))
            if hold:
                hold()
            if end is not None:
                b._handle_event(pygame.event.Event(pygame.MOUSEMOTION, {"pos": end, "rel": (0, 0), "buttons": (1, 0, 0)}))
            b._handle_event(pygame.event.Event(pygame.MOUSEBUTTONUP, {"pos": end or pos, "button": 1}))
            return
        b._evdev_touch_queue.put(("down", pos))
        b._drain_evdev_touch_queue()
        if hold:
            hold()
        if end is not None:
            b._evdev_touch_queue.put(("motion", end))
            b._drain_evdev_touch_queue()
        b._evdev_touch_queue.put(("up", end or pos))
        b._drain_evdev_touch_queue()


class SwitchOff(_RackCase):
    SWITCH = None

    def test_unset_is_release_1_the_patch_screen_with_no_rack_button(self):
        b = self.make()
        self.assertFalse(rack_home.rack_home_enabled())
        self.assertEqual(b.home_view, "patch")
        self.assertTrue(b._patch_view_up())
        self.assertEqual(b.rack_back_btn.w, 0)
        before = b.status_title_x
        self.assertEqual(before, b.status_rect.x + 12, "the bar keeps its old left edge")

    def test_a_tap_where_the_rack_button_would_be_does_nothing(self):
        b = self.make()
        with mock.patch.object(b, "_show_rack_view") as show:
            b._handle_browser_tap((b.status_rect.x + 20, b.status_rect.y + 20))
        show.assert_not_called()
        self.assertEqual(b.home_view, "patch")

    def test_zero_and_garbage_are_off_and_the_usual_spellings_are_on(self):
        for value, expect in (("0", False), ("", False), ("no", False), ("1", True), ("true", True), ("ON", True)):
            with mock.patch.dict(os.environ, {rack_home.RACK_HOME_ENV: value}):
                self.assertEqual(rack_home.rack_home_enabled(), expect, value)


class SwitchOn(_RackCase):
    def test_on_the_unit_starts_on_the_rack(self):
        b = self.make()
        self.assertTrue(rack_home.rack_home_enabled())
        self.assertEqual(b.home_view, "rack")
        self.assertFalse(b._patch_view_up())
        self.assertTrue(b._rack_view_up())

    def test_the_rack_has_no_slot_tabs_and_no_rack_button(self):
        b = self.make()
        self.assertEqual(b.engine_slot_rects, {})
        self.assertEqual(b.rack_back_btn.w, 0)

    def test_the_rack_button_is_on_the_patch_screen_only_and_sets_the_view(self):
        b = self.make()
        b._show_patch_view()
        self.assertTrue(b._patch_view_up())
        self.assertEqual(b.rack_back_btn.w, rack_home.RACK_BACK_W)
        self.assertGreaterEqual(b.rack_back_btn.h, 40)
        self.assertLessEqual(b.rack_back_btn.right, b.status_title_x)
        b._handle_browser_tap(center(b.rack_back_btn))
        self.assertEqual(b.home_view, "rack")
        self.assertEqual(b.rack_back_btn.w, 0)

    def test_the_rack_button_closes_the_filter_pane_on_the_way_out(self):
        b = self.make()
        b._show_patch_view()
        if not b._browse_carousel_active():
            self.skipTest("no carousel on this layout")
        b._open_browse_filter()
        self.assertEqual(b._browse_carousel.stop, "filter")
        b._show_rack_view()
        b._show_patch_view()
        self.assertEqual(b._browse_carousel.stop, "home")

    def test_the_top_bar_still_works_on_the_rack(self):
        b = self.make()
        b._handle_browser_tap(center(b.system_settings_btn))
        self.assertEqual(b.screen_state, Screen.SETTINGS)

    def test_settings_closes_to_the_view_that_opened_it(self):
        for view in ("rack", "patch"):
            b = self.make()
            b.home_view = view
            b._layout()
            b._open_settings_panel()
            b._close_settings_panel()
            self.assertEqual((b.screen_state, b.home_view), (Screen.BROWSER, view))

    def test_the_routing_sheet_returns_to_the_view_that_opened_it(self):
        for view in ("rack", "patch"):
            b = self.make()
            b.home_view = view
            b._layout()
            b._open_midi_routing_modal(from_browser=True)
            b._draw_midi_routing_modal()
            done = center(b._midi_routing_done_rect)
            b._handle_midi_routing_modal_pointer_down(done)
            b._handle_midi_routing_modal_pointer_up(done)
            self.assertEqual((b.screen_state, b.home_view), (Screen.BROWSER, view))

    def test_the_rack_draws_its_bar_and_no_navigator(self):
        b = self.make()
        with mock.patch.object(b, "_draw_left_nav_expanded") as nav, mock.patch.object(
            b, "_draw_main_detail"
        ) as detail:
            b._draw_browser()
        nav.assert_not_called()
        detail.assert_not_called()
        b._show_patch_view()
        with mock.patch.object(b, "_draw_left_nav_expanded") as nav, mock.patch.object(
            b, "_draw_main_detail"
        ) as detail:
            b._draw_browser()
        nav.assert_called()
        detail.assert_called()


class PatchControlsAreDeadOnTheRack(_RackCase):
    """What the Patch screen's own controls do must not happen from the Rack,
    where none of them is drawn."""

    PATHS = ("pygame", "evdev")

    def row_pos(self, b):
        return center(b.nav_list.rect.__class__(b.nav_list.rect.x, b.nav_list.rect.y + 4, b.nav_list.rect.w, 40))

    def test_a_tap_where_a_nav_row_is_selects_nothing(self):
        for path in self.PATHS:
            b = self.make()
            with self.subTest(path=path), mock.patch.object(b, "_select_nav_index") as select:
                self.tap(path, b, self.row_pos(b))
                select.assert_not_called()

    def test_the_same_tap_selects_on_the_patch_screen(self):
        """The control: the tap lands on a live row when the Patch screen is up."""
        for path in self.PATHS:
            b = self.make()
            b._show_patch_view()
            with self.subTest(path=path), mock.patch.object(b, "_select_nav_index") as select:
                self.tap(path, b, self.row_pos(b))
                select.assert_called()

    def test_a_hold_where_a_nav_row_is_opens_no_menu(self):
        target = ContextTarget(kind="patch", patch={"name": "x", "path": "/p/x.fxp"})
        for path in self.PATHS:
            b = self.make()
            with self.subTest(path=path), mock.patch.object(
                b, "_context_target_for_nav_index", return_value=target
            ), mock.patch.object(b, "_open_context_menu") as menu:
                pos = self.row_pos(b)

                def hold():
                    with mock.patch("patch_browser.touch_browser_context.time.time", return_value=1e12):
                        b._tick_long_press()

                self.tap(path, b, pos, hold=hold)
                menu.assert_not_called()
                self.assertIsNone(b._long_press_pending)

    def test_the_same_hold_opens_the_menu_on_the_patch_screen(self):
        target = ContextTarget(kind="patch", patch={"name": "x", "path": "/p/x.fxp"})
        for path in self.PATHS:
            b = self.make()
            b._show_patch_view()
            with self.subTest(path=path), mock.patch.object(
                b, "_context_target_for_nav_index", return_value=target
            ), mock.patch.object(b, "_open_context_menu") as menu:
                pos = self.row_pos(b)

                def hold():
                    with mock.patch("patch_browser.touch_browser_context.time.time", return_value=1e12):
                        b._tick_long_press()

                self.tap(path, b, pos, hold=hold)
                menu.assert_called()

    def test_a_drag_in_the_fader_panes_area_writes_nothing(self):
        for path in self.PATHS:
            b = self.make()
            col = b.mixer_channels[0].column_rect
            start = (col.x + col.w // 2, col.y + col.h // 2)
            end = (start[0], col.y + 4)
            with self.subTest(path=path), mock.patch.object(b, "_set_mixer_value") as write, mock.patch.object(
                b, "_persist_mixer_drag"
            ):
                self.tap(path, b, start, end=end)
                write.assert_not_called()
                self.assertIsNone(b._dragging_mixer_id)

    def test_the_same_drag_writes_on_the_patch_screen(self):
        for path in self.PATHS:
            b = self.make()
            b._show_patch_view()
            col = b.mixer_channels[0].column_rect
            start = (col.x + col.w // 2, col.y + col.h // 2)
            end = (start[0], col.y + 4)
            with self.subTest(path=path), mock.patch.object(b, "_set_mixer_value") as write, mock.patch.object(
                b, "_persist_mixer_drag"
            ):
                self.tap(path, b, start, end=end)
                write.assert_called()

    def test_buttons_of_the_patch_screen_do_nothing_from_the_rack(self):
        b = self.make()
        b.detail_patch = {"name": "P", "category": "K", "path": "/p/P.fxp"}
        b._layout()
        for name in ("favorites_btn", "normalize_btn", "nav_collapse_btn", "nav_all_btn", "nav_back_btn"):
            rect = getattr(b, name)
            if rect.w <= 0:
                continue
            with self.subTest(button=name), mock.patch.object(b, "_toggle_favorites") as fav, mock.patch.object(
                b, "_toggle_normalization"
            ) as norm, mock.patch.object(b, "_toggle_nav_collapsed") as col, mock.patch.object(
                b, "_enter_all_patches"
            ) as allp, mock.patch.object(b, "_go_up_to_folders") as up:
                b._handle_browser_tap(center(rect))
                for spy in (fav, norm, col, allp, up):
                    spy.assert_not_called()

    def test_the_nav_list_is_not_ticked_or_kept_awake_from_the_rack(self):
        b = self.make()
        self.assertFalse(b._patch_view_up())
        with mock.patch.object(b.nav_list, "tick", return_value=True) as tick:
            # the frame loop's own condition
            if b._patch_view_up() and not b.left_nav_collapsed:
                b.nav_list.tick(0.016)
        tick.assert_not_called()


class EachGuardedSite(_RackCase):
    """The sites that drive the navigator, called directly: the dispatch above
    them already keeps the Rack out, and each of these still refuses on its own."""

    def both(self, check):
        """`check(browser)` returns what the site did; True on the Patch screen, False on the Rack."""
        rack = self.make()
        patch = self.make()
        patch._show_patch_view()
        return check(rack), check(patch)

    def test_the_context_menu_press_starts_only_on_the_patch_screen(self):
        target = ContextTarget(kind="patch", patch={"name": "x", "path": "/p/x.fxp"})

        def check(b):
            with mock.patch.object(b, "_context_target_for_nav_index", return_value=target):
                return b._context_nav_pointer_down(center(b.nav_list.rect.__class__(
                    b.nav_list.rect.x, b.nav_list.rect.y + 4, b.nav_list.rect.w, 40)))

        self.assertEqual(self.both(check), (False, True))

    def test_a_pending_row_press_does_not_fire_on_the_rack(self):
        target = ContextTarget(kind="patch", patch={"name": "x", "path": "/p/x.fxp"})

        def check(b):
            b._long_press_pending = {"started": 0.0, "origin": (5, 5), "target": target, "index": 0}
            with mock.patch.object(b, "_open_context_menu") as menu:
                b._tick_long_press()
            return menu.called

        self.assertEqual(self.both(check), (False, True))

    def test_a_held_tab_does_not_open_its_menu_on_the_rack(self):
        def check(b):
            b._engine_slot_press = {
                "engine": "surge", "started": 0.0, "origin": (5, 5), "fired": False, "released": False,
            }
            with mock.patch.dict(b.providers, {"surge": mock.Mock()}), mock.patch.object(
                b, "_open_context_menu"
            ) as menu:
                b._tick_engine_slot_press()
            return menu.called

        self.assertEqual(self.both(check), (False, True))

    def test_a_finger_on_a_tab_rect_starts_no_tab_press_on_the_rack(self):
        from patch_browser.geometry import Rect

        import pygame

        def check(b):
            b.engine_slot_rects = {"surge": Rect(20, 20, 100, 36)}
            b._engine_slot_press = None
            b._handle_event(pygame.event.Event(pygame.MOUSEBUTTONDOWN, {"pos": (30, 30), "button": 1}))
            return b._engine_slot_press is not None

        self.assertEqual(self.both(check), (False, True))

    def test_a_tap_on_the_rack_leaves_no_row_pending_for_the_patch_screen(self):
        b = self.make()
        pos = center(b.nav_list.rect.__class__(b.nav_list.rect.x, b.nav_list.rect.y + 4, b.nav_list.rect.w, 40))
        self.tap("pygame", b, pos)
        self.assertIsNone(b.nav_list._pending_tap_index)
        b._show_patch_view()
        with mock.patch.object(b, "_select_nav_index") as select:
            self.tap("pygame", b, (b.width - 5, b.height - 5))
        select.assert_not_called()

    def test_a_release_takes_no_pending_row_and_asks_no_rail_on_the_rack(self):
        import pygame

        def check(b):
            b.nav_list._pending_tap_index = 1
            with mock.patch.object(b, "_select_nav_index") as select, mock.patch.object(
                b, "_handle_az_rail_touch", return_value=False
            ) as rail, mock.patch.object(b, "_handle_jump_strip_touch", return_value=False) as strip:
                b._handle_event(pygame.event.Event(pygame.MOUSEBUTTONUP, {"pos": (b.width - 5, b.height - 5), "button": 1}))
            return (select.called, rail.called, strip.called)

        self.assertEqual(self.both(check), ((False, False, False), (True, True, True)))

    def test_the_evdev_list_release_selects_nothing_on_the_rack(self):
        def check(b):
            b._touch_list_capture = True
            with mock.patch.object(b.nav_list, "pointer_up", return_value=1), mock.patch.object(
                b, "_select_nav_index"
            ) as select:
                b._handle_evdev_browser_touch("up", (20, 120))
            return select.called

        self.assertEqual(self.both(check), (False, True))

    def test_the_evdev_looper_list_tap_is_not_tried_on_the_rack(self):
        def check(b):
            b._touch_browse_capture = True
            with mock.patch.object(b, "_handle_browse_pointer_up"), mock.patch.object(
                b, "_try_looper_list_tap_at", return_value=False
            ) as tap:
                b._handle_evdev_browser_touch("up", (20, 120))
            return tap.called

        self.assertEqual(self.both(check), (False, True))

    def test_the_frame_ticks_the_navigator_only_on_the_patch_screen(self):
        def check(b):
            with mock.patch.object(b.nav_list, "tick", return_value=False) as tick, mock.patch.object(
                b, "_tick_long_press"
            ) as press:
                b._tick_nav_frame(0.016)
            return tick.called and press.called

        self.assertEqual(self.both(check), (False, True))

    def test_a_scan_result_is_never_held_back_on_the_rack(self):
        def check(b):
            b._touch_list_capture = False
            b._az_rail_capture = True
            return b._nav_gesture_in_progress()

        self.assertEqual(self.both(check), (False, True))


if __name__ == "__main__":
    unittest.main()
