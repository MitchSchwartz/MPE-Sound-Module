"""The Installing card shows a progress bar that moves even when the data does not.

Determinate phases (a chunk n of N) draw a filled bar with a glint sweeping over
the fill; the other phases draw an indeterminate segment. Draw calls are
captured as rects rather than pixels.
"""

from __future__ import annotations

import sys
import unittest
from unittest import mock

from tests.fake_pygame import install_fake_pygame

install_fake_pygame()

from patch_browser import progress_bar as pb  # noqa: E402
from tests.test_update_ui import _Files, _status  # noqa: E402


class InstallBar(_Files):
    def setUp(self):
        super().setUp()
        self.pg = sys.modules["pygame"]

    def installing(self, **progress):
        self.put("status.json", _status())
        self.put("update-progress.json", {"schema": 1, "source": "online", **progress}, where=self.run)
        b = self.browser()
        self.open_software(b)
        return b

    def bar_rects(self, b, t):
        """Rects drawn with the bar's colours during one draw at monotonic time *t*."""
        self.pg.draw.rect.reset_mock()
        with mock.patch("patch_browser.touch_browser_settings.time.monotonic", return_value=t):
            b._draw_settings_panel()
        track = b._panel_local_to_screen(b.software_progress_rect, scrolled=True)
        calls = [c for c in self.pg.draw.rect.call_args_list if len(c.args) > 2 and c.kwargs.get("border_radius") == pb.PROGRESS_BAR_H // 2]
        return track, [(c.args[1], c.args[2]) for c in calls]

    def test_determinate_fill_is_the_fraction_and_the_glint_moves(self):
        b = self.installing(state="downloading", chunk=10, of=32)
        card, a = self.bar_rects(b, 100.0)
        _, later = self.bar_rects(b, 100.5)
        track_w = b._settings_text_width("info", card.w)
        self.assertEqual(len(a), 3)  # track, fill, glint
        self.assertEqual(a[0][1].w, track_w)
        self.assertAlmostEqual(a[1][1].w, track_w * 10 / 32, delta=1)
        self.assertNotEqual((a[2][1].x, a[2][1].w), (later[2][1].x, later[2][1].w))
        self.assertEqual(a[1][1].w, later[1][1].w)  # no data change: the fill stays put
        for _, r in a:
            self.assertGreaterEqual(r.y, card.y)
            self.assertLessEqual(r.y + r.h, card.bottom)

    def test_indeterminate_segment_moves(self):
        b = self.installing(state="verifying")
        _, a = self.bar_rects(b, 100.0)
        _, later = self.bar_rects(b, 100.5)
        self.assertEqual(len(a), 2)  # track, segment
        self.assertEqual(len(later), 2)
        self.assertNotEqual(a[1][1].x, later[1][1].x)

    def test_every_non_determinate_state_is_indeterminate(self):
        for state in ("preparing", "waiting-network", "verifying", "writing-boot"):
            with self.subTest(state):
                b = self.installing(state=state)
                self.assertIsNone(b._update_status_reader().progress_fraction())
        b = self.installing(state="downloading", chunk=3, of=0)
        self.assertIsNone(b._update_status_reader().progress_fraction())

    def test_not_installing_draws_no_bar(self):
        self.put("status.json", _status())
        b = self.browser()
        self.open_software(b)
        self.assertEqual(b.software_progress_rect.h, 0)
        _, drawn = self.bar_rects(b, 100.0)
        self.assertEqual(drawn, [])

    def test_frames_at_the_active_rate_only_while_the_card_can_be_seen(self):
        b = self.installing(state="downloading", chunk=1, of=4)
        b._poll_update_status()
        self.now[0] += 0.1
        self.assertTrue(b._poll_update_status())
        with mock.patch.object(type(b), "_update_panel_visible", return_value=False):
            self.now[0] += 0.1
            self.assertFalse(b._poll_update_status())

    def test_no_frames_when_not_installing(self):
        self.put("status.json", _status("current"))
        b = self.browser()
        self.open_software(b)
        b._poll_update_status()
        self.now[0] += 0.1
        self.assertFalse(b._poll_update_status())


if __name__ == "__main__":
    unittest.main()
