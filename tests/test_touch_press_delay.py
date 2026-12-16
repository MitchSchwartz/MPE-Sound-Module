"""A press inside a scrollable area is drawn pressed only after PRESS_DELAY_S.

Mitch, 2026-12-16: whenever he scrolled, the card under his finger did the press
animation for half a second before the scroll took over. The platform pattern
(Android prepressed / TAP_TIMEOUT, iOS delaysContentTouches) shows the highlight
only after a short delay with no scroll, and flashes a tap lifted sooner. These
tests drive the real pointer handlers; the clock is injected, not slept.
"""

from __future__ import annotations

import unittest
from unittest import mock

from tests.fake_pygame import install_fake_pygame

install_fake_pygame()

import pygame  # noqa: E402

from patch_browser.rack_home import VIEW_PATCH  # noqa: E402
from patch_browser.touch_ui_enums import Screen  # noqa: E402
from patch_browser.touch_press import TouchPressState  # noqa: E402
from patch_browser.touch_ui_constants import PRESS_DELAY_S, PRESS_RELEASE_FLASH_S  # noqa: E402
from tests.test_fx_touch_ui import _BrowserCase  # noqa: E402


class _Clock:
    def __init__(self) -> None:
        self.t = 100.0

    def __call__(self) -> float:
        return self.t


def _ev(kind, pos):
    # The pygame the browser module itself holds: a suite run can leave an earlier
    # module's fake bound there while `pygame` here is a later one.
    import patch_browser.touch_browser_input as tbi

    pygame = tbi.pygame
    if kind == "down":
        return pygame.event.Event(pygame.MOUSEBUTTONDOWN, {"pos": pos, "button": 1})
    if kind == "up":
        return pygame.event.Event(pygame.MOUSEBUTTONUP, {"pos": pos, "button": 1})
    return pygame.event.Event(pygame.MOUSEMOTION, {"pos": pos, "rel": (0, 0), "buttons": (1, 0, 0)})


class TouchPressStateDelayTests(unittest.TestCase):
    def test_delayed_press_shows_only_after_the_delay(self):
        clock = _Clock()
        s = TouchPressState(clock)
        s.set("a", delayed=True)
        self.assertFalse(s.is_pressed("a"))
        clock.t += PRESS_DELAY_S + 0.01
        self.assertTrue(s.is_pressed("a"))

    def test_immediate_press_is_unchanged(self):
        s = TouchPressState(_Clock())
        s.set("a")
        self.assertTrue(s.is_pressed("a"))

    def test_cancel_before_delay_never_shows_or_flashes(self):
        clock = _Clock()
        s = TouchPressState(clock)
        s.set("a", delayed=True)
        s.cancel()
        s.release()
        clock.t += 1.0
        self.assertFalse(s.is_pressed("a"))


class PressDelayInScrollAreasTests(_BrowserCase):
    def setUp(self):
        super().setUp()
        self.clock = _Clock()
        self.b = self._make_browser(fx_enabled=False)
        self.b._touch_press.clock = self.clock
        self.b.nav_list._press.clock = self.clock
        self.b._open_settings_panel()
        self.b._settings_slide = 1.0
        self.b._layout_settings_content()
        self.b._sync_settings_scroll_viewport()
        rect = self.b.settings_software_drill_rect
        self.b._settings_content_scroll._scroll_pixels = max(0.0, float(rect.y - 60))
        self.card = self.b._panel_local_to_screen(rect, scrolled=True)
        self.card_pos = (self.card.x + self.card.w // 2, self.card.y + self.card.h // 2)
        self.assertEqual(self.b._settings_hit_at(self.card_pos), "software_drill")
        self.assertGreater(self.b._settings_content_scroll._max_scroll_pixels(), 0)
        self.pid = "settings:software_drill"

    def at(self, seconds, kind, pos):
        self.clock.t = 100.0 + seconds
        self.b._handle_event(_ev(kind, pos))

    def pressed(self, seconds):
        self.clock.t = 100.0 + seconds
        return self.b._pressed(self.pid)

    def test_card_in_the_settings_list_is_pressed_only_after_the_delay(self):
        self.at(0.0, "down", self.card_pos)
        self.assertFalse(self.pressed(0.05))
        self.assertTrue(self.pressed(0.11))

    def test_a_drag_before_the_delay_never_draws_pressed(self):
        self.at(0.0, "down", self.card_pos)
        self.assertFalse(self.pressed(0.03))  # the old code drew it pressed from the first frame
        moved = (self.card_pos[0], self.card_pos[1] - 12)
        self.at(0.05, "move", moved)
        for t in (0.05, 0.11, 0.3, 0.6):
            self.assertFalse(self.pressed(t), t)
        self.at(0.7, "up", moved)
        self.assertFalse(self.pressed(0.71))

    def test_a_quick_tap_fires_and_flashes_then_ends(self):
        self.at(0.0, "down", self.card_pos)
        self.at(0.04, "up", self.card_pos)
        self.assertEqual(self.b._settings_view, "software")  # the action fired
        self.assertTrue(self.pressed(0.045))
        self.assertTrue(self.pressed(0.04 + PRESS_RELEASE_FLASH_S - 0.005))
        self.assertFalse(self.pressed(0.04 + 0.07))

    def test_a_frame_is_requested_while_the_highlight_is_due(self):
        self.at(0.0, "down", self.card_pos)
        self.assertTrue(self.b._press_feedback_pending())
        self.clock.t = 100.2
        self.assertFalse(self.b._press_feedback_pending())  # shown; nothing is due

    def test_a_button_outside_the_scroll_area_is_pressed_at_once(self):
        close = self.b._panel_local_to_screen(self.b._close_settings_btn)
        pos = (close.x + close.w // 2, close.y + close.h // 2)
        self.at(0.0, "down", pos)
        self.clock.t = 100.0
        self.assertTrue(self.b._pressed("settings:close"))

    def test_a_modal_button_is_pressed_at_once(self):
        self.b._modal_press_hit((5, 5), "cancel")
        self.assertTrue(self.b._pressed("cancel"))


class PressDelayInNavListTests(_BrowserCase):
    def setUp(self):
        super().setUp()
        # A whole-suite run can leave a Mock bound as scroll_widgets' pygame (a test
        # module that imports it before any fake is installed); the list's
        # handle_event compares event types against it.
        import patch_browser.scroll_widgets as sw
        import patch_browser.touch_browser_input as tbi
        patcher = mock.patch.object(sw, "pygame", tbi.pygame)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.clock = _Clock()
        self.b = self._make_browser(fx_enabled=False)
        self.b.nav_list._press.clock = self.clock
        self.b.screen_state = Screen.BROWSER
        self.b.home_view = VIEW_PATCH
        self.b._layout()
        self.b.nav_list.set_items([f"Patch {i}" for i in range(60)])
        nav = self.b.nav_list
        self.assertTrue(self.b._patch_view_up())
        self.assertFalse(self.b.left_nav_collapsed)
        self.assertGreater(nav._max_scroll_pixels(), 0, f"nav rect {nav.rect}")
        pos = (nav.rect.x + 20, nav.rect.y + nav.row_height // 2)
        self.assertEqual(nav.item_at(*pos), 0, f"nav rect {nav.rect} pos {pos}")

    def at(self, seconds, kind, pos):
        self.clock.t = 100.0 + seconds
        self.b._handle_event(_ev(kind, pos))

    def _row_pos(self):
        nav = self.b.nav_list
        return (nav.rect.x + 20, nav.rect.y + nav.row_height // 2)

    def test_nav_list_row_is_pressed_only_after_the_delay(self):
        nav = self.b.nav_list
        self.at(0.0, "down", self._row_pos())
        self.clock.t = 100.05
        self.assertIsNone(nav.pressed_index)
        self.clock.t = 100.11
        self.assertEqual(nav.pressed_index, 0)

    def test_nav_list_drag_before_delay_never_shows(self):
        nav = self.b.nav_list
        pos = self._row_pos()
        self.at(0.0, "down", pos)
        self.at(0.05, "move", (pos[0], pos[1] + 30))
        for t in (0.05, 0.11, 0.4):
            self.clock.t = 100.0 + t
            self.assertIsNone(nav.pressed_index, t)

    def test_nav_list_quick_tap_flashes_then_ends(self):
        nav = self.b.nav_list
        pos = self._row_pos()
        self.at(0.0, "down", pos)
        self.at(0.04, "up", pos)
        self.clock.t = 100.05
        self.assertEqual(nav.pressed_index, 0)
        self.clock.t = 100.04 + 0.07
        self.assertIsNone(nav.pressed_index)


if __name__ == "__main__":
    unittest.main()
