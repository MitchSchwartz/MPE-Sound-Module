"""Sampler B as an engine provider: the Sampler on B's files, sharing A's
catalog, favourites and per-preset stores, with its own tab, navigator session,
choice and effects model; "Empty this slot" from a long-press on its tab."""

from __future__ import annotations

import os
import unittest
from pathlib import Path
from unittest import mock

from tests.fake_pygame import install_fake_pygame

install_fake_pygame()

from patch_browser import engine_registry  # noqa: E402
from patch_browser import engine_slots as es  # noqa: E402
from patch_browser.nav_session import NavSession  # noqa: E402
from patch_browser.sampler_provider import SamplerBProvider, SamplerProvider  # noqa: E402
from patch_browser.touch_ui_enums import Screen  # noqa: E402
from tests.test_engine_provider import ProviderCase  # noqa: E402
from tests.test_engine_slots import ROW_LUMI, live  # noqa: E402


class Registry(unittest.TestCase):
    def test_b_is_one_class_and_one_line_after_a(self):
        self.assertEqual([c.engine for c in engine_registry.PROVIDERS], ["surge", "sampler", "sampler_b"])
        self.assertTrue(issubclass(SamplerBProvider, SamplerProvider))
        self.assertEqual(SamplerBProvider.slot_id, es.SLOT_B)
        self.assertEqual(SamplerProvider.slot_id, es.SLOT_A)


class BWithA(ProviderCase):
    def setUp(self):
        super().setUp()
        self.choice_b = es.CHOICE_FILE_B

    def browser(self):
        b = self.sampler_browser()
        self.a, self.b_prov = b.providers["sampler"], b.providers["sampler_b"]
        return b

    def tap(self, b, engine):
        rect = b.engine_slot_rects[engine]
        b._handle_browser_tap((rect.x + rect.w // 2, rect.y + rect.h // 2))

    def test_the_catalog_the_stores_and_the_favourites_are_shared(self):
        b = self.browser()
        self.assertIs(self.b_prov.catalog, self.a.catalog)
        self.assertIs(self.b_prov.stores, self.a.stores)
        replaced = object()
        self.a.catalog = replaced
        self.assertIs(self.b_prov.catalog, replaced, "A's catalog set later (a rescan) is B's too")

    def test_the_session_and_the_effects_model_are_per_slot(self):
        b = self.browser()
        self.assertIsInstance(self.b_prov.session, NavSession)
        self.assertIsNot(self.b_prov.session, self.a.session)
        self.assertIsNot(b.sessions["sampler_b"], b.sessions["sampler"])
        self.assertIsNot(self.b_prov.fx, self.a.fx)
        self.assertNotEqual(self.b_prov.fx._route_path, self.a.fx._route_path)

    def test_there_are_three_tabs_with_a_and_b_labelled(self):
        b = self.browser()
        self.assertEqual([s.engine for s in b._engine_slot_list], ["surge", "sampler", "sampler_b"])
        self.assertEqual([s.label for s in b._engine_slot_list], ["SURGE", "SAMPLER A", "SAMPLER B"])
        self.assertEqual(set(b.engine_slot_rects), {"surge", "sampler", "sampler_b"})

    def test_b_reads_empty_until_a_preset_is_chosen_and_a_does_not(self):
        b = self.browser()
        slots = {s.engine: s for s in b._engine_slot_list}
        self.assertEqual(slots["sampler_b"].title, "Empty")
        self.assertNotEqual(slots["sampler"].title, "Empty")

    def test_no_sampler_on_the_unit_means_no_b_tab_either(self):
        self.publish(ROW_LUMI, sampler=False)
        b = self._make_browser(fx_enabled=False)
        b._refresh_engine_slots(force=True)
        self.assertEqual([s.engine for s in b._engine_slot_list], ["surge"])

    def test_a_tap_on_b_tab_lists_the_shared_folders_in_its_own_session(self):
        b = self.browser()
        self.tap(b, "sampler_b")
        self.assertEqual(b.active_engine, "sampler_b")
        self.assertEqual(b.categories, self.a.catalog.get_categories())
        self.assertIs(b.session, b.sessions["sampler_b"])

    def test_a_preset_tapped_on_b_saves_bs_choice_only_and_shows_on_bs_tab(self):
        b = self.browser()
        self.tap(b, "sampler_b")
        b._enter_folder(b.categories.index("Big"))
        before = es.load_choice()
        with mock.patch.object(es, "restart_sampler", return_value=True) as restart:
            b._select_nav_index(self.row(b, "Deep Bass"))
        restart.assert_called_once()
        self.assertEqual(es.load_choice(slot=es.SLOT_B), es.Choice(self.big, 0, 32))
        self.assertEqual(es.load_choice(), before, "A's choice is untouched")
        slots = {s.engine: s for s in b._engine_slot_list}
        self.assertEqual(slots["sampler_b"].title, "Deep Bass")

    def test_a_font_the_engine_would_refuse_as_bs_is_refused_here_with_no_restart(self):
        from tests.sf2_builder import make_sf2

        make_sf2(self.fonts / "High.sf2", [(0, 0, "Low"), (4096, 0, "Too High")])
        b = self.browser()
        self.tap(b, "sampler_b")
        b._enter_folder(b.categories.index("High"))
        with mock.patch.object(es, "restart_sampler", return_value=True) as restart:
            b._select_nav_index(self.row(b, "Low"))
        restart.assert_not_called()
        self.assertIsNone(es.load_choice(slot=es.SLOT_B), "nothing was saved")
        self.assertIn("Sampler B cannot use", b.toast_message)

    def test_a_preset_on_a_font_the_engine_already_loaded_restarts_nothing(self):
        b = self.browser()
        marker = self.root / "ready"
        marker.write_text(f"{self.big}\t0\n")
        self.enterContext(mock.patch.dict(os.environ, {"MPE_SAMPLER_READY_FILE": str(marker)}))
        self.tap(b, "sampler_b")
        b._enter_folder(b.categories.index("Big"))
        with mock.patch.object(es, "restart_sampler", return_value=True) as restart:
            b._select_nav_index(self.row(b, "Deep Bass"))
        restart.assert_not_called()
        self.assertEqual(es.load_choice(slot=es.SLOT_B).font, self.big)

    def test_the_one_settings_switch_is_as_and_b_has_none(self):
        b = self.browser()
        self.assertIsNone(self.b_prov.settings_toggle())
        self.assertEqual([engine for engine, _t in b._engine_toggles()].count("sampler"), 1)
        self.assertNotIn("sampler_b", [engine for engine, _t in b._engine_toggles()])

    def test_the_per_preset_stores_are_shared_so_b_edits_what_a_reads(self):
        self.browser()
        patch = {"name": "Deep Bass", "category": "Big", "path": str(self.big), "bank": 0, "program": 32,
                 "stable_key": "sf:system:Big.sf2:0:32", "engine": "sampler"}
        self.b_prov.stores.norm.set_trim_db("Deep Bass", -6.0, persist=False)
        self.assertEqual(self.a.stores.norm.get_trim_db("Deep Bass"), -6.0)


class EmptyThisSlot(ProviderCase):
    def browser(self):
        b = self.sampler_browser()
        self.b_prov = b.providers["sampler_b"]
        return b

    def long_press(self, b, engine):
        rect = b.engine_slot_rects[engine]
        pos = (rect.x + rect.w // 2, rect.y + rect.h // 2)
        b._engine_slot_pointer_down(pos)
        if b._engine_slot_press is not None:
            b._engine_slot_press["started"] -= 5.0
        b._tick_engine_slot_press()
        return pos

    def choose_b(self, font):
        es.set_choice(font, preset=es.Preset(0, 0, "Grand"), slot=es.SLOT_B)

    def test_long_press_on_bs_tab_offers_empty_this_slot(self):
        b = self.browser()
        self.long_press(b, "sampler_b")
        self.assertEqual(b.screen_state, Screen.CONTEXT_MENU)
        self.assertEqual(b._context_menu_actions, [("empty_slot", "Empty this slot")])

    def test_surge_and_a_tabs_have_no_such_menu(self):
        b = self.browser()
        for engine in ("surge", "sampler"):
            self.long_press(b, engine)
            self.assertEqual(b.screen_state, Screen.BROWSER, engine)

    def test_a_short_press_is_still_a_tab_switch(self):
        b = self.browser()
        rect = b.engine_slot_rects["sampler_b"]
        pos = (rect.x + rect.w // 2, rect.y + rect.h // 2)
        b._engine_slot_pointer_down(pos)
        b._tick_engine_slot_press()
        self.assertEqual(b.screen_state, Screen.BROWSER)
        b._handle_browser_tap(pos)
        self.assertEqual(b.active_engine, "sampler_b")

    def test_the_tap_that_ends_a_long_press_does_not_switch_tabs(self):
        b = self.browser()
        pos = self.long_press(b, "sampler_b")
        b._close_context_menu()
        b._handle_browser_tap(pos)
        self.assertEqual(b.active_engine, "surge")

    def test_emptying_clears_bs_choice_and_the_slot_reads_empty(self):
        b = self.browser()
        self.choose_b(self.big)
        b._refresh_engine_slots(force=True)
        self.long_press(b, "sampler_b")
        b._execute_context_action("empty_slot")
        self.assertFalse(es.CHOICE_FILE_B.exists())
        self.assertEqual(b.screen_state, Screen.BROWSER)
        b._refresh_engine_slots(force=True)
        slots = {s.engine: s for s in b._engine_slot_list}
        self.assertEqual(slots["sampler_b"].title, "Empty")

    def test_it_restarts_only_when_bs_font_was_loaded_just_for_b(self):
        marker = self.root / "ready"
        self.enterContext(mock.patch.dict(os.environ, {"MPE_SAMPLER_READY_FILE": str(marker)}))
        es.set_choice(self.big)  # A plays Big
        cases = (
            (self.other, f"{self.big}\t0\n{self.other}\t4096\n", True),   # B's own extra font
            (self.big, f"{self.big}\t0\n", False),                          # the font A plays too
            (self.other, "", False),                                        # nothing loaded for it
        )
        for font, text, restarts in cases:
            self.choose_b(font)
            marker.write_text(text)
            with mock.patch.object(es, "restart_sampler", return_value=True) as restart:
                self.assertEqual(es.empty_slot(), (True, None))
            self.assertEqual(restart.called, restarts, text)
            self.assertFalse(es.CHOICE_FILE_B.exists())

    def test_a_font_a_has_since_taken_at_the_offset_is_not_unloaded(self):
        marker = self.root / "ready"
        self.enterContext(mock.patch.dict(os.environ, {"MPE_SAMPLER_READY_FILE": str(marker)}))
        marker.write_text(f"{self.big}\t0\n{self.other}\t4096\n")
        es.set_choice(self.other)  # A took B's font with no restart
        self.choose_b(self.other)
        with mock.patch.object(es, "restart_sampler", return_value=True) as restart:
            es.empty_slot()
        restart.assert_not_called()

    def test_emptying_an_already_empty_slot_is_harmless(self):
        with mock.patch.object(es, "restart_sampler", return_value=True) as restart:
            self.assertEqual(es.empty_slot(), (True, None))
        restart.assert_not_called()


if __name__ == "__main__":
    unittest.main()
