"""Each slot's Oct in the UI: the − value + stepper on a Rack card and on the
Patch screen beside Level, the live file the router reads, the scene that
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
from tests.test_rack_home import center  # noqa: E402

LEAD = "/p/Lead.fxp"


def ro():
    """`rack_octave`, imported when a test runs (so each test fails on its own
    where the module does not exist)."""
    return importlib.import_module("patch_browser.rack_octave")


def tap_every_point_of_the_buttons(case, b, steppers, channels, touch):
    """Tap across each drawn button (every 3 px, top, middle and bottom row):
    each tap steps Oct by one or does nothing, and never moves a fader."""
    import pygame

    for stepper in steppers:
        for rect, delta in ((stepper.plus_rect, 1), (stepper.minus_rect, -1)):
            xs = list(range(rect.x, rect.right, 3)) + [rect.right - 1]
            for x in xs:
                for y in (rect.y, rect.centery, rect.bottom - 1):
                    before = [b._mixer_value(c) for c in channels()]
                    touch((x, y))
                    case.assertEqual([b._mixer_value(c) for c in channels()], before, (stepper.engine, x, y))
                    case.assertIn(b._slot_octave(stepper.engine), (0, delta), (stepper.engine, x, y))
                    b.slot_octaves.set(stepper.engine, 0, b.providers[stepper.engine].level_patch_id())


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
        self.assertTrue(b._step_octave("surge", +1))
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
        b._step_octave("surge", +1)
        b._step_octave("sampler", -1)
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
        b._step_octave("surge", -1)
        b._step_octave("sampler", +1)
        b._step_octave("sampler", +1)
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
        self.assertTrue(b._step_octave("sampler", +1))
        with mock.patch.object(es, "restart_sampler", return_value=True):
            b._select_nav_index(self.row(b, "Deep Bass"))
        self.assertEqual(b._slot_octave("sampler"), 1, "the same preset keeps it")
        with mock.patch.object(es, "restart_sampler", return_value=True):
            b._select_nav_index(self.row(b, "Prog 2"))
        self.assertEqual(b._slot_octave("sampler"), 0)
        self.assertEqual(ro().target_octaves(), {})

    def test_the_patch_screen_has_the_stepper_right_after_level(self):
        b = self.on_sampler()
        self.assertEqual(len(b.pane_steppers), 1)
        stepper = b.pane_steppers[0]
        level = self.channel(b, "level")
        after = [c for c in b.mixer_channels if c.column_rect.x > level.column_rect.x]
        self.assertTrue(level.column_rect.right < stepper.column_rect.x)
        self.assertTrue(all(stepper.column_rect.right < c.column_rect.x for c in after), "beside Level")

    def test_a_tap_anywhere_on_a_patch_screen_button_never_moves_a_fader(self):
        import pygame

        b = self.on_sampler()

        def touch(pos):
            b._handle_event(pygame.event.Event(pygame.MOUSEBUTTONDOWN, {"pos": pos, "button": 1}))
            b._handle_event(pygame.event.Event(pygame.MOUSEBUTTONUP, {"pos": pos, "button": 1}))
        tap_every_point_of_the_buttons(self, b, b.pane_steppers, lambda: b.mixer_channels, touch)

    def test_a_press_in_the_stepper_edge_does_not_reach_a_fader_further_away(self):
        """On the Patch screen the faders beside the stepper are 10-12 px off:
        a press in its edge does nothing."""
        import pygame

        b = self.on_sampler()
        stepper = b.pane_steppers[0]
        before = [b._mixer_value(c) for c in b.mixer_channels]
        for x in (stepper.column_rect.x + 1, stepper.column_rect.right - 2):
            pos = (x, stepper.plus_rect.centery)
            b._handle_event(pygame.event.Event(pygame.MOUSEBUTTONDOWN, {"pos": pos, "button": 1}))
            b._handle_event(pygame.event.Event(pygame.MOUSEBUTTONUP, {"pos": pos, "button": 1}))
        self.assertEqual([b._mixer_value(c) for c in b.mixer_channels], before)
        self.assertEqual(b._slot_octave("sampler"), 0)

    def test_the_faders_after_the_stepper_keep_their_places_and_the_effect_its_names(self):
        """Acceptance 9 on the Patch screen: the stepper takes its room from
        Level's side, so Patch mod and Effect sit where they sit without it and
        the Effect label still names the chain."""
        b = self.on_sampler()
        with_oct = {c.channel_id: c.column_rect.x for c in b.mixer_channels}
        effect = self.channel(b, "effect")
        label = b._mixer_channel_label(effect)
        with mock.patch.object(b.providers["sampler"], "level_patch_id", return_value=None):
            b._layout()
            self.assertEqual(b.pane_steppers, [])
            without = {c.channel_id: c.column_rect.x for c in b.mixer_channels}
            self.assertEqual(b._mixer_channel_label(self.channel(b, "effect")), label)
        for channel_id, x in without.items():
            if channel_id != "level":
                self.assertEqual(with_oct[channel_id], x, channel_id)
        self.assertFalse(label.endswith(" FX"), label)


class Stepper(trf._FadersCase):
    """Acceptance 8: the stepper on the Rack cards."""

    def stepper(self, b, engine):
        return next(s for s in b.rack_steppers if s.engine == engine)

    def tap(self, b, pos):
        self.touch("pygame", b, pos)

    def test_each_card_has_a_stepper_and_a_tap_steps_its_own_slot(self):
        b = self.rack()
        self.assertEqual(sorted(s.engine for s in b.rack_steppers), ["sampler", "sampler_b", "surge"])
        self.tap(b, center(self.stepper(b, "sampler_b").plus_rect))
        self.tap(b, center(self.stepper(b, "surge").minus_rect))
        self.assertEqual([b._slot_octave(e) for e in trf.ENGINES], [-1, 0, 1])
        self.assertEqual(ro().target_octaves(), {"surge": -1, "sampler_b": 1})

    def test_a_cards_stepper_sits_inside_the_card_beside_level(self):
        b = self.rack()
        for engine in trf.ENGINES:
            card, stepper = b.rack_cards[engine], self.stepper(b, engine)
            columns = [c.column_rect for c in b.rack_channels if c.engine == engine]
            level = self.channel(b, engine, "level").column_rect
            self.assertTrue(card.rect.x <= stepper.column_rect.x and stepper.column_rect.right <= card.rect.right)
            self.assertTrue(level.right <= stepper.column_rect.x)
            for rect in columns:
                if rect is not level:
                    self.assertTrue(stepper.column_rect.right <= rect.x, "right after Level")
                self.assertTrue(rect.right <= card.rect.right)

    def test_a_tap_steps_on_the_release_not_the_press(self):
        import pygame

        for path in ("pygame", "evdev"):
            b = self.rack()
            plus = center(self.stepper(b, "sampler").plus_rect)
            if path == "pygame":
                b._handle_event(pygame.event.Event(pygame.MOUSEBUTTONDOWN, {"pos": plus, "button": 1}))
            else:
                b._evdev_touch_queue.put(("down", plus))
                b._drain_evdev_touch_queue()
            self.assertEqual(b._slot_octave("sampler"), 0, path)
            if path == "pygame":
                b._handle_event(pygame.event.Event(pygame.MOUSEBUTTONUP, {"pos": plus, "button": 1}))
            else:
                b._evdev_touch_queue.put(("up", plus))
                b._drain_evdev_touch_queue()
            self.assertEqual(b._slot_octave("sampler"), 1, path)
            ro().SlotOctaves.default().set("sampler", 0, b.providers["sampler"].level_patch_id())

    def test_a_press_that_slides_off_its_button_does_not_step(self):
        for path in ("pygame", "evdev"):
            b = self.rack()
            stepper = self.stepper(b, "surge")
            plus = center(stepper.plus_rect)
            self.touch(path, b, plus, end=(plus[0], plus[1] + 30))
            self.touch(path, b, plus, end=center(stepper.minus_rect))
            self.assertEqual(b._slot_octave("surge"), 0, path)

    def test_a_press_just_inside_the_stepper_beside_level_drags_level(self):
        """A finger aimed at Level that lands 1-3 px into the stepper's column."""
        for path in ("pygame", "evdev"):
            for inset in (1, 2, 3):
                b = self.rack()
                for engine in trf.ENGINES:
                    stepper = self.stepper(b, engine)
                    level = self.channel(b, engine, "level")
                    track = level.track_rect
                    x = stepper.column_rect.x + inset - 1
                    start = (x, stepper.plus_rect.centery)
                    before = b._mixer_value(level)
                    self.touch(path, b, start, end=(x, track.bottom - 2))
                    self.assertEqual(b._slot_octave(engine), 0, (path, inset, engine))
                    self.assertNotEqual(b._mixer_value(self.channel(b, engine, "level")), before,
                                        (path, inset, engine))

    def test_a_tap_anywhere_on_a_cards_button_never_moves_a_fader(self):
        b = self.rack()
        tap_every_point_of_the_buttons(self, b, b.rack_steppers, lambda: b.rack_channels,
                                       lambda pos: self.touch("pygame", b, pos))

    def test_the_drawn_button_is_its_tap_area(self):
        import pygame

        b = self.rack()
        stepper = self.stepper(b, "surge")
        rects = []
        with mock.patch.object(pygame.draw, "rect", side_effect=lambda _s, _c, r, *a, **k: rects.append((r.x, r.y, r.w, r.h))):
            b._draw_octave_stepper(stepper)
        for button in (stepper.plus_rect, stepper.minus_rect):
            self.assertIn((button.x, button.y, button.w, button.h), rects)
            self.assertTrue(stepper.column_rect.x < button.x and button.right < stepper.column_rect.right)

    def test_a_clean_tap_in_the_buttons_middle_still_steps(self):
        b = self.rack()
        stepper = self.stepper(b, "sampler_b")
        x, y = center(stepper.minus_rect)
        self.touch("pygame", b, (x, y), end=(x + 5, y + 5))
        self.assertEqual(b._slot_octave("sampler_b"), -1)

    def test_the_button_greys_at_three_and_does_nothing(self):
        b = self.rack()
        plus = center(self.stepper(b, "surge").plus_rect)
        for _ in range(5):
            self.tap(b, plus)
        self.assertEqual(b._slot_octave("surge"), 3)
        self.assertFalse(b._step_octave("surge", +1))
        drawn = self.button_colours(b, "surge")
        self.assertEqual(drawn["plus"], b.theme.muted, "greyed")
        self.assertEqual(drawn["minus"], b.theme.text)
        minus = center(self.stepper(b, "surge").minus_rect)
        for _ in range(8):
            self.tap(b, minus)
        self.assertEqual(b._slot_octave("surge"), -3)
        drawn = self.button_colours(b, "surge")
        self.assertEqual((drawn["plus"], drawn["minus"]), (b.theme.text, b.theme.muted))

    def button_colours(self, b, engine):
        """The glyph colour each button was drawn in (Flat)."""
        import pygame

        stepper = self.stepper(b, engine)
        lines = []
        with mock.patch.object(pygame.draw, "line", side_effect=lambda *a, **k: lines.append(a)):
            b._draw_octave_stepper(stepper)
        out = {}
        for _surf, colour, start, _end, *_ in lines:
            out["plus" if stepper.plus_rect.contains(*start) else "minus"] = colour
        return out

    def test_an_empty_slot_shows_no_oct(self):
        b = self.rack()
        with mock.patch.object(b.providers["sampler_b"], "level_patch_id", return_value=None):
            b._layout()
            self.assertNotIn("sampler_b", [s.engine for s in b.rack_steppers])
            self.assertIsNone(b._slot_octave("sampler_b"))
            self.assertFalse(b._step_octave("sampler_b", +1))
        b._layout()
        self.assertIn("sampler_b", [s.engine for s in b.rack_steppers])

    def test_the_value_and_label_are_drawn(self):
        b = self.rack()
        b._step_octave("sampler", -1)
        b._step_octave("sampler", -1)
        seen = []
        real_md, real_sm = b.font_md.render, b.font_sm.render
        with mock.patch.object(b.font_md, "render", side_effect=lambda t, *a: seen.append(t) or real_md(t, *a)), \
                mock.patch.object(b.font_sm, "render", side_effect=lambda t, *a: seen.append(t) or real_sm(t, *a)):
            b._draw_octave_stepper(self.stepper(b, "sampler"))
        self.assertEqual(seen, ["−2", "Oct"])

    def test_a_press_on_the_stepper_is_not_a_fader_drag(self):
        b = self.rack()
        level_before = b._mixer_value(self.channel(b, "surge", "level"))
        self.tap(b, center(self.stepper(b, "surge").plus_rect))
        self.assertIsNone(b._dragging_mixer_id)
        self.assertEqual(b._mixer_value(self.channel(b, "surge", "level")), level_before)


if __name__ == "__main__":
    unittest.main()
