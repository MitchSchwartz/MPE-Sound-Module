"""Faders grab, never jump; the lift's drift is undone by time.

Grab: pressing a fader or slider leaves its value alone, and once the finger
moves the value follows the finger's displacement from the press.

Lift: the panel reports only when the position changes and sends no position
at the lift, so the drift shows as a pixel or two in the last ~50 ms before
the up. The rule is by time: reports newer than LIFT_WINDOW_S are undone when
they stay within LIFT_JITTER_MAX_PX of the last report before the window and
none reaches a track end. A silent hold protects everything before it, and a
move older than the window stands. Each gesture runs through the browser's
own input paths, with the evdev path's reports stamped apart as the reader
thread stamps them.
"""

from __future__ import annotations

import types
import unittest
from unittest import mock

from tests.fake_pygame import install_fake_pygame

install_fake_pygame()

from patch_browser import lift_rollback  # noqa: E402
from patch_browser.geometry import Rect  # noqa: E402
from patch_browser.touch_ui_constants import (  # noqa: E402
    FADER_HANDLE_H,
    LIFT_JITTER_MAX_PX,
    LIFT_WINDOW_S,
)
from patch_browser.touch_ui_enums import Screen  # noqa: E402
from tests import test_fx_touch_ui as fx_ui  # noqa: E402
from tests.test_fx_touch_ui import C, D, _BrowserCase  # noqa: E402
from tests.test_rack_home import center  # noqa: E402
from tests.test_rack_faders import ENGINES, _FadersCase  # noqa: E402
from tests.test_vol_chip import _ChipCase  # noqa: E402

PATHS = ("pygame", "evdev")
T0 = 1000.0


class Clock:
    """`time.monotonic` for the SDL path, moved by hand: no sleeps."""

    def __init__(self) -> None:
        self.t = T0

    def __call__(self) -> float:
        return self.t


def patch_clock(case: unittest.TestCase) -> Clock:
    clock = Clock()
    patcher = mock.patch.object(lift_rollback, "time", types.SimpleNamespace(monotonic=clock))
    patcher.start()
    case.addCleanup(patcher.stop)
    return clock


def send(path, b, clock, kind, pos, at) -> None:
    """One touch report at `at` seconds: SDL pointer events handled at that
    time, or an evdev item stamped with it and drained."""
    import pygame

    clock.t = T0 + at
    if path == "evdev":
        b._evdev_touch_queue.put((kind, pos, T0 + at))
        b._drain_evdev_touch_queue()
        return
    if kind == "down":
        event = pygame.event.Event(pygame.MOUSEBUTTONDOWN, {"pos": pos, "button": 1})
    elif kind == "up":
        event = pygame.event.Event(pygame.MOUSEBUTTONUP, {"pos": pos, "button": 1})
    else:
        event = pygame.event.Event(pygame.MOUSEMOTION, {"pos": pos, "rel": (0, 0), "buttons": (1, 0, 0)})
    b._handle_event(event)


def play(path, b, clock, script, on_mark=None) -> None:
    """Run `script`: (seconds from the press, kind, pos) steps. A kind of
    "mark" calls `on_mark()` there (to read the value the finger held)."""
    for at, kind, pos in script:
        if kind == "mark":
            if on_mark is not None:
                on_mark()
        else:
            send(path, b, clock, kind, pos, at)


def hold_then_drift(x, y0, dy, hold=1.5, drift=2, drift_before_up=0.030):
    """Press, one deliberate move of `dy` px, a silent hold of `hold` s, a
    `drift` px report `drift_before_up` before the up."""
    t = 0.2 + hold
    return [
        (0.00, "down", (x, y0)),
        (0.20, "motion", (x, y0 + dy)),
        (0.20, "mark", None),
        (t + 0.07 - drift_before_up, "motion", (x, y0 + dy + drift)),
        (t + 0.07, "up", (x, y0 + dy + drift)),
    ]


# -- the rule itself ------------------------------------------------------------


class SettledCoordTests(unittest.TestCase):
    still = [(200.0, 0.00), (150.0, 0.10), (150.0, 0.20)]

    def settle(self, extra, t):
        return lift_rollback.settled_coord(self.still + extra, t)

    def test_drift_inside_the_window_goes_back_to_the_last_report_before_it(self):
        self.assertEqual(self.settle([(152.0, 0.30)], 0.34), 150.0)
        self.assertEqual(self.settle([(152.0, 0.30), (153.0, 0.32)], 0.34), 150.0)

    def test_a_report_older_than_the_window_stands(self):
        self.assertIsNone(self.settle([(152.0, 0.30)], 0.30 + LIFT_WINDOW_S + 0.001))
        self.assertIsNone(self.settle([(150.0 + 3, 0.30)], 0.50), "a 3 px nudge long before the lift")

    def test_the_window_edge_is_the_cutoff(self):
        # A report exactly at the cutoff is the anchor, not a candidate.
        self.assertIsNone(self.settle([(152.0, 0.30)], 0.30 + LIFT_WINDOW_S))
        self.assertEqual(self.settle([(152.0, 0.30)], 0.30 + LIFT_WINDOW_S - 0.001), 150.0)

    def test_a_silent_hold_protects_everything_before_it(self):
        # A move, then 1 s of nothing: no candidates, nothing to undo.
        self.assertIsNone(self.settle([(135.0, 0.30)], 1.30))

    def test_a_move_past_the_jitter_bound_in_the_window_stands(self):
        self.assertEqual(self.settle([(150.0 + LIFT_JITTER_MAX_PX, 0.30)], 0.34), 150.0)
        self.assertIsNone(self.settle([(150.0 + LIFT_JITTER_MAX_PX + 1, 0.30)], 0.34), "a flick")
        self.assertIsNone(self.settle([(160.0, 0.28), (180.0, 0.30), (180.0, 0.32)], 0.34))

    def test_drift_into_a_track_end_is_undone_but_a_flick_to_it_stands(self):
        # The cap, not the end, decides: 4 px of drift onto an end goes back,
        # a move bigger than the cap onto the end stays.
        self.assertEqual(self.settle([(150.0 - LIFT_JITTER_MAX_PX, 0.30)], 0.34), 150.0)
        self.assertIsNone(self.settle([(150.0 - LIFT_JITTER_MAX_PX - 1, 0.30)], 0.34))

    def test_a_touch_shorter_than_the_window_falls_back_to_its_press(self):
        r = [(150.0, 0.00), (152.0, 0.03)]
        self.assertEqual(lift_rollback.settled_coord(r, 0.05), 150.0, "a tap with lift drift: the press")
        self.assertIsNone(lift_rollback.settled_coord([(150.0, 0.00)], 0.05), "a tap with no move")
        self.assertIsNone(lift_rollback.settled_coord([(150.0, 0.0), (160.0, 0.03)], 0.05), "a quick real move")

    def test_the_tracker_ends_the_drag_on_release(self):
        tracker = lift_rollback.LiftRollback()
        tracker.note(10, 0.0)  # no drag started: ignored
        tracker.start(200, 0.0)
        tracker.note(100, 0.10)
        tracker.note(102, 0.30)
        self.assertEqual(tracker.release(final=102, t=0.34), 100, "a lift that repeats the last report is not a report")
        self.assertIsNone(tracker.release(t=1.0), "released once")

    def test_grab_maps_displacement_and_keeps_the_press_exact(self):
        grab = lift_rollback.Grab(300, 120.5, "v")
        self.assertEqual(grab.at(310), 130.5)
        self.assertTrue(grab.is_press(grab.at(300)))
        self.assertFalse(grab.is_press(grab.at(301)))


# -- the Patch screen's fader, both input paths -------------------------------------


class PatchScreenFaderTests(_BrowserCase):
    """The Effect fader on the Patch screen: pygame's release funnel and the
    evdev handler's own."""

    def make(self, depth=0.5):
        self.clock = patch_clock(self)
        b = self._make_browser(fx_enabled=True)
        b.screen_state = Screen.BROWSER
        b._layout()
        self.policy.set_mask(D)
        self.policy.set_depth(depth, final=True)
        self.saved = []
        real = self.policy.finish_depth

        def finish_depth():
            self.saved.append(self.policy.depth)
            real()

        patcher = mock.patch.object(self.policy, "finish_depth", side_effect=finish_depth)
        patcher.start()
        self.addCleanup(patcher.stop)
        channel = next(c for c in b.mixer_channels if c.channel_id == "effect")
        return b, channel

    def handle_y(self, b, channel):
        """Where the handle sits for the value now (what a grab holds)."""
        return b._value_to_track_y(channel, b._mixer_value(channel))

    def value_at(self, b, channel, y):
        return b._value_from_track_y(channel, y)

    def run_gesture(self, path, b, steps):
        for at, kind, pos in steps:
            send(path, b, self.clock, kind, pos, at)

    # -- grab ----------------------------------------------------------------------

    def test_a_press_without_motion_leaves_the_value_unchanged(self):
        for path in PATHS:
            for offset in (0, 30, -30):
                with self.subTest(path=path, offset=offset):
                    b, channel = self.make()
                    before = self.policy.depth
                    x, y0 = channel.column_rect.centerx, round(self.handle_y(b, channel))
                    self.run_gesture(path, b, [(0.0, "down", (x, y0 + offset))])
                    self.assertEqual(self.policy.depth, before, "the press does not move the value")
                    self.run_gesture(path, b, [(0.2, "up", (x, y0 + offset))])
                    self.assertEqual(self.policy.depth, before, "bit-identical after the lift")
                    self.assertEqual(self.saved[-1], before)

    def test_a_press_off_centre_then_a_10_px_move_moves_by_10_px_with_no_jump(self):
        for path in PATHS:
            with self.subTest(path=path):
                b, channel = self.make()
                before = self.policy.depth
                x, y0 = channel.column_rect.centerx, self.handle_y(b, channel)
                press = round(y0) + 30  # on the track, below the handle
                self.run_gesture(path, b, [(0.0, "down", (x, press)), (0.15, "motion", (x, press - 10))])
                self.assertAlmostEqual(self.policy.depth, self.value_at(b, channel, y0 - 10), places=9)
                self.assertNotAlmostEqual(self.policy.depth, self.value_at(b, channel, press - 10), places=3,
                                          msg="the finger's absolute position is not the value")
                self.assertLess(abs(self.policy.depth - before), 0.2, "a 10 px move is a small step")

    def test_a_move_back_to_the_press_point_restores_the_value_exactly(self):
        for path in PATHS:
            with self.subTest(path=path):
                b, channel = self.make()
                before = self.policy.depth
                x, y0 = channel.column_rect.centerx, round(self.handle_y(b, channel))
                self.run_gesture(path, b, [(0.0, "down", (x, y0 + 20)), (0.1, "motion", (x, y0 + 5)),
                                           (0.2, "motion", (x, y0 + 20))])
                self.assertEqual(self.policy.depth, before)

    # -- lift ----------------------------------------------------------------------

    def test_hold_still_then_a_2_px_report_30_ms_before_the_up_restores_the_held_value(self):
        for path in PATHS:
            with self.subTest(path=path):
                b, channel = self.make()
                x, y0 = channel.column_rect.centerx, round(self.handle_y(b, channel))
                held = []
                play(path, b, self.clock, hold_then_drift(x, y0, -20), on_mark=lambda: held.append(self.policy.depth))
                self.assertAlmostEqual(held[0], self.value_at(b, channel, y0 - 20), places=9)
                self.assertEqual(self.policy.depth, held[0], "the drift is undone")
                self.assertEqual(self.saved[-1], held[0], "and the saved value is the held one")

    def test_a_deliberate_nudge_then_a_silent_second_then_the_lift_stands(self):
        # Four small reports, then a 15 px nudge in two reports, then 1 s of nothing.
        for path in PATHS:
            with self.subTest(path=path):
                b, channel = self.make()
                x, y0 = channel.column_rect.centerx, round(self.handle_y(b, channel))
                script = [(0.0, "down", (x, y0))]
                script += [(0.1 * (i + 1), "motion", (x, y0 + (i % 2))) for i in range(4)]
                script += [(0.50, "motion", (x, y0 - 8)), (0.524, "motion", (x, y0 - 15)), (1.52, "up", (x, y0 - 15))]
                play(path, b, self.clock, script)
                self.assertAlmostEqual(self.policy.depth, self.value_at(b, channel, y0 - 15), places=9)
                self.assertEqual(self.saved[-1], self.policy.depth)

    def test_a_6_px_nudge_300_ms_before_the_lift_stands(self):
        for path in PATHS:
            with self.subTest(path=path):
                b, channel = self.make()
                x, y0 = channel.column_rect.centerx, round(self.handle_y(b, channel))
                script = [(0.0, "down", (x, y0))]
                script += [(0.1 * (i + 1), "motion", (x, y0 + 1)) for i in range(4)]
                script += [(0.50, "motion", (x, y0 - 6)), (0.80, "up", (x, y0 - 6))]
                play(path, b, self.clock, script)
                self.assertAlmostEqual(self.policy.depth, self.value_at(b, channel, y0 - 6), places=9)

    def test_a_flick_in_the_last_60_ms_stands(self):
        for dy in (20, 30):
            for path in PATHS:
                with self.subTest(path=path, dy=dy):
                    b, channel = self.make()
                    x, y0 = channel.column_rect.centerx, round(self.handle_y(b, channel))
                    script = [(0.0, "down", (x, y0))]
                    script += [(0.1 * (i + 1), "motion", (x, y0 + (i % 2))) for i in range(4)]
                    script += [(0.44, "motion", (x, y0 - dy // 2)), (0.464, "motion", (x, y0 - dy * 4 // 5)),
                               (0.488, "motion", (x, y0 - dy)), (0.50, "up", (x, y0 - dy))]
                    play(path, b, self.clock, script)
                    self.assertAlmostEqual(self.policy.depth, self.value_at(b, channel, y0 - dy), places=9)

    def test_a_flick_to_the_end_lands_on_the_end(self):
        for path in PATHS:
            for step in (11,):
                with self.subTest(path=path, step=step):
                    b, channel = self.make()
                    x = channel.column_rect.centerx
                    top = channel.track_rect.y + FADER_HANDLE_H // 2
                    y = top + 15
                    self.policy.set_depth(self.value_at(b, channel, y), final=True)
                    y = round(self.handle_y(b, channel))
                    script = [(0.0, "down", (x, y)), (0.3, "motion", (x, y))]
                    script += [(0.50, "motion", (x, y - step)), (0.524, "motion", (x, y - 2 * step - 2)),
                               (0.53, "up", (x, y - 2 * step - 2))]
                    play(path, b, self.clock, script)
                    self.assertEqual(self.policy.depth, 1.0, "flicked to max, lands on max")
                    self.assertEqual(self.saved[-1], 1.0)

    def test_stamped_reports_keep_their_times_when_the_loop_drains_them_in_one_burst(self):
        # The loop drains a frame at a time, so a stall hands over a whole
        # gesture at once. The result must follow the stamps, not the drain.
        b, channel = self.make()
        x, y0 = channel.column_rect.centerx, round(self.handle_y(b, channel))
        self.clock.t = T0 + 5.0  # the drain happens long after
        steps = hold_then_drift(x, y0, -20)
        for at, kind, pos in steps[:2] + steps[3:]:  # (the mark is not a report)
            b._evdev_touch_queue.put((kind, pos, T0 + at))
        b._drain_evdev_touch_queue()
        self.assertAlmostEqual(self.policy.depth, self.value_at(b, channel, y0 - 20), places=9)
        # The same gesture stamped at the drain would read as one lump and keep the drift.
        b2, channel2 = self.make()
        steps = hold_then_drift(x, y0, -20)
        for at, kind, pos in steps[:2] + steps[3:]:
            b2._evdev_touch_queue.put((kind, pos))  # unstamped: handled at drain time
        b2._drain_evdev_touch_queue()
        self.assertAlmostEqual(self.policy.depth, self.value_at(b2, channel2, y0 - 18), places=9)

    def test_the_bridge_stamps_each_report_in_the_reader_thread(self):
        from patch_browser import touch_browser_evdev as mod
        from patch_browser.touch_browser_evdev import TouchBrowserEvdevMixin

        b, channel = self.make()
        bridge_args = {}

        class FakeBridge:
            def __init__(self, w, h, on_down, on_up, on_motion, **_kw):
                bridge_args.update(down=on_down, up=on_up, motion=on_motion)

            def start(self):
                return True

        times = iter([T0 + 1.0, T0 + 1.024, T0 + 2.0])
        with mock.patch.object(mod, "evdev_bridge_enabled", return_value=True), \
                mock.patch.object(mod, "TouchEvdevBridge", FakeBridge), \
                mock.patch.object(mod, "time", types.SimpleNamespace(monotonic=lambda: next(times))):
            TouchBrowserEvdevMixin._start_evdev_touch_bridge(b)  # (the fixture stubs the browser's own)
            bridge_args["down"]((5, 6))
            bridge_args["motion"]((5, 7))
            bridge_args["up"]((5, 7))
        items = [b._evdev_touch_queue.get_nowait() for _ in range(3)]
        self.assertEqual(items, [("down", (5, 6), T0 + 1.0), ("motion", (5, 7), T0 + 1.024), ("up", (5, 7), T0 + 2.0)])

    def test_a_release_still_moving_keeps_its_last_value(self):
        for path in PATHS:
            with self.subTest(path=path):
                b, channel = self.make()
                x, y0 = channel.column_rect.centerx, round(self.handle_y(b, channel))
                script = [(0.0, "down", (x, y0))]
                script += [(0.016 * i, "motion", (x, y0 - 10 * i)) for i in range(1, 9)]
                script += [(0.016 * 9 + 0.004, "up", (x, y0 - 80))]
                play(path, b, self.clock, script)
                self.assertAlmostEqual(self.policy.depth, self.value_at(b, channel, y0 - 80), places=9)

    def test_a_tap_keeps_its_value_and_a_tap_with_lift_drift_too(self):
        for path in PATHS:
            with self.subTest(path=path):
                b, channel = self.make()
                before = self.policy.depth
                x, y0 = channel.column_rect.centerx, round(self.handle_y(b, channel))
                play(path, b, self.clock, [(0.0, "down", (x, y0)), (0.03, "motion", (x, y0 + 3)), (0.04, "up", (x, y0 + 3))])
                self.assertEqual(self.policy.depth, before)
                self.assertEqual(self.saved[-1], before)

    def test_a_double_tap_still_resets(self):
        for path in PATHS:
            with self.subTest(path=path):
                b, channel = self.make()
                x, y0 = channel.column_rect.centerx, round(self.handle_y(b, channel))
                at = (x, y0)
                play(path, b, self.clock, [(0.0, "down", at), (0.05, "up", at), (0.15, "down", at), (0.2, "up", at)])
                self.assertEqual(self.policy.depth, 0.0)

    def test_a_double_tap_after_a_rolled_back_drag_still_resets(self):
        b, channel = self.make()
        x, y0 = channel.column_rect.centerx, round(self.handle_y(b, channel))
        play("pygame", b, self.clock, hold_then_drift(x, y0, -20, hold=0.3))
        at = (x, round(self.handle_y(b, channel)))
        play("pygame", b, self.clock, [(2.0, "down", at), (2.05, "up", at), (2.15, "down", at), (2.2, "up", at)])
        self.assertEqual(self.policy.depth, 0.0)


class KnobHoldTests(_BrowserCase):
    """A finger on a control, even a still one, holds it against the hardware
    knob from the press; the release lets go."""

    def knob(self, **levels) -> bool:
        import json

        (self.root / "fx-levels.json").write_text(json.dumps(levels))
        return self.policy.poll_levels(now=1e12)

    def test_a_still_finger_on_the_effect_fader_holds_it_against_the_knob(self):
        for path in PATHS:
            with self.subTest(path=path):
                clock = patch_clock(self)
                b = self._make_browser(fx_enabled=True)
                b.screen_state = Screen.BROWSER
                b._layout()
                self.policy.set_mask(D)
                self.policy.set_depth(0.5, final=True)
                channel = next(c for c in b.mixer_channels if c.channel_id == "effect")
                x, y0 = channel.column_rect.centerx, round(b._value_to_track_y(channel, 0.5))
                self.assertFalse(self.policy.dragging_depth)
                send(path, b, clock, "down", (x, y0), 0.0)
                self.assertTrue(self.policy.dragging_depth, "held from the press")
                self.assertEqual(self.policy.depth, 0.5)
                self.knob(depth=0.9, source="knob", request=None)
                self.assertEqual(self.policy.depth, 0.5, "the knob does not take the handle")
                send(path, b, clock, "up", (x, y0), 1.0)
                self.assertFalse(self.policy.dragging_depth, "released")
                self.assertEqual(self.policy.depth, 0.5)

    def test_a_still_finger_on_patch_mod_holds_it_against_the_knob(self):
        for path in PATHS:
            with self.subTest(path=path):
                clock = patch_clock(self)
                b = self._make_browser(fx_enabled=True)
                b.screen_state = Screen.BROWSER
                b._layout()
                channel = next(c for c in b.mixer_channels if c.channel_id == "patch_mod")
                held = b._mixer_value(channel)
                x, y0 = channel.column_rect.centerx, round(b._value_to_track_y(channel, held))
                self.assertFalse(self.policy.dragging_patch_mod)
                send(path, b, clock, "down", (x, y0), 0.0)
                self.assertTrue(self.policy.dragging_patch_mod, "held from the press")
                self.knob(patch_mod=int(held) + 20 if held < 100 else 5, patch_mod_at=1e12)
                self.assertEqual(b._mixer_value(channel), held, "the knob does not take the handle")
                send(path, b, clock, "up", (x, y0), 1.0)
                self.assertFalse(self.policy.dragging_patch_mod, "released")
                self.assertEqual(b._mixer_value(channel), held)


# -- the Rack's card faders ------------------------------------------------------


class RackCardFaderTests(_FadersCase):
    def test_a_press_leaves_the_value_and_a_hold_then_drift_keeps_the_held_value(self):
        for path in PATHS:  # evdev reaches the Rack as injected pointer events
            for engine in ENGINES:
                for channel_id in ("level", "patch_mod", "effect"):
                    with self.subTest(path=path, engine=engine, channel=channel_id):
                        clock = patch_clock(self)
                        b = self.rack()
                        ch = self.channel(b, engine, channel_id)
                        before = b._mixer_value(ch)
                        x, y0 = ch.column_rect.centerx, round(b._value_to_track_y(ch, before))
                        sign = -1 if y0 > ch.track_rect.centery else 1  # toward the middle of the track
                        send(path, b, clock, "down", (x, y0), 0.0)
                        self.assertEqual(b._mixer_value(ch), before, "no jump on the press")
                        held = []
                        send(path, b, clock, "motion", (x, y0 + sign * 20), 0.2)
                        held.append(b._mixer_value(ch))
                        self.assertNotEqual(held[0], before)
                        send(path, b, clock, "motion", (x, y0 + sign * 22), 1.67)
                        send(path, b, clock, "up", (x, y0 + sign * 22), 1.70)
                        self.assertAlmostEqual(b._mixer_value(ch), held[0], places=6)


# -- the Vol popover (its own release path) ----------------------------------------


class VolPopoverTests(_ChipCase):
    def test_a_press_leaves_the_volume_and_a_hold_then_drift_keeps_the_held_one(self):
        for path in self.PATHS:
            with self.subTest(path=path):
                clock = patch_clock(self)
                b = self.make()
                self.tap(path, b, center(b.vol_chip_rect))
                ch = b.vol_channel
                x, y0 = ch.column_rect.centerx, round(b._value_to_track_y(ch, b.volume_level))
                before = b.volume_level
                send(path, b, clock, "down", (x, y0 + 15), 0.0)
                self.assertEqual(b.volume_level, before, "no jump on the press")
                send(path, b, clock, "motion", (x, y0 - 5), 0.2)
                held = b.volume_level
                self.assertNotEqual(held, before)
                send(path, b, clock, "motion", (x, y0 - 7), 1.67)
                send(path, b, clock, "up", (x, y0 - 7), 1.70)
                self.assertEqual(b.volume_level, held)
                self.assertTrue(b._vol_popover_up())


# -- the effect list's sliders (horizontal) -----------------------------------------


class EffectLevelSliderTests(_BrowserCase):
    CHORUS = fx_ui.EffectLevelSliderTests.CHORUS
    _browser = fx_ui.EffectPickerTests._browser
    _open = fx_ui.EffectLevelSliderTests._open
    _slider = fx_ui.EffectLevelSliderTests._slider
    _x_for = fx_ui.EffectLevelSliderTests._x_for
    _route_levels = fx_ui.EffectLevelSliderTests._route_levels

    def test_a_press_leaves_the_level_and_a_move_follows_the_displacement(self):
        for path in PATHS:
            with self.subTest(path=path):
                clock = patch_clock(self)
                b = self._open(mask=C | D)
                self.policy.set_level(self.CHORUS, 0.5, final=True)
                level, track = self._slider(b, self.CHORUS)
                y = level.y + level.h // 2
                x = self._x_for(track, 0.5)
                send(path, b, clock, "down", (x - 40, y), 0.0)
                self.assertEqual(self.policy.level(self.CHORUS), 0.5, "no jump on the press")
                send(path, b, clock, "motion", (x - 40 + 50, y), 0.2)
                self.assertEqual(self.policy.level(self.CHORUS), round((50 + track.w * 0.5) / track.w, 2))
                send(path, b, clock, "up", (x - 40 + 50, y), 1.0)
                self.assertEqual(self._route_levels()[self.CHORUS], self.policy.level(self.CHORUS))

    def test_hold_then_drift_keeps_the_level_the_finger_held(self):
        for path in PATHS:
            with self.subTest(path=path):
                clock = patch_clock(self)
                b = self._open(mask=C | D)
                self.policy.set_level(self.CHORUS, 0.5, final=True)
                level, track = self._slider(b, self.CHORUS)
                y = level.y + level.h // 2
                x = self._x_for(track, 0.5)
                held = []
                script = [(0.0, "down", (x, y)), (0.2, "motion", (x + 30, y)), (0.2, "mark", None),
                          (1.67, "motion", (x + 33, y)), (1.70, "up", (x + 33, y))]
                play(path, b, clock, script, on_mark=lambda: held.append(self.policy.level(self.CHORUS)))
                self.assertNotEqual(held[0], 0.5)
                self.assertEqual(self.policy.level(self.CHORUS), held[0])
                self.assertEqual(self._route_levels()[self.CHORUS], held[0], "the level written is the held one")

    def test_bass_press_leaves_the_crossover_and_hold_then_drift_keeps_the_held_one(self):
        from patch_browser.fx_host_protocol import BASS_STEPS_HZ
        from patch_browser.touch_browser_fx_effect_modal import bass_at_x, bass_x

        for path in PATHS:
            with self.subTest(path=path):
                clock = patch_clock(self)
                b = self._open(mask=C | D)
                slider, track = b._fx_bass_layout()
                y = slider.y + slider.h // 2
                held_hz = BASS_STEPS_HZ[len(BASS_STEPS_HZ) // 2]
                self.policy.set_bass(held_hz, final=True)
                x = bass_x(track, held_hz)
                step_px = track.w // (len(BASS_STEPS_HZ) - 1)
                send(path, b, clock, "down", (x - 60, y), 0.0)
                self.assertEqual(self.policy.bass_hz, held_hz, "no jump on the press")
                send(path, b, clock, "motion", (x - 60 + 2 * step_px, y), 0.2)
                self.assertEqual(self.policy.bass_hz, bass_at_x(track, x + 2 * step_px))
                # A 3 px drift that crosses into the next step.
                d1 = next(d for d in range(1, 3 * step_px) if bass_at_x(track, x + d) != bass_at_x(track, x + d + 3))
                send(path, b, clock, "motion", (x - 60 + d1, y), 0.3)
                moved = self.policy.bass_hz
                send(path, b, clock, "motion", (x - 60 + d1 + 3, y), 1.67)
                send(path, b, clock, "up", (x - 60 + d1 + 3, y), 1.70)
                self.assertEqual(self.policy.bass_hz, moved, "the drift step is undone")

    def test_a_release_still_moving_lands_the_lift_position(self):
        for path in PATHS:
            with self.subTest(path=path):
                clock = patch_clock(self)
                b = self._open(mask=C | D)
                self.policy.set_level(self.CHORUS, 0.2, final=True)
                level, track = self._slider(b, self.CHORUS)
                y = level.y + level.h // 2
                x0 = self._x_for(track, 0.2)
                script = [(0.0, "down", (x0, y))]
                for i in range(1, 9):
                    script.append((0.016 * i, "motion", (self._x_for(track, 0.2 + 0.05 * i), y)))
                script.append((0.15, "up", (self._x_for(track, 0.7), y)))
                play(path, b, clock, script)
                self.assertAlmostEqual(self.policy.level(self.CHORUS), 0.7, delta=0.01)


# -- System settings: brightness, and the theme's colour picker ---------------------


class SettingsSliderTests(_BrowserCase):
    def make(self):
        self.clock = patch_clock(self)
        b = self._make_browser(fx_enabled=False)
        b._open_brightness_modal()
        b._brightness_modal_slider_rect = Rect(100, 200, 500, 40)
        b.brightness_percent = 50
        return b

    def drive(self, b, script):
        handlers = {
            "down": b._handle_brightness_modal_pointer_down,
            "motion": b._handle_brightness_modal_pointer_move,
            "up": b._handle_brightness_modal_pointer_up,
        }
        for at, kind, pos in script:
            self.clock.t = T0 + at
            handlers[kind](pos)

    def test_brightness_press_leaves_the_level_and_a_move_follows_the_displacement(self):
        b = self.make()
        self.drive(b, [(0.0, "down", (150, 220))])
        self.assertEqual(b.brightness_percent, 50, "no jump on the press")
        self.drive(b, [(0.2, "motion", (190, 220))])  # 40 px of 500 = 8 %
        self.assertEqual(b.brightness_percent, 58)
        self.drive(b, [(0.5, "up", (190, 220))])
        self.assertEqual(b.brightness_percent, 58)

    def test_brightness_a_tap_leaves_the_level(self):
        b = self.make()
        self.drive(b, [(0.0, "down", (150, 220)), (0.05, "up", (150, 220))])
        self.assertEqual(b.brightness_percent, 50)

    def test_brightness_hold_then_drift_keeps_the_held_level(self):
        b = self.make()
        self.drive(b, [(0.00, "down", (300, 220)), (0.20, "motion", (350, 220)),
                       (1.67, "motion", (353, 220)), (1.70, "up", (354, 220))])
        self.assertEqual(b.brightness_percent, 60)

    def test_brightness_a_moving_release_lands_the_lift_position(self):
        b = self.make()
        script = [(0.0, "down", (300, 220))]
        script += [(0.016 * i, "motion", (300 + 30 * i, 220)) for i in range(1, 9)]
        script.append((0.016 * 9, "up", (540, 220)))
        self.drive(b, script)
        self.assertEqual(b.brightness_percent, 50 + 48)

    def test_the_colour_picker_press_leaves_the_channel(self):
        from patch_browser.ui_theme import THEME_VIEW_PICKER

        b = self.make()
        b.screen_state = Screen.THEME
        b._picker_rgb = (10, 120, 200)
        b._picker_slider_rects = {"r": Rect(100, 300, 255, 30), "g": Rect(100, 340, 255, 30), "b": Rect(100, 380, 255, 30)}
        with mock.patch.object(b, "_theme_view", return_value=THEME_VIEW_PICKER), \
                mock.patch.object(b, "_set_picker_rgb", side_effect=lambda rgb: setattr(b, "_picker_rgb", rgb)):
            self.clock.t = T0
            b._handle_theme_modal_pointer_down((220, 395))
            self.assertEqual(b._picker_rgb, (10, 120, 200), "no jump on the press")


# -- a tap with lift drift changes no state (the grab's dead zone) ---------------------


class TapWithDriftTests(_FadersCase):
    def tap_with_drift(self, path, b, clock, ch, dy=2):
        x, y0 = ch.column_rect.centerx, round(b._value_to_track_y(ch, b._mixer_value(ch)))
        send(path, b, clock, "down", (x, y0), 0.0)
        send(path, b, clock, "motion", (x, y0 + dy), 0.040)
        send(path, b, clock, "up", (x, y0 + dy), 0.070)

    def test_a_tap_with_drift_writes_nothing_on_any_rack_fader(self):
        for path in PATHS:
            for engine in ENGINES:
                for channel_id in ("level", "patch_mod", "effect"):
                    with self.subTest(path=path, engine=engine, channel=channel_id):
                        clock = patch_clock(self)
                        b = self.rack()
                        ch = self.channel(b, engine, channel_id)
                        before = b._mixer_value(ch)
                        with mock.patch.object(b, "_set_mixer_value") as write:
                            self.tap_with_drift(path, b, clock, ch)
                        write.assert_not_called()
                        self.assertEqual(b._mixer_value(ch), before)

    def test_a_tap_with_drift_leaves_an_unpinned_level_following_norm(self):
        for path in PATHS:
            for engine in ENGINES:
                with self.subTest(path=path, engine=engine):
                    clock = patch_clock(self)
                    b = self.rack()
                    ch = self.channel(b, engine, "level")
                    self.assertIsNone(b.providers[engine].level_pin())
                    self.tap_with_drift(path, b, clock, ch)
                    self.assertIsNone(b.providers[engine].level_pin(), "a tap must not pin Level")

    def test_a_tap_with_drift_on_a_level_pinned_past_the_travel_moves_nothing(self):
        for path in PATHS:
            with self.subTest(path=path):
                clock = patch_clock(self)
                b = self.rack()
                p = b.providers["sampler"]
                p.pin_level(p.level_base_db() - 35.0, persist=False)
                before = p.level_pin()
                self.tap_with_drift(path, b, clock, self.channel(b, "sampler", "level"), dy=-2)
                self.assertAlmostEqual(p.level_pin(), before, places=3)

    def test_a_drag_out_of_the_dead_zone_still_moves_the_value(self):
        for path in PATHS:
            with self.subTest(path=path):
                clock = patch_clock(self)
                b = self.rack()
                ch = self.channel(b, "surge", "patch_mod")
                x, y0 = ch.column_rect.centerx, round(b._value_to_track_y(ch, b._mixer_value(ch)))
                sign = -1 if y0 > ch.track_rect.centery else 1
                send(path, b, clock, "down", (x, y0), 0.0)
                send(path, b, clock, "motion", (x, y0 + sign * LIFT_JITTER_MAX_PX), 0.1)
                held = b._mixer_value(ch)
                send(path, b, clock, "motion", (x, y0 + sign * (LIFT_JITTER_MAX_PX + 1)), 0.2)
                self.assertNotEqual(b._mixer_value(ch), held, "past the cap the grab is live")


class TapWithDriftOnThePatchScreenTests(PatchScreenFaderTests):
    def test_a_tap_with_drift_writes_nothing_on_any_patch_screen_fader(self):
        for path in PATHS:
            for channel_id in ("level", "tail", "touch", "norm", "patch_mod", "effect"):
                with self.subTest(path=path, channel=channel_id):
                    b, _ = self.make()
                    channel = next((c for c in b.mixer_channels if c.channel_id == channel_id), None)
                    if channel is None or not b._mixer_channel_enabled(channel):
                        continue
                    before = b._mixer_value(channel)
                    x, y0 = channel.column_rect.centerx, round(b._value_to_track_y(channel, before))
                    with mock.patch.object(b, "_set_mixer_value") as write:
                        play(path, b, self.clock, [(0.0, "down", (x, y0)), (0.04, "motion", (x, y0 + 2)),
                                                    (0.07, "up", (x, y0 + 2))])
                    write.assert_not_called()
                    self.assertEqual(b._mixer_value(channel), before)

    def test_a_slider_in_a_modal_ignores_a_tap_with_drift(self):
        for path in PATHS:
            with self.subTest(path=path):
                clock = patch_clock(self)
                b = self._make_browser(fx_enabled=False)
                b._open_brightness_modal()
                b._brightness_modal_slider_rect = Rect(100, 200, 500, 40)
                b.brightness_percent = 50
                with mock.patch.object(b, "_apply_brightness") as apply:
                    for at, kind, pos in [(0.0, "down", (350, 220)), (0.04, "motion", (352, 220)), (0.07, "up", (352, 220))]:
                        send(path, b, clock, kind, pos, at)
                apply.assert_not_called()


# -- a press with no up before it -----------------------------------------------------


class SecondPressWithoutUpTests(_BrowserCase):
    def test_a_second_press_finishes_the_drag_the_lost_up_left_behind(self):
        clock = patch_clock(self)
        b = self._make_browser(fx_enabled=True)
        b.screen_state = Screen.BROWSER
        b._layout()
        self.policy.set_mask(D)
        self.policy.set_depth(0.5, final=True)
        eff = next(c for c in b.mixer_channels if c.channel_id == "effect")
        mod = next(c for c in b.mixer_channels if c.channel_id == "patch_mod")
        send("evdev", b, clock, "down", (eff.column_rect.centerx, eff.track_rect.centery), 0.0)
        self.assertTrue(self.policy.dragging_depth)
        send("evdev", b, clock, "down", (mod.column_rect.centerx, mod.track_rect.centery), 1.0)
        self.assertFalse(self.policy.dragging_depth, "the first drag is finished by the next press")
        send("evdev", b, clock, "up", (mod.column_rect.centerx, mod.track_rect.centery), 1.2)
        import json

        (self.root / "fx-levels.json").write_text(json.dumps({"depth": 0.9, "source": "knob", "request": None}))
        self.policy.poll_levels(now=1e12)
        self.assertEqual(self.policy.depth, 0.9, "the knob drives the Effect fader again")


class StaleDragTests(SecondPressWithoutUpTests):
    def test_a_press_anywhere_finishes_a_drag_whose_up_was_lost(self):
        for path in PATHS:
            with self.subTest(path=path):
                clock = patch_clock(self)
                b = self._make_browser(fx_enabled=True)
                b.screen_state = Screen.BROWSER
                b._layout()
                self.policy.set_mask(D)
                self.policy.set_depth(0.5, final=True)
                eff = next(c for c in b.mixer_channels if c.channel_id == "effect")
                send(path, b, clock, "down", (eff.column_rect.centerx, eff.track_rect.centery), 0.0)
                self.assertTrue(self.policy.dragging_depth)
                send(path, b, clock, "down", (3, 3), 1.0)  # not on a fader
                self.assertFalse(self.policy.dragging_depth, "the stale drag is finished")
                self.assertIsNone(b._dragging_mixer_id)

    def test_a_press_elsewhere_finishes_an_effect_list_slider_drag(self):
        for path in PATHS:
            with self.subTest(path=path):
                clock = patch_clock(self)
                b = self._open(mask=C | D)
                level, track = self._slider(b, self.CHORUS)
                y = level.y + level.h // 2
                send(path, b, clock, "down", (track.x + 10, y), 0.0)
                send(path, b, clock, "motion", (track.x + 60, y), 0.1)
                self.assertTrue(self.policy.dragging_level)
                send(path, b, clock, "down", (3, 3), 1.0)
                self.assertFalse(self.policy.dragging_level)

    _browser = fx_ui.EffectPickerTests._browser
    _open = fx_ui.EffectLevelSliderTests._open
    _slider = fx_ui.EffectLevelSliderTests._slider
    CHORUS = fx_ui.EffectLevelSliderTests.CHORUS


class SlowPushTests(PatchScreenFaderTests):
    def test_a_slow_push_past_the_top_from_within_4_px_lands_on_the_max(self):
        for path in PATHS:
            with self.subTest(path=path):
                b, ch = self.make(depth=0.5)
                top = b._mixer_track_ends(ch)[0]
                self.policy.set_depth(b._value_from_track_y(ch, top + 3), final=True)
                x, y0 = ch.column_rect.centerx, round(self.handle_y(b, ch))
                send(path, b, self.clock, "down", (x, y0), 0.0)
                t = 0.0
                for k in range(1, 16):  # 15 reports, 2 px each, 30 px up
                    t += 0.024
                    send(path, b, self.clock, "motion", (x, y0 - 2 * k), t)
                send(path, b, self.clock, "up", (x, y0 - 30), t + 0.5)
                self.assertAlmostEqual(self.policy.depth, 1.0, places=6)

    def test_the_dead_zone_is_measured_from_the_press_through_a_reanchor(self):
        ends = (100.0, 400.0)
        for step in (20.0, 2.0):
            grab = lift_rollback.Grab(press=100.0, handle=100.0, value=1.0)
            y = 100.0
            while y > 80.0:
                y -= step
                grab.track(y, ends)
            eff = grab.track(y + 3, ends)
            self.assertTrue(grab.live, step)
            self.assertEqual(eff, 103.0, f"no dead travel on the reversal (step {step})")


# -- ends: re-anchoring, the control's real stop, bounded history ------------------------


class EndsAndHistoryTests(PatchScreenFaderTests):
    def test_reversing_after_an_overshoot_moves_the_value_at_once(self):
        for path in PATHS:
            with self.subTest(path=path):
                b, channel = self.make(depth=0.9)
                x, y0 = channel.column_rect.centerx, round(self.handle_y(b, channel))
                top = b._mixer_track_ends(channel)[0]
                script = [(0.0, "down", (x, y0)), (0.1, "motion", (x, top - 60)),
                          (0.2, "motion", (x, top - 60 + 10))]
                play(path, b, self.clock, script)
                self.assertAlmostEqual(self.policy.depth, self.value_at(b, channel, top + 10), places=9,
                                       msg="10 px back from the end is 10 px of value, with no dead travel")

    def test_the_track_end_is_the_controls_own_stop_where_it_has_one(self):
        b, channel = self.make()
        top, bottom = b._mixer_track_ends(channel)
        with mock.patch.object(b, "_mixer_limit_y", return_value=top + 40):
            self.assertEqual(b._mixer_track_ends(channel), (top + 40, bottom))
        with mock.patch.object(b, "_mixer_limit_y", return_value=None):
            self.assertEqual(b._mixer_track_ends(channel), (top, bottom))

    def test_the_grab_reanchors_at_an_end_and_forgets_the_press_value(self):
        grab = lift_rollback.Grab(300, 120.0, "v")
        self.assertEqual(grab.track(300 - 100, (100.0, 400.0)), 100.0)
        self.assertEqual(grab.track(300 - 90, (100.0, 400.0)), 110.0, "reversal moves at once")
        self.assertFalse(grab.is_press(grab.handle))

    def test_the_history_is_pruned_by_time(self):
        tracker = lift_rollback.LiftRollback()
        tracker.start(3, 0.0)
        for i in range(1, 5000):
            tracker.note(3, i * 0.024)
        self.assertLessEqual(len(tracker._reports), 6, "the window plus its anchor")
        t = 5000 * 0.024
        tracker.note(5, t - 0.03)  # drift inside the window: back to the anchor before it
        self.assertEqual(tracker.release(t=t), 3)


# -- the colour picker and brightness through the real input paths ------------------------


class PickerAndBrightnessPathTests(_BrowserCase):
    def picker(self):
        from patch_browser.ui_theme import THEME_VIEW_PICKER

        self.clock = patch_clock(self)
        b = self._make_browser(fx_enabled=False)
        b.screen_state = Screen.THEME
        b._picker_rgb = (10, 120, 200)
        b._picker_slider_rects = {"r": Rect(100, 300, 255, 30), "g": Rect(100, 340, 255, 30), "b": Rect(100, 380, 255, 30)}
        for patcher in (
            mock.patch.object(b, "_theme_view", return_value=THEME_VIEW_PICKER),
            mock.patch.object(b, "_set_picker_rgb", side_effect=lambda rgb: setattr(b, "_picker_rgb", rgb)),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        return b

    def test_the_colour_picker_press_drag_and_lift(self):
        for path in PATHS:
            with self.subTest(path=path):
                b = self.picker()
                y = 395
                x = 100 + 200  # the blue slider; blue is 200 of 255
                send(path, b, self.clock, "down", (x + 20, y), 0.0)
                self.assertEqual(b._picker_rgb, (10, 120, 200), "no jump on the press")
                send(path, b, self.clock, "motion", (x + 20 + 30, y), 0.2)
                self.assertEqual(b._picker_rgb[2], 230)
                send(path, b, self.clock, "motion", (x + 20 + 32, y), 1.67)  # lift drift, 2 px
                send(path, b, self.clock, "up", (x + 20 + 32, y), 1.70)
                self.assertEqual(b._picker_rgb[2], 230, "the drift is undone")

    def test_the_colour_picker_tap_with_drift_changes_nothing(self):
        for path in PATHS:
            with self.subTest(path=path):
                b = self.picker()
                send(path, b, self.clock, "down", (320, 395), 0.0)
                send(path, b, self.clock, "motion", (322, 395), 0.04)
                send(path, b, self.clock, "up", (322, 395), 0.07)
                self.assertEqual(b._picker_rgb, (10, 120, 200))

    def test_brightness_through_the_input_paths_with_stamped_reports(self):
        for path in PATHS:
            with self.subTest(path=path):
                clock = patch_clock(self)
                b = self._make_browser(fx_enabled=False)
                b._open_brightness_modal()
                b._brightness_modal_slider_rect = Rect(100, 200, 500, 40)
                b.brightness_percent = 50
                send(path, b, clock, "down", (400, 220), 0.0)
                self.assertEqual(b.brightness_percent, 50, "no jump on the press")
                send(path, b, clock, "motion", (440, 220), 0.2)  # +40 px of 500 = +8 %
                self.assertEqual(b.brightness_percent, 58)
                send(path, b, clock, "motion", (442, 220), 1.67)  # lift drift
                send(path, b, clock, "up", (442, 220), 1.70)
                self.assertEqual(b.brightness_percent, 58, "the drift is undone")

    def test_brightness_evdev_burst_keeps_its_stamps(self):
        clock = patch_clock(self)
        b = self._make_browser(fx_enabled=False)
        b._open_brightness_modal()
        b._brightness_modal_slider_rect = Rect(100, 200, 500, 40)
        b.brightness_percent = 50
        clock.t = T0 + 9.0
        for at, kind, pos in [(0.0, "down", (400, 220)), (0.2, "motion", (440, 220)),
                              (1.67, "motion", (442, 220)), (1.70, "up", (442, 220))]:
            b._evdev_touch_queue.put((kind, pos, T0 + at))
        b._drain_evdev_touch_queue()
        self.assertEqual(b.brightness_percent, 58)


if __name__ == "__main__":
    unittest.main()
