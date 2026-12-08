"""Rack scenes, the record and the store (release 3 step 1): pure, no browser."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from patch_browser import rack_scenes as rs

SURGE = rs.SurgePatch("/patches/Bass Ocarina.fxp", "factory:Bass/Bass Ocarina.fxp", "Bass Ocarina", "Bass")
JAZZ = rs.SlotPreset("/fonts/GeneralUser-GS.sf2", 128, 25, "Jazz Kit")
PIANO = rs.SlotPreset("/fonts/GeneralUser-GS.sf2", 0, 0, "Grand Piano")


def state(**kw) -> rs.SceneState:
    base = dict(surge=SURGE, sampler_on=True, a=JAZZ, b=None,
                routes={"Seaboard RISE 2": ("surge",), "Launchkey 49": ("sampler_a", "sampler_b")},
                multi={"Launchkey 49": True})
    base.update(kw)
    return rs.SceneState(**base)


def scene(st=None, **kw) -> rs.RackScene:
    return rs.RackScene(kw.pop("id", "s1"), kw.pop("name", "One"), st or state(), **kw)


class _FileCase(unittest.TestCase):
    def setUp(self):
        self._dir = tempfile.TemporaryDirectory()
        self.addCleanup(self._dir.cleanup)
        self.path = Path(self._dir.name) / "scenes.json"


class Store(_FileCase):
    def test_a_round_trip_keeps_every_field(self):
        store = rs.SceneStore([
            scene(id="s7", name="Bass Ocarina + Jazz Kit", used=11),
            scene(state(sampler_on=False, a=None, b=None, routes={}, multi={}), id="s8", name="Mine",
                  auto_name=False, used=3),
            scene(state(surge=None, b=PIANO), id="s9", name="Keys", used=5),
        ], current="s7", next_use=12)
        rs.save_store(store, self.path)
        back = rs.load_store(self.path)
        self.assertEqual(back.scenes, store.scenes)
        self.assertEqual((back.current, back.next_use), ("s7", 12))
        raw = json.loads(self.path.read_text())
        self.assertEqual(raw["version"], 1)
        first = raw["scenes"][0]
        self.assertEqual(first["sampler"], {"on": True, "a": {"font": JAZZ.font, "bank": 128, "program": 25,
                                                               "name": "Jazz Kit", "level_db": None},
                                              "b": None})
        self.assertEqual(first["routes"]["Seaboard RISE 2"], ["surge"], "always stored as lists")
        self.assertEqual(raw["scenes"][1]["sampler"], {"on": False}, "the Sampler off keeps no slots")

    def test_a_missing_file_is_a_plain_empty_store(self):
        store = rs.load_store(self.path)
        self.assertEqual((store.scenes, store.current, store.read_only), ([], None, False))
        self.assertEqual(list(self.path.parent.iterdir()), [], "nothing set aside")

    def test_a_corrupt_file_is_copied_aside_before_the_store_starts_empty(self):
        for text in ("{not json", "[1, 2]", '{"scenes": 5}', "\xff\xfe"):
            with self.subTest(text=text):
                for old in self.path.parent.iterdir():
                    old.unlink()
                self.path.write_text(text, encoding="latin-1")
                store = rs.load_store(self.path)
                self.assertEqual((store.scenes, store.current, store.read_only), ([], None, False))
                aside = [p for p in self.path.parent.iterdir() if p.name.startswith("scenes.json.corrupt-")]
                self.assertEqual(len(aside), 1)
                self.assertEqual(aside[0].read_bytes(), text.encode("latin-1"))

    def test_a_newer_version_is_read_only_and_never_written_over(self):
        good = rs.scene_to_dict(scene(id="s2", name="Kept", used=4))
        self.path.write_text(json.dumps({"version": 2, "current": "s2", "scenes": [good]}))
        before = self.path.read_bytes()
        store = rs.load_store(self.path)
        self.assertTrue(store.read_only)
        self.assertEqual([s.name for s in store.scenes], ["Kept"])
        with self.assertRaises(rs.StoreReadOnly):
            rs.save_store(store, self.path)
        self.assertEqual(self.path.read_bytes(), before)

    def test_one_bad_scene_does_not_discard_the_others(self):
        good = rs.scene_to_dict(scene(id="s2", name="Good", used=4))
        self.path.write_text(json.dumps({"version": 1, "current": "s1", "scenes": [
            {"id": "s1"}, "junk", {"id": "s3", "name": "Bad", "sampler": {"on": True, "a": {"font": 7}}}, good]}))
        store = rs.load_store(self.path)
        self.assertEqual([s.id for s in store.scenes], ["s2"])
        self.assertIsNone(store.current, "the current scene was the bad one")
        self.assertEqual(store.next_use, 5, "the counter never reuses a value")

    def test_a_skipped_scene_keeps_the_whole_file_aside_before_the_next_save(self):
        """One scene that does not parse is skipped, but the store stays
        writable: the next save (a tap, a rename) would drop it for good. The
        whole file is copied aside first, as for a corrupt file."""
        good = rs.scene_to_dict(scene(id="s1", name="Good", used=1))
        bad = dict(good, id="s2", name="   ")  # one field off
        dup = dict(good, name="Twin")  # a second s1: also dropped on save
        for label, entries in (("does not parse", [good, bad]), ("duplicate id", [good, dup])):
            with self.subTest(label):
                for old in self.path.parent.iterdir():
                    old.unlink()
                self.path.write_text(json.dumps({"version": 1, "current": None, "next_use": 3,
                                                 "scenes": entries}))
                before = self.path.read_bytes()
                with mock.patch("builtins.print") as printed:
                    store = rs.load_store(self.path)
                self.assertFalse(store.read_only, "still writable")
                self.assertEqual([s.id for s in store.scenes], ["s1"])
                rs.save_store(store, self.path)
                aside = [p for p in self.path.parent.iterdir() if p.name.startswith("scenes.json.corrupt-")]
                self.assertEqual(len(aside), 1, "the whole file kept aside")
                self.assertEqual(aside[0].read_bytes(), before)
                self.assertTrue(any("Warning" in str(c) for c in printed.call_args_list), "a warning is logged")

    def test_a_clean_file_is_not_set_aside(self):
        self.path.write_text(json.dumps({"version": 1, "scenes": [rs.scene_to_dict(scene())]}))
        rs.load_store(self.path)
        self.assertEqual([p.name for p in self.path.parent.iterdir()], ["scenes.json"])

    def test_the_file_is_written_atomically(self):
        with mock.patch("patch_browser.rack_scenes.atomic_write_json") as write:
            rs.save_store(rs.SceneStore(), self.path)
        write.assert_called_once()

    def test_mpe_scenes_file_overrides_the_path(self):
        with mock.patch.dict(os.environ, {rs.SCENES_FILE_ENV: str(self.path)}):
            self.assertEqual(rs.scenes_path(), self.path)
        with mock.patch.dict(os.environ, {rs.SCENES_FILE_ENV: ""}):
            self.assertEqual(rs.scenes_path().name, ".patch_browser_scenes.json")

    def test_new_ids_are_never_reused(self):
        store = rs.SceneStore([scene(id="s3"), scene(id="s9")])
        self.assertEqual(store.new_id(), "s10")
        self.assertEqual(rs.SceneStore().new_id(), "s1")


class Names(unittest.TestCase):
    def test_auto_name_is_the_first_of_what_plays_and_a_count(self):
        self.assertEqual(rs.auto_name(state()), "Bass Ocarina +1")
        self.assertEqual(rs.auto_name(state(b=PIANO)), "Bass Ocarina +2")
        self.assertEqual(rs.auto_name(state(surge=None, b=PIANO)), "Jazz Kit +1", "slot order: A before B")
        self.assertEqual(rs.auto_name(state(sampler_on=False)), "Bass Ocarina", "the Sampler off adds nothing")
        self.assertEqual(rs.auto_name(state(surge=None, a=None)), rs.FALLBACK_NAME)

    def test_a_taken_name_gets_a_number(self):
        self.assertEqual(rs.unique_name("Bass", []), "Bass")
        self.assertEqual(rs.unique_name("Bass", ["Bass"]), "Bass (2)")
        self.assertEqual(rs.unique_name("Bass", ["Bass", "Bass (2)"]), "Bass (3)")
        self.assertEqual(rs.unique_name("Bass +2", ["Bass +2"]), "Bass +2 (2)")

    def test_mru_sorts_by_use_highest_first(self):
        scenes = [scene(id="a", used=2), scene(id="b", used=9), scene(id="c", used=5)]
        self.assertEqual([s.id for s in rs.mru(scenes)], ["b", "c", "a"])


class Matches(unittest.TestCase):
    def test_the_same_state_matches(self):
        self.assertTrue(rs.matches(scene(), state()))

    def test_a_different_b_program_does_not(self):
        sc = scene(state(b=PIANO))
        self.assertFalse(rs.matches(sc, state(b=rs.SlotPreset(PIANO.font, 0, 1, "Bright"))))

    def test_a_layer_flag_flipped_on_a_named_device_does_not(self):
        self.assertFalse(rs.matches(scene(), state(multi={})))
        self.assertFalse(rs.matches(scene(), state(multi={"Launchkey 49": True, "Seaboard RISE 2": True})))

    def test_a_route_change_on_a_named_device_does_not(self):
        self.assertFalse(rs.matches(scene(), state(routes={"Seaboard RISE 2": ("sampler_a",),
                                                           "Launchkey 49": ("sampler_a", "sampler_b")})))

    def test_a_route_change_on_a_device_the_scene_does_not_name_does(self):
        st = state(routes={**state().routes, "New Pad": ("sampler_b",)}, multi={"Launchkey 49": True, "New Pad": True})
        self.assertTrue(rs.matches(scene(), st))

    def test_fader_values_are_not_part_of_the_state(self):
        # A fader is per patch, not in the state at all: the same patch with
        # another Norm or FX value is the same state, so the scene still matches.
        fields = {f for f in rs.SceneState.__dataclass_fields__}
        self.assertEqual(fields, {"surge", "sampler_on", "a", "b", "routes", "multi"})
        self.assertTrue(rs.matches(scene(), state()))

    def test_the_sampler_off_ignores_a_and_b(self):
        sc = scene(state(sampler_on=False, a=None, b=None))
        self.assertTrue(rs.matches(sc, state(sampler_on=False, a=PIANO, b=JAZZ)))
        self.assertFalse(rs.matches(sc, state(sampler_on=True)), "on versus off is a change")

    def test_a_different_surge_patch_does_not(self):
        self.assertFalse(rs.matches(scene(), state(surge=rs.SurgePatch("/patches/Other.fxp"))))
        self.assertFalse(rs.matches(scene(), state(surge=None)))

    def test_a_scene_saved_with_no_surge_patch_asks_nothing_of_surge(self):
        # Loading it leaves Surge as it is, so the dot must not come on at once.
        sc = scene(state(surge=None))
        self.assertTrue(rs.matches(sc, state()))
        self.assertTrue(rs.matches(sc, state(surge=None)))

    def test_a_legacy_sampler_route_is_the_same_as_sampler_a(self):
        sc = scene(state(routes={"Seaboard RISE 2": ("sampler_a",)}, multi={}))
        self.assertTrue(rs.matches(sc, state(routes={"Seaboard RISE 2": ("sampler",)}, multi={})))

    def test_an_empty_slot_against_a_preset_does_not(self):
        self.assertFalse(rs.matches(scene(), state(a=None)))
        self.assertFalse(rs.matches(scene(), state(b=PIANO)))


if __name__ == "__main__":
    unittest.main()
