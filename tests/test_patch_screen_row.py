"""The Patch screen's bottom row has the same items in the same places for
Surge and the Samplers: the routing chip at the left, then the mod switch, the
Norm. toggle and the heart at the right. An item an engine lacks (the Sampler
has no Norm. toggle) leaves its place empty; nothing else moves."""

from __future__ import annotations

import unittest

from tests.fake_pygame import install_fake_pygame

install_fake_pygame()

from patch_browser.fx_policy import MOD_WHEEL_EFFECT, MOD_WHEEL_PATCH_FIRST  # noqa: E402
from tests.test_rack_faders import ENGINES, _FadersCase  # noqa: E402


class BottomRow(_FadersCase):
    def row(self, b, engine, target):
        b._open_patch_screen(engine)
        b.fx_model.set_target(target)
        b._layout()
        return {
            "chip": b.patch_controller_rect,
            "mod_switch_right": b.mod_wheel_switch_rect.right,
            "mod_y": (b.mod_wheel_switch_rect.y, b.mod_wheel_switch_rect.h),
            "norm_slot": b.normalize_btn,
            "heart": b.favorites_btn,
        }

    def test_every_slot_has_the_same_places_whatever_the_mod_switchs_label(self):
        for target in (MOD_WHEEL_PATCH_FIRST, MOD_WHEEL_EFFECT):
            b = self.rack()
            rows = {e: self.row(b, e, target) for e in ENGINES}
            for engine in ENGINES[1:]:
                with self.subTest(target=target, engine=engine):
                    self.assertEqual(rows[engine], rows["surge"])

    def test_left_to_right_the_row_is_chip_mod_switch_norm_heart_on_one_line(self):
        b = self.rack()
        for engine in ENGINES:
            with self.subTest(engine=engine):
                self.row(b, engine, MOD_WHEEL_EFFECT)  # the longest label
                chip, mod, norm, heart = b.patch_controller_rect, b.mod_wheel_switch_rect, b.normalize_btn, b.favorites_btn
                self.assertLessEqual(chip.right + 10, mod.x, "a long label never runs under the chip")
                self.assertLessEqual(mod.right, norm.x)
                self.assertLessEqual(norm.right, heart.x)
                self.assertEqual({r.y for r in (chip, mod, norm, heart)}, {chip.y})
                self.assertEqual({r.h for r in (chip, mod, norm, heart)}, {40})

    def test_the_sampler_leaves_the_norm_place_empty(self):
        b = self.rack()
        b._open_patch_screen("sampler")
        self.assertFalse(b._normalize_toggle_shown())
        self.assertGreater(b.normalize_btn.w, 0, "the place is kept")
        b._open_patch_screen("surge")
        self.assertTrue(b._normalize_toggle_shown())


if __name__ == "__main__":
    unittest.main()
