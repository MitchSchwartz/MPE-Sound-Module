"""The "modern instrument" look: matte surfaces that read as moulded.

Raised surfaces (cards, buttons, chips, fader caps) carry two soft shadows, a
light one up and to the left and a dark one down and to the right. Recessed
surfaces (fader slots, value wells) carry the same pair on the inside. All
shapes are procedural: no image files.

A soft shadow is a blur, and a blur is too slow to run per frame on the Pi. So
each shadowed shape is rendered once per (size, radius, colours) and kept in
`CACHE`, a byte-bounded LRU. A frame then costs a few blits per shape. Large
shapes keep only the shadow ring (four strips round the edge) and draw their
fill with one `pygame.draw.rect`, so an alpha blit never covers a card's
whole area.

The palette is `ui_theme.INSTRUMENT`; colours that follow the user's accent
come from `ui_theme.accent_tones`. `ui_theme.SOFT_THEME` (base theme "Soft") selects this look (`Theme.soft`);
Flat and Black never call it.
"""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
from functools import lru_cache
from typing import Any, Callable

import pygame

from patch_browser.ui_theme import (
    BLACK,
    INSTRUMENT,
    RGB,
    WHITE,
    AccentTones,
    SoftPalette,
    accent_tones,
    mix_rgb as _mix,
)

__all__ = ["INSTRUMENT", "AccentTones", "SoftPalette", "accent_tones"]

#: The fill is drawn at 85% over the slot (the mockup's opacity).
FILL_OPACITY = 0.85


# --- the cache ---------------------------------------------------------------

MB = 1024 * 1024
#: The cache's ceiling. A Rack frame holds about 0.6 MB (three card rings,
#: pills, caps, slots, wells); the Patch screen and modals add their own. Past
#: this the least recently drawn shape is dropped and rebuilt when next drawn.
CACHE_MAX_BYTES = 4 * MB


def _surface_bytes(surface: Any) -> int:
    try:
        w, h = surface.get_size()
    except (AttributeError, TypeError, ValueError):
        return 0
    return int(w) * int(h) * 4


class SurfaceCache:
    """Byte-bounded LRU of rendered pieces: key -> list of (surface, (dx, dy))."""

    def __init__(self, max_bytes: int = CACHE_MAX_BYTES) -> None:
        self.max_bytes = max_bytes
        self._entries: OrderedDict[Any, tuple[list[tuple[Any, tuple[int, int]]], int]] = OrderedDict()
        self.bytes = 0
        self.builds = 0
        self.hits = 0

    def __len__(self) -> int:
        return len(self._entries)

    def get(self, key: Any, build: Callable[[], list[tuple[Any, tuple[int, int]]]]) -> list[tuple[Any, tuple[int, int]]]:
        entry = self._entries.get(key)
        if entry is not None:
            self._entries.move_to_end(key)
            self.hits += 1
            return entry[0]
        pieces = build()
        size = sum(_surface_bytes(s) for s, _ in pieces)
        self.builds += 1
        self._entries[key] = (pieces, size)
        self.bytes += size
        while self.bytes > self.max_bytes and len(self._entries) > 1:
            _, (_, dropped) = self._entries.popitem(last=False)
            self.bytes -= dropped
        return pieces

    def clear(self) -> None:
        self._entries.clear()
        self.bytes = 0


CACHE = SurfaceCache()


# --- building blocks (run once per cache key) ----------------------------------


def _new_alpha(w: int, h: int, colour: RGB = BLACK) -> Any:
    """A clear surface. Its clear pixels carry `colour`, so blurring and
    blending fade towards that colour rather than towards black."""
    surf = pygame.Surface((max(1, w), max(1, h)), pygame.SRCALPHA)
    surf.fill((*colour, 0))
    return surf


def _finish(surface: Any) -> Any:
    """Convert for fast blits once a display exists (not in tests or headless)."""
    convert = getattr(surface, "convert_alpha", None)
    if convert is None:
        return surface
    try:
        return convert()
    except Exception:  # pygame.error before set_mode; keep the plain surface
        return surface


def _finish_opaque(surface: Any) -> Any:
    """`_finish` for a surface with no per-pixel alpha (keeps its colour key)."""
    convert = getattr(surface, "convert", None)
    if convert is None:
        return surface
    try:
        return convert()
    except Exception:
        return surface


def _blur(surface: Any, radius: int) -> Any:
    """An approximate Gaussian: shrink by about the radius and grow back,
    twice. `smoothscale` is in every pygame 2 (the Pi runs Debian's pygame, not
    pygame-ce, so no `gaussian_blur`)."""
    transform = getattr(pygame, "transform", None)
    if transform is None or radius <= 1:
        return surface
    w, h = surface.get_size()
    step = max(2, radius // 2)
    for _ in range(2):
        small = transform.smoothscale(surface, (max(1, w // step), max(1, h // step)))
        surface = transform.smoothscale(small, (w, h))
    return surface


def _shadow_layer(w: int, h: int, radius: int, colour: RGB, offset: tuple[int, int], blur: int, margin: int) -> Any:
    layer = _new_alpha(w + margin * 2, h + margin * 2, colour)
    rect = pygame.Rect(margin + offset[0], margin + offset[1], w, h)
    pygame.draw.rect(layer, (*colour, 255), rect, border_radius=radius)
    return _blur(layer, blur)


@dataclass(frozen=True)
class Raise:
    """A raised shape's shadow pair (CSS-like: offset and blur, in px)."""

    light: RGB
    dark: RGB
    light_offset: tuple[int, int] = (-3, -3)
    light_blur: int = 6
    dark_offset: tuple[int, int] = (5, 5)
    dark_blur: int = 10

    @property
    def margin(self) -> int:
        reach = max(
            abs(self.light_offset[0]) + self.light_blur,
            abs(self.light_offset[1]) + self.light_blur,
            abs(self.dark_offset[0]) + self.dark_blur,
            abs(self.dark_offset[1]) + self.dark_blur,
        )
        return reach + 2


CARD_RAISE = Raise(INSTRUMENT.shadow_light, INSTRUMENT.shadow_dark, (-3, -3), 6, (5, 5), 12)
BUTTON_RAISE = Raise((0x34, 0x35, 0x3A), (0x0A, 0x0A, 0x0C), (-2, -2), 4, (3, 3), 7)
CAP_RAISE = Raise(INSTRUMENT.cap_light, INSTRUMENT.cap_dark, (-2, -2), 4, (3, 3), 6)

#: Shapes up to this area are cached whole, fill included (one blit). Larger
#: ones keep only the ring and draw the fill directly.
WHOLE_MAX_AREA = 120 * 60


def _raised_pieces(w: int, h: int, radius: int, fill: RGB, style: Raise) -> list[tuple[Any, tuple[int, int]]]:
    m = style.margin
    full = _new_alpha(w + m * 2, h + m * 2, style.dark)
    full.blit(_shadow_layer(w, h, radius, style.dark, style.dark_offset, style.dark_blur, m), (0, 0))
    full.blit(_shadow_layer(w, h, radius, style.light, style.light_offset, style.light_blur, m), (0, 0))
    whole = w * h <= WHOLE_MAX_AREA
    if whole:
        pygame.draw.rect(full, (*fill, 255), pygame.Rect(m, m, w, h), border_radius=radius)
        return [(_finish(full), (-m, -m))]
    band = m + radius  # the ring: everything the fill rect does not cover
    big_w, big_h = w + m * 2, h + m * 2
    pieces = []
    for x, y, pw, ph in (
        (0, 0, big_w, band),
        (0, big_h - band, big_w, band),
        (0, band, band, big_h - band * 2),
        (big_w - band, band, band, big_h - band * 2),
    ):
        if pw <= 0 or ph <= 0:
            continue
        piece = _new_alpha(pw, ph)
        piece.blit(full, (-x, -y))
        pieces.append((_finish(piece), (x - m, y - m)))
    return pieces


def _rounded_mask(w: int, h: int, radius: int) -> Any:
    mask = pygame.Surface((max(1, w), max(1, h)), pygame.SRCALPHA)
    mask.fill((255, 255, 255, 0))
    pygame.draw.rect(mask, (255, 255, 255, 255), pygame.Rect(0, 0, w, h), border_radius=radius)
    return mask


def _inset_layer(w: int, h: int, radius: int, colour: RGB, offset: tuple[int, int], blur: int) -> Any:
    """An inner shadow: everything outside the shape shifted by `offset`,
    blurred, then cut to the shape."""
    pad = blur + max(abs(offset[0]), abs(offset[1])) + 2
    layer = pygame.Surface((w + pad * 2, h + pad * 2), pygame.SRCALPHA)
    layer.fill((*colour, 255))
    pygame.draw.rect(layer, (*colour, 0), pygame.Rect(pad + offset[0], pad + offset[1], w, h), border_radius=radius)
    layer = _blur(layer, blur)
    out = _new_alpha(w, h)
    out.blit(layer, (-pad, -pad))
    min_flag = getattr(pygame, "BLEND_RGBA_MIN", None)
    if min_flag is not None:
        out.blit(_rounded_mask(w, h, radius), (0, 0), special_flags=min_flag)
    return out


@dataclass(frozen=True)
class Inset:
    dark: RGB
    light: RGB | None
    dark_offset: tuple[int, int] = (2, 2)
    dark_blur: int = 4
    light_offset: tuple[int, int] = (-1, -1)
    light_blur: int = 2


SLOT_INSET = Inset(INSTRUMENT.slot_dark, INSTRUMENT.slot_light)
LCD_INSET = Inset(BLACK, None, (1, 1), 3)
WELL_INSET = Inset(INSTRUMENT.slot_dark, (0x2E, 0x2F, 0x34), (2, 2), 4, (-1, -1), 2)


def _recessed_pieces(w: int, h: int, radius: int, fill: RGB, style: Inset) -> list[tuple[Any, tuple[int, int]]]:
    surf = _new_alpha(w, h)
    pygame.draw.rect(surf, (*fill, 255), pygame.Rect(0, 0, w, h), border_radius=radius)
    surf.blit(_inset_layer(w, h, radius, style.dark, style.dark_offset, style.dark_blur), (0, 0))
    if style.light is not None:
        surf.blit(_inset_layer(w, h, radius, style.light, style.light_offset, style.light_blur), (0, 0))
    return [(_finish(surf), (0, 0))]


def _gradient_pieces(w: int, h: int, top: RGB, bottom: RGB) -> list[tuple[Any, tuple[int, int]]]:
    surf = pygame.Surface((max(1, w), max(1, h)))
    span = max(1, h - 1)
    for row in range(h):
        pygame.draw.line(surf, _mix(top, bottom, row / span), (0, row), (w - 1, row))
    return [(_finish_opaque(surf), (0, 0))]


def _cap_pieces(w: int, h: int, bar: RGB) -> list[tuple[Any, tuple[int, int]]]:
    """A fader cap: raised, with a short lit accent line across its middle and
    a faint glow round the line."""
    (base, (dx, dy)), = _raised_pieces(w, h, 8, INSTRUMENT.cap, CAP_RAISE)
    surf = base.copy() if hasattr(base, "copy") else base
    m = -dx
    bar_rect = pygame.Rect(m + 10, m + (h - 4) // 2, max(2, w - 20), 4)
    glow_pad = 6
    glow = _new_alpha(bar_rect.w + glow_pad * 2, bar_rect.h + glow_pad * 2, bar)
    pygame.draw.rect(glow, (*bar, 150), pygame.Rect(glow_pad, glow_pad, bar_rect.w, bar_rect.h), border_radius=2)
    glow = _blur(glow, 6)
    surf.blit(glow, (bar_rect.x - glow_pad, bar_rect.y - glow_pad))
    pygame.draw.rect(surf, (*bar, 255), bar_rect, border_radius=2)
    return [(surf, (dx, dy))]


# --- drawing (every frame: cache lookups and blits) -------------------------


def _blit_pieces(target: Any, pieces: list[tuple[Any, tuple[int, int]]], x: int, y: int) -> None:
    for piece, (dx, dy) in pieces:
        target.blit(piece, (x + dx, y + dy))


def _xywh(rect: Any) -> tuple[int, int, int, int]:
    return int(rect.x), int(rect.y), int(rect.w), int(rect.h)


def draw_raised(target: Any, rect: Any, *, fill: RGB, radius: int = 10, style: Raise = BUTTON_RAISE) -> None:
    """A raised surface: the shadow pair, then the fill."""
    x, y, w, h = _xywh(rect)
    if w <= 0 or h <= 0:
        return
    radius = min(radius, w // 2, h // 2)
    pieces = CACHE.get(("raised", w, h, radius, fill, style), lambda: _raised_pieces(w, h, radius, fill, style))
    _blit_pieces(target, pieces, x, y)
    if w * h > WHOLE_MAX_AREA:
        pygame.draw.rect(target, fill, pygame.Rect(x, y, w, h), border_radius=radius)


#: The colour key for a tinted card's clear corners (never a palette colour).
_CORNER_KEY = (255, 0, 255)


def _tinted_fill_pieces(w: int, h: int, radius: int, top: RGB, foot: RGB) -> list[tuple[Any, tuple[int, int]]]:
    """A card's fill as a vertical gradient, opaque (fast to blit), its
    rounded corners keyed out."""
    surf = pygame.Surface((max(1, w), max(1, h)))
    surf.fill(_CORNER_KEY)
    span = max(1, h - 1)
    mask = pygame.Surface((max(1, w), max(1, h)))
    mask.fill(_CORNER_KEY)
    pygame.draw.rect(mask, (0, 0, 0), pygame.Rect(0, 0, w, h), border_radius=radius)
    for row in range(h):
        pygame.draw.line(surf, _mix(top, foot, row / span), (0, row), (w - 1, row))
    set_key = getattr(mask, "set_colorkey", None)
    if set_key is not None:
        mask.set_colorkey((0, 0, 0))
        surf.blit(mask, (0, 0))  # paints the key colour outside the rounded rect
        surf.set_colorkey(_CORNER_KEY, getattr(pygame, "RLEACCEL", 0))
    return [(_finish_opaque(surf), (0, 0))]


def draw_card(target: Any, rect: Any, *, fill: RGB = INSTRUMENT.card, radius: int = 14,
              tint: tuple[RGB, RGB] | None = None) -> None:
    """A raised card. `tint` (top, foot) gives it a vertical gradient fill in
    place of the flat `fill`, baked once per size and kept in the cache."""
    if tint is None:
        draw_raised(target, rect, fill=fill, radius=radius, style=CARD_RAISE)
        return
    x, y, w, h = _xywh(rect)
    if w <= 0 or h <= 0:
        return
    radius = min(radius, w // 2, h // 2)
    ring = CACHE.get(("raised", w, h, radius, fill, CARD_RAISE), lambda: _raised_pieces(w, h, radius, fill, CARD_RAISE))
    _blit_pieces(target, ring, x, y)  # the shadows (and, on a small card, a flat fill the wash covers)
    top, foot = tint
    body = CACHE.get(("tint", w, h, radius, top, foot), lambda: _tinted_fill_pieces(w, h, radius, top, foot))
    _blit_pieces(target, body, x, y)


def draw_recessed(target: Any, rect: Any, *, fill: RGB, radius: int = 6, style: Inset = SLOT_INSET) -> None:
    """A recessed well: the fill with the shadow pair on the inside."""
    x, y, w, h = _xywh(rect)
    if w <= 0 or h <= 0:
        return
    radius = min(radius, w // 2, h // 2)
    pieces = CACHE.get(("recessed", w, h, radius, fill, style), lambda: _recessed_pieces(w, h, radius, fill, style))
    _blit_pieces(target, pieces, x, y)


def draw_lcd(target: Any, rect: Any) -> None:
    """A value readout's well."""
    draw_recessed(target, rect, fill=INSTRUMENT.lcd, radius=5, style=LCD_INSET)


#: The fill sits this far inside the slot.
FILL_INSET = 2


def fader_fill_rect(track: Any, top_y: int) -> tuple[int, int, int, int]:
    """The fill's rect in `track` from `top_y` (the cap's centre) to the foot:
    (x, y, w, h). Height 0 at the bottom of the travel."""
    x, y, w, h = _xywh(track)
    foot = y + h - FILL_INSET
    top = max(y + FILL_INSET, min(foot, int(top_y)))
    return x + FILL_INSET, top, max(0, w - FILL_INSET * 2), foot - top


@lru_cache(maxsize=16)
def _fill_ends(accent: RGB) -> tuple[RGB, RGB]:
    """The fill's top and foot colours, at FILL_OPACITY over the slot."""
    tones = accent_tones(accent)
    return (_mix(INSTRUMENT.slot, tones.fill_top, FILL_OPACITY), _mix(INSTRUMENT.slot, tones.fill_bottom, FILL_OPACITY))


def draw_fader_fill(target: Any, track: Any, top_y: int, accent: RGB) -> tuple[int, int, int, int]:
    """Fill a slot from its foot up to `top_y` with the accent gradient. The
    gradient spans the whole travel, so the colour at the cap tells the level.
    Returns the fill rect."""
    fx, fy, fw, fh = fader_fill_rect(track, top_y)
    if fw <= 0 or fh <= 0:
        return fx, fy, fw, fh
    top, bottom = _fill_ends(tuple(accent))
    full_h = int(track.h) - FILL_INSET * 2
    (grad, _), = CACHE.get(("gradient", fw, full_h, top, bottom), lambda: _gradient_pieces(fw, full_h, top, bottom))
    src_y = full_h - fh
    target.blit(grad, (fx, fy), pygame.Rect(0, src_y, fw, fh))
    return fx, fy, fw, fh


CAP_W = 40
CAP_H = 24


def draw_fader_cap(target: Any, centre_x: int, top_y: int, accent: RGB, *, w: int = CAP_W, h: int = CAP_H) -> None:
    bar = accent_tones(tuple(accent)).bar
    pieces = CACHE.get(("cap", w, h, bar), lambda: _cap_pieces(w, h, bar))
    _blit_pieces(target, pieces, int(centre_x) - w // 2, int(top_y))
