"""Flat stays exactly as it was (R6). The Soft theme shares the drawing code
with Flat, so every pygame.draw call and every text colour of a set of Flat
frames is recorded in a golden file and compared on each run.

The golden was recorded from the tree before any Soft review fix (e8555575),
when Flat still matched its pre-Soft drawing. Regenerate it only for an
intended Flat change:

    FLAT_GOLDEN_WRITE=1 python3 -m unittest tests.test_flat_draw_golden
"""

from __future__ import annotations

import json
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

from tests.fake_pygame import install_fake_pygame

install_fake_pygame()

from patch_browser import ui_theme  # noqa: E402
from tests.test_rack_faders import _FadersCase  # noqa: E402
from tests.test_rack_home import center  # noqa: E402

GOLDEN = Path(__file__).resolve().parent / "fixtures" / "flat-draw-golden.json"
DRAW_CALLS = ("rect", "line", "lines", "circle", "polygon", "arc")
FONTS = ("font_lg", "font_md", "font_sm", "font_xs")


def _norm(value):
    if hasattr(value, "x") and hasattr(value, "w") and hasattr(value, "h"):
        return ["R", int(value.x), int(value.y), int(value.w), int(value.h)]
    if isinstance(value, (list, tuple)):
        return [_norm(v) for v in value]
    if isinstance(value, float):
        return round(value, 3)
    if isinstance(value, (int, str)) or value is None:
        return value
    return type(value).__name__


def _dump(frames: dict) -> str:
    """One draw call per line, so a diff of the golden reads call by call."""
    parts = []
    for name, calls in frames.items():
        body = ",\n".join("  " + json.dumps(call, ensure_ascii=False) for call in calls)
        parts.append(f"{json.dumps(name)}: [\n{body}\n]")
    return "{\n" + ",\n".join(parts) + "\n}\n"


class _Recorder:
    def __init__(self, case, b):
        self.log: list = []
        pg = sys.modules["pygame"]
        for name in DRAW_CALLS:
            self._patch(case, pg.draw, name, self._draw(name))
        for name in FONTS:
            font = getattr(b, name)
            self._patch(case, font, "render", self._render(name, font.render))

    @staticmethod
    def _patch(case, owner, attr, fn):
        patcher = mock.patch.object(owner, attr, side_effect=fn)
        patcher.start()
        case.addCleanup(patcher.stop)

    def _draw(self, name):
        def record(*args, **kwargs):
            self.log.append([name, _norm(args[1:]), {k: _norm(v) for k, v in sorted(kwargs.items())}])
        return record

    def _render(self, name, real):
        def record(text, antialias, colour):
            self.log.append([name, text, _norm(colour)])
            return real(text, antialias, colour)
        return record

    def take(self) -> list:
        out, self.log = self.log, []
        return out


class FlatIsUnchanged(_FadersCase):
    def frames(self) -> dict:
        b = self.rack()
        b.theme_mode = ui_theme.THEME_MODE_STANDARD
        b.theme = ui_theme.theme_for_mode(b.theme_mode)
        b._layout()
        rec = _Recorder(self, b)
        frames = {}
        b._draw_browser()
        frames["rack"] = rec.take()
        with mock.patch.object(type(b), "_vol_popover_up", return_value=True):
            b._draw_browser()
        frames["vol_popover"] = rec.take()
        b._handle_browser_tap(center(b.rack_cards["sampler"].expand_rect))
        b._draw_browser()
        frames["open_card"] = rec.take()
        for engine in ("surge", "sampler", "sampler_b"):
            b._open_patch_screen(engine)
            b._draw_browser()
            frames[f"patch_{engine}"] = rec.take()
        b._open_scenes_screen()
        b._draw_scenes_screen()
        frames["scenes"] = rec.take()
        b._open_settings_panel()
        b._draw_settings()
        frames["settings"] = rec.take()
        return frames

    def test_flat_frames_draw_exactly_what_the_golden_recorded(self):
        frames = json.loads(json.dumps(self.frames()))  # tuples as lists, as stored
        if os.environ.get("FLAT_GOLDEN_WRITE") == "1":
            GOLDEN.write_text(_dump(frames))
            self.skipTest(f"wrote {GOLDEN}")
        golden = json.loads(GOLDEN.read_text())
        self.assertEqual(sorted(frames), sorted(golden))
        for name in golden:
            with self.subTest(frame=name):
                self.assertGreater(len(golden[name]), 0)
                self.assertEqual(frames[name], golden[name])


if __name__ == "__main__":
    unittest.main()
