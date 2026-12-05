"""Engine providers: the one browser lists whichever tab is up. The Sampler tab
shows its folders in the navigator, a tap selects a preset, favourites are the
sampler's own, and the draw/input code asks nothing about the engine."""

from __future__ import annotations

import re
import threading
import unittest
from pathlib import Path
from unittest import mock

from tests.fake_pygame import install_fake_pygame

install_fake_pygame()

from patch_browser import engine_slots as es  # noqa: E402
from patch_browser.engine_provider import EngineProvider, SurgeProvider  # noqa: E402
from patch_browser.sampler_provider import SamplerProvider  # noqa: E402
from patch_browser.favorites_sections import HEADER_KIND  # noqa: E402
from patch_browser.soundfont_catalog import ALL_LABEL, FAVORITES_LABEL, SoundfontCatalog  # noqa: E402
from patch_browser.patch_scanner import favorites_display_name  # noqa: E402
from patch_browser.touch_ui_enums import CalibrateMode, LeftNavMode, Screen  # noqa: E402
from tests.sf2_builder import make_sf2  # noqa: E402
from tests.test_engine_slots import ROW_LUMI, BarCase  # noqa: E402

REPO = Path(__file__).resolve().parents[1]


class ProviderCase(BarCase):
    def setUp(self):
        super().setUp()
        self.fonts = self.root / "fonts"
        self.fonts.mkdir()
        presets = [(0, n, f"Prog {n}") for n in range(0, 128, 2)]
        presets[16] = (0, 32, "Deep Bass")
        presets[0] = (0, 0, "Grand")
        self.big = make_sf2(self.fonts / "Big.sf2", presets)
        self.other = make_sf2(self.fonts / "Other.sf2", [(0, 0, "Grand"), (0, 1, "Solo Thing")])

    def sampler_browser(self):
        self.publish(ROW_LUMI)
        b = self._make_browser(fx_enabled=False)
        catalog = SoundfontCatalog(
            roots=lambda: [("system", self.fonts)],
            favorites_path=self.root / "sampler-fav.json",
            metadata_path=self.root / "sampler-meta.json",
        )
        catalog.scan()
        b.providers["sampler"].catalog = catalog
        b.loaded_patch_info = {"name": "Kick", "category": "Argitoth", "path": "/p/Kick.fxp"}
        b._refresh_engine_slots(force=True)
        b._layout()
        return b

    def tap_sampler(self, b):
        rect = b.engine_slot_rects["sampler"]
        b._handle_browser_tap((rect.x + rect.w // 2, rect.y + rect.h // 2))

    def open_folder(self, b, name):
        b._enter_folder(b.categories.index(name))

    def row(self, b, name):
        return next(i for i, e in enumerate(b._browse_nav_entries) if e["kind"] == "patch" and e["patch"]["name"] == name)


class SamplerTab(ProviderCase):
    def test_tapping_the_tab_leaves_the_browser_up_and_lists_the_folders(self):
        b = self.sampler_browser()
        self.tap_sampler(b)
        self.assertEqual(b.screen_state, Screen.BROWSER)
        self.assertEqual(b.categories, [FAVORITES_LABEL, ALL_LABEL, "Big", "Other"])
        self.assertEqual(b.scanner.get_categories(), b.categories)

    def test_a_folder_is_sectioned_by_instrument_with_a_jump_strip(self):
        b = self.sampler_browser()
        self.tap_sampler(b)
        self.open_folder(b, "Big")
        kinds = [e["kind"] for e in b._browse_nav_entries]
        self.assertIn(HEADER_KIND, kinds)
        groups = [g for g, _i in b._jump_strip_sections()]
        self.assertIn("bass", groups)
        self.assertIn("piano", groups)
        self.assertTrue(all(e.get("sectioned") for e in b._browse_nav_entries if e["kind"] == "patch"))

    def test_the_favourites_folder_is_sectioned_by_instrument_too(self):
        b = self.sampler_browser()
        self.tap_sampler(b)
        self.open_folder(b, "Big")
        for name in ("Deep Bass", "Grand"):
            b._select_nav_index(self.row(b, name))
            b._toggle_favorites()
        self.open_folder(b, FAVORITES_LABEL)
        self.assertTrue(b.provider.sectioned(FAVORITES_LABEL))
        kinds = [e["kind"] for e in b._browse_nav_entries]
        self.assertGreaterEqual(kinds.count(HEADER_KIND), 2, "bass and piano headers")
        self.assertTrue(all(e.get("sectioned") for e in b._browse_nav_entries if e["kind"] == "patch"))
        self.assertEqual({g for g, _i in b._jump_strip_sections()} & {"bass", "piano"}, {"bass", "piano"})

    def test_the_panel_title_is_the_preset_name(self):
        b = self.sampler_browser()
        self.tap_sampler(b)
        self.open_folder(b, "Big")
        b._select_nav_index(self.row(b, "Deep Bass"))
        self.assertEqual(b.detail_patch["name"], "Deep Bass")
        name_lines, *_ = b._detail_title_block()
        self.assertEqual("".join(name_lines), "Deep Bass")
        self.assertEqual(b._engine_slot_list[1].title, "Deep Bass")
        self.assertEqual(b.screen_state, Screen.BROWSER)

    def test_a_tap_writes_the_choice_and_restarts_only_for_a_new_font(self):
        b = self.sampler_browser()
        self.tap_sampler(b)
        self.open_folder(b, "Big")
        with mock.patch.object(es, "restart_sampler", return_value=True) as restart:
            b._select_nav_index(self.row(b, "Deep Bass"))
            self.assertEqual(restart.call_count, 1)
            self.assertEqual(es.load_choice(self.choice).font, self.big)
            self.assertEqual((es.load_choice(self.choice).bank, es.load_choice(self.choice).program), (0, 32))
            b._select_nav_index(self.row(b, "Grand"))
            self.assertEqual(restart.call_count, 1, "same font: the router applies the preset over MIDI")
        self.assertEqual(es.load_choice(self.choice).program, 0)

    def test_surge_never_hears_about_a_sampler_tap(self):
        b = self.sampler_browser()
        self.tap_sampler(b)
        self.open_folder(b, "Big")
        b.loader.osc_enabled = True
        b._select_nav_index(self.row(b, "Deep Bass"))
        b.loader.load_patch.assert_not_called()
        b.surge_scanner.save_last_patch.assert_not_called()
        self.assertEqual(b.surge_session.loaded_patch_info["name"], "Kick")

    def test_all_opens_the_full_screen_a_to_z_list_as_surges_does(self):
        """Mitch, 2026-12-03: the Sampler's All is Surge's full-screen A-Z (a
        search goes there later), not the "All presets" folder in the nav panel."""
        b = self.sampler_browser()
        self.tap_sampler(b)
        self.assertIsNone(b.provider.all_category())
        b._enter_all_patches()
        self.assertEqual(b.left_nav_mode, LeftNavMode.ALL_PATCHES)
        rows = b.all_patches_flat
        keys = [r["stable_key"] for r in rows]
        self.assertEqual(len(keys), len(set(keys)), "each preset once: not the All presets copies too")
        self.assertEqual(len(keys), len(b.provider.catalog.get_patches_in_category(ALL_LABEL)))
        names = [r["name"].casefold() for r in rows]
        self.assertEqual(names, sorted(names))
        self.assertNotIn(ALL_LABEL, {r["category"] for r in rows}, "the subtitle names the font")

    def test_a_tap_in_the_a_to_z_list_loads_the_preset(self):
        b = self.sampler_browser()
        self.tap_sampler(b)
        b._enter_all_patches()
        idx = next(i for i, r in enumerate(b._all_patches_display_flat) if r["name"] == "Deep Bass")
        with mock.patch.object(es, "restart_sampler", return_value=True):
            b._select_nav_index(idx)
        self.assertEqual(b.detail_patch["name"], "Deep Bass")
        self.assertEqual((es.load_choice(self.choice).font, es.load_choice(self.choice).program), (self.big, 32))
        b.loader.load_patch.assert_not_called()

    def test_the_font_is_a_subtitle_only_on_a_repeated_name(self):
        b = self.sampler_browser()
        self.tap_sampler(b)
        self.open_folder(b, ALL_LABEL)
        subs = {e["patch"]["name"]: e.get("subtitle") for e in b._browse_nav_entries if e["kind"] == "patch"}
        self.assertEqual(subs["Solo Thing"], None)
        grands = [e for e in b._browse_nav_entries if e["kind"] == "patch" and e["patch"]["name"] == "Grand"]
        self.assertEqual(sorted(e["subtitle"] for e in grands), ["Big", "Other"])

    def test_hearting_a_preset_goes_to_the_samplers_favourites_only(self):
        b = self.sampler_browser()
        self.tap_sampler(b)
        self.open_folder(b, "Big")
        b._select_nav_index(self.row(b, "Deep Bass"))
        b._toggle_favorites()
        self.assertTrue((self.root / "sampler-fav.json").exists())
        b.surge_scanner.add_patch_to_favorites.assert_not_called()
        self.open_folder(b, FAVORITES_LABEL)
        self.assertEqual([e["patch"]["name"] for e in b._browse_nav_entries if e["kind"] == "patch"], ["Deep Bass"])

    def test_the_tab_opens_in_the_folder_of_the_playing_preset_as_surges_does(self):
        """P9: Surge opens inside its last patch's folder with it selected and
        scrolled to; the Sampler's first visit is the same, not a folder list."""
        es.set_choice(self.big, self.choice, es.Preset(0, 32, "Deep Bass"))
        b = self.sampler_browser()
        self.tap_sampler(b)
        self.assertEqual(b.left_nav_mode, LeftNavMode.PATCHES)
        self.assertEqual(b._browse_category_name(), "Big")
        self.assertEqual(b.browse_folder_index, b.loaded_folder_index)
        self.assertEqual(b.detail_patch["name"], "Deep Bass")
        self.assertEqual(b.loaded_patch_info["name"], "Deep Bass")
        marked = b._browse_nav_entries[b.nav_list.loaded_marker_index]
        self.assertEqual(marked["patch"]["name"], "Deep Bass", "the playing row is marked")
        self.assertEqual(b.nav_list.highlight_index, b.nav_list.loaded_marker_index, "and selected")

    def test_with_nothing_playing_it_opens_on_its_first_folder_as_surge_with_no_last_patch_does(self):
        b = self.sampler_browser()
        self.tap_sampler(b)
        self.assertEqual(b.left_nav_mode, LeftNavMode.PATCHES)
        self.assertEqual(b.browse_folder_index, 0)
        self.assertIsNone(b.detail_patch)

    def test_a_session_opens_on_a_row_the_one_way(self):
        from patch_browser.nav_session import NavSession

        session = NavSession(categories=["A", "B", "C"])
        session.open_on({"name": "x", "category": "C", "path": "/x", "inner_segments": ("s",)})
        self.assertEqual((session.left_nav_mode, session.browse_folder_index, session.loaded_folder_index), (LeftNavMode.PATCHES, 2, 2))
        self.assertEqual((session.browse_inner_segments, session.detail_patch["name"]), (("s",), "x"))

    def test_a_first_visit_shows_the_preset_already_playing(self):
        es.set_choice(self.big, self.choice, es.Preset(0, 32, "Deep Bass"))
        b = self.sampler_browser()
        self.tap_sampler(b)
        self.assertEqual(b.detail_patch["name"], "Deep Bass")
        self.assertEqual(b.detail_patch["category"], "Big")

    def test_losing_the_sampler_slot_returns_to_surge(self):
        b = self.sampler_browser()
        self.tap_sampler(b)
        self.publish(ROW_LUMI, sampler=False, provisioned=False)
        b._refresh_engine_slots(force=True)
        self.assertEqual(b.active_engine, "surge")


class SurgeTab(ProviderCase):
    def test_surge_is_the_default_provider_and_keeps_its_lists(self):
        b = self.sampler_browser()
        self.assertIsInstance(b.provider, SurgeProvider)
        self.assertIs(b.scanner, b.surge_scanner)
        self.assertIsNone(b.provider.all_category())
        self.assertFalse(b.provider.sectioned("Bass"))
        self.assertTrue(b.provider.sectioned("!Quick Access"))

    def test_surge_all_is_still_the_a_z_list(self):
        b = self.sampler_browser()
        b.surge_scanner.scan_lock = threading.Lock()
        b.surge_scanner.patches = {}
        b._enter_all_patches()
        self.assertEqual(b.left_nav_mode, LeftNavMode.ALL_PATCHES)

    def test_providers_have_the_protocol_shape(self):
        b = self.sampler_browser()
        for engine in ("surge", "sampler"):
            provider = b.providers[engine]
            for name in EngineProvider.__annotations__.keys() | {n for n in dir(EngineProvider) if not n.startswith("_")}:
                self.assertTrue(hasattr(provider, name), (engine, name))
        self.assertIsInstance(b.providers["sampler"], SamplerProvider)


class NoEngineIdentityInTheBrowser(unittest.TestCase):
    """The draw, patches, layout and input code never asks which engine is up:
    that is the active provider's and session's job. There is no allow-list."""

    #: Names that say which engine is up, and the ways of asking without a name:
    #: a type check against a provider or item class, an item's engine tag, a
    #: sampler key's `sf:` prefix (P11).
    PATTERN = re.compile(
        r"sampler_active|_sampler_slot_active|active_engine|ENGINE_(?:SURGE|SAMPLER)|[\"'](?:sampler|surge)[\"']"
        r"|engine_slot_rects"
        r"|is_sampler_(?:item|key)\b|isinstance\([^)]*(?:Provider|Item)|\.engine\s*[=!]=|[\"']engine[\"']"
        r"|[\"']sf:|KEY_PREFIX|parse_key\("
    )
    MODULES = (
        "touch_browser_draw", "touch_browser_patches", "touch_browser_layout", "touch_browser_input",
        "touch_browser_nav", "touch_browser_context", "touch_browser_instruments", "touch_browser_evdev",
        "touch_browser_prefs", "touch_browser_settings", "touch_browser_mixer", "touch_browser_normalization",
        "mixer_controls",
    )

    def test_no_new_engine_identity_checks(self):
        found = set()
        for module in self.MODULES:
            for line in (REPO / "patch_browser" / f"{module}.py").read_text().splitlines():
                code = line.split("#")[0].strip()
                if self.PATTERN.search(code):
                    found.add((module, code))
        self.assertEqual(found, set(), "an engine-identity check: ask the provider or the session")


if __name__ == "__main__":
    unittest.main()


class CalibrationScopeFollowsSurge(ProviderCase):
    """Q1: calibration is Surge's, so its targets come from Surge's catalog
    whichever tab is up."""

    def test_the_sampler_tab_counts_surge_quick_select_patches(self):
        b = self.sampler_browser()
        label = favorites_display_name()
        b.surge_scanner.patches = {label: [{"name": f"P{i}", "path": f"/p/P{i}.fxp"} for i in range(3)]}
        b.loader.normalization.list_missing.side_effect = lambda patches: [p["name"] for p in patches]
        on_surge = b._calibration_scope_stats(CalibrateMode.MISSING_ONLY)
        self.tap_sampler(b)
        self.assertEqual(b.active_engine, "sampler")
        self.assertEqual(b._calibration_scope_stats(CalibrateMode.MISSING_ONLY), on_surge)
        self.assertEqual(on_surge[0], 3)
