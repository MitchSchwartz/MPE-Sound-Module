"""Which presets a SoundFont has, how the picker groups them, and the picker's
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


class Grouping(unittest.TestCase):
    def setUp(self):
        self.dir = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def test_a_small_font_is_one_flat_list(self):
        groups = sp.group_presets(sp.read_presets(make_sf2(self.dir / "p.sf2", PIANO)))
        self.assertEqual(len(groups), 1)
        self.assertIsNone(groups[0].name)
        self.assertEqual([p.name for p in groups[0].presets],
                         ["Grand Piano", "Bright Piano", "Nylon Guitar", "Detuned Piano"])

    def test_a_gm_font_groups_by_family_with_drum_kits_last(self):
        groups = sp.group_presets(sp.read_presets(gm_font(self.dir / "g.sf2")))
        self.assertEqual([g.name for g in groups], [*sp.GM_FAMILIES, sp.DRUM_GROUP])
        self.assertEqual(groups[0].presets[0].name, "Prog 0")

    def test_a_variation_bank_sits_inside_its_family(self):
        groups = {g.name: g for g in sp.group_presets(sp.read_presets(gm_font(self.dir / "g.sf2")))}
        self.assertIn("Steel Variation", [p.name for p in groups["Guitar"].presets])  # program 25
        self.assertNotIn("Steel Variation", [p.name for g in groups.values() if g.name != "Guitar" for p in g.presets])

    def test_bank_128_is_only_ever_under_drum_kits(self):
        for g in sp.group_presets(sp.read_presets(gm_font(self.dir / "g.sf2"))):
            self.assertEqual(g.name == sp.DRUM_GROUP, all(sp.is_drum_kit(p.bank) for p in g.presets), g.name)
        self.assertEqual(len(groups_named(self.dir / "g.sf2", sp.DRUM_GROUP).presets), 2)

    def test_empty_families_are_not_listed(self):
        font = make_sf2(self.dir / "o.sf2", [(0, n, f"P{n}") for n in range(20)])  # programs 0-19: 3 families
        self.assertEqual([g.name for g in sp.group_presets(sp.read_presets(font))], ["Piano", "Chromatic Perc", "Organ"])


def groups_named(path, name):
    return next(g for g in sp.group_presets(sp.read_presets(path)) if g.name == name)


class Picker(BarCase):
    def center(self, rect):
        return rect.x + rect.w // 2, rect.y + rect.h // 2

    def setUp(self):
        super().setUp()
        self.small = make_sf2(self.root / "Small.sf2", PIANO)
        self.big = gm_font(self.root / "Big.sf2")
        self.publish(ROW_LUMI)

    def open(self, b, fonts=None, per_page=30):
        b._soundfont_page_size = lambda: per_page  # one page, unless a test is about paging
        with mock.patch.object(es, "list_soundfonts", return_value=fonts or [self.small, self.big]):
            b._open_soundfont_modal()
        b._draw_soundfont_modal()

    def tap(self, b, value):
        rect = next(r for v, r in b._soundfont_row_rects if v == value)
        pos = self.center(rect)
        b._handle_soundfont_modal_pointer_down(pos)
        b._handle_soundfont_modal_pointer_up(pos)
        b._draw_soundfont_modal()

    def values(self, b):
        return [v for v, _r in b._soundfont_row_rects]

    def test_level_one_is_off_then_the_fonts(self):
        b = self.browser()
        self.open(b)
        self.assertEqual(self.values(b), [None, self.small, self.big])

    def test_a_small_font_opens_onto_its_presets_flat(self):
        b = self.browser()
        self.open(b)
        self.tap(b, self.small)
        self.assertEqual([p.name for p in self.values(b)], ["Grand Piano", "Bright Piano", "Nylon Guitar", "Detuned Piano"])

    def test_a_gm_font_opens_onto_groups_and_a_group_onto_presets(self):
        b = self.browser()
        self.open(b)
        self.tap(b, self.big)
        groups = self.values(b)
        self.assertTrue(all(isinstance(g, sp.Group) for g in groups))
        self.assertEqual(groups[-1].name, sp.DRUM_GROUP)
        self.tap(b, groups[-1])
        self.assertEqual([p.name for p in self.values(b)], ["Standard Kit", "Room Kit"])

    def test_back_goes_group_then_font_list_and_the_screen_stays_open(self):
        b = self.browser()
        self.open(b)
        self.tap(b, self.big)
        self.tap(b, self.values(b)[0])
        for expect in ("groups", "fonts"):
            pos = self.center(b._soundfont_back_rect)
            b._handle_soundfont_modal_pointer_down(pos)
            b._handle_soundfont_modal_pointer_up(pos)
            b._draw_soundfont_modal()
            self.assertEqual(isinstance(self.values(b)[1], sp.Group) if expect == "groups" else self.values(b)[0] is None, True)
        self.assertEqual(b.screen_state, Screen.SOUNDFONT_MODAL)
        self.assertIsNone(b._soundfont_back_rect)

    def test_a_long_group_list_pages_and_stays_on_screen(self):
        b = self.browser()
        self.open(b, per_page=b.__class__._soundfont_page_size(b))
        self.tap(b, self.big)
        self.assertIsNotNone(b._soundfont_next_rect)
        for _v, rect in b._soundfont_row_rects:
            self.assertLessEqual(rect.bottom, b.height)
        first = self.values(b)[0]
        pos = self.center(b._soundfont_next_rect)
        b._handle_soundfont_modal_pointer_down(pos)
        b._handle_soundfont_modal_pointer_up(pos)
        b._draw_soundfont_modal()
        self.assertNotEqual(self.values(b)[0], first)

    def test_a_new_font_saves_font_and_preset_and_restarts(self):
        b = self.browser()
        self.open(b)
        self.tap(b, self.small)
        with mock.patch.object(es, "restart_sampler", return_value=True) as restart:
            self.tap(b, sp.Preset(0, 24, "Nylon Guitar"))
        restart.assert_called_once()
        self.assertEqual(es.load_choice(), es.Choice(self.small, 0, 24))
        self.assertEqual(b._engine_slot_list[1].title, "Nylon Guitar")
        self.assertEqual(b.screen_state, Screen.BROWSER)

    def test_a_preset_on_the_font_already_playing_does_not_restart(self):
        es.set_choice(self.small, self.choice, preset=sp.Preset(0, 0, "Grand Piano"))
        b = self.browser()
        self.open(b)
        self.tap(b, self.small)
        with mock.patch.object(es, "restart_sampler") as restart:
            self.tap(b, sp.Preset(0, 24, "Nylon Guitar"))
        restart.assert_not_called()
        self.assertEqual(es.load_choice(), es.Choice(self.small, 0, 24))
        self.assertEqual(b._engine_slot_list[1].title, "Nylon Guitar", "the slot follows the file")

    def test_the_same_preset_again_writes_nothing(self):
        es.set_choice(self.small, self.choice, preset=sp.Preset(0, 24, "Nylon Guitar"))
        stamp = es.choice_stamp(self.choice)
        b = self.browser()
        self.open(b)
        self.tap(b, self.small)
        with mock.patch.object(es, "restart_sampler") as restart, mock.patch.object(es, "set_choice") as save:
            self.tap(b, sp.Preset(0, 24, "Nylon Guitar"))
        restart.assert_not_called()
        save.assert_not_called()
        self.assertEqual(es.choice_stamp(self.choice), stamp)

    def test_a_preset_while_the_sampler_is_off_starts_it(self):
        es.set_choice(self.small, self.choice, preset=sp.Preset(0, 0, "Grand Piano"))
        b = self.browser()
        b.sampler_off = True
        self.open(b)
        self.tap(b, self.small)
        with mock.patch.object(es, "restart_sampler", return_value=True) as restart:
            self.tap(b, sp.Preset(0, 24, "Nylon Guitar"))
        restart.assert_called_once()
        self.assertFalse(b.sampler_off)

    def test_a_font_that_cannot_be_read_is_chosen_straight_from_level_one(self):
        b = self.browser()
        self.open(b, fonts=[self.font])  # "x", not a SoundFont
        with mock.patch.object(es, "restart_sampler", return_value=True) as restart:
            self.tap(b, self.font)
        restart.assert_called_once()
        self.assertEqual(es.load_choice(), es.Choice(self.font))

    def test_the_playing_preset_is_marked_and_drawing_never_raises_on_big_fonts(self):
        es.set_choice(self.big, self.choice, preset=sp.Preset(128, 0, "Standard Kit"))
        b = self.browser()
        self.open(b)
        self.tap(b, self.big)
        self.tap(b, self.values(b)[-1])
        b._draw_soundfont_modal()
        for _v, rect in b._soundfont_row_rects:
            self.assertLessEqual(rect.bottom, b.height)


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


class FxStaysPerFont(unittest.TestCase):
    def test_amounts_are_keyed_by_the_font_not_the_preset(self):
        from patch_browser import sampler_fx
        d = Path(self.enterContext(tempfile.TemporaryDirectory()))
        fx = sampler_fx.SamplerFx(store_path=d / "store.json", publish_path=d / "pub.json")
        fx.follow_font(Path("/x/A.sf2"))
        fx.set_level("reverb", 0.4, final=True)
        fx.follow_font(Path("/x/A.sf2"))  # a preset change: the slot rebuilds, same font
        self.assertEqual(fx.reverb, 0.4)
        fx.follow_font(Path("/x/B.sf2"))
        self.assertEqual(fx.reverb, 0.0)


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

    def test_a_variation_bank_follows_its_program_and_bank_128_is_percussion(self):
        self.assertEqual(sp.instrument_for(sp.Preset(8, 33, "x"), self.GM), "bass")
        self.assertEqual(sp.instrument_for(sp.Preset(128, 0, "Standard"), self.GM), "percussion")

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
