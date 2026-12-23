#!/usr/bin/env python3
"""Rebuild the logo art the touch screen draws (patch_browser/brand/).

Run it after the logo changes. It needs numpy, scipy, pillow, cairosvg and
fonttools; none of them are needed on the device.

ohm-mark.png        red = when the brush reaches the pixel (0 the left foot, 255
                    the right), green = how much ink covers it. The boot screen
                    animates the red channel.
ohm-mark-small.png  green only: the simplified drawing for small sizes.
Outfit-Light.ttf    the light weight of the site's variable Outfit, Latin only.
"""

from __future__ import annotations

import io
import re
import shutil
from pathlib import Path

import cairosvg
import numpy as np
from fontTools import subset
from fontTools.ttLib import TTFont
from fontTools.varLib import instancer
from PIL import Image
from scipy.spatial import cKDTree

ROOT = Path(__file__).resolve().parents[2]
SITE = ROOT / "site"
OUT = ROOT / "patch_browser" / "brand"
MARK_PX = 230
SMALL_PX = 40
STROKE_W = 0.39  # brush width, in the units of centre_line()


def centre_line() -> np.ndarray:
    """The path the brush follows: left foot, round the bowl, right foot (y up)."""
    gap, radius, turn, foot = np.radians(45), 0.235, np.radians(132), 0.40
    th = np.linspace(gap, 2 * np.pi - gap, 2400)
    wobble = 1 + 0.012 * np.sin(th * 1.5 + 0.6)
    bowl = np.c_[-np.sin(th) * wobble, -np.cos(th) * wobble]

    def foot_from(point, tangent, side):
        tangent = tangent / np.hypot(*tangent)
        normal = np.array([-tangent[1], tangent[0]]) * side
        a = np.linspace(0, turn, int(radius * turn / 0.0025))[1:, None]
        curl = point + radius * (np.sin(a) * tangent + (1 - np.cos(a)) * normal)
        end = np.cos(turn) * tangent + np.sin(turn) * normal
        return np.r_[curl, curl[-1] + np.linspace(0, foot, int(foot / 0.0025))[1:, None] * end]

    left = foot_from(bowl[0], bowl[0] - bowl[1], -1)[::-1]
    right = foot_from(bowl[-1], bowl[-1] - bowl[-2], 1)
    return np.r_[left, bowl, right]


def coverage(svg: Path, px: int) -> np.ndarray:
    png = cairosvg.svg2png(url=str(svg), output_width=px, output_height=px)
    return np.asarray(Image.open(io.BytesIO(png)).convert("RGBA"))[:, :, 3]


def arrival(svg: Path, px: int) -> np.ndarray:
    """0..255 along the brush's path for every pixel, in the drawing's own 1000-unit box."""
    numbers = re.findall(r"(-?[\d.]+) (-?[\d.]+)", re.search(r' d="([^"]+)"', svg.read_text())[1])
    points = np.array(numbers, float)
    top, bottom = points[:, 1].min(), points[:, 1].max()
    line = centre_line()
    high, low = line[:, 1].max() + STROKE_W / 2, line[:, 1].min() - STROKE_W / 2
    scale = (bottom - top) / (high - low)
    x = 500 + (line[:, 0] - (line[:, 0].max() + line[:, 0].min()) / 2) * scale
    y = top + (high - line[:, 1]) * scale
    along = np.r_[0, np.cumsum(np.hypot(np.diff(x), np.diff(y)))]
    grid = (np.arange(px) + 0.5) * 1000 / px
    gx, gy = np.meshgrid(grid, grid)
    _, nearest = cKDTree(np.c_[x, y]).query(np.c_[gx.ravel(), gy.ravel()])
    return np.round(along[nearest] / along[-1] * 255).reshape(px, px).astype(np.uint8)


def save(name: str, red: np.ndarray, green: np.ndarray) -> None:
    red = np.where(green > 0, red, 0).astype(np.uint8)
    Image.fromarray(np.dstack([red, green, np.zeros_like(green)]), "RGB").save(OUT / name, optimize=True)


def main() -> None:
    OUT.mkdir(exist_ok=True)
    large = SITE / "src/assets/brand/ohm-mark-large.svg"
    save("ohm-mark.png", arrival(large, MARK_PX), coverage(large, MARK_PX))
    small = coverage(SITE / "src/assets/brand/ohm-mark.svg", SMALL_PX)
    save("ohm-mark-small.png", np.zeros_like(small), small)

    fonts = SITE / "public/fonts"
    for name in ("Federo.ttf", "Federo-OFL.txt", "Outfit-OFL.txt"):
        shutil.copyfile(fonts / name, OUT / name)
    light = instancer.instantiateVariableFont(TTFont(fonts / "Outfit.ttf"), {"wght": 300}, updateFontNames=True)
    cut = subset.Subsetter()
    cut.populate(unicodes=[*range(0x20, 0x7F), *range(0xA0, 0x180), 0x2013, 0x2014, 0x2019, 0x2026])
    cut.subset(light)
    light.save(OUT / "Outfit-Light.ttf")


if __name__ == "__main__":
    main()
