"""Which presets a SoundFont has, which instrument each is, and the navigator's
two levels (font, then its presets) and what each tap does to the engine."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests.fake_pygame import install_fake_pygame

install_fake_pygame()

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from patch_browser import engine_slots as es  # noqa: E402
from patch_browser import midi_routing  # noqa: E402
from patch_browser import soundfont_presets as sp  # noqa: E402
from patch_browser.touch_ui_enums import Screen  # noqa: E402
from tests.sf2_builder import make_sf2  # noqa: E402
from tests.test_engine_slots import ROW_LUMI, BarCase  # noqa: E402

PIANO = [(0, 0, "Grand Piano"), (0, 1, "Bright Piano"), (8, 1, "Detuned Piano"), (0, 24, "Nylon Guitar")]


def gm_font(path: Path) -> Path:
    """Big enough to be grouped: every family once, a variation, two kits."""
    presets = [(0, program, f"Prog {program}") for program in range(0, 128, 8)]
    presets += [(8, 25, "Steel Variation"), (128, 0, "Standard Kit"), (128, 8, "Room Kit")]
    return make_sf2(path, presets)


class TheHeaderCache(unittest.TestCase):
    """P17: shared by the scan thread and the UI thread; it must hold a full scan."""

    def setUp(self):
        self.dir = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def test_a_full_scan_of_fonts_is_parsed_once_not_thrashed(self):
        fonts = [make_sf2(self.dir / f"f{i}.sf2", [(0, 0, f"P{i}")]) for i in range(es.MAX_LISTED)]
        sp._cache.clear()
        with mock.patch.object(sp, "_parse", wraps=sp._parse) as parse:
            for _ in range(2):
                for font in fonts:
                    sp.read_presets(font)
        self.assertEqual(parse.call_count, len(fonts))

    def test_a_clear_by_another_thread_never_raises(self):
        font = make_sf2(self.dir / "a.sf2", [(0, 0, "A")])

        class Raced(dict):
            """Another thread clears the cache between the check and the read."""

            def __getitem__(self, key):
                self.clear()
                raise KeyError(key)

            def get(self, key, default=None):
                self.clear()
                return default

        with mock.patch.object(sp, "_cache", Raced()):
            self.assertEqual([p.name for p in sp.read_presets(font)], ["A"])


class Reading(unittest.TestCase):
    def setUp(self):
        self.dir = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def test_bank_program_and_name_in_bank_program_order(self):
        font = make_sf2(self.dir / "p.sf2", [(8, 1, "Detuned"), (0, 24, "Guitar"), (0, 0, "Grand")])
        self.assertEqual(sp.read_presets(font), (sp.Preset(0, 0, "Grand"), sp.Preset(0, 24, "Guitar"), sp.Preset(8, 1, "Detuned")))

    def test_the_terminal_record_is_not_a_preset(self):
        self.assertEqual(len(sp.read_presets(make_sf2(self.dir / "p.sf2", PIANO))), 4)

    def test_odd_sized_chunks_are_walked_correctly(self):
        f = make_sf2(self.dir / "o.sf2", [(128, 0, "Kit")], junk_before=b"ifil\x01\x00\x00\x00X\x00")
        self.assertEqual(sp.read_presets(f), (sp.Preset(128, 0, "Kit"),))

    def test_not_a_soundfont_or_missing_is_none(self):
        (self.dir / "x.sf2").write_bytes(b"not a soundfont at all")
        self.assertIsNone(sp.read_presets(self.dir / "x.sf2"))
        self.assertIsNone(sp.read_presets(self.dir / "absent.sf2"))
        (self.dir / "t.sf2").write_bytes(b"RIFF\x04\x00\x00\x00sfbk")
        self.assertIsNone(sp.read_presets(self.dir / "t.sf2"))

    def test_a_rewritten_file_is_read_again(self):
        f = make_sf2(self.dir / "p.sf2", [(0, 0, "A")])
        self.assertEqual(len(sp.read_presets(f)), 1)
        make_sf2(f, [(0, 0, "A"), (0, 1, "B")])
        self.assertEqual(len(sp.read_presets(f)), 2)

    def test_the_real_fonts_header_is_cheap_to_read(self):
        real = Path(es.DEFAULT_SF2)
        if not real.is_file():
            self.skipTest("no system SoundFont")
        found = sp.read_presets(real)
        self.assertGreater(len(found), 100)
        self.assertIn(128, {p.bank for p in found})


class SlotLabel(unittest.TestCase):
    LIVE = midi_routing.LiveDevices(sampler_enabled=True, devices=(
        {"key": "L:L", "name": "LUMI Keys BLOCK MIDI 1", "kind": "mpe", "target": "sampler"},))

    def test_preset_name_big_font_and_controllers_small(self):
        sf = es.EffectiveSoundfont(Path("/x/GeneralUser_GS.sf2"), False, sp.Preset(0, 0, "Grand Piano"))
        slot = es.sampler_slot(self.LIVE, sf)
        self.assertEqual((slot.title, slot.subtitle), ("Grand Piano", "GeneralUser GS · LUMI"))

    def test_a_defaulted_font_says_so_and_off_is_just_off(self):
        sf = es.EffectiveSoundfont(Path("/x/F.sf2"), True, sp.Preset(0, 0, "Piano"))
        self.assertEqual(es.sampler_slot(self.LIVE, sf).subtitle, "F (default) · LUMI")
        off = es.sampler_slot(self.LIVE, sf, off=True)
        self.assertEqual((off.title, off.subtitle), ("Off", "LUMI"))

    def test_no_preset_falls_back_to_the_font_name(self):
        slot = es.sampler_slot(self.LIVE, es.EffectiveSoundfont(Path("/x/Piano.sf2"), False))
        self.assertEqual((slot.title, slot.subtitle), ("Piano", "LUMI"))


if __name__ == "__main__":
    unittest.main()


class InstrumentFor(unittest.TestCase):
    """GM programs map into the instrument vocabulary Surge patches use."""

    GM = tuple(sp.Preset(0, n, f"Prog {n}") for n in range(128)) + (sp.Preset(128, 0, "Standard"),)

    def test_every_family_maps_into_the_display_order(self):
        from patch_browser.patch_metadata import INSTRUMENT_DISPLAY_ORDER

        for preset in self.GM:
            self.assertIn(sp.instrument_for(preset, self.GM), INSTRUMENT_DISPLAY_ORDER)

    def test_gm_families(self):
        expect = {
            0: "piano", 3: "piano", 4: "keys", 7: "keys", 8: "percussion", 15: "percussion",
            16: "organ", 24: "pluck", 32: "bass", 40: "strings", 45: "strings", 46: "pluck",
            47: "percussion", 48: "strings", 56: "brass", 64: "woodwind", 72: "woodwind",
            80: "lead", 88: "pad", 96: "fx", 104: "pluck", 112: "percussion", 120: "fx",
        }
        for program, want in expect.items():
            with self.subTest(program=program):
                self.assertEqual(sp.instrument_for(sp.Preset(0, program, "x"), self.GM), want)

    def test_a_variation_bank_follows_its_program_and_bank_128_is_a_kit(self):
        """Full kits sit apart from the single percussion sounds (Mitch, 2026-12-03)."""
        self.assertEqual(sp.instrument_for(sp.Preset(8, 33, "x"), self.GM), "bass")
        self.assertEqual(sp.instrument_for(sp.Preset(128, 0, "Standard"), self.GM), "kits")
        self.assertEqual(sp.instrument_for(sp.Preset(8, 115, "Castanets"), self.GM), "percussion")
        small = (sp.Preset(0, 0, "Warm Pad"), sp.Preset(128, 0, "Standard"))
        self.assertEqual(sp.instrument_for(small[1], small), "kits")

    def test_a_font_that_is_not_gm_shaped_uses_the_name_heuristic(self):
        small = (sp.Preset(0, 0, "Warm Pad"), sp.Preset(0, 1, "Kick Drum"), sp.Preset(0, 2, "Zzz"))
        # Program 0 is "piano" in GM; here the name decides.
        self.assertEqual(sp.instrument_for(small[0], small), "pad")
        self.assertEqual(sp.instrument_for(small[1], small), "percussion")
        self.assertEqual(sp.instrument_for(small[2], small), "other")

    def test_the_shape_threshold_counts_distinct_bank_zero_programs(self):
        almost = tuple(sp.Preset(0, n, "Warm Pad") for n in range(63)) + (sp.Preset(8, 70, "Warm Pad"),)
        self.assertFalse(sp.is_gm_shaped(almost))
        self.assertEqual(sp.instrument_for(almost[0], almost), "pad")
        self.assertTrue(sp.is_gm_shaped(almost + (sp.Preset(0, 64, "Warm Pad"),)))
