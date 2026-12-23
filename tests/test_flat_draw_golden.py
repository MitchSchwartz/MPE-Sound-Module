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
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests.fake_pygame import install_fake_pygame

install_fake_pygame()

from patch_browser import ui_theme  # noqa: E402
from tests.test_rack_faders import _FadersCase  # noqa: E402
from tests.test_rack_home import center  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[1]
GOLDEN = REPO_ROOT / "tests" / "fixtures" / "flat-draw-golden.json"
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


#: Machine state outside the repo: a module-level path under one of these is
#: moved into the test's empty sandbox, so the frames read nothing the
#: developer's laptop or a CI runner happens to hold (saved volume, theme and
#: clock prefs, /run/mpe state, /etc/mpe/mpe.env, installed soundfonts).
_MACHINE_ROOTS = tuple(dict.fromkeys((
    "/home/", "/root/", "/run/", "/etc/", "/var/", "/usr/share/", "/tmp/mpe", "/proc/", "/sys/", "/dev/", "/opt/",
    "/srv/", "/media/", "/mnt/",
    # the home the modules saw at import, wherever it is (a CI runner's may be anywhere)
    str(Path.home()).rstrip("/") + "/", os.path.expanduser("~").rstrip("/") + "/",
)))


def _relocate(value, sandbox: Path, keep: tuple[str, ...]):
    """`value` with every machine path in it moved under `sandbox` (same type);
    the original object when nothing in it is a machine path."""
    if isinstance(value, (Path, str)):
        text = os.fspath(value)
        if text.startswith(_MACHINE_ROOTS) and not text.startswith(keep):
            moved = sandbox / text.lstrip("/")
            return moved if isinstance(value, Path) else str(moved)
        return value
    if isinstance(value, (tuple, list)) and value:
        items = [_relocate(v, sandbox, keep) for v in value]
        if any(a is not b for a, b in zip(items, value)):
            return type(value)(items) if not hasattr(value, "_fields") else type(value)(*items)
    return value


class FlatIsUnchanged(_FadersCase):
    """Hermetic: the environment, and every machine path a browser module
    reads, are pinned before the browser is built (see `_pin_machine`)."""

    VOLUME_LEVEL = 1.0  # the Vol fader's stored level: the default for a fresh install

    def setUp(self):
        sandbox = Path(tempfile.mkdtemp(prefix="flat-golden-"))
        self.addCleanup(shutil.rmtree, sandbox, True)
        self.sandbox = sandbox
        # No MPE_* setting leaks in from the shell or a CI runner; the run dir,
        # appliance home and env file are the empty sandbox.
        env = {k: v for k, v in os.environ.items() if not k.startswith("MPE_")}
        env.update({
            "HOME": str(sandbox / "home"),
            "MPE_HOME": str(sandbox / "home"),
            "MPE_RUN_DIR": str(sandbox / "run"),
            "MPE_APPLIANCE_ENV_FILE": str(sandbox / "mpe.env"),
            "MPE_UAC2_RECOVERY_STATE": str(sandbox / "uac2-recovery.state"),
            "MPE_ENV_FILE": "",  # audio_profile: no appliance env file
            "TZ": "UTC",
        })
        patcher = mock.patch.dict(os.environ, env, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)
        super().setUp()  # its own temp files (choice, routing, stores) on top
        self._pin_machine()
        # The accent globals are read from the prefs file at import: pin them
        # to the defaults and put the importer's back after.
        saved = (ui_theme.ACCENT, ui_theme.TEXT, ui_theme.MUTED, ui_theme.ACCENT_STYLE)

        def restore():
            ui_theme.ACCENT, ui_theme.TEXT, ui_theme.MUTED, ui_theme.ACCENT_STYLE = saved

        self.addCleanup(restore)
        # The golden was drawn with the Purple preset, which was then the default.
        # The app reads its preferences again as it starts, so pin the default.
        default = mock.patch.object(ui_theme, "DEFAULT_ACCENT_RGB", (127, 27, 228))
        default.start()
        self.addCleanup(default.stop)
        ui_theme.apply_theme_preferences(ui_theme.ThemePreferences(
            ui_theme.THEME_MODE_STANDARD, ui_theme.DEFAULT_ACCENT_RGB, ui_theme.DEFAULT_ACCENT_STYLE))

    def _pin_machine(self) -> None:
        keep = (str(self.root), str(self.sandbox), str(REPO_ROOT))
        for name, module in list(sys.modules.items()):
            if not name.startswith("patch_browser") or module is None:
                continue
            for attr, value in list(vars(module).items()):
                if attr.startswith("__") or callable(value) or isinstance(value, type):
                    continue
                moved = _relocate(value, self.sandbox, keep)
                if moved is not value:
                    patcher = mock.patch.object(module, attr, moved)
                    patcher.start()
                    self.addCleanup(patcher.stop)

    def frames(self) -> dict:
        b = self.rack()
        b.volume_level = self.VOLUME_LEVEL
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
        # The Wi-Fi row reads a cache that a background nmcli call fills: pin it
        # so the frame does not depend on the machine's network.
        b._wifi_label_cache = "Wi‑Fi — Not connected"
        with mock.patch(
            "patch_browser.touch_browser_wifi_modal.wifi_settings_row_label",
            return_value="Wi‑Fi — Not connected",
        ):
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
