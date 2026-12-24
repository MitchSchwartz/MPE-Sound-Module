"""The boot splash hands the panel to the app without a gap (no display needed)."""

from __future__ import annotations

import os
import re
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from patch_browser import dsi_splash

REPO = Path(__file__).resolve().parent.parent
PREPARE = REPO / "scripts" / "prepare-dsi-display.sh"
CMDLINE = REPO / "scripts" / "apply-dsi-cmdline.sh"


class FakeScreen:
    def get_size(self) -> tuple[int, int]:
        return (2, 2)


class LeaveFrameTests(unittest.TestCase):
    PIXELS = b"AAAABBBBCCCCDDDD"

    def leave(self, *, stride: int = 8, size: str = "2,2", depth: int = 32) -> tuple[bool, bytes]:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "virtual_size").write_text(size + "\n")
            (root / "bits_per_pixel").write_text(f"{depth}\n")
            (root / "stride").write_text(f"{stride}\n")
            panel = root / "fb0"
            panel.write_bytes(b"\xff" * 32)
            fake = mock.Mock(error=RuntimeError)
            fake.image.tobytes.return_value = self.PIXELS
            with (
                mock.patch.object(dsi_splash, "pygame", fake),
                mock.patch.object(dsi_splash, "PANEL_FRAMEBUFFER", panel),
                mock.patch.object(dsi_splash, "PANEL_FRAMEBUFFER_INFO", root),
                mock.patch.dict(os.environ),
            ):
                os.environ.pop("DISPLAY", None)
                os.environ.pop("MPE_TOUCH_WINDOWED", None)
                done = dsi_splash.leave_frame_on_panel(FakeScreen())
            return done, panel.read_bytes()

    def test_writes_the_frame(self) -> None:
        done, panel = self.leave()
        self.assertTrue(done)
        self.assertEqual(panel, self.PIXELS + b"\xff" * 16)

    def test_pads_rows_to_the_stride(self) -> None:
        done, panel = self.leave(stride=12)
        self.assertTrue(done)
        self.assertEqual(panel[:24], b"AAAABBBB\0\0\0\0CCCCDDDD\0\0\0\0")

    def test_leaves_another_kind_of_panel_alone(self) -> None:
        for other in ({"size": "4,2"}, {"depth": 16}, {"stride": 4}):
            with self.subTest(other):
                done, panel = self.leave(**other)
                self.assertFalse(done)
                self.assertEqual(panel, b"\xff" * 32)


class FramebufferChoiceTests(unittest.TestCase):
    def open_with(self, *, console: str, writes: bool = True) -> tuple[object, mock.Mock, str | None]:
        with tempfile.TemporaryDirectory() as tmp:
            con = Path(tmp) / "vtcon1"
            con.mkdir()
            (con / "name").write_text(f"(M) {console}\n")
            (con / "bind").write_text("1\n")
            fake = mock.Mock(error=RuntimeError)
            with (
                mock.patch.object(dsi_splash, "pygame", fake),
                mock.patch.object(dsi_splash, "VT_CONSOLES", Path(tmp)),
                mock.patch.object(dsi_splash, "PANEL_FRAMEBUFFER_WAIT_SECONDS", 0),
                mock.patch.object(dsi_splash, "_write_frame_to_panel", return_value=writes),
                mock.patch.object(dsi_splash, "_light_panel_framebuffer") as light,
                mock.patch.dict(os.environ, {"SDL_VIDEODRIVER": "kmsdrm"}),
            ):
                os.environ.pop("DISPLAY", None)
                os.environ.pop("MPE_TOUCH_WINDOWED", None)
                screen = dsi_splash._open_framebuffer_surface()
                return screen, light, os.environ.get("SDL_VIDEODRIVER")

    def test_used_when_the_console_is_off_the_panel(self) -> None:
        screen, light, _ = self.open_with(console="dummy device")
        self.assertIsNotNone(screen)
        light.assert_called_once()

    def test_not_used_under_the_text_console(self) -> None:
        screen, light, driver = self.open_with(console="frame buffer device")
        self.assertIsNone(screen)
        light.assert_not_called()
        self.assertEqual(driver, "kmsdrm")

    def test_falls_back_when_the_panel_does_not_match(self) -> None:
        screen, _, driver = self.open_with(console="dummy device", writes=False)
        self.assertIsNone(screen)
        self.assertEqual(driver, "kmsdrm")


class AcquireDisplayTests(unittest.TestCase):
    """The app's side: draw first, then let the splash go, when both can be open."""

    def acquire(self, *, shared: bool) -> list[str]:
        calls: list[str] = []
        screen = mock.Mock()

        def note(name: str, result=None):
            def call(*_args, **_kwargs):
                calls.append(name)
                return result

            return call

        fake = mock.Mock(error=RuntimeError)
        with (
            mock.patch.object(dsi_splash, "pygame", fake),
            mock.patch.object(dsi_splash, "configure_kmsdrm_env"),
            mock.patch.object(dsi_splash, "boot_splash_service_active", return_value=True),
            mock.patch.object(
                dsi_splash, "_open_beside_the_splash", side_effect=note("beside", screen if shared else None)
            ),
            mock.patch.object(dsi_splash, "_open_fullscreen_surface", side_effect=note("open", screen)),
            mock.patch.object(dsi_splash, "request_display_handoff", side_effect=note("request")),
            mock.patch.object(dsi_splash, "wait_for_boot_splash_release", side_effect=note("wait")),
            mock.patch.object(dsi_splash, "clear_display_handoff_request"),
            mock.patch.object(dsi_splash, "draw_splash_frame", side_effect=note("draw")),
            mock.patch.dict(os.environ),
        ):
            os.environ.pop("DISPLAY", None)
            os.environ.pop("MPE_TOUCH_WINDOWED", None)
            self.assertIs(dsi_splash.acquire_browser_display(), screen)
        return calls

    def test_draws_before_the_splash_goes(self) -> None:
        self.assertEqual(self.acquire(shared=True), ["beside", "draw", "request"])

    def test_asks_first_when_the_splash_holds_the_panel(self) -> None:
        self.assertEqual(self.acquire(shared=False), ["beside", "request", "wait", "open", "draw"])


class RequestFlagTests(unittest.TestCase):
    def test_flag_is_where_the_app_can_write(self) -> None:
        if "MPE_RUN_DIR" not in os.environ:
            self.assertEqual(dsi_splash.DISPLAY_REQUEST_FLAG.parent, Path("/run/mpe"))

    def test_an_old_request_does_not_end_a_new_splash(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            flag = Path(tmp) / "touch-display-request"
            flag.write_text("1\n")
            frames = []

            def frame(*_args, **_kwargs) -> None:
                frames.append(1)
                flag.write_text("2\n")  # the app asks after the first frame

            fake = mock.Mock(error=RuntimeError)
            fake.event.get.return_value = []
            with (
                mock.patch.object(dsi_splash, "pygame", fake),
                mock.patch.object(dsi_splash, "DISPLAY_REQUEST_FLAG", flag),
                mock.patch.object(dsi_splash, "_open_framebuffer_surface", return_value=None),
                mock.patch.object(dsi_splash, "configure_kmsdrm_env"),
                mock.patch.object(dsi_splash, "_open_fullscreen_surface"),
                mock.patch.object(dsi_splash, "start_boot_animation_clock"),
                mock.patch.object(dsi_splash, "_mark_splash_ran"),
                mock.patch.object(dsi_splash, "draw_splash_frame", side_effect=frame),
                mock.patch.object(dsi_splash, "leave_frame_on_panel") as leave,
                mock.patch.object(dsi_splash.signal, "signal"),
            ):
                dsi_splash.run_hold_loop()
            self.assertEqual(len(frames), 1)
            leave.assert_called_once()
            fake.quit.assert_called_once()
            self.assertFalse(flag.exists())


class PrepareScriptTests(unittest.TestCase):
    def test_keeps_the_running_splash_and_ends_a_stale_one(self) -> None:
        text = PREPARE.read_text(encoding="utf-8")
        functions = text[text.index("_cmdline_matches_script() {") : text.index("_wait_for_drm_release() {")]
        # A name only this test uses: the function kills whatever matches it.
        name = f"mpe_handover_test_{os.getpid()}_{time.monotonic_ns()}.py"
        with tempfile.TemporaryDirectory() as tmp:
            sleeper = Path(tmp) / name
            sleeper.write_text("import time\ntime.sleep(30)\n")
            keep, stale = (subprocess.Popen([sys.executable, str(sleeper)]) for _ in range(2))
            try:
                time.sleep(0.3)
                driver = Path(tmp) / "driver.sh"
                driver.write_text(
                    "set -euo pipefail\nSELF_PID=$$\nTERM_WAIT_S=2\nKILLED_ANY=0\n_log() { :; }\n"
                    + functions
                    + '\n_kill_stale_script "$NAME" "$KEEP"\necho "$KILLED_ANY"\n'
                    + 'KILLED_ANY=0\n_kill_stale_script "$NAME" "$KEEP"\necho "$KILLED_ANY"\n'
                )
                # Reap the stale one as soon as it ends, or it lingers as a zombie.
                run = subprocess.Popen(
                    ["bash", str(driver)],
                    env={**os.environ, "NAME": name, "KEEP": str(keep.pid)},
                    stdout=subprocess.PIPE,
                    text=True,
                )
                stale.wait(timeout=10)
                out, _ = run.communicate(timeout=10)
                self.assertEqual(run.returncode, 0)
                self.assertEqual(out.split(), ["1", "0"])
                self.assertIsNone(keep.poll())
            finally:
                for proc in (keep, stale):
                    proc.kill()
                    proc.wait()

    def test_console_text_has_no_screen_to_draw_on(self) -> None:
        added = re.findall(r'^add_token "(fbcon=[^"]+)"', CMDLINE.read_text(encoding="utf-8"), re.M)
        self.assertEqual(added, ["fbcon=map:9"])


if __name__ == "__main__":
    unittest.main()
