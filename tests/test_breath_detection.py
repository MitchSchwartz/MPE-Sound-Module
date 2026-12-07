"""Which SoundFont presets take their level or filter from CC 2 (breath):
the detector the Sampler's pressure-to-CC 2 mode is decided by."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from patch_browser import soundfont_presets as sp
from tests.sf2_builder import cc_source, make_sf2, make_sf2_with_mods, mod

ATTENUATION, CUTOFF, PAN, VIBRATO_LFO = 48, 8, 17, 6


def preset(program, **kw):
    return {"bank": 0, "program": program, "name": f"P{program}", **kw}


class Fixture(unittest.TestCase):
    def setUp(self):
        self.dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        sp._scan_cache.clear()
        self.addCleanup(sp._scan_cache.clear)

    def font(self, *presets, name="f.sf2"):
        return make_sf2_with_mods(self.dir / name, list(presets))


class Detection(Fixture):
    def breath(self, *presets):
        return sp.read_breath_presets(self.font(*presets))

    def test_cc2_to_attenuation_at_instrument_level_is_breath(self):
        self.assertEqual(self.breath(preset(1, inst_mods=[mod(cc_source(2), ATTENUATION)])), {(0, 1)})

    def test_cc2_to_attenuation_at_preset_level_is_breath(self):
        self.assertEqual(self.breath(preset(2, preset_mods=[mod(cc_source(2), ATTENUATION)])), {(0, 2)})

    def test_cc2_in_an_instruments_global_zone_is_breath(self):
        self.assertEqual(self.breath(preset(3, inst_global_mods=[mod(cc_source(2), ATTENUATION)])), {(0, 3)})

    def test_cc2_to_the_filter_alone_is_breath(self):
        self.assertEqual(self.breath(preset(4, inst_mods=[mod(cc_source(2), CUTOFF)])), {(0, 4)})

    def test_cc2_as_the_amount_source_is_breath(self):
        self.assertEqual(self.breath(preset(5, inst_mods=[mod(0x0502, ATTENUATION, 960, cc_source(2))])), {(0, 5)})

    def test_cc21_to_the_filter_is_not_breath(self):
        self.assertEqual(self.breath(preset(6, inst_mods=[mod(cc_source(21), CUTOFF)])), set())

    def test_cc1_to_vibrato_is_not_breath(self):
        self.assertEqual(self.breath(preset(7, inst_mods=[mod(cc_source(1), VIBRATO_LFO)])), set())

    def test_a_source_that_is_not_a_cc_is_not_breath_even_at_index_2(self):
        # index 2 without the CC flag is the general controller "note-on velocity"
        self.assertEqual(self.breath(preset(8, inst_mods=[mod(0x0002, ATTENUATION)])), set())

    def test_cc2_to_pan_is_not_breath_and_is_listed_apart(self):
        font = self.font(preset(9, inst_mods=[mod(cc_source(2), PAN)]))
        self.assertEqual(sp.read_breath_presets(font), set())
        self.assertEqual(sp.read_cc2_other_destinations(font), {(0, 9): frozenset({PAN})})

    def test_the_other_destination_list_leaves_out_breath_destinations(self):
        font = self.font(preset(1, inst_mods=[mod(cc_source(2), ATTENUATION)]),
                         preset(2, inst_mods=[mod(cc_source(2), ATTENUATION), mod(cc_source(2), PAN)]))
        self.assertEqual(sp.read_cc2_other_destinations(font), {(0, 2): frozenset({PAN})})
        self.assertEqual(sp.read_breath_presets(font), {(0, 1), (0, 2)})

    def test_each_preset_is_judged_by_its_own_modulators(self):
        got = self.breath(
            preset(0),
            preset(1, inst_mods=[mod(cc_source(2), ATTENUATION)]),
            {"bank": 17, "program": 73, "name": "Expr", "preset_mods": [mod(cc_source(2), CUTOFF)]},
            preset(3, inst_mods=[mod(cc_source(11), ATTENUATION)]),
        )
        self.assertEqual(got, {(0, 1), (17, 73)})

    def test_a_font_with_no_modulators_has_no_breath_presets(self):
        self.assertEqual(self.breath(preset(0), preset(1)), set())

    def test_a_plain_font_without_zones_has_none(self):
        self.assertEqual(sp.read_breath_presets(make_sf2(self.dir / "p.sf2", [(0, 0, "P")])), set())


class Reading(Fixture):
    def test_is_breath_preset_answers_per_preset(self):
        font = self.font(preset(1, inst_mods=[mod(cc_source(2), ATTENUATION)]), preset(2))
        self.assertTrue(sp.is_breath_preset(font, 0, 1))
        self.assertFalse(sp.is_breath_preset(font, 0, 2))
        self.assertFalse(sp.is_breath_preset(font, 0, 99))

    def test_a_file_that_is_not_a_soundfont_is_none_and_never_breath(self):
        junk = self.dir / "junk.sf2"
        junk.write_bytes(b"not a soundfont at all")
        self.assertIsNone(sp.read_breath_presets(junk))
        self.assertIsNone(sp.read_cc2_other_destinations(junk))
        self.assertFalse(sp.is_breath_preset(junk, 0, 0))

    def test_a_missing_file_is_none_and_never_breath(self):
        gone = self.dir / "gone.sf2"
        self.assertIsNone(sp.read_breath_presets(gone))
        self.assertFalse(sp.is_breath_preset(gone, 0, 0))

    def test_a_truncated_pdta_is_not_a_soundfont(self):
        font = self.font(preset(1, inst_mods=[mod(cc_source(2), ATTENUATION)]))
        data = font.read_bytes()
        font.write_bytes(data[:-30])
        sp._scan_cache.clear()
        self.assertIsNone(sp.read_breath_presets(font))

    def test_a_second_ask_does_not_read_the_file_again(self):
        font = self.font(preset(1, inst_mods=[mod(cc_source(2), ATTENUATION)]))
        sp.read_breath_presets(font)
        with mock.patch.object(sp, "_scan_file", side_effect=AssertionError("re-read")):
            self.assertEqual(sp.read_breath_presets(font), {(0, 1)})
            self.assertEqual(sp.read_cc2_other_destinations(font), {})
            self.assertTrue(sp.is_breath_preset(font, 0, 1))

    def test_a_changed_file_is_scanned_again(self):
        font = self.font(preset(1))
        self.assertEqual(sp.read_breath_presets(font), set())
        self.font(preset(1, inst_mods=[mod(cc_source(2), ATTENUATION)]))
        self.assertEqual(sp.read_breath_presets(font), {(0, 1)})

    def test_the_scan_forks_nothing_and_reads_a_file_once_for_both_answers(self):
        font = self.font(preset(1, inst_mods=[mod(cc_source(2), PAN)]))
        with mock.patch.object(sp, "_scan_file", wraps=sp._scan_file) as scan:
            sp.read_breath_presets(font)
            sp.read_cc2_other_destinations(font)
        self.assertEqual(scan.call_count, 1)

    def test_the_destinations_are_the_specs(self):
        self.assertEqual((sp.BREATH_CC, tuple(sorted(sp.BREATH_DESTINATIONS))), (2, (8, 48)))


if __name__ == "__main__":
    unittest.main()
