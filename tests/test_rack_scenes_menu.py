"""Release 3 step 7: a scene tile's long press (overwrite, rename, delete), the
looper's name prompt shared with the rename, and Delete in the slot popup."""

from __future__ import annotations

import time
from unittest import mock

from tests.fake_pygame import install_fake_pygame

install_fake_pygame()

from patch_browser import rack_scenes as rs  # noqa: E402
from patch_browser import touch_browser_rack_scenes as trs  # noqa: E402
from patch_browser.context_menu import ContextTarget, build_context_actions  # noqa: E402
from patch_browser.touch_ui_constants import LONG_PRESS_S  # noqa: E402
from patch_browser.touch_ui_enums import Screen  # noqa: E402
from tests.test_rack_home import _RackCase, center  # noqa: E402
from tests.test_rack_scenes_dot import _DotCase  # noqa: E402


class _MenuCase(_DotCase):
    def listed(self, *scenes):
        b = self.browser()
        for scene in scenes:
            b.scene_store.put(scene)
        b.scene_store.next_use = 1 + max((s.used for s in scenes), default=0)
        b._open_scenes_screen()
        return b

    def index(self, b, scene_id):
        return next(i for i, (k, s) in enumerate(b._scene_tiles()) if k == trs.TILE_SCENE and s.id == scene_id)

    def hold_for(self, b, seconds):
        """What the main loop does while the finger stays down `seconds`."""
        def hold():
            later = time.time() + seconds
            with mock.patch.object(trs.time, "time", return_value=later):
                b._tick_scenes_screen(1 / 60)
        return hold

    def long_press(self, b, scene_id, path="pygame"):
        pos = self.tile(b, self.index(b, scene_id))
        self.press(b, pos, path=path, hold=self.hold_for(b, LONG_PRESS_S + 0.05))
        return pos

    def row(self, b, action_id):
        sheet = b._context_action_sheet
        r = next(row for row in sheet.rows if row.action_id == action_id)
        vp = sheet.scroll_viewport
        return (vp.x + r.content_rect.x + r.content_rect.w // 2,
                vp.y + r.content_rect.y - int(sheet.scroll.scroll_pixels) + r.content_rect.h // 2)

    def two(self):
        st = self.scene().state
        return rs.RackScene("s1", "Older", st, used=1), rs.RackScene("s2", "Newer", st, auto_name=True, used=2)


class LongPress(_MenuCase):
    def test_a_hold_opens_the_three_rows_and_a_shorter_press_loads(self):
        for path in ("pygame", "evdev"):
            older, newer = self.two()
            b = self.listed(older, newer)
            with self.subTest(path=path), mock.patch.object(b, "_apply_scene", return_value=True) as apply:
                self.long_press(b, "s1", path=path)
                self.assertEqual(b.screen_state, Screen.CONTEXT_MENU)
                self.assertEqual([label for _a, label in b._context_menu_actions],
                                 ["Overwrite with current", "Rename", "Delete"])
                self.assertEqual(b._context_menu_title, "Older")
                apply.assert_not_called()
                b._close_context_menu()
                self.assertEqual(b.screen_state, Screen.SCENES, "the menu closes back to the Scenes screen")
                pos = self.tile(b, self.index(b, "s1"))
                self.press(b, pos, path=path, hold=self.hold_for(b, LONG_PRESS_S / 2))
                apply.assert_called_once()

    def test_the_holds_lift_presses_nothing(self):
        older, newer = self.two()
        b = self.listed(older, newer)
        with mock.patch.object(b, "_execute_context_action") as run:
            self.long_press(b, "s1")
        run.assert_not_called()
        self.assertEqual(b.screen_state, Screen.CONTEXT_MENU)
        b._draw()  # the menu over the list

    def test_the_action_tiles_have_no_menu(self):
        b = self.listed(*self.two())
        with mock.patch.object(b, "_save_current_as_scene") as save:
            self.press(b, self.tile(b, 0), hold=self.hold_for(b, LONG_PRESS_S + 0.05))
        self.assertNotEqual(b.screen_state, Screen.CONTEXT_MENU)
        save.assert_called_once()  # a button: a held press still saves on lift

    def test_a_tap_on_the_backdrop_closes_back_to_the_list(self):
        b = self.listed(*self.two())
        self.long_press(b, "s1")
        self.tap(b, (5, 5))
        self.assertEqual(b.screen_state, Screen.SCENES)


class Rename(_MenuCase):
    def open_rename(self, b, scene_id):
        self.long_press(b, scene_id)
        self.tap(b, self.row(b, "scene_rename"))
        self.assertEqual(b.screen_state, Screen.SCENE_NAME)
        b._draw()

    def type(self, b, text):
        for ch in text:
            b._apply_scene_name_hit(f"scene:name:{ch}")

    def test_rename_saves_the_typed_name_sets_auto_name_false_and_keeps_used(self):
        older, newer = self.two()
        b = self.listed(older, newer)
        self.open_rename(b, "s2")
        self.assertEqual(b._scene_name_text, "Newer", "the field starts with the current name")
        for _ in range(len("Newer")):
            b._apply_scene_name_hit("scene:name:backspace")
        self.type(b, "Gig")
        self.tap(b, center(b._name_entry_ok))
        renamed = b.scene_store.get("s2")
        self.assertEqual((renamed.name, renamed.auto_name, renamed.used), ("Gig", False, 2))
        self.assertEqual(rs.load_store().get("s2").name, "Gig", "written")
        self.assertEqual(b.screen_state, Screen.SCENES)

    def test_an_empty_name_is_refused_as_the_loopers_is(self):
        b = self.listed(*self.two())
        self.open_rename(b, "s1")
        b._scene_name_text = "   "
        self.tap(b, center(b._name_entry_ok))
        self.assertEqual(b.screen_state, Screen.SCENE_NAME)
        self.assertEqual(b.toast_message, "Name required")
        self.assertEqual(b.scene_store.get("s1").name, "Older")

    def test_a_name_another_scene_has_is_refused(self):
        # Mitch, 2026-12-06: duplicate names are refused.
        b = self.listed(*self.two())
        self.open_rename(b, "s1")
        b._scene_name_text = " Newer "
        self.tap(b, center(b._name_entry_ok))
        self.assertEqual(b.screen_state, Screen.SCENE_NAME, "the keyboard stays open")
        self.assertEqual(b.toast_message, trs.NAME_TAKEN)
        self.assertEqual(b.scene_store.get("s1").name, "Older")
        self.assertEqual(rs.load_store().get("s1"), None, "nothing written")

    def test_keeping_its_own_name_is_not_a_duplicate(self):
        b = self.listed(*self.two())
        self.open_rename(b, "s2")
        self.tap(b, center(b._name_entry_ok))
        self.assertEqual(b.screen_state, Screen.SCENES)
        self.assertEqual(b.scene_store.get("s2").name, "Newer")

    def test_back_leaves_the_name_alone(self):
        b = self.listed(*self.two())
        self.open_rename(b, "s1")
        self.type(b, "x")
        self.tap(b, center(b._name_entry_cancel))
        self.assertEqual((b.screen_state, b.scene_store.get("s1").name), (Screen.SCENES, "Older"))


class LooperPromptUnchanged(_RackCase):
    """The looper's name prompt has the same rects and hits after the split as
    before it (recorded from the code before `_draw_name_entry_modal`)."""

    BEFORE = {"panel": (120, 25, 560, 430), "field": (136, 81, 528, 44),
              "cancel": (136, 395, 259, 44), "ok": (405, 395, 259, 44)}
    HITS = 1841  # 40 px keys (was 1687 with 36 px ones); the rects are unchanged
    HITS_SHA = "cf22d096cb5eb589275e705905e10bbbd7e2a829c171fd6c4a8598d52b008aeb"

    def test_same_rects_and_same_hits(self):
        import hashlib
        import json

        b = self.make()
        b._open_looper_name_prompt()
        b._looper_name_text = "Song"
        b._draw_looper_name_modal()
        for name, want in self.BEFORE.items():
            r = getattr(b, f"_looper_name_{name}")
            self.assertEqual((r.x, r.y, r.w, r.h), want, name)
        hits = {}
        for y in range(0, 480, 7):
            for x in range(0, 800, 9):
                hit = b._looper_name_hit_at((x, y))
                if hit:
                    hits[f"{x},{y}"] = hit
        self.assertEqual(len(hits), self.HITS)
        self.assertEqual(hashlib.sha256(json.dumps(sorted(hits.items())).encode()).hexdigest(), self.HITS_SHA)


class NamePromptShared(_RackCase):
    """The scene rename and the looper's song name share one key rule and one
    pointer handling, and the looper's behaviour is the one kept."""

    def test_the_looper_keys_type_as_before(self):
        b = self.make()
        b._open_looper_name_prompt()
        b._looper_name_text = "Son"
        for hit in ("looper:name:g", "looper:name: ", "looper:name:X", "looper:name:backspace", "looper:name:"):
            b._apply_looper_name_hit(hit)
        self.assertEqual(b._looper_name_text, "Song ")

    def test_both_prompts_type_through_the_one_key_rule(self):
        b = self.make()
        with mock.patch.object(b, "_name_entry_typed", wraps=b._name_entry_typed) as typed:
            b._looper_name_text = "Ab"
            b._apply_looper_name_hit("looper:name:backspace")
            b._scene_name_text = "Ab"
            b._apply_scene_name_hit("scene:name:c")
        self.assertEqual([c.args for c in typed.call_args_list], [("Ab", "backspace"), ("Ab", "c")])
        self.assertEqual((b._looper_name_text, b._scene_name_text), ("A", "Abc"))

    def test_both_prompts_use_the_one_pointer_handling(self):
        b = self.make()
        with mock.patch.object(b, "_name_entry_pointer_down") as down, \
                mock.patch.object(b, "_name_entry_pointer_up") as up:
            b._handle_looper_name_pointer_down((1, 1))
            b._handle_scene_name_pointer_down((1, 1))
            b._handle_looper_name_pointer_up((1, 1))
            b._handle_scene_name_pointer_up((1, 1))
        self.assertEqual([c.args[1] for c in down.call_args_list], ["looper:name:", "scene:name:"])
        self.assertEqual([c.kwargs["apply_hit"] for c in up.call_args_list],
                         [b._apply_looper_name_hit, b._apply_scene_name_hit])

    def test_a_lift_outside_the_looper_prompt_is_back(self):
        b = self.make()
        b._open_looper_name_prompt()
        b._draw_looper_name_modal()
        with mock.patch.object(b, "_looper_pane_go_back") as back:
            b._handle_looper_name_pointer_down((2, 2))
            b._handle_looper_name_pointer_up((2, 2))
        back.assert_called_once()


class Delete(_MenuCase):
    def test_delete_asks_then_removes_and_the_loaded_scenes_button_goes_back(self):
        for path in ("pygame", "evdev"):
            older, newer = self.two()
            b = self.listed(older, newer)
            b.scene_store.current = "s1"
            with self.subTest(path=path):
                self.long_press(b, "s1", path=path)
                self.tap(b, self.row(b, "scene_delete"), path=path)
                self.assertEqual(b.screen_state, Screen.EMPTY_CONFIRM)
                self.assertEqual(b._empty_confirm_title, "Delete Older?")
                self.assertEqual(b._empty_confirm_ok_label, "Delete")
                self.assertEqual(b._empty_confirm_memory, "This can't be undone.")
                self.assertIsNotNone(b.scene_store.get("s1"), "nothing removed before the confirmation")
                b._draw()
                self.tap(b, center(b._empty_confirm_empty), path=path)
                self.assertIsNone(b.scene_store.get("s1"))
                self.assertIsNone(rs.load_store(rs.scenes_path()).get("s1"), "written")
                self.assertIsNone(b._scenes_button_text(), "back to Scenes ▾")
                self.assertEqual(b.screen_state, Screen.SCENES)

    def test_a_slide_from_the_title_onto_delete_deletes_nothing(self):
        for path in ("pygame", "evdev"):
            b = self.listed(*self.two())
            self.long_press(b, "s1", path=path)
            self.tap(b, self.row(b, "scene_delete"), path=path)
            self.assertEqual(b.screen_state, Screen.EMPTY_CONFIRM)
            panel = b._empty_confirm_panel
            self.press(b, (panel.x + 40, panel.y + 30), path=path, end=center(b._empty_confirm_empty))
            with self.subTest(path=path):
                self.assertIsNotNone(b.scene_store.get("s1"), "a slide onto Delete deleted the scene")
                self.assertEqual(b.screen_state, Screen.EMPTY_CONFIRM)

    def test_cancel_keeps_the_scene(self):
        b = self.listed(*self.two())
        self.long_press(b, "s1")
        self.tap(b, self.row(b, "scene_delete"))
        self.tap(b, center(b._empty_confirm_cancel))
        self.assertIsNotNone(b.scene_store.get("s1"))
        self.assertEqual(b.screen_state, Screen.SCENES)

    def test_the_slots_empty_confirmation_is_unchanged(self):
        b = self.browser()
        b._open_empty_confirm("sampler_b")
        self.assertEqual((b._empty_confirm_title, b._empty_confirm_ok_label), ("Empty Sampler B?", "Empty"))
        with mock.patch.object(b.providers["sampler_b"], "unload_slot") as unload:
            unload.return_value = mock.Mock(message=None, failed=False, load=None, cancel_load=False)
            self.tap(b, center(b._empty_confirm_empty))
        unload.assert_called_once()
        self.assertEqual(b.screen_state, Screen.BROWSER)


class Overwrite(_MenuCase):
    def test_overwrite_with_current_replaces_the_contents_and_moves_the_scene_to_the_top(self):
        older, newer = self.two()
        b = self.listed(older, newer)
        self.long_press(b, "s1")
        self.tap(b, self.row(b, "scene_overwrite"))
        self.assertEqual(b.screen_state, Screen.SCENES)
        saved = b.scene_store.get("s1")
        self.assertTrue(rs.matches(saved, b._capture_scene_state()))
        self.assertEqual(saved.state.surge.path, str(self.kick), "what the Rack plays, not what it held")
        self.assertEqual(rs.mru(b.scene_store.scenes)[0].id, "s1")
        self.assertEqual(saved.name, "Kick + Grand + Grand", "an auto-named scene is renamed from its contents")


class OtherMenus(_MenuCase):
    def test_a_menu_opened_from_the_navigator_still_closes_to_the_browser(self):
        b = self.listed(*self.two())
        self.long_press(b, "s1")
        b._close_context_menu()
        b._close_scenes_screen()
        patch = {"name": "Kick", "category": "Argitoth", "path": str(self.kick)}
        b._open_context_menu(ContextTarget(kind="patch", category="Argitoth", patch=patch))
        self.assertEqual(b.screen_state, Screen.CONTEXT_MENU)
        b._close_context_menu()
        self.assertEqual(b.screen_state, Screen.BROWSER)

    def test_the_scene_kind_has_its_three_rows(self):
        rows = build_context_actions(ContextTarget(kind="scene", category="s1", folder_name="One"), is_favorited=False)
        self.assertEqual([a for a, _l in rows], ["scene_overwrite", "scene_rename", "scene_delete"])


if __name__ == "__main__":
    import unittest

    unittest.main()
