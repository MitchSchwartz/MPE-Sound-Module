"""The "modern instrument" look: matte surfaces that read as moulded.

Raised surfaces (cards, buttons, chips, fader caps) carry two soft shadows, a
light one up and to the left and a dark one down and to the right. Recessed
surfaces (fader slots, value wells) carry the same pair on the inside. All
shapes are procedural: no image files.

A soft shadow is a blur, and a blur is too slow to run per frame on the Pi. So
each shape's shadow is rendered once per (size, radius, style) and kept in
`CACHE`, a byte-bounded LRU. No fill or accent colour is part of a shadow, so
a new accent never rebuilds one. What a colour does touch (a small shape
whole with its fill, a big domed face, a cap's glow, a fader's gradient) is
quick to build from a cached shadow and lives in `TINTS`, a second, smaller
LRU: dragging the accent sliders cycles that cache and leaves the shadows
alone. A steady frame costs a few blits per shape and builds nothing. Large
shapes keep only the shadow ring (four strips round the edge) and draw their
fill with one `pygame.draw.rect` or one opaque face, so an alpha blit never
covers a card's whole area.

The palette is `ui_theme.INSTRUMENT`; colours that follow the user's accent
come from `ui_theme.accent_tones`. `ui_theme.SOFT_THEME` (base theme "Soft") selects this look (`Theme.soft`);
Flat and Black never call it.
"""

from __future__ import annotations

import math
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
#: Which end of a fader's fill is the bright one: "top" (at the cap, fading
#: to a deep foot: the mockup) or "foot" (deep at the cap, brightening to the
#: foot).
FILL_BRIGHT_END = "foot"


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


#: The shadows: blurred, so slow to build, and independent of any fill or
#: accent colour (a new accent never rebuilds them).
CACHE = SurfaceCache()
#: What a fill or accent colours: whole small shapes with their fill, big
#: domed faces, cap glows, fader gradients. Each is quick to build from a
#: cached shadow. Kept apart so that dragging the accent sliders (a new colour
#: every frame) only cycles this cache and never evicts a shadow.
TINT_CACHE_MAX_BYTES = 1 * MB
TINTS = SurfaceCache(TINT_CACHE_MAX_BYTES)


def clear_caches() -> None:
    """A new base theme: every cached shape was drawn for the old one."""
    CACHE.clear()
    TINTS.clear()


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
    step = max(2, radius // 3)
    for _ in range(3):  # three passes: a long, even falloff with no visible edge
        small = transform.smoothscale(surface, (max(1, w // step), max(1, h // step)))
        surface = transform.smoothscale(small, (w, h))
    return surface


#: One light source, at the top left. A raised shape is lit on its top-left
#: edges and casts its shadow to the bottom right; a recessed one the inverse.
LIGHT_SIDE = "tl"
SHADOW_SIDE = "br"
#: Where the light comes from, in degrees from straight up toward the left
#: (45 = the top-left corner). Mitch 2026-12-06: 45, so the lit and shadowed
#: sides split cleanly on the top-right and bottom-left corners' diagonals.
LIGHT_FROM_DEG = 45.0
#: How sharply the lit side hands over to the shadowed side round a corner
#: (higher = a harder line). A straight edge faces 45 degrees off the
#: hand-over, so any value from 1/sqrt(2) up keeps the blend inside the
#: corner. At 0.75 it spans about 42 degrees either side of the corner's
#: diagonal: nearly the whole arc, so as soft as it can be without reaching
#: a straight edge.
SIDE_SHARPNESS = 0.75


def _light_dir() -> tuple[float, float]:
    """The unit vector pointing away from the light, in screen pixels (x right,
    y down): LIGHT_FROM_DEG from straight down toward the right."""
    a = math.radians(LIGHT_FROM_DEG)
    return math.sin(a), math.cos(a)


def side_alpha(x: float, y: float, w: float, h: float, side: str, radius: float | None = None) -> float:
    """How much of `side` ("tl", the lit side, or "br") shows at pixel (x, y),
    in the coordinates of a w x h rounded rectangle with corner `radius`
    (default: fully round ends, min(w, h) / 2).

    Each point takes the outward normal of the outline nearest it: the
    direction from the nearest point of the inner rectangle (the shape inset
    by its radius). A straight edge has one normal along its whole length, so
    it is wholly lit or wholly shadowed; only the corner arcs turn, and the
    hand-over sits inside the two corners that turn across the light (on the
    diagonal at LIGHT_FROM_DEG = 45). A circle's normal is radial. Inside the
    inner rectangle (under the shape's fill) the nearest edge's normal holds."""
    r = min(w, h) / 2 if radius is None else max(0.0, min(radius, w / 2, h / 2))
    x0, x1, y0, y1 = r, w - r, r, h - r
    nx = x - min(max(x, x0), x1)
    ny = y - min(max(y, y0), y1)
    if nx == 0 and ny == 0:  # inside the inner rectangle: the nearest edge
        gaps = ((x - x0, -1.0, 0.0), (x1 - x, 1.0, 0.0), (y - y0, 0.0, -1.0), (y1 - y, 0.0, 1.0))
        _, nx, ny = min(gaps)
        if w == h and r >= w / 2:  # a circle's centre
            return 0.5
    length = math.hypot(nx, ny)
    lx, ly = _light_dir()
    facing = (nx * lx + ny * ly) / length  # +1 facing away from the light
    sign = -1.0 if side == "tl" else 1.0
    t = max(0.0, min(1.0, 0.5 + sign * facing * SIDE_SHARPNESS))
    return t * t * (3 - 2 * t)  # smoothstep


def _mask_boxes(lw: int, lh: int, w: int, h: int, radius: int, origin: tuple[int, int]) -> list[tuple[int, int, int, int, str]]:
    """The side mask's nine boxes over an lw x lh layer whose shape (w x h,
    corner `radius`) sits at `origin`: (x0, x1, y0, y1, kind). Kind "band" is
    a straight edge's run (one normal), "inner" the inner rectangle (under the
    fill), "corner" a corner box (the arc turns)."""
    r = max(0, min(radius, w // 2, h // 2))
    ox, oy = origin
    xs = (0, max(0, min(lw, ox + r)), max(0, min(lw, ox + w - r)), lw)
    ys = (0, max(0, min(lh, oy + r)), max(0, min(lh, oy + h - r)), lh)
    boxes = []
    for j in range(3):
        for i in range(3):
            if xs[i + 1] > xs[i] and ys[j + 1] > ys[j]:
                kind = "inner" if i == j == 1 else "band" if 1 in (i, j) else "corner"
                boxes.append((xs[i], xs[i + 1], ys[j], ys[j + 1], kind))
    return boxes


def _corner_turns(x0: int, x1: int, y0: int, y1: int, w: int, h: int, radius: int,
                  origin: tuple[int, int]) -> bool:
    """Whether the side mask changes inside a corner box: only the corners
    that turn across the light hand over (top right and bottom left at 45);
    in the other two every normal faces one way and the box is one value."""
    r = max(0, min(radius, w // 2, h // 2))
    ox, oy = origin
    left, top = x0 < ox + r, y0 < oy + r
    cx, sx = (r, -1.0) if left else (w - r, 1.0)  # the arc's centre, and outward
    cy, sy = (r, -1.0) if top else (h - r, 1.0)
    seen = set()
    for k in range(17):  # normals across the quadrant, axis to axis
        t = math.radians(90 * k / 16)
        seen.add(round(side_alpha(cx + sx * math.cos(t), cy + sy * math.sin(t), w, h, LIGHT_SIDE, r), 6))
    return len(seen) > 1


def _side_mask(lw: int, lh: int, w: int, h: int, radius: int, origin: tuple[int, int], side: str) -> Any:
    """White with `side_alpha` as its alpha, over an lw x lh layer whose
    shape (w x h, corner `radius`) sits at `origin`. Full resolution, and
    cheap: every straight-edge band, the inner rectangle (under the fill) and
    each corner that faces one way is one fill; only the two corners that turn
    across the light are shaded pixel by pixel, once for both sides (the
    shadowed side's mask is the lit side's inverted). Build time only."""
    lit = _lit_mask(lw, lh, w, h, radius, origin)
    if lit is None or side == LIGHT_SIDE:
        return lit
    flags = [getattr(pygame, n, None) for n in ("BLEND_RGBA_SUB", "BLEND_RGBA_MAX")]
    if None in flags:
        return None
    mask = pygame.Surface((max(1, lw), max(1, lh)), getattr(pygame, "SRCALPHA", 0))
    mask.fill((255, 255, 255, 255))
    mask.blit(lit, (0, 0), special_flags=flags[0])  # alpha 255 - lit (and the white with it)
    mask.fill((255, 255, 255, 0), special_flags=flags[1])  # the white back, alpha kept
    return mask


@lru_cache(maxsize=2)  # a shadow's two layers share one shape
def _lit_mask(lw: int, lh: int, w: int, h: int, radius: int, origin: tuple[int, int]) -> Any:
    mask = pygame.Surface((max(1, lw), max(1, lh)), getattr(pygame, "SRCALPHA", 0))
    if not hasattr(mask, "set_at"):
        return None
    r = max(0, min(radius, w // 2, h // 2))
    ox, oy = origin
    for x0, x1, y0, y1, kind in _mask_boxes(lw, lh, w, h, r, origin):
        if kind == "corner" and _corner_turns(x0, x1, y0, y1, w, h, r, origin):
            for py in range(y0, y1):
                for px in range(x0, x1):
                    a = side_alpha(px + 0.5 - ox, py + 0.5 - oy, w, h, LIGHT_SIDE, r)
                    mask.set_at((px, py), (255, 255, 255, round(255 * a)))
            continue
        a = side_alpha((x0 + x1) / 2 - ox, (y0 + y1) / 2 - oy, w, h, LIGHT_SIDE, r)
        mask.fill((255, 255, 255, round(255 * a)), pygame.Rect(x0, y0, x1 - x0, y1 - y0))
    return mask


def _over_in_turning_corners(full: Any, top: Any, under: Any, w: int, h: int, radius: int,
                             origin: tuple[int, int]) -> None:
    """Redo `top` over `under` exactly in the corners where the two sides
    overlap. A blit between two alpha surfaces weights the lower colour by
    (1 - top alpha) whatever its own alpha, so where the shadow is nearly
    clear under the light, the light still turned dark: a hard step where the
    hand-over began. Elsewhere one layer is fully clear and the blit is exact."""
    if not (hasattr(full, "set_at") and hasattr(top, "get_at")):
        return
    lw, lh = full.get_size()
    for x0, x1, y0, y1, kind in _mask_boxes(lw, lh, w, h, radius, origin):
        if kind != "corner" or not _corner_turns(x0, x1, y0, y1, w, h, radius, origin):
            continue
        for py in range(y0, y1):
            for px in range(x0, x1):
                tr, tg, tb, ta = top.get_at((px, py))
                ur, ug, ub, ua = under.get_at((px, py))
                ua = ua * (255 - ta) / 255
                out = ta + ua
                if out <= 0:
                    full.set_at((px, py), (ur, ug, ub, 0))
                    continue
                full.set_at((px, py), (round((tr * ta + ur * ua) / out), round((tg * ta + ug * ua) / out),
                                       round((tb * ta + ub * ua) / out), round(out)))


def _keep_side(layer: Any, side: str | None, w: int, h: int, radius: int, origin: tuple[int, int]) -> Any:
    """Multiply `layer`'s alpha by the side mask, so it shows on one side only.
    The mask follows the shape as drawn (w x h at `origin`), not the shifted
    shadow, so the hand-over lands on the shape's own corners."""
    flag = getattr(pygame, "BLEND_RGBA_MULT", None)
    if side is None or flag is None or not hasattr(layer, "get_size"):
        return layer
    mask = _side_mask(*layer.get_size(), w, h, radius, origin, side)
    if mask is not None:
        layer.blit(mask, (0, 0), special_flags=flag)
    return layer


def _shadow_layer(w: int, h: int, radius: int, colour: RGB, offset: tuple[int, int], blur: int, margin: int,
                  alpha: int = 255, side: str | None = None) -> Any:
    layer = _new_alpha(w + margin * 2, h + margin * 2, colour)
    rect = pygame.Rect(margin + offset[0], margin + offset[1], w, h)
    pygame.draw.rect(layer, (*colour, alpha), rect, border_radius=radius)
    return _keep_side(_blur(layer, blur), side, w, h, radius, (margin, margin))


@dataclass(frozen=True)
class Raise:
    """A raised shape's shadow pair (CSS-like: offset and blur, in px)."""

    light: RGB
    dark: RGB
    light_offset: tuple[int, int] = (-3, -3)
    light_blur: int = 6
    dark_offset: tuple[int, int] = (5, 5)
    dark_blur: int = 10
    light_alpha: int = 255
    dark_alpha: int = 255
    dome: int = 0  # the face's sheen: how many levels lighter at the top centre

    @property
    def margin(self) -> int:
        reach = max(
            abs(self.light_offset[0]) + self.light_blur,
            abs(self.light_offset[1]) + self.light_blur,
            abs(self.dark_offset[0]) + self.dark_blur,
            abs(self.dark_offset[1]) + self.dark_blur,
        )
        return reach + 2

    @property
    def light_reach(self) -> tuple[int, int]:
        """How far the light layer (top-left edges) shows past the shape's left
        and top edges: the offset outward plus half the blur, where the blurred
        edge falls under about 4 of 255 levels (measured on CARD_RAISE, 2026-12-07,
        against the card's own render). `margin` is the full blur reach, most of
        it invisible; this is what a neighbour has to leave room for."""
        return (max(0, -self.light_offset[0]) + self.light_blur // 2,
                max(0, -self.light_offset[1]) + self.light_blur // 2)


# The three shadow strengths (Mitch, 2026-12-06), all here:
#  - card: a flat surface with softly rounded, blended edges (wide, faint,
#    little offset; no sheen);
#  - button: pills, chips, modal buttons; softer still, subtle silicone, with
#    the faintest sheen (Mitch 2026-12-08: softer again, they stood out too far);
#  - cap: the controls, firmer and more defined so they stand off the card,
#    with a light sheen.
# Each is lit from the top left (LIGHT_SIDE): the light layer shows only on
# the top-left edges, the dark only on the bottom-right.
CARD_RAISE = Raise(INSTRUMENT.shadow_light, INSTRUMENT.shadow_dark, (-2, -3), 18, (3, 5), 18, 170, 220, 0)
BUTTON_RAISE = Raise((0x36, 0x37, 0x3C), (0x0A, 0x0A, 0x0C), (-1, -1), 10, (1, 1), 10, 36, 45, 3)
#: The header's pills: about half of a body button's relief, so they sit on the
#: page and read as controls without competing with the cards.
HEADER_RAISE = Raise((0x36, 0x37, 0x3C), (0x0A, 0x0A, 0x0C), (-1, -1), 8, (1, 1), 8, 20, 26, 2)
#: Which header treatment the Soft theme draws: "A" quiet pills on the page,
#: "B" one recessed display strip with the items set in it.
HEADER_VARIANT = "B"
#: The standard two-shadow rule (the CSS neumorphism generators' formula):
#: light and dark at equal and opposite 45-degree offsets of `distance`, each
#: blurred twice that, so the light source reads the same on every size. Used
#: for the toggle switch (Mitch 2026-12-08: its shadow's angle looked wrong).
def neu_raise(distance: int, light_alpha: int, dark_alpha: int, *, dome: int = 0) -> "Raise":
    d = max(1, int(distance))
    return Raise(INSTRUMENT.shadow_light, INSTRUMENT.shadow_dark, (-d, -d), 2 * d, (d, d), 2 * d,
                 light_alpha, dark_alpha, dome)


TOGGLE_KNOB_RAISE = neu_raise(2, 110, 200, dome=6)
CAP_RAISE = Raise((0x3C, 0x3D, 0x43), INSTRUMENT.cap_dark, (-1, -1), 3, (1, 3), 5, 230, 255, 12)


def _dome_face(w: int, h: int, radius: int, fill: RGB, lift: int, key: RGB | None = None) -> Any:
    """A face that reads as slightly domed: lighter toward the top centre,
    easing out to `fill` at the edges and a touch deeper at the foot. Shaded
    on a small grid and smoothed up (built once, cached). With `key` the face
    is opaque and its corners are keyed out (fast to blit); without, it has
    per-pixel alpha (rounded corners clear)."""
    transform = getattr(pygame, "transform", None)
    gw, gh = max(2, w // 8), max(2, h // 8)
    grid = pygame.Surface((gw, gh))
    for gy in range(gh):
        for gx in range(gw):
            dx = (gx + 0.5) / gw - 0.5
            dy = (gy + 0.5) / gh - 0.22
            d = (dx * dx * 1.6 + dy * dy) ** 0.5
            light = lift * max(0.0, 1.0 - d / 0.75) ** 2 - lift * 0.35 * max(0.0, (gy + 0.5) / gh - 0.6)
            grid.set_at((gx, gy), tuple(max(0, min(255, round(c + light))) for c in fill)) if hasattr(grid, "set_at") else None
    face = transform.smoothscale(grid, (w, h)) if transform is not None else pygame.Surface((w, h))
    if key is not None:
        mask = pygame.Surface((w, h))
        mask.fill(key)
        pygame.draw.rect(mask, (0, 0, 0), pygame.Rect(0, 0, w, h), border_radius=radius)
        if hasattr(mask, "set_colorkey"):
            mask.set_colorkey((0, 0, 0))
            face.blit(mask, (0, 0))
            face.set_colorkey(key, getattr(pygame, "RLEACCEL", 0))
        return _finish_opaque(face)
    out = _new_alpha(w, h, fill)
    out.blit(face, (0, 0))
    min_flag = getattr(pygame, "BLEND_RGBA_MIN", None)
    if min_flag is not None:
        out.blit(_rounded_mask(w, h, radius), (0, 0), special_flags=min_flag)
    return out


def _corner_key(fill: RGB) -> RGB:
    """The colour key for a big face's clear corners. It must be a colour the
    face itself never holds, or those face pixels vanish with the corners: a
    fixed key such as magenta erased half of a magenta accent's buttons. The
    face's pixels stay within its dome's lift (at most 12 levels) of `fill` in
    every channel, so a key whose red sits at the far end from the fill's red
    can never match. Green 255 keeps the key off black, the mask's own key."""
    return (0 if fill[0] >= 128 else 255, 255, 0)

#: Shapes up to this area are cached whole, fill included (one blit). Larger
#: ones keep only the ring and draw a flat face directly (a domed face is
#: cached opaque, its corners keyed out).
WHOLE_MAX_AREA = 120 * 60


def _shadow_full(w: int, h: int, radius: int, style: Raise) -> Any:
    """The shape's shadow pair on a clear layer `style.margin` larger all
    round, with no fill: the slow part (two blurs), shared by every fill."""
    m = style.margin
    full = _new_alpha(w + m * 2, h + m * 2, style.dark)
    dark = _shadow_layer(w, h, radius, style.dark, style.dark_offset, style.dark_blur, m, style.dark_alpha,
                         SHADOW_SIDE)
    light = _shadow_layer(w, h, radius, style.light, style.light_offset, style.light_blur, m, style.light_alpha,
                          LIGHT_SIDE)
    full.blit(dark, (0, 0))
    full.blit(light, (0, 0))
    _over_in_turning_corners(full, light, dark, w, h, radius, (m, m))
    return full


def _cached_shadow(w: int, h: int, radius: int, style: Raise) -> Any:
    (full, _), = CACHE.get(("shadow", w, h, radius, style), lambda: [(_shadow_full(w, h, radius, style), (0, 0))])
    return full


def _whole_pieces(w: int, h: int, radius: int, fill: RGB, style: Raise) -> list[tuple[Any, tuple[int, int]]]:
    """A small shape whole: its cached shadow, the fill and the sheen (one blit)."""
    m = style.margin
    shadow = _cached_shadow(w, h, radius, style)
    full = shadow.copy() if hasattr(shadow, "copy") else _shadow_full(w, h, radius, style)
    pygame.draw.rect(full, (*fill, 255), pygame.Rect(m, m, w, h), border_radius=radius)
    if style.dome:
        full.blit(_dome_face(w, h, radius, fill, style.dome), (m, m))
    return [(_finish(full), (-m, -m))]


def _ring_pieces(w: int, h: int, radius: int, style: Raise) -> list[tuple[Any, tuple[int, int]]]:
    """A big shape's shadow ring: four strips round the edge (no fill)."""
    m = style.margin
    full = _shadow_full(w, h, radius, style)  # not kept: only the ring is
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


def _inset_layer(w: int, h: int, radius: int, colour: RGB, offset: tuple[int, int], blur: int, alpha: int = 255) -> Any:
    """An inner shadow: everything outside the shape shifted by `offset`,
    blurred, then cut to the shape."""
    pad = blur + max(abs(offset[0]), abs(offset[1])) + 2
    layer = pygame.Surface((w + pad * 2, h + pad * 2), pygame.SRCALPHA)
    layer.fill((*colour, alpha))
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
    dark_alpha: int = 255
    light_alpha: int = 255


# Recessed: the inverse of raised under the same top-left light. The outside
# shifted down-right darkens the top-left inner edges; shifted up-left, the
# light lifts the bottom-right ones. The blur stays near the offset so the
# direction reads (a blur much wider than the offset is a uniform ring).
SLOT_INSET = Inset(INSTRUMENT.slot_dark, (0x34, 0x35, 0x3A), (2, 3), 4, (-1, -2), 3, 240, 170)
LCD_INSET = Inset(BLACK, (0x2C, 0x2D, 0x32), (1, 2), 3, (-1, -1), 2, 230, 150)
WELL_INSET = Inset(INSTRUMENT.slot_dark, (0x34, 0x35, 0x3A), (2, 3), 5, (-1, -2), 3, 230, 160)
#: Variant B's header strip: a shallow well, shallower than the faders' slots.
#: The toggle's track: the inverse of `neu_raise` (equal, opposite offsets).
TOGGLE_TRACK_INSET = Inset(INSTRUMENT.slot_dark, (0x30, 0x31, 0x36), (2, 2), 3, (-2, -2), 3, 220, 140)
STRIP_INSET = Inset(INSTRUMENT.slot_dark, (0x2C, 0x2D, 0x32), (1, 2), 4, (-1, -1), 3, 150, 100)


def _recessed_pieces(w: int, h: int, radius: int, fill: RGB, style: Inset) -> list[tuple[Any, tuple[int, int]]]:
    surf = _new_alpha(w, h)
    pygame.draw.rect(surf, (*fill, 255), pygame.Rect(0, 0, w, h), border_radius=radius)
    surf.blit(_inset_layer(w, h, radius, style.dark, style.dark_offset, style.dark_blur, style.dark_alpha), (0, 0))
    if style.light is not None:
        surf.blit(_inset_layer(w, h, radius, style.light, style.light_offset, style.light_blur, style.light_alpha), (0, 0))
    return [(_finish(surf), (0, 0))]


def _gradient_pieces(w: int, h: int, top: RGB, bottom: RGB) -> list[tuple[Any, tuple[int, int]]]:
    surf = pygame.Surface((max(1, w), max(1, h)))
    span = max(1, h - 1)
    for row in range(h):
        pygame.draw.line(surf, _mix(top, bottom, row / span), (0, row), (w - 1, row))
    return [(_finish_opaque(surf), (0, 0))]


#: The cap's lit line: inset from the cap's sides, 4 px tall, with a glow
#: this far round it.
CAP_BAR_INSET = 10
CAP_GLOW_PAD = 6


def _cap_glow_pieces(bar_w: int, bar_h: int, bar: RGB) -> list[tuple[Any, tuple[int, int]]]:
    """The faint glow round a cap's line, in the line's colour."""
    pad = CAP_GLOW_PAD
    glow = _new_alpha(bar_w + pad * 2, bar_h + pad * 2, bar)
    pygame.draw.rect(glow, (*bar, 150), pygame.Rect(pad, pad, bar_w, bar_h), border_radius=2)
    return [(_finish(_blur(glow, 6)), (-pad, -pad))]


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
    fill = tuple(fill)
    if w * h <= WHOLE_MAX_AREA:
        pieces = TINTS.get(("raised", w, h, radius, fill, style), lambda: _whole_pieces(w, h, radius, fill, style))
        _blit_pieces(target, pieces, x, y)
        return
    _blit_pieces(target, CACHE.get(("ring", w, h, radius, style), lambda: _ring_pieces(w, h, radius, style)), x, y)
    if style.dome:  # the face: domed, opaque, corners keyed out
        face = TINTS.get(("face", w, h, radius, fill, style.dome),
                         lambda: [(_dome_face(w, h, radius, fill, style.dome, _corner_key(fill)), (0, 0))])
        _blit_pieces(target, face, x, y)
    else:  # a flat face: one fill
        pygame.draw.rect(target, fill, pygame.Rect(x, y, w, h), border_radius=radius)


def draw_card(target: Any, rect: Any, *, fill: RGB = INSTRUMENT.card, radius: int = 14) -> None:
    """A raised card: the card shadow pair, then the flat neutral fill."""
    draw_raised(target, rect, fill=fill, radius=radius, style=CARD_RAISE)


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
def _fill_ends(accent: RGB, bright_end: str = "top") -> tuple[RGB, RGB]:
    """The fill's top and foot colours, at FILL_OPACITY over the slot."""
    tones = accent_tones(accent)
    bright = _mix(INSTRUMENT.slot, tones.fill_top, FILL_OPACITY)
    deep = _mix(INSTRUMENT.slot, tones.fill_bottom, FILL_OPACITY)
    return (bright, deep) if bright_end == "top" else (deep, bright)


def draw_fader_fill(target: Any, track: Any, top_y: int, accent: RGB) -> tuple[int, int, int, int]:
    """Fill a slot from its foot up to `top_y` with the accent gradient. The
    gradient spans the whole travel, so the colour at the cap tells the level.
    Returns the fill rect."""
    fx, fy, fw, fh = fader_fill_rect(track, top_y)
    if fw <= 0 or fh <= 0:
        return fx, fy, fw, fh
    top, bottom = _fill_ends(tuple(accent), FILL_BRIGHT_END)
    full_h = int(track.h) - FILL_INSET * 2
    (grad, _), = TINTS.get(("gradient", fw, full_h, top, bottom), lambda: _gradient_pieces(fw, full_h, top, bottom))
    src_y = full_h - fh
    target.blit(grad, (fx, fy), pygame.Rect(0, src_y, fw, fh))
    return fx, fy, fw, fh


CAP_W = 40
CAP_H = 24
CAP_RADIUS = 11


def draw_fader_cap(target: Any, centre_x: int, top_y: int, accent: RGB, *, w: int = CAP_W, h: int = CAP_H) -> None:
    """A fader cap: raised, with a short lit line in the accent across its
    middle and a faint glow round the line. The cap itself is the same for
    every accent (cached once); the glow is cached per colour and the line is
    one rect."""
    bar = accent_tones(tuple(accent)).bar
    x, y = int(centre_x) - w // 2, int(top_y)
    cap = CACHE.get(("cap", w, h), lambda: _whole_pieces(w, h, CAP_RADIUS, INSTRUMENT.cap, CAP_RAISE))
    _blit_pieces(target, cap, x, y)
    bar_rect = pygame.Rect(x + CAP_BAR_INSET, y + (h - 4) // 2, max(2, w - CAP_BAR_INSET * 2), 4)
    glow = TINTS.get(("glow", bar_rect.w, bar_rect.h, bar), lambda: _cap_glow_pieces(bar_rect.w, bar_rect.h, bar))
    _blit_pieces(target, glow, bar_rect.x, bar_rect.y)
    pygame.draw.rect(target, bar, bar_rect, border_radius=2)


def draw_toggle(target: Any, rect: Any, *, on: bool, track: RGB, knob: RGB) -> None:
    """A switch whose relief is the switch itself: a recessed track and a
    raised knob, at the end its state names (Mitch, 2026-12-08). Every Soft
    toggle draws through here so they cannot drift apart."""
    draw_recessed(target, rect, fill=track, radius=rect.h // 2, style=TOGGLE_TRACK_INSET)
    pad = max(2, min(3, rect.h // 8))
    size = rect.h - pad * 2
    kx = rect.right - pad - size if on else rect.x + pad
    knob_rect = type(rect)(kx, rect.y + pad, size, size)
    draw_raised(target, knob_rect, fill=knob, radius=size // 2, style=TOGGLE_KNOB_RAISE)
