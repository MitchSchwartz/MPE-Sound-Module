"""The Norm fader uses its whole travel: 0 dB in the middle, the bottom at the
cut floor, the top where the patch's peak ceiling stops the boost. Each half is
linear in dB (Mitch, 2026-12-03: "it shouldn't max out halfway up")."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from tests.fake_pygame import install_fake_pygame

install_fake_pygame()

from patch_browser import patch_normalization as pn  # noqa: E402
from patch_browser.mixer_controls import NormControl, split_ratio, split_value  # noqa: E402
from patch_browser.touch_browser_mixer import TouchBrowserMixerMixin  # noqa: E402
from patch_browser.touch_ui_constants import FADER_HANDLE_H  # noqa: E402

CAL = pn.CAL_PATH


def _store(tmp: str, data: dict) -> pn.PatchNormalizationStore:
    path = Path(tmp) / "norm.json"
    path.write_text(json.dumps(data))
    return pn.PatchNormalizationStore(path)


def _browser(store, name: str, authored: float | None = 0.8):
    patch = {"name": name, "path": f"/p/{name}.fxp"}
    browser = mock.Mock(detail_patch=patch, loaded_patch_info=patch)
    browser.surge_session = browser
    browser.loader.normalization = store
    browser.loader.osc_enabled = False
    browser.loader._authored_volume = authored
    browser.loader._authored_volume_b = None
    return browser


class SplitMath(unittest.TestCase):
    def test_zero_is_the_middle_and_the_ends_are_the_ends(self) -> None:
        self.assertEqual(split_ratio(0.0, -30.0, 8.0), 0.5)
        self.assertEqual(split_ratio(-30.0, -30.0, 8.0), 0.0)
        self.assertEqual(split_ratio(8.0, -30.0, 8.0), 1.0)

    def test_each_half_is_linear_in_db(self) -> None:
        self.assertAlmostEqual(split_ratio(-15.0, -30.0, 8.0), 0.25)
        self.assertAlmostEqual(split_ratio(4.0, -30.0, 8.0), 0.75)

    def test_round_trip(self) -> None:
        for v in (-30.0, -12.5, 0.0, 2.0, 8.0):
            self.assertAlmostEqual(split_value(split_ratio(v, -30.0, 8.0), -30.0, 8.0), v)

    def test_no_headroom_leaves_the_top_half_at_zero(self) -> None:
        self.assertEqual(split_value(0.9, -30.0, 0.0), 0.0)
        self.assertEqual(split_ratio(3.0, -30.0, 0.0), 0.5)


class SurgeNormTop(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)

    def test_the_scale_is_fixed_and_the_handle_stops_at_the_ceiling(self) -> None:
        """gain +2, unity peak -10 dBTP: ceiling +10, so the trim stops at +8.
        The scale stays -30..0..+30; above +8 is out of reach and drawn greyed."""
        store = _store(self._tmp.name, {"P": {"gain_db": 2.0, "user_trim_db": 0.0, "cal_path": CAL,
                                              "true_peak_unity_dbtp": -10.0, "authored_volume": 0.8}})
        control, browser = NormControl(), _browser(store, "P")
        self.assertAlmostEqual(control.to_ratio(browser, 0.0), 0.5)
        self.assertAlmostEqual(control.to_ratio(browser, -30.0), 0.0)
        self.assertAlmostEqual(control.to_ratio(browser, 30.0), 1.0)
        self.assertAlmostEqual(control.to_ratio(browser, 8.0), 0.5 + 0.5 * 8.0 / 30.0)
        self.assertAlmostEqual(control.from_ratio(browser, 1.0), 8.0)
        self.assertAlmostEqual(control.from_ratio(browser, 0.75), 8.0)
        self.assertAlmostEqual(control.from_ratio(browser, 0.25), -15.0)
        self.assertAlmostEqual(control.limit_ratio(browser), 0.5 + 0.5 * 8.0 / 30.0)

    def test_an_unmeasured_patch_keeps_the_full_boost(self) -> None:
        store = _store(self._tmp.name, {})
        control, browser = NormControl(), _browser(store, "U")
        self.assertAlmostEqual(control.from_ratio(browser, 1.0), pn.NORM_TRIM_DB_MAX)
        self.assertIsNone(control.limit_ratio(browser))

    def test_a_stale_row_has_no_boost(self) -> None:
        """Authored volume changed since calibration: norm stops at 0, so the
        trim stops at -gain."""
        store = _store(self._tmp.name, {"S": {"gain_db": -3.0, "user_trim_db": 0.0, "cal_path": CAL,
                                              "true_peak_unity_dbtp": -20.0, "authored_volume": 0.5}})
        control, browser = NormControl(), _browser(store, "S", authored=0.9)
        self.assertAlmostEqual(control.from_ratio(browser, 1.0), 3.0)


class HandlePlacement(unittest.TestCase):
    """The browser's fader geometry goes through the control's scale."""

    def test_handle_and_drag_follow_the_control_scale(self) -> None:
        track = SimpleNamespace(y=0, h=200 + FADER_HANDLE_H)
        channel = SimpleNamespace(channel_id="norm", min_value=-30.0, max_value=30.0, track_rect=track)
        control = SimpleNamespace(to_ratio=lambda b, v: split_ratio(v, -30.0, 8.0),
                                  from_ratio=lambda b, r: split_value(r, -30.0, 8.0))
        host = TouchBrowserMixerMixin()
        host._mixer_control = lambda _cid: control
        self.assertEqual(host._value_to_handle_y(channel, 8.0), 0)
        self.assertEqual(host._value_to_handle_y(channel, 0.0), 100)
        self.assertAlmostEqual(host._value_from_track_y(channel, FADER_HANDLE_H // 2), 8.0)

    def test_the_greyed_part_ends_at_the_handles_highest_centre(self) -> None:
        track = SimpleNamespace(y=0, h=200 + FADER_HANDLE_H)
        channel = SimpleNamespace(channel_id="norm", min_value=-30.0, max_value=30.0, track_rect=track)
        host = TouchBrowserMixerMixin()
        host._mixer_control = lambda _cid: SimpleNamespace(limit_ratio=lambda b: 0.75)
        self.assertEqual(host._mixer_limit_y(channel), 50 + FADER_HANDLE_H // 2)
        host._mixer_control = lambda _cid: SimpleNamespace(limit_ratio=lambda b: None)
        self.assertIsNone(host._mixer_limit_y(channel))
        host._mixer_control = lambda _cid: SimpleNamespace()
        self.assertIsNone(host._mixer_limit_y(channel))


class OutOfReachHatch(unittest.TestCase):
    def test_both_diagonals_stay_inside_the_rectangle(self) -> None:
        from patch_browser.touch_browser_draw import crosshatch_segments

        x, y, w, h = 100, 40, 10, 57
        segments = crosshatch_segments(x, y, w, h)
        self.assertTrue(segments)
        for (ax, ay), (bx, by) in segments:
            for px, py in ((ax, ay), (bx, by)):
                self.assertTrue(x <= px < x + w and y <= py < y + h, (px, py))
            self.assertEqual(abs(bx - ax), abs(by - ay), "45-degree lines")
        slopes = {(bx - ax) * (by - ay) > 0 for (ax, ay), (bx, by) in segments if bx != ax}
        self.assertEqual(slopes, {True, False}, "both directions: a crosshatch")
        self.assertEqual(crosshatch_segments(x, y, w, 0), [])


class SamplerNormScale(unittest.TestCase):
    def test_zero_in_the_middle_and_surges_30_at_both_ends(self) -> None:
        """The Sampler's Norm is a trim on top of its calibration: Surge's +/-30
        travel, 0 (the calibrated level) at the centre."""
        from patch_browser.sampler_controls import SamplerNormControl
        from patch_browser.sampler_stores import NORM_MAX_DB, NORM_MIN_DB

        self.assertEqual((NORM_MIN_DB, NORM_MAX_DB), (-30.0, 30.0))
        control = SamplerNormControl(provider=None)
        self.assertEqual(control.to_ratio(None, 0.0), 0.5)
        self.assertEqual(control.to_ratio(None, NORM_MAX_DB), 1.0)
        self.assertEqual(control.to_ratio(None, NORM_MIN_DB), 0.0)
        self.assertAlmostEqual(control.from_ratio(None, 0.75), NORM_MAX_DB / 2)


if __name__ == "__main__":
    unittest.main()
