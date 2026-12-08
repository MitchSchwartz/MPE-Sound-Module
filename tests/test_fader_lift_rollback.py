"""Lift-off rollback: a fader keeps the value the settled finger held, not the
one it rolled off the glass at.

As a finger leaves a capacitive panel its last few reports move the contact's
centre by a few px, and a fader that follows the finger moved with them, so a
value set by a held finger shifted on release. Each case drives a real gesture
through the browser's own input paths with an injected clock: a settled finger
then a small burst at the lift gets the value from before the burst (and that
is the value saved); a release still moving, or a flick after settling, keeps
its last value; a tap keeps its value; a double-tap still resets.
"""

from __future__ import annotations

import unittest
from unittest import mock

from tests.fake_pygame import install_fake_pygame

install_fake_pygame()

from patch_browser import lift_rollback  # noqa: E402
from patch_browser.geometry import Rect  # noqa: E402
from patch_browser.touch_ui_constants import (  # noqa: E402
    LIFT_JITTER_MAX_PX,
    LIFT_ROLLBACK_S,
    LIFT_SETTLE_PX,
)
from patch_browser.touch_ui_enums import Screen  # noqa: E402
from patch_browser.ui_theme import THEME_VIEW_PICKER  # noqa: E402
from tests import test_fx_touch_ui as fx_ui  # noqa: E402
from tests.test_fx_touch_ui import C, D, _BrowserCase  # noqa: E402
from tests.test_rack_home import center  # noqa: E402
from tests.test_rack_faders import ENGINES, _FadersCase  # noqa: E402
from tests.test_vol_chip import _ChipCase  # noqa: E402

PATHS = ("pygame", "evdev")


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


def settled_then_burst(at, settle, burst_dir=1):
    """Press 40 px off, settle on `at` (held still), then a lift burst of 6 and
    12 px; the lift comes 40 ms after the burst starts."""
    x, y = at
    return [
        (0.00, "down", (x, y + 40 * burst_dir)),
        (0.05, "motion", (x, y + 1)),
        (0.15, "motion", (x, y)),
        (0.30, "motion", (x, y)),
        (0.30, "mark", None),
        (0.60, "motion", (x, y + 6 * burst_dir)),
        (0.62, "motion", (x, y + 12 * burst_dir)),
        (0.64, "up", (x, y + 12 * burst_dir)),
    ]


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
    def test_a_settled_finger_gets_back_its_position_before_the_burst(self):
        samples = [(0.0, 200), (0.1, 150), (0.3, 150), (0.60, 156), (0.62, 162)]
        self.assertEqual(lift_rollback.settled_coord(samples, 0.64), 150)

    def test_still_moving_at_the_cutoff_keeps_the_last(self):
        samples = [(i * 0.016, 300 - 10 * i) for i in range(20)]
        self.assertIsNone(lift_rollback.settled_coord(samples, samples[-1][0] + 0.004))

    def test_a_move_past_the_jitter_bound_after_settling_keeps_the_last(self):
        burst = LIFT_JITTER_MAX_PX + 1
        samples = [(0.0, 150), (0.3, 150), (0.60, 150 + burst)]
        self.assertIsNone(lift_rollback.settled_coord(samples, 0.62))
        samples = [(0.0, 150), (0.3, 150), (0.60, 150 + LIFT_JITTER_MAX_PX)]
        self.assertEqual(lift_rollback.settled_coord(samples, 0.62), 150)

    def test_settled_is_the_settle_bound_over_the_window_before_the_cutoff(self):
        # Wobbling by exactly the bound is settled; one px more is not.
        ok = [(0.0, 150), (0.40, 150 + LIFT_SETTLE_PX), (0.50, 150), (0.66, 158)]
        self.assertEqual(lift_rollback.settled_coord(ok, 0.68), 150)
        moving = [(0.0, 150), (0.40, 150 + LIFT_SETTLE_PX + 1), (0.50, 150), (0.66, 158)]
        self.assertIsNone(lift_rollback.settled_coord(moving, 0.68))

    def test_a_position_holds_until_the_next_report(self):
        # The finger moved early, then sat still with no reports: settled.
        samples = [(0.0, 300), (0.05, 150), (2.00, 157)]
        self.assertEqual(lift_rollback.settled_coord(samples, 2.01), 150)
        # The report that opens the window counts as where the finger was.
        samples = [(0.0, 300), (0.40, 150), (0.50, 160), (0.66, 162)]
        self.assertIsNone(lift_rollback.settled_coord(samples, 0.68))

    def test_a_tap_and_a_touch_shorter_than_the_cutoff(self):
        self.assertIsNone(lift_rollback.settled_coord([(0.0, 150)], 0.1), "a tap: nothing to undo")
        self.assertEqual(lift_rollback.settled_coord([(0.0, 150), (0.03, 155)], 0.04), 150)
        self.assertIsNone(lift_rollback.settled_coord([(0.0, 150), (0.03, 250)], 0.04), "a quick flick")

    def test_the_cutoff_is_the_constant(self):
        # A burst that starts just inside the cutoff is undone; one just before it is the value.
        inside = [(0.0, 150), (0.3, 150), (1.0 - LIFT_ROLLBACK_S + 0.001, 158)]
        self.assertEqual(lift_rollback.settled_coord(inside, 1.0), 150)
        before = [(0.0, 150), (0.3, 150), (1.0 - LIFT_ROLLBACK_S - 0.001, 158)]
        self.assertIsNone(lift_rollback.settled_coord(before, 1.0), "158 is what it held at the cutoff")

    def test_the_tracker_ends_the_drag_on_release(self):
        clock = Clock()
        tracker = lift_rollback.LiftRollback(clock)
        tracker.note(10)  # no drag started: ignored
        tracker.start(100)
        clock.t += 0.3
        tracker.note(100)
        clock.t += 0.3
        self.assertEqual(tracker.release(final=105), 100)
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
        b._lift_clock = self.clock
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
                    play(path, b, self.clock, settled_then_burst(at, 0.3, direction),
                         on_mark=lambda: held.append(self.policy.depth))
                    self.assertAlmostEqual(held[0], self.value_at(b, channel, at[1]))
                    self.assertAlmostEqual(self.policy.depth, held[0], msg="the burst is undone")
                    self.assertEqual(len(self.saved), 1)
                    self.assertAlmostEqual(self.saved[0], held[0], msg="the value saved is the rolled-back one")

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
        play("pygame", b, self.clock, settled_then_burst(at, 0.3))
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
                        b._lift_clock = clock = Clock()
                        ch = self.channel(b, engine, channel_id)
                        at = (ch.column_rect.centerx, ch.track_rect.y + ch.track_rect.h // 2)
                        held = []
                        play(path, b, clock, settled_then_burst(at, 0.3), on_mark=lambda: held.append(b._mixer_value(ch)))
                        self.assertAlmostEqual(b._mixer_value(ch), held[0], places=6)


# -- the Vol popover (its own release path) ----------------------------------------


class VolPopoverTests(_ChipCase):
    def test_settled_then_a_lift_burst_keeps_the_volume_before_the_burst(self):
        for path in self.PATHS:
            with self.subTest(path=path):
                b = self.make()
                clock = Clock()
                b._lift_clock = clock
                self.tap(path, b, center(b.vol_chip_rect))
                ch = b.vol_channel
                at = (ch.column_rect.centerx, ch.track_rect.y + ch.track_rect.h // 2)
                held = []
                play(path, b, clock, settled_then_burst(at, 0.3), on_mark=lambda: held.append(b.volume_level))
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
                b._lift_clock = clock = Clock()
                level, track = self._slider(b, self.CHORUS)
                y = level.y + level.h // 2
                x = self._x_for(track, 0.5)
                held = []
                script = [
                    (0.00, "down", (x - 40, y)),
                    (0.05, "motion", (x, y)),
                    (0.30, "motion", (x, y)),
                    (0.30, "mark", None),
                    (0.60, "motion", (x + 7, y)),
                    (0.64, "up", (x + 11, y)),
                ]
                play(path, b, clock, script, on_mark=lambda: held.append(self.policy.level(self.CHORUS)))
                self.assertEqual(self.policy.level(self.CHORUS), held[0])
                self.assertEqual(self._route_levels()[self.CHORUS], held[0], "the level written is the held one")

    def test_a_release_still_moving_lands_the_lift_position(self):
        for path in PATHS:
            with self.subTest(path=path):
                b = self._open(mask=C | D)
                b._lift_clock = clock = Clock()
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
        b._lift_clock = self.clock = Clock()
        return b

    def test_brightness_settled_then_a_lift_burst_keeps_the_level_before_it(self):
        b = self.make()
        b._open_brightness_modal()
        b._brightness_modal_slider_rect = Rect(100, 200, 500, 40)
        y = 220
        script = [
            (0.00, "down", (300, y)),
            (0.05, "motion", (350, y)),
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
                        (0.30, "motion", (355, 215)),
                        (0.60, "motion", (361, 215)),
                        (0.62, "motion", (367, 215)),
                        (0.64, "up", (367, 215)),
                    ]
                    play(path, b, self.clock, script)
                self.assertEqual(b._picker_rgb[0], round((355 - 100) / 510 * 255))


if __name__ == "__main__":
    unittest.main()
