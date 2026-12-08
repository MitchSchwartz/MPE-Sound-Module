"""The Patch mod switch: its label sits right beside the switch, and the touch
target covers both (Patch screen and the Rack's expanded card)."""

from __future__ import annotations

import unittest
from unittest import mock

from tests.fake_pygame import install_fake_pygame

install_fake_pygame()

from tests.test_fx_touch_ui import _BrowserCase  # noqa: E402
from tests.test_rack_home import _CardsCase, center  # noqa: E402

MAX_GAP_PX = 14
MIN_TARGET_H = 40


class _Geometry:
    def drawn(self, b):
        """(label_left, label_right, switch_rect) as the draw puts them."""
        spans = []
        switches = []
        norm = "patch_browser.touch_browser_normalization."

        def text_block(_screen, font, lines, x, _y, *_a, **_k):
            spans.append((x, x + max(b._text_px(font, line) for line in lines)))

        with mock.patch(norm + "blit_text_block", side_effect=text_block), mock.patch(
            norm + "draw_toggle_switch", side_effect=lambda _s, rect, **_k: switches.append(rect)
        ):
            b._draw_mod_wheel_row()
        self.assertEqual((len(spans), len(switches)), (1, 1))
        return spans[0][0], spans[0][1], switches[0]

    def check(self, b):
        self.assertGreater(b.mod_wheel_switch_rect.w, 0)
        left, right, switch = self.drawn(b)
        gap = switch.x - right
        self.assertGreaterEqual(gap, 4, "label and switch do not touch")
        self.assertLessEqual(gap, MAX_GAP_PX, f"label ends {right}, switch starts {switch.x}")
        hit = b.mod_wheel_switch_rect
        self.assertGreaterEqual(hit.h, MIN_TARGET_H)
        self.assertLessEqual(hit.x, left)
        self.assertGreaterEqual(hit.right, switch.right)
        for pos in ((left, hit.centery), (right - 1, hit.centery), center(switch)):
            self.assertTrue(b._mod_wheel_switch_hit(pos), pos)


class PatchScreenModSwitch(_BrowserCase, _Geometry):
    def test_label_is_right_beside_the_switch(self):
        b = self._make_browser(fx_enabled=True)
        b.fx_model.uses_mod_wheel = True
        b._layout()
        self.check(b)

    def test_still_beside_it_with_a_longer_label(self):
        b = self._make_browser(fx_enabled=True)
        b.fx_model.uses_mod_wheel = True
        with mock.patch.object(b, "_mod_knob_switch_label", return_value="Tube+Chorus"):
            b._layout()
            self.check(b)


class RackExpandedCardModSwitch(_CardsCase, _Geometry):
    def test_the_expanded_cards_switch_has_the_same_gap(self):
        b = self.rack(3)
        b._expand_slot("sampler")
        b._layout()
        self.check(b)


if __name__ == "__main__":
    unittest.main()
