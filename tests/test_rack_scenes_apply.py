"""Release 3 step 4: capture what the Rack plays, and apply a scene in the order
of decision 9 (`touch_browser_rack_scenes`), with no UI."""

from __future__ import annotations

import importlib.util
import os
import sys
import time
import types
from pathlib import Path
from unittest import mock

from tests.fake_pygame import install_fake_pygame

install_fake_pygame()

from patch_browser import engine_slots as es  # noqa: E402
from patch_browser import engine_switch  # noqa: E402
from patch_browser import font_memory as fm  # noqa: E402
from patch_browser import midi_routing as routing  # noqa: E402
from patch_browser import rack_scenes as rs  # noqa: E402
from patch_browser import touch_browser_rack_scenes as trs  # noqa: E402
from patch_browser.engine_provider import LoadWatch  # noqa: E402
from tests.sf2_builder import make_sf2  # noqa: E402
from tests.test_rack_home import _CardsCase  # noqa: E402

REPO = Path(__file__).resolve().parents[1]
PATCH_A = {"name": "Kick", "category": "Argitoth", "path": None, "stable_key": None}


class SceneCase(_CardsCase):
    """A Rack with Surge and Sampler A (and B when asked), real choice files, a
    ready marker, the routing file; the engine's process calls are mocks."""

    def setUp(self):
        super().setUp()
        self.marker = self.root / "sampler-ready"
        patcher = mock.patch.dict(os.environ, {"MPE_SAMPLER_READY_FILE": str(self.marker)})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.patches = self.root / "patches"
        self.patches.mkdir()
        self.kick = self.patches / "Kick.fxp"
        self.bass = self.patches / "Bass Ocarina.fxp"
        for p in (self.kick, self.bass):
            p.write_text("fxp")
        self.change = mock.patch.object(es, "_change_fonts", return_value=True).start()
        self.stop = mock.patch.object(es, "stop_sampler", side_effect=self._stop).start()
        self.addCleanup(mock.patch.stopall)
        self.restart = es.restart_sampler  # BarCase's mock
        self.restart.side_effect = self._start
        # Plenty of memory unless a test says otherwise.
        self.free = mock.patch.object(fm, "available_bytes", return_value=8000 * fm.MB).start()
        mock.patch.object(es, "_restart_requested_at", None).start()  # no restart pending

    def _stop(self):
        engine_switch.set_off(engine_switch.ENGINE_SAMPLER, True, path=engine_switch.OFF_FILE)
        return True

    def _start(self):
        engine_switch.set_off(engine_switch.ENGINE_SAMPLER, False, path=engine_switch.OFF_FILE)
        return True

    def browser(self, slots=3):
        b = self.rack(slots)
        b.loader.osc_enabled = True
        b.loader.load_patch.return_value = True
        b.loaded_patch_info = None
        b.surge_session.mark_loaded({"name": "Kick", "category": "Argitoth", "path": str(self.kick),
                                     "stable_key": None})
        b.surge_scanner.get_patch_by_path.return_value = None
        b.surge_scanner.get_patch_by_stable_key.return_value = None
        es._write_marker([(str(self.big), 0)] + ([(str(self.other), 4096)] if slots == 3 else []), self.marker)
        return b

    def rack(self, slots):
        if slots == 3:
            # B on another font than A, so a B change can be a font change.
            es.set_choice(self.big, preset=es.Preset(0, 0, "Grand"))
            es.set_choice(self.other, preset=es.Preset(0, 0, "Grand"), slot=es.SLOT_B)
            return super().rack(2)  # B already has its preset: three slots
        return super().rack(slots)

    def scene(self, **kw) -> rs.RackScene:
        base = dict(
            surge=rs.SurgePatch(str(self.bass), None, "Bass Ocarina", "Bass"),
            sampler_on=True,
            a=rs.SlotPreset(str(self.big), 0, 32, "Deep Bass"),
            b=rs.SlotPreset(str(self.other), 0, 1, "Solo Thing"),
            routes={"LUMI Keys BLOCK": ("sampler_a", "sampler_b"), "Seaboard": ("surge",)},
            multi={"LUMI Keys BLOCK": True},
        )
        base.update(kw)
        return rs.RackScene("s1", "One", rs.SceneState(**base))

    def files(self):
        """Every file a refused scene must leave alone, as bytes."""
        out = {}
        for path in (self.choice, es.choice_file(es.SLOT_B), self.routes, engine_switch.OFF_FILE,
                     rs.scenes_path()):
            out[str(path)] = path.read_bytes() if path.exists() else None
        return out


class Refusals(SceneCase):
    def test_the_memory_refusal_changes_nothing_and_names_the_font(self):
        b = self.browser()
        routing.set_route("Seaboard", "sampler_b")
        engine_switch.set_off(engine_switch.ENGINE_SAMPLER, False, path=engine_switch.OFF_FILE)
        salamander = self.fonts / "Salamander.sf2"
        make_sf2(salamander, [(0, 0, "Grand")])
        with open(salamander, "r+b") as f:
            f.truncate(613 * fm.MB)
        before = self.files()
        self.free.return_value = 700 * fm.MB
        scene = self.scene(a=rs.SlotPreset(str(salamander), 0, 0, "Grand"))
        self.assertFalse(b._apply_scene(scene))
        self.assertEqual(self.files(), before)
        b.loader.load_patch.assert_not_called()  # no OSC to Surge
        self.change.assert_not_called()
        self.restart.assert_not_called()
        self.assertIn("Salamander", b.toast_message)
        self.assertIsNone(b.scene_store.current)

    def test_a_tap_while_a_font_is_loading_is_refused(self):
        b = self.browser()
        b._begin_engine_load(LoadWatch("Loading Big", lambda: False, 90))
        before = self.files()
        self.assertFalse(b._apply_scene(self.scene()))
        self.assertEqual(self.files(), before)
        self.assertEqual(b.toast_message, "Still loading Big")


class Order(SceneCase):
    def test_writes_happen_in_the_order_surge_a_b_engine_routes_store(self):
        b = self.browser()
        seen = []
        real_choice, real_routes, real_store = es.set_choice, routing.set_routes, rs.save_store
        real_load = b._load_surge_patch
        with mock.patch.object(b, "_load_surge_patch", side_effect=lambda p: seen.append("surge") or real_load(p)), \
                mock.patch.object(es, "set_choice", side_effect=lambda *a, **k: seen.append(k.get("slot")) or real_choice(*a, **k)), \
                mock.patch.object(routing, "set_routes", side_effect=lambda *a, **k: seen.append("routes") or real_routes(*a, **k)), \
                mock.patch.object(rs, "save_store", side_effect=lambda *a, **k: seen.append("store") or real_store(*a, **k)):
            self.change.side_effect = lambda: seen.append("engine") or True
            # A new font for B, so the engine is asked once.
            third = make_sf2(self.fonts / "Third.sf2", [(0, 0, "Grand")])
            self.assertTrue(b._apply_scene(self.scene(b=rs.SlotPreset(str(third), 0, 0, "Grand"))))
        self.assertEqual(seen, ["surge", es.SLOT_A, es.SLOT_B, "engine", "routes", "store"])

    def test_the_same_surge_path_sends_no_patch_load(self):
        b = self.browser()
        self.assertTrue(b._apply_scene(self.scene(surge=rs.SurgePatch(str(self.kick), None, "Kick", "Argitoth"))))
        b.loader.load_patch.assert_not_called()

    def test_a_new_surge_path_is_loaded_through_the_browsers_own_load(self):
        b = self.browser()
        b._apply_scene(self.scene())
        b.loader.load_patch.assert_called_once()
        self.assertEqual(b.loader.load_patch.call_args.args[0], str(self.bass))
        self.assertEqual(b.surge_session.loaded_patch_info["path"], str(self.bass))


class Engine(SceneCase):
    def test_only_bs_preset_changes_with_both_fonts_loaded_no_swap_no_restart(self):
        b = self.browser()
        scene = self.scene(a=rs.SlotPreset(str(self.big), 0, 0, "Grand"), b=rs.SlotPreset(str(self.other), 0, 1, "Solo"))
        self.assertTrue(b._apply_scene(scene))
        self.change.assert_not_called()
        self.restart.assert_not_called()
        self.assertEqual(es.load_choice(slot=es.SLOT_B), es.Choice(self.other, 0, 1))
        self.assertIsNone(b._engine_load, "no loader toast for a program change")

    def test_the_sampler_off_and_the_scene_on_makes_one_restart_and_no_swap(self):
        b = self.browser()
        self._stop()
        b._refresh_engine_slots(force=True)
        self.assertTrue(b._apply_scene(self.scene()))
        self.assertEqual(self.restart.call_count, 1)
        self.change.assert_not_called()
        self.assertIsNotNone(b._engine_load, "the loader toast waits for the fonts")
        self.assertEqual(es.load_choice(slot=es.SLOT_A), es.Choice(self.big, 0, 32), "choices written first")

    def test_the_scene_off_stops_the_sampler_and_leaves_both_choice_files(self):
        b = self.browser()
        before = (self.choice.read_bytes(), es.choice_file(es.SLOT_B).read_bytes())
        self.assertTrue(b._apply_scene(self.scene(sampler_on=False, a=None, b=None)))
        self.stop.assert_called_once()
        self.assertEqual((self.choice.read_bytes(), es.choice_file(es.SLOT_B).read_bytes()), before)
        self.change.assert_not_called()

    def test_a_slot_saved_empty_writes_the_sentinel_for_a_and_removes_bs_file(self):
        b = self.browser()
        b._apply_scene(self.scene(a=None))
        self.assertEqual(self.choice.read_text(), f"{es.A_EMPTY}\n")
        b = self.browser()
        b._apply_scene(self.scene(b=None))
        self.assertFalse(es.choice_file(es.SLOT_B).exists())


class Missing(SceneCase):
    def test_a_missing_surge_patch_keeps_the_current_one_and_applies_the_rest(self):
        b = self.browser()
        gone = rs.SurgePatch(str(self.patches / "Gone.fxp"), "factory:Gone.fxp", "Gone Patch", "X")
        self.assertTrue(b._apply_scene(self.scene(surge=gone)))
        b.loader.load_patch.assert_not_called()
        self.assertEqual(b.surge_session.loaded_patch_info["path"], str(self.kick))
        self.assertEqual(es.load_choice(slot=es.SLOT_A), es.Choice(self.big, 0, 32))
        self.assertEqual(es.load_choice(slot=es.SLOT_B), es.Choice(self.other, 0, 1))
        self.assertEqual(routing.load_routes()["Seaboard"], ("surge",))
        self.assertIn("Gone Patch", b.toast_message)
        self.assertTrue(b.toast_message.startswith("Missing:"))

    def test_a_moved_surge_patch_is_found_by_its_stable_key(self):
        b = self.browser()
        moved = {"name": "Bass Ocarina", "category": "Bass", "path": str(self.bass), "stable_key": "factory:Bass.fxp"}
        b.surge_scanner.get_patch_by_stable_key.return_value = moved
        gone = rs.SurgePatch(str(self.patches / "old/Bass Ocarina.fxp"), "factory:Bass.fxp", "Bass Ocarina", "Bass")
        b._apply_scene(self.scene(surge=gone))
        self.assertEqual(b.loader.load_patch.call_args.args[0], str(self.bass))

    def test_a_missing_font_leaves_that_slot_as_it_is(self):
        b = self.browser()
        before = es.choice_file(es.SLOT_B).read_bytes()
        b._apply_scene(self.scene(b=rs.SlotPreset(str(self.fonts / "Gone.sf2"), 0, 0, "Jazz Kit")))
        self.assertEqual(es.choice_file(es.SLOT_B).read_bytes(), before)
        self.assertEqual(es.load_choice(slot=es.SLOT_A), es.Choice(self.big, 0, 32))
        self.assertIn("Jazz Kit font", b.toast_message)


class Roundtrip(SceneCase):
    def test_after_a_clean_apply_the_rack_matches_the_scene(self):
        for scene in (self.scene(), self.scene(b=None), self.scene(a=None),
                      self.scene(sampler_on=False, a=None, b=None)):
            with self.subTest(scene=scene.state):
                b = self.browser()
                self.assertTrue(b._apply_scene(scene))
                self.assertTrue(rs.matches(scene, b._capture_scene_state()), b._capture_scene_state())

    def test_apply_makes_the_scene_current_and_moves_it_to_the_top(self):
        b = self.browser()
        scene = self.scene()
        b.scene_store.put(scene)
        b._apply_scene(scene)
        self.assertEqual(b.scene_store.current, "s1")
        self.assertEqual(rs.load_store().current, "s1", "written to the file")
        self.assertGreater(b.scene_store.get("s1").used, 0)

    def test_capture_reads_what_plays(self):
        b = self.browser()
        routing.set_route("Seaboard", ["surge", "sampler_b"], multi=True)
        st = b._capture_scene_state()
        self.assertEqual(st.surge.path, str(self.kick))
        self.assertTrue(st.sampler_on)
        self.assertEqual((st.a.font, st.a.bank, st.a.program), (str(self.big), 0, 0))
        self.assertEqual(st.b.font, str(self.other))
        self.assertEqual(st.routes["Seaboard"], ("surge", "sampler_b"))
        self.assertEqual(st.multi, {"Seaboard": True})


def _router_module():
    with mock.patch.dict(sys.modules, {"rtmidi": types.SimpleNamespace(MidiOut=object)}):
        spec = importlib.util.spec_from_file_location("remap_scenes", REPO / "scripts" / "mpe-pressure-remap.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    return module


class UnchangedSlot(SceneCase):
    """Release 1's rule, kept by scenes: only the slot that changes is touched."""

    def test_a_scene_that_changes_only_b_sends_nothing_to_a(self):
        b = self.browser()
        router = _router_module()
        a_state = router.SlotPreset(es.SLOT_A)
        a_state.stamp = es.choice_stamp(slot=es.SLOT_A)
        a_state.preset_dirty = False
        time.sleep(0.02)  # a rewrite would move the mtime
        third = make_sf2(self.fonts / "Third.sf2", [(0, 0, "Grand")])
        scene = self.scene(a=rs.SlotPreset(str(self.big), 0, 0, "Grand"),
                           b=rs.SlotPreset(str(third), 0, 0, "Grand"))
        self.assertTrue(b._apply_scene(scene))
        fake = types.SimpleNamespace(
            _slots={es.SLOT_A: a_state}, _marker_fonts=es.marker_offsets(self.marker),
            _clock=time.monotonic, _preset_is_drum=lambda slot: False,
            _sampler_cfg=types.SimpleNamespace(drum_for=lambda slot: False),
            _slot_notes_off=lambda *a, **k: None)
        router.PressureRemapDaemon._refresh_preset(fake)
        self.assertFalse(a_state.preset_dirty, "bank select + program change sent to unchanged A")
        self.assertEqual(es.load_choice(slot=es.SLOT_B), es.Choice(third, 0, 0))

    def test_reloading_the_scene_the_rack_plays_leaves_a_choice_file_without_a_usable_preset(self):
        """Capture stores the slot's effective preset; the file may not say it
        (an old one-line file, or a preset the font no longer has). Loading the
        scene the Rack already plays must not rewrite the file: the router would
        resend bank select + program change to a slot that did not change."""
        for label, preset in (("one-line file", None), ("preset gone from the font", es.Preset(5, 99, ""))):
            with self.subTest(label):
                b = self.browser()
                es.set_choice(self.big, preset=preset, slot=es.SLOT_A)
                b._refresh_engine_slots(force=True)
                scene = rs.RackScene("s9", "Same", b._capture_scene_state())
                self.assertTrue(rs.matches(scene, b._capture_scene_state()))
                before = es.choice_stamp(slot=es.SLOT_A)
                time.sleep(0.02)  # a rewrite would move the mtime
                self.assertTrue(b._apply_scene(scene))
                self.assertEqual(es.choice_stamp(slot=es.SLOT_A), before,
                                 "A's choice file rewritten although the Rack already played the scene")


class Failures(SceneCase):
    """A failed step stops the load: no later step, the scene is not current, the
    scenes file is not written, and the toast says what failed."""

    def assert_stopped(self, b, ok, before, *, keep=()):
        self.assertFalse(ok)
        self.assertIsNone(b.scene_store.current)
        after = self.files()
        for path in (str(self.routes), str(rs.scenes_path()), *keep):
            self.assertEqual(after[path], before[path], f"{path} written after the failure")
        self.assertIn("Scene not loaded", b.toast_message)

    def test_a_failed_b_choice_write_stops_before_the_engine_and_the_routes(self):
        b = self.browser()
        before = self.files()
        real = es.set_choice

        def flaky(*a, **k):
            if k.get("slot") == es.SLOT_B:
                raise OSError(28, "No space left on device")
            return real(*a, **k)

        third = make_sf2(self.fonts / "Third.sf2", [(0, 0, "Grand")])
        with mock.patch.object(es, "set_choice", side_effect=flaky):
            ok = b._apply_scene(self.scene(b=rs.SlotPreset(str(third), 0, 0, "Grand")))
        self.assert_stopped(b, ok, before)
        self.change.assert_not_called()
        self.assertIn("Could not save the SoundFont choice", b.toast_message)

    def test_a_sampler_that_does_not_start_stops_before_the_routes(self):
        b = self.browser()
        self._stop()
        b._refresh_engine_slots(force=True)
        self.restart.side_effect = lambda: False
        before = self.files()
        self.assert_stopped(b, b._apply_scene(self.scene()), before)
        self.assertIn("Could not start the sampler", b.toast_message)

    def test_a_sampler_that_does_not_stop_stops_before_the_routes(self):
        b = self.browser()
        self.stop.side_effect = lambda: False
        before = self.files()
        self.assert_stopped(b, b._apply_scene(self.scene(sampler_on=False, a=None, b=None)), before)
        self.assertIn("Could not stop the sampler", b.toast_message)

    def test_a_failed_routes_write_does_not_make_the_scene_current(self):
        b = self.browser()
        before = self.files()
        with mock.patch.object(routing, "set_routes", side_effect=OSError(28, "full")):
            ok = b._apply_scene(self.scene())
        self.assert_stopped(b, ok, before)
        self.assertIn("controller routes", b.toast_message)

    def test_a_failed_surge_load_stops_before_any_sampler_or_route_write(self):
        b = self.browser()
        b.loader.load_patch.return_value = False  # the OSC send failed
        before = self.files()
        ok = b._apply_scene(self.scene())
        self.assert_stopped(b, ok, before, keep=(str(self.choice), str(es.choice_file(es.SLOT_B)),
                                                 str(engine_switch.OFF_FILE)))
        self.change.assert_not_called()
        self.restart.assert_not_called()
        self.assertIn("Bass Ocarina", b.toast_message)


class NoSurgeScene(SceneCase):
    def test_a_scene_saved_with_no_surge_patch_shows_no_dot_after_loading(self):
        b = self.browser()
        scene = self.scene(surge=None)
        b.scene_store.put(scene)
        self.assertTrue(b._apply_scene(scene))
        self.assertEqual(b.scene_store.current, "s1")
        self.assertFalse(b.scene_modified, "the dot is on the instant the scene loads")


class OddScenesFile(SceneCase):
    def stored(self, version):
        return {"version": version, "current": "s1", "next_use": 3, "scenes": [
            {"id": "s1", "name": "Keep me", "auto_name": True, "used": 2, "surge": None,
             "sampler": {"on": False}, "routes": {}, "multi": {}}]}

    def test_a_newer_version_file_refuses_every_save_with_a_toast(self):
        import json
        path = rs.scenes_path()
        path.write_text(json.dumps(self.stored(2)))
        before = path.read_bytes()
        b = self.browser()
        b.scene_store = rs.load_store()
        kept = b.scene_store.get("s1")
        self.assertIsNone(b._save_current_as_scene())
        self.assertEqual(b.toast_message, trs.NEWER_FILE)
        self.assertIsNone(b._overwrite_scene(kept))
        b._delete_scene("s1")
        b._open_scene_name_prompt(kept)
        b._scene_name_text = "Other"
        b._apply_scene_name_hit("scene:name:save")
        self.assertEqual(path.read_bytes(), before, "a newer version's file was written over")
        self.assertEqual([s.name for s in b.scene_store.scenes], ["Keep me"], "nothing changed in memory")

    def test_a_corrupt_file_is_kept_aside_before_the_next_save(self):
        import json
        path = rs.scenes_path()
        torn = json.dumps(self.stored(1))[:-3]
        path.write_text(torn)
        b = self.browser()  # the UI reads the store once, at start
        b._save_current_as_scene()
        aside = [p for p in path.parent.iterdir() if p.name.startswith(path.name + ".corrupt-")]
        self.assertEqual([p.read_text() for p in aside], [torn])


class MemoryOnLoad(SceneCase):
    """The memory check on load is judged, never skipped for an unknown size:
    both the arriving and the held fonts are estimated with wait=True."""

    def test_an_unparsed_sf3_that_cannot_fit_is_refused(self):
        b = self.browser()
        huge = self.fonts / "Huge.sf3"
        huge.write_bytes(b"x" * 10)
        self.free.return_value = 100 * fm.MB
        real = fm.estimate_bytes

        def est(p, wait=True):
            if Path(p).suffix == ".sf3":
                return 5000 * fm.MB if wait else None  # not parsed yet
            return real(p, wait=wait)

        before = self.files()
        with mock.patch.object(fm, "estimate_bytes", side_effect=est):
            ok = b._apply_scene(self.scene(a=rs.SlotPreset(str(huge), 0, 0, "Huge")))
        self.assertFalse(ok, "an sf3 not parsed yet went ahead with 100 MB free")
        self.assertEqual(self.files(), before)
        self.assertIn("Huge", b.toast_message)

    def test_a_held_sf3_not_parsed_yet_still_gives_its_memory_back(self):
        b = self.browser()
        held = self.fonts / "OldBig.sf3"
        held.write_bytes(b"x" * 10)
        es._write_marker([(str(held), 0)], self.marker)
        new = make_sf2(self.fonts / "New.sf2", [(0, 0, "Grand")])
        sizes = {held: 700 * fm.MB, new: 600 * fm.MB}
        self.free.return_value = 500 * fm.MB

        def cold(p, wait=True):
            if Path(p).suffix == ".sf3" and not wait:
                return None
            return sizes[Path(p)]

        with mock.patch.object(fm, "estimate_bytes", side_effect=cold):
            ok = b._apply_scene(self.scene(a=rs.SlotPreset(str(new), 0, 0, "Grand"), b=None))
        self.assertTrue(ok, f"a scene that fits was refused on a cold cache: {b.toast_message!r}")

    def test_opening_the_scenes_screen_warms_the_held_fonts_too(self):
        b = self.browser()
        seen = []
        with mock.patch.object(fm, "estimate_bytes", side_effect=lambda p, wait=True: seen.append((Path(p), wait))):
            b._open_scenes_screen()
        self.assertIn((self.big, False), seen)
        self.assertIn((self.other, False), seen)


class RestartIsBusy(SceneCase):
    """A sampler restart not finished yet (a swap failure falls back to one, or
    one the UI started) refuses a scene tap like a swap does."""

    def test_a_tap_during_a_restart_is_refused_until_the_marker_is_written(self):
        b = self.browser()
        old = time.time() - 60
        os.utime(self.marker, (old, old))  # the marker from before the restart
        with mock.patch.object(es, "_remember", return_value=True), \
                mock.patch.object(es, "_apply_background", return_value=True):
            self.assertTrue(_REAL_RESTART())
        before = self.files()
        self.assertFalse(b._apply_scene(self.scene()))
        self.assertEqual(b.toast_message, "Still loading the Sampler")
        self.assertEqual(self.files(), before)
        es._write_marker([(str(self.big), 0), (str(self.other), 4096)], self.marker)  # the engine is up
        later = time.time() + 1  # file times use a coarse clock: keep it clearly after the request
        os.utime(self.marker, (later, later))
        self.assertTrue(b._apply_scene(self.scene()))

    def test_a_tap_during_a_font_swap_is_refused_and_writes_nothing(self):
        """Decision 10: a scene tap waits for a running font swap, as for a restart."""
        b = self.browser()
        before = self.files()
        with mock.patch.object(es, "_swap_running", True):
            self.assertFalse(b._apply_scene(self.scene()))
        self.assertEqual(b.toast_message, "Still loading the Sampler")
        self.assertEqual(self.files(), before)
        self.assertIsNone(b._scene_load_busy(), "the swap is done")

    def test_a_restart_that_never_finishes_stops_counting_after_the_load_timeout(self):
        b = self.browser()
        self.marker.unlink()
        es._restart_requested_at = time.time() - es.LOAD_TIMEOUT_S - 1
        self.assertIsNone(b._scene_load_busy())
        es._restart_requested_at = time.time()
        self.assertEqual(b._scene_load_busy(), "the Sampler", "no marker yet: still starting")


_REAL_RESTART = es.restart_sampler  # before any test case mocks it
