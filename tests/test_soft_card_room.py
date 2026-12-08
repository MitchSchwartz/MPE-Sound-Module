"""The Soft patch card's raise has room: its light (the left and top edges)
falls on empty page, not on the nav's scrollbar or the patch title above it."""

from __future__ import annotations

import unittest

from tests.fake_pygame import install_fake_pygame

install_fake_pygame()

from patch_browser import soft_skin, ui_theme  # noqa: E402
from patch_browser import touch_browser_layout as layout  # noqa: E402
from patch_browser.rack_home import RACK_GAP  # noqa: E402
from tests.test_rack_faders import _FadersCase  # noqa: E402


class CardRoom(_FadersCase):
    def patch_screen(self, engine):
        b = self.rack()
        b.theme_mode = ui_theme.THEME_MODE_SOFT
        b.theme = ui_theme.theme_for_mode(b.theme_mode)
        b._handle_browser_tap((b.rack_cards[engine].patch_rect.centerx, b.rack_cards[engine].patch_rect.centery))
        self.assertEqual(b.home_view, layout.VIEW_PATCH)
        b._layout()
        return b

    def check(self, engine):
        b = self.patch_screen(engine)
        reach_x, reach_y = soft_skin.CARD_RAISE.light_reach
        card = b.control_card_rect
        title_bottom = b._detail_title_block()[4]
        self.assertGreater(card.y - title_bottom, reach_y)  # clear of the title text
        strip = b.jump_strip_rect
        if strip.w > 0:  # the scrollbar, when the list overflows
            self.assertGreaterEqual(card.x - strip.right, reach_x)
        self.assertGreaterEqual(card.x - b.left_panel_rect.right, reach_x)  # and the nav itself

    def test_surge_patch_screen(self):
        self.check("surge")

    def test_sampler_patch_screen(self):
        engine = next(e for e in self.rack().rack_cards if e != "surge")
        self.check(engine)

    def test_room_is_a_few_gaps_not_a_slab(self):
        self.assertLessEqual(layout.SOFT_CARD_ROOM_X, RACK_GAP * 2)
        self.assertLessEqual(layout.SOFT_CARD_ROOM_Y, RACK_GAP * 2)


if __name__ == "__main__":
    unittest.main()
