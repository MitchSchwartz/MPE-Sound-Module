"""Lift-off rollback and grab: what a fader does under a finger.

Grab. Pressing a fader never changes its value. Nothing moves until the
finger moves, and then the value follows the finger's displacement from the
press: the handle's position at the press plus (finger now minus finger at
the press). A `Grab` holds those numbers and the value at the press. Two
refinements:

* Dead zone. Until the finger has moved more than LIFT_JITTER_MAX_PX from the
  press, nothing is written (`Grab.live`), so a tap with the panel's lift
  drift changes no state, whatever the control does with a write (an unpinned
  Level stays unpinned). A release that never went live writes nothing.
* Ends. When the finger is past an end of the track the grab re-anchors there,
  so reversing moves the value at once, with no dead travel.

Lift. A finger leaving a capacitive panel moves the contact's centre by a pixel
or two in its last reports, and a fader that follows the finger moves with
them, so the value the player set shifts on release. The panel reports only
when the position changes (about every 24 ms while moving, nothing while the
finger is still) and sends no position at the lift, so the drift shows as a
small step in the last ~50 ms. A `LiftRollback` keeps the drag's reports with
their times (seconds, monotonic; the caller stamps them when the report
arrived, not when the loop got to it) and on release says which position to
restore, or None to keep the last. One axis per drag: y for the vertical
faders, x for the horizontal sliders.

The rule is by time, not by count. At release time T the reports newer than
T - LIFT_WINDOW_S are the lift's candidates. Let A be the last report at or
before that cutoff (the press counts as a report; a touch shorter than the
window has only its press to fall back on). If candidates exist and all lie
within LIFT_JITTER_MAX_PX of A, restore A; otherwise keep the last. A move
bigger than the cap (a flick, to an end or not) always stands, and drift of
the cap or less is undone even into an end. A still finger sends nothing, so a
long hold protects everything before it; a move older than the window stands.

Cost: one deque append per motion event, pruned by time to the window plus its
anchor, and a pass over those entries per release. No I/O; the clock is read
only by `touch_time`.
"""

from __future__ import annotations

import time
from collections import deque

from patch_browser.touch_ui_constants import LIFT_JITTER_MAX_PX, LIFT_WINDOW_S


def touch_time(host) -> float:
    """The time of the touch report being handled, in monotonic seconds: the
    stamp the evdev reader gave it (`_touch_report_t`, set while the loop
    handles it), else now (SDL pointer events are handled as they arrive)."""
    stamped = getattr(host, "_touch_report_t", None)
    return time.monotonic() if stamped is None else stamped


def settled_coord(reports: list[tuple[float, float]], t: float) -> float | None:
    """The position to restore at a release at time `t`, or None to keep the last.

    `reports` are the drag's (coord, time) pairs in order, the press first.
    """
    if len(reports) < 2:
        return None  # a tap with no move: nothing to undo
    cutoff = t - LIFT_WINDOW_S
    before = [i for i, (_c, ts) in enumerate(reports) if ts <= cutoff]
    anchor_index = before[-1] if before else 0  # a short touch: its press
    anchor = reports[anchor_index][0]
    candidates = [c for c, ts in reports[anchor_index + 1:] if ts > cutoff]
    if not candidates:
        return None
    if any(abs(c - anchor) > LIFT_JITTER_MAX_PX for c in candidates):
        return None
    return anchor


class LiftRollback:
    """One drag's reports on one axis."""

    __slots__ = ("_reports",)

    def __init__(self) -> None:
        self._reports: deque[tuple[float, float]] = deque()

    def start(self, coord: float, t: float) -> None:
        """A press: a new drag starts at `coord`, `t` seconds."""
        self._reports.clear()
        self._reports.append((coord, t))

    def note(self, coord: float, t: float) -> None:
        """A move the control followed. Ignored with no drag started."""
        if self._reports:
            self._reports.append((coord, t))
            # Keep the window and its anchor: the newest report at or before
            # the cutoff, and everything after. A later release only moves the
            # cutoff later, so nothing older is ever needed.
            cutoff = t - LIFT_WINDOW_S
            while len(self._reports) > 1 and self._reports[1][1] <= cutoff:
                self._reports.popleft()

    def clear(self) -> None:
        self._reports.clear()

    def release(self, final: float | None = None, t: float | None = None) -> float | None:
        """The drag ends at time `t` (now when omitted). `final` is the lift's
        own position, for a control that applies it. Returns the position to
        restore, or None to keep the last. The drag is over either way."""
        t = time.monotonic() if t is None else t
        if final is not None and self._reports and final != self._reports[-1][0]:
            self.note(final, t)  # (the lift often repeats the last report: not a new one)
        try:
            return settled_coord(list(self._reports), t)
        finally:
            self._reports.clear()


def lift_tracker(host, attr: str) -> LiftRollback:
    """The host's tracker named `attr`, made on first use."""
    tracker = getattr(host, attr, None)
    if tracker is None:
        tracker = LiftRollback()
        setattr(host, attr, tracker)
    return tracker


class Grab:
    """Where a press took hold: the finger's coordinate, the handle's
    coordinate (the same mapping the control draws with) and the value then.
    `live` turns on when the finger leaves the dead zone; `value` is None once
    the grab has been re-anchored at an end (the press value no longer applies).
    """

    __slots__ = ("press", "handle", "value", "live", "origin")

    def __init__(self, press: float, handle: float, value) -> None:
        self.press = press
        self.origin = press  # where the finger came down: the dead zone is measured from here, always
        self.handle = handle
        self.value = value
        self.live = False

    def at(self, coord: float) -> float:
        """The effective position for a finger at `coord`: the handle moved by
        the finger's displacement since the press."""
        return self.handle + (coord - self.press)

    def track(self, coord: float, ends: tuple[float, float] | None = None) -> float:
        """The effective position for a move to `coord`. Past an end of the
        track the grab re-anchors there (so a reversal moves at once). Turns
        `live` on once the finger has left the dead zone around where it came
        down; the caller writes only while it is on.
        Re-anchoring never resets the dead zone."""
        if abs(coord - self.origin) > LIFT_JITTER_MAX_PX:
            self.live = True
        eff = self.at(coord)
        if ends is not None:
            lo, hi = min(ends), max(ends)
            if eff < lo or eff > hi:
                eff = lo if eff < lo else hi
                self.press, self.handle, self.value = coord, eff, None
        return eff

    def is_press(self, effective: float) -> bool:
        return self.value is not None and effective == self.handle
