"""The Soft theme's header: every item one height on one centre line, a
deliberate gap to the cards, CPU and the overflow glyph without a face, and
the two treatments (quiet pills, display strip). Flat keeps its header."""

from __future__ import annotations

import os
import unittest
from unittest import mock

from tests.fake_pygame import install_fake_pygame

install_fake_pygame()

from patch_browser import soft_skin, ui_theme  # noqa: E402
from patch_browser import touch_browser_layout as layout  # noqa: E402
from patch_browser import rack_home  # noqa: E402
from patch_browser import rack_scenes as rs  # noqa: E402
from patch_browser.rack_home import RACK_GAP  # noqa: E402
from patch_browser.touch_browser_engine_slots import SLOT_PAD_X  # noqa: E402
from patch_browser.touch_browser_rack_scenes import CARET_W, DOT_R  # noqa: E402
from patch_browser.touch_ui_constants import STATUS_BAR_ITEM_GAP  # noqa: E402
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


class ScenesButton(_HeaderCase):
    """The Rack's Scenes button with a scene loaded: it sizes to its content up
    to what the Looper tab leaves, and the caret (and the dot) are never cut."""

    LONG = "Bass Ocarina + jRhodes Suitcase + Strings Pad"
    MID = "Bass Ocarina + jRhodes Suitcase"

    def loaded(self, name, *, modified=False, mode=ui_theme.THEME_MODE_SOFT):
        b = self.themed(mode, "B")
        b._refresh_scene_modified = lambda: None  # the dot is set by hand below
        b.switches["looper"].off = False  # the Looper tab is the neighbour that gives way
        b.scene_store.put(rs.RackScene("s1", name, b._capture_scene_state(), used=1))
        b.scene_store.current = "s1"
        b.scene_modified = modified
        b._layout()
        return b

    def drawn(self, b):
        """(caret x or None, circle centre x or None) from one draw of the button."""
        carets, circles = [], []
        with mock.patch.object(b, "_draw_caret", side_effect=lambda x, cy, colour: carets.append(x)), \
                mock.patch.object(__import__("pygame").draw, "circle",
                                  side_effect=lambda surf, colour, centre, r, *a: circles.append(centre[0])):
            b._draw_scenes_button()
        return (carets[0] if carets else None), (circles[0] if circles else None)

    def test_a_short_scene_name_keeps_the_old_width(self):
        b = self.loaded("Gig Opener")
        self.assertEqual(b.scenes_btn_rect.w, rack_home.SCENES_W)

    def test_the_button_grows_to_fit_a_longer_name_and_the_looper_tab_keeps_its_minimum(self):
        b = self.loaded(self.MID, modified=True)
        self.assertGreater(b.scenes_btn_rect.w, rack_home.SCENES_W)
        self.assertGreaterEqual(b.looper_hud_rect.w, layout.LOOPER_TAB_MIN_W)
        self.assertLessEqual(b.scenes_btn_rect.right + STATUS_BAR_ITEM_GAP, b.looper_hud_rect.x)

    def test_a_name_too_long_to_fit_takes_what_the_looper_tab_leaves_and_no_more(self):
        b = self.loaded(self.LONG * 3, modified=True)
        self.assertEqual(b.looper_hud_rect.w, layout.LOOPER_TAB_MIN_W)
        self.assertEqual(b.scenes_btn_rect.right + STATUS_BAR_ITEM_GAP, b.looper_hud_rect.x)

    def test_the_caret_is_drawn_with_a_name_and_stays_inside_the_button_however_long_the_name(self):
        for mode in (ui_theme.THEME_MODE_SOFT, ui_theme.THEME_MODE_STANDARD):
            for name in ("Gig Opener", self.LONG, self.LONG * 3):
                with self.subTest(mode=mode, name=len(name)):
                    b = self.loaded(name, mode=mode)
                    caret, dot = self.drawn(b)
                    self.assertIsNotNone(caret, "a name with no caret does not read as a button")
                    self.assertEqual(dot, None)
                    self.assertLessEqual(caret + CARET_W, b.scenes_btn_rect.right - SLOT_PAD_X)

    def test_the_dot_comes_before_the_caret_and_neither_is_cut(self):
        for name in ("Gig Opener", self.LONG * 3):
            with self.subTest(name=len(name)):
                b = self.loaded(name, modified=True)
                caret, dot = self.drawn(b)
                self.assertIsNotNone(caret)
                self.assertIsNotNone(dot)
                self.assertLess(dot + DOT_R, caret)
                self.assertLessEqual(caret + CARET_W, b.scenes_btn_rect.right - SLOT_PAD_X)

    def test_the_label_scenes_still_has_its_caret(self):
        b = self.themed(variant="B")
        caret, _dot = self.drawn(b)
        self.assertIsNotNone(caret)

    def test_loading_a_longer_scene_widens_the_button_on_the_next_frame(self):
        b = self.loaded("Gig Opener")
        before = b.scenes_btn_rect.w
        b.scene_store.put(rs.RackScene("s1", self.MID, b._capture_scene_state(), used=2))
        b._draw_status_bar()
        self.assertGreater(b.scenes_btn_rect.w, before)


class SlotTabDividers(_HeaderCase):
    """On the Patch screen the Soft strip's thin dividers separate adjacent slot
    tabs, and they are as tall as the tabs' two lines of text, not a stub."""

    def lines(self, b):
        draw = __import__("pygame").draw
        draw.line.reset_mock()
        b._draw_status_bar()
        return [call.args for call in draw.line.call_args_list]

    def test_each_gap_between_slot_tabs_has_a_divider_as_tall_as_the_tab_less_its_inset(self):
        with mock.patch.dict(os.environ, {rack_home.RACK_HOME_ENV: "0"}):
            b = self.themed(variant="B")
            b.home_view = rack_home.VIEW_PATCH
            b._layout()
            tabs = sorted(b.engine_slot_rects.values(), key=lambda r: r.x)
            self.assertGreaterEqual(len(tabs), 3)
            lines = self.lines(b)
        for left, right in zip(tabs, tabs[1:]):
            gap = [a for a in lines if left.right <= a[2][0] < right.x and a[2][0] == a[3][0]]
            with self.subTest(left=left.x):
                self.assertTrue(gap, "no divider between these tabs")
                span = max(a[3][1] - a[2][1] for a in gap)
                self.assertGreaterEqual(span, left.h - 4 * 2 - 1)

    def test_flat_draws_no_strip_dividers_between_tabs(self):
        with mock.patch.dict(os.environ, {rack_home.RACK_HOME_ENV: "0"}):
            b = self.themed(ui_theme.THEME_MODE_STANDARD, "B")
            b.home_view = rack_home.VIEW_PATCH
            b._layout()
            tabs = sorted(b.engine_slot_rects.values(), key=lambda r: r.x)
            gaps = [a for a in self.lines(b) if any(l.right <= a[2][0] < r.x for l, r in zip(tabs, tabs[1:]))]
        self.assertEqual(gaps, [])


class Relief(unittest.TestCase):
    def test_body_buttons_are_softer_than_they_were(self):
        # Mitch 2026-12-08: softer again (was 60 / 75, offset (1, 2)).
        self.assertLessEqual(soft_skin.BUTTON_RAISE.light_alpha, 40)
        self.assertLessEqual(soft_skin.BUTTON_RAISE.dark_alpha, 50)
        self.assertLessEqual(soft_skin.BUTTON_RAISE.dark_offset, (1, 1))

    def test_header_pills_are_about_half_a_button(self):
        h, b = soft_skin.HEADER_RAISE, soft_skin.BUTTON_RAISE
        self.assertLessEqual(h.dark_alpha, b.dark_alpha * 0.6)
        self.assertLessEqual(h.light_alpha, b.light_alpha * 0.6)
        self.assertLessEqual(max(h.dark_offset), max(b.dark_offset))


if __name__ == "__main__":
    unittest.main()
