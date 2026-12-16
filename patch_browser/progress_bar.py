"""Linear progress indicator for the Installing card.

Follows the phone conventions the product owner asked for (2026-12-16):

* Determinate (a known fraction): Material 3 "linear progress indicator,
  determinate" for the fill, plus the OS glint (Windows progress bar, macOS
  animated bar): a soft highlight sweeping left to right over the filled part
  on a loop, so the bar never looks frozen between updates.
* Indeterminate (no fraction): Material 3 indeterminate linear indicator, a
  segment sliding across the track on a loop.

Time-driven from time.monotonic(), never from a frame count.
"""

from __future__ import annotations

import pygame

from patch_browser.geometry import Rect

# Material 3 track thickness is 4 dp; 6 px reads as 4 dp on the 800x480 panel.
PROGRESS_BAR_H = 6
# Space the bar adds to its card: a gap under the text, then the bar.
PROGRESS_BAR_GAP = 10
PROGRESS_BAR_ROOM = PROGRESS_BAR_GAP + PROGRESS_BAR_H
# Windows / macOS glint: one sweep takes about 1.5-2 s.
GLINT_PERIOD_S = 1.8
GLINT_W = 56
GLINT_MIX = 0.45  # how far the glint colour moves from the fill toward the text colour
# Material indeterminate: the moving segment is about 40% of the track.
INDETERMINATE_PERIOD_S = 1.8
INDETERMINATE_FRACTION = 0.4


def _mix(a: tuple, b: tuple, t: float) -> tuple[int, int, int]:
    return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))  # type: ignore[return-value]


def _sweep(now: float, period: float) -> float:
    return (now % period) / period


def progress_bar_parts(track: Rect, fraction: float | None, now: float) -> dict[str, Rect | None]:
    """The rects of the bar: track, fill, glint (determinate), segment (indeterminate)."""
    parts: dict[str, Rect | None] = {"track": track, "fill": None, "glint": None, "segment": None}
    phase = _sweep(now, GLINT_PERIOD_S if fraction is not None else INDETERMINATE_PERIOD_S)
    if fraction is None:
        seg_w = max(1, int(track.w * INDETERMINATE_FRACTION))
        x0 = track.x - seg_w + int((track.w + seg_w) * phase)
        left, right = max(track.x, x0), min(track.right, x0 + seg_w)
        if right > left:
            parts["segment"] = Rect(left, track.y, right - left, track.h)
        return parts
    fraction = max(0.0, min(1.0, fraction))
    fill_w = int(round(track.w * fraction))
    if fill_w <= 0:
        return parts
    parts["fill"] = Rect(track.x, track.y, fill_w, track.h)
    x0 = track.x - GLINT_W + int((fill_w + GLINT_W) * phase)
    left, right = max(track.x, x0), min(track.x + fill_w, x0 + GLINT_W)
    if right > left:
        parts["glint"] = Rect(left, track.y, right - left, track.h)
    return parts


def draw_progress_bar(screen, theme, track: Rect, fraction: float | None, now: float) -> None:
    """Draw the bar; *fraction* None is indeterminate."""
    radius = track.h // 2
    parts = progress_bar_parts(track, fraction, now)
    pygame.draw.rect(screen, theme.surface_alt, parts["track"].pygame_rect, border_radius=radius)
    if parts["fill"] is not None:
        pygame.draw.rect(screen, theme.accent, parts["fill"].pygame_rect, border_radius=radius)
    if parts["glint"] is not None:
        pygame.draw.rect(
            screen, _mix(theme.accent, theme.text, GLINT_MIX), parts["glint"].pygame_rect, border_radius=radius
        )
    if parts["segment"] is not None:
        pygame.draw.rect(screen, theme.accent, parts["segment"].pygame_rect, border_radius=radius)
