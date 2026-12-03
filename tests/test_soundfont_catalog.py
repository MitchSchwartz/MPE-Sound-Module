"""The sampler's catalog: folders, instrument sections, favourites in its own
file, the repeated-name subtitle, and the Surge favourites file left alone."""

from __future__ import annotations

import hashlib
import tempfile
import unittest
from pathlib import Path

from tests.fake_pygame import install_fake_pygame

install_fake_pygame()

from patch_browser.favorites_sections import HEADER_KIND, favorite_row_key, sectioned_entries  # noqa: E402
from patch_browser.favorites_index import default_favorites_index_path  # noqa: E402
from patch_browser.soundfont_catalog import ALL_LABEL, FAVORITES_LABEL, SoundfontCatalog, default_favorites_path  # noqa: E402
from tests.sf2_builder import make_sf2  # noqa: E402


def gm(path: Path, extra=()) -> Path:
    """GM-shaped: 64+ bank-0 programs; names are 'Prog N' except a few."""
    presets = [(0, n, f"Prog {n}") for n in range(0, 128, 2)]
    presets[0] = (0, 0, "Grand")
    presets[16] = (0, 32, "Deep Bass")
    return make_sf2(path, presets + [(128, 0, "Standard Kit")] + list(extra))


class CatalogCase(unittest.TestCase):
    def setUp(self):
        self.dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.fonts = self.dir / "fonts"
        self.fonts.mkdir()
        self.fav = self.dir / "sampler-fav.json"
        self.meta = self.dir / "sampler-meta.json"

    def catalog(self) -> SoundfontCatalog:
        cat = SoundfontCatalog(roots=lambda: [("system", self.fonts)], favorites_path=self.fav, metadata_path=self.meta)
        cat.scan()
        return cat


class TwoSystemDirectories(CatalogCase):
    """P12: sf2 and sf3 both used the key root "system", so a same-named font in
    each collided: one preset vanished and the two shared a favourite."""

    def test_a_same_named_font_in_each_system_directory_keeps_both_presets(self):
        from unittest import mock

        from patch_browser import engine_slots

        sf2, sf3 = self.dir / "sf2", self.dir / "sf3"
        sf2.mkdir()
        sf3.mkdir()
        make_sf2(sf2 / "Same.sf2", [(0, 0, "Piano A")])
        make_sf2(sf3 / "Same.sf2", [(0, 0, "Organ B")])
        roots = tuple((label, d) for (label, _real), d in zip(engine_slots.SYSTEM_SF_ROOTS, (sf2, sf3)))
        with mock.patch.object(engine_slots, "SYSTEM_SF_ROOTS", roots), \
                mock.patch.object(engine_slots, "resolve_personal_repo", return_value=None):
            cat = SoundfontCatalog(favorites_path=self.fav, metadata_path=self.meta)
            cat.scan()
        rows = cat.get_patches_in_folder(ALL_LABEL, ())
        self.assertEqual(sorted(r["name"] for r in rows), ["Organ B", "Piano A"])
        self.assertEqual(len({r["stable_key"] for r in rows}), 2)

    def test_the_system_root_labels_are_unique(self):
        from patch_browser import engine_slots

        labels = [label for label, _dir in engine_slots.SYSTEM_SF_ROOTS]
        self.assertEqual(len(labels), len(set(labels)))


class OneInstrumentDecision(CatalogCase):
    """P14: the GM-shaped threshold ran twice per preset on a scan."""

    def test_a_scan_files_each_preset_once(self):
        from unittest import mock

        from patch_browser import sampler_items, soundfont_catalog
        from patch_browser.soundfont_presets import instrument_for

        font = gm(self.fonts / "Zeta.sf2")
        calls = []

        def counting(preset, presets):
            calls.append(preset)
            return instrument_for(preset, presets)

        with mock.patch.object(sampler_items, "instrument_for", counting), \
                mock.patch.object(soundfont_catalog, "instrument_for", counting):
            cat = self.catalog()
        self.assertEqual(len(calls), len(cat.get_patches_in_folder("Zeta", ())))

    def test_a_set_instrument_row_still_wins(self):
        gm(self.fonts / "Zeta.sf2")
        cat = self.catalog()
        row = cat.get_patches_in_folder("Zeta", ())[0]
        cat.metadata_index.set_user_instrument(row["stable_key"], "pad", patch=row)
        cat.scan()
        again = next(r for r in cat.get_patches_in_folder("Zeta", ()) if r["stable_key"] == row["stable_key"])
        self.assertEqual(again["instrument_primary"], "pad")


class Folders(CatalogCase):
    def test_favourites_then_all_then_one_per_font(self):
        gm(self.fonts / "Zeta.sf2")
        make_sf2(self.fonts / "Alpha.sf2", [(0, 0, "Warm Pad"), (0, 1, "Kick Drum")])
        self.assertEqual(self.catalog().get_categories(), [FAVORITES_LABEL, ALL_LABEL, "Alpha", "Zeta"])

    def test_every_folder_is_flat_and_rows_are_surge_shaped(self):
        gm(self.fonts / "Zeta.sf2")
        cat = self.catalog()
        for folder in (ALL_LABEL, "Zeta"):
            self.assertEqual(cat.get_subfolders(folder), [])
            rows = cat.get_patches_in_folder(folder, ())
            self.assertTrue(rows)
            for row in rows:
                self.assertEqual(row["category"], folder)
                self.assertEqual(row["inner_segments"], ())
                self.assertTrue(row["stable_key"].startswith("sf:system/Zeta.sf2@"))
        self.assertEqual(len(cat.get_patches_in_folder("Zeta", ())), 65)

    def test_the_sections_are_by_instrument(self):
        gm(self.fonts / "Zeta.sf2")
        cat = self.catalog()
        rows = cat.get_patches_in_folder("Zeta", ())
        groups = cat.favorite_sections(rows)
        entries = sectioned_entries(
            [{"kind": "patch", "patch": r} for r in rows], lambda p: groups[favorite_row_key(p)]
        )
        headers = [e["group"] for e in entries if e["kind"] == HEADER_KIND]
        self.assertIn("piano", headers)
        self.assertIn("bass", headers)
        self.assertIn("percussion", headers)

    def test_a_missing_or_unreadable_font_is_not_listed(self):
        (self.fonts / "Broken.sf2").write_bytes(b"not a soundfont")
        gm(self.fonts / "Zeta.sf2")
        self.assertEqual(self.catalog().get_categories(), [FAVORITES_LABEL, ALL_LABEL, "Zeta"])


class Subtitles(CatalogCase):
    def test_the_font_shows_only_on_a_name_that_repeats_across_fonts(self):
        make_sf2(self.fonts / "One.sf2", [(0, 0, "Grand"), (0, 1, "Only Here")])
        make_sf2(self.fonts / "Two.sf2", [(0, 0, "Grand"), (0, 1, "Also Only Here")])
        cat = self.catalog()
        subs = {r["path"].rsplit("/", 1)[1]: cat.row_subtitle(r) for r in cat.get_patches_in_category(ALL_LABEL) if r["name"] == "Grand"}
        self.assertEqual(subs, {"One.sf2": "One", "Two.sf2": "Two"})
        for name in ("Only Here", "Also Only Here"):
            row = next(r for r in cat.get_patches_in_category(ALL_LABEL) if r["name"] == name)
            self.assertEqual(cat.row_subtitle(row), "")

    def test_a_repeat_inside_one_font_is_not_a_font_difference(self):
        make_sf2(self.fonts / "One.sf2", [(0, 0, "Grand"), (8, 0, "Grand")])
        cat = self.catalog()
        self.assertEqual({cat.row_subtitle(r) for r in cat.get_patches_in_category(ALL_LABEL)}, {""})


class Favourites(CatalogCase):
    def test_hearting_writes_the_samplers_file_and_never_surges(self):
        gm(self.fonts / "Zeta.sf2")
        surge = default_favorites_index_path()
        self.assertNotEqual(self.fav, surge)
        before = hashlib.sha256(surge.read_bytes()).hexdigest() if surge.exists() else None
        cat = self.catalog()
        row = cat.get_patches_in_folder("Zeta", ())[0]
        self.assertTrue(cat.add_patch_to_favorites(row))
        self.assertTrue(cat.is_patch_in_favorites(row))
        self.assertTrue(self.fav.exists())
        fav_rows = cat.get_patches_in_folder(FAVORITES_LABEL, ())
        self.assertEqual([r["stable_key"] for r in fav_rows], [row["stable_key"]])
        self.assertEqual(fav_rows[0]["category"], FAVORITES_LABEL)
        after = hashlib.sha256(surge.read_bytes()).hexdigest() if surge.exists() else None
        self.assertEqual(before, after)

    def test_the_default_path_is_not_surges_and_is_redirected_in_tests(self):
        self.assertNotEqual(default_favorites_path(), default_favorites_index_path())
        self.assertFalse(str(default_favorites_path()).startswith(str(Path.home())), "conftest must redirect")

    def test_a_favourite_survives_a_rescan_and_can_be_removed(self):
        gm(self.fonts / "Zeta.sf2")
        cat = self.catalog()
        row = cat.get_patches_in_folder("Zeta", ())[0]
        cat.add_patch_to_favorites(row)
        cat.scan()
        self.assertEqual(len(cat.get_patches_in_folder(FAVORITES_LABEL, ())), 1)
        self.assertTrue(cat.remove_patch_from_favorites(row))
        self.assertEqual(cat.get_patches_in_folder(FAVORITES_LABEL, ()), [])

    def test_a_favourite_whose_font_is_gone_is_a_missing_row(self):
        font = gm(self.fonts / "Zeta.sf2")
        cat = self.catalog()
        cat.add_patch_to_favorites(cat.get_patches_in_folder("Zeta", ())[0])
        font.unlink()
        cat.scan()
        (row,) = cat.get_patches_in_folder(FAVORITES_LABEL, ())
        self.assertTrue(row["missing"])


class SetInstrument(CatalogCase):
    def test_an_override_goes_to_the_samplers_own_file_and_wins(self):
        gm(self.fonts / "Zeta.sf2")
        cat = self.catalog()
        row = next(r for r in cat.get_patches_in_folder("Zeta", ()) if r["name"] == "Grand")
        self.assertEqual(row["instrument_primary"], "piano")
        cat.metadata_index.set_user_instrument(row["stable_key"], "pad", patch=row)
        self.assertTrue(self.meta.exists())
        cat.metadata_index.enrich_patch(row)
        self.assertEqual(row["instrument_primary"], "pad")
        self.assertEqual(cat.favorite_sections([row])[row["stable_key"]], "pad")
        again = next(r for r in self.catalog().get_patches_in_folder("Zeta", ()) if r["name"] == "Grand")
        self.assertEqual(again["instrument_primary"], "pad")

    def test_enriching_without_an_override_keeps_the_gm_instrument(self):
        """The Surge heuristic would call 'Deep Bass' a bass too; 'Grand' it would not know."""
        gm(self.fonts / "Zeta.sf2")
        cat = self.catalog()
        row = next(r for r in cat.get_patches_in_folder("Zeta", ()) if r["name"] == "Prog 2")
        cat.metadata_index.enrich_patch(row)
        self.assertEqual(row["instrument_primary"], "piano")  # program 2, no 'piano' in the name


class Scanning(CatalogCase):
    def test_the_scan_runs_on_its_own_thread_and_signals_done(self):
        gm(self.fonts / "Zeta.sf2")
        cat = SoundfontCatalog(roots=lambda: [("system", self.fonts)], favorites_path=self.fav, metadata_path=self.meta)
        cat.scan_patches_background()
        self.assertTrue(cat.wait_for_scan(timeout=10))
        self.assertIsNot(cat.scan_thread, None)
        self.assertEqual(cat.get_categories(), [FAVORITES_LABEL, ALL_LABEL, "Zeta"])


if __name__ == "__main__":
    unittest.main()


class InstrumentIsDecidedOnce(CatalogCase):
    """Q9: a preset's instrument is the scan's decision; enriching a row later
    (a Set instrument, an undo) does not decide it again from the font."""

    def test_enriching_does_not_depend_on_reading_the_font_again(self):
        font = gm(self.fonts / "Zeta.sf2")
        cat = self.catalog()
        row = next(r for r in cat.get_patches_in_folder("Zeta", ()) if r["name"] == "Prog 2")
        font.unlink()
        cat.metadata_index.enrich_patch(row)
        self.assertEqual(row["instrument_primary"], "piano")

    def test_an_undone_override_returns_to_the_presets_own_instrument(self):
        gm(self.fonts / "Zeta.sf2")
        cat = self.catalog()
        row = next(r for r in cat.get_patches_in_folder("Zeta", ()) if r["name"] == "Grand")
        cat.metadata_index.set_user_instrument(row["stable_key"], "pad", patch=row)
        cat.metadata_index.enrich_patch(row)
        self.assertEqual(row["instrument_primary"], "pad")
        cat.metadata_index.set_user_instrument(row["stable_key"], [], patch=row)
        cat.metadata_index.enrich_patch(row)
        self.assertEqual(row["instrument_primary"], "piano")
