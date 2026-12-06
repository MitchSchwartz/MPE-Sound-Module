"""The Patch screen's control section sits in the same rounded card the Rack's
slots do, with the patch title above it on the page."""

from __future__ import annotations

import os
import unittest
from unittest import mock

from tests.fake_pygame import install_fake_pygame

install_fake_pygame()

from patch_browser import rack_home  # noqa: E402
from tests.test_rack_add_remove import _AddRemove  # noqa: E402
from tests.test_rack_home import center  # noqa: E402


def inside(inner, outer):
    return outer.x <= inner.x and outer.y <= inner.y and inner.right <= outer.right and inner.bottom <= outer.bottom


class ControlCard(_AddRemove):
    def filled_rects(self, b):
        import pygame

        with mock.patch.object(pygame.draw, "rect") as rect:
            b._draw_main_detail()
        return [(c.args[1], c.args[2], c.kwargs.get("border_radius")) for c in rect.call_args_list]

    def card_of(self, b):
        fill = rack_home.card_fill(b.theme.bg)
        cards = [(r, radius) for colour, r, radius in self.filled_rects(b) if colour == fill]
        self.assertTrue(cards, "no rect in the Rack card's fill")
        return cards[0]

    def check(self, b):
        card, radius = self.card_of(b)
        self.assertEqual(radius, 10, "the Rack card's corner radius")
        for channel in b.mixer_channels:
            self.assertTrue(inside(channel.column_rect, card), channel.channel_id)
        for rect in (b.favorites_btn, b.normalize_btn, b.mod_wheel_switch_rect):
            if rect.w:
                self.assertTrue(inside(rect, card))
        name_lines, _cat, _ny, cat_y, header_bottom = b._detail_title_block()
        if b.detail_patch:  # with none, the "Select a patch" hint is in the card
            self.assertGreaterEqual(card.y, header_bottom, "the title sits above the card, not in it")
        self.assertEqual(card.bottom, b.main_rect.bottom)
        self.assertEqual((card.x, card.w), (b.main_rect.x, b.main_rect.w))
        return card

    def test_the_patch_screens_controls_are_in_a_rack_style_card_on_every_slot(self):
        b = self.rack(3)
        for engine in ("surge", "sampler", "sampler_b"):
            with self.subTest(engine=engine):
                b._open_patch_screen(engine)
                self.check(b)

    def test_the_old_pane_fill_is_not_drawn_behind_the_title(self):
        b = self.rack(3)
        b._open_patch_screen("surge")
        card = self.check(b)
        pane = [r for colour, r, _ in self.filled_rects(b) if colour == b.theme.content_surface() and colour != rack_home.card_fill(b.theme.bg)]
        self.assertEqual([r for r in pane if r.y < card.y], [], "the title is on the page")

    def test_release_1_with_the_rack_off_has_the_same_card(self):
        with mock.patch.dict(os.environ, {rack_home.RACK_HOME_ENV: "0"}):
            b = self.sampler_browser()
            b._set_active_engine("sampler")
            self.check(b)

    def test_the_open_rack_card_is_not_framed_twice(self):
        b = self.rack(3)
        b._handle_browser_tap(center(b.rack_cards["sampler"].expand_rect))
        fills = [colour for colour, *_ in self.filled_rects(b)]
        self.assertNotIn(rack_home.card_fill(b.theme.bg), fills)
        self.assertIn(rack_home.expanded_fill(b.theme.bg), fills)


if __name__ == "__main__":
    unittest.main()
