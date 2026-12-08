"""Mixer fader column model for the touch patch browser."""

from __future__ import annotations

from dataclasses import dataclass

from patch_browser.geometry import Rect

#: Under each fader's track: the value line starts this far below it...
FADER_VALUE_DY = 6
#: ...and the name line this far. The draw and the Effect label's caret
#: (`touch_browser_fx_effect_modal`) both place text from these.
FADER_NAME_DY = 24

#: The Oct fader's id (`mixer_controls.OctaveControl`).
OCTAVE_CHANNEL_ID = "octave"
#: The least gap between a fader row's columns.
FADER_MIN_GAP = 4


def row_columns(x: int, width: int, widths: list[int], min_gap: int = FADER_MIN_GAP) -> list[int]:
    """Each column's left edge, the columns spread evenly across `width`, at
    least `min_gap` apart."""
    gap = max(min_gap, (width - sum(widths)) // (len(widths) + 1))
    out, at = [], x + gap
    for w in widths:
        out.append(at)
        at += w + gap
    return out


@dataclass
class MixerChannel:
    """Vertical mixing-board fader column."""

    channel_id: str
    label: str
    min_value: float
    max_value: float
    enabled: bool
    column_rect: Rect
    track_rect: Rect
    #: The slot this column belongs to (a Rack card's fader), or None for the
    #: Patch screen's, which always follow the active tab.
    engine: str | None = None

    @property
    def key(self) -> tuple[str | None, str]:
        """What drag, double-tap and persist state key on: two slots' "effect"
        faders share a channel id and must never be taken for one another."""
        return (self.engine, self.channel_id)

    @property
    def press_rect(self) -> Rect:
        """Where a finger-down takes the fader: the track (the thumb travels
        inside it) down to where the value line starts, across the column's
        width. The value and name lines under the track are text: a tap on
        them must not set the level from below the track (its minimum)."""
        column, track = self.column_rect, self.track_rect
        return Rect(column.x, track.y, column.w, track.h + FADER_VALUE_DY)


def channel_slot(channel) -> str | None:
    """The slot a channel belongs to (a Rack fader's), or None for the Patch
    screen's, which follow the active tab. Tolerates a channel-like object that
    has no such field."""
    return getattr(channel, "engine", None)
