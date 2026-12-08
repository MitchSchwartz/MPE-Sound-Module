"""Lift-off rollback: a fader keeps the value the settled finger held, not the
one it rolled off the glass at.

As a finger leaves a capacitive panel its last report or two move the
contact's centre by a few px, and a fader that follows the finger moved with
them, so a value set by a held finger shifted on release. Each case drives a
real gesture through the browser's own input paths and asserts what the player
expects: a still finger then a one- or two-report lift burst gets the value
from before the burst (and that is the value saved); a deliberate nudge, a
drag delivered in one stalled frame, a release still moving and a flick to the
end all keep their last value; a tap keeps its value; a double-tap still
resets. The rule counts reports, so the clock the cases move (frames, stalls)
must not change any outcome.
"""

from __future__ import annotations

import unittest
from unittest import mock

from tests.fake_pygame import install_fake_pygame

install_fake_pygame()

from patch_browser import lift_rollback  # noqa: E402
from patch_browser.geometry import Rect  # noqa: E402
from patch_browser.touch_ui_constants import (  # noqa: E402
    FADER_HANDLE_H,
    LIFT_JITTER_MAX_PX,
    LIFT_SETTLE_PX,
    MIXER_DRAG_THRESHOLD_PX,
)
from patch_browser.touch_ui_enums import Screen  # noqa: E402
from patch_browser.ui_theme import THEME_VIEW_PICKER  # noqa: E402
from tests import test_fx_touch_ui as fx_ui  # noqa: E402
from tests.test_fx_touch_ui import C, D, _BrowserCase  # noqa: E402
from tests.test_rack_home import center  # noqa: E402
from tests.test_rack_faders import ENGINES, _FadersCase  # noqa: E402
from tests.test_vol_chip import _ChipCase  # noqa: E402

PATHS = ("pygame", "evdev")


def json_bass(root):
    import json

    return json.loads((root / "fx-route.json").read_text())["bass_hz"]


class Clock:
    """The browser's gesture clock, moved by hand: no sleeps."""

    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t


def send(path, b, kind, pos) -> None:
    """One touch report through one input path: SDL pointer events into
    `_handle_event`, or the evdev bridge's queue drained as the main loop does."""
    import pygame

    if path == "evdev":
        b._evdev_touch_queue.put((kind, pos))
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
    """Run `script`: (time from the press, kind, pos) steps. A kind of "mark"
    calls `on_mark()` at that point (to read the value the finger held)."""
    start = clock.t
    for at, kind, pos in script:
        clock.t = start + at
        if kind == "mark":
            if on_mark is not None:
                on_mark()
        else:
            send(path, b, kind, pos)


def settled_then_burst(at, burst=(6, 12), burst_dir=1):
    """Press 40 px off, settle on `at` for four reports, then a lift burst of
    one or two reports (`burst`, px from `at`); the lift repeats the last."""
    x, y = at
    script = [(0.00, "down", (x, y + 40 * burst_dir)), (0.05, "motion", (x, y + 1))]
    script += [(0.10 + 0.05 * i, "motion", (x, y)) for i in range(4)]
    script.append((0.30, "mark", None))
    for i, d in enumerate(burst):
        script.append((0.60 + 0.02 * i, "motion", (x, y + d * burst_dir)))
    script.append((0.65, "up", (x, y + burst[-1] * burst_dir)))
    return script


def moving_release(at, step=10):
    """A drag still moving `step` px every 16 ms when it lifts."""
    x, y = at
    script = [(0.0, "down", (x, y + 8 * step))]
    for i in range(1, 9):
        script.append((0.016 * i, "motion", (x, y + (8 - i) * step)))
    script.append((0.016 * 9, "mark", None))
    script.append((0.016 * 9 + 0.004, "up", (x, y)))
    return script


def flick_after_rest(at, dy):
    """Settle on `at`, then a deliberate move of `dy` px inside the cutoff."""
    x, y = at
    return [
        (0.00, "down", (x, y)),
        (0.10, "motion", (x, y + 1)),
        (0.20, "motion", (x, y)),
        (0.55, "motion", (x, y + dy // 2)),
        (0.57, "motion", (x, y + dy)),
        (0.57, "mark", None),
        (0.58, "up", (x, y + dy)),
    ]


# -- the rule itself ------------------------------------------------------------


class SettledCoordTests(unittest.TestCase):
    still = [200, 150, 150, 150, 150]

    def test_a_still_finger_gets_back_its_position_before_a_one_or_two_report_burst(self):
        self.assertEqual(lift_rollback.settled_coord(self.still + [156, 162]), 150)
        self.assertEqual(lift_rollback.settled_coord(self.still + [157]), 150)

    def test_only_the_last_two_reports_are_ever_dropped(self):
        self.assertIsNone(lift_rollback.settled_coord(self.still + [154, 158, 162]))

    def test_a_finger_still_moving_before_the_last_reports_keeps_the_last(self):
        self.assertIsNone(lift_rollback.settled_coord([300 - 10 * i for i in range(20)]))
        # A nudge: 1.6 px a report, so no four reports before the end are still.
        nudge = [150] * 10 + [150 - round(1.6 * i) for i in range(1, 11)]
        self.assertIsNone(lift_rollback.settled_coord(nudge))

    def test_still_is_the_settle_bound_over_the_four_reports(self):
        self.assertEqual(lift_rollback.settled_coord([200, 150, 150 + LIFT_SETTLE_PX, 150, 150, 158, 160]), 150)
        self.assertIsNone(lift_rollback.settled_coord([200, 150, 150 + LIFT_SETTLE_PX + 1, 150, 150, 158, 160]))

    def test_the_burst_must_leave_the_settle_bound_and_stay_inside_the_jitter_bound(self):
        self.assertIsNone(lift_rollback.settled_coord(self.still + [150 + LIFT_SETTLE_PX]), "nothing worth undoing")
        self.assertEqual(lift_rollback.settled_coord(self.still + [150 + LIFT_JITTER_MAX_PX]), 150)
        self.assertIsNone(lift_rollback.settled_coord(self.still + [150 + LIFT_JITTER_MAX_PX + 1]), "a flick")

    def test_a_burst_at_or_past_a_track_end_is_never_rolled_back(self):
        self.assertIsNone(lift_rollback.settled_coord(self.still + [140, 130], ends=(130, 400)))
        self.assertIsNone(lift_rollback.settled_coord(self.still + [140, 120], ends=(400, 130)))
        self.assertEqual(lift_rollback.settled_coord(self.still + [140, 131], ends=(130, 400)), 150)

    def test_a_tap_and_a_touch_too_short_to_settle(self):
        self.assertIsNone(lift_rollback.settled_coord([150]), "a tap: nothing to undo")
        self.assertEqual(lift_rollback.settled_coord([150, 155]), 150, "tap with lift jitter: the press")
        self.assertEqual(lift_rollback.settled_coord([150, 152, 150 + MIXER_DRAG_THRESHOLD_PX]), 150)
        self.assertIsNone(lift_rollback.settled_coord([150, 152, 150 + MIXER_DRAG_THRESHOLD_PX + 1]), "a short drag")
        self.assertIsNone(lift_rollback.settled_coord([150, 155], ends=(155, 400)), "a tap at the end")

    def test_the_tracker_ends_the_drag_on_release(self):
        tracker = lift_rollback.LiftRollback()
        tracker.note(10)  # no drag started: ignored
        tracker.start(200)
        for _ in range(4):
            tracker.note(100)
        tracker.note(108)
        self.assertEqual(tracker.release(final=108), 100, "a lift that repeats the last report is not a report")
        self.assertIsNone(tracker.release(), "released once")


# -- the Patch screen's faders, both input paths -----------------------------------


class PatchScreenFaderTests(_BrowserCase):
    """The Effect fader on the Patch screen: pygame's release funnel and the evdev
    handler's own."""

    def make(self):
        b = self._make_browser(fx_enabled=True)
        b.screen_state = Screen.BROWSER
        b._layout()
        self.policy.set_mask(D)
        self.policy.set_depth(0.5, final=True)
        self.clock = Clock()
        self.saved = []
        real = self.policy.finish_depth

        def finish_depth():
            self.saved.append(self.policy.depth)
            real()

        patcher = mock.patch.object(self.policy, "finish_depth", side_effect=finish_depth)
        patcher.start()
        self.addCleanup(patcher.stop)
        channel = next(c for c in b.mixer_channels if c.channel_id == "effect")
        t = channel.track_rect
        return b, channel, (channel.column_rect.centerx, t.y + t.h // 2)

    def value_at(self, b, channel, y):
        return b._value_from_track_y(channel, y)

    def test_settled_then_a_lift_burst_keeps_the_value_before_the_burst_and_saves_it(self):
        for path in PATHS:
            for direction in (1, -1):
                with self.subTest(path=path, direction=direction):
                    b, channel, at = self.make()
                    held = []
                    play(path, b, self.clock, settled_then_burst(at, burst_dir=direction),
                         on_mark=lambda: held.append(self.policy.depth))
                    self.assertAlmostEqual(held[0], self.value_at(b, channel, at[1]))
                    self.assertAlmostEqual(self.policy.depth, held[0], msg="the burst is undone")
                    self.assertEqual(len(self.saved), 1)
                    self.assertAlmostEqual(self.saved[0], held[0], msg="the value saved is the rolled-back one")

    def test_a_one_report_burst_is_undone_too(self):
        for path in PATHS:
            with self.subTest(path=path):
                b, channel, at = self.make()
                play(path, b, self.clock, settled_then_burst(at, burst=(9,)))
                self.assertAlmostEqual(self.policy.depth, self.value_at(b, channel, at[1]))
                self.assertAlmostEqual(self.saved[-1], self.value_at(b, channel, at[1]))

    # -- what the player expects of deliberate moves (review of #228) --------------

    def run_frames(self, path, b, frames):
        """(frame time, [(kind, pos), ...]): every report of a frame is handled
        at that frame's time, as the main loop drains them."""
        start = self.clock.t
        for at, events in frames:
            self.clock.t = start + at
            for kind, pos in events:
                send(path, b, kind, pos)

    def test_a_deliberate_nudge_after_a_hold_is_kept(self):
        # Held 500 ms, then a 16 px nudge over 80 ms (8 ms reports), lifted at once.
        for path in PATHS:
            with self.subTest(path=path):
                b, channel, (x, y) = self.make()
                frames, t = [(0.0, [("down", (x, y))])], 0.008
                while t < 0.5:
                    frames.append((t, [("motion", (x, y))]))
                    t += 0.008
                for i in range(1, 11):
                    frames.append((t, [("motion", (x, y - round(16 * i / 10)))]))
                    t += 0.008
                frames.append((t + 0.004, [("up", (x, y - 16))]))
                self.run_frames(path, b, frames)
                self.assertAlmostEqual(self.policy.depth, self.value_at(b, channel, y - 16), places=6)

    def test_a_drag_delivered_in_one_stalled_frame_is_kept(self):
        # The Pi is busy: the press and a 20 px drag reach the UI in one late
        # frame, the lift 16 ms later.
        for path in PATHS:
            with self.subTest(path=path):
                b, channel, (x, y) = self.make()
                events = [("down", (x, y))] + [("motion", (x, y - 2 * i)) for i in range(1, 11)]
                self.run_frames(path, b, [(0.25, events), (0.266, [("up", (x, y - 20))])])
                self.assertAlmostEqual(self.policy.depth, self.value_at(b, channel, y - 20), places=6)

    def test_frame_batching_never_changes_the_outcome(self):
        # Held, an 8 px move over 80 ms, held 50 ms, lifted; delivered unbatched
        # and in 16, 50 and 100 ms frames. The move is kept every time.
        import math

        for frame in (None, 0.016, 0.05, 0.1):
            with self.subTest(frame=frame):
                b, channel, (x, y) = self.make()
                raw, t = [(0.0, "down", y)], 0.008
                while t < 0.5:
                    raw.append((t, "motion", y))
                    t += 0.008
                t0 = t
                while t < t0 + 0.08:
                    raw.append((t, "motion", y - round(8 * (t - t0) / 0.08)))
                    t += 0.008
                t1 = t
                while t < t1 + 0.05:
                    raw.append((t, "motion", y - 8))
                    t += 0.008
                raw.append((t, "up", y - 8))
                frames = {}
                for at, kind, yy in raw:
                    key = at if frame is None else math.ceil(at / frame) * frame
                    frames.setdefault(key, []).append((kind, (x, yy)))
                self.run_frames("evdev", b, sorted(frames.items()))
                self.assertAlmostEqual(self.policy.depth, self.value_at(b, channel, y - 8), places=6)

    def test_a_flick_to_the_end_from_near_the_end_lands_on_the_end(self):
        for path in PATHS:
            for still in (4, 8):
                with self.subTest(path=path, still=still):
                    b, channel, _ = self.make()
                    x = channel.column_rect.centerx
                    top = channel.track_rect.y + FADER_HANDLE_H // 2
                    y = top + 15
                    frames = [(0.0, [("down", (x, y))])]
                    frames += [(0.05 * (i + 1), [("motion", (x, y))]) for i in range(still)]
                    frames += [(0.5, [("motion", (x, y - 11))]), (0.52, [("motion", (x, y - 22))]),
                               (0.53, [("up", (x, y - 22))])]
                    self.run_frames(path, b, frames)
                    self.assertEqual(self.policy.depth, 1.0, "flicked to max, lands on max")
                    self.assertEqual(self.saved[-1], 1.0)

    def test_an_evdev_drain_with_a_report_is_a_busy_frame(self):
        # The loop runs at the active frame rate only on busy frames; an evdev
        # drag used to read as idle. An empty queue stays idle.
        b, channel, at = self.make()
        self.assertFalse(b._drain_evdev_touch_queue())
        b._evdev_touch_queue.put(("down", at))
        self.assertTrue(b._drain_evdev_touch_queue())
        b._evdev_touch_queue.put(("up", at))
        self.assertTrue(b._drain_evdev_touch_queue())
        self.assertFalse(b._drain_evdev_touch_queue())

    def test_a_release_still_moving_keeps_its_last_value(self):
        for path in PATHS:
            with self.subTest(path=path):
                b, channel, at = self.make()
                last = []
                play(path, b, self.clock, moving_release(at), on_mark=lambda: last.append(self.policy.depth))
                self.assertAlmostEqual(self.policy.depth, last[0])
                self.assertAlmostEqual(self.saved[-1], last[0])

    def test_a_flick_after_settling_keeps_its_last_value(self):
        for path in PATHS:
            with self.subTest(path=path):
                b, channel, at = self.make()
                last = []
                play(path, b, self.clock, flick_after_rest(at, -80), on_mark=lambda: last.append(self.policy.depth))
                self.assertAlmostEqual(last[0], self.value_at(b, channel, at[1] - 80))
                self.assertAlmostEqual(self.policy.depth, last[0])

    def test_a_tap_keeps_its_tap_value(self):
        for path in PATHS:
            with self.subTest(path=path):
                b, channel, at = self.make()
                play(path, b, self.clock, [(0.0, "down", at), (0.1, "up", at)])
                self.assertAlmostEqual(self.policy.depth, self.value_at(b, channel, at[1]))

    def test_a_tap_with_lift_jitter_keeps_its_tap_value(self):
        for path in PATHS:
            with self.subTest(path=path):
                b, channel, at = self.make()
                x, y = at
                play(path, b, self.clock, [(0.0, "down", at), (0.03, "motion", (x, y + 5)), (0.04, "up", (x, y + 5))])
                self.assertAlmostEqual(self.policy.depth, self.value_at(b, channel, y))
                self.assertAlmostEqual(self.saved[-1], self.value_at(b, channel, y))

    def test_a_double_tap_still_resets(self):
        for path in PATHS:
            with self.subTest(path=path):
                b, channel, at = self.make()
                play(path, b, self.clock, [(0.0, "down", at), (0.05, "up", at), (0.15, "down", at), (0.2, "up", at)])
                self.assertEqual(self.policy.depth, 0.0)

    def test_a_double_tap_after_a_rolled_back_drag_still_resets(self):
        b, channel, at = self.make()
        play("pygame", b, self.clock, settled_then_burst(at))
        play("pygame", b, self.clock, [(0.0, "down", at), (0.05, "up", at), (0.15, "down", at), (0.2, "up", at)])
        self.assertEqual(self.policy.depth, 0.0)


# -- the Rack's card faders ------------------------------------------------------


class RackCardFaderTests(_FadersCase):
    def test_settled_then_a_lift_burst_keeps_the_value_before_the_burst(self):
        for path in PATHS:  # evdev reaches the Rack as injected pointer events
            for engine in ENGINES:
                for channel_id in ("level", "patch_mod", "effect"):
                    with self.subTest(path=path, engine=engine, channel=channel_id):
                        b = self.rack()
                        clock = Clock()
                        ch = self.channel(b, engine, channel_id)
                        at = (ch.column_rect.centerx, ch.track_rect.y + ch.track_rect.h // 2)
                        held = []
                        play(path, b, clock, settled_then_burst(at), on_mark=lambda: held.append(b._mixer_value(ch)))
                        self.assertAlmostEqual(b._mixer_value(ch), held[0], places=6)


# -- the Vol popover (its own release path) ----------------------------------------


class VolPopoverTests(_ChipCase):
    def test_settled_then_a_lift_burst_keeps_the_volume_before_the_burst(self):
        for path in self.PATHS:
            with self.subTest(path=path):
                b = self.make()
                clock = Clock()
                self.tap(path, b, center(b.vol_chip_rect))
                ch = b.vol_channel
                at = (ch.column_rect.centerx, ch.track_rect.y + ch.track_rect.h // 2)
                held = []
                play(path, b, clock, settled_then_burst(at), on_mark=lambda: held.append(b.volume_level))
                self.assertAlmostEqual(held[0], b._value_from_track_y(ch, at[1]))
                self.assertAlmostEqual(b.volume_level, held[0])
                self.assertTrue(b._vol_popover_up())


# -- the effect list's level sliders (horizontal) ------------------------------------


class EffectLevelSliderRollbackTests(_BrowserCase):
    CHORUS = fx_ui.EffectLevelSliderTests.CHORUS
    _browser = fx_ui.EffectPickerTests._browser
    _open = fx_ui.EffectLevelSliderTests._open
    _slider = fx_ui.EffectLevelSliderTests._slider
    _x_for = fx_ui.EffectLevelSliderTests._x_for
    _route_levels = fx_ui.EffectLevelSliderTests._route_levels

    def test_settled_then_a_lift_burst_keeps_the_level_before_the_burst(self):
        for path in PATHS:
            with self.subTest(path=path):
                b = self._open(mask=C | D)
                clock = Clock()
                level, track = self._slider(b, self.CHORUS)
                y = level.y + level.h // 2
                x = self._x_for(track, 0.5)
                held = []
                script = [(0.00, "down", (x - 40, y))]
                script += [(0.05 * (i + 1), "motion", (x, y)) for i in range(4)]
                script += [
                    (0.30, "mark", None),
                    (0.60, "motion", (x + 7, y)),
                    (0.64, "up", (x + 11, y)),
                ]
                play(path, b, clock, script, on_mark=lambda: held.append(self.policy.level(self.CHORUS)))
                self.assertEqual(self.policy.level(self.CHORUS), held[0])
                self.assertEqual(self._route_levels()[self.CHORUS], held[0], "the level written is the held one")

    def test_bass_settled_then_a_lift_burst_keeps_the_crossover_before_it(self):
        from patch_browser.fx_host_protocol import BASS_STEPS_HZ
        from patch_browser.touch_browser_fx_effect_modal import bass_at_x, bass_x

        for path in PATHS:
            with self.subTest(path=path):
                b = self._open(mask=C | D)
                slider, track = b._fx_bass_layout()
                y = slider.y + slider.h // 2
                held_hz = BASS_STEPS_HZ[len(BASS_STEPS_HZ) // 2]
                x = bass_x(track, held_hz)
                # A burst that crosses into the next step, inside the jitter bound.
                burst = next(d for d in range(LIFT_SETTLE_PX + 1, LIFT_JITTER_MAX_PX + 1)
                             if bass_at_x(track, x + d) != held_hz)
                script = [(0.00, "down", (x - 40, y))]
                script += [(0.05 * (i + 1), "motion", (x, y)) for i in range(4)]
                script += [(0.60, "motion", (x + burst, y)), (0.62, "up", (x + burst, y))]
                play(path, b, Clock(), script)
                self.assertEqual(self.policy.bass_hz, held_hz)
                self.assertEqual(json_bass(self.root), held_hz, "the crossover written is the held one")

    def test_a_release_still_moving_lands_the_lift_position(self):
        for path in PATHS:
            with self.subTest(path=path):
                b = self._open(mask=C | D)
                clock = Clock()
                level, track = self._slider(b, self.CHORUS)
                y = level.y + level.h // 2
                script = [(0.0, "down", (self._x_for(track, 0.2), y))]
                for i in range(1, 9):
                    script.append((0.016 * i, "motion", (self._x_for(track, 0.2 + 0.05 * i), y)))
                script.append((0.15, "up", (self._x_for(track, 0.7), y)))
                play(path, b, clock, script)
                self.assertEqual(self.policy.level(self.CHORUS), 0.7)


# -- System settings: brightness, and the theme's colour picker ---------------------


class SettingsSliderTests(_BrowserCase):
    def make(self):
        b = self._make_browser(fx_enabled=False)
        self.clock = Clock()
        return b

    def test_brightness_settled_then_a_lift_burst_keeps_the_level_before_it(self):
        b = self.make()
        b._open_brightness_modal()
        b._brightness_modal_slider_rect = Rect(100, 200, 500, 40)
        y = 220
        script = [
            (0.00, "down", (300, y)),
            (0.05, "motion", (350, y)),
            (0.10, "motion", (350, y)),
            (0.20, "motion", (350, y)),
            (0.30, "motion", (350, y)),
            (0.60, "motion", (356, y)),
            (0.64, "up", (361, y)),
        ]
        handlers = {
            "down": b._handle_brightness_modal_pointer_down,
            "motion": b._handle_brightness_modal_pointer_move,
            "up": b._handle_brightness_modal_pointer_up,
        }
        for at, kind, pos in script:
            self.clock.t = 1000.0 + at
            handlers[kind](pos)
        self.assertEqual(b.brightness_percent, 50)

    def test_brightness_a_moving_release_lands_the_lift_position(self):
        b = self.make()
        b._open_brightness_modal()
        b._brightness_modal_slider_rect = Rect(100, 200, 500, 40)
        b._handle_brightness_modal_pointer_down((150, 220))
        for i in range(1, 9):
            self.clock.t += 0.016
            b._handle_brightness_modal_pointer_move((150 + 40 * i, 220))
        self.clock.t += 0.016
        b._handle_brightness_modal_pointer_up((550, 220))
        self.assertEqual(b.brightness_percent, 90)

    def test_colour_picker_settled_then_a_lift_burst_keeps_the_channel_before_it(self):
        for path in PATHS:  # evdev reaches Settings as injected pointer events
            with self.subTest(path=path):
                b = self.make()
                b.screen_state = Screen.THEME
                b._theme_view_state = THEME_VIEW_PICKER
                b._picker_rgb = (0, 0, 0)
                b._picker_slider_rects = {"r": Rect(100, 200, 510, 30)}
                with mock.patch.object(b, "_set_theme_accent_rgb"):
                    script = [
                        (0.00, "down", (200, 215)),
                        (0.05, "motion", (355, 215)),
                        (0.10, "motion", (355, 215)),
                        (0.20, "motion", (355, 215)),
                        (0.30, "motion", (355, 215)),
                        (0.60, "motion", (361, 215)),
                        (0.62, "motion", (367, 215)),
                        (0.64, "up", (367, 215)),
                    ]
                    play(path, b, self.clock, script)
                self.assertEqual(b._picker_rgb[0], round((355 - 100) / 510 * 255))


if __name__ == "__main__":
    unittest.main()
