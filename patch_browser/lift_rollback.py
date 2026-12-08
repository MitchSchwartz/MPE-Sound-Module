"""Lift-off rollback: a fader keeps the position the finger held, not the one
it rolled off at.

A finger leaving a capacitive panel moves the contact's centre by a few px in
its last one to three reports, and a fader that follows the finger moves with
them, so the value the player set shifts on release. A `LiftRollback` keeps the
drag's recent positions; on release it says which position to restore, or None
to keep the last one. The rule and its constants are in `touch_ui_constants`
(LIFT_*). One axis per drag: y for the vertical faders, x for the horizontal
sliders.

Cost: one `time.monotonic()` and one deque append per motion event, and a scan
of at most LIFT_SAMPLES tuples per release. No I/O.
"""

from __future__ import annotations

import time
from collections import deque
from typing import Callable

from patch_browser.touch_ui_constants import (
    LIFT_JITTER_MAX_PX,
    LIFT_ROLLBACK_S,
    LIFT_SAMPLES,
    LIFT_SETTLE_PX,
    LIFT_SETTLE_S,
)

Sample = tuple[float, int]


def settled_coord(samples: list[Sample], now: float) -> int | None:
    """The position to restore at a release at `now`, or None to keep the last.

    `samples` are (monotonic time, position), oldest first, the press first. A
    position holds until the next sample, so a finger held still (no reports)
    counts as settled at its last position.
    """
    if len(samples) < 2:
        return None  # a tap: the press set the value and nothing moved it
    last = samples[-1][1]
    cutoff = now - LIFT_ROLLBACK_S
    before = [s for s in samples if s[0] <= cutoff]
    if before:
        anchor = before[-1][1]
        window_start = cutoff - LIFT_SETTLE_S
        held = [c for t, c in before if t > window_start]
        prior = [c for t, c in before if t <= window_start]
        if prior:
            held.append(prior[-1])  # where the finger was as the window opened
        if max(held) - min(held) > LIFT_SETTLE_PX:
            return None  # still moving at the cutoff: the last position stands
    else:
        # The whole touch is shorter than the cutoff: every report after the
        # press is landing or lift noise, unless it is a flick (below).
        anchor = samples[0][1]
    if anchor == last or abs(last - anchor) > LIFT_JITTER_MAX_PX:
        return None  # nothing to undo, or a deliberate move after settling
    return anchor


class LiftRollback:
    """One drag's recent positions on one axis."""

    __slots__ = ("_clock", "_samples")

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._samples: deque[Sample] = deque(maxlen=LIFT_SAMPLES)

    def start(self, coord: int) -> None:
        """A press: a new drag starts at `coord`."""
        self._samples.clear()
        self._samples.append((self._clock(), int(coord)))

    def note(self, coord: int) -> None:
        """A move the control followed. Ignored with no drag started."""
        if self._samples:
            self._samples.append((self._clock(), int(coord)))

    def clear(self) -> None:
        self._samples.clear()

    def release(self, final: int | None = None) -> int | None:
        """The drag ends. `final` is the lift's own position, for a control that
        applies it. Returns the position to restore, or None to keep the last.
        The drag is over either way."""
        if final is not None:
            self.note(final)
        try:
            return settled_coord(list(self._samples), self._clock())
        finally:
            self._samples.clear()


def lift_tracker(host, attr: str) -> LiftRollback:
    """The host's tracker named `attr`, made on first use. The host may carry
    `_lift_clock` (a monotonic clock) for tests."""
    tracker = getattr(host, attr, None)
    if tracker is None:
        tracker = LiftRollback(getattr(host, "_lift_clock", None) or time.monotonic)
        setattr(host, attr, tracker)
    return tracker
