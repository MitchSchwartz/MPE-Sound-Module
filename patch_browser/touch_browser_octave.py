"""Each slot's Oct stepper: − value +, on a Rack card's fader area and on the
Patch screen beside Level (`rack_octave`).

The stepper is a column of the fader row, as wide as a fader: + at the top of
the track's height, the value in the middle, − at the foot, and "Oct" on the
fader names' line. Up is up an octave. At the range's end the button in that
direction is greyed and does nothing. A slot with no patch shows no Oct.

A button acts on a tap: the press and the release both on it, the finger
moving less than the tap threshold in between. The buttons are inset from the
column's sides; a press in that edge, on a Rack card where a fader is only a
few pixels away, is that fader's (a finger aimed at Level's handle that lands
a few pixels wide still moves Level and never steps Oct). A press on a drawn
button never moves a fader. The live
value is written at the tap: the MIDI router follows the file, and the next
note-on plays at the new Oct.
"""

from __future__ import annotations

from dataclasses import dataclass

import pygame

from patch_browser import rack_octave, soft_skin
from patch_browser.geometry import Rect
from patch_browser.mixer import FADER_NAME_DY
from patch_browser.touch_ui_constants import FADER_COLUMN_W, TAP_MOVE_THRESHOLD_PX
from patch_browser.ui_theme import INSTRUMENT, soft_tone

OCTAVE_LABEL = "Oct"
#: The id the stepper's column takes in a fader row: it goes right after Level.
OCTAVE_AFTER = "level"
#: The stepper's column: narrower than a fader's, so a card with three
#: faders still has room for it. Its buttons are this wide, and this tall at
#: most (a short card shares its track's height).
OCTAVE_COLUMN_W = 44
OCTAVE_BUTTON_H = 44
#: The least gap between a row's columns when the stepper is in it (a row
#: without one keeps its own).
OCTAVE_MIN_GAP = 4
#: When the faders up to Level and the stepper fit in the room left of the
#: next fader's own place (with at least this gap), they are packed there and
#: every fader after the stepper keeps the place it has without one.
OCTAVE_PACK_GAP = 8
#: The stepper's buttons are inset this far from its column's sides. A press
#: in that edge is the bordering fader's, when the fader's column is no
#: further than this from the stepper's (a Rack card's tight row); otherwise
#: it does nothing.
OCTAVE_EDGE_PX = 6
OCTAVE_GLYPH_HALF = 7


@dataclass(frozen=True)
class OctaveStepper:
    engine: str
    column_rect: Rect
    track_rect: Rect
    minus_rect: Rect
    plus_rect: Rect


def row_columns(x: int, width: int, widths: list[int], min_gap: int) -> list[int]:
    """Each column's left edge, the columns spread evenly across `width`."""
    gap = max(min_gap, (width - sum(widths)) // (len(widths) + 1))
    out, at = [], x + gap
    for w in widths:
        out.append(at)
        at += w + gap
    return out


def octave_row(x: int, width: int, count: int, octave_at: int | None, base_gap: int) -> tuple[list[int], int | None]:
    """The fader columns' left edges and the stepper's (None: no stepper).

    The faders are first spread as they are with no stepper. When the faders
    before the stepper and the stepper itself fit, at `OCTAVE_PACK_GAP` or
    more, in the room left of the next fader's place, they are packed there:
    the faders after it (Patch mod, Effect) keep their places, and their
    labels the room they had. Otherwise every column is spread evenly at
    `OCTAVE_MIN_GAP` or more."""
    plain = row_columns(x, width, [FADER_COLUMN_W] * count, base_gap)
    if octave_at is None:
        return plain, None
    end = plain[octave_at] if octave_at < count else x + width
    packed_w = [FADER_COLUMN_W] * octave_at + [OCTAVE_COLUMN_W]
    if (end - x - sum(packed_w)) // (len(packed_w) + 1) >= OCTAVE_PACK_GAP:
        packed = row_columns(x, end - x, packed_w, 0)
        return packed[:-1] + plain[octave_at:], packed[-1]
    widths = [FADER_COLUMN_W] * count
    widths.insert(octave_at, OCTAVE_COLUMN_W)
    xs = row_columns(x, width, widths, OCTAVE_MIN_GAP)
    stepper_x = xs.pop(octave_at)
    return xs, stepper_x


def octave_stepper(engine: str, column_rect: Rect, track_rect: Rect) -> OctaveStepper:
    """The stepper's rects in a fader column: + at the top of the track's
    height, − at its foot, each inset `OCTAVE_EDGE_PX` from the column's sides
    (the edges are the bordering faders'), so the button drawn is exactly the
    area a tap steps."""
    button_h = max(24, min(OCTAVE_BUTTON_H, track_rect.h // 3))
    x, w = column_rect.x + OCTAVE_EDGE_PX, column_rect.w - 2 * OCTAVE_EDGE_PX
    plus = Rect(x, track_rect.y, w, button_h)
    minus = Rect(x, track_rect.bottom - button_h, w, button_h)
    return OctaveStepper(engine, column_rect, track_rect, minus, plus)


class TouchBrowserOctaveMixin:
    """Mixin — expects TouchPatchBrowser host attributes."""

    # --- what a slot shows -------------------------------------------------------

    def _slot_octave(self, engine: str | None) -> int | None:
        """The slot's Oct, or None when it shows no Oct (no patch in it)."""
        provider = self.providers.get(engine) if engine is not None else None
        patch_id = getattr(provider, "level_patch_id", None)
        if provider is None or patch_id is None or patch_id() is None:
            return None
        octaves = getattr(self, "slot_octaves", None)
        return 0 if octaves is None else octaves.get(engine)

    def _pane_octave_engine(self) -> str | None:
        """The Patch screen pane's slot (the open Rack card's, when one is open)."""
        return getattr(self.provider, "engine", None)

    def _octave_column_index(self, ids: list[str], engine: str | None) -> int | None:
        """Where the stepper's column goes in a row of fader ids: right after
        Level, while the slot has a patch. None: no stepper in this row."""
        if OCTAVE_AFTER not in ids or self._slot_octave(engine) is None:
            return None
        return ids.index(OCTAVE_AFTER) + 1

    def _pane_octave_sig(self) -> tuple:
        engine = self._pane_octave_engine()
        return (engine, self._slot_octave(engine) is not None)

    def _live_octave_steppers(self) -> list[OctaveStepper]:
        """The steppers on screen: the open card's pane, the Rack's cards, or the Patch screen's."""
        if self._vol_popover_up():
            return []
        if self._rack_view_up() and getattr(self, "rack_expanded_card", None) is None:
            return list(getattr(self, "rack_steppers", ()))
        return list(getattr(self, "pane_steppers", ()))

    # --- a tap ---------------------------------------------------------------------

    def _step_octave(self, engine: str, delta: int) -> bool:
        """One octave up (+1) or down (−1). False at the range's end, or for a
        slot with no patch: nothing changes."""
        octave = self._slot_octave(engine)
        if octave is None:
            return False
        wanted = octave + delta
        if not rack_octave.OCTAVE_MIN <= wanted <= rack_octave.OCTAVE_MAX:
            return False
        octaves = getattr(self, "slot_octaves", None)
        if octaves is None:
            return False
        octaves.set(engine, wanted, self.providers[engine].level_patch_id())
        self._refresh_engine_slots()  # the scene dot compares Oct
        return True

    def _octave_stepper_down(self, pos: tuple[int, int]) -> bool:
        """A press on a stepper: the press is the stepper's (True), even on a
        greyed button or between its buttons. Nothing steps until the release."""
        self._octave_press = None
        for stepper in self._live_octave_steppers():
            if not stepper.column_rect.contains(*pos):
                continue
            delta = +1 if stepper.plus_rect.contains(*pos) else -1 if stepper.minus_rect.contains(*pos) else 0
            self._octave_press = (stepper.engine, delta, pos)
            return True
        return False

    def _octave_press_moved(self, pos: tuple[int, int]) -> bool:
        press = getattr(self, "_octave_press", None)
        if press is None:
            return True
        dx, dy = pos[0] - press[2][0], pos[1] - press[2][1]
        return (dx * dx + dy * dy) ** 0.5 > TAP_MOVE_THRESHOLD_PX

    def _octave_stepper_motion(self, pos: tuple[int, int]) -> None:
        """A press that travels is no longer a tap."""
        if getattr(self, "_octave_press", None) is not None and self._octave_press_moved(pos):
            self._octave_press = None

    def _octave_stepper_up(self, pos: tuple[int, int]) -> bool:
        """The release: a tap (pressed and released on the same button, not
        moved) steps once. True when the press was the stepper's."""
        press = getattr(self, "_octave_press", None)
        if press is None:
            return False
        moved = self._octave_press_moved(pos)
        self._octave_press = None
        engine, delta, _origin = press
        if delta == 0 or moved:
            return True
        for stepper in self._live_octave_steppers():
            if stepper.engine == engine:
                button = stepper.plus_rect if delta > 0 else stepper.minus_rect
                if button.contains(*pos):
                    self._step_octave(engine, delta)
                break
        return True

    def _octave_edge_channel(self, pos: tuple[int, int], channels):
        """The fader a press in a stepper's edge belongs to: the one fader that
        edge borders, when its column is within `OCTAVE_EDGE_PX` of the
        stepper's and its press area spans the press's height. None for a press
        on or between the buttons, or with no fader that close."""
        for stepper in self._live_octave_steppers():
            column = stepper.column_rect
            if not column.contains(*pos):
                continue
            if pos[0] < column.x + OCTAVE_EDGE_PX:
                side = [(column.x - c.column_rect.right, c) for c in channels if c.column_rect.right <= column.x]
            elif pos[0] >= column.right - OCTAVE_EDGE_PX:
                side = [(c.column_rect.x - column.right, c) for c in channels if c.column_rect.x >= column.right]
            else:
                return None
            if not side:
                return None
            gap, channel = min(side, key=lambda pair: pair[0])
            pressable = channel.press_rect.y <= pos[1] < channel.press_rect.bottom
            return channel if gap <= OCTAVE_EDGE_PX and pressable else None
        return None

    # --- draw ----------------------------------------------------------------------

    def _draw_octave_steppers(self, steppers, engine: str | None = None) -> None:
        for stepper in steppers:
            if engine is None or stepper.engine == engine:
                self._draw_octave_stepper(stepper)

    def _draw_octave_stepper(self, stepper: OctaveStepper) -> None:
        octave = self._slot_octave(stepper.engine)
        if octave is None:
            return
        self._draw_octave_button(stepper.plus_rect, plus=True, live=octave < rack_octave.OCTAVE_MAX)
        self._draw_octave_button(stepper.minus_rect, plus=False, live=octave > rack_octave.OCTAVE_MIN)
        track = stepper.track_rect
        value = self.font_md.render(rack_octave.format_octave(octave), True, self.theme.text)
        self.screen.blit(value, (stepper.column_rect.centerx - value.get_width() // 2,
                                 track.centery - value.get_height() // 2))
        label = self.font_sm.render(OCTAVE_LABEL, True, self.theme.text)
        self.screen.blit(label, (stepper.column_rect.centerx - label.get_width() // 2, track.bottom + FADER_NAME_DY))

    def _draw_octave_button(self, rect: Rect, *, plus: bool, live: bool) -> None:
        """A − or + button. Greyed (dim fill, muted glyph) at the range's end."""
        if self.theme.soft:
            if live:
                soft_skin.draw_raised(self.screen, rect, fill=INSTRUMENT.chip, radius=12)
            else:
                soft_skin.draw_recessed(self.screen, rect, fill=INSTRUMENT.chip, radius=12,
                                        style=soft_skin.WELL_INSET)
            color = soft_tone("chip_text") if live else soft_tone("font_line")
        else:
            fill = self.theme.surface_alt if live else self.theme.surface
            pygame.draw.rect(self.screen, fill, rect.pygame_rect, border_radius=8)
            pygame.draw.rect(self.screen, self.theme.text if live else self.theme.muted, rect.pygame_rect,
                             width=1, border_radius=8)
            color = self.theme.text if live else self.theme.muted
        cx, cy, half = rect.centerx, rect.centery, OCTAVE_GLYPH_HALF
        pygame.draw.line(self.screen, color, (cx - half, cy), (cx + half, cy), 2)
        if plus:
            pygame.draw.line(self.screen, color, (cx, cy - half), (cx, cy + half), 2)
