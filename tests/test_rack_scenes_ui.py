"""Release 3 step 5: the Rack bar's Scenes button and the Scenes screen."""

from __future__ import annotations

import os
from unittest import mock

from tests.fake_pygame import install_fake_pygame

install_fake_pygame()

from patch_browser import engine_slots as es  # noqa: E402
from patch_browser import font_memory as fm  # noqa: E402
from patch_browser import rack_home  # noqa: E402
from patch_browser import rack_scenes as rs  # noqa: E402
from patch_browser import touch_browser_rack_scenes as trs  # noqa: E402
from patch_browser.touch_ui_enums import Screen  # noqa: E402
from tests.test_rack_home import center  # noqa: E402
from tests.test_rack_scenes_apply import SceneCase  # noqa: E402


class _UiCase(SceneCase):
    def tap(self, b, pos, path="pygame", end=None):
        self.press(b, pos, path=path, end=end)

    def press(self, b, pos, path="pygame", end=None, hold=None):
        import pygame

        if path == "pygame":
            b._handle_event(pygame.event.Event(pygame.MOUSEBUTTONDOWN, {"pos": pos, "button": 1}))
            if hold:
                hold()
            if end is not None:
                b._handle_event(pygame.event.Event(pygame.MOUSEMOTION, {"pos": end, "rel": (0, 0), "buttons": (1, 0, 0)}))
            b._handle_event(pygame.event.Event(pygame.MOUSEBUTTONUP, {"pos": end or pos, "button": 1}))
            return
        b._evdev_touch_queue.put(("down", pos))
        b._drain_evdev_touch_queue()
        if hold:
            hold()
        if end is not None:
            b._evdev_touch_queue.put(("motion", end))
            b._drain_evdev_touch_queue()
        b._evdev_touch_queue.put(("up", end or pos))
        b._drain_evdev_touch_queue()

    def opened(self, slots=3):
        b = self.browser(slots)
        b._handle_browser_tap(center(b.scenes_btn_rect))
        self.assertEqual(b.screen_state, Screen.SCENES)
        return b

    def tile(self, b, index):
        return center(rack_home.scene_tile_rect(index, b._scenes_viewport(), b._scenes_scroll.scroll_pixels))

    def add(self, b, scene):
        b.scene_store.put(scene)
        return scene


class Button(_UiCase):
    def test_the_button_says_scenes_with_a_caret_until_a_scene_is_loaded(self):
        b = self.browser()
        self.assertIsNone(b._scenes_button_text())
        seen = []
        real = b.font_md.render
        with mock.patch.object(b.font_md, "render", side_effect=lambda t, *a, **k: seen.append(t) or real(t, *a, **k)):
            b._draw_scenes_button()
        self.assertIn("Scenes", seen)
        scene = self.add(b, self.scene())
        b.scene_store.current = scene.id
        self.assertEqual(b._scenes_button_text(), "One")

    def test_a_long_name_is_ellipsized_within_the_rect(self):
        b = self.browser()
        long = "Bass Ocarina + Jazz Kit + Grand Piano with a very long tail indeed"
        scene = self.add(b, rs.RackScene("s9", long, self.scene().state))
        b.scene_store.current = scene.id
        for modified in (False, True):
            b.scene_modified = modified
            seen = []
            real = b.font_md.render
            with mock.patch.object(b.font_md, "render", side_effect=lambda t, *a, **k: seen.append(t) or real(t, *a, **k)):
                b._draw_scenes_button()
            with self.subTest(modified=modified):
                self.assertNotIn(long, seen)
                drawn = seen[-1]
                self.assertTrue(drawn.endswith("…") or drawn.endswith("..."), drawn)
                self.assertLessEqual(b.font_md.size(drawn)[0], b.scenes_btn_rect.w - 16)

    def test_with_the_rack_off_there_is_no_button(self):
        with mock.patch.dict(os.environ, {rack_home.RACK_HOME_ENV: "0"}):
            self.publish(sampler=False)
            b = self._make_browser(fx_enabled=False)
            b._layout()
        self.assertEqual(b.scenes_btn_rect.w, 0)
        self.assertEqual(b.scene_store.scenes, [], "no store is read")


class List(_UiCase):
    def test_the_first_tile_saves_and_the_new_scene_is_first_in_the_list(self):
        for path in ("pygame", "evdev"):
            b = self.opened()
            self.add(b, rs.RackScene("s1", "Older", self.scene().state, used=1))
            b.scene_store.next_use = 2
            with self.subTest(path=path):
                self.tap(b, self.tile(b, 0), path=path)
                self.assertEqual(b.screen_state, Screen.SCENES, "saving stays on the list")
                tiles = b._scene_tiles()
                self.assertEqual(tiles[0][0], trs.TILE_SAVE_NEW)
                first = tiles[1][1]
                self.assertEqual(first.name, "Kick + Grand + Grand")
                self.assertEqual(b.scene_store.current, first.id)
                self.assertTrue(rs.matches(first, b._capture_scene_state()))
                self.assertEqual([s.id for s in rs.load_store().scenes if s.id == first.id], [first.id], "written")
                rs.scenes_path().unlink()

    def test_a_tap_on_a_scene_applies_it_and_returns_to_the_rack(self):
        for path in ("pygame", "evdev"):
            b = self.opened()
            scene = self.add(b, self.scene())
            b.scene_store.current = None  # the first pass loaded it; a changed loaded scene asks first
            index = next(i for i, (k, sc) in enumerate(b._scene_tiles()) if k == trs.TILE_SCENE and sc is scene)
            with self.subTest(path=path), mock.patch.object(b, "_apply_scene", wraps=b._apply_scene) as apply:
                self.tap(b, self.tile(b, index), path=path)
                apply.assert_called_once_with(scene)
                self.assertEqual((b.screen_state, b.home_view), (Screen.BROWSER, "rack"))

    def test_a_refused_scene_keeps_the_list_open(self):
        b = self.opened()
        self.add(b, self.scene())
        with mock.patch.object(b, "_apply_scene", return_value=False):
            self.tap(b, self.tile(b, 1))
        self.assertEqual(b.screen_state, Screen.SCENES)

    def test_the_check_closes_without_applying(self):
        b = self.opened()
        self.add(b, self.scene())
        with mock.patch.object(b, "_apply_scene") as apply:
            self.tap(b, center(rack_home.scenes_done_rect(b.width)))
        apply.assert_not_called()
        self.assertEqual((b.screen_state, b.home_view), (Screen.BROWSER, "rack"))

    def test_a_drag_scrolls_and_taps_nothing(self):
        b = self.opened()
        for i in range(9):
            self.add(b, rs.RackScene(f"s{i + 1}", f"Scene {i}", self.scene().state, used=i))
        with mock.patch.object(b, "_apply_scene") as apply:
            start = self.tile(b, 4)
            self.tap(b, start, end=(start[0], start[1] - 150))
        apply.assert_not_called()
        self.assertGreater(b._scenes_scroll.scroll_pixels, 0)
        self.assertEqual(b.screen_state, Screen.SCENES)

    def test_tiles_are_in_mru_order_and_the_list_draws(self):
        b = self.opened()
        for i, used in enumerate((3, 9, 5)):
            self.add(b, rs.RackScene(f"s{i + 1}", f"Scene {used}", self.scene().state, used=used))
        b.scene_store.current = "s2"
        names = [scene.name for kind, scene in b._scene_tiles() if kind == trs.TILE_SCENE]
        self.assertEqual(names, ["Scene 9", "Scene 5", "Scene 3"])
        b._draw()

    def test_no_scenes_shows_the_action_tile_and_one_line(self):
        b = self.opened()
        seen = []
        real = b.font_sm.render
        with mock.patch.object(b.font_sm, "render", side_effect=lambda t, *a, **k: seen.append(t) or real(t, *a, **k)):
            b._draw_scenes_screen()
        self.assertEqual([k for k, _s in b._scene_tiles()], [trs.TILE_SAVE_NEW])
        self.assertIn(trs.EMPTY_HINT, seen)

    def test_tiles_are_250_by_196_three_across_and_every_target_at_least_40_px(self):
        b = self.opened()
        viewport = b._scenes_viewport()
        xs = [rack_home.scene_tile_rect(i, viewport).x for i in range(3)]
        self.assertEqual(xs, [16, 274, 532])
        r = rack_home.scene_tile_rect(3, viewport)
        self.assertEqual((r.x, r.y, r.w, r.h), (16, 70 + 204, 250, 196))
        done = rack_home.scenes_done_rect(b.width)
        self.assertEqual((done.w, done.h), (68, 44))
        self.assertEqual(done.right, b.width - 16)

    def test_opening_the_list_warms_every_scenes_font_estimate(self):
        b = self.browser()
        self.add(b, self.scene())
        with mock.patch.object(fm, "estimate_bytes", return_value=None) as estimate:
            b._handle_browser_tap(center(b.scenes_btn_rect))
        warmed = {(str(c.args[0]), c.kwargs.get("wait")) for c in estimate.call_args_list}
        self.assertIn((str(self.big), False), warmed)
        self.assertIn((str(self.other), False), warmed)


class PressRules(_UiCase):
    def fling(self, b):
        for i in range(12):
            self.add(b, rs.RackScene(f"s{i + 1}", f"Scene {i}", self.scene().state, used=i))
        start = self.tile(b, 4)
        self.tap(b, start, end=(start[0], start[1] - 120))
        b._scenes_scroll._momentum_active = True  # still coasting
        b._scenes_scroll._velocity = -1500.0
        b._scenes_scroll.tick(0.016)

    def test_a_tap_that_stops_a_fling_only_stops_the_scroll(self):
        for path in ("pygame", "evdev"):
            b = self.opened()
            self.fling(b)
            with self.subTest(path=path), mock.patch.object(b, "_apply_scene", return_value=True) as apply:
                self.tap(b, self.tile(b, 5), path=path)
                apply.assert_not_called()
                self.assertFalse(b._scenes_scroll.is_interacting(), "the fling stopped")
                self.assertEqual(b.screen_state, Screen.SCENES)
                self.tap(b, self.tile(b, 5), path=path)  # the next tap, on a still list, loads
                apply.assert_called_once()

    def test_a_hold_that_stops_a_fling_opens_no_menu(self):
        b = self.opened()
        self.fling(b)
        b._scenes_pointer("down", self.tile(b, 5))
        b._scenes_press["started"] -= 1.0
        with mock.patch.object(b, "_open_context_menu") as menu:
            b._tick_scenes_screen(0.016)
        menu.assert_not_called()

    def test_a_hold_names_the_scene_pressed_even_when_a_scene_moves_in_ahead_meanwhile(self):
        b = self.browser()
        state = self.scene().state
        self.add(b, rs.RackScene("s1", "Loaded", state, used=2))
        b.scene_store.current = "s1"
        self.add(b, rs.RackScene("s2", "Other", state, used=1))
        b._handle_browser_tap(center(b.scenes_btn_rect))
        b.scene_modified = False
        index = next(i for i, (k, sc) in enumerate(b._scene_tiles()) if sc is not None and sc.id == "s1")
        b._scenes_pointer("down", self.tile(b, index))
        self.add(b, rs.RackScene("s3", "Newest", state, used=9))  # listed first now: "Loaded" moved on
        b._scenes_press["started"] -= 1.0
        with mock.patch.object(b, "_open_context_menu") as menu:
            b._tick_scenes_screen(0.016)
        menu.assert_called_once()  # not lost on the scene that took its index
        self.assertEqual(menu.call_args.args[0].category, "s1", "the menu opened for the neighbour")

    def test_a_tap_whose_tile_moved_under_the_finger_presses_nothing(self):
        b = self.browser()
        state = self.scene().state
        self.add(b, rs.RackScene("s1", "Loaded", state, used=2))
        b.scene_store.current = "s1"
        self.add(b, rs.RackScene("s2", "Other", state, used=1))
        b._handle_browser_tap(center(b.scenes_btn_rect))
        b.scene_modified = False
        pos = self.tile(b, 1)  # "Loaded", after the save tile
        b._scenes_pointer("down", pos)
        self.add(b, rs.RackScene("s3", "Newest", state, used=9))  # listed first: "Loaded" moved one tile on
        with mock.patch.object(b, "_apply_scene") as apply, \
                mock.patch.object(b, "_save_current_as_scene") as save, \
                mock.patch.object(b, "_overwrite_scene") as overwrite:
            b._scenes_pointer("up", pos)
        apply.assert_not_called()
        save.assert_not_called()
        overwrite.assert_not_called()


class SaveWarning(_UiCase):
    def test_a_scene_close_to_the_memory_limit_saves_with_a_warning(self):
        b = self.opened()
        need = fm.estimate_bytes(self.big) + fm.estimate_bytes(self.other)
        held = need  # both fonts are loaded: the budget counts them back
        for under, warns in ((200 * fm.MB, True), (400 * fm.MB, False)):
            self.free.return_value = need + fm.RESERVE_BYTES + under - held
            with self.subTest(under=under):
                count = len(b.scene_store.scenes)
                self.tap(b, self.tile(b, 0))
                self.assertEqual(len(b.scene_store.scenes), count + 1, "saving never refuses")
                self.assertEqual(b.toast_message == trs.SAVED_NEAR_LIMIT, warns, b.toast_message)


class SaveWarningNeverParses(_UiCase):
    def test_saving_never_parses_a_font_for_the_warning(self):
        """Decision 16: an sf3 not parsed yet gives no save warning; the save
        must not parse it (on the UI thread) to find out."""
        b = self.opened()
        seen = []
        real = fm.estimate_bytes
        with mock.patch.object(fm, "estimate_bytes", side_effect=lambda p, wait=True: seen.append(wait) or real(p, wait=wait)):
            self.tap(b, self.tile(b, 0))
        self.assertTrue(seen, "the warning asked for the fonts' sizes")
        self.assertNotIn(True, seen, "an estimate waited on a parse")

    def test_an_unknown_size_saves_without_the_warning(self):
        b = self.opened()
        self.free.return_value = 1  # any known size would be over the limit
        with mock.patch.object(fm, "estimate_bytes", side_effect=lambda p, wait=True: None if not wait else 10**12):
            self.tap(b, self.tile(b, 0))
        self.assertNotEqual(b.toast_message, trs.SAVED_NEAR_LIMIT)


class DoneNeedsTheLiftInside(_UiCase):
    def test_a_lift_just_outside_the_check_does_not_close(self):
        """✓ acts on finger-up over it: down on its edge, a lift a few pixels
        outside (under the drag threshold) is not a tap."""
        from patch_browser.rack_home import scenes_done_rect

        for path in ("pygame", "evdev"):
            b = self.opened()
            done = scenes_done_rect(b.width)
            down = (done.x + 2, done.centery)
            up = (done.x - 4, done.centery)
            self.press(b, down, path=path, end=up)
            with self.subTest(path=path):
                self.assertEqual(b.screen_state, Screen.SCENES)
            self.press(b, center(done), path=path)
            self.assertNotEqual(b.screen_state, Screen.SCENES, "a real tap on it closes")


class OpenCard(_UiCase):
    """Loading a scene is not a pick on a slot: an open card stays on its slot,
    though the scene's Surge patch makes Surge "what is being played"."""

    def test_loading_a_scene_keeps_the_open_card(self):
        for card in ("sampler", "sampler_b"):
            with self.subTest(card=card):
                b = self.browser()
                b.surge_scanner.get_patch_by_path.return_value = {"name": "Bass Ocarina", "category": "Bass",
                                                                 "path": str(self.bass), "stable_key": None}
                b.providers["surge"].playing = lambda b=b: (b.surge_session.loaded_patch_info or {}).get("path")
                b._refresh_engine_slots(force=True)
                b._expand_slot(card)
                b._refresh_engine_slots(force=True)
                self.assertEqual(b.rack_expanded, card)
                # The Sampler as it is (no font load), another Surge patch.
                scene = self.add(b, self.scene(a=rs.SlotPreset(str(self.big), 0, 0, "Grand"),
                                               b=rs.SlotPreset(str(self.other), 0, 0, "Grand")))
                with mock.patch.object(b, "_load_surge_patch",
                                       side_effect=lambda row, b=b: b.surge_session.mark_loaded(row) or True):
                    self.assertTrue(b._apply_scene(scene))
                self.assertEqual(b.rack_expanded, card, "the open card jumped to another slot")
                self.assertEqual(b.active_engine, card, "the open card's panel is its own slot's")

    def test_a_scene_that_empties_the_open_cards_slot_closes_it_instead_of_opening_another(self):
        b = self.browser()
        b.surge_scanner.get_patch_by_path.return_value = {"name": "Bass Ocarina", "category": "Bass",
                                                         "path": str(self.bass), "stable_key": None}
        b.providers["surge"].playing = lambda: (b.surge_session.loaded_patch_info or {}).get("path")
        b._refresh_engine_slots(force=True)
        b._expand_slot("sampler_b")
        scene = self.add(b, self.scene(a=rs.SlotPreset(str(self.big), 0, 0, "Grand"), b=None))
        with mock.patch.object(b, "_load_surge_patch",
                               side_effect=lambda row: b.surge_session.mark_loaded(row) or True), \
                mock.patch.object(es, "_change_fonts", return_value=True):
            self.assertTrue(b._apply_scene(scene))
        self.assertNotIn("sampler_b", b._rack_slots.engines)
        self.assertIsNone(b.rack_expanded, "B is gone: the Rack, not Surge's card opened")

if __name__ == "__main__":
    import unittest

    unittest.main()
