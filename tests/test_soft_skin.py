"""The Soft base theme ("modern instrument"): its shape cache, its faders, and
that it changes only the drawing. Flat and Black keep the old drawing code."""

from __future__ import annotations

import json
import math
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests.fake_pygame import install_fake_pygame

install_fake_pygame()

from patch_browser import soft_skin, ui_theme  # noqa: E402
from patch_browser.geometry import Rect  # noqa: E402
from patch_browser import engine_slots as es  # noqa: E402
from tests.test_rack_add_remove import _AddRemove  # noqa: E402
from tests.test_rack_faders import _FadersCase  # noqa: E402


class _CountingSurfaces:
    """Counts every pygame.Surface the skin makes."""

    def __init__(self):
        self.made = 0
        self._real = sys.modules["pygame"].Surface

    def __call__(self, *args, **kwargs):
        self.made += 1
        return self._real(*args, **kwargs)


class ShapeCache(unittest.TestCase):
    def setUp(self):
        self.cache = soft_skin.SurfaceCache(max_bytes=200_000)
        patcher = mock.patch.object(soft_skin, "CACHE", self.cache)
        patcher.start()
        self.addCleanup(patcher.stop)
        tints = mock.patch.object(soft_skin, "TINTS", soft_skin.SurfaceCache())
        tints.start()
        self.addCleanup(tints.stop)
        self.target = sys.modules["pygame"].Surface((800, 480))

    def test_a_second_draw_of_the_same_card_makes_no_new_surface(self):
        self.cache.max_bytes = soft_skin.CACHE_MAX_BYTES
        counter = _CountingSurfaces()
        with mock.patch.object(soft_skin.pygame, "Surface", counter):
            def frame(dx):
                soft_skin.draw_card(self.target, Rect(10 + dx, 10, 250, 380))
                soft_skin.draw_raised(self.target, Rect(20 + dx, 400, 90, 30), fill=(38, 39, 43))
                soft_skin.draw_fader_cap(self.target, 60 + dx, 200, (127, 27, 228))
                soft_skin.draw_recessed(self.target, Rect(55 + dx, 100, 10, 168), fill=(22, 23, 26))
            frame(0)
            first = counter.made
            frame(0)
            frame(290)  # moved: the same shapes
        self.assertGreater(first, 0)
        self.assertEqual(counter.made, first)
        self.assertGreaterEqual(self.cache.hits, 4)

    def test_the_cache_stays_under_its_byte_ceiling(self):
        for w in range(60, 260, 10):
            soft_skin.draw_card(self.target, Rect(0, 0, w, 300))
            self.assertLessEqual(self.cache.bytes, self.cache.max_bytes)
        self.assertLess(len(self.cache), 20)  # the oldest shapes were dropped

    def test_the_app_ceiling_is_a_few_megabytes(self):
        self.assertLessEqual(soft_skin.CACHE_MAX_BYTES, 4 * soft_skin.MB)


def _keep_theme_globals(case):
    """apply_theme_preferences sets module globals; put them back after."""
    saved = (ui_theme.ACCENT, ui_theme.TEXT, ui_theme.MUTED, ui_theme.ACCENT_STYLE)

    def restore():
        ui_theme.ACCENT, ui_theme.TEXT, ui_theme.MUTED, ui_theme.ACCENT_STYLE = saved

    case.addCleanup(restore)


class BigFaceCornerKey(unittest.TestCase):
    """A big domed face is opaque with its corners keyed out. The key must be a
    colour the face never holds: a fixed magenta key erased half of every big
    accent button once the accent was (255, 0, 255)."""

    def test_the_key_is_far_from_every_fill_and_never_black(self):
        lift = max(style.dome for style in (soft_skin.CARD_RAISE, soft_skin.BUTTON_RAISE, soft_skin.CAP_RAISE))
        for fill in ((255, 0, 255), (250, 0, 250), (0, 0, 0), (255, 255, 255), (127, 128, 129), (128, 0, 0)):
            key = soft_skin._corner_key(fill)
            self.assertNotEqual(key, (0, 0, 0))  # black is the corner mask's own key
            # The face holds fill +- lift in each channel; the key's red is outside it.
            self.assertGreater(abs(key[0] - fill[0]), lift * 4, fill)


class MagentaAccent(_FadersCase):
    def test_a_magenta_accent_leaves_the_theme_sheets_done_face_whole(self):
        _keep_theme_globals(self)
        b = self.rack()
        b._apply_theme_preferences(
            ui_theme.ThemePreferences(ui_theme.THEME_MODE_SOFT, (255, 0, 255), ui_theme.ACCENT_STYLE), persist=False)
        self.assertEqual(b.theme.accent, (255, 0, 255))
        soft_skin.CACHE.clear()
        with mock.patch.object(soft_skin, "_dome_face", wraps=soft_skin._dome_face) as face:
            b._open_theme_modal()
            b._draw_theme_main_panel(Rect(100, 20, 600, 440))
        done = b._theme_done_rect
        self.assertGreater(done.w * done.h, soft_skin.WHOLE_MAX_AREA)  # the keyed path
        keyed = [c for c in face.call_args_list if c.args[:2] == (done.w, done.h) and c.args[3] == (255, 0, 255)]
        self.assertTrue(keyed, "Done was not drawn as a big magenta face")
        for c in keyed:
            key = c.args[5] if len(c.args) > 5 else c.kwargs.get("key")
            self.assertIsNotNone(key)
            self.assertGreater(abs(key[0] - 255), 48, key)  # matches no face pixel


class AccentChangeRedraws(unittest.TestCase):
    """R12: a new accent (or fill) is drawn in its own colour, never served
    the surfaces cached for the old one."""

    def setUp(self):
        for name in ("CACHE", "TINTS"):
            if hasattr(soft_skin, name):
                patcher = mock.patch.object(soft_skin, name, soft_skin.SurfaceCache())
                patcher.start()
                self.addCleanup(patcher.stop)
        self.pg = sys.modules["pygame"]

    def _frame(self, draw):
        """Colours drawn (anywhere) and surfaces blitted on the target by `draw`."""
        colours, blitted = set(), []
        target = self.pg.Surface((800, 480))
        target.blit = lambda surf, *a, **k: blitted.append(surf)

        def rec(_surface, colour, *_a, **_k):
            colours.add(tuple(colour)[:3])

        real_face = soft_skin._dome_face

        def face(w, h, radius, fill, *a, **k):  # its pixels are set_at, which the fake lacks
            colours.add(tuple(fill)[:3])
            return real_face(w, h, radius, fill, *a, **k)

        with mock.patch.object(self.pg.draw, "rect", side_effect=rec), \
                mock.patch.object(self.pg.draw, "line", side_effect=rec), \
                mock.patch.object(soft_skin, "_dome_face", side_effect=face):
            draw(target)
        return colours, blitted

    def _switch(self, draw, old, new):
        _c, old_blits = self._frame(lambda t: draw(t, old))
        colours, new_blits = self._frame(lambda t: draw(t, new))
        self.assertTrue(any(all(s is not o for o in old_blits) for s in new_blits),
                        "every surface blitted for the new colour was the old colour's")
        return colours

    def test_a_new_accent_draws_a_new_cap_bar(self):
        old, new = (127, 27, 228), (78, 205, 196)
        colours = self._switch(lambda t, a: soft_skin.draw_fader_cap(t, 60, 200, a), old, new)
        self.assertIn(ui_theme.accent_tones(new).bar, colours)

    def test_a_new_accent_draws_a_new_fill_gradient(self):
        old, new = (127, 27, 228), (78, 205, 196)
        track = Rect(100, 50, 10, 168)
        colours = self._switch(lambda t, a: soft_skin.draw_fader_fill(t, track, 60, a), old, new)
        top, bottom = soft_skin._fill_ends(new, soft_skin.FILL_BRIGHT_END)
        self.assertIn(top, colours)
        self.assertIn(bottom, colours)

    def test_a_new_fill_draws_a_new_raised_shape_small_and_big(self):
        for rect in (Rect(20, 400, 90, 30), Rect(100, 20, 230, 52)):
            with self.subTest(size=(rect.w, rect.h)):
                colours = self._switch(lambda t, f: soft_skin.draw_raised(t, rect, fill=f), (38, 39, 43), (255, 0, 255))
                self.assertIn((255, 0, 255), colours)


class OneLight(unittest.TestCase):
    """One light for every shape (Mitch 2026-12-06: from the top left at 45
    degrees, so the lit and shadowed sides split cleanly on the corners),
    whatever its aspect ratio or corner radius: the side mask's maths in
    shape pixels."""

    #: (w, h, corner radius): square, card, wide and tall buttons, a pill, a
    #: circle, a cap.
    SHAPES = ((60, 60, 14), (290, 420, 14), (240, 80, 14), (80, 240, 14), (90, 30, 15), (40, 40, 20), (40, 24, 11))

    def test_the_light_and_its_sides_are_pinned(self):
        self.assertEqual(soft_skin.LIGHT_FROM_DEG, 45.0)
        self.assertEqual((soft_skin.LIGHT_SIDE, soft_skin.SHADOW_SIDE), ("tl", "br"))
        lx, ly = soft_skin._light_dir()
        self.assertAlmostEqual(math.degrees(math.atan2(lx, ly)), 45.0)  # away from the light: down and right

    def test_a_straight_edge_is_wholly_lit_or_wholly_shadowed(self):
        """Mitch: the light ending in the middle of a straight line makes no
        sense. Along every straight run, from corner to corner and out through
        the blur, the side mask does not change."""
        for w, h, r in self.SHAPES:
            with self.subTest(shape=(w, h, r)):
                for out in (1, 6, 20):  # how far outside the edge
                    xs = [r + (w - 2 * r) * i / 10 for i in range(11)]
                    ys = [r + (h - 2 * r) * i / 10 for i in range(11)]
                    for edge, pts, want in (
                        ("top", [(x, -out) for x in xs], 1.0),
                        ("left", [(-out, y) for y in ys], 1.0),
                        ("bottom", [(x, h + out) for x in xs], 0.0),
                        ("right", [(w + out, y) for y in ys], 0.0),
                    ):
                        for x, y in pts:
                            self.assertAlmostEqual(soft_skin.side_alpha(x, y, w, h, "tl", r), want, places=6,
                                                   msg=f"{edge} edge at {(x, y)}")
                            self.assertAlmostEqual(soft_skin.side_alpha(x, y, w, h, "br", r), 1.0 - want, places=6)

    def test_the_hand_over_sits_on_the_corner_diagonal(self):
        """The hand-over (alpha 0.5) is on the 45 degree diagonal out of the
        top-right and bottom-left corners. It is soft (part-way values a little
        either side) but ends inside the corner: where the corner arc meets a
        straight edge the mask is already fully lit or shadowed."""
        for w, h, r in self.SHAPES:
            for cx, cy, sx, sy in ((w - r, r, 1, -1), (r, h - r, -1, 1)):  # the arc's centre, its outward diagonal
                for dist in (r + 2, r + 10):
                    def at(turn_deg):
                        a = math.atan2(sy, sx) + math.radians(turn_deg)
                        return soft_skin.side_alpha(cx + math.cos(a) * dist, cy + math.sin(a) * dist, w, h, "tl", r)
                    with self.subTest(shape=(w, h, r), corner=(sx, sy), dist=dist):
                        self.assertAlmostEqual(at(0), 0.5, places=6)
                        self.assertTrue(0.05 < at(10) < 0.95 and 0.05 < at(-10) < 0.95)  # soft, not a hard line
                        ends = sorted((at(45), at(-45)))
                        self.assertEqual(ends, [0.0, 1.0])  # at the arc's ends: one side each, fully

    def test_a_circle_turns_smoothly_all_the_way_round(self):
        w = h = 40
        prev = None
        for deg in range(0, 360, 5):
            a = math.radians(deg)
            v = soft_skin.side_alpha(20 + 25 * math.cos(a), 20 + 25 * math.sin(a), w, h, "tl", 20)
            if prev is not None:
                self.assertLess(abs(v - prev), 0.2)
            prev = v


class FaderFill(unittest.TestCase):
    def test_the_fill_runs_from_the_cap_to_the_foot(self):
        track = Rect(100, 50, 10, 168)
        heights = [soft_skin.fader_fill_rect(track, y)[3] for y in (220, 200, 150, 100, 50, 0)]
        self.assertEqual(heights[0], 0)  # cap at the foot: no fill
        self.assertEqual(heights, sorted(heights))  # higher cap, taller fill
        self.assertEqual(heights[-1], 168 - soft_skin.FILL_INSET * 2)  # clamped to the slot
        x, y, w, h = soft_skin.fader_fill_rect(track, 120)
        self.assertEqual((x, w, y + h), (102, 6, 50 + 168 - soft_skin.FILL_INSET))


class AccentTones(unittest.TestCase):
    def test_the_purple_preset_lands_near_the_reference_look(self):
        tones = ui_theme.accent_tones((127, 27, 228))
        for got, want in ((tones.fill_top, (0x8A, 0x3C, 0xF0)), (tones.fill_bottom, (0x4B, 0x18, 0x90)),
                          (tones.text, (0xB9, 0x8C, 0xFF)), (tones.lcd_text, (0xD9, 0xC4, 0xFF))):
            self.assertTrue(all(abs(a - b) <= 20 for a, b in zip(got, want)), (got, want))

    def test_slot_one_is_the_accent_and_each_later_slot_its_own_shade(self):
        for accent in (ui_theme.DEFAULT_ACCENT_RGB, (78, 205, 196)):
            for spread in ui_theme.SLOT_ACCENT_SPREADS:
                shades = [ui_theme.slot_accent(accent, i, spread) for i in range(3)]
                self.assertEqual(shades[0], accent)
                self.assertEqual(len(set(shades)), 3, (accent, spread))
                light = [ui_theme._rgb_to_oklch(c)[0] for c in shades]
                self.assertEqual(light, sorted(light))  # each later slot a step lighter
        self.assertEqual(ui_theme.slot_accent((1, 2, 3), 7), ui_theme.slot_accent((1, 2, 3), 2))

    def test_the_trio_centres_the_accent_with_one_hue_step_either_side(self):
        # Mitch 2026-12-06: lightness steps were too close to tell apart on the
        # panel; the default puts the accent in the middle, neighbours in hue.
        self.assertEqual(ui_theme.SLOT_ACCENT_SPREAD, "trio")
        for accent in (ui_theme.DEFAULT_ACCENT_RGB, (78, 205, 196), (255, 159, 67)):
            shades = [ui_theme.slot_accent(accent, i) for i in range(3)]
            self.assertEqual(shades[1], accent)
            self.assertEqual(len(set(shades)), 3, accent)
            l1, c1, h1 = ui_theme._rgb_to_oklch(accent)
            for i, side in ((0, -1), (2, 1)):
                l, c, h = ui_theme._rgb_to_oklch(shades[i])
                self.assertAlmostEqual(l, l1, delta=0.02)
                dh = ((h - h1 + 180) % 360) - 180
                self.assertAlmostEqual(dh, side * ui_theme.SLOT_ACCENT_TRIO_DEG, delta=3.0, msg=(accent, i))
        purple = [ui_theme.slot_accent((127, 27, 228), i) for i in range(3)]
        self.assertGreater(purple[0][2], purple[0][0])  # slot 1 leans blue
        self.assertGreater(purple[2][0], purple[1][0])  # slot 3 leans pink

    def test_an_accent_with_no_hue_still_gives_three_shades_apart(self):
        # White, greys and black have no hue to turn, so the trio steps lightness.
        for accent in ((255, 255, 255), (240, 240, 240), (128, 128, 128), (10, 10, 12), (0, 0, 0),
                       (200, 190, 180)):
            shades = [ui_theme.slot_accent(accent, i) for i in range(3)]
            self.assertEqual(shades[1], accent)
            light = [ui_theme._rgb_to_oklch(c)[0] for c in shades]
            gaps = [abs(light[i] - light[j]) for i, j in ((0, 1), (1, 2), (0, 2))]
            self.assertGreater(min(gaps), 0.1, (accent, shades))
            self.assertLess(light[0], light[2], accent)  # slot 1 is the darker outer slot

    def test_slot_shades_keep_their_colour_and_wide_spreads_further(self):
        accent = (127, 27, 228)  # the Purple preset, which these spreads were tuned on
        _l0, chroma0, _h0 = ui_theme._rgb_to_oklch(accent)
        for spread in ui_theme.SLOT_ACCENT_SPREADS:
            for i in (1, 2):
                # Not greyed out toward white: most of the chroma survives.
                self.assertGreater(ui_theme._rgb_to_oklch(ui_theme.slot_accent(accent, i, spread))[1], chroma0 * 0.5)
        gap = {sp: ui_theme._rgb_to_oklch(ui_theme.slot_accent(accent, 2, sp))[0] - _l0
               for sp in ("medium", "wide")}
        self.assertGreater(gap["wide"], gap["medium"])

    def test_oklch_round_trip(self):
        for rgb in ((127, 27, 228), (78, 205, 196), (10, 10, 12), (250, 250, 250)):
            self.assertEqual(ui_theme._oklch_to_rgb(*ui_theme._rgb_to_oklch(rgb)), rgb)


class BaseThemePrefs(unittest.TestCase):
    def _mode(self, data):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "ui.json"
            if data is not None:
                path.write_text(json.dumps(data))
            with mock.patch.object(ui_theme, "UI_STATE_FILE", path):
                return ui_theme.load_theme_preferences().theme_mode

    def test_a_fresh_prefs_file_is_soft(self):
        self.assertEqual(self._mode(None), ui_theme.THEME_MODE_SOFT)
        self.assertEqual(self._mode({}), ui_theme.THEME_MODE_SOFT)

    def test_a_stored_mode_is_kept_and_an_unknown_one_falls_back(self):
        self.assertEqual(self._mode({"theme_mode": "standard"}), ui_theme.THEME_MODE_STANDARD)
        self.assertEqual(self._mode({"theme_mode": "oled_black"}), ui_theme.THEME_MODE_OLED_BLACK)
        self.assertEqual(self._mode({"theme_mode": "soft"}), ui_theme.THEME_MODE_SOFT)
        self.assertEqual(self._mode({"theme_mode": "neon"}), ui_theme.THEME_MODE_SOFT)

    def test_only_soft_uses_the_soft_skin(self):
        self.assertTrue(ui_theme.theme_for_mode(ui_theme.THEME_MODE_SOFT).soft)
        self.assertFalse(ui_theme.theme_for_mode(ui_theme.THEME_MODE_STANDARD).soft)
        self.assertFalse(ui_theme.theme_for_mode(ui_theme.THEME_MODE_OLED_BLACK).soft)
        self.assertEqual(ui_theme.STANDARD_THEME.bg, (10, 10, 12))  # Flat is the old panel

    def test_minimal_on_soft_gives_white_text(self):
        saved = (ui_theme.ACCENT, ui_theme.TEXT, ui_theme.MUTED, ui_theme.ACCENT_STYLE)
        try:
            ui_theme.apply_theme_preferences(ui_theme.ThemePreferences(
                ui_theme.THEME_MODE_SOFT, ui_theme.DEFAULT_ACCENT_RGB, ui_theme.ACCENT_STYLE_MINIMAL))
            self.assertEqual(ui_theme.SOFT_THEME.text, ui_theme.INSTRUMENT.text)
            self.assertEqual(ui_theme.soft_tone("icon"), ui_theme.INSTRUMENT.icon)
            ui_theme.apply_theme_preferences(ui_theme.ThemePreferences(
                ui_theme.THEME_MODE_SOFT, (200, 100, 50), ui_theme.ACCENT_STYLE_MONOCHROME))
            self.assertEqual(ui_theme.SOFT_THEME.text, (200, 100, 50))  # Monochrome still tints text
            self.assertEqual(ui_theme.soft_tone("icon"), (200, 100, 50))
        finally:
            ui_theme.ACCENT, ui_theme.TEXT, ui_theme.MUTED, ui_theme.ACCENT_STYLE = saved


def _geometry(b):
    cards = {e: (c.rect, c.name_rect, c.controller_rect, c.patch_rect, c.expand_rect, c.menu_rect, c.fader_rect)
             for e, c in b.rack_cards.items()}
    channels = [(ch.engine, ch.channel_id, ch.column_rect, ch.track_rect) for ch in b.rack_channels]
    return cards, channels, b.status_rect, b.scenes_btn_rect, b.vol_chip_rect, b.cpu_meter_rect


class SoftOnTheRack(_FadersCase):
    def _themed(self, mode):
        b = self.rack()
        b.theme_mode = mode
        b.theme = ui_theme.theme_for_mode(mode)
        b._layout()
        return b

    def test_soft_changes_no_rect(self):
        flat = self._themed(ui_theme.THEME_MODE_STANDARD)
        flat._draw_browser()
        soft = self._themed(ui_theme.THEME_MODE_SOFT)
        soft._draw_browser()
        # Soft sets the cards one card gap under the header's items (the header
        # itself, the bar and the Scenes, Vol and CPU rects, is where Flat has it).
        f_cards, f_channels, *f_header = _geometry(flat)
        s_cards, s_channels, *s_header = _geometry(soft)
        self.assertEqual(f_header, s_header)
        for engine, f in f_cards.items():
            self.assertEqual((f[0].x, f[0].w, f[0].bottom), (s_cards[engine][0].x, s_cards[engine][0].w, s_cards[engine][0].bottom))
        self.assertEqual(len(f_channels), len(s_channels))

    def test_flat_never_draws_through_the_soft_skin(self):
        b = self._themed(ui_theme.THEME_MODE_STANDARD)
        with mock.patch.object(soft_skin, "_blit_pieces") as blits:
            b._draw_browser()
        blits.assert_not_called()

    def test_cards_are_neutral_and_each_slots_controls_wear_its_shade(self):
        b = self._themed(ui_theme.THEME_MODE_SOFT)
        with mock.patch.object(soft_skin, "draw_card", wraps=soft_skin.draw_card) as cards, \
                mock.patch.object(soft_skin, "draw_fader_cap", wraps=soft_skin.draw_fader_cap) as caps:
            b._draw_browser()
        fills = {c.kwargs.get("fill") for c in cards.call_args_list}
        self.assertEqual(fills, {ui_theme.INSTRUMENT.card})  # one neutral grey for every card
        self.assertTrue(all("tint" not in c.kwargs for c in cards.call_args_list))
        accent = b.theme.accent
        want = {e: ui_theme.slot_accent(accent, i) for i, e in enumerate(("surge", "sampler", "sampler_b"))}
        cap_args = [c.args[3] for c in caps.call_args_list]
        engines = [ch.engine for ch in b.rack_channels if b._mixer_channel_enabled(ch)]
        got = {}
        for ch in b.rack_channels:
            got.setdefault(ch.engine, set()).add(b._channel_accent(ch))
        for engine, shades in got.items():
            self.assertEqual(shades, {want[engine]}, engine)
        self.assertEqual(want["sampler"], accent)  # the middle slot is the accent itself
        self.assertTrue(set(want[e] for e in engines) <= set(cap_args))

    def _fader_colours(self, b, channel):
        """(fill accent, value-text colours) of one fader as drawn."""
        renders = []
        real = b.font_xs.render
        with mock.patch.object(soft_skin, "draw_fader_fill", return_value=(0, 0, 0, 0)) as fill, \
                mock.patch.object(b.font_xs, "render",
                                  side_effect=lambda t, aa, c: (renders.append(tuple(c)), real(t, aa, c))[1]):
            b._draw_vertical_fader(channel)
        return (fill.call_args.args[3] if fill.call_args else None), renders

    def test_each_faders_fill_and_value_wear_its_slots_shade_and_vol_the_base(self):
        b = self._themed(ui_theme.THEME_MODE_SOFT)
        accent = b.theme.accent
        checked = set()
        for ch in b.rack_channels:
            if not b._mixer_channel_enabled(ch):
                continue
            want = ui_theme.slot_accent(accent, SLOT_ORDER.index(ch.engine))
            fill, renders = self._fader_colours(b, ch)
            self.assertEqual(fill, want, (ch.engine, ch.channel_id))
            self.assertIn(ui_theme.accent_tones(want).lcd_text, renders, (ch.engine, ch.channel_id))
            if want != accent:
                checked.add(ch.engine)
        self.assertEqual(checked, {"surge", "sampler_b"})  # the outer slots differ from the base accent
        b.active_engine = "sampler_b"  # Vol keeps the base accent whichever slot is active
        fill, renders = self._fader_colours(b, b.vol_channel)
        self.assertEqual(fill, accent)
        self.assertIn(ui_theme.accent_tones(accent).lcd_text, renders)

    def test_a_slot_keeps_its_shade_with_another_slot_removed(self):
        b = self._themed(ui_theme.THEME_MODE_SOFT)
        accent = b.theme.accent
        with mock.patch.object(es, "_change_fonts", return_value=True):
            es.empty_slot(es.SLOT_A)
        b._refresh_engine_slots(force=True)
        b._layout()
        engines = {ch.engine for ch in b.rack_channels}
        self.assertNotIn("sampler", engines)
        self.assertIn("sampler_b", engines)
        for ch in b.rack_channels:
            if ch.engine == "sampler_b" and b._mixer_channel_enabled(ch):
                fill, _renders = self._fader_colours(b, ch)
                self.assertEqual(fill, ui_theme.slot_accent(accent, 2))

    def test_every_rack_fader_is_filled_capped_and_read_in_a_well_with_no_ticks(self):
        b = self._themed(ui_theme.THEME_MODE_SOFT)
        pg = sys.modules["pygame"]
        with mock.patch.object(soft_skin, "draw_fader_fill", return_value=(0, 0, 0, 0)) as fill, \
                mock.patch.object(soft_skin, "draw_fader_cap") as cap, \
                mock.patch.object(soft_skin, "draw_lcd") as lcd, \
                mock.patch.object(pg.draw, "line") as line:
            b._draw_browser()
        n = len(b.rack_channels)
        self.assertGreater(n, 0)
        self.assertGreaterEqual(fill.call_count, n - 1)  # a greyed fader has no fill
        self.assertEqual(cap.call_count, n)
        self.assertEqual(lcd.call_count, n)
        tracks = [ch.track_rect for ch in b.rack_channels]
        self.assertTrue(all(c.args[1] in tracks for c in fill.call_args_list))
        tick_x = {ch.track_rect.right + 3 for ch in b.rack_channels}
        ticks = [c for c in line.call_args_list if len(c.args) >= 3 and c.args[2][0] in tick_x]
        self.assertEqual(ticks, [])

    def test_flat_still_draws_its_ticks(self):  # the negative control for the test above
        b = self._themed(ui_theme.THEME_MODE_STANDARD)
        pg = sys.modules["pygame"]
        with mock.patch.object(pg.draw, "line") as line:
            b._draw_browser()
        tick_x = {ch.track_rect.right + 3 for ch in b.rack_channels}
        self.assertTrue(any(len(c.args) >= 3 and c.args[2][0] in tick_x for c in line.call_args_list))

    def test_a_higher_value_fills_the_fader_higher(self):
        b = self._themed(ui_theme.THEME_MODE_SOFT)
        channel = next(ch for ch in b.rack_channels if ch.channel_id == "patch_mod" and ch.engine == "sampler")
        tops = []
        for value in (10, 60, 120):
            with mock.patch.object(type(b), "_mixer_value", return_value=value), \
                    mock.patch.object(soft_skin, "draw_fader_fill", return_value=(0, 0, 0, 0)) as fill:
                b._draw_vertical_fader(channel)
            tops.append(fill.call_args.args[2])
        self.assertEqual(tops, sorted(tops, reverse=True))  # a smaller y is higher on screen

    def test_switching_base_theme_drops_the_shape_cache(self):
        b = self._themed(ui_theme.THEME_MODE_SOFT)
        b._draw_browser()
        self.assertGreater(len(soft_skin.CACHE), 0)
        b._apply_theme_preferences(
            ui_theme.ThemePreferences(ui_theme.THEME_MODE_STANDARD, ui_theme.ACCENT, ui_theme.ACCENT_STYLE),
            persist=False,
        )
        self.assertEqual(len(soft_skin.CACHE), 0)
        self.assertFalse(b.theme.soft)


SLOT_ORDER = ("surge", "sampler", "sampler_b")


class _Renders:
    """Records (text, colour) of every font render on a browser."""

    def __init__(self, case, b):
        self.calls = []
        for name in ("font_lg", "font_md", "font_sm", "font_xs"):
            font = getattr(b, name)
            real = font.render

            def render(text, aa, colour, _real=real):
                self.calls.append((text, tuple(colour)))
                return _real(text, aa, colour)

            patcher = mock.patch.object(font, "render", side_effect=render)
            patcher.start()
            case.addCleanup(patcher.stop)

    def colours_of(self, prefix):
        return {c for text, c in self.calls if text and prefix.startswith(text.rstrip("…")[:4])}


class AccentDragKeepsTheShadows(_FadersCase):
    """Dragging the accent sliders gives a new accent every frame. The shadows
    (the slow, blurred part) must not rebuild or be evicted: only the cheap
    tinted pieces are built, in their own bounded cache."""

    def test_forty_accents_build_no_shadow_and_bound_the_tints(self):
        _keep_theme_globals(self)
        b = self.rack()
        b._apply_theme_preferences(
            ui_theme.ThemePreferences(ui_theme.THEME_MODE_SOFT, ui_theme.DEFAULT_ACCENT_RGB, ui_theme.ACCENT_STYLE),
            persist=False)
        b._layout()
        soft_skin.clear_caches()
        b._open_theme_modal()

        def frame():
            b._draw_browser()  # the Rack under the sheet redraws in the new accent
            b._draw_theme_main_panel(Rect(100, 20, 600, 440))  # Done: a big accent face
            b._open_theme_color_palette()
            b._open_theme_color_picker()
            b._draw_theme_modal()  # the picker, where the drag happens
            b._close_theme_color_picker()
            b._close_theme_color_palette()

        frame()
        builds, size, entries = soft_skin.CACHE.builds, soft_skin.CACHE.bytes, len(soft_skin.CACHE)
        tint_builds = soft_skin.TINTS.builds
        for i in range(40):
            b._set_theme_accent_rgb((127, (27 + i * 5) % 256, 228))
            frame()
        self.assertEqual(soft_skin.CACHE.builds, builds, "a new accent rebuilt a shadow")
        self.assertEqual((soft_skin.CACHE.bytes, len(soft_skin.CACHE)), (size, entries))
        self.assertGreater(soft_skin.TINTS.builds, tint_builds)  # the accent's pieces did change
        self.assertLessEqual(soft_skin.TINTS.bytes, soft_skin.TINT_CACHE_MAX_BYTES)


class SettingsClose(_FadersCase):
    """The System panel's close button shows its X in Soft (a raised face
    with nothing on it read as a blank square). Flat's drawing is the golden's."""

    def test_soft_draws_an_x_on_the_settings_close_button(self):
        b = self.rack()
        b.theme_mode = ui_theme.THEME_MODE_SOFT
        b.theme = ui_theme.theme_for_mode(b.theme_mode)
        b._layout()
        b._open_settings_panel()
        pg = sys.modules["pygame"]
        with mock.patch.object(pg.draw, "line") as line:
            b._draw_settings()
        close = b._panel_local_to_screen(b._close_settings_btn)

        def inside(p):
            return close.x <= p[0] <= close.right and close.y <= p[1] <= close.bottom

        strokes = [c for c in line.call_args_list if len(c.args) >= 4 and inside(c.args[2]) and inside(c.args[3])]
        self.assertEqual(len(strokes), 2, "the close button's X")
        (a0, a1), (b0, b1) = [(c.args[2], c.args[3]) for c in strokes]
        self.assertNotEqual((a1[1] - a0[1]) * (a1[0] - a0[0]) > 0, (b1[1] - b0[1]) * (b1[0] - b0[0]) > 0)  # crossed


class SoftPatchScreen(_AddRemove):
    """R7/R9: the Soft Patch screen draws (it never ran in a test before the
    fake Rect had `centerx`), with the open slot's tab title in that slot's
    shade. Since 2026-12-08 (Mitch) the controls sit on the page: no card."""

    def test_each_slots_patch_screen_draws_with_no_control_card_and_its_shade(self):
        b = self.rack(3)
        b.theme_mode = ui_theme.THEME_MODE_SOFT
        b.theme = ui_theme.theme_for_mode(b.theme_mode)
        b._layout()
        accent = b.theme.accent
        for index, engine in enumerate(SLOT_ORDER):
            with self.subTest(engine=engine):
                b._open_patch_screen(engine)
                renders = _Renders(self, b)
                with mock.patch.object(soft_skin, "draw_card", wraps=soft_skin.draw_card) as card:
                    b._draw_browser()
                cards = [c for c in card.call_args_list if c.args[1] in (b.control_card_rect, b.main_rect)]
                self.assertEqual(cards, [], "no control card on the Patch screen")
                title = next(s.title for s in b._engine_tab_slots if s.engine == engine)
                shade = ui_theme.accent_tones(ui_theme.slot_accent(accent, index)).text
                self.assertIn(shade, renders.colours_of(title), (engine, title))



class SoftMinimalPatchScreen(_AddRemove):
    """Mitch 2026-12-08: a label is not a control (no well), a toggle is its
    switch (no face; the relief is the track and knob, lit at 45 degrees), an
    icon button or drop-down is bare at rest, and the list's scroll strip is a
    quiet recessed slot."""

    def soft_patch(self):
        b = self.rack(3)
        b.theme_mode = ui_theme.THEME_MODE_SOFT
        b.theme = ui_theme.theme_for_mode(b.theme_mode)
        b._layout()
        b._open_patch_screen("surge")
        return b

    def test_the_folder_name_has_no_well(self):
        b = self.soft_patch()
        self.assertIsNotNone(b.nav_folder_title_rect)
        with mock.patch.object(soft_skin, "draw_recessed", wraps=soft_skin.draw_recessed) as well:
            b._draw_browser()
        self.assertNotIn(b.nav_folder_title_rect, [c.args[1] for c in well.call_args_list])

    def test_a_toggle_has_no_face_and_a_recessed_track(self):
        b = self.soft_patch()
        rect = b.normalize_btn
        faces = []
        real = b._draw_button_face
        with mock.patch.object(b, "_draw_button_face", side_effect=lambda r, *a, **k: (faces.append(r), real(r, *a, **k))), \
                mock.patch.object(soft_skin, "draw_recessed", wraps=soft_skin.draw_recessed) as well:
            b._draw_normalize_toggle(rect, True, has_gain=True)
        self.assertEqual(faces, [], "no face round a toggle")
        toggle = b._toggle_switch_rect(rect, compact=rect.w < 180)
        self.assertIn(toggle, [c.args[1] for c in well.call_args_list])

    def test_an_icon_button_and_a_drop_down_have_no_face_at_rest(self):
        b = self.soft_patch()
        faces = []
        with mock.patch.object(b, "_draw_button_face", side_effect=lambda r, *a, **k: faces.append(r)), \
                mock.patch.object(soft_skin, "draw_raised") as raised:
            b._draw_heart_icon(b.favorites_btn, True)
            b._draw_soft_chip(b.patch_controller_rect, False)
        self.assertEqual(faces, [], "the heart is its icon")
        self.assertEqual(raised.call_args_list, [], "the routing chip is bare at rest")

    def test_the_toggle_shadows_are_mirrored_at_45_degrees(self):
        knob, track = soft_skin.TOGGLE_KNOB_RAISE, soft_skin.TOGGLE_TRACK_INSET
        self.assertEqual(knob.light_offset, tuple(-v for v in knob.dark_offset))
        self.assertEqual(knob.dark_offset[0], knob.dark_offset[1])
        self.assertEqual(track.light_offset, tuple(-v for v in track.dark_offset))
        self.assertEqual(track.dark_offset[0], track.dark_offset[1])

    def test_the_scroll_strip_is_a_recessed_slot_with_a_neutral_thumb(self):
        from patch_browser.geometry import Rect

        b = self.soft_patch()
        rect = b.jump_strip_rect = Rect(200, 120, 30, 300)
        with mock.patch.object(b, "_jump_strip_sections", return_value=[]), \
                mock.patch.object(b.nav_list, "max_scroll_pixels", return_value=400), \
                mock.patch.object(b, "_jump_strip_thumb_h", return_value=80), \
                mock.patch.object(soft_skin, "draw_recessed") as well, \
                mock.patch.object(soft_skin, "draw_raised") as thumb:
            b._draw_jump_strip()
        self.assertEqual(len(thumb.call_args_list), 1, "one raised thumb")
        self.assertTrue(any(c.args[1].h > rect.h // 2 for c in well.call_args_list), "a slot down the strip")
        self.assertNotEqual(thumb.call_args.kwargs["fill"], b.theme.accent, "accent only while held")


class SoftMinimalOtherScreens(_AddRemove):
    """The same standard on the other screens (Mitch 2026-12-08, "did we apply
    the UI minimalism to other screens as well?"): rows sit on their panel with
    no card each, icon and check buttons are bare at rest, and every toggle is
    the shared recessed track and raised knob."""

    def soft(self):
        b = self.rack(3)
        b.theme_mode = ui_theme.THEME_MODE_SOFT
        b.theme = ui_theme.theme_for_mode(b.theme_mode)
        b._layout()
        return b

    def rects_drawn(self, draw):
        import pygame

        with mock.patch.object(pygame.draw, "rect", wraps=pygame.draw.rect) as rect:
            draw()
        return [self.box(c.args[1]) for c in rect.call_args_list]

    @staticmethod
    def box(r):
        return (r.x, r.y, r.w, r.h) if hasattr(r, "x") else tuple(r)

    def test_midi_routing_rows_have_no_card_and_soft_switches(self):
        b = self.soft()
        b._open_midi_routing_modal()
        rows = []
        real = b._draw_midi_routing_row
        with mock.patch.object(b, "_draw_midi_routing_row",
                               side_effect=lambda r, row: (rows.append(r), real(r, row))), \
                mock.patch.object(soft_skin, "draw_toggle", wraps=soft_skin.draw_toggle) as toggle:
            drawn = self.rects_drawn(b._draw_midi_routing_modal)
        self.assertTrue(rows, "the modal drew controller rows")
        for row in rows:
            self.assertNotIn(self.box(row), drawn, "no card behind a row")
        self.assertEqual(len(toggle.call_args_list), len(rows), "each Layer switch is the shared toggle")

    def test_effects_rows_have_no_card_and_the_check_is_bare(self):
        b = self.soft()
        b._open_fx_effect_modal("surge")
        panel, options, done = b._fx_effect_modal_layout()
        with mock.patch.object(b, "_draw_button") as button:
            drawn = self.rects_drawn(b._draw_fx_effect_modal)
        self.assertEqual(button.call_args_list, [], "the check is its icon at rest")
        for rect, _effect in options:
            self.assertNotIn(self.box(rect), drawn, "no face behind a row's checkbox and name")

    def test_icon_and_scenes_check_buttons_are_bare_at_rest(self):
        from patch_browser.geometry import Rect

        b = self.soft()
        with mock.patch.object(b, "_draw_button_face") as face, \
                mock.patch.object(b, "_draw_soft_button_face") as soft_face:
            b._draw_icon_button(Rect(10, 10, 44, 44), "×", muted=True)
            b._open_scenes_screen()
            b._draw_scenes_screen()
        self.assertEqual(face.call_args_list, [], "the close icon is bare")
        self.assertEqual(soft_face.call_args_list, [], "the Scenes check is bare")

class BaseThemeRow(_FadersCase):
    def test_the_row_offers_soft_flat_and_black_and_a_tap_picks_one(self):
        from patch_browser.touch_browser_draw import THEME_BASE_OPTIONS

        self.assertEqual([label for _, label in THEME_BASE_OPTIONS], ["Soft", "Flat", "Black"])
        b = self.rack()
        saved = []
        with mock.patch("patch_browser.touch_browser_prefs.save_theme_preferences",
                        side_effect=lambda **kw: saved.append(kw["theme_mode"])):
            for index, (mode, _label) in enumerate(THEME_BASE_OPTIONS):
                b._open_theme_modal()
                b._draw_theme_main_panel(Rect(100, 20, 600, 440))
                self.assertEqual(len(b._theme_base_option_rects), 3)
                rect = b._theme_base_option_rects[index]
                hit = b._theme_modal_hit_at((rect.x + rect.w // 2, rect.y + rect.h // 2))
                self.assertEqual(hit, f"base:{index}")
                b._apply_theme_modal_hit(hit)
                self.assertEqual(b._theme_draft().theme_mode, mode)
                b._commit_theme_modal()
                self.assertEqual(saved[-1], mode)
                self.assertEqual(b.theme.soft, mode == ui_theme.THEME_MODE_SOFT)
        self.assertEqual(saved[-1], ui_theme.THEME_MODE_OLED_BLACK)


class ThemeSheetCancel(_FadersCase):
    """R4: a tap on the Theme sheet previews but saves nothing; Cancel puts
    the saved theme back and saves nothing; only Done saves."""

    def test_taps_save_nothing_and_cancel_restores_the_saved_theme(self):
        _keep_theme_globals(self)
        b = self.rack()
        saved = []
        with mock.patch("patch_browser.touch_browser_prefs.save_theme_preferences",
                        side_effect=lambda **kw: saved.append(kw)):
            b._open_theme_modal()
            before = b._theme_saved_prefs
            self.assertEqual(before.theme_mode, ui_theme.THEME_MODE_SOFT)
            b._apply_theme_preferences(before, persist=False)
            b._draw_theme_main_panel(Rect(100, 20, 600, 440))
            b._apply_theme_modal_hit("base:1")  # Flat
            b._apply_theme_modal_hit("preset:2")
            self.assertFalse(b.theme.soft)  # the tap previews live
            self.assertNotEqual(ui_theme.ACCENT, before.accent_rgb)
            self.assertEqual(saved, [], "a tap saved the theme")
            b._apply_theme_modal_hit("cancel")
        self.assertEqual(saved, [], "Cancel saved the theme")
        self.assertTrue(b.theme.soft)
        self.assertEqual(b.theme_mode, before.theme_mode)
        self.assertEqual(ui_theme.ACCENT, before.accent_rgb)
        self.assertIsNone(b._theme_draft_prefs)


if __name__ == "__main__":
    unittest.main()
