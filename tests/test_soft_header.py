"""The Soft theme's header: every item one height on one centre line, a
deliberate gap to the cards, CPU and the overflow glyph without a face, and
the two treatments (quiet pills, display strip). Flat keeps its header."""

from __future__ import annotations

import unittest
from unittest import mock

from tests.fake_pygame import install_fake_pygame

install_fake_pygame()

from patch_browser import soft_skin, ui_theme  # noqa: E402
from patch_browser import touch_browser_layout as layout  # noqa: E402
from patch_browser.rack_home import RACK_GAP  # noqa: E402
from tests.test_rack_faders import _FadersCase  # noqa: E402


class _HeaderCase(_FadersCase):
    def themed(self, mode=ui_theme.THEME_MODE_SOFT, variant="A"):
        patcher = mock.patch.object(soft_skin, "HEADER_VARIANT", variant)
        patcher.start()
        self.addCleanup(patcher.stop)
        b = self.rack()
        b.theme_mode = mode
        b.theme = ui_theme.theme_for_mode(mode)
        b._layout()
        return b

    @staticmethod
    def items(b):
        """The header's rects, in the soft look: tabs, badge, chip, and the plain CPU and glyph."""
        rects = [b.scenes_btn_rect, b.looper_hud_rect, b.audio_profile_badge_rect, b.vol_chip_rect]
        return [r for r in rects if r.w > 0]


class Geometry(_HeaderCase):
    def test_every_pill_is_one_height_on_one_centre_line(self):
        b = self.themed()
        pills = self.items(b)
        self.assertGreaterEqual(len(pills), 3)
        self.assertEqual({r.h for r in pills}, {layout.HEADER_ITEM_H})
        line = b.status_rect.y + b.status_rect.h // 2
        for r in pills + [b.cpu_meter_rect, b.system_settings_btn]:
            self.assertEqual(r.y + r.h // 2, line, r)

    def test_the_gap_to_the_cards_is_the_gap_between_cards(self):
        b = self.themed()
        bottom = max(r.bottom for r in self.items(b))
        tops = {c.rect.y for c in b.rack_cards.values()}
        self.assertEqual(len(tops), 1)
        self.assertEqual(tops.pop() - bottom, layout.SOFT_HEADER_GAP)
        self.assertEqual(layout.SOFT_HEADER_GAP, RACK_GAP)
        cards = sorted(b.rack_cards.values(), key=lambda c: c.rect.x)
        self.assertEqual(cards[1].rect.x - cards[0].rect.right, RACK_GAP)

    def test_hit_targets_do_not_shrink(self):
        b = self.themed()
        self.assertGreaterEqual(b.system_settings_btn.w, 48)
        self.assertGreaterEqual(b.system_settings_btn.h, 44)
        self.assertGreaterEqual(b.audio_profile_badge_rect.h, 24)
        self.assertGreaterEqual(b.scenes_btn_rect.h, 40)
        self.assertGreaterEqual(b.vol_chip_rect.h, 40)

    def test_flat_keeps_its_header(self):
        b = self.themed(ui_theme.THEME_MODE_STANDARD)
        self.assertEqual(b.audio_profile_badge_rect.h, 24)
        top = {c.rect.y for c in b.rack_cards.values()}
        self.assertEqual(top, {b.status_rect.bottom + 10})
        self.assertEqual(b.scenes_btn_rect.h, 40)


class Drawing(_HeaderCase):
    def _faces(self, b):
        """Rects of every soft face drawn for the status bar."""
        out = []
        real_r, real_w = soft_skin.draw_raised, soft_skin.draw_recessed
        with mock.patch.object(soft_skin, "draw_raised", side_effect=lambda t, r, **k: (out.append(("raised", r, k.get("style"))), real_r(t, r, **k))[1]), \
                mock.patch.object(soft_skin, "draw_recessed", side_effect=lambda t, r, **k: (out.append(("recessed", r, k.get("style"))), real_w(t, r, **k))[1]):
            b._draw_status_bar()
        return out

    @staticmethod
    def _touches(face, rect):
        r = face[1]
        return r.x < rect.right and rect.x < r.right and r.y < rect.bottom and rect.y < r.bottom

    def test_cpu_and_the_overflow_glyph_have_no_face(self):
        for variant in ("A", "B"):
            with self.subTest(variant):
                b = self.themed(variant=variant)
                faces = self._faces(b)
                for plain in (b.cpu_meter_rect, b.system_settings_btn):
                    self.assertEqual([f for f in faces if f[0] == "raised" and self._touches(f, plain)], [])
                    # nor a pill-sized well: only variant B's strip may cover them
                    self.assertFalse([f for f in faces if f[2] is not soft_skin.STRIP_INSET and self._touches(f, plain)])

    def test_variant_a_pills_use_the_header_relief(self):
        b = self.themed(variant="A")
        raised = [f for f in self._faces(b) if f[0] == "raised"]
        self.assertGreaterEqual(len(raised), 3)
        self.assertEqual({f[2] for f in raised}, {soft_skin.HEADER_RAISE})
        self.assertEqual([f for f in self._faces(b) if f[2] is soft_skin.STRIP_INSET], [])

    def test_variant_b_is_one_strip_and_the_items_have_no_faces(self):
        b = self.themed(variant="B")
        faces = self._faces(b)
        self.assertEqual([f for f in faces if f[0] == "raised"], [])
        strips = [f for f in faces if f[2] is soft_skin.STRIP_INSET]
        self.assertEqual(len(strips), 1)
        strip = strips[0][1]
        self.assertTrue(strip.x <= b.status_rect.x + 4 and strip.right >= b.status_rect.right - 4)
        for r in self.items(b):
            self.assertTrue(strip.y <= r.y and r.bottom <= strip.bottom)

    def test_the_open_item_is_pressed_in_under_either_variant(self):
        for variant in ("A", "B"):
            with self.subTest(variant):
                b = self.themed(variant=variant)
                with mock.patch.object(b, "_vol_popover_up", return_value=True):
                    faces = self._faces(b)
                wells = [f for f in faces if f[0] == "recessed" and f[2] is soft_skin.WELL_INSET]
                self.assertEqual(len(wells), 1)
                self.assertTrue(self._touches(wells[0], b.vol_chip_rect))

    def test_a_finger_on_a_header_item_presses_it_in_until_the_lift(self):
        b = self.themed(variant="B")
        spot = (b.scenes_btn_rect.centerx, b.scenes_btn_rect.centery)
        b._handle_mixer_down(spot)
        self.assertTrue(b._pressed("header:scenes"))
        wells = [f for f in self._faces(b) if f[0] == "recessed" and f[2] is soft_skin.WELL_INSET]
        self.assertEqual(len(wells), 1)
        self.assertTrue(self._touches(wells[0], b.scenes_btn_rect))
        b._handle_browser_tap((b.status_rect.x + 2, b.height - 2))  # the lift
        self.assertFalse(b._pressed("header:scenes"))

    def test_flat_never_draws_a_header_face_through_the_skin(self):
        b = self.themed(ui_theme.THEME_MODE_STANDARD)
        self.assertEqual(self._faces(b), [])


class Relief(unittest.TestCase):
    def test_body_buttons_are_softer_than_they_were(self):
        self.assertLessEqual(soft_skin.BUTTON_RAISE.light_alpha, 60)
        self.assertLessEqual(soft_skin.BUTTON_RAISE.dark_alpha, 75)
        self.assertLessEqual(soft_skin.BUTTON_RAISE.dark_offset, (1, 2))

    def test_header_pills_are_about_half_a_button(self):
        h, b = soft_skin.HEADER_RAISE, soft_skin.BUTTON_RAISE
        self.assertLessEqual(h.dark_alpha, b.dark_alpha * 0.6)
        self.assertLessEqual(h.light_alpha, b.light_alpha * 0.6)
        self.assertLessEqual(max(h.dark_offset), max(b.dark_offset))


if __name__ == "__main__":
    unittest.main()
