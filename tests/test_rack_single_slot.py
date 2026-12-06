"""One slot in the Rack: it has the whole space, so it shows every control the
expanded card has, with no collapse icon. The "+" column stays."""

from __future__ import annotations

import unittest
from unittest import mock

from tests.fake_pygame import install_fake_pygame

install_fake_pygame()

from patch_browser import engine_slots as es  # noqa: E402
from patch_browser import rack_home  # noqa: E402
from tests.test_rack_add_remove import _AddRemove  # noqa: E402
from tests.test_rack_home import center  # noqa: E402


def inside(inner, outer):
    return outer.x <= inner.x and outer.y <= inner.y and inner.right <= outer.right and inner.bottom <= outer.bottom


class OneSlot(_AddRemove):
    def rack(self, slots, fx=True):
        if slots != 1:
            return super().rack(slots)
        from patch_browser.touch_ui_enums import Screen

        self.publish(sampler=False)
        b = self._make_browser(fx_enabled=fx)
        b.loaded_patch_info = {"name": "Kick", "category": "Argitoth", "path": "/p/Kick.fxp"}
        b.screen_state = Screen.BROWSER
        b._refresh_engine_slots(force=True)
        b._layout()
        return b

    def lone_with_plus(self):
        """Surge alone while the Sampler is on with A emptied: "+" adds A."""
        self.empty_a()
        b = super().rack(2)
        self.assertEqual(b._rack_slots.engines, ("surge",))
        self.assertEqual(b._rack_slots.add, es.ADD_SAMPLER_A)
        return b

    def test_the_one_slot_is_an_open_card_with_the_plus_column_beside_it(self):
        b = self.lone_with_plus()
        card = b.rack_expanded_card
        self.assertIsNotNone(card)
        self.assertEqual((b.rack_expanded, b.rack_cards, b.rack_strips), ("surge", {}, {}))
        self.assertGreater(b.rack_plus_rect.w, 0, "the + column stays")
        self.assertEqual(card.rect.right + rack_home.RACK_GAP, b.rack_plus_rect.x)
        content = b._rack_content_rect()
        self.assertEqual((card.rect.x, card.rect.y, card.rect.h), (content.x, content.y, content.h))

    def test_it_has_no_collapse_icon_and_draws_none(self):
        b = self.rack(1)
        self.assertEqual(b.rack_expanded_card.collapse_rect.w, 0)
        self.assertEqual(self.lone_with_plus().rack_expanded_card.collapse_rect.w, 0)
        with mock.patch.object(b, "_draw_expand_icon") as icon:
            b._draw_browser()
        icon.assert_not_called()

    def test_it_has_every_control_of_the_expanded_card_and_they_fit_the_card(self):
        b = self.rack(1)
        ids = [c.channel_id for c in b.mixer_channels]
        self.assertIn("volume", ids)
        self.assertIn("tail", ids)
        self.assertIn("touch", ids)
        self.assertIn("norm", ids)
        self.assertIn("patch_mod", ids)
        panel = b.rack_expanded_card.panel_rect
        for c in b.mixer_channels:
            self.assertTrue(inside(c.column_rect, panel), c.channel_id)
        self.assertTrue(b._normalize_toggle_shown())
        for rect in (b.normalize_btn, b.favorites_btn, b.mod_wheel_switch_rect):
            self.assertGreater(rect.w, 0)
            self.assertTrue(inside(rect, panel))
        self.assertEqual(ids, [c.channel_id for c in self.patch_screen_channels()])

    def patch_screen_channels(self):
        b = self.rack(1)
        b._open_patch_screen("surge")
        return b.mixer_channels

    def test_its_header_is_the_cards_two_rows_with_no_big_title(self):
        b = self.rack(1)
        card = b.rack_expanded_card
        self.assertEqual((card.name_rect.x, card.name_rect.w), (card.rect.x + rack_home.CARD_PAD, card.rect.w - 2 * rack_home.CARD_PAD))
        self.assertEqual(b._detail_title_block()[0], [])
        b._draw_browser()

    def test_the_routing_chip_is_in_the_open_cards_bottom_row_and_opens_the_sheet(self):
        b = self.rack(1)
        chip = b.patch_controller_rect
        self.assertGreaterEqual((chip.w, chip.h), (40, 40))
        self.assertTrue(inside(chip, b.rack_expanded_card.panel_rect))
        self.assertLessEqual(chip.right, b.mod_wheel_switch_rect.x)
        with mock.patch.object(b, "_open_midi_routing_modal") as sheet:
            b._handle_browser_tap(center(chip))
        sheet.assert_called_once_with(from_browser=True)

    def test_patch_still_opens_the_patch_screen_and_the_plus_still_adds(self):
        b = self.lone_with_plus()
        with mock.patch.object(b, "_rack_plus_tap") as plus:
            b._handle_browser_tap(center(b.rack_plus_rect))
        plus.assert_called_once()
        b._handle_browser_tap(center(b.rack_expanded_card.patch_rect))
        self.assertEqual((b.home_view, b.active_engine), ("patch", "surge"))

    def test_a_second_slot_goes_back_to_cards_and_the_card_is_not_left_open(self):
        b = self.rack(1)
        self.assertEqual(b.rack_expanded, "surge")
        self.publish(sampler=True)
        es.set_choice(self.big, preset=es.Preset(0, 0, "Grand"))
        b.providers["sampler"].catalog = self.sampler_browser().providers["sampler"].catalog
        b._refresh_engine_slots(force=True)
        b._layout()
        self.assertGreaterEqual(len(b._rack_slots.engines), 2)
        self.assertIsNone(b.rack_expanded)
        self.assertEqual(len(b.rack_cards), len(b._rack_slots.engines))

    def test_a_card_the_player_opened_stays_open_after_a_slot_goes_to_one(self):
        b = self.rack(3)
        b._handle_browser_tap(center(b.rack_cards["sampler"].expand_rect))
        self.assertEqual(b.rack_expanded, "sampler")
        self.assertGreater(b.rack_expanded_card.collapse_rect.w, 0, "a card opened from several keeps its collapse icon")


if __name__ == "__main__":
    unittest.main()
