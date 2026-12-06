"""The Rack's "+" and emptying a slot: adding a slot, emptying either Sampler slot
through the X button and its confirmation, and the card colours."""

from __future__ import annotations

import os
import unittest
from pathlib import Path
from unittest import mock

from tests.fake_pygame import install_fake_pygame

install_fake_pygame()

from patch_browser import engine_slots as es  # noqa: E402
from patch_browser import engine_switch, font_memory, rack_home  # noqa: E402
from patch_browser.engine_provider import ToggleResult  # noqa: E402
from patch_browser.context_menu import ContextTarget, build_context_actions  # noqa: E402
from patch_browser.touch_ui_constants import LONG_PRESS_S  # noqa: E402
from patch_browser.touch_ui_enums import LeftNavMode, Screen  # noqa: E402
from tests.test_engine_slots import ROW_LUMI  # noqa: E402
from tests.test_rack_home import _CardsCase, _RackCase, center  # noqa: E402

MB = 1024 * 1024


class _AddRemove(_CardsCase):
    def setUp(self):
        super().setUp()
        import sys

        # One pygame for every browser module (see test_rack_home._RackCase).
        for name, module in list(sys.modules.items()):
            if name.startswith("patch_browser.") and getattr(module, "pygame", None) is not sys.modules["pygame"]:
                if hasattr(module, "pygame"):
                    patcher = mock.patch.object(module, "pygame", sys.modules["pygame"])
                    patcher.start()
                    self.addCleanup(patcher.stop)

    def settle(self, b):
        b._refresh_engine_slots(force=True)
        b._layout()

    def empty_a(self):
        es._write_choice_text(f"{es.A_EMPTY}\n", es.SLOT_A)

    def long_press(self, b, pos):
        b._engine_slot_pointer_down(pos)
        if b._engine_slot_press is not None:
            b._engine_slot_press["started"] -= LONG_PRESS_S + 1
        b._tick_engine_slot_press()

    def confirm_empty(self, b, path="pygame"):
        """Tap Empty on the open confirmation, as a finger does."""
        self.assertEqual(b.screen_state, Screen.EMPTY_CONFIRM)
        _RackCase.tap(self, path, b, center(b._empty_confirm_empty))


class PlusAddsASlot(_AddRemove):
    def test_with_the_sampler_off_plus_starts_it_and_shows_the_loader(self):
        engine_switch.set_off("sampler", True)
        self.publish(ROW_LUMI, sampler=False, provisioned=True)
        b = self._make_browser(fx_enabled=False)
        b.screen_state = Screen.BROWSER
        self.settle(b)
        self.assertEqual(b._rack_slots.add, es.ADD_SAMPLER_ON)
        with mock.patch.object(es, "restart_sampler", return_value=True) as restart:
            b._handle_browser_tap(center(b.rack_plus_rect))
        restart.assert_called_once()
        self.assertTrue(b._loader_toast_active)
        self.assertTrue(b.toast_message.startswith("Loading "))
        self.assertEqual(b.home_view, "rack", "it stays on the Rack")

    def test_the_label_names_what_it_adds(self):
        seen = []
        b = self.rack(2)
        real = b.font_xs.render
        with mock.patch.object(b.font_xs, "render", side_effect=lambda t, *a, **k: seen.append(t) or real(t, *a, **k)):
            b._draw_browser()
        self.assertIn("Add B", seen)
        self.assertNotIn("Add Sampler", seen)
        engine_switch.set_off("sampler", True)
        self.publish(ROW_LUMI, sampler=False, provisioned=True)
        b._refresh_engine_slots(force=True)
        seen.clear()
        with mock.patch.object(b.font_xs, "render", side_effect=lambda t, *a, **k: seen.append(t) or real(t, *a, **k)):
            b._draw_browser()
        self.assertIn("Add Sampler", seen)

    def test_the_rack_bar_has_no_title_in_its_top_left(self):
        seen = []
        b = self.rack(2)
        real = b.font_md.render
        with mock.patch.object(b.font_md, "render", side_effect=lambda t, *a, **k: seen.append(t) or real(t, *a, **k)):
            b._draw_browser()
        self.assertNotIn("MPE", seen, "the top left is kept for the current scene (release 3)")

    def test_with_b_empty_plus_opens_bs_font_list_and_the_rack_is_unchanged_until_a_preset(self):
        b = self.rack(2)
        b._handle_browser_tap(center(b.rack_plus_rect))
        self.assertEqual((b.home_view, b.active_engine), ("patch", "sampler_b"))
        self.assertEqual(b.left_nav_mode, LeftNavMode.FOLDERS, "the font list, with the memory greying")
        self.assertEqual(b._rack_slots.engines, ("surge", "sampler"))
        # Back without a preset: the Rack is as it was and Surge's accent returns.
        b._handle_browser_tap(center(b.rack_back_btn))
        self.assertEqual(b.home_view, "rack")
        self.assertEqual(tuple(b.rack_cards), ("surge", "sampler"))
        self.assertGreater(b.rack_plus_rect.w, 0)
        self.assertEqual(b.active_engine, "surge")

    def test_tapping_a_preset_adds_b_to_the_rack(self):
        b = self.rack(2)
        b._handle_browser_tap(center(b.rack_plus_rect))
        b._enter_folder(b.categories.index("Big"))
        with mock.patch.object(es, "restart_sampler", return_value=True):
            b._select_nav_index(self.row(b, "Deep Bass"))
        self.settle(b)
        self.assertEqual(b._rack_slots.engines, ("surge", "sampler", "sampler_b"))
        b._handle_browser_tap(center(b.rack_back_btn))
        self.assertEqual(tuple(b.rack_cards), ("surge", "sampler", "sampler_b"))
        self.assertEqual(b.rack_plus_rect.w, 0)

    def test_with_a_empty_plus_adds_a_before_b(self):
        self.give_b_a_preset()
        self.empty_a()
        b = self.rack(3)
        self.assertEqual(b._rack_slots, es.RackSlots(("surge", "sampler_b"), es.ADD_SAMPLER_A))
        self.assertEqual(tuple(b.rack_cards), ("surge", "sampler_b"))
        b._handle_browser_tap(center(b.rack_plus_rect))
        self.assertEqual((b.home_view, b.active_engine), ("patch", "sampler"))
        self.assertEqual(b.left_nav_mode, LeftNavMode.FOLDERS)
        b._enter_folder(b.categories.index("Big"))
        with mock.patch.object(es, "restart_sampler", return_value=True):
            b._select_nav_index(self.row(b, "Deep Bass"))
        self.settle(b)
        self.assertEqual(b._rack_slots.engines, ("surge", "sampler", "sampler_b"))

    def test_the_plus_label_says_add_sampler_when_both_slots_are_empty(self):
        self.empty_a()
        b = self.rack(2)
        self.assertEqual(b._rack_slots, es.RackSlots(("surge",), es.ADD_SAMPLER_A))
        seen = []
        real = b.font_xs.render
        with mock.patch.object(b.font_xs, "render", side_effect=lambda t, *a, **k: seen.append(t) or real(t, *a, **k)):
            b._draw_browser()
        self.assertIn("Add Sampler", seen)
        self.assertNotIn("Add A", seen)

    def test_the_plus_label_says_add_a_when_a_is_empty(self):
        self.give_b_a_preset()
        self.empty_a()
        b = self.rack(3)
        seen = []
        real = b.font_xs.render
        with mock.patch.object(b.font_xs, "render", side_effect=lambda t, *a, **k: seen.append(t) or real(t, *a, **k)):
            b._draw_browser()
        self.assertIn("Add A", seen)


class TabsFollowTheRack(_AddRemove):
    def test_no_tab_reads_off_or_empty_with_the_switch_on(self):
        self.give_b_a_preset()
        b = self.rack(3)
        b._show_patch_view()
        titles = [s.title for s in b._engine_tab_slots]
        self.assertEqual(len(titles), 3)
        self.assertFalse({es.OFF_TITLE, es.EMPTY_TITLE} & set(titles), titles)
        # Sampler off: the Patch screen has Surge alone (the one-engine bar).
        engine_switch.set_off("sampler", True)
        self.publish(ROW_LUMI, sampler=False, provisioned=True)
        b._refresh_engine_slots(force=True)
        self.assertEqual([s.engine for s in b._engine_tab_slots], ["surge"])

    def test_the_browsed_slot_is_a_tab_but_reads_choose_not_empty(self):
        b = self.rack(2)
        b._handle_browser_tap(center(b.rack_plus_rect))
        engines = [s.engine for s in b._engine_tab_slots]
        self.assertEqual(engines, ["surge", "sampler", "sampler_b"])
        b_tab = next(s for s in b._engine_tab_slots if s.engine == "sampler_b")
        self.assertNotEqual(b_tab.title, es.EMPTY_TITLE)

    def test_with_the_switch_off_the_tabs_are_release_1s_off_and_empty_included(self):
        with mock.patch.dict(os.environ, {rack_home.RACK_HOME_ENV: "0"}):
            b = self.sampler_browser()
            titles = {s.engine: s.title for s in b._engine_tab_slots}
            self.assertEqual(titles["sampler_b"], es.EMPTY_TITLE)
            engine_switch.set_off("sampler", True)
            self.publish(ROW_LUMI, sampler=False, provisioned=True)
            b._refresh_engine_slots(force=True)
            self.assertEqual({s.engine: s.title for s in b._engine_tab_slots}["sampler"], es.OFF_TITLE)


class SlotMenu(_AddRemove):
    def test_the_unload_button_is_on_each_sampler_card_and_never_on_surge(self):
        b = self.rack(3)
        cards = b.rack_cards
        self.assertEqual(cards["surge"].menu_rect.w, 0, "Surge cannot be removed")
        for engine in ("sampler", "sampler_b"):
            r = cards[engine].menu_rect
            self.assertGreaterEqual((r.w, r.h), (40, 40))
            self.assertLessEqual(r.right, cards[engine].expand_rect.x, "left of the expand button")
            self.assertLessEqual(cards[engine].label_rect.right, r.x, "the small text stops short of it")

    def test_the_button_is_drawn_as_an_x_in_a_circle_outline_not_a_minus(self):
        import pygame

        b = self.rack(3)
        r = b.rack_cards["sampler"].menu_rect
        with mock.patch.object(pygame.draw, "line") as line, mock.patch.object(pygame.draw, "circle") as circle:
            b._draw_unload_button(r)
        (_surf, _color, center_xy, radius), _kw = circle.call_args[0][:4], {}
        width = circle.call_args[0][4] if len(circle.call_args[0]) > 4 else circle.call_args[1].get("width", 0)
        self.assertEqual(center_xy, (r.centerx, r.centery))
        self.assertGreaterEqual(width, 1, "an outline, not a disc")
        self.assertLess(radius * 2, min(r.w, r.h), "the ring sits inside the hit target")
        self.assertEqual(line.call_count, 2, "two strokes make the X")
        slopes = set()
        for call in line.call_args_list:
            (_surf, _color, start, end, line_w), _kw = call
            dx, dy = end[0] - start[0], end[1] - start[1]
            self.assertEqual(abs(dx), abs(dy), "diagonal")
            self.assertGreaterEqual(abs(dx), 8)
            self.assertLess(abs(dx), radius * 2, "the X is inside the ring")
            self.assertEqual(((start[0] + end[0]) / 2, (start[1] + end[1]) / 2), (r.centerx, r.centery))
            self.assertGreaterEqual(line_w, 2)
            slopes.add(dx * dy > 0)
        self.assertEqual(slopes, {True, False}, "one stroke each way")

    def test_the_card_header_icons_have_no_filled_box(self):
        import pygame

        b = self.rack(3)
        card = b.rack_cards["sampler"]
        for name, draw, rect in (
            ("minus", b._draw_unload_button, card.menu_rect),
            ("expand", lambda r: b._draw_expand_icon(r, collapse=False), card.expand_rect),
            ("collapse", lambda r: b._draw_expand_icon(r, collapse=True), card.expand_rect),
        ):
            with self.subTest(icon=name), mock.patch.object(pygame.draw, "rect") as boxes:
                draw(rect)
            boxes.assert_not_called()
        self.assertGreaterEqual((card.expand_rect.w, card.expand_rect.h), (40, 40), "the hit target stays")
        self.assertGreaterEqual((card.menu_rect.w, card.menu_rect.h), (40, 40))

    def test_no_filled_box_behind_the_icons_on_a_whole_rack_and_patch_screen(self):
        import pygame

        b = self.rack(3)
        boxes = []
        real = pygame.draw.rect

        def spy(surface, colour, r, *args, **kwargs):
            boxes.append((r.x, r.y, r.w, r.h) if hasattr(r, "x") else tuple(r))
            return real(surface, colour, r, *args, **kwargs)

        with mock.patch.object(pygame.draw, "rect", side_effect=spy):
            b._draw_rack()
        for engine, card in b.rack_cards.items():
            for rect in (card.expand_rect, card.menu_rect):
                if rect.w > 0:
                    self.assertNotIn((rect.x, rect.y, rect.w, rect.h), boxes, engine)
        boxes.clear()
        b._open_patch_screen("sampler")
        with mock.patch.object(pygame.draw, "rect", side_effect=spy):
            b._draw_main_detail()

    def test_tapping_the_minus_opens_the_confirmation_for_that_slot(self):
        b = self.rack(3)
        for engine, title in (("sampler", "Empty Sampler A?"), ("sampler_b", "Empty Sampler B?")):
            b.screen_state = Screen.BROWSER
            with self.subTest(engine=engine):
                b._handle_browser_tap(center(b.rack_cards[engine].menu_rect))
                self.assertEqual(b.screen_state, Screen.EMPTY_CONFIRM)
                self.assertEqual((b._empty_confirm_engine, b._empty_confirm_title), (engine, title))
                b._draw_empty_confirm()

    def test_a_long_press_on_a_cards_header_opens_nothing_the_circled_x_is_the_way(self):
        b = self.rack(3)
        for engine, card in b.rack_cards.items():
            for rect in (card.name_rect, card.label_rect):
                with self.subTest(engine=engine, rect=rect):
                    self.long_press(b, center(rect))
                    self.assertEqual(b.screen_state, Screen.BROWSER)
                    self.assertIsNone(b._engine_slot_press, "no press is tracked on the heading")
        b = self.rack(3)
        b._handle_browser_tap(center(b.rack_cards["sampler"].menu_rect))
        self.assertEqual(b.screen_state, Screen.EMPTY_CONFIRM)

    def test_the_patch_screen_has_no_unload_control_on_any_tab(self):
        b = self.rack(3)
        for engine in ("surge", "sampler", "sampler_b"):
            with self.subTest(engine=engine):
                b._open_patch_screen(engine)
                self.assertEqual(getattr(b, "slot_menu_btn", None), None)
                with mock.patch.object(b, "_draw_unload_button") as draw:
                    b._draw_main_detail()
                draw.assert_not_called()
                b._handle_browser_tap((b.main_rect.right - 28, b.main_rect.y + 28))
                self.assertEqual(b.screen_state, Screen.BROWSER)

    def test_the_patch_screen_has_no_minus_with_the_switch_off(self):
        with mock.patch.dict(os.environ, {rack_home.RACK_HOME_ENV: "0"}):
            b = self.sampler_browser()
            b._set_active_engine("sampler")
            self.assertEqual(getattr(b, "slot_menu_btn", None), None)

    def test_the_confirmation_says_what_emptying_frees(self):
        b = self.rack(3)
        with mock.patch.object(font_memory, "estimate_bytes", return_value=123 * MB) as estimate:
            b._handle_browser_tap(center(b.rack_cards["sampler_b"].menu_rect))
        self.assertIn(Path(self.big), [Path(c.args[0]) for c in estimate.call_args_list])
        self.assertEqual(b._empty_confirm_memory, "Frees ~123 MB")

    def test_the_x_tap_never_waits_on_a_font_parse(self):
        """The popup opens on the UI thread: an sf3 not parsed yet must not be
        parsed there. Every estimate is asked with wait=False, and an unknown
        size gives a line without a number."""
        from patch_browser import sampler_provider

        for engine in ("sampler", "sampler_b"):
            b = self.rack(3)
            with mock.patch.object(font_memory, "estimate_bytes", return_value=None) as estimate:
                b._handle_browser_tap(center(b.rack_cards[engine].menu_rect))
            with self.subTest(engine=engine):
                self.assertEqual(b.screen_state, Screen.EMPTY_CONFIRM)
                self.assertTrue(estimate.call_args_list)
                self.assertEqual([c for c in estimate.call_args_list if c.kwargs.get("wait", True)], [])
                self.assertEqual(b._empty_confirm_memory, sampler_provider.FREES_UNKNOWN)

    def test_a_font_the_other_slot_plays_is_not_freed_and_the_line_says_which(self):
        es.set_choice(self.big, slot=es.SLOT_A)
        self.give_b_a_preset()  # B on Big too
        b = self.rack(3)
        with mock.patch.object(font_memory, "estimate_bytes", return_value=99 * MB):
            b._handle_browser_tap(center(b.rack_cards["sampler"].menu_rect))
        self.assertEqual(b._empty_confirm_memory, "Font stays loaded (used by B)")

    def test_there_is_no_turn_the_sampler_off_anywhere_in_the_slot_controls(self):
        b = self.rack(3)
        b._handle_browser_tap(center(b.rack_cards["sampler"].menu_rect))
        self.assertEqual(b._context_menu_actions, [], "no action sheet: a two-button confirmation")
        with mock.patch.object(es, "stop_sampler", return_value=True) as stop:
            b._run_slot_action("sampler_off", "sampler")
        stop.assert_not_called()
        self.assertFalse(b.providers["sampler"].off)
        self.assertEqual(build_context_actions(ContextTarget(kind="slot", category="sampler"),
                                               is_favorited=False), [("empty_slot", "Empty this slot")])

    def test_release_1s_b_tab_menu_is_still_the_one_row(self):
        with mock.patch.dict(os.environ, {rack_home.RACK_HOME_ENV: "0"}):
            b = self.sampler_browser()
            rect = b.engine_slot_rects["sampler_b"]
            self.long_press(b, center(rect))
            self.assertEqual(b._context_menu_actions, [("empty_slot", "Empty this slot")])


class EmptyingASlot(_AddRemove):
    def test_emptying_a_leaves_bs_font_and_preset_and_a_card_goes(self):
        es.set_choice(self.other, preset=es.Preset(0, 0, "Grand"), slot=es.SLOT_A)
        self.give_b_a_preset()
        b = self.rack(3)
        b_before = es.load_choice(slot=es.SLOT_B)
        b._handle_browser_tap(center(b.rack_cards["sampler"].menu_rect))
        with mock.patch.object(es, "_change_fonts", return_value=True) as change, \
                mock.patch.object(es, "marker_offsets", return_value={str(self.other): 0, str(self.big): 4096}):
            self.confirm_empty(b)
        change.assert_called_once()  # A's font was loaded only for A: it is swapped out
        self.assertEqual(es.load_choice(slot=es.SLOT_B), b_before, "B's preset is untouched")
        self.assertIsNone(es.effective_soundfont(slot=es.SLOT_A))
        self.assertEqual(es.effective_soundfont(slot=es.SLOT_B).path, self.big)
        self.settle(b)
        self.assertEqual(tuple(b.rack_cards), ("surge", "sampler_b"))
        self.assertEqual(b._rack_slots.add, es.ADD_SAMPLER_A)
        self.assertIn("emptied", b.toast_message)

    def test_emptying_b_from_the_rack_does_the_same_for_b(self):
        self.give_b_a_preset()
        b = self.rack(3)
        b._handle_browser_tap(center(b.rack_cards["sampler_b"].menu_rect))
        with mock.patch.object(es, "_change_fonts", return_value=True):
            self.confirm_empty(b)
        self.assertIsNone(es.load_choice(slot=es.SLOT_B))
        self.settle(b)
        self.assertEqual(tuple(b.rack_cards), ("surge", "sampler"))

    def test_emptying_a_from_its_patch_screen_leaves_its_font_list_up_and_back_goes_to_surge(self):
        b = self.rack(3)
        b._open_patch_screen("sampler")
        b._open_slot_menu("sampler")  # the long-press on its tab; the Patch screen has no button
        with mock.patch.object(es, "_change_fonts", return_value=True):
            self.confirm_empty(b)
        self.settle(b)
        tab = next(s for s in b._engine_tab_slots if s.engine == "sampler")
        self.assertEqual(tab.title, "Choose preset", "A is not in use: it is the slot being browsed")
        b._handle_browser_tap(center(b.rack_back_btn))
        self.assertEqual((b.home_view, b.active_engine), ("rack", "surge"))
        self.assertEqual(tuple(b.rack_cards), ("surge", "sampler_b"))

    def test_both_empty_the_sampler_stays_on_and_turn_off_is_still_a_row(self):
        b = self.rack(3)
        with mock.patch.object(es, "_change_fonts", return_value=True):
            for engine in ("sampler_b", "sampler"):
                b.screen_state = Screen.BROWSER
                b._handle_browser_tap(center(b.rack_cards[engine].menu_rect))
                self.confirm_empty(b)
                self.settle(b)
        self.assertEqual(b._rack_slots.engines, ("surge",))
        self.assertEqual(b.rack_expanded_card.engine, "surge", "the lone slot is the open card")
        self.assertFalse(b.providers["sampler"].off, "emptying never switches the Sampler off")
        self.assertEqual(b._rack_slots.add, es.ADD_SAMPLER_A)

    def test_a_routing_sheet_cannot_send_a_controller_to_an_empty_a(self):
        self.empty_a()
        b = self.rack(2)
        b._load_midi_routing_rows()
        self.assertFalse(b._midi_routing_enabled("sampler_a"))


class PatchScreenControllerChip(_AddRemove):
    """Rack on, the Patch screen's routing sheet opens from the Rack card's
    controller chip, placed at the bottom left of the control card. The tabs do
    not open it: a tap on the active tab does nothing; another tab switches."""

    def patch_screen(self, engine="sampler"):
        es.set_choice(self.big, preset=es.Preset(0, 0, "Grand"))
        b = self.rack(2)
        b._open_patch_screen(engine)
        return b

    def test_the_chip_is_at_the_control_cards_bottom_left_and_a_40_px_target(self):
        for engine in ("surge", "sampler"):
            with self.subTest(engine=engine):
                b = self.patch_screen(engine)
                chip, card = b.patch_controller_rect, b.control_card_rect
                self.assertGreaterEqual((chip.w, chip.h), (rack_home.MIN_TARGET, rack_home.MIN_TARGET))
                self.assertEqual(chip.x, card.x + rack_home.CARD_PAD)
                self.assertEqual(chip.bottom, card.bottom - rack_home.CARD_PAD)
                for other in (b.favorites_btn, b.normalize_btn, b.mod_wheel_switch_rect):
                    if other.w:
                        self.assertLessEqual(chip.right, other.x, "the chip does not overlap the row's other items")

    def test_it_is_drawn_as_the_racks_chip_with_this_slots_controllers(self):
        b = self.patch_screen("sampler")
        slot = next(s for s in b._engine_slot_list if s.engine == "sampler")
        with mock.patch.object(b, "_draw_controller_control") as draw:
            b._draw_main_detail()
        draw.assert_called_once_with(b.patch_controller_rect, slot.controllers or es.NO_CONTROLLER, "sampler")

    def test_a_tap_on_it_opens_the_routing_sheet_on_both_input_paths(self):
        for path in ("pygame", "evdev"):
            with self.subTest(path=path):
                b = self.patch_screen("sampler")
                with mock.patch.object(b, "_open_midi_routing_modal") as sheet:
                    _RackCase.tap(self, path, b, center(b.patch_controller_rect))
                sheet.assert_called_once_with(from_browser=True)

    def test_done_returns_to_the_patch_screen(self):
        b = self.patch_screen("surge")
        self.tap_chip(b)
        self.assertEqual(b.screen_state, Screen.MIDI_ROUTING_MODAL)
        b._close_midi_routing_modal()
        self.assertEqual((b.screen_state, b.home_view, b.active_engine), (Screen.BROWSER, "patch", "surge"))

    def tap_chip(self, b):
        _RackCase.tap(self, "pygame", b, center(b.patch_controller_rect))

    def test_a_finger_on_it_highlights_it_until_the_release(self):
        import pygame

        b = self.patch_screen("sampler")
        b._handle_event(pygame.event.Event(pygame.MOUSEBUTTONDOWN, {"pos": center(b.patch_controller_rect), "button": 1}))
        self.assertTrue(b._pressed("rack:ctl:sampler"))
        b._handle_event(pygame.event.Event(pygame.MOUSEBUTTONUP, {"pos": center(b.patch_controller_rect), "button": 1}))
        self.assertFalse(b._pressed("rack:ctl:sampler"))

    def test_a_tap_anywhere_on_the_active_tab_does_nothing_and_another_tab_still_switches(self):
        b = self.patch_screen()
        tab = b.engine_slot_rects["sampler"]
        for pos in ((tab.x + tab.w // 2, tab.y + 6), center(tab), (tab.x + 6, tab.bottom - 4)):
            with self.subTest(pos=pos):
                with mock.patch.object(b, "_open_midi_routing_modal") as sheet:
                    b._handle_browser_tap(pos)
                sheet.assert_not_called()
                self.assertEqual(b.active_engine, "sampler")
        surge = b.engine_slot_rects["surge"]
        b._handle_browser_tap(center(surge))
        self.assertEqual(b.active_engine, "surge")

    def test_release_1_has_no_chip_and_keeps_the_tabs_controller_line(self):
        with mock.patch.dict(os.environ, {rack_home.RACK_HOME_ENV: "0"}):
            b = self.sampler_browser()
            b._set_active_engine("sampler")
            self.assertEqual(b.patch_controller_rect.w, 0)
            self.assertGreater(b._slot_controller_rect("sampler").y, b.engine_slot_rects["sampler"].y)


class RefillAfterEmpty(_AddRemove):
    def test_b_emptied_then_given_back_the_same_preset_from_outside_a_tap_has_its_row_and_faders(self):
        """A scene (or anything writing the choice) gives B back the preset it
        had before it was emptied: B keeps that preset's key from before, and
        `follow` took it for "already this preset's", so B came back with no
        loaded row and no Norm, Mod or FX faders on its card."""
        es.set_choice(self.big, preset=es.Preset(0, 0, "Grand"))
        es.set_choice(self.other, preset=es.Preset(0, 1, "Solo Thing"), slot=es.SLOT_B)
        b = self.rack(2)
        for engine in ("sampler", "sampler_b"):
            b._sync_session_catalog(engine)  # what the finished scan does
        b._layout()
        self.assertIn("sampler_b", {c.engine for c in b.rack_channels if c.channel_id == "norm"})
        with mock.patch.object(es, "_change_fonts", return_value=True):
            b.providers["sampler_b"].unload_slot()  # the X, Empty
            b._refresh_engine_slots(force=True)
            es.set_choice(self.other, preset=es.Preset(0, 1, "Solo Thing"), slot=es.SLOT_B)
            b._refresh_engine_slots(force=True)
        b._layout()
        self.assertIsNotNone(b.sessions["sampler_b"].loaded_patch_info)
        self.assertEqual(b.sessions["sampler_b"].detail_patch["name"], "Solo Thing")
        self.assertIn("sampler_b", {c.engine for c in b.rack_channels if c.channel_id == "norm"})


class CardColours(unittest.TestCase):
    @staticmethod
    def lum(rgb):
        def lin(c):
            c /= 255
            return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4

        r, g, b = (lin(c) for c in rgb)
        return 0.2126 * r + 0.7152 * g + 0.0722 * b

    def contrast(self, a, b):
        la, lb = sorted((self.lum(a), self.lum(b)), reverse=True)
        return (la + 0.05) / (lb + 0.05)

    def themes(self):
        from patch_browser import ui_theme

        return {"standard": ui_theme.STANDARD_THEME, "oled": ui_theme.OLED_BLACK_THEME}

    def test_the_fill_is_a_clear_step_from_the_page_in_every_theme(self):
        for name, theme in self.themes().items():
            fill = rack_home.card_fill(theme.bg)
            with self.subTest(theme=name):
                self.assertTrue(all(f - b >= 14 for f, b in zip(fill, theme.bg)), "the card reads against the page")
                self.assertTrue(all(f - b <= 24 for f, b in zip(fill, theme.bg)), "but is not a pale slab")

    def test_text_stays_readable_on_the_fill_and_there_is_no_button_fill(self):
        self.assertFalse(hasattr(rack_home, "button_fill"), "the bottom row has no filled buttons")
        self.assertFalse(hasattr(rack_home, "BUTTON_LIFT"))
        for name, theme in self.themes().items():
            fill = rack_home.card_fill(theme.bg)
            # The accent-derived text colour is a user preference (and a module
            # global other tests move); the minimal style's near-white is the floor.
            from patch_browser import ui_theme

            text = ui_theme.MINIMAL_TEXT_OLED if name == "oled" else ui_theme.MINIMAL_TEXT_STANDARD
            muted = ui_theme.MINIMAL_MUTED_OLED if name == "oled" else ui_theme.MINIMAL_MUTED_STANDARD
            with self.subTest(theme=name):
                self.assertGreaterEqual(self.contrast(text, fill), 10)
                self.assertGreaterEqual(self.contrast(muted, fill), 4.5, "the bottom row's muted text")

    def test_the_cards_are_drawn_with_that_fill_and_no_border(self):
        import pygame

        from tests.test_rack_home import _CardsCase  # noqa: F401

        # The draw call, not just the helper: the fill is the card's, the
        # pygame.draw.rect calls on the card's rect carry no border width.
        case = SlotMenu("test_the_unload_button_is_on_each_sampler_card_and_never_on_surge")
        case.setUp()
        try:
            b = case.rack(2)
            card = b.rack_cards["surge"].rect
            calls = []
            real = pygame.draw.rect

            def spy(surface, colour, rect, *args, **kwargs):
                calls.append((colour, tuple(rect) if not hasattr(rect, "x") else (rect.x, rect.y, rect.w, rect.h), args, kwargs))
                return real(surface, colour, rect, *args, **kwargs)

            with mock.patch.object(pygame.draw, "rect", side_effect=spy):
                b._draw_browser()
            fills = [c for c in calls if c[1] == (card.x, card.y, card.w, card.h)]
            self.assertTrue(fills)
            self.assertEqual(fills[0][0], rack_home.card_fill(b.theme.bg))
            self.assertEqual([c for c in fills if c[3].get("width")], [], "no border drawn on a card")
        finally:
            case.doCleanups()

    def dist(self, a, b):
        return sum(x - y for x, y in zip(a, b))

    def test_the_open_card_is_further_from_the_page_than_a_collapsed_card_and_strips_are_nearer(self):
        for name, theme in self.themes().items():
            collapsed = rack_home.card_fill(theme.bg)
            expanded = rack_home.expanded_fill(theme.bg)
            strip = rack_home.strip_fill(theme.bg)
            with self.subTest(theme=name):
                self.assertTrue(all(e - c >= 12 for e, c in zip(expanded, collapsed)), "one clear step")
                self.assertGreater(self.dist(strip, theme.bg), 0, "a strip is still a shape")
                self.assertLess(self.dist(strip, theme.bg), self.dist(collapsed, theme.bg), "and recedes")
                from patch_browser import ui_theme

                text = ui_theme.MINIMAL_TEXT_OLED if name == "oled" else ui_theme.MINIMAL_TEXT_STANDARD
                muted = ui_theme.MINIMAL_MUTED_OLED if name == "oled" else ui_theme.MINIMAL_MUTED_STANDARD
                self.assertGreaterEqual(self.contrast(text, expanded), 7, "text on the open card")
                self.assertGreaterEqual(self.contrast(muted, expanded), 3.5, "muted text there")

    def fills_under(self, b, rect):
        """The colours drawn into `rect` (a card's rect, or the panel's) in draw order."""
        import pygame

        out = []
        real = pygame.draw.rect

        def spy(surface, colour, r, *args, **kwargs):
            box = (r.x, r.y, r.w, r.h) if hasattr(r, "x") else tuple(r)
            if box == (rect.x, rect.y, rect.w, rect.h) and not kwargs.get("width"):
                out.append(colour)
            return real(surface, colour, r, *args, **kwargs)

        with mock.patch.object(pygame.draw, "rect", side_effect=spy):
            b._draw_browser()
        return out

    def test_the_open_cards_whole_body_is_drawn_in_its_stronger_fill_on_both_themes(self):
        from patch_browser import ui_theme

        case = SlotMenu("test_the_unload_button_is_on_each_sampler_card_and_never_on_surge")
        case.setUp()
        try:
            for theme in (ui_theme.STANDARD_THEME, ui_theme.OLED_BLACK_THEME):
                b = case.rack(3)
                b.theme = theme
                b._expand_slot("sampler")
                b._layout()
                want = rack_home.expanded_fill(theme.bg)
                with self.subTest(theme=theme.bg):
                    card = b.rack_expanded_card
                    self.assertEqual(self.fills_under(b, card.rect)[-1], want, "the header")
                    # the fader panel is drawn over the card's body: it must not repaint it black
                    self.assertEqual(self.fills_under(b, card.panel_rect)[-1], want, "the body")
                    self.assertNotEqual(want, theme.bg)
                    for strip in b.rack_strips.values():
                        self.assertEqual(self.fills_under(b, strip.rect)[-1], rack_home.strip_fill(theme.bg))
        finally:
            case.doCleanups()

    def card_outlines(self, b, rect):
        """Outline draws (a width) hugging `rect` while the browser draws."""
        import pygame

        calls = []
        real = pygame.draw.rect

        def spy(surface, colour, r, *args, **kwargs):
            box = (r.x, r.y, r.w, r.h) if hasattr(r, "x") else tuple(r)
            width = kwargs.get("width", args[0] if args else 0)
            if width and box[2] >= rect.w - 4 and box[3] >= rect.h - 4 and rect.x <= box[0] <= rect.x + 4:
                calls.append((colour, box, width))
            return real(surface, colour, r, *args, **kwargs)

        with mock.patch.object(pygame.draw, "rect", side_effect=spy):
            b._draw_browser()
        return calls

    def test_no_accent_edge_on_the_active_card_nor_on_the_open_one(self):
        case = SlotMenu("test_the_unload_button_is_on_each_sampler_card_and_never_on_surge")
        case.setUp()
        try:
            b = case.rack(3)
            self.assertEqual(b.active_engine, "surge")
            for engine, card in b.rack_cards.items():
                with self.subTest(engine=engine, open=False):
                    self.assertEqual(self.card_outlines(b, card.rect), [])
            b._expand_slot("sampler")
            b._layout()
            for engine, rect in (("open", b.rack_expanded_card.rect), *((e, s.rect) for e, s in b.rack_strips.items())):
                with self.subTest(engine=engine, open=True):
                    self.assertEqual(self.card_outlines(b, rect), [])
        finally:
            case.doCleanups()


if __name__ == "__main__":
    unittest.main()


class TheFirstTapAfterTheXRunsAButton(_AddRemove):
    """The X opens the confirmation on finger-up. Nothing is left to ignore, so
    the first tap on Cancel or Empty runs it. (A long press opens it with the
    finger still down, and ignores that finger's lift.)"""

    PATHS = ("pygame", "evdev")
    tap = _RackCase.tap

    def test_one_tap_on_empty_after_the_x_empties_the_slot(self):
        self.give_b_a_preset()
        for path in self.PATHS:
            b = self.rack(3)
            with self.subTest(path=path):
                self.tap(path, b, center(b.rack_cards["sampler_b"].menu_rect))
                self.assertEqual(b.screen_state, Screen.EMPTY_CONFIRM)
                with mock.patch.object(es, "_change_fonts", return_value=True):
                    self.tap(path, b, center(b._empty_confirm_empty))
                self.assertEqual(b.screen_state, Screen.BROWSER)
                self.assertIsNone(es.load_choice(slot=es.SLOT_B))
            self.give_b_a_preset()

    def test_one_tap_on_cancel_after_the_x_closes_it_and_empties_nothing(self):
        self.give_b_a_preset()
        for path in self.PATHS:
            b = self.rack(3)
            with self.subTest(path=path):
                self.tap(path, b, center(b.rack_cards["sampler_b"].menu_rect))
                with mock.patch.object(b.providers["sampler_b"], "unload_slot", return_value=ToggleResult("emptied")) as unload:
                    self.tap(path, b, center(b._empty_confirm_cancel))
                unload.assert_not_called()
                self.assertEqual(b.screen_state, Screen.BROWSER)
                self.assertIsNotNone(es.load_choice(slot=es.SLOT_B))

    def test_the_x_on_the_open_card_is_the_same(self):
        self.give_b_a_preset()
        for path in self.PATHS:
            b = self.rack(3)
            b._expand_slot("sampler_b")
            b._layout()
            with self.subTest(path=path):
                self.tap(path, b, center(b.rack_expanded_card.menu_rect))
                self.assertEqual(b.screen_state, Screen.EMPTY_CONFIRM)
                with mock.patch.object(b.providers["sampler_b"], "unload_slot", return_value=ToggleResult("emptied")) as unload:
                    self.tap(path, b, center(b._empty_confirm_empty))
                unload.assert_called_once()

    def test_a_slide_from_the_panel_or_the_backdrop_onto_empty_is_not_a_tap(self):
        """A tap acts only when the finger went down and up on the same button."""
        for path in self.PATHS:
            for start in ("title", "backdrop", "cancel"):
                b = self.rack(3)
                self.tap(path, b, center(b.rack_cards["sampler_b"].menu_rect))
                self.assertEqual(b.screen_state, Screen.EMPTY_CONFIRM)
                panel = b._empty_confirm_panel
                pos = {"title": (panel.x + 30, panel.y + 24), "backdrop": (2, 2),
                       "cancel": center(b._empty_confirm_cancel)}[start]
                with mock.patch.object(b.providers["sampler_b"], "unload_slot", return_value=ToggleResult("emptied")) as unload:
                    self.tap(path, b, pos, end=center(b._empty_confirm_empty))
                with self.subTest(path=path, start=start):
                    unload.assert_not_called()
                    self.assertEqual(b.screen_state, Screen.EMPTY_CONFIRM, "nothing acted: the popup stays")

    def test_a_tap_on_the_backdrop_cancels(self):
        b = self.rack(3)
        self.tap("pygame", b, center(b.rack_cards["sampler"].menu_rect))
        with mock.patch.object(b.providers["sampler"], "unload_slot", return_value=ToggleResult("emptied")) as unload:
            self.tap("pygame", b, (2, 2))
        unload.assert_not_called()
        self.assertEqual(b.screen_state, Screen.BROWSER)

    def test_cancel_is_left_of_empty_and_both_are_big_enough(self):
        b = self.rack(3)
        b._handle_browser_tap(center(b.rack_cards["sampler"].menu_rect))
        c, e = b._empty_confirm_cancel, b._empty_confirm_empty
        self.assertLess(c.right, e.x)
        for r in (c, e):
            self.assertGreaterEqual((r.w, r.h), (40, 40))
            self.assertTrue(b._empty_confirm_panel.contains(r.x, r.y))

    def test_empty_is_drawn_in_the_warning_colour_and_cancel_is_not(self):
        b = self.rack(3)
        b._handle_browser_tap(center(b.rack_cards["sampler"].menu_rect))
        with mock.patch.object(b, "_draw_button") as draw:
            b._draw_empty_confirm()
        by_label = {c.args[1]: c.kwargs for c in draw.call_args_list}
        self.assertTrue(by_label["Empty"].get("danger"))
        self.assertFalse(by_label["Cancel"].get("danger"))

    def test_a_long_press_ignores_the_lift_of_the_finger_that_opened_it(self):
        self.give_b_a_preset()
        b = self.rack(3)
        b._open_patch_screen("sampler_b")
        self.long_press(b, center(b.engine_slot_rects["sampler_b"]))
        self.assertEqual(b.screen_state, Screen.EMPTY_CONFIRM)
        empty = center(b._empty_confirm_empty)
        with mock.patch.object(b.providers["sampler_b"], "unload_slot", return_value=ToggleResult("emptied")) as unload:
            b._empty_confirm_pointer_down(empty)  # the held finger, still down
            b._empty_confirm_pointer_up(empty)  # its lift only
            unload.assert_not_called()
            self.assertEqual(b.screen_state, Screen.EMPTY_CONFIRM)
            self.tap("pygame", b, empty)
        unload.assert_called_once()

    def test_the_release_that_opened_a_long_press_popup_does_not_swallow_the_next_cancel(self):
        b = self.rack(3)
        b._open_patch_screen("sampler")
        self.long_press(b, center(b.engine_slot_rects["sampler"]))
        b._empty_confirm_pointer_up(center(b._empty_confirm_cancel))  # the lift
        self.tap("pygame", b, center(b._empty_confirm_cancel))
        self.assertEqual(b.screen_state, Screen.BROWSER)


class TheBackArrowInAFolder(_AddRemove):
    """Entering a folder from the top level lays out the navigator's Back arrow
    (and draws it), whether or not a patch is loaded in the slot."""

    def back_visible(self, b):
        self.assertEqual(b.left_nav_mode, LeftNavMode.PATCHES)
        self.assertGreaterEqual((b.nav_back_btn.w, b.nav_back_btn.h), (24, 24), "Back laid out")
        self.assertTrue(b.nav_header_rect.x <= b.nav_back_btn.x and b.nav_back_btn.right <= b.nav_header_rect.right)
        calls = []
        with mock.patch.object(b, "_draw_icon_button", side_effect=lambda r, name, **kw: calls.append((name, r))), \
                mock.patch.object(b, "_draw_nav_current_button"), mock.patch.object(b, "_draw_nav_all_button"):
            b._draw_nav_header()
        self.assertIn("back", [n for n, _r in calls])
        self.assertTrue(any(n == "back" and r.w > 0 for n, r in calls), "and drawn with a real rect")

    def test_a_slot_with_nothing_loaded_shows_back_in_a_folder(self):
        b = self.rack(2)
        b._handle_browser_tap(center(b.rack_plus_rect))  # "+": B's font list, B has nothing loaded
        self.assertEqual(b.left_nav_mode, LeftNavMode.FOLDERS)
        self.assertEqual(b.nav_back_btn.w, 0, "no Back at the top level")
        b._enter_folder(b.categories.index("Big"))
        self.back_visible(b)

    def test_a_folder_entered_after_a_layout_at_the_top_level_has_back(self):
        """The reported case: the screen was laid out at the top level (Back is
        zero-size there), then a folder opens with no patch loaded."""
        b = self.rack(2)
        b._handle_browser_tap(center(b.rack_plus_rect))
        b._layout()
        self.assertEqual((b.left_nav_mode, b.nav_back_btn.w), (LeftNavMode.FOLDERS, 0))
        b._enter_folder(b.categories.index("Big"))
        self.back_visible(b)
        b._handle_browser_tap(center(b.nav_back_btn))
        self.assertEqual(b.left_nav_mode, LeftNavMode.FOLDERS, "and it works")

    def test_a_loaded_slot_still_shows_back_in_a_folder(self):
        b = self.rack(3)
        b._open_patch_screen("sampler_b")
        b._enter_nav_mode(LeftNavMode.FOLDERS, browse_inner_segments=(), scroll_to_selection=False)
        b._enter_folder(b.categories.index("Big"))
        self.back_visible(b)

    def test_back_goes_up_again(self):
        b = self.rack(2)
        b._handle_browser_tap(center(b.rack_plus_rect))
        b._enter_folder(b.categories.index("Big"))
        b._handle_browser_tap(center(b.nav_back_btn))
        self.assertEqual(b.left_nav_mode, LeftNavMode.FOLDERS)
        self.assertEqual(b.nav_back_btn.w, 0)
