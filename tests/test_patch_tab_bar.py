"""The Patch screen's tab bar with the Rack on: each tab is the patch name on
one line and nothing else, and "‹ Rack" is one compact line. Release 1's tabs
(Rack off) keep their controller line."""

from __future__ import annotations

import dataclasses
import os
import unittest
from unittest import mock

from tests.fake_pygame import install_fake_pygame

install_fake_pygame()

from patch_browser import rack_home  # noqa: E402
from tests.test_rack_add_remove import _AddRemove  # noqa: E402

NAMES = {"surge": "Acid Reese", "sampler": "Fingered Bass", "sampler_b": "Jazz Kit"}


class _Tabs(_AddRemove):
    def patch_screen(self, names=None, looper=True):
        b = self.rack(3)
        b.switches["looper"].off = not looper
        names = names or NAMES
        real = b._tab_slots

        def tabs():
            return [dataclasses.replace(s, title=names[s.engine]) for s in real()]

        patcher = mock.patch.object(b, "_tab_slots", side_effect=tabs)
        patcher.start()
        self.addCleanup(patcher.stop)
        b._open_patch_screen("sampler")
        return b

    def renders(self, b, draw):
        """Every (text, font name) the draw asks for."""
        seen = []
        patchers = []
        for name in ("font_xs", "font_sm", "font_md", "font_lg"):
            font = getattr(b, name)
            real = font.render

            def render(text, *a, _n=name, _r=real, **k):
                seen.append((text, _n))
                return _r(text, *a, **k)

            patchers.append(mock.patch.object(font, "render", side_effect=render))
        for p in patchers:
            p.start()
        try:
            draw()
        finally:
            for p in patchers:
                p.stop()
        return seen


class TabsShowOnlyTheName(_Tabs):
    def test_all_three_names_render_whole_on_one_line_each(self):
        b = self.patch_screen(looper=False)
        seen = [t for t, _f in self.renders(b, b._draw_engine_slots)]
        self.assertEqual(sorted(seen), sorted(NAMES.values()), "the names and nothing else: no label, no controller line")

    def test_with_the_looper_tab_up_each_tab_is_still_only_its_name_whole_or_cut_at_the_end(self):
        b = self.patch_screen(looper=True)
        seen = [t for t, _f in self.renders(b, b._draw_engine_slots)]
        self.assertEqual(len(seen), 3, "one line per tab, nothing else")
        for text, name in zip(seen, NAMES.values()):
            with self.subTest(name=name):
                self.assertTrue(text == name or (text.endswith("\u2026") and name.startswith(text[:-1])), text)
        for engine, rect in b.engine_slot_rects.items():
            self.assertLessEqual(b.font_md.size(seen[list(NAMES).index(engine)])[0], rect.w - 2 * 8)

    def test_each_tab_is_40_px_tall_and_a_whole_name_fits_its_width(self):
        b = self.patch_screen(looper=False)
        for engine, rect in b.engine_slot_rects.items():
            with self.subTest(engine=engine):
                self.assertGreaterEqual(rect.h, rack_home.MIN_TARGET)
                self.assertLessEqual(b.font_md.size(NAMES[engine])[0], rect.w - 2 * 8)

    def test_a_name_too_long_is_cut_at_the_end_with_an_ellipsis_and_short_names_stay_whole(self):
        names = dict(NAMES, sampler="Extraordinarily Long Patch Name Of Doom")
        b = self.patch_screen(names, looper=False)
        seen = [t for t, _f in self.renders(b, b._draw_engine_slots)]
        cut = [t for t in seen if t not in names.values()]
        self.assertEqual(len(cut), 1)
        self.assertTrue(cut[0].endswith("…"))
        self.assertTrue(names["sampler"].startswith(cut[0][:-1]))
        self.assertIn("Acid Reese", seen, "the widest gives way first")
        self.assertIn("Jazz Kit", seen)
        rect = b.engine_slot_rects["sampler"]
        self.assertLessEqual(b.font_md.size(cut[0])[0], rect.w - 2 * 8)

    def test_release_1_tabs_keep_their_second_line(self):
        with mock.patch.dict(os.environ, {rack_home.RACK_HOME_ENV: "0"}):
            b = self.sampler_browser()
            b._set_active_engine("sampler")
            seen = self.renders(b, b._draw_engine_slots)
            self.assertTrue([t for t, f in seen if f == "font_xs"], "release 1 keeps the small line")


class RackBackButton(_Tabs):
    def test_it_is_one_line_and_a_40_px_target_that_fits_its_text(self):
        b = self.patch_screen()
        btn = b.rack_back_btn
        self.assertGreaterEqual((btn.w, btn.h), (40, 40))
        seen = self.renders(b, b._draw_status_bar)
        back = [t for t, _f in seen if "Rack" in t]
        self.assertEqual(back, ["‹ Rack"], "one render, one line")
        self.assertLessEqual(b.font_sm.size("‹ Rack")[0], btn.w - 8)

    def test_its_width_follows_the_text_so_a_wider_font_never_wraps_it(self):
        b = self.patch_screen()
        with mock.patch.object(b.font_sm, "size", side_effect=lambda t: (len(t) * 11, 21)):
            b._layout()
            wide = b.rack_back_btn.w
        self.assertGreaterEqual(wide, len("\u2039 Rack") * 11 + 8)
        self.assertLess(b.status_title_x, 16 + 4 + wide + 20, "the tabs start right after it")

    def test_it_still_goes_back_to_the_rack(self):
        b = self.patch_screen()
        b._handle_browser_tap((b.rack_back_btn.centerx, b.rack_back_btn.centery))
        self.assertEqual(b.home_view, "rack")


if __name__ == "__main__":
    unittest.main()


class NoAudioBadgeOnThePatchScreen(_Tabs):
    """Mitch, 2026-12-06: the Patch screen's top bar drops the audio badge
    ("Analog") so the slot tabs get its width; the Rack keeps it."""

    def test_the_patch_screen_has_no_badge_and_the_tabs_get_the_room(self):
        b = self.patch_screen(looper=True)
        self.assertEqual(b.audio_profile_badge_rect.w, 0)
        with mock.patch.object(b, "_draw_audio_profile_badge") as badge:
            b._draw_status_bar_widgets()
        badge.assert_not_called()

    def test_the_rack_keeps_the_badge(self):
        b = self.rack(3)
        self.assertGreater(b.audio_profile_badge_rect.w, 0)

    def test_the_tabs_are_wider_than_with_the_badge(self):
        b = self.patch_screen(looper=True)
        without = sum(r.w for r in b.engine_slot_rects.values())
        with mock.patch.object(type(b), "_audio_badge_shown", lambda self: True, create=True):
            b._layout()
            with_badge = sum(r.w for r in b.engine_slot_rects.values())
        self.assertGreater(without, with_badge)
