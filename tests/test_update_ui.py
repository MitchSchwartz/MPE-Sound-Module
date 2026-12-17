"""Phase 4.4: the Software view, the Settings badge and the install warning.

The UI only reads files the checker and installer write (their schemas are
fixed in the update spec) and forks only on a tap. These tests write those
files by hand into a temp dir and drive the browser through fake pygame.
"""

from __future__ import annotations

import ast
import json
import re
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

from tests.fake_pygame import install_fake_pygame

install_fake_pygame()

from patch_browser import ui_theme  # noqa: E402
from patch_browser import update_status as us  # noqa: E402
from patch_browser.touch_ui_enums import Screen  # noqa: E402
from tests.test_fx_touch_ui import _BrowserCase  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[1]
INSTALLED_BUILD = 20261215185930
NEW_BUILD = 20261220120000
SHA = "ab" * 32
INSTALL_CMD = ["sudo", "-n", "systemctl", "start", "--no-block", "mpe-update-install.service"]
CHECK_CMD = ["sudo", "-n", "systemctl", "start", "--no-block", "mpe-update-check.service"]


def _center(rect):
    return rect.x + rect.w // 2, rect.y + rect.h // 2


def _status(result="available", build=NEW_BUILD, payload=1_253_000_000):
    available = None
    if result == "available":
        available = {
            "version": "2026.12.20", "build": build, "tag": "v2026.12.20", "prerelease": False,
            "summary": "Faster patch loading and a fix for the Wi-Fi list.",
            "mpeu_url": "https://example.invalid/mpe-2026.12.20.mpeu",
            "payload_bytes": payload, "manifest_sha256": SHA, "signature": "release-key",
        }
    return {
        "schema": 1, "installed": {"version": "2026.12.15.11", "build": INSTALLED_BUILD},
        "channel": "stable", "checked_at": "2026-12-15T23:10:04Z", "etag": "W/\"x\"",
        "result": result, "available": available,
    }


class _Files(_BrowserCase):
    """A fake state dir and run dir, an image-looking unit, and a reader on them."""

    def setUp(self):
        super().setUp()
        # One pygame for every browser module: another test module may have left
        # a different (mock) pygame bound in some of them (as test_rack_faders does).
        for name, module in list(sys.modules.items()):
            if name.startswith("patch_browser.") and hasattr(module, "pygame") and module.pygame is not sys.modules["pygame"]:
                p = mock.patch.object(module, "pygame", sys.modules["pygame"])
                p.start()
                self.addCleanup(p.stop)
        self.state = self.root / "state" / "mpe" / "update"
        self.run = self.root / "run"
        self.state.mkdir(parents=True)
        (self.root / "dt").mkdir()
        self.run.mkdir()
        self.release = self.root / "release.json"
        self.release.write_text(json.dumps({"version": "2026.12.15.11", "build": INSTALLED_BUILD}))
        self.cmdline = self.root / "cmdline"
        self.cmdline.write_text("console=tty1 mpe.slot=a quiet")
        self.now = [1000.0]
        self.dev_flag = self.root / "dev-mode"
        self.dev_checkout = self.root / "devco"
        self.paths = us.UpdatePaths(state_dir=self.state, run_dir=self.run,
                                    release_json=self.release, cmdline=self.cmdline,
                                    dev_flag=self.dev_flag, dev_checkout=self.dev_checkout,
                                    dt_bootloader=self.root / "dt")
        self.reader = us.UpdateStatusReader(self.paths, clock=lambda: self.now[0])

    def put(self, name, data, where=None):
        path = (where or self.state) / name
        path.write_text(json.dumps(data))
        return path

    def refresh(self, *, software_open=False):
        self.now[0] += 2.5
        self.reader.poll(software_open=software_open)

    def browser(self):
        b = self._make_browser(fx_enabled=False)
        b._update_reader = self.reader
        return b

    def open_software(self, b):
        b._open_settings_panel()
        b._settings_slide = 1.0
        b._settings_view = "software"
        self.refresh(software_open=True)
        b._layout_settings_content()
        b._sync_settings_scroll_viewport()

    def hit_center(self, b, rect):
        b._settings_content_scroll._scroll_pixels = max(0.0, float(rect.y - 60))
        screen = b._panel_local_to_screen(rect, scrolled=True)
        return b._settings_hit_at(_center(screen))

    def drawn_text(self, b, draw):
        seen = []
        for font in (b.font_sm, b.font_md, b.font_lg, b.font_xs):
            real = font.render
            patcher = mock.patch.object(
                font, "render", side_effect=lambda t, *a, _r=real, **k: (seen.append(t), _r(t, *a, **k))[1])
            patcher.start()
            self.addCleanup(patcher.stop)
        draw()
        return seen

    def tap_confirm(self, b, which):
        rect = b._calibrate_confirm_yes if which == "yes" else b._calibrate_confirm_no
        b._handle_calibrate_confirm_pointer_down(_center(rect))
        b._handle_calibrate_confirm_pointer_up(_center(rect))


class Estimate(unittest.TestCase):
    def test_the_spec_figures(self):
        self.assertEqual(us.estimate_unavailable_s(1_253_000_000, "online"), 1500)
        self.assertEqual(us.estimate_unavailable_s(1_253_000_000, "usb"), 600)

    def test_constants_are_cited_in_one_place(self):
        self.assertEqual(us.ONLINE_BYTES_PER_S, 1_000_000)
        self.assertEqual(us.USB_BYTES_PER_S, 10_000_000)
        self.assertEqual(us.FIXED_S, 180)

    def test_always_a_whole_multiple_of_five_minutes_and_never_zero(self):
        for size in (0, 1, 10**6, 10**8, 3 * 10**9):
            for source in ("online", "usb"):
                n = us.estimate_unavailable_s(size, source)
                self.assertEqual(n % 300, 0)
                self.assertGreaterEqual(n, 300)

    def test_a_bigger_payload_never_estimates_less(self):
        self.assertGreater(us.estimate_unavailable_s(5 * 10**9, "online"),
                           us.estimate_unavailable_s(10**9, "online"))


class Lint(unittest.TestCase):
    def test_update_status_imports_no_fork_or_network_module(self):
        tree = ast.parse((REPO_ROOT / "patch_browser" / "update_status.py").read_text())
        banned = {"subprocess", "urllib", "socket", "http"}
        found = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                found |= {a.name.split(".")[0] for a in node.names}
            elif isinstance(node, ast.ImportFrom) and node.module:
                found.add(node.module.split(".")[0])
        self.assertEqual(found & banned, set())


class Reader(_Files):
    def test_300_frames_over_ten_seconds_make_at_most_six_rounds(self):
        self.put("status.json", _status())
        for _ in range(300):
            self.now[0] += 10.0 / 300
            self.reader.poll()
        self.assertLessEqual(self.reader.rounds, 6)
        self.assertGreaterEqual(self.reader.rounds, 1)

    def test_reparses_only_when_a_file_changed(self):
        path = self.put("status.json", _status())
        self.refresh()
        first = self.reader.view
        self.refresh()
        self.assertIs(self.reader.view, first)
        path.write_text(json.dumps(_status("current")))
        import os
        os.utime(path, ns=(10**18, 10**18))
        self.refresh()
        self.assertIsNot(self.reader.view, first)
        self.assertFalse(self.reader.view.badge)

    def test_the_outcome_files_are_not_read_unless_the_view_is_open(self):
        self.put("last-result.json", {"result": "ok", "build": NEW_BUILD})
        self.refresh()
        self.assertIsNone(self.reader.view.outcome)
        self.refresh(software_open=True)
        self.assertIsNotNone(self.reader.view.outcome)

    def test_garbage_in_a_file_is_ignored(self):
        (self.state / "status.json").write_text("{not json")
        self.refresh()
        self.assertFalse(self.reader.view.badge)


class ViewModel(_Files):
    def test_available_with_a_higher_build_shows_the_badge(self):
        self.put("status.json", _status())
        self.refresh()
        self.assertTrue(self.reader.view.badge)
        self.assertEqual(self.reader.view.available["version"], "2026.12.20")

    def test_a_build_that_is_not_higher_shows_none(self):
        self.put("status.json", _status(build=INSTALLED_BUILD))
        self.refresh()
        self.assertFalse(self.reader.view.badge)

    def test_current_shows_none(self):
        self.put("status.json", _status("current"))
        self.refresh()
        self.assertFalse(self.reader.view.badge)

    def test_a_usb_offer_shows_the_badge(self):
        self.put("usb-update.json", {"schema": 1, "updated": 1, "offers": [
            {"device": "sda1", "path": "/run/mpe/usb/sda1/MPE-Update/x.mpeu", "version": "2026.12.21",
             "build": NEW_BUILD + 1, "summary": "s", "signature": "release-key",
             "payload_bytes": 5, "manifest_sha256": SHA}], "keys": []}, where=self.run)
        self.refresh()
        self.assertTrue(self.reader.view.badge)

    def test_the_badge_hides_during_an_install(self):
        self.put("status.json", _status())
        self.put("update-progress.json", {"schema": 1, "state": "downloading", "source": "online",
                                          "chunk": 12, "of": 36, "restart_at": None, "error": None},
                 where=self.run)
        self.refresh()
        self.assertFalse(self.reader.view.badge)
        self.assertTrue(self.reader.view.installing)
        self.assertEqual(self.reader.progress_line(), "Downloading 12 of 36")

    def test_progress_wording(self):
        cases = {
            "waiting-network": "Waiting for network",
            "verifying": "Checking",
            "writing-boot": "Checking",
        }
        for state, text in cases.items():
            self.put("update-progress.json", {"schema": 1, "state": state, "source": "online"}, where=self.run)
            import os
            os.utime(self.run / "update-progress.json", ns=(int(self.now[0] * 1e9) + 10**12,) * 2)
            self.refresh()
            self.assertEqual(self.reader.progress_line(), text, state)

    def test_restart_countdown(self):
        with mock.patch("patch_browser.update_status.time.time", return_value=1000.0):
            self.put("update-progress.json", {"schema": 1, "state": "restarting", "source": "online",
                                              "restart_at": 1007.2}, where=self.run)
            self.refresh()
            self.assertEqual(self.reader.progress_line(), "Restarting in 8 s")
            self.assertTrue(self.reader.view.can_cancel)

    def test_failure_messages(self):
        for code, text in ((5, "No network. Tap Install to resume"),
                           (4, "The update's signature is not trusted"),
                           (11, "Remove the USB stick, then tap Finish"),
                           (9, "Install failed (code 9)")):
            path = self.put("update-progress.json", {"schema": 1, "state": "failed", "source": "online",
                                                      "error": {"code": code, "message": "x"}}, where=self.run)
            import os
            os.utime(path, ns=(int(self.now[0] * 1e9) + code * 10**12,) * 2)
            self.refresh(software_open=True)
            self.assertEqual(self.reader.view.outcome, ("failed", text), code)
            self.assertFalse(self.reader.view.installing)

    def test_outcomes_from_the_result_files(self):
        self.put("last-result.json", {"result": "ok", "build": NEW_BUILD, "version": "2026.12.20"})
        self.refresh(software_open=True)
        self.assertEqual(self.reader.view.outcome[0], "updated")
        self.put("last-result.json", {"result": "rolled_back", "build": NEW_BUILD, "reason": "audio check failed"})
        import os
        os.utime(self.state / "last-result.json", ns=(10**18 + 5,) * 2)
        self.refresh(software_open=True)
        self.assertEqual(self.reader.view.outcome, ("rolled_back", "Rolled back: audio check failed"))

    def test_an_open_update_without_a_trial_is_interrupted(self):
        self.put("pending.json", {"build": NEW_BUILD, "to_slot": "b"})
        self.refresh(software_open=True)
        self.assertEqual(self.reader.view.outcome, ("interrupted", "Install interrupted. Tap to finish"))

    def test_checking_until_the_request_id_matches_with_a_cap(self):
        self.put("status.json", _status("current"))
        self.put("update-check.json", {"schema": 1, "request_id": None, "attempt_at": "x", "outcome": "ok"}, where=self.run)
        self.refresh()
        self.reader.note_check_tap("111.5")
        self.assertTrue(self.reader.checking)
        self.assertEqual(self.reader.check_lines(), ("Checking…",))
        self.put("update-check.json", {"schema": 1, "request_id": "111.5", "attempt_at": "x", "outcome": "offline"}, where=self.run)
        import os
        os.utime(self.run / "update-check.json", ns=(10**18 + 9,) * 2)
        self.refresh()
        self.assertFalse(self.reader.checking)
        self.assertEqual(self.reader.check_lines()[0], "Up to date")

    def test_a_check_that_finds_nothing_says_up_to_date(self):
        # Mitch, 2026-12-16: the check finished and the row went back to
        # "Check for updates" with no sign it had found nothing.
        self.put("status.json", _status("current"))
        self.refresh()
        self.assertEqual(self.reader.check_lines()[0], "Up to date")
        self.assertTrue(self.reader.check_lines()[1].startswith("Checked "))

    def test_a_check_with_no_answer_yet_says_last_checked(self):
        status = _status("current")
        status["result"] = "error"
        self.put("status.json", status)
        self.refresh()
        self.assertEqual(len(self.reader.check_lines()), 1)
        self.assertTrue(self.reader.check_lines()[0].startswith("Checked "))

    def test_a_check_today_says_today(self):
        from datetime import datetime, timezone
        status = _status("current")
        status["checked_at"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        self.put("status.json", status)
        self.refresh()
        self.assertIn("Checked today ", self.reader.check_lines()[-1])

    def test_checking_gives_up_after_30_seconds(self):
        self.reader.note_check_tap("222.5")
        self.refresh()
        self.assertTrue(self.reader.checking)
        self.now[0] += 31
        self.reader.poll()
        self.assertFalse(self.reader.checking)

    def test_a_failed_check_leaves_last_checked_unchanged(self):
        self.put("status.json", _status("current"))
        self.refresh()
        before = self.reader.check_lines()
        self.put("update-check.json", {"schema": 1, "request_id": "5", "attempt_at": "x", "outcome": "offline"}, where=self.run)
        self.refresh()
        self.assertEqual(self.reader.check_lines(), before)

    def test_a_non_image_unit_hides_everything_to_do_with_updates(self):
        self.cmdline.write_text("console=tty1 quiet")
        self.put("status.json", _status())
        self.refresh()
        self.assertFalse(self.reader.view.is_image)
        self.assertFalse(self.reader.view.badge)
        self.assertEqual(self.reader.view.version_lines, ("Development checkout",))


class OutcomeParity(_Files):
    """The outcome row is the installer's own verdict (mpe_trial.status)."""

    def verdicts(self):
        trial = us._load_trial()
        ctx = trial.Ctx(state_dir=self.root / "state", cmdline=self.cmdline, dt_bootloader=self.root / "dt")
        self.refresh(software_open=True)
        return trial.status(ctx)["state"], self.reader.view.outcome

    def test_the_fixture_table_matches_mpe_trial_status(self):
        pending = {"build": NEW_BUILD, "to_slot": "b"}
        table = [
            ("idle", None, None, "idle", None),
            ("ok", None, {"result": "ok", "build": NEW_BUILD, "version": "2026.12.20"}, "ok", "updated"),
            ("rolled_back", None, {"result": "rolled_back", "build": NEW_BUILD, "reason": "audio check failed"},
             "rolled_back", "rolled_back"),
            ("interrupted", pending, None, "interrupted", "interrupted"),
            ("in-progress", dict(pending, tryboot_at=5), None, "in-progress", None),
        ]
        for name, pend, result, want_state, want_kind in table:
            for f in ("pending.json", "last-result.json"):
                (self.state / f).unlink(missing_ok=True)
            if pend is not None:
                self.put("pending.json", pend)
            if result is not None:
                self.put("last-result.json", result)
            state, outcome = self.verdicts()
            self.assertEqual(state, want_state, name)
            self.assertEqual(outcome[0] if outcome else None, want_kind, name)


class SoftwareView(_Files):
    def test_the_root_view_has_a_hit_testable_software_row(self):
        b = self.browser()
        b._open_settings_panel()
        b._settings_slide = 1.0
        b._sync_settings_scroll_viewport()
        self.assertGreater(b.settings_software_drill_rect.h, 0)
        self.assertEqual(self.hit_center(b, b.settings_software_drill_rect), "software_drill")
        self.assertIn("Software", [label for _r, label, _e in b._settings_section_headers])

    def test_the_section_sits_after_looper_and_before_advanced(self):
        b = self.browser()
        b._open_settings_panel()
        labels = [label for _r, label, _e in b._settings_section_headers]
        self.assertEqual(labels[-2:], ["Looper", "Software"])
        self.assertLess(b.looper_hud_toggle_rect.y, b.settings_software_drill_rect.y)
        self.assertLess(b.settings_software_drill_rect.y, b.settings_advanced_header_rect.y)

    def test_tapping_the_row_opens_the_software_view_and_back_returns(self):
        b = self.browser()
        b._open_settings_panel()
        b._execute_settings_hit("software_drill", (0, 0))
        self.assertEqual(b._settings_view, "software")
        self.assertEqual(b.midi_routing_row_rect.h, 0)
        b._execute_settings_hit("settings_back", (0, 0))
        self.assertEqual(b._settings_view, "root")

    def test_the_back_button_is_live_in_the_software_view(self):
        b = self.browser()
        self.open_software(b)
        back = b._panel_local_to_screen(b._settings_back_btn)
        self.assertEqual(b._settings_hit_at(_center(back)), "settings_back")

    def test_audio_still_drills_in(self):
        b = self.browser()
        b._open_settings_panel()
        b._execute_settings_hit("audio_drill", (0, 0))
        self.assertEqual(b._settings_view, "audio")
        self.assertGreater(b.audio_profile_row_rect.h, 0)
        self.assertEqual(b.software_check_rect.h, 0)

    def test_the_title_and_draw_do_not_raise_in_both_themes(self):
        for mode in (ui_theme.THEME_MODE_STANDARD, ui_theme.THEME_MODE_SOFT):
            self.put("status.json", _status())
            b = self.browser()
            b.theme_mode = mode
            b.theme = ui_theme.theme_for_mode(mode)
            self.open_software(b)
            texts = self.drawn_text(b, b._draw_settings)
            self.assertIn("Software", texts)

    def test_rows_with_an_update_available(self):
        self.put("status.json", _status())
        b = self.browser()
        self.open_software(b)
        for rect in (b.software_version_rect, b.software_check_rect):
            self.assertGreater(rect.h, 0)
        texts = self.drawn_text(b, b._draw_settings)
        self.assertIn("Install update", texts)
        self.assertNotIn("Check for updates", texts)
        self.assertTrue(any("2026.12.20" in t for t in texts))
        self.assertIn("2026.12.15.11", texts)
        self.assertIn(f"Build {INSTALLED_BUILD}", texts)
        self.assertEqual(self.hit_center(b, b.software_check_rect), "software_install")
        self.assertFalse(hasattr(b, "software_install_rect"))

    def test_no_update_rows_when_current(self):
        self.put("status.json", _status("current"))
        b = self.browser()
        self.open_software(b)
        self.assertGreater(b.software_check_rect.h, 0)
        self.assertIn("Check for updates", self.drawn_text(b, b._draw_settings))
        self.assertEqual(self.hit_center(b, b.software_check_rect), "software_check")

    def test_a_non_image_unit_hides_the_update_rows(self):
        self.cmdline.write_text("quiet")
        self.put("status.json", _status())
        b = self.browser()
        self.open_software(b)
        self.assertEqual(b.software_check_rect.h, 0)
        self.assertGreater(b.software_version_rect.h, 0)
        self.assertIn("Development checkout", self.drawn_text(b, b._draw_settings))

    def test_failed_code_5_reads_no_network_tap_install(self):
        self.put("status.json", _status())
        self.put("update-progress.json", {"schema": 1, "state": "failed", "source": "online",
                                          "error": {"code": 5, "message": "x"}}, where=self.run)
        b = self.browser()
        self.open_software(b)
        self.assertIn("No network. Tap Install to resume", " ".join(self.drawn_text(b, b._draw_settings)))
        self.assertEqual(self.hit_center(b, b.software_check_rect), "software_install")

    def test_progress_replaces_the_install_row_and_cancel_shows_in_the_countdown(self):
        self.put("status.json", _status())
        self.put("update-progress.json", {"schema": 1, "state": "restarting", "source": "online",
                                          "restart_at": time.time() + 9}, where=self.run)
        b = self.browser()
        self.open_software(b)
        # The card reads Installing and has no action; Cancel sits right under it.
        self.assertEqual(b._software_lines["software_check_rect"][0], "Installing")
        self.assertIsNone(self.hit_center(b, b.software_check_rect))
        self.assertEqual(b.software_cancel_rect.y, b.software_check_rect.bottom + 8)
        self.assertGreater(b.software_cancel_rect.h, 0)
        self.assertEqual(self.hit_center(b, b.software_cancel_rect), "software_cancel")

    def test_cancel_writes_the_cancel_file_and_forks_nothing(self):
        self.put("update-progress.json", {"schema": 1, "state": "restarting", "source": "online",
                                          "restart_at": time.time() + 9}, where=self.run)
        b = self.browser()
        self.open_software(b)
        with mock.patch("subprocess.run") as run:
            b._execute_settings_hit("software_cancel", (0, 0))
        run.assert_not_called()
        self.assertTrue((self.run / "update-cancel").exists())

    def test_check_taps_write_a_request_and_start_the_unit_once(self):
        b = self.browser()
        self.open_software(b)
        with mock.patch("subprocess.run", return_value=mock.Mock(returncode=0, stderr="")) as run:
            b._execute_settings_hit("software_check", (0, 0))
        run.assert_called_once()
        self.assertEqual(run.call_args.args[0], CHECK_CMD)
        request = json.loads((self.run / "update-check-request.json").read_text())
        self.assertTrue(request["request_id"])
        self.assertTrue(self.reader.checking)

    def test_a_repeat_check_tap_while_checking_does_nothing(self):
        b = self.browser()
        self.open_software(b)
        with mock.patch("subprocess.run", return_value=mock.Mock(returncode=0, stderr="")) as run:
            b._execute_settings_hit("software_check", (0, 0))
            b._execute_settings_hit("software_check", (0, 0))
        self.assertEqual(run.call_count, 1)

    def test_tapping_an_interrupted_outcome_asks_the_installer_to_finish(self):
        self.put("pending.json", {"build": NEW_BUILD, "to_slot": "b"})
        b = self.browser()
        self.open_software(b)
        # One button: the finish state sits on the main update button, no separate row.
        self.assertEqual(b.software_outcome_rect.h, 0)
        self.assertEqual(self.hit_center(b, b.software_check_rect), "software_outcome")
        self.assertIn("Finish update", self.drawn_text(b, b._draw_settings))
        with mock.patch("subprocess.run", return_value=mock.Mock(returncode=0, stderr="")) as run:
            b._execute_settings_hit("software_outcome", (0, 0))
        self.assertEqual(json.loads((self.run / "update-request.json").read_text()), {"action": "finish"})
        self.assertEqual(run.call_args.args[0], INSTALL_CMD)


class Badge(_Files):
    def circles(self, b):
        pg = __import__("sys").modules["pygame"]
        pg.draw.circle.reset_mock()
        b._draw_status_bar_widgets()
        rect = b.system_settings_btn
        return [c for c in pg.draw.circle.call_args_list
                if c.args[3] == 4 and rect.x <= c.args[2][0] <= rect.right and rect.y <= c.args[2][1] <= rect.bottom]

    def themed(self, mode):
        b = self.browser()
        b.theme_mode = mode
        b.theme = ui_theme.theme_for_mode(mode)
        b._layout()
        b._header_items = []
        return b

    def test_the_badge_is_drawn_inside_the_settings_button_in_flat_and_soft(self):
        self.put("status.json", _status())
        self.refresh()
        for mode in (ui_theme.THEME_MODE_STANDARD, ui_theme.THEME_MODE_SOFT):
            b = self.themed(mode)
            found = self.circles(b)
            self.assertEqual(len(found), 1, mode)
            call = found[0]
            self.assertEqual(call.args[1], b.theme.accent)
            x, y = call.args[2]
            rect = b.system_settings_btn
            self.assertGreaterEqual(x - 4, rect.x)
            self.assertLessEqual(x + 4, rect.right)
            self.assertGreaterEqual(y - 4, rect.y)
            self.assertGreater(x, rect.centerx)
            self.assertLess(y, rect.centery)

    def test_no_circle_without_an_update(self):
        self.put("status.json", _status("current"))
        self.refresh()
        for mode in (ui_theme.THEME_MODE_STANDARD, ui_theme.THEME_MODE_SOFT):
            self.assertEqual(self.circles(self.themed(mode)), [], mode)

    def test_no_circle_during_an_install(self):
        self.put("status.json", _status())
        self.put("update-progress.json", {"schema": 1, "state": "downloading", "source": "online",
                                          "chunk": 1, "of": 2}, where=self.run)
        self.refresh()
        for mode in (ui_theme.THEME_MODE_STANDARD, ui_theme.THEME_MODE_SOFT):
            self.assertEqual(self.circles(self.themed(mode)), [], mode)

    def test_the_frame_loop_polls_the_reader(self):
        b = self.browser()
        with mock.patch.object(self.reader, "poll") as poll:
            b._poll_update_status()
        poll.assert_called_once()


def answer_check(case, outcome="ok", status=None):
    """Reply to the last check request, as the checker does: status first, record last."""
    import os
    case._ans = getattr(case, "_ans", 0) + 100
    sent = json.loads((case.run / "update-check-request.json").read_text())["request_id"]
    if status is not None:
        case.put("status.json", status)
        os.utime(case.state / "status.json", ns=(10**18 + 20 + case._ans,) * 2)
    path = case.put("update-check.json", {"schema": 1, "request_id": sent,
                                          "attempt_at": "x", "outcome": outcome}, where=case.run)
    os.utime(path, ns=(10**18 + 21 + case._ans,) * 2)


class OneUpdateButton(_Files):
    """Mitch, 2026-12-16: one button; check, then install; install re-checks first."""

    def setUp(self):
        super().setUp()
        self.put("status.json", _status())
        self.b = self.browser()
        self.open_software(self.b)

    def tap(self):
        with mock.patch("subprocess.run", return_value=mock.Mock(returncode=0, stderr="")) as run:
            hit = self.hit_center(self.b, self.b.software_check_rect)
            self.b._execute_settings_hit(hit, (0, 0))
        return hit, run

    def settle(self):
        self.now[0] += 2.5
        self.b._poll_update_status()
        self.now[0] += 2.5
        self.b._poll_update_status()

    def test_no_update_the_button_checks(self):
        self.put("status.json", _status("current"))
        self.open_software(self.b)
        self.assertEqual(self.b._software_lines["software_check_rect"][0], "Check for updates")
        hit, run = self.tap()
        self.assertEqual(hit, "software_check")
        self.assertEqual(run.call_args.args[0], CHECK_CMD)
        self.assertTrue(self.reader.checking)

    def test_update_found_the_same_button_reads_install_update_with_the_version(self):
        label, lines = self.b._software_lines["software_check_rect"]
        self.assertEqual(label, "Install update")
        text = " ".join(lines)
        self.assertIn("Version 2026.12.20", text)
        self.assertIn("Wi-Fi", text)
        self.assertEqual(self.b.software_cancel_rect.h, 0)

    def test_tap_asks_the_network_and_does_not_open_the_warning_yet(self):
        hit, run = self.tap()
        self.assertEqual(hit, "software_install")
        self.assertEqual(run.call_args.args[0], CHECK_CMD)
        self.assertEqual(self.b.screen_state, Screen.SETTINGS)
        self.assertTrue(self.reader.checking)

    def test_same_build_after_the_check_opens_the_warning(self):
        self.tap()
        answer_check(self, "ok")
        self.settle()
        self.assertEqual(self.b.screen_state, Screen.CALIBRATE_CONFIRM)
        self.assertEqual(self.b._pending_confirm_kind, "update_install")
        self.assertEqual(self.b._pending_update["build"], NEW_BUILD)

    def test_leaving_the_screen_during_the_check_opens_no_warning_later(self):
        self.tap()
        self.b.screen_state = Screen.BROWSER
        answer_check(self, "ok")
        self.settle()
        self.assertEqual(self.b.screen_state, Screen.BROWSER)
        self.assertNotEqual(getattr(self.b, "_pending_confirm_kind", None), "update_install")

    def test_newer_build_after_the_check_shows_it_and_does_not_open_the_warning(self):
        self.tap()
        newer = _status(build=NEW_BUILD + 1000)
        newer["available"]["version"] = "2026.12.21"
        answer_check(self, "ok", status=newer)
        self.settle()
        self.assertEqual(self.b.screen_state, Screen.SETTINGS)
        label, lines = self.b._software_lines["software_check_rect"]
        self.assertEqual(label, "Install update")
        text = " ".join(lines)
        self.assertIn("Version 2026.12.21", text)
        self.assertIn("Newer than 2026.12.20, found just now", text)
        # Tapping again goes through the check, then the warning for the new build.
        self.tap()
        answer_check(self, "ok")
        self.settle()
        self.assertEqual(self.b.screen_state, Screen.CALIBRATE_CONFIRM)
        self.assertEqual(self.b._pending_update["build"], NEW_BUILD + 1000)

    def test_a_failed_check_still_opens_the_warning_for_the_build_found(self):
        self.tap()
        answer_check(self, "offline")
        self.settle()
        self.assertEqual(self.b.screen_state, Screen.CALIBRATE_CONFIRM)
        self.assertEqual(self.b._pending_update["build"], NEW_BUILD)

    def test_a_check_that_never_answers_gives_up_and_opens_the_warning(self):
        self.tap()
        self.now[0] += 120
        self.b._poll_update_status()
        self.assertEqual(self.b.screen_state, Screen.CALIBRATE_CONFIRM)


class InstallWarning(_Files):
    """Mitch, 2026-12-15: a proper warning before anyone downloads and installs."""

    def setUp(self):
        super().setUp()
        self.put("status.json", _status())
        self.b = self.browser()
        self.open_software(self.b)

    def tap_install(self):
        """Tap Install update, let the fresh check answer with the same build."""
        with mock.patch("subprocess.run", return_value=mock.Mock(returncode=0, stderr="")) as run:
            self.b._execute_settings_hit("software_install", (0, 0))
            answer_check(self, "ok")
            self.now[0] += 2.5
            self.b._poll_update_status()
        run.assert_called_once_with(CHECK_CMD, capture_output=True, text=True, timeout=mock.ANY)
        run.reset_mock()
        return run

    def test_tapping_install_opens_the_confirmation_and_starts_nothing(self):
        run = self.tap_install()
        self.assertEqual(self.b.screen_state, Screen.CALIBRATE_CONFIRM)
        self.assertEqual(self.b._pending_confirm_kind, "update_install")
        run.assert_not_called()
        self.assertFalse((self.run / "update-request.json").exists())

    def test_the_confirmation_states_the_time_and_the_restart(self):
        self.tap_install()
        text = " ".join(self.drawn_text(self.b, self.b._draw_calibrate_confirm))
        self.assertRegex(text, r"up to \d+ minutes")
        self.assertIn("up to 25 minutes", text)
        self.assertIn("restarts by itself", text)
        self.assertIn("Install 2026.12.20?", text)
        self.assertIn("can't be used for playing", text)
        self.assertIn("Your patches and settings are kept.", text)
        self.assertIn("Install now", text)
        self.assertIn("Cancel", text)
        self.assertNotIn("not signed", text)

    def test_cancel_leaves_everything_untouched(self):
        self.tap_install()
        self.b._draw_calibrate_confirm()
        with mock.patch("subprocess.run") as run:
            self.tap_confirm(self.b, "no")
        run.assert_not_called()
        self.assertFalse((self.run / "update-request.json").exists())
        self.assertEqual(self.b.screen_state, Screen.SETTINGS)

    def test_install_now_writes_request_v2_then_starts_the_unit_once(self):
        self.tap_install()
        self.b._draw_calibrate_confirm()
        with mock.patch("subprocess.run", return_value=mock.Mock(returncode=0, stderr="")) as run:
            self.tap_confirm(self.b, "yes")
        run.assert_called_once()
        self.assertEqual(run.call_args.args[0], INSTALL_CMD)
        request = json.loads((self.run / "update-request.json").read_text())
        self.assertEqual(request, {"action": "start", "source": "https://example.invalid/mpe-2026.12.20.mpeu",
                                   "build": NEW_BUILD, "manifest_sha256": SHA})
        self.assertEqual(self.b.screen_state, Screen.SETTINGS)

    def test_the_request_is_written_before_the_unit_starts(self):
        self.tap_install()
        self.b._draw_calibrate_confirm()
        seen = []

        def fake_run(cmd, **kw):
            seen.append((self.run / "update-request.json").exists())
            return mock.Mock(returncode=0, stderr="")

        with mock.patch("subprocess.run", side_effect=fake_run):
            self.tap_confirm(self.b, "yes")
        self.assertEqual(seen, [True])

    def test_a_failed_start_removes_the_request_and_says_so(self):
        self.tap_install()
        self.b._draw_calibrate_confirm()
        with mock.patch("subprocess.run", return_value=mock.Mock(returncode=1, stderr="no sudo")):
            self.tap_confirm(self.b, "yes")
        self.assertFalse((self.run / "update-request.json").exists())
        self.assertIn("Could not start", self.b.toast_message)

    def test_the_usb_and_unsigned_wording(self):
        title, body = us.confirmation_text("2026.12.20", 1_253_000_000, "usb", unsigned=True)
        joined = " ".join(body)
        self.assertEqual(title, "Install 2026.12.20")
        self.assertIn("Installing from the USB stick takes up to 10 minutes", joined)
        self.assertIn("restarts by itself", joined)
        self.assertIn("This update is not signed by a key this unit trusts.", joined)
        online = " ".join(us.confirmation_text("1", 1_253_000_000, "online")[1])
        self.assertIn("Downloading and installing takes up to 25 minutes", online)
        self.assertNotIn("not signed", online)

    def test_the_body_is_three_paragraphs(self):
        self.assertEqual(len(us.confirmation_text("1", 5, "online")[1]), 3)
        self.assertEqual(len(us.confirmation_text("1", 5, "usb", unsigned=True)[1]), 4)

    def test_the_paragraphs_are_separated_and_fit_in_both_themes(self):
        for mode in (ui_theme.THEME_MODE_STANDARD, ui_theme.THEME_MODE_SOFT):
            b = self.browser()
            b.theme_mode = mode
            b.theme = ui_theme.theme_for_mode(mode)
            self.open_software(b)
            self.tap_install_on(b)
            captured = []
            import patch_browser.touch_browser_draw as draw
            real = draw.blit_text_block
            with mock.patch.object(draw, "blit_text_block",
                                   side_effect=lambda s, f, lines, *a, **k: (captured.append(list(lines)), real(s, f, lines, *a, **k))[1]):
                b._draw_calibrate_confirm()
            lines = captured[0]
            self.assertEqual(lines.count(""), 2, mode)
            groups = " ".join(lines).split("  ")
            self.assertEqual(len([g for g in groups if g.strip()]), 3, mode)
            self.assertLessEqual(b._calibrate_confirm_yes.bottom, b.height, mode)
            self.assertGreaterEqual(b._calibrate_confirm_yes.y, 0, mode)

    def tap_install_on(self, b):
        with mock.patch("subprocess.run"):
            b._execute_settings_hit("software_install", (0, 0))

    def test_no_em_dashes_in_the_copy(self):
        for source in ("online", "usb"):
            for part in us.confirmation_text("1", 5, source, unsigned=True)[1]:
                self.assertNotIn("—", part)


SET_BASE = ["sudo", "-n", "python3", "-I", str(REPO_ROOT / "scripts" / "update" / "mpe_check.py"), "set"]


class Toggles(_Files):
    """Task 4.6: Beta updates and Allow unsigned updates, in the Software view."""

    def setUp(self):
        super().setUp()
        self.b = self.browser()
        self.open_software(self.b)

    def tap(self, hit):
        with mock.patch("subprocess.run", return_value=mock.Mock(returncode=0, stderr="")) as run:
            self.b._execute_settings_hit(hit, (0, 0))
        return run

    def test_both_toggles_are_hit_testable(self):
        self.assertEqual(self.hit_center(self.b, self.b.software_beta_rect), "software_beta")
        self.assertEqual(self.hit_center(self.b, self.b.software_unsigned_rect), "software_unsigned")

    def test_the_labels_are_drawn(self):
        text = " ".join(self.drawn_text(self.b, self.b._draw_settings_panel))
        self.assertIn("Beta updates", text)
        self.assertIn("Allow unsigned updates", text)

    def test_the_advanced_header_is_drawn_above_them(self):
        """The layout leaves room for an Advanced header; the draw must fill it,
        or a blank gap sits above Beta updates."""
        drawn = []
        real = self.b._draw_settings_section_header
        with mock.patch.object(self.b, "_draw_settings_section_header",
                               side_effect=lambda r, label, **k: (drawn.append((r, label)), real(r, label, **k))):
            self.b._draw_settings_panel()
        self.assertEqual([label for _r, label in drawn], ["Advanced"])
        header = drawn[0][0]
        beta = self.b._panel_local_to_screen(self.b.software_beta_rect, scrolled=True)
        self.assertLessEqual(header.bottom, beta.y)

    def test_state_is_read_from_settings_json(self):
        self.assertEqual((self.reader.view.beta, self.reader.view.allow_unsigned), (False, False))
        self.put("settings.json", {"schema": 1, "beta": True, "allow_unsigned": True})
        self.refresh(software_open=True)
        self.assertEqual((self.reader.view.beta, self.reader.view.allow_unsigned), (True, True))

    def test_beta_runs_set_once_per_tap(self):
        run = self.tap("software_beta")
        # The set, then the check the toggle asks for (see BetaStartsACheck).
        self.assertEqual(run.call_args_list[0].args[0], SET_BASE + ["beta", "on"])
        self.assertEqual(sum(1 for c in run.call_args_list if "set" in c.args[0]), 1)
        self.assertEqual(self.b.screen_state, Screen.SETTINGS)

    def test_beta_off_when_it_is_on(self):
        self.put("settings.json", {"schema": 1, "beta": True, "allow_unsigned": False})
        self.refresh(software_open=True)
        run = self.tap("software_beta")
        self.assertEqual(run.call_args_list[0].args[0], SET_BASE + ["beta", "off"])

    def test_unsigned_on_asks_first_and_runs_nothing(self):
        run = self.tap("software_unsigned")
        run.assert_not_called()
        self.assertEqual(self.b.screen_state, Screen.CALIBRATE_CONFIRM)
        text = " ".join(self.drawn_text(self.b, self.b._draw_calibrate_confirm))
        self.assertIn("could break it or contain anything", text)
        self.assertIn("Only turn this on to install your own builds.", text)

    def test_cancelling_the_unsigned_confirmation_runs_nothing(self):
        self.tap("software_unsigned")
        self.b._draw_calibrate_confirm()
        with mock.patch("subprocess.run") as run:
            self.tap_confirm(self.b, "no")
        run.assert_not_called()
        self.assertEqual(self.b.screen_state, Screen.SETTINGS)

    def test_confirming_runs_set_allow_unsigned_on_once(self):
        self.tap("software_unsigned")
        self.b._draw_calibrate_confirm()
        with mock.patch("subprocess.run", return_value=mock.Mock(returncode=0, stderr="")) as run:
            self.tap_confirm(self.b, "yes")
        run.assert_called_once()
        self.assertEqual(run.call_args.args[0], SET_BASE + ["allow-unsigned", "on"])
        self.assertEqual(self.b.screen_state, Screen.SETTINGS)

    def test_turning_unsigned_off_needs_no_confirmation(self):
        self.put("settings.json", {"schema": 1, "beta": False, "allow_unsigned": True})
        self.refresh(software_open=True)
        run = self.tap("software_unsigned")
        run.assert_called_once()
        self.assertEqual(run.call_args.args[0], SET_BASE + ["allow-unsigned", "off"])
        self.assertEqual(self.b.screen_state, Screen.SETTINGS)

    def test_a_failed_set_says_so(self):
        with mock.patch("subprocess.run", return_value=mock.Mock(returncode=1, stderr="root only\n")):
            self.b._execute_settings_hit("software_beta", (0, 0))
        self.assertIn("Could not", self.b.toast_message)

    def test_the_toggles_are_hidden_on_a_non_image_unit(self):
        self.cmdline.write_text("console=tty1 quiet")
        b = self.browser()
        self.open_software(b)
        self.assertEqual(b.software_beta_rect.h, 0)
        self.assertEqual(b.software_unsigned_rect.h, 0)


USB_SCRIPT = REPO_ROOT / "scripts" / "update" / "mpe_usb_offer.py"
USB_PATH = "/run/mpe/usb/sda1/MPE-Update/mpe-2026.12.21.mpeu"
KEY_PATH = "/run/mpe/usb/sda1/MPE-Update/keys/mine.gpg"
FPR = "40D2B7F1A9C3E58B6D14F0A2C79E3B58A1D6F4C0"
FPR_GROUPS = "40D2 B7F1 A9C3 E58B 6D14 F0A2 C79E 3B58 A1D6 F4C0"


def _offer(signature="release-key", build=NEW_BUILD + 1, version="2026.12.21"):
    return {"device": "sda1", "path": USB_PATH, "version": version, "build": build,
            "summary": "Own build for the demo unit.", "signature": signature,
            "payload_bytes": 1_253_000_000, "manifest_sha256": SHA}


class UsbOffer(_Files):
    """Task 4.5: the USB offer and the own-key rows of the Software view."""

    def usb(self, offers=(), keys=()):
        self.put("usb-update.json", {"schema": 1, "updated": 1, "offers": list(offers),
                                     "keys": list(keys)}, where=self.run)

    def key(self):
        return {"device": "sda1", "path": KEY_PATH, "fingerprint": FPR, "uid": "Own Builds"}

    def view(self, **kw):
        self.usb(**kw)
        b = self.browser()
        self.open_software(b)
        return b

    def tap(self, b, hit):
        with mock.patch("subprocess.run") as run:
            b._execute_settings_hit(hit, (0, 0))
        return run

    def test_no_rows_without_an_offer_or_key(self):
        b = self.view()
        self.assertEqual((b.software_usb_rect.h, b.software_key_rect.h), (0, 0))

    def test_the_offer_row_names_the_version_and_is_hit_testable(self):
        b = self.view(offers=[_offer()])
        self.assertGreater(b.software_usb_rect.h, 0)
        self.assertEqual(self.hit_center(b, b.software_usb_rect), "software_usb_install")
        # The label wraps inside the card, so it is drawn in pieces.
        texts = self.drawn_text(b, b._draw_settings)
        self.assertIn("Install update from USB (2026.12.21)", " ".join(texts))
        self.assertNotIn("Unsigned", texts)

    def test_the_newest_offer_is_the_one_shown(self):
        b = self.view(offers=[_offer(build=NEW_BUILD + 1), _offer(build=NEW_BUILD + 5, version="2026.12.25")])
        self.assertIn("Install update from USB (2026.12.25)", " ".join(self.drawn_text(b, b._draw_settings)))

    def test_an_unchecked_offer_says_unsigned(self):
        self.put("settings.json", {"schema": 1, "beta": False, "allow_unsigned": True})
        b = self.view(offers=[_offer("unchecked")])
        self.assertIn("Unsigned", self.drawn_text(b, b._draw_settings))

    def test_an_unchecked_offer_is_hidden_when_unsigned_is_off(self):
        b = self.view(offers=[_offer("unchecked")])
        self.assertEqual(b.software_usb_rect.h, 0)
        self.assertFalse(self.reader.view.badge)

    def test_an_offer_that_is_not_newer_is_not_shown(self):
        b = self.view(offers=[_offer(build=INSTALLED_BUILD)])
        self.assertEqual(b.software_usb_rect.h, 0)

    def test_rows_are_hidden_on_a_non_image_unit_and_during_an_install(self):
        self.cmdline.write_text("quiet")
        b = self.view(offers=[_offer()], keys=[self.key()])
        self.assertEqual((b.software_usb_rect.h, b.software_key_rect.h), (0, 0))
        self.cmdline.write_text("console=tty1 mpe.slot=a quiet")
        self.put("update-progress.json", {"schema": 1, "state": "reading", "source": "usb",
                                          "chunk": 1, "of": 36, "restart_at": None, "error": None},
                 where=self.run)
        self.refresh(software_open=True)
        b._layout_settings_content()
        self.assertEqual((b.software_usb_rect.h, b.software_key_rect.h), (0, 0))

    def test_tapping_the_offer_opens_the_usb_confirmation_and_starts_nothing(self):
        b = self.view(offers=[_offer()])
        run = self.tap(b, "software_usb_install")
        run.assert_not_called()
        self.assertEqual(b.screen_state, Screen.CALIBRATE_CONFIRM)
        self.assertEqual(b._pending_confirm_kind, "update_install_usb")
        self.assertFalse((self.run / "update-request.json").exists())
        text = " ".join(self.drawn_text(b, b._draw_calibrate_confirm))
        self.assertIn("Install 2026.12.21?", text)
        self.assertIn("Installing from the USB stick takes up to 10 minutes", text)
        self.assertIn("restarts by itself", text)
        self.assertIn("Install now", text)
        self.assertNotIn("not signed", text)

    def test_install_now_writes_request_v2_with_the_stick_path_and_starts_once(self):
        b = self.view(offers=[_offer()])
        self.tap(b, "software_usb_install")
        b._draw_calibrate_confirm()
        with mock.patch("subprocess.run", return_value=mock.Mock(returncode=0, stderr="")) as run:
            self.tap_confirm(b, "yes")
        run.assert_called_once()
        self.assertEqual(run.call_args.args[0], INSTALL_CMD)
        self.assertEqual(json.loads((self.run / "update-request.json").read_text()),
                         {"action": "start", "source": USB_PATH, "build": NEW_BUILD + 1,
                          "manifest_sha256": SHA})

    def test_cancel_leaves_everything_untouched(self):
        b = self.view(offers=[_offer()])
        self.tap(b, "software_usb_install")
        b._draw_calibrate_confirm()
        with mock.patch("subprocess.run") as run:
            self.tap_confirm(b, "no")
        run.assert_not_called()
        self.assertFalse((self.run / "update-request.json").exists())

    def test_an_unchecked_offer_confirms_with_the_unsigned_wording(self):
        self.put("settings.json", {"schema": 1, "beta": False, "allow_unsigned": True})
        b = self.view(offers=[_offer("unchecked")])
        self.tap(b, "software_usb_install")
        self.assertEqual(b._pending_confirm_kind, "update_install_unsigned")
        text = " ".join(self.drawn_text(b, b._draw_calibrate_confirm))
        self.assertIn("This update is not signed by a key this unit trusts.", text)
        self.assertIn("Installing from the USB stick", text)

    def test_the_key_row_shows_the_fingerprint_in_groups_of_four(self):
        b = self.view(keys=[self.key()])
        self.assertGreater(b.software_key_rect.h, 0)
        self.assertEqual(self.hit_center(b, b.software_key_rect), "software_usb_key")
        text = " ".join(self.drawn_text(b, b._draw_settings))
        self.assertIn("Trust key from USB", text)
        self.assertEqual(us.fingerprint_groups(FPR), FPR_GROUPS)
        self.assertEqual(us.fingerprint_groups(FPR.lower()), FPR_GROUPS)
        for group in FPR_GROUPS.split():
            self.assertIn(group, text)

    def test_a_key_that_is_not_a_fingerprint_is_not_offered(self):
        bad = {**self.key(), "fingerprint": "zz" * 20}
        b = self.view(keys=[bad])
        self.assertEqual(b.software_key_rect.h, 0)

    def test_an_already_trusted_key_is_not_offered_again(self):
        (self.state / "trusted-keys").mkdir()
        (self.state / "trusted-keys" / f"{FPR}.gpg").write_bytes(b"x")
        b = self.view(keys=[self.key()])
        self.assertEqual(b.software_key_rect.h, 0)

    def test_tapping_the_key_shows_the_fingerprint_and_runs_nothing(self):
        b = self.view(keys=[self.key()])
        run = self.tap(b, "software_usb_key")
        run.assert_not_called()
        self.assertEqual(b.screen_state, Screen.CALIBRATE_CONFIRM)
        self.assertEqual(b._pending_confirm_kind, "trust_key")
        text = " ".join(self.drawn_text(b, b._draw_calibrate_confirm))
        self.assertIn("Trust this key?", text)
        for group in FPR_GROUPS.split():
            self.assertIn(group, text)
        self.assertIn("Trust", text)
        self.assertIn("Cancel", text)

    def test_cancelling_the_key_confirmation_runs_nothing(self):
        b = self.view(keys=[self.key()])
        self.tap(b, "software_usb_key")
        b._draw_calibrate_confirm()
        with mock.patch("subprocess.run") as run:
            self.tap_confirm(b, "no")
        run.assert_not_called()
        self.assertEqual(b.screen_state, Screen.SETTINGS)

    def test_confirming_runs_trust_key_once_and_the_row_goes(self):
        b = self.view(keys=[self.key()])
        self.tap(b, "software_usb_key")
        b._draw_calibrate_confirm()

        def trusted(cmd, **kw):
            (self.state / "trusted-keys").mkdir(exist_ok=True)
            (self.state / "trusted-keys" / f"{FPR}.gpg").write_bytes(b"x")
            return mock.Mock(returncode=0, stderr="")

        with mock.patch("subprocess.run", side_effect=trusted) as run:
            self.tap_confirm(b, "yes")
        run.assert_called_once()
        self.assertEqual(run.call_args.args[0],
                         ["sudo", "-n", "python3", "-I", str(USB_SCRIPT), "trust-key", KEY_PATH])
        self.assertEqual(b.screen_state, Screen.SETTINGS)
        self.refresh(software_open=True)
        b._layout_settings_content()
        self.assertEqual(b.software_key_rect.h, 0)

    def test_a_failed_trust_says_so(self):
        b = self.view(keys=[self.key()])
        self.tap(b, "software_usb_key")
        b._draw_calibrate_confirm()
        with mock.patch("subprocess.run", return_value=mock.Mock(returncode=1, stderr="refused")):
            self.tap_confirm(b, "yes")
        self.assertIn("Could not trust the key", b.toast_message)

    def test_both_themes_draw_the_rows_and_confirmations(self):
        for mode in (ui_theme.THEME_MODE_STANDARD, ui_theme.THEME_MODE_SOFT):
            b = self.view(offers=[_offer()], keys=[self.key()])
            b.theme_mode = mode
            b.theme = ui_theme.theme_for_mode(mode)
            b._layout_settings_content()
            b._draw_settings()
            for hit in ("software_usb_install", "software_usb_key"):
                self.tap(b, hit)
                b._draw_calibrate_confirm()
                b.screen_state = Screen.SETTINGS

    def test_no_em_dashes_in_the_copy(self):
        title, body = us.trust_key_text(FPR)
        self.assertNotIn("\u2014", title + " ".join(body))


class UsbFinishSameButton(UsbOffer):
    """A USB install refused with code 11: the tapped row turns into the finish step."""

    def refused(self, *, stick, source="usb"):
        self.put("pending.json", {"build": NEW_BUILD + 1, "to_slot": "b"})
        self.put("update-progress.json", {"schema": 1, "state": "failed", "source": source,
                                          "error": {"code": 11, "message": "x"}}, where=self.run)
        self.usb(offers=[_offer()] if stick else [])
        b = self.browser()
        self.open_software(b)
        return b

    def test_stick_attached_the_usb_row_asks_to_remove_it_and_installs_nothing(self):
        b = self.refused(stick=True)
        texts = self.drawn_text(b, b._draw_settings)
        self.assertIn("Remove the USB stick to finish", texts)
        self.assertNotIn("Last update", texts)
        self.assertEqual(b.software_outcome_rect.h, 0)
        hit = self.hit_center(b, b.software_usb_rect)
        with mock.patch("subprocess.run") as run:
            b._execute_settings_hit(hit, (0, 0))
        run.assert_not_called()
        self.assertNotEqual(b.screen_state, Screen.CALIBRATE_CONFIRM)
        self.assertFalse((self.run / "update-request.json").exists())

    def test_stick_removed_the_same_row_reads_finish_and_writes_the_finish_request(self):
        b = self.refused(stick=False)
        self.assertGreater(b.software_usb_rect.h, 0)
        texts = self.drawn_text(b, b._draw_settings)
        self.assertIn("Finish update", texts)
        self.assertNotIn("Last update", texts)
        self.assertEqual(b.software_outcome_rect.h, 0)
        hit = self.hit_center(b, b.software_usb_rect)
        with mock.patch("subprocess.run", return_value=mock.Mock(returncode=0, stderr="")) as run:
            b._execute_settings_hit(hit, (0, 0))
        self.assertEqual(json.loads((self.run / "update-request.json").read_text()), {"action": "finish"})
        self.assertEqual(run.call_args.args[0], INSTALL_CMD)

    def test_pulling_the_stick_flips_the_row_in_place(self):
        b = self.refused(stick=True)
        y = b.software_usb_rect.y
        self.usb(offers=[])
        self.refresh(software_open=True)
        b._layout_settings_content()
        self.assertEqual(b.software_usb_rect.y, y)
        self.assertIn("Finish update", self.drawn_text(b, b._draw_settings))

    def test_an_online_code_11_lands_on_the_main_update_button(self):
        b = self.refused(stick=True, source="online")
        self.assertIn("Remove the USB stick to finish", " ".join(self.drawn_text(b, b._draw_settings)))
        self.assertEqual(b.software_outcome_rect.h, 0)
        self.assertEqual(self.hit_center(b, b.software_check_rect), "software_finish_wait")

    def test_other_failures_keep_the_last_update_row(self):
        self.put("update-progress.json", {"schema": 1, "state": "failed", "source": "usb",
                                          "error": {"code": 9, "message": "x"}}, where=self.run)
        self.usb(offers=[_offer()])
        b = self.browser()
        self.open_software(b)
        texts = self.drawn_text(b, b._draw_settings)
        self.assertIn("Last update", texts)
        self.assertIn("Install update from USB (2026.12.21)", " ".join(texts))


class CheckFailureMessage(_Files):
    """Owner decision 2026-12-15: a manual check that fails says so; background ones stay silent."""

    def tap_and_reply(self, outcome, request_id=None):
        b = self.browser()
        self.open_software(b)
        with mock.patch("subprocess.run", return_value=mock.Mock(returncode=0, stderr="")):
            b._execute_settings_hit("software_check", (0, 0))
        sent = json.loads((self.run / "update-check-request.json").read_text())["request_id"]
        self.put("update-check.json", {"schema": 1, "request_id": sent if request_id is None else request_id,
                                       "attempt_at": "x", "outcome": outcome}, where=self.run)
        self.refresh(software_open=True)
        b._layout_settings_content()
        return b

    def shown(self, b):
        return " ".join(self.drawn_text(b, b._draw_settings_panel))

    def test_offline_reads_no_connection(self):
        b = self.tap_and_reply("offline")
        self.assertIn("No connection", self.shown(b))

    def test_error_reads_couldnt_check(self):
        b = self.tap_and_reply("error")
        self.assertIn("Couldn't check for updates", self.shown(b))

    def test_ok_shows_neither(self):
        b = self.tap_and_reply("ok")
        text = self.shown(b)
        self.assertNotIn("No connection", text)
        self.assertNotIn("Couldn't check", text)

    def test_a_background_attempt_stays_silent(self):
        b = self.browser()
        self.open_software(b)
        self.put("update-check.json", {"schema": 1, "request_id": None, "attempt_at": "x", "outcome": "offline"},
                 where=self.run)
        self.refresh(software_open=True)
        b._layout_settings_content()
        self.assertNotIn("No connection", self.shown(b))

    def test_an_attempt_for_another_request_stays_silent(self):
        b = self.tap_and_reply("offline", request_id="not-mine")
        self.assertNotIn("No connection", self.shown(b))

    def test_a_new_tap_clears_it_until_the_answer_arrives(self):
        b = self.tap_and_reply("offline")
        self.now[0] += 20
        self.refresh(software_open=True)
        with mock.patch("subprocess.run", return_value=mock.Mock(returncode=0, stderr="")), \
                mock.patch("time.time", return_value=time.time() + 20):
            b._execute_settings_hit("software_check", (0, 0))
        self.assertIsNone(self.reader.check_message())


class UpdatesDoc(unittest.TestCase):
    def test_the_doc_exists_and_names_the_key_paths(self):
        doc = REPO_ROOT / "docs" / "UPDATES.md"
        self.assertTrue(doc.is_file())
        text = doc.read_text(encoding="utf-8")
        self.assertIn("MPE-Update/keys", text)
        self.assertIn("trusted-keys", text)
        self.assertIn("gpg --export KEYID > MPE-Update/keys/mine.gpg", text)
        self.assertIn("SOURCES.md", text)
        self.assertIn("GPLv3", text)
        self.assertNotIn("—", text)

class LiveRefresh(_Files):
    """Bugs seen on the device: rows were laid out with their text on taps only."""

    def tap_check(self, b):
        with mock.patch("subprocess.run", return_value=mock.Mock(returncode=0, stderr="")) as run:
            b._execute_settings_hit("software_check", (0, 0))
        return run

    def check_text(self, b):
        return " ".join(b._software_lines["software_check_rect"][1])

    def answer_check(self, request_id, outcome="ok"):
        path = self.put("update-check.json", {"schema": 1, "request_id": request_id,
                                              "attempt_at": "x", "outcome": outcome}, where=self.run)
        import os
        os.utime(path, ns=(10**18 + 5,) * 2)

    def frame(self, b):
        self.now[0] += 2.5
        return b._poll_update_status()

    def test_a_finished_check_replaces_checking_on_screen(self):
        self.put("status.json", _status("current"))
        b = self.browser()
        self.open_software(b)
        self.tap_check(b)
        self.assertIn("Checking", self.check_text(b))
        request_id = json.loads((self.run / "update-check-request.json").read_text())["request_id"]
        self.answer_check(request_id)
        self.frame(b)
        self.assertNotIn("Checking", self.check_text(b))
        self.assertIn("Up to date", self.check_text(b))

    def test_a_failed_check_shows_its_message_without_a_tap(self):
        b = self.browser()
        self.open_software(b)
        self.tap_check(b)
        request_id = json.loads((self.run / "update-check-request.json").read_text())["request_id"]
        self.answer_check(request_id, "offline")
        self.frame(b)
        self.assertIn("No connection", self.check_text(b))

    def test_the_30_second_cap_clears_checking_on_screen(self):
        b = self.browser()
        self.open_software(b)
        self.tap_check(b)
        self.assertIn("Checking", self.check_text(b))
        self.now[0] += 31
        self.assertTrue(b._poll_update_status())
        self.assertNotIn("Checking", self.check_text(b))

    def test_download_progress_text_follows_the_file(self):
        self.put("status.json", _status())
        self.put("update-progress.json", {"schema": 1, "state": "downloading", "source": "online",
                                          "chunk": 1, "of": 4}, where=self.run)
        b = self.browser()
        self.open_software(b)
        self.assertEqual(b._software_lines["software_check_rect"][1][-1:], ["Downloading 1 of 4"])
        path = self.put("update-progress.json", {"schema": 1, "state": "downloading", "source": "online",
                                                 "chunk": 3, "of": 4, "pad": "x"}, where=self.run)
        import os
        os.utime(path, ns=(10**18 + 7,) * 2)
        self.frame(b)
        self.assertEqual(b._software_lines["software_check_rect"][1][-1:], ["Downloading 3 of 4"])

    def test_the_restart_countdown_ticks_and_cancel_appears_with_no_tap(self):
        self.put("status.json", _status())
        self.put("update-progress.json", {"schema": 1, "state": "downloading", "source": "online",
                                          "chunk": 1, "of": 2}, where=self.run)
        b = self.browser()
        self.open_software(b)
        self.assertEqual(b.software_cancel_rect.h, 0)
        path = self.put("update-progress.json", {"schema": 1, "state": "restarting", "source": "online",
                                                 "restart_at": 1_000_010.0}, where=self.run)
        import os
        os.utime(path, ns=(10**18 + 8,) * 2)
        with mock.patch("patch_browser.update_status.time.time", return_value=1_000_001.0):
            self.frame(b)
        self.assertGreater(b.software_cancel_rect.h, 0)
        self.assertEqual(b._software_lines["software_check_rect"][1][-1:], ["Restarting in 9 s"])
        with mock.patch("patch_browser.update_status.time.time", return_value=1_000_002.0):
            self.assertTrue(b._poll_update_status())
        self.assertEqual(b._software_lines["software_check_rect"][1][-1:], ["Restarting in 8 s"])

    def test_an_offer_that_arrives_while_the_view_is_open_gets_its_row(self):
        self.put("status.json", _status("current"))
        b = self.browser()
        self.open_software(b)
        self.assertEqual(b._software_lines["software_check_rect"][0], "Check for updates")
        path = self.put("status.json", _status())
        import os
        os.utime(path, ns=(10**18 + 9,) * 2)
        self.frame(b)
        self.assertEqual(b._software_lines["software_check_rect"][0], "Install update")

    def test_the_root_row_follows_the_file_too(self):
        self.put("status.json", _status("current"))
        b = self.browser()
        self.open_software(b)
        b._settings_view = "root"
        b._layout_settings_content()
        before = b.settings_software_drill_rect.h
        path = self.put("status.json", {**_status(), "pad": "x" * 40})
        import os
        os.utime(path, ns=(10**18 + 9,) * 2)
        with mock.patch.object(type(self.reader.view), "root_subtitle",
                               new_callable=mock.PropertyMock, return_value="Update available: " + "2026.12.20 " * 8):
            self.frame(b)
            self.assertGreater(b.settings_software_drill_rect.h, before)

    def test_a_frame_with_nothing_changed_lays_nothing_out_and_is_not_busy(self):
        self.put("status.json", _status("current"))
        b = self.browser()
        self.open_software(b)
        self.frame(b)
        with mock.patch.object(b, "_layout_settings_content") as layout:
            for _ in range(5):
                self.assertFalse(self.frame(b))
        layout.assert_not_called()

    def test_nothing_is_laid_out_while_settings_is_closed_but_opening_shows_the_change(self):
        self.put("status.json", _status("current"))
        b = self.browser()
        self.open_software(b)
        b._close_settings_panel()
        b._settings_slide = 0.0
        path = self.put("status.json", _status())
        import os
        os.utime(path, ns=(10**18 + 9,) * 2)
        with mock.patch.object(b, "_layout_settings_content") as layout:
            busy = self.frame(b)
        layout.assert_not_called()
        self.assertTrue(busy)  # the badge changed: draw it at the active rate
        self.assertTrue(self.reader.view.badge)
        self.assertEqual(len(Badge.circles(self, b)), 1)

    def test_checking_keeps_frames_busy_and_draws_a_spinner_only_then(self):
        b = self.browser()
        self.open_software(b)
        pg = sys.modules["pygame"]
        pg.draw.circle.reset_mock()
        b._draw_settings_panel()
        idle_dots = pg.draw.circle.call_count
        self.frame(b)
        self.assertFalse(self.frame(b))
        self.tap_check(b)
        self.assertTrue(self.frame(b))
        pg.draw.circle.reset_mock()
        b._draw_settings_panel()
        self.assertGreater(pg.draw.circle.call_count, idle_dots)
        self.now[0] += 31
        b._poll_update_status()
        self.assertFalse(self.frame(b))

    def test_long_subtitles_wrap_inside_the_card(self):
        self.put("status.json", _status("current"))
        b = self.browser()
        self.open_software(b)
        inner_w = b.settings_panel_rect.w - 40
        lines = b._settings_row_lines("chevron", "Software", "Update available: 2026.12.20.1234567", inner_w)[1]
        self.assertGreater(len(lines), 1)
        for line in lines:
            self.assertLessEqual(b.font_sm.size(line)[0], inner_w - 32)
        check_lines = b._software_lines["software_check_rect"][1]
        for line in check_lines:
            self.assertLessEqual(b.font_sm.size(line)[0], inner_w - 32)
        self.tap_check(b)
        self.answer_check(json.loads((self.run / "update-check-request.json").read_text())["request_id"], "error")
        self.frame(b)
        self.assertGreater(len(b._software_lines["software_check_rect"][1]), 0)
        for line in b._software_lines["software_check_rect"][1]:
            self.assertLessEqual(b.font_sm.size(line)[0], inner_w - 32)

    def test_a_tall_subtitle_makes_the_row_taller(self):
        self.put("status.json", _status("current"))
        b = self.browser()
        self.open_software(b)
        one = b._settings_drill_row_height("Software", ["a"], 400)
        three = b._settings_drill_row_height("Software", ["a", "b", "c"], 400)
        self.assertGreater(three, one)
        with mock.patch.object(type(self.reader.view), "root_subtitle",
                               new_callable=mock.PropertyMock, return_value="Update available: " + "2026.12.20 " * 12):
            b._settings_view = "root"
            b._layout_settings_content()
            tall = b.settings_software_drill_rect.h
        b._layout_settings_content()
        self.assertGreater(tall, b.settings_software_drill_rect.h)


class BetaStartsACheck(_Files):
    def setUp(self):
        super().setUp()
        self.b = self.browser()
        self.open_software(self.b)

    def tap_beta(self):
        with mock.patch("subprocess.run", return_value=mock.Mock(returncode=0, stderr="")) as run:
            self.b._execute_settings_hit("software_beta", (0, 0))
        return run

    def test_turning_beta_on_asks_for_a_check_and_shows_checking(self):
        run = self.tap_beta()
        self.assertEqual([c.args[0] for c in run.call_args_list], [SET_BASE + ["beta", "on"], CHECK_CMD])
        self.assertTrue((self.run / "update-check-request.json").exists())
        self.assertTrue(self.reader.checking)
        self.assertIn("Checking", " ".join(self.b._software_lines["software_check_rect"][1]))

    def test_a_failed_toggle_asks_for_nothing(self):
        def fake(cmd, **_k):
            return mock.Mock(returncode=1 if "set" in cmd else 0, stderr="no")
        with mock.patch("subprocess.run", side_effect=fake) as run:
            self.b._execute_settings_hit("software_beta", (0, 0))
        self.assertEqual(run.call_count, 1)
        self.assertFalse(self.reader.checking)


class DevMode(_Files):
    """Dev mode: the Software view says so, and nothing installs."""

    def turn_on(self, branch="feat/x", sha="0123456789abcdef"):
        git = self.dev_checkout / ".git"
        (git / "refs" / "heads" / "feat").mkdir(parents=True)
        (git / "HEAD").write_text(f"ref: refs/heads/{branch}\n")
        (git / "refs" / "heads" / branch).write_text(sha + "\n")
        self.dev_flag.write_text("")

    def view(self, offers=()):
        self.turn_on()
        self.put("status.json", _status())
        if offers:
            self.put("usb-update.json", {"schema": 1, "updated": 1, "offers": list(offers), "keys": []},
                     where=self.run)
        b = self.browser()
        self.open_software(b)
        return b

    def test_the_view_reads_the_branch_and_short_commit_from_the_checkout(self):
        self.turn_on()
        self.refresh()
        v = self.reader.view
        self.assertTrue(v.dev_mode)
        self.assertEqual((v.dev_branch, v.dev_commit), ("feat/x", "0123456"))

    def test_the_software_view_shows_a_dev_mode_line(self):
        b = self.view()
        self.assertGreater(b.software_dev_rect.h, 0)
        text = " ".join(self.drawn_text(b, b._draw_settings))
        self.assertIn("Dev mode", text)
        self.assertIn("Branch feat/x", text)
        self.assertIn("Commit 0123456", text)

    def test_no_line_and_no_badge_without_dev_mode(self):
        self.put("status.json", _status())
        b = self.browser()
        self.open_software(b)
        self.assertEqual(b.software_dev_rect.h, 0)

    def test_an_available_release_gives_no_badge_and_no_install_button(self):
        self.turn_on()
        self.put("status.json", _status())
        self.refresh()
        self.assertFalse(self.reader.view.update_ready)
        self.assertFalse(self.reader.view.badge)

    def test_the_install_tap_is_refused_with_the_message(self):
        b = self.view()
        with mock.patch("subprocess.run") as run, mock.patch.object(b, "_toast") as toast:
            b._execute_settings_hit("software_install", (0, 0))
        run.assert_not_called()
        toast.assert_called_once()
        self.assertEqual(toast.call_args.args[0], "Turn off dev mode to install updates")

    def test_the_usb_install_tap_is_refused_with_the_message(self):
        b = self.view(offers=[_offer()])
        with mock.patch("subprocess.run") as run, mock.patch.object(b, "_toast") as toast:
            b._execute_settings_hit("software_usb_install", (0, 0))
        run.assert_not_called()
        self.assertEqual(toast.call_args.args[0], "Turn off dev mode to install updates")
        self.assertNotEqual(b.screen_state, Screen.CALIBRATE_CONFIRM)


if __name__ == "__main__":
    unittest.main()
