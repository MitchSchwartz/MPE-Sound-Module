"""The OUT meter as the master Vol's chip, and its popover (Rack home switch on)."""

from __future__ import annotations

import os
import unittest
from unittest import mock

from tests.fake_pygame import install_fake_pygame

install_fake_pygame()

from patch_browser import rack_home  # noqa: E402
from patch_browser.mixer_controls import VolumeControl  # noqa: E402
from patch_browser.touch_ui_enums import Screen  # noqa: E402
from tests.test_rack_home import _RackCase, center  # noqa: E402


class _ChipCase(_RackCase):
    PATHS = ("pygame", "evdev")

    def make(self, fx_enabled=True):
        b = super().make(fx_enabled=fx_enabled)
        b.volume_level = 0.5
        patchers = [
            mock.patch.object(b, "_save_volume_level"),
            mock.patch.object(b, "_send_looper_volume"),
        ]
        for p in patchers:
            p.start()
            self.addCleanup(p.stop)
        return b

    def popover_drag(self, path, b, frac_from, frac_to):
        t = b.vol_channel.track_rect
        x = b.vol_channel.column_rect.centerx
        self.tap(path, b, (x, t.bottom - int(t.h * frac_from)), end=(x, t.bottom - int(t.h * frac_to)))


class ChipGeometry(_ChipCase):
    def test_the_chip_is_in_the_bar_at_least_40_tall_on_both_views(self):
        for view in ("rack", "patch"):
            b = self.make()
            b.home_view = view
            b._layout()
            c, bar = b.vol_chip_rect, b.status_rect
            with self.subTest(view=view):
                self.assertGreaterEqual(c.h, 40)
                self.assertTrue(bar.x <= c.x and c.right <= bar.right and bar.y <= c.y and c.bottom <= bar.bottom)

    def test_the_chip_clears_the_scenes_button_the_looper_hud_the_badge_and_cpu(self):
        for view in ("rack", "patch"):
            b = self.make()
            b.home_view = view
            b._layout()
            c = b.vol_chip_rect
            with self.subTest(view=view):
                for other in (b.scenes_btn_rect, b.looper_hud_rect, b.audio_profile_badge_rect, b.cpu_meter_rect, b.system_settings_btn):
                    if other.w > 0:
                        self.assertTrue(other.right <= c.x or c.right <= other.x, other)
                if view == "patch":
                    for r in b.engine_slot_rects.values():
                        self.assertLessEqual(r.right, c.x)

    def test_the_meter_bar_sits_inside_the_chip(self):
        b = self.make()
        bar, chip = b.peak_meter_rect, b.vol_chip_rect
        self.assertGreater(bar.w, 0)
        self.assertTrue(chip.x <= bar.x and bar.right <= chip.right and chip.y <= bar.y and bar.bottom <= chip.bottom)

    def test_hiding_the_meter_keeps_the_chip_so_vol_stays_reachable(self):
        b = self.make()
        with_bar = b.vol_chip_rect.w
        b.show_peak_meter = False
        b._layout()
        self.assertGreater(b.vol_chip_rect.w, 0)
        self.assertLess(b.vol_chip_rect.w, with_bar)
        self.assertEqual(b.peak_meter_rect.w, 0)

    def test_the_value_is_the_vol_faders_own_label(self):
        import pygame

        b = self.make()
        texts = []
        real = b.font_sm.render

        def record(text, aa, color, *a, **k):
            texts.append(text)
            return real(text, aa, color, *a, **k)

        for level in (0.5, 1.0, 0.0):
            b.volume_level = level
            texts.clear()
            with mock.patch.object(b.font_sm, "render", side_effect=record):
                b._draw_vol_chip()
            self.assertIn(VolumeControl().format_for(b, level), texts)

    def test_the_icon_is_shapes_a_polygon_and_two_arcs(self):
        import pygame

        b = self.make()
        pygame.draw.polygon.reset_mock()
        pygame.draw.arc.reset_mock()
        b._draw_vol_chip()
        self.assertEqual(pygame.draw.polygon.call_count, 1)
        self.assertEqual(pygame.draw.arc.call_count, 2)

    def test_the_popover_hangs_under_the_chip_inside_the_screen(self):
        b = self.make()
        b._open_vol_popover()
        p, c = b.vol_popover_rect, b.vol_chip_rect
        self.assertGreaterEqual(p.y, b.status_rect.bottom)
        self.assertTrue(0 <= p.x and p.right <= b.width and p.bottom <= b.height)
        self.assertLessEqual(abs(p.right - c.right), 1)
        col = b.vol_channel.column_rect
        self.assertTrue(p.x <= col.x and col.right <= p.right and p.y <= col.y and col.bottom <= p.bottom)
        self.assertGreaterEqual(b.vol_channel.track_rect.h, 150)


class ChipTouch(_ChipCase):
    def test_a_tap_opens_and_the_chip_again_closes(self):
        for path in self.PATHS:
            for view in ("rack", "patch"):
                b = self.make()
                b.home_view = view
                b._layout()
                with self.subTest(path=path, view=view):
                    self.tap(path, b, center(b.vol_chip_rect))
                    self.assertTrue(b._vol_popover_up())
                    self.tap(path, b, center(b.vol_chip_rect))
                    self.assertFalse(b._vol_popover_up())

    def test_a_drag_in_the_popover_changes_the_volume_through_volume_control(self):
        for path in self.PATHS:
            for view in ("rack", "patch"):
                b = self.make()
                b.home_view = view
                b._layout()
                self.tap(path, b, center(b.vol_chip_rect))
                with self.subTest(path=path, view=view), mock.patch.object(
                    VolumeControl, "write", autospec=True, side_effect=VolumeControl.write
                ) as write:
                    self.popover_drag(path, b, 0.5, 0.9)
                    self.assertTrue(write.called)
                    self.assertGreater(b.volume_level, 0.8)
                    self.popover_drag(path, b, 0.9, 0.1)
                    self.assertLess(b.volume_level, 0.2)
                    self.assertTrue(b._vol_popover_up(), "a drag leaves it open")

    def test_the_masters_semantics_are_unchanged_the_drag_runs_apply_volume(self):
        b = self.make()
        self.tap("pygame", b, center(b.vol_chip_rect))
        with mock.patch.object(b, "_apply_volume", wraps=b._apply_volume) as apply:
            self.popover_drag("pygame", b, 0.5, 0.75)
        self.assertTrue(apply.called)
        b._send_looper_volume.assert_called()

    def test_an_outside_tap_closes_without_changing_the_volume(self):
        for path in self.PATHS:
            b = self.make()
            self.tap(path, b, center(b.vol_chip_rect))
            with self.subTest(path=path), mock.patch.object(b, "_apply_volume") as apply:
                self.tap(path, b, (30, 400))
                apply.assert_not_called()
                self.assertEqual(b.volume_level, 0.5)
                self.assertFalse(b._vol_popover_up())

    def test_an_outside_tap_does_not_also_press_what_is_under_it(self):
        for path in self.PATHS:
            b = self.make()
            b.screen_state = Screen.BROWSER
            card = b.rack_expanded_card or next(iter(b.rack_cards.values()))  # the lone slot is the open card
            self.tap(path, b, center(b.vol_chip_rect))
            self.tap(path, b, center(card.patch_rect))  # would open that slot's Patch screen
            with self.subTest(path=path):
                self.assertEqual(b.home_view, "rack")
                self.assertFalse(b._vol_popover_up())

    def test_a_press_outside_never_starts_a_rack_fader_drag(self):
        b = self.make()
        self.tap("pygame", b, center(b.vol_chip_rect))
        with mock.patch.object(b, "_set_mixer_value") as write:
            self.tap("pygame", b, (200, 300), end=(200, 220))
        write.assert_not_called()

    def test_a_tap_inside_the_popover_does_nothing(self):
        b = self.make()
        self.tap("pygame", b, center(b.vol_chip_rect))
        r = b.vol_popover_rect
        with mock.patch.object(b, "_apply_volume") as apply:
            self.tap("pygame", b, (r.x + 2, r.bottom - 2))
        apply.assert_not_called()
        self.assertTrue(b._vol_popover_up())

    def test_a_finger_down_inside_the_popover_reaches_nothing_under_it(self):
        """The popover owns the finger-down: one inside it, off its own fader,
        neither starts a drag on a Rack fader under it nor presses a card's name
        block (a held press there would open the slot's menu)."""
        for path in self.PATHS:
            b = self.make()
            self.tap(path, b, center(b.vol_chip_rect))
            pop, vol = b.vol_popover_rect, b.vol_channel.press_rect
            spots = []
            live = [*b.rack_channels, *(b.mixer_channels if b.rack_expanded_card else [])]
            for c in live:
                r = c.press_rect
                for x in range(max(pop.x, r.x), min(pop.right, r.right)):
                    for y in (max(pop.y, r.y) + 4, min(pop.bottom, r.bottom) - 4):
                        if pop.contains(x, y) and r.contains(x, y) and not vol.contains(x, y):
                            spots.append((x, y))
            headings = [c.name_rect for c in b.rack_cards.values()] + ([b.rack_expanded_card.name_rect] if b.rack_expanded_card else [])
            for r in headings:
                for x in range(max(pop.x, r.x), min(pop.right, r.right)):
                    y = max(pop.y, r.y) + 2
                    if pop.contains(x, y) and r.contains(x, y) and not vol.contains(x, y):
                        spots.append((x, y))
            self.assertTrue(spots, "the fixture puts a Rack control under the popover")
            for pos in spots[:: max(1, len(spots) // 6)]:
                with self.subTest(path=path, pos=pos):
                    self.finger(path, b, "down", pos)
                    self.assertIn(b._dragging_mixer_id, (None, b.vol_channel.key), "a Rack fader took the finger")
                    self.assertIsNone(b._engine_slot_press, "a card's name block took the finger")
                    self.finger(path, b, "up", pos)
                    self.assertTrue(b._vol_popover_up())

    @staticmethod
    def finger(path, b, kind, pos):
        import pygame

        if path == "pygame":
            event = pygame.MOUSEBUTTONDOWN if kind == "down" else pygame.MOUSEBUTTONUP
            b._handle_event(pygame.event.Event(event, {"pos": pos, "button": 1}))
        else:
            b._evdev_touch_queue.put((kind, pos))
            b._drain_evdev_touch_queue()

    def test_a_double_tap_on_the_fader_resets_volume_as_on_the_patch_screen(self):
        b = self.make()
        self.tap("pygame", b, center(b.vol_chip_rect))
        pos = center(b.vol_channel.track_rect)
        with mock.patch.object(b, "_toast"):
            self.tap("pygame", b, pos)
            self.tap("pygame", b, pos)
        self.assertEqual(b.volume_level, VolumeControl().default(b))

    def test_leaving_the_home_screen_closes_it(self):
        b = self.make()
        self.tap("pygame", b, center(b.vol_chip_rect))
        b.screen_state = Screen.SETTINGS
        self.assertFalse(b._vol_popover_up())
        b.screen_state = Screen.BROWSER
        self.assertFalse(b._vol_popover_up())

    def test_the_popover_draws_on_both_views_and_the_patch_screen_has_level_not_vol(self):
        b = self.make()
        b._open_vol_popover()
        b._draw_browser()
        b._show_patch_view()
        b._open_vol_popover()
        b._draw_status_bar()  # (the fake pygame cannot draw the whole Patch screen)
        b._draw_vol_popover()
        ids = [c.channel_id for c in b.mixer_channels]
        self.assertNotIn("volume", ids, "the master is the chip's on every screen")
        self.assertEqual(ids[0], "level", "the slot's Level where Vol was")
        # The chip's fader still finds the master, whichever slot is up.
        self.assertIsInstance(b._channel_control(b.vol_channel), VolumeControl)


class SwitchOff(_RackCase):
    SWITCH = "0"

    def test_no_chip_and_the_old_out_meter_is_unchanged(self):
        b = self.make()
        self.assertEqual(b.vol_chip_rect.w, 0)
        self.assertGreater(b.peak_meter_rect.w, 0)
        self.assertLess(b.peak_meter_rect.w, 60, "the label and bar, as before")
        b._handle_browser_tap(center(b.peak_meter_rect))
        self.assertFalse(b._vol_popover_up())
        b._draw_status_bar()

    def test_a_touch_never_reaches_the_popover_code(self):
        b = self.make()
        self.assertFalse(b._vol_popover_intercept("down", (10, 10)))


if __name__ == "__main__":
    unittest.main()
