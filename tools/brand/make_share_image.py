#!/usr/bin/env python3
"""Make site/public/og.png, the picture shown when a docs link is shared.

Run it again only when the logo, name or tagline changes:

    pip install pygame cairosvg fonttools
    python tools/brand/make_share_image.py
"""

import io
import os
from pathlib import Path

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")

import cairosvg
import pygame
from fontTools.ttLib import TTFont
from fontTools.varLib.instancer import instantiateVariableFont

SITE = Path(__file__).resolve().parents[2] / "site"
SIZE = (1200, 630)
BACKGROUND = (25, 24, 23)
BLUEBERRY = (100, 110, 203)
LINE = (163, 169, 224)  # lighter, so the thin tagline stays readable when small


def main() -> None:
    pygame.init()
    image = pygame.Surface(SIZE)
    image.fill(BACKGROUND)

    svg = (SITE / "src/assets/brand/ohm-mark-large.svg").read_bytes()
    mark = pygame.image.load(io.BytesIO(cairosvg.svg2png(bytestring=svg, output_height=300)), "mark.png")
    name = pygame.font.Font(str(SITE / "public/fonts/Federo.ttf"), 104).render("OhmSynth", True, BLUEBERRY)

    outfit = io.BytesIO()
    instantiateVariableFont(TTFont(SITE / "public/fonts/Outfit.ttf"), {"wght": 300}).save(outfit)
    outfit.seek(0)
    line = pygame.font.Font(outfit, 42).render("The Synth of Least Resistance", True, LINE)

    for part, top in ((mark, 60), (name, 368), (line, 500)):
        image.blit(part, ((SIZE[0] - part.get_width()) // 2, top))
    pygame.image.save(image, str(SITE / "public/og.png"))


if __name__ == "__main__":
    main()
