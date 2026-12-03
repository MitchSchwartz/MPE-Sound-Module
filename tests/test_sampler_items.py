"""A sampler preset's key and item dict: same shape as a Surge patch, and never
mistaken for one."""

from __future__ import annotations

import unittest
from pathlib import Path

from patch_browser.patch_identity import PATCH_ROOT_LABELS, patch_root_label, stable_key_for_relative_path
from patch_browser.patch_metadata import INSTRUMENT_DISPLAY_ORDER
from patch_browser.sampler_items import is_sampler_item, is_sampler_key, parse_key, preset_item, preset_key
from patch_browser.soundfont_presets import Preset

FONT = Path("/x/sf2/Big Font.sf2")
PRESETS = tuple(Preset(0, n, f"Prog {n}") for n in range(0, 128, 2))


def item(preset=Preset(0, 33, "Fingered Bass")) -> dict:
    return preset_item(font=FONT, root="system", font_relpath="Big Font.sf2",
                       category="Big Font", preset=preset, font_presets=PRESETS)


class Keys(unittest.TestCase):
    def test_the_key_names_root_font_bank_and_program(self):
        self.assertEqual(preset_key("system", "Big Font.sf2", 8, 33), "sf:system/Big Font.sf2@8:33")
        self.assertEqual(parse_key("sf:system/a/b.sf2@128:0"), ("system", "a/b.sf2", 128, 0))

    def test_a_sampler_key_is_never_a_surge_root(self):
        key = preset_key("system", "x.sf2", 0, 0)
        self.assertTrue(is_sampler_key(key))
        root = key.partition(":")[0]  # how the favourites and sidecars read a root
        self.assertNotIn(root, PATCH_ROOT_LABELS)
        for label in PATCH_ROOT_LABELS:
            self.assertFalse(is_sampler_key(stable_key_for_relative_path(label, Path("Bass/Sub/Lead 1.fxp"))))
        for patch_dir in ("patches_factory", "patches_3rdparty", "Patches", "sf"):
            self.assertNotEqual(patch_root_label(Path("/p") / patch_dir), "sf")

    def test_malformed_keys_do_not_parse(self):
        for bad in ("factory:Bass/Lead", "sf:nofont", "sf:system/x.sf2@a:b", "sf:system/x.sf2@1", ""):
            self.assertIsNone(parse_key(bad), bad)


class Item(unittest.TestCase):
    def test_the_shape_of_a_surge_patch_dict(self):
        row = item()
        self.assertEqual(row["name"], "Fingered Bass")
        self.assertEqual(row["path"], str(FONT))
        self.assertEqual(row["category"], "Big Font")
        self.assertEqual(row["inner_segments"], ())
        self.assertEqual(row["stable_key"], "sf:system/Big Font.sf2@0:33")
        self.assertEqual((row["bank"], row["program"], row["engine"]), (0, 33, "sampler"))
        self.assertTrue(is_sampler_item(row))
        self.assertFalse(is_sampler_item({"name": "Kick", "stable_key": "factory:Kick"}))

    def test_the_instrument_is_the_gm_family(self):
        self.assertEqual(item()["instrument_primary"], "bass")
        self.assertEqual(item(Preset(128, 0, "Kit"))["instrument_primary"], "percussion")
        self.assertIn(item()["instrument_primary"], INSTRUMENT_DISPLAY_ORDER)
