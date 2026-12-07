"""The Sampler provider publishes the calibrated level: exact voice-file contents
on preset select, Norm drag, Vol move and device/trim switch, and the protocol
(A11) the Vol loop speaks to every provider."""

from __future__ import annotations

import hashlib
import json
import math
import threading
import unittest
from unittest import mock

from tests.fake_pygame import install_fake_pygame

install_fake_pygame()

from patch_browser import engine_slots as es  # noqa: E402
from patch_browser import patch_normalization as pn  # noqa: E402
from patch_browser import sampler_calibration as sc  # noqa: E402
from patch_browser.device_volume import DEVICE_MODE_SURGE_TRIM_DB  # noqa: E402
from patch_browser.touch_ui_constants import VOLUME_MAX, VOLUME_MIN  # noqa: E402
from tests.test_sampler_controls import Case  # noqa: E402

DEEP_BASS = "sf:system/Big.sf2@0:32"
PROG_2 = "sf:system/Big.sf2@0:2"
GAIN_REF = 16.64
SHIFT_AT_1 = 20 * math.log10(1.0 / 0.2)
GAIN_AT_1 = GAIN_REF - SHIFT_AT_1


def cc7_of(level_db):
    return max(0, min(127, round(100 * 10 ** (level_db / 40))))


class CalibratedCase(Case):
    """Deep Bass has a measured row; Prog 2 has none. The engine runs at g = 1.0."""

    def setUp(self):
        super().setUp()
        self.now = 1000.0
        digest = "sha256:" + hashlib.sha256(self.big.read_bytes()).hexdigest()
        self.cal_file = self.root / "sampler-calibration.json"
        self.write_cal(digest)
        self.gain_file = self.root / "sampler-gain"
        self.gain_file.write_text("1.0\n")
        for p in (mock.patch.object(sc, "default_path", return_value=self.cal_file),
                  mock.patch.object(sc, "run_dir", return_value=self.root)):
            p.start()
            self.addCleanup(p.stop)
        sc.font_fingerprint(self.big)
        self.assertTrue(sc.wait_for_fingerprints(5.0))

    def write_cal(self, digest, gain=GAIN_REF):
        row = {"cal_path": "fluid-cc7-v1", "gain_db": gain,
               "lufs_unity": {"strike": -34.64, "sustain": -42.92},
               "true_peak_unity_dbtp": {"strike": -22.74, "sustain": -30.74},
               "note": 60, "velocity": {"strike": 127, "sustain": 80}, "breath_cc2": None}
        self.cal_file.write_text(json.dumps({DEEP_BASS: row, "_fonts": {"system/Big.sf2": {"fingerprint": digest}}}))
        ns = self.cal_file.stat().st_mtime_ns + int(self.now) * 1_000_000
        import os
        os.utime(self.cal_file, ns=(ns, ns))

    def on_sampler(self, *a, **kw):
        b = super().on_sampler(*a, **kw)
        b.providers["sampler"].calibration.clock = lambda: self.now
        return b

    def voice(self):
        return json.loads((self.root / "sampler-voice.json").read_text())

    def cc7(self):
        return self.voice()["cc7"]

    def select(self, b, name):
        with mock.patch.object(es, "restart_sampler", return_value=True):
            b._select_nav_index(self.row(b, name))

    def device(self, b, on=True):
        b.device_volume = mock.Mock(active=on)

    def refresh(self, b):
        self.now += 2
        b._refresh_engine_slots(force=True)


class VoiceFileContents(CalibratedCase):
    def test_selecting_a_measured_preset_in_device_mode_publishes_its_calibrated_level(self):
        b = self.on_sampler()
        self.device(b)
        b._apply_volume(0.2, persist=False)
        key = f"{es.font_key(self.big)}@0:32"
        self.assertEqual(self.voice(), {"cc7": 69, "tail_tc": 0, "preset": key, "breath": False})

    def test_selecting_an_unmeasured_preset_in_device_mode_publishes_sixty(self):
        b = self.on_sampler()
        self.device(b)
        b._apply_volume(0.2, persist=False)
        self.select(b, "Prog 2")
        self.assertEqual(self.voice(), {"cc7": 60, "tail_tc": 0, "preset": f"{es.font_key(self.big)}@0:2",
                                        "breath": False})

    def test_a_norm_drag_moves_the_level_on_top_of_the_calibration(self):
        b = self.on_sampler()
        self.device(b)
        b._apply_volume(0.2, persist=False)
        b._set_mixer_value(self.channel(b, "norm"), -6.0, persist=True)
        self.assertEqual(self.cc7(), cc7_of(GAIN_AT_1 - 9.0 - 6.0))

    def test_a_vol_move_in_trim_mode_trims_the_level(self):
        b = self.on_sampler()
        self.device(b, on=False)
        b._apply_volume(0.3, persist=False)
        trim = pn.volume_fader_trim_to_db(b.volume_level, fader_min=VOLUME_MIN, fader_max=VOLUME_MAX)
        self.assertLess(trim, 0.0)
        self.assertEqual(self.cc7(), cc7_of(GAIN_AT_1 + trim))

    def test_switching_between_device_and_trim_mode_changes_the_headroom(self):
        b = self.on_sampler()
        self.device(b, on=False)
        b._apply_volume(VOLUME_MAX, persist=False)
        trim_mode = self.cc7()
        self.assertEqual(trim_mode, cc7_of(GAIN_AT_1))
        self.device(b, on=True)
        b._apply_volume(VOLUME_MAX, persist=False)
        self.assertEqual(self.cc7(), 69)
        self.assertGreater(trim_mode, 69)

    def test_vol_at_mute_still_mutes(self):
        b = self.on_sampler()
        self.device(b, on=False)
        b._apply_volume(VOLUME_MIN, persist=False)
        self.assertEqual(self.cc7(), 0)

    def test_the_peak_ceiling_holds_a_big_norm_boost(self):
        b = self.on_sampler()
        self.device(b)
        b._apply_volume(0.2, persist=False)
        b._set_mixer_value(self.channel(b, "norm"), +10.0, persist=True)
        self.assertEqual(self.cc7(), 99, "gain + trim held to 8.76 dB, less the 9 dB headroom")

    def test_normalization_off_drops_the_gain_and_keeps_the_trim_and_headroom(self):
        b = self.on_sampler()
        self.device(b)
        b.providers["sampler"].normalization_enabled = lambda: False
        b._apply_volume(0.2, persist=False)
        b._set_mixer_value(self.channel(b, "norm"), -6.0, persist=True)
        self.assertEqual(self.cc7(), cc7_of(-6.0 - 9.0))
        b.providers["sampler"].normalization_enabled = lambda: True
        self.refresh(b)
        self.assertEqual(self.cc7(), cc7_of(GAIN_AT_1 - 9.0 - 6.0), "the switch moved: republished by refresh")

    def test_the_engines_gain_file_is_read_so_a_doubled_gain_lowers_the_level(self):
        b = self.on_sampler()
        self.device(b)
        b._apply_volume(0.2, persist=False)
        self.assertEqual(self.cc7(), 69)
        self.gain_file.write_text("2.0\n")
        import os
        ns = self.gain_file.stat().st_mtime_ns + 5_000_000_000
        os.utime(self.gain_file, ns=(ns, ns))
        self.refresh(b)
        self.assertEqual(self.cc7(), 49)

    def test_a_muted_engine_gain_publishes_zero(self):
        b = self.on_sampler()
        self.device(b)
        self.gain_file.write_text("0\n")
        import os
        ns = self.gain_file.stat().st_mtime_ns + 5_000_000_000
        os.utime(self.gain_file, ns=(ns, ns))
        b._apply_volume(0.2, persist=False)
        self.refresh(b)
        self.assertEqual(self.cc7(), 0)

    def test_a_calibration_file_replaced_under_a_running_ui_takes_effect_without_a_restart(self):
        b = self.on_sampler()
        self.device(b)
        b._apply_volume(0.2, persist=False)
        self.assertEqual(self.cc7(), 69)
        self.write_cal(self.cal_digest(), gain=GAIN_REF + 6.0)
        self.refresh(b)
        self.assertEqual(self.cc7(), cc7_of(GAIN_AT_1 + 6.0 - 9.0))

    def cal_digest(self):
        return "sha256:" + hashlib.sha256(self.big.read_bytes()).hexdigest()

    def test_a_stale_font_publishes_the_unmeasured_level_until_the_hash_is_known(self):
        # A font whose fingerprint is not cached yet: unmeasured (60), then measured once the hash lands.
        with sc._lock:
            sc._cache.clear()
        release = threading.Event()
        real = sc._hash_file
        with mock.patch.object(sc, "_hash_file", lambda p: (release.wait(5), real(p))[1]):
            b = self.on_sampler()
            self.device(b)
            b._apply_volume(0.2, persist=False)
            self.assertEqual(self.cc7(), 60, "the font's hash is not known yet: the safe side")
            release.set()
            self.assertTrue(sc.wait_for_fingerprints(5.0))
            self.refresh(b)
        self.assertEqual(self.cc7(), 69)

    def test_a_font_that_changed_on_disk_publishes_the_unmeasured_level(self):
        self.write_cal("sha256:" + "0" * 64)
        b = self.on_sampler()
        self.device(b)
        b._apply_volume(0.2, persist=False)
        self.assertEqual(self.cc7(), 60)


class TheMigrationThroughTheUi(CalibratedCase):
    def setUp(self):
        super().setUp()
        (self.root / "sampler-preset-norm.json").write_text(json.dumps({DEEP_BASS: {"trim_db": -6.0},
                                                                        PROG_2: {"trim_db": -3.0}}))

    def test_a_calibrated_presets_old_norm_is_reset_and_kept_and_the_calibrated_level_plays(self):
        b = self.on_sampler()
        self.device(b)
        b._apply_volume(0.2, persist=False)
        self.assertEqual(self.cc7(), 69, "the old -6 dB is not applied on top of the calibration")
        row = json.loads((self.root / "sampler-preset-norm.json").read_text())[DEEP_BASS]
        self.assertEqual(row["trim_db_legacy"], -6.0)
        self.assertEqual(b.providers["sampler"].stores.norm.get_trim_db("Deep Bass", stable_key=DEEP_BASS), 0.0)

    def test_an_uncalibrated_presets_norm_is_kept(self):
        b = self.on_sampler()
        self.device(b)
        b._apply_volume(0.2, persist=False)
        self.select(b, "Prog 2")
        self.assertEqual(self.cc7(), cc7_of(-3.0 - 9.0))
        self.assertNotIn("trim_db_legacy", json.loads((self.root / "sampler-preset-norm.json").read_text())[PROG_2])


class TheNormFaderTop(CalibratedCase):
    """D4: the top is the lower of the peak ceiling and CC 7's, recomputed on
    every Vol move and mode switch, and the fader says when it has stopped acting."""

    def control(self, b):
        return b.providers["sampler"].mixer_controls()[2]

    def top(self, b):
        c = self.control(b)
        return c.from_ratio(b, 1.0)

    def test_device_mode_the_peak_ceiling_is_the_lower_top(self):
        b = self.on_sampler()
        self.device(b)
        b._apply_volume(0.2, persist=False)
        self.assertAlmostEqual(self.top(b), 8.76 - GAIN_AT_1, places=2)  # 6.1; CC 7 alone would allow 10.49

    def test_trim_mode_at_vol_0_the_cc7_ceiling_is_the_lower_top(self):
        b = self.on_sampler()
        self.device(b, on=False)
        b._apply_volume(VOLUME_MAX, persist=False)
        self.assertAlmostEqual(self.top(b), 40 * math.log10(1.27) - GAIN_AT_1, places=2)

    def test_the_top_follows_vol(self):
        b = self.on_sampler()
        self.device(b, on=False)
        b._apply_volume(VOLUME_MAX, persist=False)
        before = self.top(b)
        b._apply_volume(0.3, persist=False)
        trim = pn.volume_fader_trim_to_db(b.volume_level, fader_min=VOLUME_MIN, fader_max=VOLUME_MAX)
        self.assertAlmostEqual(self.top(b) - before, min(0.0, trim) * -1, places=2)

    def test_the_top_follows_the_mode_switch(self):
        b = self.on_sampler()
        self.device(b, on=False)
        b._apply_volume(VOLUME_MAX, persist=False)
        trim_top = self.top(b)
        self.device(b, on=True)
        b._apply_volume(VOLUME_MAX, persist=False)
        self.assertGreater(self.top(b), trim_top)

    def test_an_unmeasured_preset_tops_at_cc7s_ceiling(self):
        b = self.on_sampler()
        self.select(b, "Prog 2")
        self.device(b, on=False)
        b._apply_volume(VOLUME_MAX, persist=False)
        self.assertAlmostEqual(self.top(b), 40 * math.log10(1.27), places=2)

    def test_the_fader_travel_is_surges_30_both_ways(self):
        b = self.on_sampler()
        spec = self.control(b).spec
        self.assertEqual((spec.min_value, spec.max_value), (-30.0, 30.0))

    def test_the_limit_is_drawn_and_the_label_says_max_when_the_level_is_held(self):
        b = self.on_sampler()
        self.device(b)
        b._apply_volume(0.2, persist=False)
        c = self.control(b)
        self.assertIsNotNone(c.limit_ratio(b))
        b._set_mixer_value(self.channel(b, "norm"), +10.0, persist=True)  # past the 6.1 dB top
        self.assertEqual(c.format_for(b, 6.1), "max")
        b._set_mixer_value(self.channel(b, "norm"), 0.0, persist=True)
        self.assertEqual(c.format_for(b, 0.0), "+0.0")


class TheVolLoopSpeaksTheProtocol(CalibratedCase):
    """A11: every provider is told the trim and the headroom, by keyword."""

    def providers_with_recorders(self, b):
        calls = {}
        for name in list(b.providers):
            rec = mock.Mock()
            calls[name] = rec
            b.providers[name] = mock.Mock(volume_changed=rec)
        return calls

    def test_device_mode_passes_the_headroom_to_every_provider(self):
        b = self.sampler_browser()
        calls = self.providers_with_recorders(b)
        self.device(b)
        b._apply_volume(0.2, persist=False)
        for name, rec in calls.items():
            rec.assert_called_once_with(0.0, headroom_db=DEVICE_MODE_SURGE_TRIM_DB)

    def test_trim_mode_passes_zero_headroom_and_the_faders_trim(self):
        b = self.sampler_browser()
        calls = self.providers_with_recorders(b)
        self.device(b, on=False)
        b._apply_volume(0.3, persist=False)
        trim = pn.volume_fader_trim_to_db(b.volume_level, fader_min=VOLUME_MIN, fader_max=VOLUME_MAX)
        for name, rec in calls.items():
            rec.assert_called_once_with(trim, headroom_db=0.0)

    def test_a_provider_without_the_keyword_fails(self):
        class Old:
            def volume_changed(self, trim_db):
                pass

        b = self.sampler_browser()
        b.providers["third"] = Old()
        self.device(b)
        with self.assertRaises(TypeError):
            b._apply_volume(0.2, persist=False)


if __name__ == "__main__":
    unittest.main()
