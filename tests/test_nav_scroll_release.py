"""A swipe that starts in the navigator list never presses a header button on
release: a button acts only if the press also began on it."""

from __future__ import annotations

import unittest
from unittest import mock

from tests.fake_pygame import install_fake_pygame

install_fake_pygame()

from tests.test_rack_home import _RackCase, center  # noqa: E402

HEADER_BUTTONS = ("nav_back_btn", "nav_current_btn", "nav_all_btn", "nav_collapse_btn")


class _NavSwipe(_RackCase):
    SWITCH = "0"  # the Patch screen is home

    def browser(self):
        b = self.make()
        b.nav_list.set_items([f"Row {i}" for i in range(40)])
        b._layout()
        return b

    def swipe(self, path, b, start, end, steps=4):
        """Press, drag in steps, release at `end`."""
        import pygame

        pts = [
            (start[0] + (end[0] - start[0]) * i // steps, start[1] + (end[1] - start[1]) * i // steps)
            for i in range(1, steps + 1)
        ]
        if path == "pygame":
            b._handle_event(pygame.event.Event(pygame.MOUSEBUTTONDOWN, {"pos": start, "button": 1}))
            for p in pts:
                b._handle_event(pygame.event.Event(pygame.MOUSEMOTION, {"pos": p, "rel": (0, 0), "buttons": (1, 0, 0)}))
            b._handle_event(pygame.event.Event(pygame.MOUSEBUTTONUP, {"pos": end, "button": 1}))
            return
        b._evdev_touch_queue.put(("down", start))
        b._drain_evdev_touch_queue()
        for p in pts:
            b._evdev_touch_queue.put(("motion", p))
            b._drain_evdev_touch_queue()
        b._evdev_touch_queue.put(("up", end))
        b._drain_evdev_touch_queue()

    def targets(self, b):
        out = []
        for name in HEADER_BUTTONS + ("browse_filter_open_btn", "browse_looper_open_btn"):
            r = getattr(b, name, None)
            if r is not None and r.w > 0 and not b.nav_list.rect.contains(*center(r)):
                out.append((name, center(r)))
        return out

    def run_swipe_into_each_button(self, path, mid_pause=False):
        b = self.browser()
        self.assertTrue(b._patch_view_up())
        targets = self.targets(b)
        self.assertGreaterEqual(len(targets), 3, targets)
        r = b.nav_list.rect
        start = (r.x + r.w // 2, r.y + 30)
        for name, end in targets:
            with self.subTest(path=path, button=name):
                b = self.browser()
                with mock.patch.object(b, "_handle_browser_tap") as tap, mock.patch.object(
                    b, "_select_nav_index"
                ) as sel:
                    self.swipe(path, b, start, end)
                tap.assert_not_called()
                sel.assert_not_called()

    def test_swipe_from_the_list_up_into_a_header_button_presses_nothing_pygame(self):
        self.run_swipe_into_each_button("pygame")

    def test_swipe_from_the_list_up_into_a_header_button_presses_nothing_evdev(self):
        self.run_swipe_into_each_button("evdev")

    def test_a_press_on_a_header_button_still_taps_it(self):
        for path in ("pygame", "evdev"):
            for name, pos in self.targets(self.browser()):
                with self.subTest(path=path, button=name):
                    b = self.browser()
                    with mock.patch.object(b, "_handle_browser_tap") as tap:
                        self.tap(path, b, pos)
                    tap.assert_called_once_with(pos)

    def test_a_press_on_a_row_still_selects_it(self):
        for path in ("pygame", "evdev"):
            with self.subTest(path=path):
                b = self.browser()
                r = b.nav_list.rect
                with mock.patch.object(b, "_select_nav_index") as sel:
                    self.tap(path, b, (r.x + r.w // 2, r.y + 20))
                sel.assert_called_once()

    def test_a_swipe_that_began_during_momentum_presses_nothing(self):
        for path in ("pygame", "evdev"):
            name, end = self.targets(self.browser())[0]
            with self.subTest(path=path, button=name):
                b = self.browser()
                r = b.nav_list.rect
                b.nav_list._momentum_active = True
                b.nav_list._velocity = 900.0
                with mock.patch.object(b, "_handle_browser_tap") as tap:
                    self.swipe(path, b, (r.x + r.w // 2, r.y + 30), end)
                tap.assert_not_called()


class RackSwipe(_RackCase):
    SWITCH = "1"

    def test_a_drag_from_the_rack_body_onto_the_top_bar_presses_nothing(self):
        for path in ("pygame", "evdev"):
            with self.subTest(path=path):
                b = self.make()
                self.assertTrue(b._rack_view_up())
                bar = b.scenes_btn_rect
                self.assertGreater(bar.w, 0)
                for start in ((400, 120), (700, 200)):
                    with mock.patch.object(b, "_open_scenes_screen") as scenes:
                        _NavSwipe.swipe(self, path, b, start, center(bar))
                    scenes.assert_not_called()


if __name__ == "__main__":
    unittest.main()
