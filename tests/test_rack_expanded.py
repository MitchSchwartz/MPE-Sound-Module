"""The expanded slot: one card holds today's fader pane, the others are strips."""

from __future__ import annotations

import unittest
from unittest import mock

from tests.fake_pygame import install_fake_pygame

install_fake_pygame()

from patch_browser import rack_home  # noqa: E402
from patch_browser.touch_ui_enums import Screen  # noqa: E402
from tests.test_rack_faders import ENGINES, SURGE_MOD, _FadersCase, center  # noqa: E402

#: The Patch screen's rects for the standard fixture (800x480, FX on), taken
#: before `_layout_detail_panel` was split out of `_layout`: the move must not
#: shift a pixel.
GOLDEN_MAIN = (250, 70, 550, 402)
GOLDEN_FAV = (752, 424, 40, 40)
GOLDEN_NORM = (614, 424, 128, 40)
# Right-aligned where the 320 px row ended (right edge 604); the row now hugs its
# label and switch, so it is narrower (the fake font's "Patch mod").
GOLDEN_MOD = (452, 424, 152, 40)
GOLDEN_FADERS = [
    # The slot's Level where Vol was: the same column (the fader swap only).
    # The Rack card's faders first (Level, Mod, FX), then the ones it hides.
    ("level", (299, 128, 54, 288), (321, 128, 10, 244)),
    ("patch_mod", (378, 128, 54, 288), (400, 128, 10, 244)),
    ("effect", (457, 128, 54, 288), (479, 128, 10, 244)),
    ("tail", (536, 128, 54, 288), (558, 128, 10, 244)),
    ("touch", (615, 128, 54, 288), (637, 128, 10, 244)),
    ("norm", (694, 128, 54, 288), (716, 128, 10, 244)),
]


def box(r):
    return (r.x, r.y, r.w, r.h)


def inside(inner, outer):
    return outer.x <= inner.x and outer.y <= inner.y and inner.right <= outer.right and inner.bottom <= outer.bottom


class _Expanded(_FadersCase):
    def open(self, engine="sampler_b"):
        b = self.rack()
        b._handle_browser_tap(center(b.rack_cards[engine].expand_rect))
        return b

    def patch_ids(self, engine):
        """What the Patch screen shows for a slot."""
        b = self.rack()
        b._open_patch_screen(engine)
        return [c.channel_id for c in b.mixer_channels]


class Expanding(_Expanded):
    def test_the_expand_target_opens_that_slot_and_makes_it_the_active_one(self):
        for engine in ENGINES:
            with self.subTest(engine=engine):
                b = self.open(engine)
                self.assertEqual((b.rack_expanded, b.active_engine, b.home_view), (engine, engine, "rack"))
                self.assertEqual(b.rack_cards, {})
                self.assertEqual(b.rack_plus_rect.w, 0, "the + column hides while a slot is open")

    def test_the_other_slots_are_138_px_strips_with_their_name_and_level(self):
        b = self.open("sampler")
        self.assertEqual(set(b.rack_strips), {"surge", "sampler_b"})
        for engine, strip in b.rack_strips.items():
            self.assertEqual(strip.rect.w, rack_home.STRIP_W)
            level = [c for c in b.rack_channels if c.engine == engine]
            self.assertEqual([c.channel_id for c in level], ["level"], "a strip shows Level alone")
            self.assertTrue(inside(level[0].column_rect, strip.rect))
        content = b._rack_content_rect()
        card = b.rack_expanded_card
        self.assertEqual(card.rect.w, content.w - 2 * (rack_home.STRIP_W + rack_home.RACK_GAP))
        self.assertEqual(max(r.rect.right for r in b.rack_strips.values()), content.right)

    def test_the_expanded_card_has_every_fader_the_patch_screen_shows_for_that_slot(self):
        for engine in ENGINES:
            with self.subTest(engine=engine):
                shown = self.patch_ids(engine)
                b = self.open(engine)
                self.assertEqual([c.channel_id for c in b.mixer_channels], shown)
                self.assertNotIn("volume", shown, "master Vol is the top bar's chip, not a slot's")
                self.assertEqual(shown[0], "level", "the slot's Level where Vol was")
                self.assertIn("norm", shown, "Norm is reachable in the expanded card")
                card = b.rack_expanded_card
                for c in b.mixer_channels:
                    self.assertTrue(inside(c.column_rect, card.panel_rect), c.channel_id)

    def test_the_star_and_the_mod_switch_and_norm_toggle_are_in_the_card(self):
        b = self.open("surge")
        card = b.rack_expanded_card
        self.assertTrue(inside(b.favorites_btn, card.panel_rect))
        self.assertTrue(inside(b.normalize_btn, card.panel_rect))
        self.assertGreater(b.mod_wheel_switch_rect.w, 0)
        self.assertTrue(inside(b.mod_wheel_switch_rect, card.panel_rect))

    def test_patch_and_collapse_sit_in_the_header_and_are_big_enough(self):
        b = self.open("sampler")
        card = b.rack_expanded_card
        for r in (card.patch_rect, card.collapse_rect, card.menu_rect):
            self.assertGreaterEqual((r.w, r.h), (40, 40))
            self.assertLessEqual(r.bottom, card.panel_rect.y)
        b = self.open("surge")
        self.assertEqual(b.rack_expanded_card.menu_rect.w, 0, "Surge has no dots")

    def test_the_expanded_rack_draws(self):
        for engine in ENGINES:
            b = self.open(engine)
            b._draw_browser()

    def test_the_panel_is_the_active_slots_so_a_patch_load_moves_the_open_card(self):
        b = self.open("sampler")
        b._set_active_engine("sampler_b")  # a patch loaded on B
        self.assertEqual(b.rack_expanded, "sampler_b")


class TheNameIsShownOnce(_Expanded):
    """The header already carries the patch name, so the open card has no big
    duplicate title under it; the faders take the room."""

    def test_the_big_title_is_not_drawn_in_the_open_card(self):
        for engine in ENGINES:
            with self.subTest(engine=engine):
                b = self.open(engine)
                big = []
                real = b.font_lg.render
                with mock.patch.object(
                    b.font_lg, "render", side_effect=lambda t, *a, **k: (big.append(t), real(t, *a, **k))[1]
                ):
                    b._draw_browser()
                self.assertEqual([t for t in big if t not in ("♥", "♡")], [], "no large title in the open card (the heart is a large glyph)")

    def test_the_name_appears_once_in_the_open_card(self):
        for engine in ENGINES:
            with self.subTest(engine=engine):
                b = self.open(engine)
                title = next(s.title for s in b._engine_slot_list if s.engine == engine)
                seen = []
                spies = []
                for font in (b.font_xs, b.font_sm, b.font_md, b.font_lg):
                    real = font.render
                    spies.append(
                        mock.patch.object(font, "render", side_effect=lambda t, *a, _r=real, **k: (seen.append(t), _r(t, *a, **k))[1])
                    )
                for spy in spies:
                    spy.start()
                try:
                    b._draw_rack_expanded(b.rack_expanded_card, next(s for s in b._engine_slot_list if s.engine == engine))
                finally:
                    for spy in spies:
                        spy.stop()
                self.assertEqual(seen.count(title), 1)

    def test_the_faders_start_under_the_header(self):
        for engine in ENGINES:
            with self.subTest(engine=engine):
                b = self.open(engine)
                panel = b.rack_expanded_card.panel_rect
                top = min(c.track_rect.y for c in b.mixer_channels)
                self.assertLessEqual(top - panel.y, 16, "the room the title took is the faders'")

    def test_the_patch_screen_keeps_its_title(self):
        b = self.rack()
        b._open_patch_screen("sampler")
        lines, _cat, *_ = b._detail_title_block()
        self.assertTrue(lines)


class CollapsingAndStrips(_Expanded):
    def test_the_collapse_target_restores_the_rack(self):
        b = self.open("sampler_b")
        b._handle_browser_tap(center(b.rack_expanded_card.collapse_rect))
        self.assertIsNone(b.rack_expanded)
        self.assertEqual(tuple(b.rack_cards), ENGINES)
        self.assertEqual(b.rack_strips, {})
        self.assertIsNone(b.rack_expanded_card)

    def test_a_strip_tap_expands_that_slot(self):
        b = self.open("sampler")
        strip = b.rack_strips["surge"]
        b._handle_browser_tap((strip.name_rect.x + 10, strip.name_rect.y + 10))
        self.assertEqual((b.rack_expanded, b.active_engine), ("surge", "surge"))
        self.assertEqual(set(b.rack_strips), {"sampler", "sampler_b"})

    def test_the_open_cards_heading_is_not_a_target_and_patch_still_is(self):
        b = self.open("sampler")
        card = b.rack_expanded_card
        b._handle_browser_tap(center(card.name_rect))
        self.assertEqual((b.home_view, b.rack_expanded), ("rack", "sampler"))
        b._handle_browser_tap(center(card.patch_rect))
        self.assertEqual((b.home_view, b.active_engine), ("patch", "sampler"))

    def test_a_tap_on_a_strips_norm_fader_does_not_expand_it(self):
        b = self.open("sampler")
        norm = next(c for c in b.rack_channels if c.engine == "surge")
        self.touch("pygame", b, center(norm.column_rect))
        self.assertEqual(b.rack_expanded, "sampler")

    def test_back_from_the_patch_screen_returns_to_the_open_card(self):
        b = self.open("sampler")
        b._handle_browser_tap(center(b.rack_expanded_card.patch_rect))
        self.assertEqual((b.home_view, b.active_engine), ("patch", "sampler"))
        b._handle_browser_tap(center(b.rack_back_btn))
        self.assertEqual((b.home_view, b.rack_expanded), ("rack", "sampler"))

    def test_a_slot_that_goes_away_hands_the_open_card_to_surge(self):
        b = self.open("sampler_b")
        b.providers["sampler"].off = True  # the Sampler is turned off: B leaves the rack with A
        b._refresh_engine_slots(force=True)
        self.assertEqual((b.rack_expanded, b.active_engine), ("surge", "surge"))
        self.assertEqual(tuple(b.rack_strips), ())


class PanelControlsRunAgainstTheOpenSlot(_Expanded):
    def test_dragging_the_panels_fx_on_b_moves_b_alone(self):
        b = self.open("sampler_b")
        before = self.depths(b)
        effect = next(c for c in b.mixer_channels if c.channel_id == "effect")
        for path in ("pygame", "evdev"):
            self.drag(path, b, effect, 0.1, 0.9)
        after = self.depths(b)
        self.assertNotEqual(after["sampler_b"], before["sampler_b"])
        self.assertEqual((after["surge"], after["sampler"]), (before["surge"], before["sampler"]))

    def test_dragging_a_strips_level_pins_that_slot_not_the_open_one(self):
        b = self.open("sampler")
        level = next(c for c in b.rack_channels if c.engine == "sampler_b")
        # Down: an unmeasured preset has no boost, so a drag up moves nothing
        # and pins nothing.
        self.drag("pygame", b, level, 0.7, 0.2)
        self.assertIsNotNone(b.level_pins.get("sampler_b"))
        self.assertIsNone(b.level_pins.get("sampler"))

    def test_the_star_toggles_the_open_slots_favourite(self):
        b = self.open("sampler")
        with mock.patch.object(b, "_toggle_favorites") as toggle:
            b._handle_browser_tap(center(b.favorites_btn))
        toggle.assert_called_once()

    def test_the_fx_label_opens_the_picker_and_done_returns_to_the_open_card(self):
        b = self.open("surge")
        label = b._effect_label_rect()
        self.assertGreater(label.w, 0)
        self.touch("pygame", b, center(label))
        self.assertEqual(b.screen_state, Screen.FX_EFFECT_MODAL)
        b._close_fx_effect_modal()
        self.assertEqual((b.screen_state, b.home_view, b.rack_expanded), (Screen.BROWSER, "rack", "surge"))

    def test_the_mod_switch_flips_the_open_slots_knob(self):
        b = self.open("surge")
        with mock.patch.object(b, "_toggle_mod_wheel_target") as toggle:
            b._handle_browser_tap(center(b.mod_wheel_switch_rect))
        toggle.assert_called_once()

    def test_collapsed_the_panels_controls_take_no_touch_again(self):
        b = self.open("surge")
        star = center(b.favorites_btn)
        b._handle_browser_tap(center(b.rack_expanded_card.collapse_rect))
        with mock.patch.object(b, "_toggle_favorites") as toggle:
            b._handle_browser_tap(star)
        toggle.assert_not_called()


class AnOpenCardsFadersStayOnItsSlotMidDrag(_Expanded):
    def test_a_drag_on_as_level_survives_the_active_engine_changing_to_b(self):
        """The open card's Level is bound to its slot: when the card moves to B
        under the finger, the drag goes on on A's strip (its Level), never B's."""
        import pygame

        b = self.open("sampler")
        before = self.norms(b)
        level = next(c for c in b.mixer_channels if c.channel_id == "level")
        self.assertEqual(level.engine, "sampler", "the open card's faders are bound to its slot")
        t = level.track_rect
        x = level.column_rect.centerx
        # Down: an unmeasured preset has no boost, so a drag up would move nothing.
        down, mid, end = (t.bottom - int(t.h * f) for f in (0.8, 0.5, 0.2))
        b._handle_event(pygame.event.Event(pygame.MOUSEBUTTONDOWN, {"pos": (x, down), "button": 1}))
        b._handle_event(pygame.event.Event(pygame.MOUSEMOTION, {"pos": (x, mid), "rel": (0, 0), "buttons": (1, 0, 0)}))
        b._set_active_engine("sampler_b")  # B's playing() changed under the finger
        b._handle_event(pygame.event.Event(pygame.MOUSEMOTION, {"pos": (x, end), "rel": (0, 0), "buttons": (1, 0, 0)}))
        b._handle_event(pygame.event.Event(pygame.MOUSEBUTTONUP, {"pos": (x, end), "button": 1}))
        self.assertIsNotNone(b.providers["sampler"].level_pin(), "A's Level pinned")
        self.assertIsNone(b.providers["sampler_b"].level_pin(), "B's Level untouched")
        self.assertEqual(self.norms(b), before, "no Norm store written")

    def test_the_open_cards_fx_label_still_names_the_chain_and_keeps_its_caret(self):
        b = self.open("surge")
        effect = next(c for c in b.mixer_channels if c.channel_id == "effect")
        self.assertEqual(b._mixer_channel_label(effect), b.fx_model.chain_label())
        self.assertTrue(b._is_pane_channel(effect))
        self.assertFalse(any(b._is_pane_channel(c) for c in b.rack_channels))


class PatchScreenIsUnchangedByTheMove(_FadersCase):
    def rects(self, b):
        return {
            "main": box(b.main_rect), "fav": box(b.favorites_btn), "norm": box(b.normalize_btn),
            "mod": box(b.mod_wheel_switch_rect),
            "faders": [(c.channel_id, box(c.column_rect), box(c.track_rect)) for c in b.mixer_channels],
        }

    def test_the_patch_screens_rects_are_what_they_were_before_the_split(self):
        from tests.test_rack_home import _RackCase

        class Case(_RackCase):
            def runTest(self):
                pass

        for switch in (None, "1"):
            case = Case()
            case.SWITCH = switch
            case.setUp()
            try:
                b = case.make()
                b._show_patch_view()  # the unit's one slot is the open card on the Rack
                with self.subTest(switch=switch):
                    got = self.rects(b)
                    self.assertEqual(got["main"], GOLDEN_MAIN)
                    self.assertEqual((got["fav"], got["norm"], got["mod"]), (GOLDEN_FAV, GOLDEN_NORM, GOLDEN_MOD))
                    self.assertEqual(got["faders"], GOLDEN_FADERS)
                    b._layout_detail_panel()  # the split-out method, run again: nothing moves
                    self.assertEqual(self.rects(b), got)
            finally:
                case.doCleanups()

    def test_an_open_card_does_not_leave_its_panel_rects_on_the_patch_screen(self):
        b = self.rack()
        b._show_patch_view()
        before = self.rects(b)
        b._show_rack_view()
        b._handle_browser_tap(center(b.rack_cards["sampler"].expand_rect))
        b._handle_browser_tap(center(b.rack_expanded_card.patch_rect))
        b._open_patch_screen("surge")
        self.assertEqual(b.rack_expanded, "surge")
        self.assertEqual(box(b.main_rect), before["main"])


if __name__ == "__main__":
    unittest.main()
