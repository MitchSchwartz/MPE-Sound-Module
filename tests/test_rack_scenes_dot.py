"""Release 3 step 6: the dot after the loaded scene's name; tapping the changed
loaded scene asks before it reverts."""

from __future__ import annotations
from pathlib import Path

import os
from unittest import mock

from tests.fake_pygame import install_fake_pygame

install_fake_pygame()

from patch_browser import engine_slots as es  # noqa: E402
from patch_browser import engine_switch  # noqa: E402
from patch_browser import midi_routing as routing  # noqa: E402
from patch_browser import rack_scenes as rs  # noqa: E402
from patch_browser import touch_browser_engine_slots as tbes  # noqa: E402
from patch_browser import touch_browser_rack_scenes as trs  # noqa: E402
from tests.test_rack_home import center  # noqa: E402
from patch_browser.touch_ui_enums import Screen  # noqa: E402
from tests.test_rack_scenes_ui import _UiCase  # noqa: E402


class _DotCase(_UiCase):
    def settle(self, b):
        """What the next frames do: the throttled, stamp-gated refresh."""
        b._engine_slot_checked_at = -1e9
        b._refresh_engine_slots()

    def loaded(self, scene=None):
        b = self.browser()
        scene = scene or self.scene()
        b.scene_store.put(scene)
        self.assertTrue(b._apply_scene(scene))
        self.settle(b)
        return b, scene

    def surge_row(self, path):
        return {"name": path.stem, "category": "X", "path": str(path), "stable_key": None}


class Dot(_DotCase):
    def test_after_a_load_the_dot_is_off_a_surge_tap_turns_it_on_and_the_scenes_patch_off(self):
        b, _scene = self.loaded()
        self.assertFalse(b.scene_modified)
        self.assertFalse(b._scene_dot_shown())
        b._load_surge_patch(self.surge_row(self.kick))
        self.settle(b)
        self.assertTrue(b.scene_modified)
        self.assertTrue(b._scene_dot_shown())
        b._load_surge_patch(self.surge_row(self.bass))
        self.settle(b)
        self.assertFalse(b.scene_modified)

    def test_the_same_name_and_category_from_another_folder_turns_it_on(self):
        """A patch change that does not go through a tap (nothing forces the
        refresh) is seen by Surge's stamp, which must tell two files of one name
        and category apart."""
        b, _scene = self.loaded()
        info = dict(b.surge_session.loaded_patch_info)
        elsewhere = self.patches / "elsewhere"
        elsewhere.mkdir()
        twin = elsewhere / Path(info["path"]).name
        twin.write_bytes(b"fxp")
        b.surge_session.loaded_patch_info = {**info, "path": str(twin), "stable_key": "user:elsewhere/" + twin.name}
        self.settle(b)
        self.assertTrue(b.scene_modified, "same name and category, a different patch file")
        b.surge_session.loaded_patch_info = info
        self.settle(b)
        self.assertFalse(b.scene_modified, "back on the scene's own patch")

    def test_a_legacy_scene_without_a_stable_key_still_matches_its_patch(self):
        want = rs.SurgePatch(str(self.bass), None, "Bass Ocarina", "Bass")
        self.assertTrue(rs._same_surge_patch(want, rs.SurgePatch(str(self.bass), "factory:Bass.fxp", "Bass Ocarina", "Bass")))
        self.assertFalse(rs._same_surge_patch(want, rs.SurgePatch(str(self.kick), None, "Bass Ocarina", "Bass")))

    def test_a_route_change_on_a_named_device_turns_it_on(self):
        b, _scene = self.loaded()
        routing.set_route("Seaboard", "sampler_b")
        self.settle(b)
        self.assertTrue(b.scene_modified)

    def test_a_route_change_on_a_device_the_scene_does_not_name_does_not(self):
        b, _scene = self.loaded()
        routing.set_route("New Pad", "sampler_b", multi=True)
        self.settle(b)
        self.assertFalse(b.scene_modified)

    def test_faders_master_vol_and_the_looper_do_not(self):
        b, _scene = self.loaded()
        sampler = b.providers["sampler"]
        sampler.fx.set_depth(0.4, final=True)
        sampler.stores.norm.set_trim_db("Deep Bass", -3.0)
        b._apply_volume(0.3)
        engine_switch.set_off(engine_switch.ENGINE_LOOPER, True, path=engine_switch.OFF_FILE)
        self.settle(b)
        self.assertFalse(b.scene_modified)

    def test_a_sampler_preset_change_turns_it_on(self):
        b, _scene = self.loaded()
        es.set_choice(self.other, preset=es.Preset(0, 0, "Grand"), slot=es.SLOT_B)
        self.settle(b)
        self.assertTrue(b.scene_modified)

    def test_quiet_frames_read_neither_the_routing_file_nor_the_scenes_file(self):
        b, _scene = self.loaded()
        clock = [1000.0]
        reads = []
        real_route_read, real_scene_read = routing.read_json_dict, rs.load_store
        with mock.patch.object(tbes.time, "monotonic", side_effect=lambda: clock[0]), \
                mock.patch.object(routing, "read_json_dict",
                                  side_effect=lambda p, **k: reads.append(p) or real_route_read(p, **k)), \
                mock.patch.object(rs, "load_store",
                                  side_effect=lambda p=None: reads.append(p or rs.scenes_path()) or real_scene_read(p)), \
                mock.patch.object(b, "_refresh_scene_modified", wraps=b._refresh_scene_modified) as compare:
            for _ in range(100):
                clock[0] += 0.6  # past the throttle every frame: only the stamps gate
                b._draw()
        self.assertEqual([p for p in reads if p in (self.routes, rs.scenes_path())], [])
        compare.assert_not_called()

    def test_the_dot_is_drawn_after_the_name(self):
        b, scene = self.loaded()
        b._load_surge_patch(self.surge_row(self.kick))
        self.settle(b)
        import pygame

        circles = []
        real = pygame.draw.circle
        with mock.patch.object(pygame.draw, "circle", side_effect=lambda *a, **k: circles.append(a) or real(*a, **k)):
            b._draw_scenes_button()
        self.assertTrue(any(c[1] == b.theme.accent for c in circles), "the dot, in the accent colour")
        self.assertEqual(b._scenes_button_text(), scene.name, "the name stays")


class FalseDots(_DotCase):
    """Compared on normalized values only: none of these light the dot after a load."""

    def test_sampler_a_with_no_choice_file_playing_the_default_font(self):
        self.choice.unlink(missing_ok=True)
        with mock.patch.dict(os.environ, {"MPE_SAMPLER_SF2": str(self.big)}):
            b = self.browser()
            self.choice.unlink(missing_ok=True)
            self.settle(b)
            scene = b._save_current_as_scene()
            self.assertEqual(scene.state.a.font, str(self.big))
            self.settle(b)
            self.assertFalse(b.scene_modified)
            self.assertTrue(b._apply_scene(scene))
            self.settle(b)
            self.assertFalse(b.scene_modified)

    def test_a_legacy_sampler_route(self):
        b = self.browser()
        self.routes.write_text('{"routes": {"Seaboard": "sampler"}}')
        self.settle(b)
        scene = b._save_current_as_scene()
        self.assertEqual(scene.state.routes, {"Seaboard": ("sampler_a",)})
        self.assertTrue(b._apply_scene(scene))
        self.settle(b)
        self.assertFalse(b.scene_modified)

    def test_a_preset_that_fell_back_to_the_fonts_first(self):
        b = self.browser()
        es.set_choice(self.other, preset=es.Preset(0, 99, "Gone"), slot=es.SLOT_B)
        self.settle(b)
        scene = b._save_current_as_scene()
        self.assertEqual((scene.state.b.bank, scene.state.b.program), (0, 0), "what plays: the first preset")
        self.settle(b)
        self.assertFalse(b.scene_modified)
        self.assertTrue(b._apply_scene(scene))
        self.settle(b)
        self.assertFalse(b.scene_modified)


    def test_a_scene_whose_surge_patch_moved(self):
        """Loaded by its stable key (the path is gone), compared by that key:
        the Rack plays exactly the scene, so no dot, now or after a refresh."""
        b = self.browser()
        moved = {"name": "Bass Ocarina", "category": "Bass", "path": str(self.bass), "stable_key": "factory:Bass.fxp"}
        b.surge_scanner.get_patch_by_stable_key.return_value = moved
        old = rs.SurgePatch(str(self.patches / "old" / "Bass Ocarina.fxp"), "factory:Bass.fxp", "Bass Ocarina", "Bass")
        scene = self.scene(surge=old)
        b.scene_store.put(scene)
        self.assertTrue(b._apply_scene(scene))
        self.assertEqual(b.surge_session.loaded_patch_info["path"], str(self.bass))
        self.assertFalse(b.scene_modified, "dot lit right after a clean load of the moved patch")
        self.settle(b)
        self.assertFalse(b.scene_modified)

    def test_another_patch_with_the_scenes_key_but_the_scene_file_present_still_lights_it(self):
        """The key stands in only when the scene's own file is gone: while it is
        there, the load uses it, so another path is another patch."""
        here = self.patches / "here.fxp"
        here.write_bytes(b"fxp")
        want = rs.SurgePatch(str(here), "factory:Bass.fxp", "Bass Ocarina", "Bass")
        other = rs.SurgePatch(str(self.bass), "factory:Bass.fxp", "Bass Ocarina", "Bass")
        self.assertFalse(rs._same_surge_patch(want, other))
        self.assertTrue(rs._same_surge_patch(want, rs.SurgePatch(str(here), None, "", "")))
        gone = rs.SurgePatch(str(self.patches / "gone.fxp"), "factory:Bass.fxp", "Bass Ocarina", "Bass")
        self.assertTrue(rs._same_surge_patch(gone, other))
        self.assertFalse(rs._same_surge_patch(gone, rs.SurgePatch(str(self.bass), "factory:Other.fxp", "", "")))


class NoSaveOverTile(_DotCase):
    def test_a_modified_scene_lists_no_save_over_tile(self):
        """Mitch 2026-12-07: saving over is the long-press menu only."""
        b, _scene = self.loaded()
        b._load_surge_patch(self.surge_row(self.kick))
        self.settle(b)
        self.assertTrue(b.scene_modified)
        b._open_scenes_screen()
        kinds = [k for k, _s in b._scene_tiles()]
        self.assertEqual(kinds, [trs.TILE_SAVE_NEW, trs.TILE_SCENE])

    def test_the_long_press_overwrite_re_derives_an_auto_name_and_keeps_a_renamed_one(self):
        for auto, expect in ((True, "Kick + Deep Bass + Solo Thing"), (False, "My Gig")):
            scene = rs.RackScene("s1", "My Gig", self.scene().state, auto_name=auto)
            b, _ = self.loaded(scene)
            b._load_surge_patch(self.surge_row(self.kick))
            self.settle(b)
            with self.subTest(auto=auto):
                b._open_scenes_screen()
                b._run_scene_action("scene_overwrite", "s1")
                saved = b.scene_store.get("s1")
                self.assertEqual(saved.name, expect)
                self.assertEqual(saved.auto_name, auto)
                self.assertEqual(saved.state.surge.path, str(self.kick))
                self.assertFalse(b.scene_modified)


class RevertAsks(_DotCase):
    def modified(self):
        b, scene = self.loaded()
        b._load_surge_patch(self.surge_row(self.kick))
        self.settle(b)
        self.assertTrue(b.scene_modified)
        b._open_scenes_screen()
        return b, scene

    def tap_loaded(self, b):
        self.tap(b, self.tile(b, 1))  # the loaded scene, after the save tile

    def test_a_tap_on_the_modified_loaded_scene_asks_and_loads_nothing(self):
        b, scene = self.modified()
        with mock.patch.object(b, "_apply_scene") as apply:
            self.tap_loaded(b)
        apply.assert_not_called()
        self.assertEqual(b.screen_state, Screen.EMPTY_CONFIRM)
        self.assertEqual(b._empty_confirm_title, f"Revert to {scene.name}?")
        self.assertEqual(b._empty_confirm_ok_label, "Revert")

    def test_cancel_keeps_the_changes(self):
        b, scene = self.modified()
        self.tap_loaded(b)
        self.tap(b, center(b._empty_confirm_cancel))
        self.assertEqual(b.screen_state, Screen.SCENES)
        self.settle(b)
        self.assertTrue(b.scene_modified)
        self.assertEqual(b.scene_store.get(scene.id).state.surge.path, scene.state.surge.path, "saved scene untouched")

    def test_revert_reloads_the_saved_scene_and_returns_to_the_rack(self):
        b, scene = self.modified()
        self.tap_loaded(b)
        with mock.patch.object(b, "_apply_scene", wraps=b._apply_scene) as apply:
            self.tap(b, center(b._empty_confirm_empty))
        apply.assert_called_once()
        self.assertEqual(apply.call_args.args[0].id, scene.id)
        self.assertNotEqual(b.screen_state, Screen.SCENES)
        self.assertNotEqual(b.screen_state, Screen.EMPTY_CONFIRM)

    def test_an_unmodified_loaded_scene_and_any_other_scene_load_without_asking(self):
        b, scene = self.loaded()
        b._open_scenes_screen()
        with mock.patch.object(b, "_apply_scene", return_value=True) as apply:
            self.tap_loaded(b)
        apply.assert_called_once()
        self.assertNotEqual(b.screen_state, Screen.EMPTY_CONFIRM)

        b, scene = self.modified()
        other = rs.RackScene("s2", "Other", scene.state, used=b.scene_store.take_use())
        b.scene_store.put(other)
        index = next(i for i, (_k, sc) in enumerate(b._scene_tiles()) if sc is not None and sc.id == "s2")
        with mock.patch.object(b, "_apply_scene", return_value=True) as apply:
            self.tap(b, self.tile(b, index))
        apply.assert_called_once()
        self.assertEqual(apply.call_args.args[0].id, "s2")
        self.assertNotEqual(b.screen_state, Screen.EMPTY_CONFIRM)


class SaveClearsTheDot(_DotCase):
    def test_saving_current_as_a_scene_clears_the_dot_at_once(self):
        """Decisions 2 and 6: the new scene is current and the Rack plays it,
        so no dot, before any refresh (nothing moves the refresh key after a save)."""
        b, _scene = self.loaded()
        routing.set_route("Seaboard", "sampler_b")
        self.settle(b)
        self.assertTrue(b.scene_modified)
        saved = b._save_current_as_scene()
        self.assertEqual(b.scene_store.current, saved.id)
        self.assertFalse(b.scene_modified)

    def test_overwriting_an_auto_named_scene_with_the_same_contents_keeps_its_name(self):
        """Decision 4: the auto-name is derived again, and the scene's own old name
        is not a clash with itself (no " 2")."""
        b = self.browser()
        self.settle(b)
        scene = b._save_current_as_scene()
        self.assertTrue(scene.auto_name)
        updated = b._overwrite_scene(scene)
        self.assertEqual(updated.name, scene.name)
        self.assertEqual([s.name for s in b.scene_store.scenes], [scene.name])


class Boot(_DotCase):
    def fresh(self, surge):
        """A new UI on the same files (the choice files are left as they are)."""
        from tests.test_rack_home import _CardsCase

        b = _CardsCase.rack(self, 2)
        b.surge_session.mark_loaded(self.surge_row(surge))
        return b

    def test_a_restart_with_current_set_and_an_unchanged_rack_shows_the_name_without_the_dot(self):
        b, scene = self.loaded()
        self.assertEqual(rs.load_store().current, scene.id)
        b2 = self.fresh(self.bass)  # reads the store once, compares at the first refresh
        b2._refresh_engine_slots(force=True)
        self.assertEqual(b2._scenes_button_text(), scene.name)
        self.assertFalse(b2.scene_modified)

    def test_a_restart_with_a_changed_rack_shows_the_dot(self):
        b, scene = self.loaded()
        b2 = self.fresh(self.kick)
        b2._refresh_engine_slots(force=True)  # Surge plays Kick, the scene says Bass Ocarina
        self.assertEqual(b2._scenes_button_text(), scene.name)
        self.assertTrue(b2.scene_modified)


if __name__ == "__main__":
    import unittest

    unittest.main()
