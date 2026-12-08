"""The Rack home screen: the view switch, and that the Patch screen's controls
are dead while the Rack is up."""

from __future__ import annotations

import dataclasses
import os
import unittest
from unittest import mock

from tests.fake_pygame import install_fake_pygame

install_fake_pygame()

from patch_browser import rack_home  # noqa: E402
from patch_browser.context_menu import ContextTarget  # noqa: E402
from patch_browser.touch_ui_enums import Screen  # noqa: E402
from tests.test_fx_touch_ui import _BrowserCase  # noqa: E402


def center(rect):
    return rect.x + rect.w // 2, rect.y + rect.h // 2


class _RackCase(_BrowserCase):
    SWITCH = "1"

    def setUp(self):
        super().setUp()
        # In a full-suite run an earlier module (test_calibration_handoff) puts a
        # MagicMock in sys.modules["pygame"] before the nav list's module is first
        # imported, so that module keeps the mock, whose `event.type == ...` is
        # never true, and a real tap on the list is silently ignored. These
        # cases drive real events, so every browser module uses the one pygame.
        import sys

        for name, module in list(sys.modules.items()):
            if name.startswith("patch_browser.") and getattr(module, "pygame", None) is not sys.modules["pygame"]:
                if hasattr(module, "pygame"):
                    patcher = mock.patch.object(module, "pygame", sys.modules["pygame"])
                    patcher.start()
                    self.addCleanup(patcher.stop)
        env = {} if self.SWITCH is None else {rack_home.RACK_HOME_ENV: self.SWITCH}
        patcher = mock.patch.dict(os.environ, env)
        patcher.start()
        self.addCleanup(patcher.stop)
        if self.SWITCH is None:
            os.environ.pop(rack_home.RACK_HOME_ENV, None)

    def make(self, fx_enabled=True):
        b = self._make_browser(fx_enabled=fx_enabled)
        b.screen_state = Screen.BROWSER
        b.nav_list.set_items(["One", "Two", "Three"])
        b._touch_list_capture = b._touch_browse_capture = False
        b._az_rail_capture = b._jump_strip_capture = False
        b._layout()
        return b

    # Both input paths, as the fader tests do: SDL events into _handle_event,
    # and the evdev queue drained as the main loop does.
    def tap(self, path, b, pos, end=None, hold=None):
        import pygame

        if path == "pygame":
            b._handle_event(pygame.event.Event(pygame.MOUSEBUTTONDOWN, {"pos": pos, "button": 1}))
            if hold:
                hold()
            if end is not None:
                b._handle_event(pygame.event.Event(pygame.MOUSEMOTION, {"pos": end, "rel": (0, 0), "buttons": (1, 0, 0)}))
            b._handle_event(pygame.event.Event(pygame.MOUSEBUTTONUP, {"pos": end or pos, "button": 1}))
            return
        b._evdev_touch_queue.put(("down", pos))
        b._drain_evdev_touch_queue()
        if hold:
            hold()
        if end is not None:
            b._evdev_touch_queue.put(("motion", end))
            b._drain_evdev_touch_queue()
        b._evdev_touch_queue.put(("up", end or pos))
        b._drain_evdev_touch_queue()


class SwitchOff(_RackCase):
    SWITCH = "0"

    def test_zero_is_release_1_the_patch_screen_with_no_rack_button(self):
        b = self.make()
        self.assertFalse(rack_home.rack_home_enabled())
        self.assertEqual(b.home_view, "patch")
        self.assertTrue(b._patch_view_up())
        self.assertEqual(b.rack_back_btn.w, 0)
        before = b.status_title_x
        self.assertEqual(before, b.status_rect.x + 12, "the bar keeps its old left edge")

    def test_a_tap_where_the_rack_button_would_be_does_nothing(self):
        b = self.make()
        with mock.patch.object(b, "_show_rack_view") as show:
            b._handle_browser_tap((b.status_rect.x + 20, b.status_rect.y + 20))
        show.assert_not_called()
        self.assertEqual(b.home_view, "patch")

    def test_only_the_usual_spellings_of_off_turn_it_off(self):
        for value, expect in (("0", False), ("no", False), ("false", False), ("OFF", False), (" 0 ", False),
                              ("1", True), ("true", True), ("ON", True), ("", True), ("2", True)):
            with mock.patch.dict(os.environ, {rack_home.RACK_HOME_ENV: value}):
                self.assertEqual(rack_home.rack_home_enabled(), expect, value)


class SwitchUnset(_RackCase):
    """Release 2's default: with `MPE_RACK_HOME` not in `mpe.env` at all, the unit
    boots to the Rack. (`SwitchOff` above is `MPE_RACK_HOME=0`, release 1.)"""

    SWITCH = None

    def test_unset_boots_to_the_rack(self):
        self.assertNotIn(rack_home.RACK_HOME_ENV, os.environ)
        b = self.make()
        self.assertTrue(rack_home.rack_home_enabled())
        self.assertEqual(b.home_view, "rack")
        self.assertTrue(b._rack_view_up())
        self.assertFalse(b._patch_view_up())

    def test_unset_and_one_are_the_same_unit(self):
        unset = self.make()
        with mock.patch.dict(os.environ, {rack_home.RACK_HOME_ENV: "1"}):
            one = self.make()
        self.assertEqual((unset.home_view, unset.status_title_x, unset.scenes_btn_rect),
                         (one.home_view, one.status_title_x, one.scenes_btn_rect))

    def test_zero_gives_release_1s_bar_and_navigator_header(self):
        """The one release-1 layout case, re-run under `0`: no Rack button, the
        title at the bar's old left edge, no Looper-tab rect from the Rack code, the
        navigator header's Looper icon back."""
        with mock.patch.dict(os.environ, {rack_home.RACK_HOME_ENV: "0"}):
            b = self.make()
        self.assertEqual(b.home_view, "patch")
        self.assertEqual(b.rack_back_btn.w, 0)
        self.assertEqual(b.status_title_x, b.status_rect.x + 12)
        self.assertEqual(b.rack_cards, {})
        self.assertEqual(b.scenes_btn_rect.w, 0)
        self.assertEqual(b.vol_chip_rect.w, 0)
        self.assertGreater(b.browse_looper_open_btn.w, 0, "release 1's Looper icon in the nav header")


class SwitchOn(_RackCase):
    def test_on_the_unit_starts_on_the_rack(self):
        b = self.make()
        self.assertTrue(rack_home.rack_home_enabled())
        self.assertEqual(b.home_view, "rack")
        self.assertFalse(b._patch_view_up())
        self.assertTrue(b._rack_view_up())

    def test_the_rack_has_no_slot_tabs_and_no_rack_button(self):
        b = self.make()
        self.assertEqual(b.engine_slot_rects, {})
        self.assertEqual(b.rack_back_btn.w, 0)

    def test_the_rack_button_is_on_the_patch_screen_only_and_sets_the_view(self):
        b = self.make()
        b._show_patch_view()
        self.assertTrue(b._patch_view_up())
        self.assertEqual(b.rack_back_btn.w, max(rack_home.MIN_TARGET, b.font_sm.size(rack_home.RACK_BACK_LABEL)[0] + 2 * rack_home.RACK_BACK_PAD_X))
        self.assertGreaterEqual(b.rack_back_btn.h, 40)
        self.assertLessEqual(b.rack_back_btn.right, b.status_title_x)
        b._handle_browser_tap(center(b.rack_back_btn))
        self.assertEqual(b.home_view, "rack")
        self.assertEqual(b.rack_back_btn.w, 0)

    def test_the_rack_button_closes_the_filter_pane_on_the_way_out(self):
        b = self.make()
        b._show_patch_view()
        if not b._browse_carousel_active():
            self.skipTest("no carousel on this layout")
        b._open_browse_filter()
        self.assertEqual(b._browse_carousel.stop, "filter")
        b._show_rack_view()
        b._show_patch_view()
        self.assertEqual(b._browse_carousel.stop, "home")

    def test_the_top_bar_still_works_on_the_rack(self):
        b = self.make()
        b._handle_browser_tap(center(b.system_settings_btn))
        self.assertEqual(b.screen_state, Screen.SETTINGS)

    def test_settings_closes_to_the_view_that_opened_it(self):
        for view in ("rack", "patch"):
            b = self.make()
            b.home_view = view
            b._layout()
            b._open_settings_panel()
            b._close_settings_panel()
            self.assertEqual((b.screen_state, b.home_view), (Screen.BROWSER, view))

    def test_the_routing_sheet_returns_to_the_view_that_opened_it(self):
        for view in ("rack", "patch"):
            b = self.make()
            b.home_view = view
            b._layout()
            b._open_midi_routing_modal(from_browser=True)
            b._draw_midi_routing_modal()
            done = center(b._midi_routing_done_rect)
            b._handle_midi_routing_modal_pointer_down(done)
            b._handle_midi_routing_modal_pointer_up(done)
            self.assertEqual((b.screen_state, b.home_view), (Screen.BROWSER, view))

    def test_the_rack_draws_its_bar_and_no_navigator(self):
        b = self.make()
        with mock.patch.object(b, "_draw_left_nav_expanded") as nav, mock.patch.object(
            b, "_draw_main_detail"
        ) as detail:
            b._draw_browser()
        nav.assert_not_called()
        detail.assert_called_once()  # this Rack's one slot is the open card: its pane, no navigator
        b._show_patch_view()
        with mock.patch.object(b, "_draw_left_nav_expanded") as nav, mock.patch.object(
            b, "_draw_main_detail"
        ) as detail:
            b._draw_browser()
        nav.assert_called()
        detail.assert_called()


class PatchControlsAreDeadOnTheRack(_RackCase):
    """What the Patch screen's own controls do must not happen from the Rack,
    where none of them is drawn."""

    PATHS = ("pygame", "evdev")

    def row_pos(self, b):
        return center(b.nav_list.rect.__class__(b.nav_list.rect.x, b.nav_list.rect.y + 4, b.nav_list.rect.w, 40))

    def test_a_tap_where_a_nav_row_is_selects_nothing(self):
        for path in self.PATHS:
            b = self.make()
            with self.subTest(path=path), mock.patch.object(b, "_select_nav_index") as select:
                self.tap(path, b, self.row_pos(b))
                select.assert_not_called()

    def test_the_same_tap_selects_on_the_patch_screen(self):
        """The control: the tap lands on a live row when the Patch screen is up."""
        for path in self.PATHS:
            b = self.make()
            b._show_patch_view()
            with self.subTest(path=path), mock.patch.object(b, "_select_nav_index") as select:
                self.tap(path, b, self.row_pos(b))
                select.assert_called()

    def test_a_hold_where_a_nav_row_is_opens_no_menu(self):
        target = ContextTarget(kind="patch", patch={"name": "x", "path": "/p/x.fxp"})
        for path in self.PATHS:
            b = self.make()
            with self.subTest(path=path), mock.patch.object(
                b, "_context_target_for_nav_index", return_value=target
            ), mock.patch.object(b, "_open_context_menu") as menu:
                pos = self.row_pos(b)

                def hold():
                    with mock.patch("patch_browser.touch_browser_context.time.time", return_value=1e12):
                        b._tick_long_press()

                self.tap(path, b, pos, hold=hold)
                menu.assert_not_called()
                self.assertIsNone(b._long_press_pending)

    def test_the_same_hold_opens_the_menu_on_the_patch_screen(self):
        target = ContextTarget(kind="patch", patch={"name": "x", "path": "/p/x.fxp"})
        for path in self.PATHS:
            b = self.make()
            b._show_patch_view()
            with self.subTest(path=path), mock.patch.object(
                b, "_context_target_for_nav_index", return_value=target
            ), mock.patch.object(b, "_open_context_menu") as menu:
                pos = self.row_pos(b)

                def hold():
                    with mock.patch("patch_browser.touch_browser_context.time.time", return_value=1e12):
                        b._tick_long_press()

                self.tap(path, b, pos, hold=hold)
                menu.assert_called()

    def test_the_same_drag_writes_on_the_patch_screen(self):
        for path in self.PATHS:
            b = self.make()
            b._show_patch_view()
            col = next(c for c in b.mixer_channels if b._mixer_channel_enabled(c)).column_rect
            start = (col.x + col.w // 2, col.y + col.h // 2)
            end = (start[0], col.y + 4)
            with self.subTest(path=path), mock.patch.object(b, "_set_mixer_value") as write, mock.patch.object(
                b, "_persist_mixer_drag"
            ):
                self.tap(path, b, start, end=end)
                write.assert_called()

    def test_the_nav_list_is_not_ticked_or_kept_awake_from_the_rack(self):
        b = self.make()
        self.assertFalse(b._patch_view_up())
        with mock.patch.object(b.nav_list, "tick", return_value=True) as tick:
            # the frame loop's own condition
            if b._patch_view_up() and not b.left_nav_collapsed:
                b.nav_list.tick(0.016)
        tick.assert_not_called()


class EachGuardedSite(_RackCase):
    """The sites that drive the navigator, called directly: the dispatch above
    them already keeps the Rack out, and each of these still refuses on its own."""

    def both(self, check):
        """`check(browser)` returns what the site did; True on the Patch screen, False on the Rack."""
        rack = self.make()
        patch = self.make()
        patch._show_patch_view()
        return check(rack), check(patch)

    def test_the_context_menu_press_starts_only_on_the_patch_screen(self):
        target = ContextTarget(kind="patch", patch={"name": "x", "path": "/p/x.fxp"})

        def check(b):
            with mock.patch.object(b, "_context_target_for_nav_index", return_value=target):
                return b._context_nav_pointer_down(center(b.nav_list.rect.__class__(
                    b.nav_list.rect.x, b.nav_list.rect.y + 4, b.nav_list.rect.w, 40)))

        self.assertEqual(self.both(check), (False, True))

    def test_a_pending_row_press_does_not_fire_on_the_rack(self):
        target = ContextTarget(kind="patch", patch={"name": "x", "path": "/p/x.fxp"})

        def check(b):
            b._long_press_pending = {"started": 0.0, "origin": (5, 5), "target": target, "index": 0}
            with mock.patch.object(b, "_open_context_menu") as menu:
                b._tick_long_press()
            return menu.called

        self.assertEqual(self.both(check), (False, True))

    def test_a_held_sampler_slot_opens_its_confirmation_on_the_patch_screen_only(self):
        def check(b):
            b._engine_slot_press = {
                "engine": "sampler_b", "started": 0.0, "origin": (5, 5), "fired": False, "released": False,
            }
            with mock.patch.dict(b.providers, {"sampler_b": mock.Mock()}), mock.patch.object(
                b, "_open_empty_confirm"
            ) as menu:
                b._tick_engine_slot_press()
            return menu.called

        self.assertEqual(self.both(check), (False, True))

    def test_a_finger_on_a_tab_rect_starts_no_tab_press_on_the_rack(self):
        from patch_browser.geometry import Rect

        import pygame

        def check(b):
            b.engine_slot_rects = {"surge": Rect(20, 20, 100, 36)}
            b._engine_slot_press = None
            b._handle_event(pygame.event.Event(pygame.MOUSEBUTTONDOWN, {"pos": (30, 30), "button": 1}))
            return b._engine_slot_press is not None

        self.assertEqual(self.both(check), (False, True))

    def test_a_tap_on_the_rack_leaves_no_row_pending_for_the_patch_screen(self):
        b = self.make()
        pos = center(b.nav_list.rect.__class__(b.nav_list.rect.x, b.nav_list.rect.y + 4, b.nav_list.rect.w, 40))
        self.tap("pygame", b, pos)
        self.assertIsNone(b.nav_list._pending_tap_index)
        b._show_patch_view()
        with mock.patch.object(b, "_select_nav_index") as select:
            self.tap("pygame", b, (b.width - 5, b.height - 5))
        select.assert_not_called()

    def test_a_release_takes_no_pending_row_and_asks_no_rail_on_the_rack(self):
        import pygame

        def check(b):
            b.nav_list._pending_tap_index = 1
            with mock.patch.object(b, "_select_nav_index") as select, mock.patch.object(
                b, "_handle_az_rail_touch", return_value=False
            ) as rail, mock.patch.object(b, "_handle_jump_strip_touch", return_value=False) as strip:
                b._handle_event(pygame.event.Event(pygame.MOUSEBUTTONUP, {"pos": (b.width - 5, b.height - 5), "button": 1}))
            return (select.called, rail.called, strip.called)

        self.assertEqual(self.both(check), ((False, False, False), (True, True, True)))

    def test_the_evdev_list_release_selects_nothing_on_the_rack(self):
        def check(b):
            b._touch_list_capture = True
            with mock.patch.object(b.nav_list, "pointer_up", return_value=1), mock.patch.object(
                b, "_select_nav_index"
            ) as select:
                b._handle_evdev_browser_touch("up", (20, 120))
            return select.called

        self.assertEqual(self.both(check), (False, True))

    def test_the_evdev_looper_list_tap_is_not_tried_on_the_rack(self):
        def check(b):
            b._touch_browse_capture = True
            with mock.patch.object(b, "_handle_browse_pointer_up"), mock.patch.object(
                b, "_try_looper_list_tap_at", return_value=False
            ) as tap:
                b._handle_evdev_browser_touch("up", (20, 120))
            return tap.called

        self.assertEqual(self.both(check), (False, True))

    def test_the_frame_ticks_the_navigator_only_on_the_patch_screen(self):
        def check(b):
            with mock.patch.object(b.nav_list, "tick", return_value=False) as tick, mock.patch.object(
                b, "_tick_long_press"
            ) as press:
                b._tick_nav_frame(0.016)
            return tick.called and press.called

        self.assertEqual(self.both(check), (False, True))

    def test_a_scan_result_is_never_held_back_on_the_rack(self):
        def check(b):
            b._touch_list_capture = False
            b._az_rail_capture = True
            return b._nav_gesture_in_progress()

        self.assertEqual(self.both(check), (False, True))

from tests.test_engine_provider import ProviderCase  # noqa: E402
from patch_browser import engine_slots as es  # noqa: E402,F811
from patch_browser.geometry import Rect  # noqa: E402


class _CardsCase(ProviderCase):
    def setUp(self):
        super().setUp()
        patcher = mock.patch.dict(os.environ, {rack_home.RACK_HOME_ENV: "1"})
        patcher.start()
        self.addCleanup(patcher.stop)

    def give_b_a_preset(self):
        es.set_choice(self.big, slot=es.SLOT_B)

    def rack(self, slots):
        """`slots` is 1 (no sampler), 2 (Sampler on, B empty) or 3 (B has a preset)."""
        if slots == 1:
            self.publish(sampler=False)
            b = self._make_browser(fx_enabled=False)
        else:
            if slots == 3:
                self.give_b_a_preset()
            b = self.sampler_browser()
        b.loaded_patch_info = {"name": "Kick", "category": "Argitoth", "path": "/p/Kick.fxp"}
        b.screen_state = Screen.BROWSER
        b._refresh_engine_slots(force=True)
        b._layout()
        return b


class PatchControlsAreDeadOnACardRack(_CardsCase):
    """With two or more slots the Rack shows cards, and the Patch screen's own
    faders and buttons do nothing from it. (One slot is the open card, whose
    faders and buttons are live: test_rack_single_slot.)"""

    PATHS = ("pygame", "evdev")

    def test_a_drag_in_the_fader_panes_area_writes_nothing(self):
        for path in self.PATHS:
            b = self.rack(3)
            col = b.mixer_channels[0].column_rect
            start = (col.x + col.w // 2, col.y + col.h // 2)
            end = (start[0], col.y + 4)
            with self.subTest(path=path), mock.patch.object(b, "_set_mixer_value") as write, mock.patch.object(
                b, "_persist_mixer_drag"
            ):
                _RackCase.tap(self, path, b, start, end=end)
                write.assert_not_called()
                self.assertIsNone(b._dragging_mixer_id)


    def test_buttons_of_the_patch_screen_do_nothing_from_the_rack(self):
        for name in ("favorites_btn", "normalize_btn", "nav_collapse_btn", "nav_all_btn", "nav_back_btn"):
            # A fresh Rack each time: a tap that lands on a card's "Patch ›" (the
            # stale rect can sit under one) leaves the Rack, and the next tap
            # would then meet a live Patch screen.
            b = self.rack(3)
            b.detail_patch = {"name": "P", "category": "K", "path": "/p/P.fxp"}
            b._layout()
            rect = getattr(b, name)
            if rect.w <= 0:
                continue
            with self.subTest(button=name), mock.patch.object(b, "_toggle_favorites") as fav, mock.patch.object(
                b, "_toggle_normalization"
            ) as norm, mock.patch.object(b, "_toggle_nav_collapsed") as col, mock.patch.object(
                b, "_enter_all_patches"
            ) as allp, mock.patch.object(b, "_go_up_to_folders") as up:
                b._handle_browser_tap(center(rect))
                for spy in (fav, norm, col, allp, up):
                    spy.assert_not_called()


class RackLayout(_CardsCase):
    def test_one_two_and_three_slots_fill_the_width_and_the_plus_shows_below_three(self):
        for slots, plus in ((1, False), (2, True), (3, False)):
            with self.subTest(slots=slots):
                b = self.rack(slots)
                self.assertEqual(b.home_view, "rack")
                if slots == 1:  # the lone slot is the open card (see test_rack_single_slot)
                    self.assertEqual((len(b.rack_cards), b.rack_expanded_card.rect.x), (0, b._rack_content_rect().x))
                    continue
                self.assertEqual(len(b.rack_cards), slots)
                content = b._rack_content_rect()
                rects = [c.rect for c in b.rack_cards.values()]
                self.assertEqual(rects[0].x, content.x, "no master column: the cards start at the left edge")
                self.assertEqual(b.rack_plus_rect.w > 0, plus)
                self.assertEqual(rects[-1].right, b.rack_plus_rect.x - rack_home.RACK_GAP if plus else content.right)
                for a, c in zip(rects, rects[1:]):
                    self.assertEqual(c.x - a.right, rack_home.RACK_GAP)
                if slots == 3:
                    self.assertGreaterEqual(min(r.w for r in rects), 240)

    def test_every_target_is_at_least_40_px(self):
        for slots in (1, 2, 3):  # in this order: 3 saves B's preset, which stays
            b = self.rack(slots)
            if slots == 2:
                self.assertGreaterEqual(b.rack_plus_rect.w, 40)
            for card in b.rack_cards.values():
                for name in ("name_rect", "controller_rect", "expand_rect", "patch_rect"):
                    r = getattr(card, name)
                    with self.subTest(slots=slots, target=name):
                        self.assertGreaterEqual(r.h, 40)
                        self.assertGreaterEqual(r.w, 40)

    def test_the_bottom_row_is_the_controller_button_beside_patch_and_the_header_has_no_chip(self):
        for slots in (1, 2, 3):
            b = self.rack(slots)
            for engine, card in b.rack_cards.items():
                with self.subTest(slots=slots, engine=engine):
                    c, p = card.controller_rect, card.patch_rect
                    self.assertEqual((c.y, c.h), (p.y, p.h), "one row")
                    self.assertLess(c.right, p.x, "controller left, Patch right")
                    self.assertGreaterEqual(min(c.w, c.h, p.w, p.h), 40)
                    self.assertEqual(p.right, card.rect.right - rack_home.CARD_PAD)
                    self.assertEqual(c.x, card.rect.x + rack_home.CARD_PAD)
                    self.assertEqual(c.bottom, card.rect.bottom - rack_home.CARD_PAD)
                    # nothing between the name block and the faders: they start right under it
                    self.assertEqual(card.fader_rect.y, card.name_rect.bottom)
                    self.assertLessEqual(card.fader_rect.bottom, c.y)

    def draw_calls(self, b, engine, controllers=None):
        """What `_draw_rack_card` asks pygame for: the filled rects, circles,
        polygons, and the text blitted at the card's bottom row."""
        import pygame

        card = b.rack_cards[engine]
        slot = next(s for s in b._engine_slot_list if s.engine == engine)
        if controllers is not None:
            slot = dataclasses.replace(slot, controllers=controllers, subtitle="")
        rendered = []
        font_sm = b.font_sm
        real_render = font_sm.render

        def render(text, *args, **kwargs):
            rendered.append((text, args[1] if len(args) > 1 else kwargs.get("color")))
            return real_render(text, *args, **kwargs)

        with mock.patch.object(pygame.draw, "rect") as rect, mock.patch.object(
            pygame.draw, "circle"
        ) as circle, mock.patch.object(pygame.draw, "polygon") as polygon, mock.patch.object(
            font_sm, "render", side_effect=render
        ):
            b._draw_rack_card(card, slot)
        return card, rect, circle, polygon, rendered

    def test_the_bottom_row_has_no_filled_button_only_text_controls(self):
        b = self.rack(3)
        card, rect, circle, polygon, rendered = self.draw_calls(b, "sampler")
        boxes = [c.args[2] for c in rect.call_args_list]
        row = [r for r in boxes if r.y >= card.controller_rect.y]
        self.assertEqual(row, [], "nothing filled in the bottom row")
        self.assertEqual([r for r in boxes if r.x == card.patch_rect.x], [])
        texts = [t for t, _c in rendered]
        self.assertIn("Patch ›", texts)
        self.assertIn(b.theme.muted, [c for t, c in rendered if t == "Patch ›"], "muted at rest")

    def test_the_controller_control_is_a_plug_shape_the_names_and_a_caret_shape(self):
        b = self.rack(3)
        slot = next(s for s in b._engine_slot_list if s.engine == "sampler")
        names = slot.controllers
        card, rect, circle, polygon, rendered = self.draw_calls(b, "sampler")
        cy = card.controller_rect.centery
        plug = [c for c in circle.call_args_list if c.args[2][1] == cy and c.args[2][0] < card.controller_rect.x + 30]
        self.assertTrue(plug, "the MIDI plug ring is drawn as a shape at the control's left")
        self.assertTrue(polygon.called, "the caret is a polygon, not a glyph")
        tri = polygon.call_args.args[2]
        self.assertTrue(all(abs(y - cy) <= 8 for _x, y in tri))
        self.assertTrue(card.controller_rect.x <= min(x for x, _y in tri) and max(x for x, _y in tri) <= card.controller_rect.right)
        self.assertIn(names, [t for t, _c in rendered] if names else [es.NO_CONTROLLER])
        self.assertNotIn("▾", "".join(t for t, _c in rendered), "no glyph for the caret")

    def test_a_card_with_no_controller_says_so_on_its_control(self):
        b = self.rack(3)
        _card, _rect, _circle, _polygon, rendered = self.draw_calls(b, "sampler", controllers="")
        self.assertIn(es.NO_CONTROLLER, [t for t, _c in rendered])

    def test_a_press_on_a_bottom_row_control_highlights_it_until_the_release(self):
        import pygame

        b = self.rack(3)
        card = b.rack_cards["sampler"]
        for target, rect, ident in (
            ("patch", card.patch_rect, "rack:patch:sampler"),
            ("controller", card.controller_rect, "rack:ctl:sampler"),
        ):
            with self.subTest(control=target):
                b._handle_event(pygame.event.Event(pygame.MOUSEBUTTONDOWN, {"pos": center(rect), "button": 1}))
                self.assertTrue(b._pressed(ident))
                _c, _r, _ci, _p, rendered = self.draw_calls(b, "sampler")
                colours = [c for t, c in rendered if (t == "Patch ›") == (target == "patch")]
                self.assertIn(b.theme.accent, colours, "the pressed control is drawn in the accent colour")
                b._handle_event(pygame.event.Event(pygame.MOUSEBUTTONUP, {"pos": (0, 0), "button": 1}))
                self.assertFalse(b._pressed(ident), "the highlight ends with the finger")
                b.screen_state = Screen.BROWSER

    def test_the_rack_draws_every_card_and_the_plus(self):
        for slots in (1, 2, 3):
            b = self.rack(slots)
            b._draw_browser()

    def test_the_scenes_button_is_200_px_at_the_bars_left_clear_of_the_tab_out_and_the_badge(self):
        for looper_on in (False, True):
            b = self.rack(2)
            b.switches["looper"].off = not looper_on
            b._layout()
            r = b.scenes_btn_rect
            with self.subTest(looper_on=looper_on):
                self.assertEqual(r.w, rack_home.SCENES_W)
                self.assertEqual(r.w, 200)
                self.assertEqual(r.x, b.status_rect.x + 4, "the bar's left edge")
                self.assertGreaterEqual(r.h, 40)
                self.assertTrue(b.status_rect.y <= r.y and r.bottom <= b.status_rect.bottom)
                for other in (b.looper_hud_rect, b.vol_chip_rect, b.audio_profile_badge_rect):
                    if other.w > 0:
                        self.assertLessEqual(r.right, other.x, other)
                if looper_on:
                    self.assertGreaterEqual(b.looper_hud_rect.w, 76, "the Looper tab keeps its minimum")
        b._show_patch_view()
        self.assertEqual(b.scenes_btn_rect.w, 0, "only the Rack's bar has it")

    def test_a_tap_on_the_scenes_button_opens_the_scenes_screen(self):
        b = self.rack(2)
        with mock.patch.object(b, "_open_patch_screen") as patch, mock.patch.object(
            b, "_open_midi_routing_modal"
        ) as sheet, mock.patch.object(b, "_open_settings_panel") as settings:
            b._handle_browser_tap(center(b.scenes_btn_rect))
        for spy in (patch, sheet, settings):
            spy.assert_not_called()
        self.assertEqual((b.screen_state, b.home_view), (Screen.SCENES, "rack"))

    def test_the_slots_in_use_follow_the_providers_and_the_cards_relayout(self):
        b = self.rack(2)
        self.assertEqual(len(b.rack_cards), 2)
        self.give_b_a_preset()
        b._refresh_engine_slots(force=True)
        self.assertEqual(b._rack_slots.engines, ("surge", "sampler", "sampler_b"))
        self.assertEqual(len(b.rack_cards), 3)
        self.assertEqual(b.rack_plus_rect.w, 0)



class RackCardHeader(_CardsCase):
    """The card's header: the small slot label and font/category share the top
    row with the icons; the patch name has the row under it, the card's full
    inner width."""

    def draw_header(self, b, engine, **changes):
        import pygame

        slot = dataclasses.replace(next(s for s in b._engine_slot_list if s.engine == engine), **changes)
        texts = {"xs": [], "md": []}

        def spy(font, key):
            real = font.render

            def render(text, *args, **kwargs):
                texts[key].append(text)
                return real(text, *args, **kwargs)

            return mock.patch.object(font, "render", side_effect=render)

        with spy(b.font_xs, "xs"), spy(b.font_md, "md"):
            b._draw_rack_card(b.rack_cards[engine], slot)
        return texts

    def test_the_name_row_is_the_cards_full_inner_width_under_the_icons(self):
        for slots in (1, 2, 3):
            b = self.rack(slots)
            for engine, card in b.rack_cards.items():
                with self.subTest(slots=slots, engine=engine):
                    n = card.name_rect
                    self.assertEqual((n.x, n.w), (card.rect.x + rack_home.CARD_PAD, card.rect.w - 2 * rack_home.CARD_PAD))
                    self.assertGreaterEqual(n.h, rack_home.MIN_TARGET)
                    icons = [card.expand_rect] + ([card.menu_rect] if card.menu_rect.w else [])
                    for r in icons:
                        self.assertLessEqual(r.bottom, n.y, "the icons stay out of the name's row")
                    self.assertEqual(card.fader_rect.y, n.bottom)

    def test_the_top_row_holds_the_label_text_and_the_icons(self):
        for slots in (1, 3):
            b = self.rack(slots)
            for engine, card in b.rack_cards.items():
                with self.subTest(slots=slots, engine=engine):
                    top = card.label_rect
                    self.assertGreaterEqual(top.h, rack_home.MIN_TARGET)
                    self.assertEqual(top.y, card.expand_rect.y)
                    stop = card.menu_rect.x if card.menu_rect.w else card.expand_rect.x
                    self.assertLessEqual(top.right, stop, "the small text stops short of the icons")

    def test_a_long_patch_name_is_not_cut_in_a_three_slot_rack(self):
        b = self.rack(3)
        for engine in ("surge", "sampler", "sampler_b"):
            texts = self.draw_header(b, engine, title="Fingered Bass Deluxe")
            with self.subTest(engine=engine):
                self.assertIn("Fingered Bass Deluxe", texts["md"])
                self.assertFalse([t for t in texts["md"] if "\u2026" in t])

    def header_lines(self, b, engine, **changes):
        """(text, y) for each line the header draws, in draw order."""
        drawn = []
        rendered = []
        real_blit = b.screen.blit
        with mock.patch.object(b.screen, "blit", side_effect=lambda surf, pos, *a, **k: drawn.append(pos[1]) or real_blit(surf, pos, *a, **k)):
            slot = dataclasses.replace(next(s for s in b._engine_slot_list if s.engine == engine), **changes)
            spies = []
            for font in (b.font_xs, b.font_md):
                real = font.render
                spies.append(mock.patch.object(font, "render", side_effect=lambda t, *a, _r=real, **k: rendered.append(t) or _r(t, *a, **k)))
            for sp in spies:
                sp.start()
            try:
                card = b.rack_cards[engine]
                b._draw_card_header(card.label_rect, card.name_rect, slot)
            finally:
                for sp in spies:
                    sp.stop()
        return list(zip(rendered, drawn))

    def test_the_label_and_the_font_are_two_small_lines_above_the_name(self):
        # Mitch, 2026-12-06: one shared line did not work; split it in two.
        b = self.rack(3)
        lines = self.header_lines(b, "sampler", subtitle="FluidR3 GM", controllers="")
        self.assertEqual([t for t, _y in lines], ["SAMPLER A", "FluidR3 GM", lines[2][0]])
        (_l, label_y), (_f, font_y), (_n, name_y) = lines
        self.assertLess(label_y, font_y)
        self.assertLess(font_y, name_y)

    def test_the_font_line_has_the_cards_full_width_and_a_long_one_ends_in_an_ellipsis(self):
        b = self.rack(3)
        card = b.rack_cards["sampler"]
        long = "A Very Long SoundFont Collection Name 2026"
        lines = self.header_lines(b, "sampler", subtitle=long, controllers="")
        self.assertEqual(lines[0][0], "SAMPLER A", "the label is never cut")
        font = lines[1][0]
        self.assertTrue(font.endswith("\u2026") and long.startswith(font[:-1]), font)
        self.assertLessEqual(b.font_xs.size(font)[0], card.name_rect.w)
        self.assertGreater(b.font_xs.size(font)[0], card.label_rect.w, "wider than the old shared line allowed")

    def test_no_font_draws_only_the_label(self):
        b = self.rack(3)
        lines = self.header_lines(b, "sampler", subtitle="", controllers="")
        self.assertEqual([t for t, _y in lines][:1], ["SAMPLER A"])
        self.assertEqual(len(lines), 2, "label and name only")

    def test_the_expanded_card_has_the_same_two_rows(self):
        for engine in ("surge", "sampler", "sampler_b"):
            b = self.rack(3)
            b._handle_browser_tap(center(b.rack_cards[engine].expand_rect))
            card = b.rack_expanded_card
            with self.subTest(engine=engine):
                n = card.name_rect
                self.assertEqual((n.x, n.w), (card.rect.x + rack_home.CARD_PAD, card.rect.w - 2 * rack_home.CARD_PAD))
                for r in (card.patch_rect, card.collapse_rect, card.menu_rect):
                    if r.w:
                        self.assertLessEqual(r.bottom, n.y)
                self.assertLessEqual(card.label_rect.right, card.patch_rect.x)
                self.assertEqual(card.panel_rect.y, n.bottom)


class RackTaps(_CardsCase):
    def test_each_cards_patch_button_opens_its_own_slot(self):
        for engine in ("surge", "sampler", "sampler_b"):
            b = self.rack(3)
            with self.subTest(engine=engine):
                b._handle_browser_tap(center(b.rack_cards[engine].patch_rect))
                self.assertEqual(b.home_view, "patch")
                self.assertEqual(b.active_engine, engine)
                self.assertEqual(b.screen_state, Screen.BROWSER)

    def test_the_card_heading_is_not_a_target(self):
        b = self.rack(3)
        for engine in ("surge", "sampler", "sampler_b"):
            card = b.rack_cards[engine]
            # label, name and font line: the top-left of the name block, and its centre
            for pos in (center(card.name_rect), (card.name_rect.x + 12, card.name_rect.y + 10)):
                with self.subTest(engine=engine, pos=pos):
                    b._handle_browser_tap(pos)
                    self.assertEqual((b.home_view, b.screen_state, b.rack_expanded), ("rack", Screen.BROWSER, None))

    def test_the_chip_on_a_slot_that_is_not_active_opens_the_routing_sheet(self):
        b = self.rack(3)
        self.assertEqual(b.active_engine, "surge")
        for engine in ("sampler", "sampler_b"):
            b.screen_state = Screen.BROWSER
            with self.subTest(engine=engine):
                b._handle_browser_tap(center(b.rack_cards[engine].controller_rect))
                self.assertEqual(b.screen_state, Screen.MIDI_ROUTING_MODAL)
                self.assertEqual(b.active_engine, "surge", "the sheet does not switch slots")
                self.assertEqual(b.home_view, "rack")

    def test_done_on_the_sheet_returns_to_the_rack(self):
        b = self.rack(2)
        b._handle_browser_tap(center(b.rack_cards["sampler"].controller_rect))
        b._draw_midi_routing_modal()
        done = center(b._midi_routing_done_rect)
        b._handle_midi_routing_modal_pointer_down(done)
        b._handle_midi_routing_modal_pointer_up(done)
        self.assertEqual((b.screen_state, b.home_view), (Screen.BROWSER, "rack"))
        self.assertTrue(b._rack_view_up())

    def test_a_tap_on_a_bare_card_does_nothing(self):
        b = self.rack(2)
        card = b.rack_cards["surge"]
        bare = (card.rect.x + 2, card.fader_rect.y + 20)  # the card's own margin, left of its faders
        for pos in (bare,):
            b._handle_browser_tap(pos)
            self.assertEqual((b.screen_state, b.home_view), (Screen.BROWSER, "rack"))

    def test_with_the_switch_off_nothing_of_the_rack_exists(self):
        with mock.patch.dict(os.environ, {rack_home.RACK_HOME_ENV: "0"}):
            self.publish(sampler=False)
            b = self._make_browser(fx_enabled=False)
            b._layout()
            self.assertEqual(b.rack_cards, {})
            self.assertEqual(b.scenes_btn_rect.w, 0)


class OneTapActsOnce(_CardsCase):
    """A press a fader takes (a drag, the double-tap reset, or nothing on a
    greyed-out fader) takes its release too: the tap never reaches what lies
    under the fader as well, on either input path or any view."""

    PATHS = ("pygame", "evdev")

    def strip_fader(self, b, engine="surge"):
        return [c for c in b.rack_channels if c.engine == engine][0]

    def test_the_reset_double_tap_on_a_strip_fader_does_not_open_that_slot(self):
        for path in self.PATHS:
            with self.subTest(path=path):
                b = self.rack(3)
                b._expand_slot("sampler")
                ch = self.strip_fader(b)
                _RackCase.tap(self, path, b, center(ch.track_rect))  # sets the level
                self.assertEqual(b.rack_expanded, "sampler")
                _RackCase.tap(self, path, b, center(ch.track_rect))  # the reset
                self.assertEqual(b.rack_expanded, "sampler", "the reset gesture opened Surge")

    def test_a_tap_on_a_greyed_out_strip_fader_does_not_open_that_slot(self):
        for path in self.PATHS:
            with self.subTest(path=path):
                b = self.rack(3)
                b._expand_slot("sampler")
                ch = self.strip_fader(b)
                ch.enabled = False
                _RackCase.tap(self, path, b, center(ch.track_rect))
                self.assertEqual(b.rack_expanded, "sampler", "a dead fader's tap opened Surge")

    def views(self):
        """(name, browser) for each view with live faders."""
        b = self.rack(3)
        yield "cards", b
        b = self.rack(3)
        b._expand_slot("sampler")
        yield "open card", b
        b = self.rack(3)
        b._open_patch_screen("surge")
        b.left_nav_mode = next(m for m in type(b.left_nav_mode) if m.name != "ALL_PATCHES")
        yield "patch screen", b

    def test_no_fader_press_on_any_view_also_lands_as_a_tap(self):
        for path in self.PATHS:
            for disabled in (False, True):
                for name, b in self.views():
                    channels = b._live_mixer_channels()
                    self.assertTrue(channels, name)
                    ch = channels[0]
                    ch.enabled = not disabled
                    with self.subTest(path=path, view=name, disabled=disabled), \
                            mock.patch.object(b, "_handle_browser_tap") as tap:
                        _RackCase.tap(self, path, b, center(ch.track_rect))
                        _RackCase.tap(self, path, b, center(ch.track_rect))  # a reset when enabled
                        tap.assert_not_called()
                        # and a plain tap afterwards still lands: nothing left stuck
                        _RackCase.tap(self, path, b, (b.width - 2, b.height - 2))
                        tap.assert_called_once()


if __name__ == "__main__":
    unittest.main()
