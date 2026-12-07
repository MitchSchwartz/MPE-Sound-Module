"""Sampler loudness calibration, runtime half: the measured file, the stage
formula sent as CC 7, stale rows, the engine gain, the Norm migration, and the
provider protocol. The tool that writes the file is tested in
`test_calibrate_sampler_presets.py`; the router's CC 7 gate in
`test_sampler_cc7_gate.py`."""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import math
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from tests.fake_pygame import install_fake_pygame

install_fake_pygame()

from patch_browser import engine_provider  # noqa: E402
from patch_browser import patch_normalization as pn  # noqa: E402
from patch_browser import sampler_calibration as sc  # noqa: E402
from patch_browser import sampler_stores  # noqa: E402
from patch_browser.device_volume import DEVICE_MODE_SURGE_TRIM_DB  # noqa: E402
from patch_browser.sampler_provider import SamplerProvider  # noqa: E402
from patch_browser.sampler_stores import SamplerNormStore  # noqa: E402

KEY = "sf:library/Fonts/Piano.sf2@0:0"
FONT_KEY = "library/Fonts/Piano.sf2"
#: Spec D3's FluidR3 piano: +16.64 dB at the reference gain 0.2.
PIANO = {
    "cal_path": "fluid-cc7-v1", "gain_db": 16.64,
    "lufs_unity": {"strike": -34.64, "sustain": -42.92},
    "true_peak_unity_dbtp": {"strike": -22.74, "sustain": -30.74},
    "note": 60, "breath_cc2": None,
}
CC7_TOP_DB = 40 * math.log10(127 / 100)  # +4.15: what CC 7 can add over unity
SHIFT_AT_1 = 20 * math.log10(1.0 / 0.2)  # 13.98


def cc7_of(level_db: float) -> int:
    return max(0, min(127, round(100 * 10 ** (level_db / 40))))


class CalCase(unittest.TestCase):
    """A calibration file and a font on disk, a calibration object reading them,
    and a clock the test moves."""

    def setUp(self):
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.font = self.tmp / "Piano.sf2"
        self.font.write_bytes(b"not really a soundfont, but bytes with a hash")
        self.fingerprint = "sha256:" + hashlib.sha256(self.font.read_bytes()).hexdigest()
        self.file = self.tmp / "sampler-calibration.json"
        self.now = 1000.0
        self.cal = sc.SamplerCalibration(self.file, clock=lambda: self.now)

    def write(self, rows=None, *, fingerprint=None, stamp_bump=True):
        data = {KEY: dict(PIANO) if rows is None else rows,
                "_fonts": {FONT_KEY: {"fingerprint": fingerprint or self.fingerprint, "size": 1, "presets": 1,
                                      "fluidsynth_version": "2.4.8", "render_gain": 0.2, "sample_rate": 48000,
                                      "measured_at": "2026-12-06T00:00:00+00:00", "tool_version": 1}}}
        self.file.write_text(json.dumps(data))
        if stamp_bump:
            ns = self.file.stat().st_mtime_ns + 10_000_000_000
            os.utime(self.file, ns=(ns, ns))

    def settle(self):
        """Let the background hash finish, as the UI's frames would."""
        self.assertTrue(sc.wait_for_fingerprints(5.0), "the fingerprint thread did not finish")

    def entry(self, **kw):
        kw.setdefault("breath_fixed", None)
        return self.cal.entry(KEY, self.font, **kw)

    def ready(self, rows=None, **kw):
        """Write the file and get past the first (None) answer while the hash runs."""
        self.write(rows, **kw)
        self.entry()
        self.settle()
        return self.entry()


# --- A1, A2, A3, A5: the formula ----------------------------------------------------

class Formula(unittest.TestCase):
    def level(self, **over):
        kw = dict(gain_db=0.0, trim_db=0.0, ceiling_db=None, headroom_db=0.0, vol_db=0.0, engine_gain=1.0)
        kw.update(over)
        return sc.sampler_level_cc(**kw)

    def test_the_cc7_law_is_squared_in_amplitude_40_log10(self):
        self.assertEqual(self.level(), 100)
        self.assertEqual(self.level(gain_db=-12.04), 50, "-12 dB halves the CC")
        self.assertEqual(self.level(gain_db=-6.02, trim_db=-6.02), 50, "gain and trim add in dB")

    def test_a1_a_measured_preset_in_device_mode(self):
        # FluidR3 piano at g = 1.0: +16.64 - 13.98 = +2.66 dB, less the headroom: -6.34 dB
        gain_at_g = 16.64 - SHIFT_AT_1
        self.assertEqual(self.level(gain_db=gain_at_g, headroom_db=-9.0), 69)

    def test_a1_the_same_preset_in_trim_mode_at_vol_0(self):
        gain_at_g = 16.64 - SHIFT_AT_1
        self.assertEqual(self.level(gain_db=gain_at_g), cc7_of(gain_at_g))
        self.assertEqual(self.level(gain_db=gain_at_g), 117)

    def test_a1_vol_and_trim_both_move_the_level_in_trim_mode(self):
        self.assertEqual(self.level(gain_db=2.66, vol_db=-6.0), cc7_of(2.66 - 6.0))
        self.assertEqual(self.level(gain_db=2.66, trim_db=-3.0, vol_db=-6.0), cc7_of(2.66 - 9.0))

    def test_a1_headroom_and_vol_only_attenuate(self):
        self.assertEqual(self.level(headroom_db=+5.0, vol_db=+5.0), 100)

    def test_a1_a_zero_engine_gain_mutes(self):
        self.assertEqual(self.level(gain_db=10.0, engine_gain=0.0), 0)

    def test_a1_vol_at_mute_mutes(self):
        self.assertEqual(self.level(vol_db=None), 0)

    def test_a2_an_unmeasured_preset_in_device_mode_is_sixty_not_a_hundred(self):
        self.assertEqual(self.level(headroom_db=DEVICE_MODE_SURGE_TRIM_DB), 60)
        self.assertEqual(self.level(headroom_db=0.0), 100)

    def test_a2_the_headroom_is_the_one_device_volume_owns(self):
        self.assertEqual(DEVICE_MODE_SURGE_TRIM_DB, -9.0)

    def test_the_level_goes_through_surges_stage_formula(self):
        with mock.patch.object(pn, "stage_db", return_value=-12.04) as stage:
            self.assertEqual(self.level(gain_db=7.0, trim_db=1.0, ceiling_db=3.0, headroom_db=-9.0, vol_db=-2.0), 50)
        stage.assert_called_once_with(norm_db=8.0, ceiling_db=3.0, headroom_db=-9.0, vol_db=-2.0)

    # A3 -----------------------------------------------------------------------

    def test_a3_device_mode_a_row_needing_16_db_holds_cc7_at_127(self):
        self.assertEqual(self.level(gain_db=16.0, ceiling_db=40.0, headroom_db=-9.0), 127)

    def test_a3_device_mode_fader_top_is_where_cc7_reaches_127(self):
        top = sc.norm_fader_top_db(gain_db=16.0, ceiling_db=40.0, headroom_db=-9.0, vol_db=0.0)
        self.assertAlmostEqual(top, CC7_TOP_DB + 9.0 - 16.0, places=6)
        at_top = self.level(gain_db=16.0, trim_db=top, ceiling_db=40.0, headroom_db=-9.0)
        below = self.level(gain_db=16.0, trim_db=top - 0.5, ceiling_db=40.0, headroom_db=-9.0)
        self.assertEqual(at_top, 127)
        self.assertLess(below, 127)

    def test_a3_trim_mode_at_vol_0_a_row_needing_10_db_holds_cc7_at_127(self):
        self.assertEqual(self.level(gain_db=10.0, ceiling_db=40.0), 127)

    def test_a3_trim_mode_fader_top_is_lower_than_device_modes(self):
        device = sc.norm_fader_top_db(gain_db=10.0, ceiling_db=40.0, headroom_db=-9.0, vol_db=0.0)
        trim = sc.norm_fader_top_db(gain_db=10.0, ceiling_db=40.0, headroom_db=0.0, vol_db=0.0)
        self.assertLess(trim, device)
        self.assertAlmostEqual(trim, CC7_TOP_DB - 10.0, places=6)

    def test_a3_vol_down_6_db_raises_the_fader_top_6_db(self):
        at_0 = sc.norm_fader_top_db(gain_db=10.0, ceiling_db=40.0, headroom_db=0.0, vol_db=0.0)
        at_minus_6 = sc.norm_fader_top_db(gain_db=10.0, ceiling_db=40.0, headroom_db=0.0, vol_db=-6.0)
        self.assertAlmostEqual(at_minus_6 - at_0, 6.0, places=6)

    def test_a3_the_peak_ceiling_can_be_the_lower_top(self):
        top = sc.norm_fader_top_db(gain_db=2.66, ceiling_db=8.76, headroom_db=-9.0, vol_db=0.0)
        self.assertAlmostEqual(top, 8.76 - 2.66, places=6)  # the CC 7 top would be 10.49

    def test_the_fader_top_never_passes_surges_30(self):
        top = sc.norm_fader_top_db(gain_db=-40.0, ceiling_db=None, headroom_db=-9.0, vol_db=0.0)
        self.assertEqual(top, pn.NORM_TRIM_DB_MAX)

    def test_an_unmeasured_presets_top_is_the_cc7_top_alone(self):
        top = sc.norm_fader_top_db(gain_db=0.0, ceiling_db=None, headroom_db=0.0, vol_db=0.0)
        self.assertAlmostEqual(top, CC7_TOP_DB, places=6)

    def test_a9_the_largest_rise_over_todays_100_is_the_cc7_ceiling_in_both_modes(self):
        worst = 0.0
        for headroom in (0.0, DEVICE_MODE_SURGE_TRIM_DB):
            for gain in range(-40, 41, 2):
                for trim in (-30.0, 0.0, 30.0):
                    cc = self.level(gain_db=float(gain), trim_db=trim, headroom_db=headroom)
                    if cc:
                        worst = max(worst, 40 * math.log10(cc / 100))
        self.assertLessEqual(worst, 4.15 + 0.005)
        self.assertGreater(worst, 4.1, "the sweep did reach the ceiling")


# --- the gain reference (A5) -----------------------------------------------------------

class GainReference(CalCase):
    def test_the_reference_gain_is_02(self):
        self.assertEqual(sc.REFERENCE_GAIN, 0.2)
        self.assertEqual(sc.CAL_PATH, "fluid-cc7-v1")

    def test_at_the_reference_gain_the_row_is_unchanged(self):
        self.ready()
        self.assertAlmostEqual(self.cal.gain_db(KEY, self.font, 0.2, breath_fixed=None), 16.64, places=6)

    def test_a_gain_of_1_converts_by_20_log10_of_the_ratio(self):
        self.ready()
        self.assertAlmostEqual(self.cal.gain_db(KEY, self.font, 1.0, breath_fixed=None), 16.64 - SHIFT_AT_1, places=6)

    def test_the_peak_ceiling_moves_with_the_gain_too(self):
        self.ready()
        # 0 dBTP minus the loudest unity peak (-22.74) at the reference gain, 13.98 dB lower at 1.0
        self.assertAlmostEqual(self.cal.ceiling_db(KEY, self.font, 0.2, breath_fixed=None), 22.74, places=6)
        self.assertAlmostEqual(self.cal.ceiling_db(KEY, self.font, 1.0, breath_fixed=None), 22.74 - SHIFT_AT_1, places=6)

    def test_a5_doubling_the_engine_gain_lowers_a_measured_preset_6_dB_to_the_cc7_step(self):
        self.ready()

        def cc(g):
            gain = self.cal.gain_db(KEY, self.font, g, breath_fixed=None)
            return sc.sampler_level_cc(gain_db=gain, trim_db=0.0,
                                       ceiling_db=self.cal.ceiling_db(KEY, self.font, g, breath_fixed=None),
                                       headroom_db=-9.0, vol_db=0.0, engine_gain=g)
        one, two = cc(1.0), cc(2.0)
        self.assertEqual((one, two), (69, 49))
        self.assertAlmostEqual(40 * math.log10(one / two), 6.02, delta=0.2)

    def test_a_nonpositive_gain_reads_as_unmeasured_zero_not_a_math_error(self):
        self.ready()
        self.assertEqual(self.cal.gain_db(KEY, self.font, 0.0, breath_fixed=None), 0.0)


class EngineGainFile(unittest.TestCase):
    def setUp(self):
        self.run = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def put(self, text):
        (self.run / "sampler-gain").write_text(text)
        ns = (self.run / "sampler-gain").stat().st_mtime_ns + 7_000_000_000
        os.utime(self.run / "sampler-gain", ns=(ns, ns))

    def test_no_file_means_the_shells_default(self):
        self.assertEqual(sc.engine_gain(self.run), 0.2)

    def test_the_file_is_what_the_engine_started_with(self):
        self.put("1.0\n")
        self.assertEqual(sc.engine_gain(self.run), 1.0)
        self.put("2.5\n")
        self.assertEqual(sc.engine_gain(self.run), 2.5)

    def test_zero_is_a_valid_gain_and_means_muted(self):
        self.put("0\n")
        self.assertEqual(sc.engine_gain(self.run), 0.0)

    def test_what_the_shell_would_refuse_reads_as_the_shells_default(self):
        for bad in ("", "loud", "-1", "10.5", "nan", "inf", "1.0 2.0"):
            self.put(bad)
            self.assertEqual(sc.engine_gain(self.run), 0.2, repr(bad))

    def test_start_sampler_writes_the_validated_gain_to_the_run_dir(self):
        script = (Path(__file__).resolve().parents[1] / "scripts" / "start-sampler.sh").read_text()
        self.assertIn("sampler-gain", script)
        validated = script.index('GAIN=0.2\nfi')
        self.assertGreater(script.index("sampler-gain", validated), validated, "after the validation")
        self.assertLess(script.index("sampler-gain"), script.index("exec fluidsynth"), "before the engine runs")


# --- the measured file (D3) -------------------------------------------------------------------

class Rows(CalCase):
    def test_a_valid_row_is_used(self):
        row = self.ready()
        self.assertEqual(row["gain_db"], 16.64)

    def test_unknown_fields_and_the_velocity_field_are_tolerated(self):
        row = dict(PIANO, velocity={"strike": 127, "sustain": 80}, future_field=[1, 2, 3])
        got = self.ready(row)
        self.assertIsNotNone(got)
        self.assertEqual(self.cal.gain_db(KEY, self.font, 0.2, breath_fixed=None), 16.64)

    def test_the_default_path_is_the_library_beside_the_fonts(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("MPE_SAMPLER_CALIBRATION_FILE", None)
            with mock.patch.object(sc, "resolve_personal_repo", return_value=Path("/lib")):
                self.assertEqual(sc.default_path(), Path("/lib/assets/soundfonts/sampler-calibration.json"))

    def test_the_env_var_overrides_the_path(self):
        with mock.patch.dict(os.environ, {"MPE_SAMPLER_CALIBRATION_FILE": "/x/y.json"}):
            self.assertEqual(sc.default_path(), Path("/x/y.json"))

    def test_a_missing_file_is_every_preset_unmeasured(self):
        self.assertIsNone(self.entry())
        self.assertEqual(self.cal.gain_db(KEY, self.font, 1.0, breath_fixed=None), 0.0)
        self.assertIsNone(self.cal.ceiling_db(KEY, self.font, 1.0, breath_fixed=None))

    def test_a_malformed_file_is_unmeasured_and_recovers_when_fixed(self):
        self.file.write_text("{not json")
        self.assertIsNone(self.entry())
        self.now += 2
        self.ready()
        self.now += 2
        self.assertIsNotNone(self.entry())

    def test_rows_that_fail_validation_read_as_unmeasured_never_as_a_number(self):
        bad_rows = {
            "other cal_path": dict(PIANO, cal_path="fx-stage-v1"),
            "no cal_path": {k: v for k, v in PIANO.items() if k != "cal_path"},
            "no gain": {k: v for k, v in PIANO.items() if k != "gain_db"},
            "nan gain": dict(PIANO, gain_db=float("nan")),
            "inf gain": dict(PIANO, gain_db=float("inf")),
            "string gain": dict(PIANO, gain_db="16.6"),
            "bool gain": dict(PIANO, gain_db=True),
            "gain over +40": dict(PIANO, gain_db=40.5),
            "gain under -40": dict(PIANO, gain_db=-40.5),
            "unmeasurable": {"cal_path": "fluid-cc7-v1", "unmeasurable": True, "note": 60, "breath_cc2": None},
            "unmeasurable with a gain": dict(PIANO, unmeasurable=True),
            "nan peak": dict(PIANO, true_peak_unity_dbtp={"strike": float("nan"), "sustain": -30.0}),
            "inf peak": dict(PIANO, true_peak_unity_dbtp={"strike": float("-inf"), "sustain": -30.0}),
            "no peaks": {k: v for k, v in PIANO.items() if k != "true_peak_unity_dbtp"},
            "string peak": dict(PIANO, true_peak_unity_dbtp={"strike": "x", "sustain": -30.0}),
            "not a dict": "garbage",
        }
        for name, row in bad_rows.items():
            self.now += 2
            self.write(row)
            self.entry()
            self.settle()
            self.assertIsNone(self.entry(), name)
            self.assertEqual(self.cal.gain_db(KEY, self.font, 1.0, breath_fixed=None), 0.0, name)

    def test_the_gain_at_exactly_40_is_inside_the_range(self):
        self.assertIsNotNone(self.ready(dict(PIANO, gain_db=40.0)))

    def test_a_row_for_another_preset_is_not_this_ones(self):
        self.write()
        self.assertIsNone(self.cal.entry("sf:library/Fonts/Piano.sf2@0:1", self.font, breath_fixed=None))

    def test_the_ceiling_is_a_real_fluid_cc7_rows_peak_through_the_parametrised_helpers(self):
        self.ready()
        ceiling = self.cal.ceiling_db(KEY, self.font, 1.0, breath_fixed=None)
        self.assertAlmostEqual(ceiling, 8.76, places=2)
        gain = self.cal.gain_db(KEY, self.font, 1.0, breath_fixed=None)
        cc = sc.sampler_level_cc(gain_db=gain, trim_db=+10.0, ceiling_db=ceiling, headroom_db=-9.0,
                                 vol_db=0.0, engine_gain=1.0)
        self.assertEqual(cc, 99, "gain + trim 12.66 held to the ceiling 8.76, less 9: -0.24 dB")
        self.assertEqual(sc.sampler_level_cc(gain_db=gain, trim_db=+10.0, ceiling_db=None, headroom_db=-9.0,
                                             vol_db=0.0, engine_gain=1.0), 108, "ignoring it would be louder")

    def test_surges_helpers_take_the_cal_path_and_surges_calls_are_unchanged(self):
        row = dict(PIANO)
        self.assertFalse(pn.is_calibrated(row), "Surge's default path rejects a Sampler row")
        self.assertTrue(pn.is_calibrated(row, cal_path="fluid-cc7-v1"))
        self.assertAlmostEqual(pn.norm_ceiling_db(row, cal_path="fluid-cc7-v1"), 22.74)
        self.assertIsNone(pn.norm_ceiling_db(row))
        self.assertAlmostEqual(pn.norm_fader_top_db(row, cal_path="fluid-cc7-v1"), 22.74 - 16.64)
        self.assertEqual(pn.norm_fader_top_db(row), pn.NORM_TRIM_DB_MAX)
        surge = dict(row, cal_path=pn.CAL_PATH)
        self.assertTrue(pn.is_calibrated(surge))
        self.assertFalse(pn.is_calibrated(surge, cal_path="fluid-cc7-v1"))


class Reload(CalCase):
    def test_a_changed_file_is_read_again_but_at_most_once_a_second(self):
        self.ready()
        self.write(dict(PIANO, gain_db=10.0))
        self.now += 0.5
        self.assertEqual(self.entry()["gain_db"], 16.64, "checked less than a second ago")
        self.now += 1.0
        self.assertEqual(self.entry()["gain_db"], 10.0)

    def test_an_unchanged_file_is_not_parsed_again(self):
        self.ready()
        with mock.patch.object(sc, "read_json_dict", side_effect=AssertionError("re-read")):
            for _ in range(5):
                self.now += 2
                self.entry()

    def test_the_file_is_stat_gated_on_inode_and_mtime(self):
        self.ready()
        self.write(dict(PIANO, gain_db=9.0), stamp_bump=False)
        st = self.file.stat()
        self.now += 2
        calls = []
        real = sc.read_json_dict
        with mock.patch.object(sc, "read_json_dict", side_effect=lambda *a, **k: calls.append(1) or real(*a, **k)):
            self.entry()
            self.now += 2
            self.entry()
        self.assertLessEqual(len(calls), 1)
        self.assertEqual(self.entry()["gain_db"], 9.0, st.st_mtime_ns)

    def test_a_changed_file_moves_the_generation_so_the_ui_republishes(self):
        self.ready()
        before = self.cal.generation
        self.write(dict(PIANO, gain_db=10.0))
        self.now += 2
        self.entry()
        self.assertNotEqual(self.cal.generation, before)


# --- A4: stale rows -----------------------------------------------------------------------------

class Stale(CalCase):
    def log_of(self, fn):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            fn()
        return out.getvalue()

    def test_a4_a_fingerprint_that_differs_from_the_file_reads_as_unmeasured(self):
        self.write(fingerprint="sha256:" + "0" * 64)
        self.entry()
        self.settle()
        self.assertIsNone(self.entry())
        self.assertEqual(self.cal.gain_db(KEY, self.font, 1.0, breath_fixed=None), 0.0)

    def test_a4_and_logs_once_per_font_with_both_values(self):
        self.write(fingerprint="sha256:" + "0" * 64)
        self.entry()
        self.settle()
        first = self.log_of(self.entry)
        self.assertIn("sha256:" + "0" * 64, first)
        self.assertIn(self.fingerprint, first)
        self.assertEqual(first.count("\n"), 1)
        self.assertEqual(self.log_of(self.entry), "", "once")
        other = "sf:library/Fonts/Piano.sf2@0:1"
        self.assertEqual(self.log_of(lambda: self.cal.entry(other, self.font, breath_fixed=None)), "",
                         "once per font, not per preset")

    def test_a_font_with_no_fonts_entry_reads_as_unmeasured(self):
        data = {KEY: dict(PIANO)}
        self.file.write_text(json.dumps(data))
        self.entry()
        self.settle()
        self.assertIsNone(self.entry())

    def test_an_edited_font_makes_its_rows_stale(self):
        self.ready()
        self.font.write_bytes(self.font.read_bytes()[::-1])  # same length, different samples
        ns = self.font.stat().st_mtime_ns + 5_000_000_000
        os.utime(self.font, ns=(ns, ns))
        self.entry()
        self.settle()
        self.assertIsNone(self.entry())

    def test_the_fingerprint_is_the_whole_file_sha256_computed_off_the_calling_thread(self):
        release = threading.Event()
        seen = []
        real = sc._hash_file

        def slow(path):
            seen.append(threading.current_thread())
            release.wait(5)
            return real(path)

        with mock.patch.object(sc, "_hash_file", slow):
            self.assertIsNone(sc.font_fingerprint(self.font), "None until known: the caller never waits")
            self.write()
            self.assertIsNone(self.entry(), "unmeasured while the hash runs")
            release.set()
            self.settle()
        self.assertNotEqual(seen[0], threading.current_thread())
        self.assertEqual(sc.font_fingerprint(self.font), self.fingerprint)
        self.assertIsNotNone(self.entry())

    def test_the_fingerprint_is_cached_on_path_mtime_and_size(self):
        sc.font_fingerprint(self.font)
        self.settle()
        with mock.patch.object(sc, "_hash_file", side_effect=AssertionError("hashed again")):
            self.assertEqual(sc.font_fingerprint(self.font), self.fingerprint)

    def test_a_missing_font_has_no_fingerprint(self):
        self.assertIsNone(sc.font_fingerprint(self.tmp / "gone.sf2"))
        self.settle()
        self.assertIsNone(sc.font_fingerprint(self.tmp / "gone.sf2"))

    def test_the_fingerprint_finishing_moves_the_generation(self):
        self.write()
        before = self.cal.generation
        self.entry()
        self.settle()
        self.assertNotEqual(self.cal.generation, before)

    # breath_cc2 ------------------------------------------------------------------------------------

    def breath_case(self, *, is_breath, row_cc2, fixed):
        with mock.patch.object(sc, "is_breath_preset", return_value=is_breath):
            self.write(dict(PIANO, breath_cc2=row_cc2))
            self.now += 2
            self.entry(breath_fixed=fixed)
            self.settle()
            return self.entry(breath_fixed=fixed)

    def test_a4_an_expr_row_whose_breath_cc2_differs_from_the_one_in_force_is_unmeasured(self):
        self.assertIsNone(self.breath_case(is_breath=True, row_cc2=100, fixed=90))

    def test_an_expr_row_at_the_breath_fixed_in_force_is_used(self):
        self.assertIsNotNone(self.breath_case(is_breath=True, row_cc2=90, fixed=90))

    def test_a_breath_preset_whose_row_has_no_breath_cc2_is_unmeasured(self):
        self.assertIsNone(self.breath_case(is_breath=True, row_cc2=None, fixed=90))

    def test_a_normal_preset_whose_row_has_a_breath_cc2_is_unmeasured(self):
        self.assertIsNone(self.breath_case(is_breath=False, row_cc2=90, fixed=90))

    def test_a_normal_preset_with_no_breath_cc2_is_used_whatever_the_breath_fixed(self):
        self.assertIsNotNone(self.breath_case(is_breath=False, row_cc2=None, fixed=90))
        self.assertIsNotNone(self.breath_case(is_breath=False, row_cc2=None, fixed=None))

    def test_no_breath_fixed_known_makes_a_breath_preset_unmeasured(self):
        self.assertIsNone(self.breath_case(is_breath=True, row_cc2=90, fixed=None))

    def test_a_breath_mismatch_is_logged_once_per_font_with_both_values(self):
        with mock.patch.object(sc, "is_breath_preset", return_value=True):
            self.write(dict(PIANO, breath_cc2=100))
            self.entry(breath_fixed=90)
            self.settle()
            first = self.log_of(lambda: self.entry(breath_fixed=90))
            self.assertIn("100", first)
            self.assertIn("90", first)
            self.assertEqual(self.log_of(lambda: self.entry(breath_fixed=90)), "")


class MissingOnlyIsTheTools(unittest.TestCase):
    def test_the_tool_remeasures_unmeasurable_and_stale_rows_in_its_own_tests(self):
        """A4's second half (missing-only re-measures an `unmeasurable` or a
        stale-by-breath_cc2 row) is the tool's, and is held in
        test_calibrate_sampler_presets.MissingOnly."""
        from tests import test_calibrate_sampler_presets as t

        for name in ("test_a_second_run_measures_only_what_is_unmeasurable",
                     "test_a_row_with_a_stale_breath_cc2_is_measured_again"):
            self.assertTrue(hasattr(t.MissingOnly, name), name)


# --- A9's list ------------------------------------------------------------------------------------

class LouderThanToday(unittest.TestCase):
    def test_every_preset_that_gets_louder_is_listed_with_its_rise(self):
        rows = {
            "sf:system/a.sf2@0:0": dict(PIANO, gain_db=16.64),   # +2.66 at g=1.0: device mode 2.66 - 9 < 0
            "sf:system/a.sf2@0:1": dict(PIANO, gain_db=30.0),    # +16.02 at g=1.0: device mode +7.0 -> held to 4.15
            "sf:system/a.sf2@0:2": dict(PIANO, gain_db=10.0),    # -3.98: quieter than today in device mode
            "sf:system/a.sf2@0:3": {"cal_path": "fluid-cc7-v1", "unmeasurable": True},
            "_fonts": {},
        }
        louder = sc.louder_than_today(rows, engine_gain=1.0, headroom_db=DEVICE_MODE_SURGE_TRIM_DB)
        self.assertEqual([k for k, _rise, _cc in louder], ["sf:system/a.sf2@0:1"])
        _k, rise, cc = louder[0]
        self.assertEqual(cc, 127)
        self.assertAlmostEqual(rise, CC7_TOP_DB, delta=0.01)

    def test_in_trim_mode_more_of_them_are_louder(self):
        rows = {"sf:system/a.sf2@0:0": dict(PIANO, gain_db=16.64)}
        self.assertEqual(sc.louder_than_today(rows, engine_gain=1.0, headroom_db=0.0)[0][2], 117)
        self.assertEqual(sc.louder_than_today(rows, engine_gain=1.0, headroom_db=-9.0), [])


# --- D6 / A7: the Norm trims --------------------------------------------------------------------------

class Migration(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.run = self.tmp / "run"
        self.run.mkdir()
        self.enterContext(mock.patch.dict(os.environ, {"MPE_RUN_DIR": str(self.run)}))
        self.path = self.tmp / "norm.json"
        self.calibrated = {KEY: True}
        self.path.write_text(json.dumps({KEY: {"trim_db": -6.0}, "sf:library/Fonts/Piano.sf2@0:9": {"trim_db": 3.5}}))
        self.store = SamplerNormStore(self.path)
        self.store.calibrated = lambda key: self.calibrated.get(key, False)

    def get(self, key=KEY):
        return self.store.get_trim_db("Piano", stable_key=key)

    def file(self):
        return json.loads(self.path.read_text())

    def reports(self):
        return sorted(self.run.glob("sampler-trim-migration-*.json"))

    def test_q1_a_calibrated_presets_trim_reads_zero_after_migration(self):
        self.assertEqual(self.get(), 0.0)

    def test_the_old_value_is_kept_for_undo_as_trim_db_legacy(self):
        self.get()
        row = self.file()[KEY]
        self.assertEqual(row["trim_db_legacy"], -6.0)
        self.assertNotIn("trim_db", row)

    def test_a_preset_with_no_valid_calibration_keeps_its_trim(self):
        self.assertEqual(self.get("sf:library/Fonts/Piano.sf2@0:9"), 3.5)
        self.assertNotIn("trim_db_legacy", self.file()["sf:library/Fonts/Piano.sf2@0:9"])

    def test_it_migrates_when_the_calibration_arrives_later(self):
        key = "sf:library/Fonts/Piano.sf2@0:9"
        self.assertEqual(self.get(key), 3.5)
        self.calibrated[key] = True
        self.assertEqual(self.get(key), 0.0)
        self.assertEqual(self.file()[key]["trim_db_legacy"], 3.5)

    def test_a7_it_migrates_once_per_row_a_second_calibration_does_not_migrate_again(self):
        self.get()
        self.store.set_trim_db("Piano", -2.0, stable_key=KEY)  # the owner's trim on top of the calibration
        self.calibrated = {KEY: True}  # a re-run, a --force, a replaced file: still calibrated
        store2 = SamplerNormStore(self.path)
        store2.calibrated = lambda key: True
        self.assertEqual(store2.get_trim_db("Piano", stable_key=KEY), -2.0)
        self.assertEqual(self.file()[KEY]["trim_db_legacy"], -6.0, "the first old value is kept, not overwritten")

    def test_a_trim_set_after_the_calibration_is_never_migrated_even_with_no_legacy_to_keep(self):
        key = "sf:library/Fonts/Piano.sf2@0:42"
        self.calibrated[key] = True
        self.assertEqual(self.get(key), 0.0)  # no row: nothing to migrate
        self.store.set_trim_db("Piano", -4.0, stable_key=key)
        fresh = SamplerNormStore(self.path)
        fresh.calibrated = lambda k: True
        self.assertEqual(fresh.get_trim_db("Piano", stable_key=key), -4.0)
        self.assertNotIn("trim_db_legacy", self.file()[key])

    def test_resetting_to_zero_keeps_the_legacy_value_for_undo(self):
        self.get()
        self.store.set_trim_db("Piano", 0.0, stable_key=KEY)
        self.assertEqual(self.file()[KEY]["trim_db_legacy"], -6.0)
        self.assertEqual(self.get(), 0.0)

    def test_a7_one_log_line_per_migrated_row(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.get()
            self.get()
        lines = [ln for ln in out.getvalue().splitlines() if KEY in ln]
        self.assertEqual(len(lines), 1)
        self.assertIn("-6.0", lines[0])

    def test_a7_the_run_dir_report_lists_key_old_and_new(self):
        self.get()
        self.get("sf:library/Fonts/Piano.sf2@0:9")  # uncalibrated: not in the report
        reports = self.reports()
        self.assertEqual(len(reports), 1)
        self.assertRegex(reports[0].name, r"^sampler-trim-migration-\d{4}-\d{2}-\d{2}\.json$")
        rows = json.loads(reports[0].read_text())
        self.assertEqual(rows, [{"key": KEY, "old": -6.0, "new": 0.0}])

    def test_the_report_accumulates_across_rows_in_one_day(self):
        self.calibrated["sf:library/Fonts/Piano.sf2@0:9"] = True
        self.get()
        self.get("sf:library/Fonts/Piano.sf2@0:9")
        rows = json.loads(self.reports()[0].read_text())
        self.assertEqual({r["key"] for r in rows}, {KEY, "sf:library/Fonts/Piano.sf2@0:9"})

    def test_with_no_calibration_hook_the_store_behaves_as_before(self):
        store = SamplerNormStore(self.path)
        self.assertEqual(store.get_trim_db("Piano", stable_key=KEY), -6.0)
        self.assertEqual(self.reports(), [])

    def test_the_norm_range_is_surges_30_on_both_sides(self):
        self.assertEqual(sampler_stores.NORM_MAX_DB, 30.0)
        self.assertEqual(sampler_stores.NORM_MIN_DB, -30.0)
        self.store.set_trim_db("Piano", 99.0, stable_key="sf:x/y.sf2@0:0")
        self.assertEqual(self.store.get_trim_db("Piano", stable_key="sf:x/y.sf2@0:0"), 30.0)


class MigrationThroughTheProvider(unittest.TestCase):
    """The hook is the calibration's: a row valid under D3-D5 is what makes a
    preset calibrated."""

    def test_the_providers_store_asks_the_calibration(self):
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        font = tmp / "Piano.sf2"
        font.write_bytes(b"bytes")
        cal = sc.SamplerCalibration(tmp / "cal.json")
        with mock.patch.object(sc, "SamplerCalibration", return_value=cal):
            provider = SamplerProvider(mock.Mock(), stores=mock.Mock(norm=SamplerNormStore(tmp / "norm.json")))
        hook = provider.stores.norm.calibrated
        self.assertFalse(hook(KEY), "no row yet")
        item = {"path": str(font), "stable_key": KEY}
        self.assertFalse(provider._is_calibrated(item))


# --- A11 and the providers ------------------------------------------------------------------------------

class Protocol(unittest.TestCase):
    def test_a11_the_protocol_and_both_providers_take_the_keyword_only_headroom(self):
        import inspect
        from patch_browser.engine_provider import SurgeProvider

        for fn in (engine_provider.EngineProvider.volume_changed, SurgeProvider.volume_changed,
                   SamplerProvider.volume_changed):
            param = inspect.signature(fn).parameters.get("headroom_db")
            self.assertIsNotNone(param, fn)
            self.assertEqual(param.kind, inspect.Parameter.KEYWORD_ONLY)
            self.assertEqual(param.default, 0.0)

    def test_surge_ignores_it(self):
        from patch_browser.engine_provider import SurgeProvider

        self.assertIsNone(SurgeProvider(None, lambda p: True).volume_changed(0.0, headroom_db=-9.0))
