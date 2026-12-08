"""Lift-off rollback: a fader keeps the position the finger held, not the one
it rolled off at.

A finger leaving a capacitive panel moves the contact's centre by a few px in
its last one or two reports, and a fader that follows the finger moves with
them, so the value the player set shifts on release. A `LiftRollback` keeps the
drag's recent positions; on release it says which position to restore, or None
to keep the last one. One axis per drag: y for the vertical faders, x for the
horizontal sliders.

The rule counts reports, not milliseconds: the main loop drains reports a frame
at a time, so their timing is the frame's, and a stalled frame hands over a
whole drag at once. A count is the same either way. On release, at most the
last LIFT_DROP_REPORTS reports are dropped, and only when:

* the LIFT_SETTLE_REPORTS reports before them lie within LIFT_SETTLE_PX of each
  other (the finger was still just before the lift; a deliberate move is not);
* the dropped reports moved more than LIFT_SETTLE_PX from that settled point,
  and no more than LIFT_JITTER_MAX_PX (bigger is a flick, not lift noise);
* none of them reached or passed an end of the track: a flick to the end
  always lands on the end.

A touch with fewer reports than that is a tap: it goes back to the press only
when no report left MIXER_DRAG_THRESHOLD_PX of it, else keeps the last.

Cost: one deque append per motion event, and a few comparisons over at most
LIFT_SAMPLES ints per release. No clock, no I/O.
"""

from __future__ import annotations

from collections import deque

from patch_browser.touch_ui_constants import (
    LIFT_DROP_REPORTS,
    LIFT_JITTER_MAX_PX,
    LIFT_SAMPLES,
    LIFT_SETTLE_PX,
    LIFT_SETTLE_REPORTS,
    MIXER_DRAG_THRESHOLD_PX,
)


def _at_end(coord: int, ends: tuple[int, int] | None) -> bool:
    return ends is not None and (coord <= min(ends) or coord >= max(ends))


def settled_coord(coords: list[int], ends: tuple[int, int] | None = None) -> int | None:
    """The position to restore at a release, or None to keep the last.

    `coords` are the drag's reports in order, the press first. `ends` are the
    positions where the control's value stops changing (either order); a
    report at or past one is never rolled back.
    """
    n = len(coords)
    if n < 2:
        return None  # a tap with no move: the press set the value
    last = coords[-1]
    if n < LIFT_DROP_REPORTS + LIFT_SETTLE_REPORTS:
        # Too short to have settled: a tap. Back to the press only when the
        # whole touch stayed within the drag threshold of it.
        press = coords[0]
        if last == press or _at_end(last, ends):
            return None
        if all(abs(c - press) <= MIXER_DRAG_THRESHOLD_PX for c in coords):
            return press
        return None
    for drop in range(LIFT_DROP_REPORTS, 0, -1):
        dropped = coords[n - drop:]
        settled = coords[n - drop - LIFT_SETTLE_REPORTS:n - drop]
        if max(settled) - min(settled) > LIFT_SETTLE_PX:
            continue  # still moving before these reports
        anchor = settled[-1]
        moved = max(abs(c - anchor) for c in dropped)
        if moved <= LIFT_SETTLE_PX or moved > LIFT_JITTER_MAX_PX:
            return None  # no lift move to undo, or a deliberate flick
        if any(_at_end(c, ends) for c in dropped):
            return None  # reached the end: the end stands
        return anchor
    return None


class LiftRollback:
    """One drag's recent positions on one axis."""

    __slots__ = ("_coords",)

    def __init__(self) -> None:
        self._coords: deque[int] = deque(maxlen=LIFT_SAMPLES)

    def start(self, coord: int) -> None:
        """A press: a new drag starts at `coord`."""
        self._coords.clear()
        self._coords.append(int(coord))

    def note(self, coord: int) -> None:
        """A move the control followed. Ignored with no drag started."""
        if self._coords:
            self._coords.append(int(coord))

    def clear(self) -> None:
        self._coords.clear()

    def release(self, final: int | None = None, ends: tuple[int, int] | None = None) -> int | None:
        """The drag ends. `final` is the lift's own position, for a control that
        applies it; `ends` as in `settled_coord`. Returns the position to
        restore, or None to keep the last. The drag is over either way."""
        if final is not None and self._coords and int(final) != self._coords[-1]:
            self.note(final)  # (the lift often repeats the last report: not a new one)
        try:
            return settled_coord(list(self._coords), ends)
        finally:
            self._coords.clear()


def lift_tracker(host, attr: str) -> LiftRollback:
    """The host's tracker named `attr`, made on first use."""
    tracker = getattr(host, attr, None)
    if tracker is None:
        tracker = LiftRollback()
        setattr(host, attr, tracker)
    return tracker
