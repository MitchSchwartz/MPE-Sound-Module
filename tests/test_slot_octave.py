"""Each slot's Oct in the UI: a stepped fader right after Effect on the Patch
screen and the open Rack card (not on a collapsed card), the live file the router reads, the scene that
stores it, and the patch swap that puts it back to 0 (`patch_browser.rack_octave`).

The router's side is `tests.test_slot_octave_router`."""

from __future__ import annotations

import importlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests.fake_pygame import install_fake_pygame

install_fake_pygame()

from patch_browser import engine_slots as es  # noqa: E402
from patch_browser import rack_scenes as rs  # noqa: E402
from tests import test_rack_faders as trf  # noqa: E402
from tests import test_rack_scenes_dot as trsd  # noqa: E402
from tests import test_sampler_controls as tsc  # noqa: E402
from tests import test_stage_gain as tsg  # noqa: E402
from patch_browser.mixer_controls import SlotView, mixer_control_by_id  # noqa: E402
from tests.test_fader_lift_rollback import patch_clock, send  # noqa: E402
from tests.test_rack_home import center  # noqa: E402

LEAD = "/p/Lead.fxp"


def ro():
    """`rack_octave`, imported when a test runs (so each test fails on its own
    where the module does not exist)."""
    return importlib.import_module("patch_browser.rack_octave")


def step(b, engine, delta):
    """Move a slot's Oct by `delta` through its fader's control, as a drag does."""
    view = SlotView(b, engine)
    control = mixer_control_by_id(view, "octave")
    control.write(view, control.read(view) + delta, persist=False)
    control.persist(view)


def octave_file() -> dict:
    path = ro().octave_path()
    return json.loads(path.read_text()) if path.exists() else {}


class Range(unittest.TestCase):
    def test_the_range_is_three_octaves_each_way_and_one_constant(self):
        m = ro()
        self.assertEqual((m.OCTAVE_MIN, m.OCTAVE_MAX), (-m.OCTAVE_RANGE, m.OCTAVE_RANGE))
        self.assertEqual(m.OCTAVE_RANGE, 3)

    def test_a_value_read_from_a_file_is_held_to_the_range(self):
        m = ro()
        self.assertEqual([m.clamp_octave(v) for v in (7, -9, 2, 1.0, 1.5, "2", None, True)], [3, -3, 2, 1, 0, 0, 0, 0])

    def test_the_value_reads_with_a_sign_and_a_real_minus(self):
        self.assertEqual([ro().format_octave(v) for v in (0, 1, -2, 3)], ["0", "+1", "−2", "+3"])

    def test_the_live_file_survives_a_restart_and_is_clamped_when_read(self):
        m = ro()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "oct.json"
            live = m.SlotOctaves(path)
            live.set("surge", 2, LEAD)
            live.set("sampler", -1, "/f/Big.sf2@0:32")
            again = m.SlotOctaves(path)
            self.assertEqual((again.get("surge"), again.get("sampler"), again.get("sampler_b")), (2, -1, 0))
            self.assertEqual(m.target_octaves(path), {"surge": 2, "sampler_a": -1})
            path.write_text(json.dumps({"version": 1, "slots": {"surge": {"octave": 12, "patch": LEAD}}}))
            self.assertEqual(m.SlotOctaves(path).get("surge"), 3)
            self.assertEqual(m.target_octaves(path), {"surge": 3})
            path.write_text("{not json")
            self.assertEqual(m.SlotOctaves(path).get("surge"), 0)


class RouterFile(unittest.TestCase):
    def test_a_second_write_in_the_same_mtime_tick_is_still_seen(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "oct.json"
            live = ro().SlotOctaves(path)
            live.set("surge", 1, "/p/A.fxp")
            tick = path.stat().st_mtime_ns
            router = ro().OctaveFile(path)
            self.assertEqual(router.get("surge"), 1)
            live.clear_unless("surge", "/p/B.fxp")
            os.utime(path, ns=(tick + 1000, tick + 1000))
            self.assertTrue(router.refresh())
            self.assertEqual(router.get("surge"), 0)
            live.set("surge", 1, "/p/B.fxp")
            os.utime(path, ns=(tick + 1000, tick + 1000))  # the same coarse tick
            self.assertTrue(router.refresh())
            self.assertEqual(router.get("surge"), 1)


class Shifter(unittest.TestCase):
    """The router's bookkeeping alone: keyed by what the controller sent."""

    def test_note_off_and_aftertouch_use_the_note_ons_shift(self):
        s = ro().OctaveShifter()
        self.assertEqual(s.apply("k", "surge", [0x90, 60, 100], 1), [[0x90, 72, 100]])
        self.assertEqual(s.apply("k", "surge", [0xA0, 60, 40], -3), [[0xA0, 72, 40]])
        self.assertEqual(s.apply("k", "surge", [0x80, 60, 0], -3), [[0x80, 72, 0]])
        self.assertEqual(s.held_count(), 0)
        self.assertEqual(s.apply("k", "surge", [0x90, 60, 100], -3), [[0x90, 24, 100]])

    def test_each_target_and_channel_is_its_own_note(self):
        s = ro().OctaveShifter()
        s.apply("k", "surge", [0x90, 60, 100], 1)
        s.apply("k", "sampler_a", [0x90, 60, 100], 0)
        s.apply("k", "surge", [0x91, 60, 100], -1)
        self.assertEqual(s.apply("k", "surge", [0x80, 60, 0], 0), [[0x80, 72, 0]])
        self.assertEqual(s.apply("k", "sampler_a", [0x80, 60, 0], 2), [[0x80, 60, 0]])
        self.assertEqual(s.apply("k", "surge", [0x81, 60, 0], 0), [[0x81, 48, 0]])

    def test_two_devices_holding_one_note_keep_separate_records(self):
        s = ro().OctaveShifter()
        s.apply("Keys", "surge", [0x90, 60, 100], 0)
        s.apply("Pads", "surge", [0x90, 60, 100], 1)
        self.assertEqual(s.apply("Keys", "surge", [0x80, 60, 0], 2), [[0x80, 60, 0]])
        self.assertEqual(s.apply("Pads", "surge", [0x80, 60, 0], 2), [[0x80, 72, 0]])

    def test_a_retrigger_after_a_step_ends_the_old_note_first(self):
        s = ro().OctaveShifter()
        self.assertEqual(s.apply("k", "surge", [0x91, 60, 100], 0), [[0x91, 60, 100]])
        self.assertEqual(s.apply("k", "surge", [0x91, 60, 90], 1), [[0x81, 60, 0], [0x91, 72, 90]])
        self.assertEqual(s.apply("k", "surge", [0x81, 60, 0], 1), [[0x81, 72, 0]])
        self.assertEqual(s.held_count(), 0)

    def test_a_retrigger_at_the_same_shift_is_just_the_note_on(self):
        s = ro().OctaveShifter()
        s.apply("k", "surge", [0x90, 60, 100], 1)
        self.assertEqual(s.apply("k", "surge", [0x90, 60, 100], 1), [[0x90, 72, 100]])

    def test_a_retrigger_of_a_note_that_was_never_sent_sends_no_off(self):
        s = ro().OctaveShifter()
        self.assertEqual(s.apply("k", "surge", [0x90, 30, 100], -3), [])
        self.assertEqual(s.apply("k", "surge", [0x90, 30, 100], 0), [[0x90, 30, 100]])

    def test_out_of_range_is_dropped_on_off_and_aftertouch(self):
        s = ro().OctaveShifter()
        for msg in ([0x90, 35, 100], [0xA0, 35, 9], [0x80, 35, 0]):
            self.assertEqual(s.apply("k", "sampler_b", msg, -3), [], msg)
        for msg in ([0x90, 92, 100], [0x80, 92, 0]):
            self.assertEqual(s.apply("k", "sampler_b", msg, 3), [], msg)

    def test_the_range_ends_themselves_are_sent(self):
        s = ro().OctaveShifter()
        self.assertEqual(s.apply("k", "sampler_b", [0x90, 36, 1], -3), [[0x90, 0, 1]])
        self.assertEqual(s.apply("k", "sampler_b", [0x80, 36, 0], 0), [[0x80, 0, 0]])
        self.assertEqual(s.apply("k", "surge", [0x90, 91, 1], 3), [[0x90, 127, 1]])
        self.assertEqual(s.apply("k", "surge", [0x80, 91, 0], 0), [[0x80, 127, 0]])
        self.assertEqual(s.apply("k", "surge", [0x90, 115, 1], 1), [[0x90, 127, 1]])
        self.assertEqual(s.apply("k", "surge", [0x90, 12, 1], -1), [[0x90, 0, 1]])

    def stale_case(self, s, end):
        s.apply("kbd", "surge", [0x90, 60, 100], 0)
        end(s)
        self.assertEqual(s.apply("kbd", "surge", [0x90, 48, 100], 1), [[0x90, 60, 100]])
        self.assertEqual(s.apply("kbd", "surge", [0x90, 60, 100], 1), [[0x90, 72, 100]], "no off at 60")

    def test_an_ended_record_sends_no_off_ahead_of_the_next_note(self):
        cases = {
            "clear": lambda s: s.clear(),
            "end_leg": lambda s: s.end_leg("kbd", "surge"),
            "cc123": lambda s: self.assertEqual(s.apply("kbd", "surge", [0xB0, 123, 0], 1), [[0xB0, 123, 0]]),
            "cc120": lambda s: self.assertEqual(s.apply("kbd", "surge", [0xB0, 120, 0], 1), [[0xB0, 120, 0]]),
        }
        for name, end in cases.items():
            with self.subTest(name):
                self.stale_case(ro().OctaveShifter(), end)

    def test_a_dropped_records_late_off_takes_the_current_oct(self):
        s = ro().OctaveShifter()
        s.apply("kbd", "surge", [0x90, 60, 100], 1)
        s.end_leg("kbd", "surge")
        self.assertEqual(s.held_count(), 0)
        self.assertEqual(s.apply("kbd", "surge", [0x80, 60, 0], 0), [[0x80, 60, 0]], "Oct 0: as it came in")

    def test_ending_touches_only_its_own_port_leg_and_channel(self):
        s = ro().OctaveShifter()
        for port, target, status in (("kbd", "surge", 0x90), ("kbd", "surge", 0x91),
                                     ("kbd", "sampler_a", 0x90), ("pads", "surge", 0x90)):
            s.apply(port, target, [status, 60, 100], 1)
        s.apply("kbd", "surge", [0xB0, 123, 0], 0)  # channel 1 of kbd's Surge leg only
        self.assertEqual(s.apply("kbd", "surge", [0x80, 60, 0], 0), [[0x80, 60, 0]], "dropped")
        self.assertEqual(s.apply("kbd", "surge", [0x81, 60, 0], 0), [[0x81, 72, 0]])
        s.end_leg("kbd", "sampler_a")
        self.assertEqual(s.apply("kbd", "sampler_a", [0x80, 60, 0], 0), [[0x80, 60, 0]], "dropped")
        self.assertEqual(s.apply("pads", "surge", [0x80, 60, 0], 0), [[0x80, 72, 0]])

    def test_other_messages_pass_untouched(self):
        s = ro().OctaveShifter()
        for msg in ([0xE0, 0, 64], [0xD0, 50], [0xB0, 74, 3], [0xF8], [0xC0, 4]):
            self.assertEqual(s.apply("k", "surge", list(msg), 3), [msg])


class SceneRecord(unittest.TestCase):
    STATE = dict(sampler_on=True, routes={}, multi={})

    def state(self, surge=0, a=0):
        return rs.SceneState(surge=rs.SurgePatch(LEAD, None, "Lead", "X", None, surge),
                             a=rs.SlotPreset("/f/Big.sf2", 0, 32, "Deep Bass", None, a), **self.STATE)

    def test_a_scene_keeps_each_slots_oct_and_an_old_scene_is_at_zero(self):
        scene = rs.RackScene("s1", "One", self.state(-2, 3))
        raw = rs.scene_to_dict(scene)
        self.assertEqual((raw["surge"]["octave"], raw["sampler"]["a"]["octave"]), (-2, 3))
        self.assertEqual(rs.scene_from_dict(raw), scene)
        raw["surge"].pop("octave")
        raw["sampler"]["a"].pop("octave")
        old = rs.scene_from_dict(raw).state
        self.assertEqual((old.surge.octave, old.a.octave), (0, 0))

    def test_a_scene_file_value_out_of_range_is_held_to_it(self):
        raw = rs.scene_to_dict(rs.RackScene("s1", "One", self.state()))
        raw["surge"]["octave"], raw["sampler"]["a"]["octave"] = 9, -5
        state = rs.scene_from_dict(raw).state
        self.assertEqual((state.surge.octave, state.a.octave), (3, -3))

    def test_the_compare_takes_oct_exactly(self):
        scene = rs.RackScene("s1", "One", self.state(1, -1))
        self.assertTrue(rs.matches(scene, self.state(1, -1)))
        self.assertFalse(rs.matches(scene, self.state(0, -1)))
        self.assertFalse(rs.matches(scene, self.state(1, 0)))


class SceneOctave(trsd._DotCase):
    """Acceptance 5 and 6: Oct is part of the scene."""

    def test_stepping_oct_shows_the_dot_and_overwriting_clears_it_and_stores_it(self):
        b, scene = self.loaded()
        self.assertFalse(b.scene_modified)
        step(b, "surge", +1)
        self.settle(b)
        self.assertTrue(b.scene_modified, "an Oct step marks the scene modified")
        saved = b._overwrite_scene(b.scene_store.get(scene.id))
        self.assertFalse(b.scene_modified)
        self.assertEqual(saved.state.surge.octave, 1)
        self.assertEqual(rs.load_store().get(scene.id).state.surge.octave, 1, "written")
        self.settle(b)
        self.assertFalse(b.scene_modified)

    def test_after_a_restart_the_oct_is_still_applied_and_there_is_no_dot(self):
        b, scene = self.loaded()
        step(b, "surge", +1)
        step(b, "sampler", -1)
        b._overwrite_scene(b.scene_store.get(scene.id))
        self.assertEqual(ro().target_octaves(), {"surge": 1, "sampler_a": -1}, "what the router reads")
        info = dict(b.surge_session.loaded_patch_info)
        again = self.sampler_browser()  # the UI restarted: every file read afresh, none rewritten
        again.surge_session.mark_loaded(info)  # the boot restore
        self.settle(again)
        self.assertEqual((again._slot_octave("surge"), again._slot_octave("sampler")), (1, -1))
        self.assertEqual(ro().target_octaves(), {"surge": 1, "sampler_a": -1})
        self.assertFalse(again.scene_modified)

    def test_loading_another_scene_and_back_brings_the_oct_back(self):
        b, scene = self.loaded()
        step(b, "surge", -1)
        step(b, "sampler", +1)
        step(b, "sampler", +1)
        mine = b._overwrite_scene(b.scene_store.get(scene.id))
        other = rs.RackScene("s2", "Two", self.scene(surge=rs.SurgePatch(str(self.kick), None, "Kick", "X"),
                                                     a=rs.SlotPreset(str(self.big), 0, 0, "Grand")).state)
        b.scene_store.put(other)
        self.assertTrue(b._apply_scene(other))
        self.settle(b)
        self.assertEqual((b._slot_octave("surge"), b._slot_octave("sampler")), (0, 0))
        self.assertTrue(b._apply_scene(b.scene_store.get(mine.id)))
        self.settle(b)
        self.assertEqual(octave_file()["slots"]["surge"]["octave"], -1)
        self.assertEqual(octave_file()["slots"]["sampler"]["octave"], 2)
        self.assertEqual(ro().target_octaves(), {"surge": -1, "sampler_a": 2})

    def test_a_scene_saved_before_oct_loads_with_every_slot_at_zero_and_no_dot(self):
        b = self.browser()
        for engine in ("surge", "sampler", "sampler_b"):
            b.slot_octaves.set(engine, 2, f"/p/{engine}")
        raw = rs.scene_to_dict(self.scene())
        raw["surge"].pop("octave", None)
        for slot in ("a", "b"):
            raw["sampler"][slot].pop("octave", None)
        old = rs.scene_from_dict(raw)
        b.scene_store.put(old)
        self.assertTrue(b._apply_scene(old))
        self.settle(b)
        self.assertEqual(ro().target_octaves(), {}, "every slot at 0")
        self.assertFalse(b.scene_modified)


class DoubleTapGoesBackToTheScene(trsd._DotCase):
    """A double-tap on Oct restores the loaded scene's Oct for that slot; with
    no scene, or one that does not hold the slot as it plays, it goes to 0."""

    def double_tap(self, b, engine):
        view = SlotView(b, engine)
        mixer_control_by_id(view, "octave").reset(view)

    def test_with_the_scene_loaded_it_goes_back_to_the_scenes_oct_and_the_dot_clears(self):
        b, scene = self.loaded()
        step(b, "surge", +1)
        b._overwrite_scene(b.scene_store.get(scene.id))  # the scene holds Surge at +1
        step(b, "surge", +1)
        self.settle(b)
        self.assertEqual(b._slot_octave("surge"), 2)
        self.assertTrue(b.scene_modified)
        self.double_tap(b, "surge")
        self.assertEqual(b._slot_octave("surge"), 1, "the scene's Oct, not 0")
        self.assertEqual(ro().target_octaves(), {"surge": 1})
        self.assertFalse(b.scene_modified, "nothing else differs: the dot goes")
        self.assertEqual(b.toast_message, "Oct back to scene")

    def test_a_sampler_slot_goes_back_to_its_own_saved_oct(self):
        b, scene = self.loaded()
        step(b, "sampler", -1)
        b._overwrite_scene(b.scene_store.get(scene.id))
        step(b, "sampler", +1)
        step(b, "sampler", +1)
        self.double_tap(b, "sampler")
        self.assertEqual(b._slot_octave("sampler"), -1)

    def test_with_no_scene_loaded_it_goes_to_zero(self):
        b = self.browser()
        self.settle(b)
        step(b, "surge", +1)
        self.double_tap(b, "surge")
        self.assertEqual(b._slot_octave("surge"), 0)
        self.assertEqual(b.toast_message, "Oct reset to 0")

    def test_a_slot_playing_another_patch_than_the_scenes_goes_to_zero(self):
        b, scene = self.loaded()
        step(b, "surge", +1)
        b._overwrite_scene(b.scene_store.get(scene.id))
        b._load_surge_patch(self.surge_row(self.kick))  # not the scene's patch
        self.settle(b)
        step(b, "surge", -1)
        self.double_tap(b, "surge")
        self.assertEqual(b._slot_octave("surge"), 0)


class SurgeSwap(unittest.TestCase):
    """Acceptance 7, Surge: the real loader's patch swap."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        store = tsg.write_store(self._tmp.name, {"Lead": {"gain_db": 0.0, "cal_path": tsg.CAL},
                                                 "Pad": {"gain_db": 0.0, "cal_path": tsg.CAL}})
        self.loader, _line = tsg.make_loader(store)
        self.octaves = ro().SlotOctaves(Path(self._tmp.name) / "oct.json")
        self.loader.slot_octaves = self.octaves

    def test_another_patch_plays_at_zero_and_the_same_patch_keeps_its_oct(self):
        tsg.load(self.loader, "Lead")
        self.octaves.set("surge", 1, LEAD)
        tsg.load(self.loader, "Lead")
        self.assertEqual(self.octaves.get("surge"), 1, "the same patch reloaded keeps it")
        tsg.load(self.loader, "Pad")
        self.assertEqual(self.octaves.get("surge"), 0)
        self.assertEqual(ro().target_octaves(self.octaves.path), {}, "the router reads 0")


class SamplerSwap(tsc.Case):
    """Acceptance 7, a Sampler slot: another preset tapped."""

    def test_another_preset_plays_at_zero_and_the_same_preset_keeps_its_oct(self):
        b = self.on_sampler()
        step(b, "sampler", +1)
        with mock.patch.object(es, "restart_sampler", return_value=True):
            b._select_nav_index(self.row(b, "Deep Bass"))
        self.assertEqual(b._slot_octave("sampler"), 1, "the same preset keeps it")
        with mock.patch.object(es, "restart_sampler", return_value=True):
            b._select_nav_index(self.row(b, "Prog 2"))
        self.assertEqual(b._slot_octave("sampler"), 0)
        self.assertEqual(ro().target_octaves(), {})

    def test_the_patch_screen_has_the_oct_fader_right_after_effect(self):
        b = self.on_sampler()
        self.assertEqual(self.ids(b)[:4], ["level", "patch_mod", "effect", "octave"])
        octave = self.channel(b, "octave")
        self.assertEqual(b._mixer_channel_label(octave), "Oct")
        with mock.patch.object(b.providers["sampler"], "level_patch_id", return_value=None):
            b._layout()
            self.assertNotIn("octave", self.ids(b), "no patch, no Oct")


def step_px(b, ch) -> float:
    """The handle's travel between two neighbouring steps."""
    return b._value_to_track_y(ch, 0) - b._value_to_track_y(ch, 1)


class Slider(trf._FadersCase):
    """Oct on the open Rack card (the Patch screen's pane): a stepped fader that
    follows every fader's touch rules. The collapsed cards do not show it."""

    PATHS = ("pygame", "evdev")

    def pane(self, b, engine, channel_id):
        """The open card's fader, opening `engine`'s card first."""
        if b.rack_expanded != engine:
            b._expand_slot(engine)
        return next(c for c in b.mixer_channels if c.engine == engine and c.channel_id == channel_id)

    def oct(self, b, engine):
        return self.pane(b, engine, "octave")

    def drag(self, path, b, ch, moves, clock=None):
        """Press on the handle, move by each of `moves` px (up is negative),
        reports 0.1 s apart, and lift. Returns the Oct seen after each move."""
        clock = clock or patch_clock(self)
        x, y0 = ch.column_rect.centerx, round(b._value_to_track_y(ch, b._mixer_value(ch)))
        send(path, b, clock, "down", (x, y0), 0.0)
        seen, at = [], 0.0
        for dy in moves:
            at += 0.1
            send(path, b, clock, "motion", (x, round(y0 + dy)), at)
            seen.append(b._slot_octave(ch.engine))
        send(path, b, clock, "up", (x, round(y0 + moves[-1])), at + 0.2)
        return seen

    def test_a_collapsed_card_shows_level_mod_and_fx_only(self):
        b = self.rack()
        for engine in trf.ENGINES:
            row = sorted((c for c in b.rack_channels if c.engine == engine), key=lambda c: c.column_rect.x)
            self.assertEqual([c.channel_id for c in row], ["level", "patch_mod", "effect"], engine)

    def test_the_open_card_has_oct_right_after_fx_inside_the_card(self):
        b = self.rack()
        for engine in trf.ENGINES:
            ch = self.oct(b, engine)
            card = b.rack_expanded_card
            row = sorted(b.mixer_channels, key=lambda c: c.column_rect.x)
            ids = [c.channel_id for c in row]
            self.assertEqual(ids[:4], ["level", "patch_mod", "effect", "octave"], engine)
            for left, right in zip(row, row[1:]):
                self.assertTrue(left.column_rect.right <= right.column_rect.x, (engine, left.channel_id))
            self.assertTrue(card.rect.x <= row[0].column_rect.x and row[-1].column_rect.right <= card.rect.right)
            self.assertEqual(b._mixer_channel_label(ch), "Oct")

    def test_a_press_never_changes_it(self):
        for path in self.PATHS:
            b = self.rack()
            ch = self.oct(b, "surge")
            for y in (ch.track_rect.y + 4, ch.track_rect.bottom - 4):  # far from the handle
                self.touch(path, b, (ch.column_rect.centerx, y))
                self.assertEqual(b._slot_octave("surge"), 0, (path, y))
            self.assertEqual(ro().target_octaves(), {}, path)

    def test_a_drag_moves_it_in_whole_octaves_and_writes_each_step_at_once(self):
        for path in self.PATHS:
            b = self.rack()
            ch = self.oct(b, "sampler")
            s = step_px(b, ch)
            self.assertGreater(s, 10)
            clock = patch_clock(self)
            x, y0 = ch.column_rect.centerx, round(b._value_to_track_y(ch, 0))
            send(path, b, clock, "down", (x, y0), 0.0)
            send(path, b, clock, "motion", (x, round(y0 - 0.4 * s)), 0.1)
            self.assertEqual(b._slot_octave("sampler"), 0, "less than half a step: still 0")
            send(path, b, clock, "motion", (x, round(y0 - 1.4 * s)), 0.2)
            self.assertEqual(b._slot_octave("sampler"), 1)
            self.assertEqual(ro().target_octaves(), {"sampler_a": 1}, "the router's file, mid-drag")
            send(path, b, clock, "motion", (x, round(y0 + 2.4 * s)), 0.3)
            self.assertEqual(b._slot_octave("sampler"), -2)
            self.assertEqual(b._mixer_value(ch), -2)
            self.assertEqual(b._value_to_handle_y(ch, b._mixer_value(ch)), b._value_to_handle_y(ch, -2),
                             "the handle rests on the step, not under the finger")
            send(path, b, clock, "up", (x, round(y0 + 2.4 * s)), 0.5)
            self.assertEqual(b._slot_octave("sampler"), -2, path)
            self.assertEqual(ro().target_octaves(), {"sampler_a": -2}, path)
            self.assertEqual(octave_file()["slots"]["sampler"]["octave"], -2)
            ro().SlotOctaves.default().set("sampler", 0, b.providers["sampler"].level_patch_id())

    def test_it_stops_at_the_range_ends(self):
        b = self.rack()
        ch = self.oct(b, "surge")
        self.drag("pygame", b, ch, [-ch.track_rect.h * 2])
        self.assertEqual(b._slot_octave("surge"), 3)
        self.drag("pygame", b, self.oct(b, "surge"), [ch.track_rect.h * 2])
        self.assertEqual(b._slot_octave("surge"), -3)

    def test_each_card_moves_its_own_slot(self):
        b = self.rack()
        s = step_px(b, self.oct(b, "sampler_b"))
        self.drag("pygame", b, self.oct(b, "sampler_b"), [-1.2 * s])
        self.drag("pygame", b, self.oct(b, "surge"), [1.2 * s])
        self.assertEqual([b._slot_octave(e) for e in trf.ENGINES], [-1, 0, 1])
        self.assertEqual(ro().target_octaves(), {"surge": -1, "sampler_b": 1})

    def test_the_lifts_drift_over_a_step_boundary_is_rolled_back(self):
        for path in self.PATHS:
            b = self.rack()
            ch = self.oct(b, "surge")
            s = step_px(b, ch)
            clock = patch_clock(self)
            x, y0 = ch.column_rect.centerx, round(b._value_to_track_y(ch, 0))
            settled = round(y0 - 1.5 * s) + 2  # just short of the boundary to +2
            send(path, b, clock, "down", (x, y0), 0.0)
            send(path, b, clock, "motion", (x, settled), 0.2)
            self.assertEqual(b._slot_octave("surge"), 1)
            send(path, b, clock, "motion", (x, settled - 3), 1.5)  # the lift's drift, over it
            self.assertEqual(b._slot_octave("surge"), 2)
            send(path, b, clock, "up", (x, settled - 3), 1.53)
            self.assertEqual(b._slot_octave("surge"), 1, path)
            self.assertEqual(ro().target_octaves(), {"surge": 1}, path)
            ro().SlotOctaves.default().set("surge", 0, b.providers["surge"].level_patch_id())

    def test_a_double_tap_resets_it_to_zero(self):
        for path in self.PATHS:
            b = self.rack()
            step(b, "sampler", -1)
            step(b, "sampler", -1)
            ch = self.oct(b, "sampler")
            pos = (ch.column_rect.centerx, ch.track_rect.y + 6)
            self.touch(path, b, pos)
            self.assertEqual(b._slot_octave("sampler"), -2, "one tap: nothing")
            self.touch(path, b, pos)
            self.assertEqual(b._slot_octave("sampler"), 0, path)
            self.assertEqual(ro().target_octaves(), {}, path)

    def test_an_empty_slot_shows_no_oct(self):
        b = self.rack()
        self.oct(b, "sampler_b")
        with mock.patch.object(b.providers["sampler_b"], "level_patch_id", return_value=None):
            b._layout()
            self.assertNotIn(("sampler_b", "octave"), [c.key for c in b.mixer_channels])
            self.assertIsNone(b._slot_octave("sampler_b"))
        b._layout()
        self.assertIn(("sampler_b", "octave"), [c.key for c in b.mixer_channels])

    def test_the_value_and_label_are_drawn_under_it(self):
        b = self.rack()
        step(b, "sampler", -1)
        step(b, "sampler", -1)
        seen = []
        real = b.font_sm.render
        with mock.patch.object(b.font_sm, "render", side_effect=lambda t, *a: seen.append(t) or real(t, *a)):
            b._draw_vertical_fader(self.oct(b, "sampler"))
        self.assertEqual(seen, ["−2", "Oct"])

    def test_in_soft_it_has_no_fill_and_level_keeps_its_own(self):
        from patch_browser import soft_skin, ui_theme

        b = self.rack()
        b.theme_mode = ui_theme.THEME_MODE_SOFT
        b.theme = ui_theme.theme_for_mode(b.theme_mode)
        b._layout()
        with mock.patch.object(soft_skin, "draw_fader_fill", return_value=(0, 0, 0, 0)) as fill:
            b._draw_vertical_fader(self.oct(b, "surge"))
        fill.assert_not_called()
        with mock.patch.object(soft_skin, "draw_fader_fill", return_value=(0, 0, 0, 0)) as fill:
            b._draw_vertical_fader(self.pane(b, "surge", "level"))
        fill.assert_called_once()

    def test_each_step_is_etched_beside_the_track_never_across_it(self):
        """Mitch 2026-12-08: the marks only on the side of the track, looking
        like a control panel's etches (a dark groove lit from the top left)."""
        import pygame

        from patch_browser import ui_theme

        for mode in (ui_theme.THEME_MODE_STANDARD, ui_theme.THEME_MODE_SOFT):
            with self.subTest(mode=mode):
                b = self.rack()
                b.theme_mode = mode
                b.theme = ui_theme.theme_for_mode(mode)
                b._layout()
                ch = self.oct(b, "surge")
                lines = []
                with mock.patch.object(pygame.draw, "line", side_effect=lambda *a, **k: lines.append(a)):
                    b._draw_vertical_fader(ch)
                track = ch.track_rect
                flat = [a for a in lines if a[2][1] == a[3][1] and a[4:5] == (1,)]  # not the handle's 2 px line
                self.assertFalse([a for a in flat if a[2][0] < track.right and a[3][0] >= track.x],
                                 "no mark crosses the track")
                want = sorted(round(b._value_to_track_y(ch, v)) for v in range(-3, 4))
                left = {a[2][1]: a[3][0] - a[2][0] for a in flat if a[3][0] < track.x and a[2][1] in want}
                right = {a[2][1] for a in flat if a[2][0] >= track.right and a[2][1] in want}
                self.assertEqual(sorted(left), want, "a mark left of the track at each step")
                self.assertEqual(sorted(right), want, "and one right of it")
                centre = left[want[3]]
                self.assertTrue(all(centre > w for y, w in left.items() if y != want[3]), "0 is longer")
                if mode == ui_theme.THEME_MODE_SOFT:
                    groove = {a[2][1] - 1 for a in flat if a[3][0] < track.x and a[2][1] - 1 in want}
                    self.assertEqual(sorted(groove), want, "each groove is 2 px deep")
                    lit = {a[2][1] - 2 for a in flat if a[3][0] < track.x and a[2][1] - 2 in want}
                    self.assertEqual(sorted(lit), want, "each etch has its lit lower edge")
                    self.assertTrue(all(w >= 7 for w in left.values()), "long enough to read at arm's length")
                level = []
                with mock.patch.object(pygame.draw, "line", side_effect=lambda *a, **k: level.append(a)):
                    b._draw_vertical_fader(self.pane(b, "surge", "level"))
                lt = self.pane(b, "surge", "level").track_rect
                self.assertFalse([a for a in level if a[2][1] == a[3][1] and a[2][0] < lt.x and a[4:5] == (1,)], "Level has none")


if __name__ == "__main__":
    unittest.main()
