"""The logo's animation colours, the clock two processes share, and its art files."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from patch_browser import brand_logo, dsi_splash

BG = (29, 30, 33)
ACCENT = (78, 205, 196)


class BootPaletteTests(unittest.TestCase):
    def test_nothing_is_drawn_at_the_start(self) -> None:
        self.assertEqual(set(brand_logo.boot_palette(BG, ACCENT, 0.0)[1:]), {BG})

    def test_the_brush_moves_from_the_left_foot_to_the_right(self) -> None:
        colors = brand_logo.boot_palette(BG, ACCENT, brand_logo.DRAW_SECONDS / 2)
        self.assertEqual(colors[20], ACCENT)
        self.assertEqual(colors[235], BG)

    def test_the_whole_mark_is_the_accent_once_drawn(self) -> None:
        self.assertEqual(set(brand_logo.boot_palette(BG, ACCENT, brand_logo.DRAW_SECONDS)), {ACCENT})

    def test_the_light_travels_and_has_no_hard_edge(self) -> None:
        def brightest(phase: float) -> int:
            colors = brand_logo.boot_palette(BG, ACCENT, brand_logo.LIGHT_AT + brand_logo.LIGHT_PERIOD * (2 + phase))
            steps = [max(abs(a - b) for a, b in zip(x, y)) for x, y in zip(colors, colors[1:])]
            self.assertLessEqual(max(steps), 4)
            return max(range(256), key=lambda i: sum(colors[i]))

        self.assertLess(brightest(0.35), brightest(0.5))
        self.assertLess(brightest(0.5), brightest(0.65))

    def test_a_pass_starts_and_ends_dark(self) -> None:
        start = brand_logo.LIGHT_AT + brand_logo.LIGHT_PERIOD * 2
        first, last = (brand_logo.boot_palette(BG, ACCENT, start + t) for t in (0.0, brand_logo.LIGHT_PERIOD - 0.001))
        for a, b in zip(first, last):
            self.assertLessEqual(max(abs(x - y) for x, y in zip(a, b)), 3)

    def test_settling_ends_on_the_full_accent_at_any_moment(self) -> None:
        for elapsed in (2.0, 3.0, 4.7, 60.0):
            self.assertEqual(set(brand_logo.boot_palette(BG, ACCENT, elapsed, settle=1.0)), {ACCENT})


class ShutdownPaletteTests(unittest.TestCase):
    def test_the_ink_leaves_from_the_right_foot(self) -> None:
        self.assertEqual(set(brand_logo.shutdown_palette(BG, ACCENT, 0.0)), {ACCENT})
        half = brand_logo.shutdown_palette(BG, ACCENT, brand_logo.ERASE_SECONDS / 2)
        self.assertEqual((half[20], half[235]), (ACCENT, BG))
        self.assertEqual(set(brand_logo.shutdown_palette(BG, ACCENT, 60.0)[1:]), {BG})


class SharedClockTests(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.stamp = Path(folder.name) / "start"
        for patcher in (
            mock.patch.object(dsi_splash, "BOOT_ANIMATION_STAMP", self.stamp),
            mock.patch.object(dsi_splash, "_boot_animation_origin", None),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def _elapsed_at(self, now: float) -> float:
        with mock.patch.object(dsi_splash.time, "monotonic", return_value=now):
            return dsi_splash.boot_animation_elapsed()

    def test_the_app_continues_where_the_splash_unit_was(self) -> None:
        with mock.patch.object(dsi_splash.time, "monotonic", return_value=10.0):
            dsi_splash.start_boot_animation_clock()
        dsi_splash._boot_animation_origin = None  # a second process
        self.assertAlmostEqual(self._elapsed_at(17.5), 7.5, places=2)

    def test_without_a_usable_start_time_the_logo_is_already_drawn(self) -> None:
        # Missing, unreadable, from before a reboot, and left from long ago.
        for text in (None, "junk", "900.0", "1.0"):
            with self.subTest(stamp=text):
                dsi_splash._boot_animation_origin = None
                self.stamp.unlink(missing_ok=True)
                if text is not None:
                    self.stamp.write_text(text)
                self.assertAlmostEqual(self._elapsed_at(500.0), brand_logo.LIGHT_AT)


try:
    import pygame

    REAL_PYGAME = hasattr(pygame, "image") and hasattr(pygame, "version")
except ImportError:
    REAL_PYGAME = False


class ArtFileTests(unittest.TestCase):
    def test_the_art_and_its_font_licences_ship_together(self) -> None:
        for name in ("ohm-mark.png", "ohm-mark-small.png", "Federo.ttf", "Federo-OFL.txt",
                     "Outfit-Light.ttf", "Outfit-OFL.txt"):
            self.assertTrue((brand_logo.BRAND_DIR / name).is_file(), name)

    def test_missing_art_never_stops_the_screen(self) -> None:
        brand_logo.clear_caches()
        self.addCleanup(brand_logo.clear_caches)
        with mock.patch.object(brand_logo, "BRAND_DIR", Path("/nonexistent")), mock.patch("builtins.print"):
            self.assertFalse(brand_logo.draw_mark(mock.Mock(), BG, [ACCENT] * 256, 400, 52))
            self.assertIsNone(brand_logo.small_mark(ACCENT))

    @unittest.skipUnless(REAL_PYGAME, "needs the real pygame")
    def test_the_mark_is_drawn_in_the_accent(self) -> None:
        brand_logo.clear_caches()
        self.addCleanup(brand_logo.clear_caches)
        screen = pygame.Surface((800, 480), 0, 32)
        screen.fill(BG)
        self.assertTrue(brand_logo.draw_mark(screen, BG, [ACCENT] * 256, 400, 52))
        row = [tuple(screen.get_at((400, y)))[:3] for y in range(52, 282)]
        self.assertIn(ACCENT, row)  # the top of the bowl
        self.assertEqual(row[115], BG)  # inside it
        corner = tuple(screen.get_at((286, 53)))[:3]
        self.assertEqual(corner, BG)


if __name__ == "__main__":
    unittest.main()
