"""The Sampler's state files on the paths the device really uses.

`tests/__init__.py` redirects every sampler file to a temp folder, so no other
test ever runs the default path. These clear the redirect and point HOME at a
temp folder: the defaults must be the Sampler's own files, under HOME, and a
Surge file must never be the one touched."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests.sf2_builder import make_sf2

from patch_browser import patch_fx, patch_hold, patch_normalization, sampler_stores
from patch_browser.favorites_index import default_favorites_index_path
from patch_browser.patch_metadata import USER_METADATA_FILE
from patch_browser.sampler_stores import SamplerStores
from patch_browser.soundfont_catalog import (
    FAVORITES_LABEL,
    SoundfontCatalog,
    default_favorites_path,
    default_metadata_path,
)

SAMPLER_ENV = (
    "MPE_SAMPLER_FAVORITES_FILE", "MPE_SAMPLER_METADATA_FILE", "MPE_SAMPLER_PRESET_FX_FILE",
    "MPE_SAMPLER_PRESET_HOLD_FILE", "MPE_SAMPLER_PRESET_NORM_FILE",
    "MPE_FAVORITES_INDEX_FILE", "MPE_FX_FILE", "MPE_HOLD_FILE", "MPE_NORMALIZATION_FILE",
)


class OnTheDevicesDefaultPaths(unittest.TestCase):
    def setUp(self):
        self.home = Path(tempfile.mkdtemp(prefix="mpe-home-"))
        env = {k: v for k, v in os.environ.items() if k not in SAMPLER_ENV}
        env["HOME"] = str(self.home)
        patcher = mock.patch.dict(os.environ, env, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_the_favourites_file_is_the_samplers_own_under_home(self):
        self.assertEqual(default_favorites_path(), self.home / ".patch_browser_sampler_favorites.json")
        self.assertNotEqual(default_favorites_path(), default_favorites_index_path())

    def test_the_set_instrument_file_is_the_samplers_own_under_home(self):
        self.assertEqual(default_metadata_path(), self.home / ".patch_browser_sampler_metadata.json")
        self.assertNotEqual(default_metadata_path().name, USER_METADATA_FILE.name)

    def test_the_per_preset_files_are_the_samplers_own_under_home(self):
        pairs = (
            (sampler_stores.fx_path(), patch_fx.default_fx_path(), ".patch_browser_sampler_preset_fx.json"),
            (sampler_stores.hold_path(), patch_hold.default_hold_path(), ".patch_browser_sampler_preset_hold.json"),
            (sampler_stores.norm_path(), patch_normalization.default_normalization_path(),
             ".patch_browser_sampler_preset_norm.json"),
        )
        for sampler, surge, name in pairs:
            self.assertEqual(sampler, self.home / name)
            self.assertNotEqual(sampler, surge)

    def test_a_default_catalog_hearts_into_the_samplers_file_and_leaves_surges_alone(self):
        fonts = self.home / "fonts"
        fonts.mkdir()
        make_sf2(fonts / "Big.sf2", [(0, 0, "Grand"), (0, 1, "Bright")])
        catalog = SoundfontCatalog(roots=lambda: [("system", fonts)])  # the default state paths
        catalog.scan()
        row = catalog.get_patches_in_folder("Big", ())[0]
        self.assertTrue(catalog.add_patch_to_favorites(row))
        self.assertTrue((self.home / ".patch_browser_sampler_favorites.json").exists())
        self.assertFalse((self.home / ".patch_browser_favorites.json").exists())
        self.assertEqual([r["name"] for r in catalog.get_patches_in_folder(FAVORITES_LABEL, ())], [row["name"]])

    def test_default_stores_write_only_the_samplers_files(self):
        stores = SamplerStores.default()
        stores.norm.set_trim_db("Grand", -6.0, stable_key="sf:system/Big.sf2@0:0")
        self.assertEqual({p.name for p in self.home.iterdir()}, {".patch_browser_sampler_preset_norm.json"})


class TheSuiteNeverTouchesTheRealHome(unittest.TestCase):
    """P18: all five sampler files are redirected by `tests/__init__.py`, not two."""

    def test_every_sampler_file_is_redirected_out_of_home(self):
        for name in SAMPLER_ENV[:5]:
            value = os.environ.get(name)
            self.assertTrue(value, f"{name} is not redirected for the suite")
            self.assertFalse(value.startswith(str(Path.home()) + os.sep), name)


if __name__ == "__main__":
    unittest.main()
