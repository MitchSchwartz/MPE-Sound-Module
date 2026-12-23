"""The OhmSynth logo, drawn in the player's accent colour.

The mark comes from ``brand/ohm-mark.png`` (made by ``tools/brand/make_logo_art.py``):
red is when the brush reaches a pixel, green is how much ink covers it. The red
channel becomes an 8-bit surface, so one frame of the animation is a new
256-colour palette and two small blits. Nothing is worked out per pixel.

Every loader returns None when its file can't be used. A start-up screen without
a logo is fine; one that stops the synth from starting is not.
"""

from __future__ import annotations

import math
from functools import lru_cache
from pathlib import Path

try:
    import pygame
except ImportError:
    pygame = None  # type: ignore[assignment]

from patch_browser.ui_theme import WHITE, mix_rgb

RGB = tuple[int, int, int]

BRAND_DIR = Path(__file__).resolve().parent / "brand"
NAME = "OhmSynth"
TAGLINE = "The Synth of Least Resistance"

DRAW_SECONDS = 1.8  # the brush stroke
NAME_AT = 1.5
TAGLINE_AT = 2.1
FADE_SECONDS = 0.8
DIM_AT = 2.6
DIM_SECONDS = 1.4
LIGHT_AT = 3.2  # the first pass of light leaves the left foot
LIGHT_PERIOD = 3.2
LIGHT_WIDTH = 0.13  # standard deviation, as a share of the stroke: no visible edge
LIGHT_MARGIN = 0.42  # how far outside the stroke a pass starts and ends
DIM_LEVEL = 0.38
ERASE_SECONDS = 2.4
BRUSH_EDGE = 0.012  # softens the brush's leading edge


def ease(x: float) -> float:
    x = max(0.0, min(1.0, x))
    return x * x * (3 - 2 * x)


def light_color(accent: RGB) -> RGB:
    return mix_rgb(accent, WHITE, 0.45)


def tagline_color(accent: RGB) -> RGB:
    """A step lighter than the name, so the thin letters hold up on the panel."""
    return mix_rgb(accent, WHITE, 0.27)


def boot_palette(bg: RGB, accent: RGB, elapsed: float, settle: float = 0.0) -> list[RGB]:
    """The mark's colour at each of 256 steps along the stroke, *elapsed* seconds in.

    The brush draws the mark, then the mark dims and light runs through it from
    foot to foot. *settle* (0..1) brings it back to the full accent at the end.
    """
    settle = ease(settle)
    front = ease(elapsed / DRAW_SECONDS) * (1 + BRUSH_EDGE)
    level = 1 - (1 - DIM_LEVEL) * ease((elapsed - DIM_AT) / DIM_SECONDS) * (1 - settle)
    base = mix_rgb(bg, accent, level)
    bright = light_color(accent)
    center = None
    if elapsed >= LIGHT_AT:
        phase = ((elapsed - LIGHT_AT) % LIGHT_PERIOD) / LIGHT_PERIOD
        center = phase * (1 + 2 * LIGHT_MARGIN) - LIGHT_MARGIN
    colors = []
    for step in range(256):
        at = step / 255
        color = base
        if center is not None:
            glow = math.exp(-((at - center) ** 2) / (2 * LIGHT_WIDTH**2)) * (1 - settle)
            color = mix_rgb(color, bright, glow)
        colors.append(mix_rgb(bg, color, max(0.0, min(1.0, (front - at) / BRUSH_EDGE))))
    return colors


def shutdown_palette(bg: RGB, accent: RGB, elapsed: float) -> list[RGB]:
    """The stroke in reverse: the ink leaves from the right foot back to the left."""
    front = (1 - ease(elapsed / ERASE_SECONDS)) * (1 + BRUSH_EDGE)
    return [mix_rgb(bg, accent, max(0.0, min(1.0, (front - step / 255) / BRUSH_EDGE))) for step in range(256)]


def _channels(name: str) -> tuple[tuple[int, int], bytes, bytes]:
    image = pygame.image.load(str(BRAND_DIR / name))
    data = pygame.image.tostring(image, "RGB")
    return image.get_size(), data[0::3], data[1::3]


@lru_cache(maxsize=2)  # the background only changes with the base theme
def _mark(bg: RGB) -> "tuple[pygame.Surface, pygame.Surface] | None":
    """(the stroke as an 8-bit surface, the background with the mark cut out of it)"""
    try:
        size, arrival, ink = _channels("ohm-mark.png")
        stroke = pygame.image.fromstring(arrival, size, "P")
        around = bytearray(len(ink) * 4)
        for channel in range(3):
            around[channel::4] = bytes([bg[channel]]) * len(ink)
        around[3::4] = bytes(255 - value for value in ink)
        return stroke, pygame.image.fromstring(bytes(around), size, "RGBA")
    except Exception as exc:  # noqa: BLE001 - see the module docstring
        print(f"Logo not drawn: {exc}")
        return None


def draw_mark(screen: "pygame.Surface", bg: RGB, colors: list[RGB], center_x: int, top: int) -> bool:
    """Draw the large mark on a plain *bg*. False when its art can't be used."""
    mark = _mark(tuple(bg))
    if mark is None:
        return False
    stroke, around = mark
    stroke.set_palette(colors)
    left = center_x - stroke.get_width() // 2
    screen.blit(stroke, (left, top))
    screen.blit(around, (left, top))
    return True


@lru_cache(maxsize=4)
def small_mark(color: RGB) -> "pygame.Surface | None":
    """The simplified mark in *color* on a clear background. Shared: don't change it."""
    try:
        size, _, ink = _channels("ohm-mark-small.png")
        pixels = bytearray(len(ink) * 4)
        for channel in range(3):
            pixels[channel::4] = bytes([color[channel]]) * len(ink)
        pixels[3::4] = ink
        return pygame.image.fromstring(bytes(pixels), size, "RGBA")
    except Exception as exc:  # noqa: BLE001 - see the module docstring
        print(f"Logo not drawn: {exc}")
        return None


@lru_cache(maxsize=8)
def _font(file_name: str, size: int) -> "pygame.font.Font":
    try:
        return pygame.font.Font(str(BRAND_DIR / file_name), size)
    except Exception:  # noqa: BLE001 - see the module docstring
        return pygame.font.Font(None, size)


def name_font(size: int) -> "pygame.font.Font":
    return _font("Federo.ttf", size)


def line_font(size: int) -> "pygame.font.Font":
    return _font("Outfit-Light.ttf", size)


def clear_caches() -> None:
    """Drop everything loaded. Fonts don't survive ``pygame.quit()``."""
    _mark.cache_clear()
    small_mark.cache_clear()
    _font.cache_clear()
