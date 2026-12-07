"""The Sampler calibration tool (scripts/calibrate-sampler-presets.py): the
offline render/measure harness, run against small SoundFonts built in the test.

Criteria covered: A6 (rows, D3 fields, silent preset after the fallback, gain
from `compute_gain_db_dual_anchor`), C1-C3 (the instrument controls), D2 (the
gesture, the one render-settings table, the drum-kit note, the note fallback),
D3 (key, `_fonts`, whole-file fingerprint), D5 (missing-only and --force).

Skipped, with the reason shown, where libfluidsynth or ffmpeg is absent.
"""

from __future__ import annotations

import contextlib
import ctypes.util
import importlib.util
import io
import json
import math
import os
import shutil
import struct
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests.sf2_audio_builder import Voice, make_audio_sf2

REPO_ROOT = Path(__file__).resolve().parent.parent
TOOL_PATH = REPO_ROOT / "scripts" / "calibrate-sampler-presets.py"

NEED = None
if not ctypes.util.find_library("fluidsynth"):
    NEED = "libfluidsynth is not installed"
elif not shutil.which("ffmpeg"):
    NEED = "ffmpeg is not installed"
needs_engine = unittest.skipIf(NEED is not None, NEED or "")

RATE = 48000


def load_tool():
    spec = importlib.util.spec_from_file_location("calibrate_sampler_presets", TOOL_PATH)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules["calibrate_sampler_presets"] = module
    spec.loader.exec_module(module)
    return module


VOICES = [
    Voice(0, 0, "Loud", amp=30000),
    Voice(0, 1, "Quiet", amp=7500),
    Voice(0, 2, "HighOnly", amp=20000, keys=(72, 84)),
    Voice(0, 3, "Mute", amp=0),
    Voice(128, 0, "Kit", amp=20000, keys=(36, 48)),
]


class Fixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tool = load_tool()

    def setUp(self):
        self.dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.sys_dir = self.dir / "sys"
        self.sys_dir.mkdir()
        self.font = make_audio_sf2(self.sys_dir / "Fix.sf2", VOICES)
        self.out = self.dir / "cal.json"

    def run_tool(self, *extra, roots=None):
        args = []
        for label, directory in roots or [("system", self.sys_dir)]:
            args += ["--root-label", f"{label}={directory}"]
        args += ["--out", str(self.out), "--sample-rate", str(RATE), *extra]
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = self.tool.main(args)
        return code, out.getvalue(), err.getvalue()

    def rows(self):
        return json.loads(self.out.read_text())

    @staticmethod
    def key(bank, program, font="Fix.sf2", label="system"):
        return f"sf:{label}/{font}@{bank}:{program}"


@needs_engine
class RenderSettingsTable(Fixture):
    """D2's one table, used by the tool, C4 and the CC 2 spec's T5."""

    def test_the_table_is_the_spec_table(self):
        t = self.tool
        self.assertEqual(t.REFERENCE_GAIN, 0.2)
        self.assertEqual(t.RENDER_SETTINGS, {
            "synth.gain": 0.2,
            "synth.polyphony": 16,
            "synth.reverb.active": 0,
            "synth.chorus.active": 0,
            "synth.midi-bank-select": "mma",
        })
        self.assertEqual(t.RENDER_CCS, {7: 100, 11: 127, 91: 0, 93: 0})

    def test_the_engine_actually_runs_with_the_table(self):
        r = self.tool.Renderer(RATE)
        self.addCleanup(r.close)
        got = r.settings_readback()
        self.assertEqual(got["synth.gain"], 0.2)
        self.assertEqual(got["synth.polyphony"], 16)
        self.assertEqual(got["synth.reverb.active"], 0)
        self.assertEqual(got["synth.chorus.active"], 0)
        self.assertEqual(got["synth.midi-bank-select"], "mma")
        self.assertEqual(got["synth.sample-rate"], RATE)

    def test_the_readback_reflects_what_the_tool_sets_not_the_defaults(self):
        """FluidSynth's own default gain is 0.2, so the readback above cannot
        tell a gain that was set from one that never was. A non-default probe
        can: if the tool sets nothing, this reads 0.2."""
        t = self.tool
        with mock.patch.dict(t.RENDER_SETTINGS, {"synth.gain": 0.5, "synth.polyphony": 7}):
            r = t.Renderer(RATE)
            self.addCleanup(r.close)
            got = r.settings_readback()
        self.assertAlmostEqual(got["synth.gain"], 0.5, places=6)
        self.assertEqual(got["synth.polyphony"], 7)

    def test_the_controllers_are_sent_before_the_note(self):
        r = self.tool.Renderer(RATE)
        self.addCleanup(r.close)
        r.load_font(self.font)
        sent = []
        with mock.patch.object(r, "cc", side_effect=lambda ch, n, v: sent.append((n, v))):
            r.render_wav(self.dir / "a.wav", 0, 0, 60, 127, 1.5)
        self.assertEqual(sorted(sent), [(7, 100), (11, 127), (91, 0), (93, 0)])

    def test_a_breath_preset_gets_cc2_and_a_normal_one_does_not(self):
        r = self.tool.Renderer(RATE)
        self.addCleanup(r.close)
        r.load_font(self.font)
        sent = []
        with mock.patch.object(r, "cc", side_effect=lambda ch, n, v: sent.append((n, v))):
            r.render_wav(self.dir / "a.wav", 0, 0, 60, 127, 1.5, breath_cc2=64)
            self.assertIn((2, 64), sent)
            sent.clear()
            r.render_wav(self.dir / "b.wav", 0, 0, 60, 127, 1.5)
            self.assertNotIn(2, [n for n, _ in sent])


@needs_engine
class Gesture(Fixture):
    def setUp(self):
        super().setUp()
        self.r = self.tool.Renderer(RATE)
        self.addCleanup(self.r.close)
        self.r.load_font(self.font)

    def samples(self, wav):
        data = Path(wav).read_bytes()
        fmt, channels, rate, _, _, bits = struct.unpack("<HHIIHH", data[20:36])
        self.assertEqual((fmt, channels, rate, bits), (3, 2, RATE, 32), "32-bit float stereo WAV")
        body = data[data.index(b"data") + 8:]
        return struct.unpack(f"<{len(body) // 4}f", body)

    def test_the_file_is_surges_capture_window_in_float(self):
        """P2-2 (ruling 2026-12-06): the window is Surge's anchor capture, read
        from Surge's script: 2.5 s in all, the note at 0.40 s (ffmpeg's 0.15 s
        head start plus the 0.25 s pre-roll), so a 1.5 s hold leaves 0.6 s."""
        surge = self.tool._surge
        self.assertEqual(surge.ANCHOR_GESTURE_SECONDS, 2.5)
        wav = self.dir / "a.wav"
        self.r.render_wav(wav, 0, 0, 60, 127, 1.5)
        frames = len(self.samples(wav)) // 2
        self.assertEqual(frames, round(RATE * surge.ANCHOR_GESTURE_SECONDS))
        self.assertEqual(frames, round(RATE * 2.5))
        self.assertEqual(self.tool.LEAD_S, 0.15 + 0.25)

    def test_the_preroll_is_silent_and_the_note_follows_it(self):
        wav = self.dir / "a.wav"
        self.r.render_wav(wav, 0, 0, 60, 127, 1.5)
        s = self.samples(wav)
        pre = round(RATE * 0.40)
        self.assertEqual(max(abs(x) for x in s[: 2 * pre]), 0.0)
        self.assertGreater(max(abs(x) for x in s[2 * pre: 2 * (pre + 4800)]), 0.01)

    def test_the_anchors_are_vel127_hold_1_5_and_vel80_hold_1_7(self):
        self.assertEqual(self.tool.ANCHORS["strike"], (127, 1.5))
        self.assertEqual(self.tool.ANCHORS["sustain"], (80, 1.7))
        self.assertEqual(self.tool.LEAD_S, self._surge_lead())

    def _surge_lead(self):
        surge = self.tool._surge
        return surge.CAPTURE_START_DELAY_SECONDS + surge.ANCHOR_PRE_ROLL_SECONDS

    def test_a_note_is_released_at_its_hold_time(self):
        """The fixture sample loops, so only the note-off ends the sound. A short
        hold must leave a quiet tail; the hold is what the argument sets."""
        short, long_ = self.dir / "s.wav", self.dir / "l.wav"
        self.r.render_wav(short, 0, 0, 60, 127, 0.5)
        self.r.render_wav(long_, 0, 0, 60, 127, 1.5)
        tail = slice(2 * round(RATE * 1.0), 2 * round(RATE * 1.5))
        self.assertLess(max(abs(x) for x in self.samples(short)[tail]), 0.001)
        self.assertGreater(max(abs(x) for x in self.samples(long_)[tail]), 0.01)

    def test_a_render_leaves_nothing_behind_for_the_next(self):
        """Voices of the last render must not leak into the next preset's file."""
        self.r.render_wav(self.dir / "a.wav", 0, 0, 60, 127, 1.5)
        silent = self.dir / "b.wav"
        self.r.render_wav(silent, 0, 3, 60, 127, 1.5)
        self.assertEqual(max(abs(x) for x in self.samples(silent)), 0.0)

    def test_repeated_renders_are_byte_identical_and_match_a_fresh_engine(self):
        """FluidSynth renders in 64-frame blocks and a note starts at a block
        boundary, so a render that leaves the engine mid-block shifts the next
        one. Found on the real FluidR3 piano (the repeat read 0.01 LUFS apart,
        C3): every call must be a whole number of blocks."""
        made = []
        for i in range(4):
            wav = self.dir / f"r{i}.wav"
            self.r.render_wav(wav, 0, 0, 60, 127, 1.5)
            made.append(wav.read_bytes())
        fresh = self.tool.Renderer(RATE)
        self.addCleanup(fresh.close)
        fresh.load_font(self.font)
        fresh.render_wav(self.dir / "f.wav", 0, 0, 60, 127, 1.5)
        made.append((self.dir / "f.wav").read_bytes())
        self.assertEqual(len(set(made)), 1)

    def test_a_render_does_not_depend_on_the_preset_rendered_before_it(self):
        self.r.render_wav(self.dir / "a.wav", 0, 0, 60, 127, 1.5)
        self.r.render_wav(self.dir / "m.wav", 0, 1, 60, 127, 1.5)
        self.r.render_wav(self.dir / "b.wav", 0, 0, 60, 127, 1.5)
        self.assertEqual((self.dir / "a.wav").read_bytes(), (self.dir / "b.wav").read_bytes())

    def test_strike_reads_louder_than_sustain(self):
        a, b = self.dir / "a.wav", self.dir / "b.wav"
        self.r.render_wav(a, 0, 0, 60, 127, 1.5)
        self.r.render_wav(b, 0, 0, 60, 80, 1.7)
        self.assertGreater(self.tool.measure_wav(a)[0], self.tool.measure_wav(b)[0])

    def test_no_font_loaded_halts_the_run(self):
        bare = self.tool.Renderer(RATE)
        self.addCleanup(bare.close)
        with self.assertRaises(self.tool.InstrumentError):
            bare.render_wav(self.dir / "x.wav", 0, 0, 60, 127, 1.5)

    def test_a_preset_the_font_does_not_have_halts_the_run(self):
        with self.assertRaises(self.tool.InstrumentError):
            self.r.render_wav(self.dir / "x.wav", 0, 99, 60, 127, 1.5)

    def test_a_font_that_will_not_load_halts_the_run(self):
        junk = self.dir / "junk.sf2"
        junk.write_bytes(b"not a font")
        with self.assertRaises(self.tool.InstrumentError):
            self.r.load_font(junk)

    def test_a_note_outside_every_key_range_reads_as_silent(self):
        wav = self.dir / "a.wav"
        self.r.render_wav(wav, 0, 2, 60, 127, 1.5)
        lufs, peak = self.tool.measure_wav(wav)
        self.assertTrue(self.tool.is_silent(lufs, peak))

    def test_a_sounding_note_is_not_silent(self):
        wav = self.dir / "a.wav"
        self.r.render_wav(wav, 0, 0, 60, 127, 1.5)
        self.assertFalse(self.tool.is_silent(*self.tool.measure_wav(wav)))


class SharedWithSurge(unittest.TestCase):
    """Never a copy: the gain function and the targets are Surge's own objects."""

    def test_gain_and_targets_are_imported_not_copied(self):
        from patch_browser import patch_normalization as pn

        tool = load_tool()
        self.assertIs(tool.compute_gain_db_dual_anchor, pn.compute_gain_db_dual_anchor)
        self.assertEqual((tool.TARGET_LUFS, tool.SAFE_PEAK_DBTP), (pn.TARGET_LUFS, pn.SAFE_PEAK_DBTP))
        self.assertEqual(tool.CAL_PATH, "fluid-cc7-v1")

    def test_the_meter_and_the_silence_floor_are_surges(self):
        tool = load_tool()
        self.assertEqual(tool.MIN_VALID_TRUE_PEAK_DBTP, -45.0)
        self.assertTrue(tool.is_silent(-70.0, -50.0))
        self.assertFalse(tool.is_silent(-47.0, -29.0), "quiet but real is not silent")
        self.assertTrue(tool.is_silent(float("-inf"), float("-inf")))


class Fallback(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tool = load_tool()

    def test_middle_of_one_range(self):
        self.assertEqual(self.tool.fallback_note([(72, 84)]), 78)

    def test_middle_of_the_union_of_zones(self):
        note = self.tool.fallback_note([(36, 48), (60, 72)])
        self.assertTrue(36 <= note <= 48 or 60 <= note <= 72, "never a key no zone covers")
        self.assertLessEqual(abs(note - 54), 6)

    def test_no_zones_has_no_note(self):
        self.assertIsNone(self.tool.fallback_note([]))


@needs_engine
class KeyRanges(Fixture):
    def test_ranges_are_read_from_the_font_as_preset_and_instrument_intersect(self):
        ranges = self.tool.read_key_ranges(self.font)
        self.assertEqual(ranges[(0, 2)], [(72, 84)])
        self.assertEqual(ranges[(128, 0)], [(36, 48)])
        self.assertEqual(ranges[(0, 0)], [(0, 127)])


@needs_engine
class Rows(Fixture):
    def test_a_run_writes_the_d3_rows_and_fonts(self):
        code, _, err = self.run_tool()
        self.assertEqual(code, 0, err)
        data = self.rows()
        row = data[self.key(0, 0)]
        self.assertEqual(set(row), {"cal_path", "gain_db", "lufs_unity", "true_peak_unity_dbtp", "note", "breath_cc2",
                           "velocity"})
        self.assertEqual(row["velocity"], {"strike": 127, "sustain": 80})
        self.assertEqual(row["cal_path"], "fluid-cc7-v1")
        self.assertEqual(set(row["lufs_unity"]), {"strike", "sustain"})
        self.assertEqual(set(row["true_peak_unity_dbtp"]), {"strike", "sustain"})
        self.assertEqual(row["note"], 60)
        self.assertIsNone(row["breath_cc2"])
        font = data["_fonts"]["system/Fix.sf2"]
        self.assertEqual(set(font), {"fingerprint", "size", "presets", "fluidsynth_version", "render_gain",
                                     "sample_rate", "measured_at", "tool_version"})
        self.assertEqual(font["size"], self.font.stat().st_size)
        self.assertEqual(font["presets"], len(VOICES))
        self.assertEqual(font["render_gain"], 0.2)
        self.assertEqual(font["sample_rate"], RATE)
        self.assertEqual(font["tool_version"], 1)
        self.assertRegex(font["measured_at"], r"^\d{4}-\d\d-\d\d")
        self.assertRegex(font["fluidsynth_version"], r"^\d+\.\d+\.\d+")

    def test_gain_is_the_dual_anchor_formula_on_the_readings(self):
        from patch_browser.patch_normalization import compute_gain_db_dual_anchor

        self.run_tool()
        row = self.rows()[self.key(0, 0)]
        expect = compute_gain_db_dual_anchor(
            row["lufs_unity"]["strike"], row["true_peak_unity_dbtp"]["strike"],
            row["lufs_unity"]["sustain"], row["true_peak_unity_dbtp"]["sustain"])
        self.assertAlmostEqual(row["gain_db"], expect, delta=0.011)

    def test_a_preset_half_as_loud_needs_about_twelve_db_more(self):
        self.run_tool()
        d = self.rows()
        delta = d[self.key(0, 1)]["gain_db"] - d[self.key(0, 0)]["gain_db"]
        self.assertAlmostEqual(delta, 12.04, delta=0.25)

    def test_readings_are_at_the_reference_unity(self):
        """The unity readings are what the render read, not gain-adjusted."""
        self.run_tool()
        row = self.rows()[self.key(0, 0)]
        self.assertLess(row["lufs_unity"]["strike"], -10)
        self.assertGreaterEqual(row["lufs_unity"]["strike"], row["lufs_unity"]["sustain"])

    def test_the_key_is_the_catalogs_stable_key(self):
        from patch_browser.sampler_items import preset_key

        self.run_tool()
        self.assertIn(preset_key("system", "Fix.sf2", 0, 0), self.rows())

    def test_a_font_in_a_subfolder_keeps_its_relative_path_in_the_key(self):
        sub = self.sys_dir / "deep"
        sub.mkdir()
        make_audio_sf2(sub / "In.sf2", VOICES[:1])
        self.run_tool()
        self.assertIn("sf:system/deep/In.sf2@0:0", self.rows())
        self.assertIn("system/deep/In.sf2", self.rows()["_fonts"])

    def test_two_roots_with_one_font_name_do_not_share_keys(self):
        other = self.dir / "lib"
        other.mkdir()
        make_audio_sf2(other / "Fix.sf2", VOICES[:1])
        self.run_tool(roots=[("system", self.sys_dir), ("library", other)])
        d = self.rows()
        self.assertIn(self.key(0, 0), d)
        self.assertIn(self.key(0, 0, label="library"), d)

    def test_a_symlink_to_a_font_is_not_measured_twice(self):
        """One entry per real file, the first found, as the catalog lists
        them (`engine_slots.list_soundfonts`): the system directory holds
        default-GM.sf2 as a link to FluidR3."""
        (self.sys_dir / "zz-alias.sf2").symlink_to(self.font)
        self.run_tool()
        d = self.rows()
        self.assertNotIn("system/zz-alias.sf2", d["_fonts"])
        self.assertEqual([k for k in d if k.startswith("sf:system/zz-alias")], [])
        self.assertIn(self.key(0, 0), d)

    def test_the_output_path_is_an_argument(self):
        elsewhere = self.dir / "a" / "b" / "mine.json"
        elsewhere.parent.mkdir(parents=True)
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = self.tool.main(["--root-label", f"system={self.sys_dir}", "--out", str(elsewhere),
                                   "--sample-rate", str(RATE)])
        self.assertEqual(code, 0)
        self.assertTrue(elsewhere.is_file())

    def test_the_file_is_written_whole_or_not_at_all(self):
        self.run_tool()
        self.assertEqual([p.name for p in self.dir.glob("cal.json*")], ["cal.json"])

    def test_the_target_is_replaced_by_rename_never_written_in_place(self):
        """At the instant of the rename the old target is untouched and the new
        file is already whole, valid JSON: a reader sees one or the other."""
        self.out.write_text('{"old": true}\n')
        seen = {}
        real = os.replace

        def spy(src, dst):
            seen["target_before"] = Path(dst).read_text()
            seen["new_parsed"] = json.loads(Path(src).read_text())
            return real(src, dst)

        with mock.patch.object(self.tool.os, "replace", side_effect=spy):
            self.tool._write_atomic(self.out, {"new": 1})
        self.assertEqual(seen["target_before"], '{"old": true}\n')
        self.assertEqual(seen["new_parsed"], {"new": 1})
        self.assertEqual(json.loads(self.out.read_text()), {"new": 1})

    def test_a_write_that_dies_midway_leaves_the_old_file_and_no_litter(self):
        self.out.write_text('{"old": true}\n')

        def dies(data, f, **kw):
            f.write('{"half": ')
            raise OSError("disk full")

        with mock.patch.object(self.tool.json, "dump", side_effect=dies):
            with self.assertRaises(OSError):
                self.tool._write_atomic(self.out, {"new": 1})
        self.assertEqual(self.out.read_text(), '{"old": true}\n')
        self.assertEqual([p.name for p in self.dir.glob("cal.json*")], ["cal.json"])

    def test_the_file_is_readable_by_others_whatever_the_umask(self):
        old = os.umask(0o077)
        try:
            self.tool._write_atomic(self.out, {"a": 1})
        finally:
            os.umask(old)
        self.assertEqual(self.out.stat().st_mode & 0o777, 0o644)
        self.tool._write_atomic(self.out, {"a": 2})  # replacing keeps it 0644
        self.assertEqual(self.out.stat().st_mode & 0o777, 0o644)


@needs_engine
class DrumKitsAndFallback(Fixture):
    def test_a_drum_kit_is_measured_at_note_38(self):
        self.run_tool()
        row = self.rows()[self.key(128, 0)]
        self.assertEqual(row["note"], 38)
        self.assertNotIn("unmeasurable", row)

    def test_melodic_presets_use_note_60(self):
        self.run_tool()
        self.assertEqual(self.rows()[self.key(0, 1)]["note"], 60)

    def test_a_preset_silent_at_60_is_measured_at_the_middle_of_its_zones(self):
        self.run_tool()
        row = self.rows()[self.key(0, 2)]
        self.assertEqual(row["note"], 78)
        self.assertNotIn("unmeasurable", row)
        self.assertTrue(math.isfinite(row["gain_db"]))

    def test_a_preset_silent_there_too_is_unmeasurable_never_a_number(self):
        self.run_tool()
        row = self.rows()[self.key(0, 3)]
        self.assertIs(row["unmeasurable"], True)
        self.assertNotIn("gain_db", row)
        self.assertEqual(row["cal_path"], "fluid-cc7-v1")

    def test_a_real_strike_with_a_sustain_under_the_floor_is_measured(self):
        """Breath Noise and Howling Winds in GeneralUser: the strike reads about
        -39 dBTP and the softer sustain anchor falls under the -45 floor. That
        is a quiet preset (the pilot's +22 dB), not silence."""
        quiet = self.dir / "quiet"
        quiet.mkdir()
        make_audio_sf2(quiet / "Q.sf2", [Voice(0, 0, "Faint", amp=3600)])
        self.run_tool(roots=[("system", quiet)])
        row = self.rows()["sf:system/Q.sf2@0:0"]
        self.assertNotIn("unmeasurable", row)
        self.assertGreater(row["true_peak_unity_dbtp"]["strike"], -45.0)
        self.assertLess(row["true_peak_unity_dbtp"]["sustain"], -45.0)
        self.assertEqual(row["note"], 60)

    def _one_font(self, name, *voices):
        d = self.dir / name
        d.mkdir()
        make_audio_sf2(d / "V.sf2", list(voices))
        self.run_tool(roots=[("system", d)])
        return self.rows()

    def test_a_preset_with_no_zone_at_velocity_80_is_measured_at_one_it_covers(self):
        """P2-2/P2-1: HardOnly sounds only at velocity 100-127. Its sustain
        anchor at 80 is silent; the preset is not. Measured at note 60 (not the
        fallback), the velocity used is recorded."""
        rows = self._one_font("hard", Voice(0, 0, "Normal"),
                              Voice(0, 1, "HardOnly", vel=(100, 127)))
        row = rows["sf:system/V.sf2@0:1"]
        self.assertNotIn("unmeasurable", row)
        self.assertEqual(row["note"], 60)
        self.assertEqual(row["velocity"]["strike"], 127)
        self.assertGreaterEqual(row["velocity"]["sustain"], 100)
        self.assertTrue(math.isfinite(row["gain_db"]))
        self.assertEqual(rows["sf:system/V.sf2@0:0"]["velocity"], {"strike": 127, "sustain": 80})

    def test_a_preset_with_no_zone_at_velocity_127_is_measured_at_one_it_covers(self):
        rows = self._one_font("soft", Voice(0, 0, "SoftOnly", vel=(1, 90)))
        row = rows["sf:system/V.sf2@0:0"]
        self.assertNotIn("unmeasurable", row)
        self.assertEqual(row["note"], 60)
        self.assertLessEqual(row["velocity"]["strike"], 90)
        self.assertTrue(math.isfinite(row["gain_db"]))

    def test_a_preset_silent_at_every_velocity_is_still_unmeasurable_never_a_number(self):
        rows = self._one_font("mute", Voice(0, 0, "Mute", amp=0))
        row = rows["sf:system/V.sf2@0:0"]
        self.assertIs(row["unmeasurable"], True)
        self.assertNotIn("gain_db", row)

    def test_unmeasurable_presets_do_not_fail_the_run_and_the_report_lists_them(self):
        code, out, _ = self.run_tool()
        self.assertEqual(code, 0)
        self.assertIn("unmeasurable", out)
        self.assertIn("Mute", out)

    def test_a9_the_run_prints_every_preset_that_plays_louder_than_today_with_its_rise(self):
        from patch_browser import sampler_calibration as sc

        quiet = self.dir / "quiet"
        quiet.mkdir()
        make_audio_sf2(quiet / "Q.sf2", [Voice(0, 0, "Whisper", amp=2000), Voice(0, 1, "Loud", amp=30000)])
        code, out, err = self.run_tool(roots=[("system", quiet)])
        self.assertEqual(code, 0, err)
        louder = sc.louder_than_today(self.rows(), engine_gain=1.0, headroom_db=-9.0)
        self.assertEqual([k for k, _r, _c in louder], ["sf:system/Q.sf2@0:0"], "the fixture has one that does")
        self.assertIn("louder than today", out)
        line = next(ln for ln in out.splitlines() if "Q.sf2@0:0" in ln)
        self.assertIn("CC 7", line)
        self.assertNotIn("Q.sf2@0:1", "\n".join(ln for ln in out.splitlines() if "louder" in ln or "CC 7" in ln))

    def test_a_kit_silent_at_38_falls_back_to_its_own_range(self):
        far = self.dir / "kit"
        far.mkdir()
        make_audio_sf2(far / "K.sf2", [Voice(128, 0, "Kit2", amp=20000, keys=(50, 60))])
        self.run_tool(roots=[("system", far)])
        self.assertEqual(self.rows()["sf:system/K.sf2@128:0"]["note"], 55)


@needs_engine
class Fingerprint(Fixture):
    def test_it_is_the_sha256_of_the_whole_file(self):
        import hashlib

        self.assertEqual(self.tool.font_fingerprint(self.font),
                         "sha256:" + hashlib.sha256(self.font.read_bytes()).hexdigest())

    def test_a_same_length_sample_edit_changes_it(self):
        before = self.tool.font_fingerprint(self.font)
        data = bytearray(self.font.read_bytes())
        data[data.index(b"smpl") + 400] ^= 0x7F
        self.font.write_bytes(bytes(data))
        self.assertEqual(len(data), self.font.stat().st_size)
        self.assertNotEqual(self.tool.font_fingerprint(self.font), before)

    def test_the_row_carries_the_fingerprint(self):
        self.run_tool()
        self.assertEqual(self.rows()["_fonts"]["system/Fix.sf2"]["fingerprint"],
                         self.tool.font_fingerprint(self.font))


@needs_engine
class MissingOnly(Fixture):
    def count_measures(self, *extra, **kw):
        real = self.tool.measure_preset
        seen = []

        def spy(renderer, bank, program, *a, **k):
            seen.append((bank, program))
            return real(renderer, bank, program, *a, **k)

        with mock.patch.object(self.tool, "measure_preset", side_effect=spy):
            code, out, err = self.run_tool(*extra, **kw)
        self.assertEqual(code, 0, err)
        return seen

    def test_a_second_run_measures_only_what_is_unmeasurable(self):
        self.run_tool()
        self.assertEqual(self.count_measures(), [(0, 3)])

    def test_missing_rows_are_measured_and_measured_ones_kept(self):
        self.run_tool()
        d = self.rows()
        kept = dict(d[self.key(0, 1)])
        del d[self.key(0, 0)]
        self.out.write_text(json.dumps(d))
        self.assertEqual(sorted(self.count_measures()), [(0, 0), (0, 3)])
        self.assertEqual(self.rows()[self.key(0, 1)], kept)

    def test_force_measures_everything(self):
        self.run_tool()
        self.assertEqual(len(self.count_measures("--force")), len(VOICES))

    def test_a_changed_font_is_measured_whole_and_old_rows_are_dropped(self):
        self.run_tool()
        d = self.rows()
        d[self.key(9, 9)] = {"cal_path": "fluid-cc7-v1", "gain_db": 1.0, "lufs_unity": {}, "true_peak_unity_dbtp": {},
                             "note": 60, "breath_cc2": None}
        self.out.write_text(json.dumps(d))
        make_audio_sf2(self.font, VOICES[:2] + [Voice(0, 3, "Mute", amp=0)])
        seen = self.count_measures()
        self.assertEqual(sorted(seen), [(0, 0), (0, 1), (0, 3)])
        self.assertNotIn(self.key(9, 9), self.rows())
        self.assertNotIn(self.key(128, 0), self.rows(), "a preset the new font lacks is gone")

    def test_a_row_with_a_stale_breath_cc2_is_measured_again(self):
        self.run_tool()
        calls = []

        def breath(font_key, preset):
            return 64 if (preset.bank, preset.program) == (0, 1) else None

        real = self.tool.measure_preset

        def spy(renderer, bank, program, *a, **k):
            calls.append((bank, program, k.get("breath_cc2")))
            return real(renderer, bank, program, *a, **k)

        with mock.patch.object(self.tool, "measure_preset", side_effect=spy):
            code = self.tool.calibrate(
                roots=[("system", self.sys_dir)], out=self.out, sample_rate=RATE,
                breath_cc2_for=breath, log=lambda *_: None)
        self.assertEqual(code, 0)
        self.assertEqual(sorted(calls), [(0, 1, 64), (0, 3, None)])
        self.assertEqual(self.rows()[self.key(0, 1)]["breath_cc2"], 64)

    def test_a_breath_status_mismatch_is_stale_both_ways(self):
        self.run_tool()
        calls = []
        real = self.tool.measure_preset

        def spy(renderer, bank, program, *a, **k):
            calls.append((bank, program))
            return real(renderer, bank, program, *a, **k)

        with mock.patch.object(self.tool, "measure_preset", side_effect=spy):
            self.tool.calibrate(roots=[("system", self.sys_dir)], out=self.out, sample_rate=RATE,
                                breath_cc2_for=lambda k, p: 64 if p.program == 1 else None, log=lambda *_: None)
            calls.clear()
            self.tool.calibrate(roots=[("system", self.sys_dir)], out=self.out, sample_rate=RATE,
                                breath_cc2_for=lambda k, p: None, log=lambda *_: None)
        self.assertEqual(sorted(calls), [(0, 1), (0, 3)], "no longer a breath preset: measured again")

    def test_a_different_sample_rate_or_engine_version_measures_the_font_again(self):
        """`_fonts` records one rate and one version per font, so rows taken
        under another are not mixed in: the whole font is measured again."""
        self.run_tool()
        code, out, err = self.run_tool("--dry-run")
        self.assertIn("1 to measure", out)
        d = self.rows()
        d["_fonts"]["system/Fix.sf2"]["fluidsynth_version"] = "0.0.1"
        self.out.write_text(json.dumps(d))
        _, out, _ = self.run_tool("--dry-run")
        self.assertIn(f"{len(VOICES)} to measure", out)
        self.run_tool()
        self.assertNotEqual(self.rows()["_fonts"]["system/Fix.sf2"]["fluidsynth_version"], "0.0.1")
        args = ["--root-label", f"system={self.sys_dir}", "--out", str(self.out), "--sample-rate", "44100",
                "--dry-run"]
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.tool.main(args)
        self.assertIn(f"{len(VOICES)} to measure", out.getvalue())

    def test_only_limits_the_fonts(self):
        other = self.sys_dir / "Other.sf2"
        make_audio_sf2(other, VOICES[:1])
        self.run_tool("--only", "Other.sf2")
        d = self.rows()
        self.assertIn("sf:system/Other.sf2@0:0", d)
        self.assertNotIn(self.key(0, 0), d)

    def test_fonts_not_in_this_run_keep_their_rows(self):
        self.run_tool()
        other = self.dir / "other"
        other.mkdir()
        make_audio_sf2(other / "O.sf2", VOICES[:1])
        self.run_tool(roots=[("library", other)])
        d = self.rows()
        self.assertIn(self.key(0, 0), d)
        self.assertIn("sf:library/O.sf2@0:0", d)
        self.assertIn("system/Fix.sf2", d["_fonts"])


@needs_engine
class DryRun(Fixture):
    def test_it_reports_count_and_estimate_and_renders_nothing(self):
        with mock.patch.object(self.tool, "measure_preset") as measure:
            code, out, _ = self.run_tool("--dry-run")
        self.assertEqual(code, 0)
        measure.assert_not_called()
        self.assertFalse(self.out.exists())
        self.assertIn(f"{len(VOICES)} presets", out)
        self.assertRegex(out, r"estimate")

    def test_it_counts_only_what_would_be_measured(self):
        self.run_tool()
        _, out, _ = self.run_tool("--dry-run")
        self.assertIn("1 to measure", out)


@needs_engine
class ImpossibleReadings(Fixture):
    """Halts: a sustain louder than the strike by more than 6 dB, a true peak
    below the integrated LUFS, a gain outside +-40 dB."""

    def run_with_readings(self, readings):
        """`readings` map (note-independent) call order -> (lufs, peak) pairs
        for preset (0, 0); every other preset reads normally."""
        real = self.tool.measure_wav
        queue = list(readings)

        def fake(path):
            if Path(path).name.startswith("0_0_") and queue:
                return queue.pop(0)
            return real(path)

        with mock.patch.object(self.tool, "measure_wav", side_effect=fake):
            return self.run_tool()

    def test_sustain_more_than_6_db_above_strike_halts_that_preset(self):
        code, _, err = self.run_with_readings([(-30.0, -20.0), (-23.0, -14.0)])
        self.assertNotEqual(code, 0)
        self.assertIn("sustain", err)
        self.assertNotIn(self.key(0, 0), self.rows())
        self.assertIn(self.key(0, 1), self.rows(), "the other rows are still written")

    def test_sustain_6_db_above_is_the_limit_and_allowed(self):
        code, _, err = self.run_with_readings([(-30.0, -20.0), (-24.0, -16.0)])
        self.assertEqual(code, 0, err)

    def test_a_true_peak_below_the_lufs_halts(self):
        code, _, err = self.run_with_readings([(-30.0, -35.0), (-32.0, -25.0)])
        self.assertNotEqual(code, 0)
        self.assertIn("true peak", err)
        self.assertNotIn(self.key(0, 0), self.rows())

    def test_a_gain_outside_40_db_halts(self):
        code, _, err = self.run_with_readings([(-70.0, -44.0), (-70.0, -44.0)])
        self.assertNotEqual(code, 0)
        self.assertIn("40 dB", err)
        self.assertNotIn(self.key(0, 0), self.rows())

    def test_a_cut_past_40_db_halts_too(self):
        code, _, err = self.run_with_readings([(30.0, 35.0), (30.0, 35.0)])
        self.assertNotEqual(code, 0)
        self.assertIn("40 dB", err)


@needs_engine
class Controls(Fixture):
    def reference(self):
        return self.font, 0, 0

    def run_controls(self):
        r = self.tool.Renderer(RATE)
        self.addCleanup(r.close)
        r.load_font(self.font)
        return self.tool.run_controls(r, self.font, 0, 0, self.dir)

    def test_all_three_pass_on_the_fixture(self):
        results = self.run_controls()
        self.assertEqual([c.name for c in results], ["C1", "C2", "C3"])
        for c in results:
            self.assertTrue(c.passed, f"{c.name}: {c.detail}")

    def test_c1_reads_the_cc7_law_on_lufs_and_peak(self):
        c1 = self.run_controls()[0]
        self.assertAlmostEqual(c1.values["lufs_delta"], 7.75, delta=0.3)
        self.assertAlmostEqual(c1.values["peak_delta"], 7.75, delta=0.3)

    def test_c1_fails_when_the_law_is_not_what_the_spec_says(self):
        real = self.tool.measure_wav
        calls = []

        def fake(path):
            lufs, peak = real(path)
            calls.append(path)
            return (lufs, peak) if len(calls) % 2 else (lufs + 3.0, peak + 3.0)

        with mock.patch.object(self.tool, "measure_wav", side_effect=fake):
            results = self.run_controls()
        self.assertFalse(results[0].passed)

    def test_c2_fails_if_a_note_outside_the_ranges_still_reads_as_a_number(self):
        with mock.patch.object(self.tool, "is_silent", return_value=False):
            results = self.run_controls()
        self.assertFalse(results[1].passed)

    def test_c3_fails_if_a_repeat_reads_differently(self):
        real = self.tool.measure_wav

        def fake(path):
            lufs, peak = real(path)
            return (lufs + (0.01 if Path(path).name == "control_c3b.wav" else 0.0), peak)

        with mock.patch.object(self.tool, "measure_wav", side_effect=fake):
            results = self.run_controls()
        self.assertFalse(results[2].passed)

    def test_failing_controls_halt_before_any_measuring_and_write_nothing(self):
        failing = self.tool.ControlResult("C1", False, "forced", {})
        with mock.patch.object(self.tool, "run_controls", return_value=[failing]), \
                mock.patch.object(self.tool, "measure_preset") as measure:
            code, out, err = self.run_tool("--controls")
        self.assertNotEqual(code, 0)
        measure.assert_not_called()
        self.assertFalse(self.out.exists())
        self.assertIn("C1", err + out)

    def test_passing_controls_go_on_to_measure(self):
        code, out, err = self.run_tool("--controls")
        self.assertEqual(code, 0, err)
        self.assertTrue(self.out.exists())
        self.assertIn("C1", out)

    def test_without_the_flag_controls_do_not_run(self):
        with mock.patch.object(self.tool, "run_controls") as controls:
            self.run_tool()
        controls.assert_not_called()


@needs_engine
class BreathDetector(Fixture):
    """CC 2 spec D1 wired into the tool: breath presets (per the detector) are
    measured at the router's BREATH_FIXED and record it in `breath_cc2`; every
    other preset gets no CC 2 and records null."""

    BREATH = frozenset({(0, 1)})

    def measures(self, *extra, breath=BREATH):
        real = self.tool.measure_preset
        seen = []

        def spy(renderer, bank, program, *a, **k):
            seen.append((bank, program, k.get("breath_cc2")))
            return real(renderer, bank, program, *a, **k)

        with mock.patch.object(self.tool, "read_breath_presets", return_value=breath), \
                mock.patch.object(self.tool, "measure_preset", side_effect=spy):
            code, out, err = self.run_tool(*extra)
        return code, sorted(seen), err

    def test_the_level_is_the_routers_constant_by_import(self):
        sys.path.insert(0, str(REPO_ROOT / "scripts"))
        import midi_router
        self.assertEqual(self.tool.BREATH_FIXED, midi_router.BREATH_FIXED)
        self.assertEqual(self.tool.build_parser().get_default("breath_fixed"), midi_router.BREATH_FIXED)

    def test_a_breath_preset_is_measured_at_breath_fixed_and_a_normal_one_without_cc2(self):
        code, seen, err = self.measures()
        self.assertEqual(code, 0, err)
        fixed = self.tool.BREATH_FIXED
        self.assertEqual(seen, [(0, 0, None), (0, 1, fixed), (0, 2, None), (0, 3, None), (128, 0, None)])
        rows = self.rows()
        self.assertEqual(rows[self.key(0, 1)]["breath_cc2"], fixed)
        for bank, program in [(0, 0), (0, 2), (128, 0)]:
            self.assertIsNone(rows[self.key(bank, program)]["breath_cc2"])

    def test_the_flag_overrides_the_level(self):
        code, seen, err = self.measures("--breath-fixed", "77")
        self.assertEqual(code, 0, err)
        self.assertIn((0, 1, 77), seen)
        self.assertNotIn("no expression-preset detector", err)
        self.assertEqual(self.rows()[self.key(0, 1)]["breath_cc2"], 77)

    def test_a_changed_breath_fixed_measures_only_the_breath_rows_again(self):
        self.measures()
        code, seen, err = self.measures("--breath-fixed", str(self.tool.BREATH_FIXED - 10))
        self.assertEqual(code, 0, err)
        self.assertEqual(seen, [(0, 1, self.tool.BREATH_FIXED - 10), (0, 3, None)],
                         "the breath row is stale; the mute preset is unmeasurable and always retried")

    def test_an_unchanged_breath_fixed_measures_nothing_new(self):
        self.measures()
        _, seen, _ = self.measures()
        self.assertEqual(seen, [(0, 3, None)])

    def test_a_font_the_detector_cannot_read_halts(self):
        """read_presets read it, so a detector that cannot is broken: halt
        rather than record a breath preset as normal (an in-band failure)."""
        code, seen, err = self.measures(breath=None)
        self.assertEqual(code, self.tool.EXIT_INSTRUMENT)
        self.assertEqual(seen, [])
        self.assertIn("breath", err)

    def test_an_out_of_range_level_is_refused(self):
        for bad in ("-1", "128"):
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), \
                    self.assertRaises(SystemExit) as raised:
                self.run_tool("--breath-fixed", bad)
            self.assertNotEqual(raised.exception.code, 0)


class Cli(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tool = load_tool()

    def run_main(self, args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), \
                self.assertRaises(SystemExit) as raised:
            self.tool.main(args)
        return raised.exception.code, err.getvalue()

    def test_a_root_label_without_a_directory_is_refused(self):
        code, err = self.run_main(["--root-label", "nodir", "--out", "x.json", "--sample-rate", "48000"])
        self.assertNotEqual(code, 0)

    def test_the_sample_rate_and_out_are_required(self):
        code, _ = self.run_main(["--root-label", "a=/tmp"])
        self.assertNotEqual(code, 0)


if __name__ == "__main__":
    unittest.main()
