"""The Software update card as a state machine (patch_browser/update_card.py).

Three layers: a table of what each phase shows, the transitions between phases
driven through the browser with a fake clock and hand-written update files,
and the sequence that went wrong on hardware (the card read "Check for
updates" while an install ran).
"""

from __future__ import annotations

import json
import os
import unittest
from unittest import mock

from tests.fake_pygame import install_fake_pygame

install_fake_pygame()

from patch_browser import update_status as us  # noqa: E402
from patch_browser.touch_ui_enums import Screen  # noqa: E402
from patch_browser.update_card import (  # noqa: E402
    START_TIMEOUT_S,
    Indicator,
    Phase,
    ReaderFacts,
    UiState,
    card_for,
    update_phase,
)
from tests.test_update_ui import (  # noqa: E402
    INSTALL_CMD,
    INSTALLED_BUILD,
    NEW_BUILD,
    _Files,
    _status,
    answer_check,
)

NOW = 500.0
AVAILABLE = {"version": "2026.12.20", "build": NEW_BUILD, "summary": "Faster patch loading."}


def _view(**kw) -> us.UpdateView:
    base = dict(is_image=True, installed_version="2026.12.15.11", installed_build=INSTALLED_BUILD,
                checked_at="2026-12-15T23:10:04Z", check_result="current")
    base.update(kw)
    return us.UpdateView(**base)


def _facts(**kw) -> ReaderFacts:
    base = dict(check_subtitle="Up to date. Checked today 12:00", progress_line="Preparing")
    base.update(kw)
    return ReaderFacts(**base)


def _progress(state, **kw) -> dict:
    return {"schema": 1, "state": state, "source": "online", "version": "2026.12.20", **kw}


ASKED = dict(install_asked_at=NOW - 1.0, install_version="2026.12.20")

# (name, view, facts, ui, now, phase, label, indicator, action)
TABLE = [
    ("not an image", _view(is_image=False), _facts(), UiState(), NOW,
     Phase.NOT_IMAGE, "", Indicator.NONE, None),
    ("dev mode", _view(dev_mode=True), _facts(), UiState(), NOW,
     Phase.DEV_MODE, "Check for updates", Indicator.NONE, "software_check"),
    ("idle", _view(), _facts(), UiState(), NOW,
     Phase.IDLE, "Check for updates", Indicator.NONE, "software_check"),
    ("checking", _view(), _facts(checking=True), UiState(), NOW,
     Phase.CHECKING, "Check for updates", Indicator.SPINNER, None),
    ("available", _view(available=AVAILABLE), _facts(), UiState(), NOW,
     Phase.AVAILABLE, "Install update", Indicator.NONE, "software_install"),
    ("verifying", _view(available=AVAILABLE), _facts(checking=True), UiState(verifying=True), NOW,
     Phase.VERIFYING, "Install update", Indicator.SPINNER, None),
    ("confirming", _view(available=AVAILABLE), _facts(), UiState(confirming=True), NOW,
     Phase.CONFIRMING, "Install update", Indicator.NONE, None),
    ("starting", _view(available=AVAILABLE), _facts(), UiState(**ASKED), NOW,
     Phase.STARTING, "Installing", Indicator.BAR_INDETERMINATE, None),
    ("installing, chunked", _view(progress=_progress("downloading", chunk=3, of=32)),
     _facts(progress_line="Downloading 3 of 32", progress_fraction=3 / 32), UiState(), NOW,
     Phase.INSTALLING, "Installing", Indicator.BAR, None),
    ("installing, no fraction", _view(progress=_progress("verifying")), _facts(progress_line="Checking"),
     UiState(), NOW, Phase.INSTALLING, "Installing", Indicator.BAR_INDETERMINATE, None),
    ("restarting", _view(progress=_progress("restarting", restart_at=1.0)),
     _facts(progress_line="Restarting in 9 s"), UiState(), NOW,
     Phase.RESTARTING, "Installing", Indicator.BAR_INDETERMINATE, None),
    ("finish pending", _view(finish_pending=True, finish_version="2026.12.20",
                             outcome=("interrupted", "x")), _facts(), UiState(), NOW,
     Phase.FINISH_PENDING, "Finish update", Indicator.NONE, "software_outcome"),
    ("finish pending, stick in", _view(finish_pending=True, usb_present=True, finish_version="2026.12.20",
                                       progress=_progress("failed", error={"code": 11})),
     _facts(), UiState(), NOW,
     Phase.FINISH_PENDING, "Remove the USB stick to finish", Indicator.NONE, "software_finish_wait"),
    ("failed to start", _view(available=AVAILABLE), _facts(), UiState(**ASKED), NOW + START_TIMEOUT_S,
     Phase.FAILED, "Update failed", Indicator.NONE, "software_retry"),
    ("failed install", _view(available=AVAILABLE, progress=_progress("failed", error={"code": 4}),
                             outcome=("failed", "The update's signature is not trusted")),
     _facts(), UiState(**ASKED), NOW,
     Phase.FAILED, "Update failed", Indicator.NONE, "software_retry"),
]


class PhaseTable(unittest.TestCase):
    def test_each_phase_shows_one_label_indicator_and_action(self):
        for name, view, facts, ui, now, phase, label, indicator, action in TABLE:
            with self.subTest(name):
                self.assertIs(update_phase(view, facts, ui, now), phase)
                card = card_for(view, facts, ui, now)
                self.assertEqual((card.phase, card.label, card.indicator, card.action),
                                 (phase, label, indicator, action))

    def test_every_phase_is_in_the_table(self):
        self.assertEqual({row[5] for row in TABLE}, set(Phase))

    def test_the_details(self):
        by_name = {row[0]: row for row in TABLE}

        def detail(name):
            _, view, facts, ui, now, *_ = by_name[name]
            return " | ".join(card_for(view, facts, ui, now).detail)

        self.assertEqual(detail("idle"), "Up to date. Checked today 12:00")
        self.assertEqual(detail("checking"), "Checking…")
        self.assertIn("Version 2026.12.20 is ready", detail("available"))
        self.assertIn("Faster patch loading.", detail("available"))
        self.assertEqual(detail("verifying"), "Checking for a newer version…")
        self.assertEqual(detail("starting"), "Starting…")
        self.assertEqual(detail("installing, chunked"), "Version 2026.12.20 | Downloading 3 of 32")
        self.assertEqual(detail("restarting"), "Version 2026.12.20 | Restarting in 9 s")
        self.assertEqual(detail("finish pending"), "Version 2026.12.20")
        self.assertEqual(detail("failed to start"), "The update did not start")
        self.assertEqual(detail("failed install"), "The update's signature is not trusted")

    def test_the_fraction_rides_on_the_card(self):
        _, view, facts, ui, now, *_ = TABLE[8]
        self.assertAlmostEqual(card_for(view, facts, ui, now).fraction, 3 / 32)

    def test_a_failed_manual_check_and_the_newer_note_show_in_the_detail(self):
        idle = card_for(_view(), _facts(check_message="No connection"), UiState(), NOW)
        self.assertEqual(idle.detail[-1], "No connection")
        ui = UiState(newer_note=(NEW_BUILD, "Newer than 2026.12.19, found just now"))
        ready = card_for(_view(available=AVAILABLE), _facts(), ui, NOW)
        self.assertIn("Newer than 2026.12.19, found just now", ready.detail)
        other = UiState(newer_note=(NEW_BUILD + 1, "Newer than x, found just now"))
        self.assertNotIn("Newer than x, found just now", card_for(_view(available=AVAILABLE), _facts(), other, NOW).detail)

    def test_an_install_never_reads_check_for_updates_and_has_no_action(self):
        """The invariant behind the 2026-12-16 hardware bug."""
        for state in sorted(us.NON_TERMINAL):
            with self.subTest(state):
                view = _view(available=AVAILABLE, progress=_progress(state, chunk=1, of=4, restart_at=1.0))
                card = card_for(view, _facts(), UiState(), NOW)
                self.assertNotEqual(card.label, "Check for updates")
                self.assertIsNone(card.action)
                self.assertTrue(card.indicator.is_bar)
        for ui in (UiState(**ASKED), UiState(**ASKED, confirming=True)):
            with self.subTest(ui):
                card = card_for(_view(available=AVAILABLE), _facts(), ui, NOW)
                self.assertEqual(card.phase, Phase.STARTING)
                self.assertNotEqual(card.label, "Check for updates")
                self.assertIsNone(card.action)

    def test_a_progress_record_wins_over_ui_state(self):
        view = _view(available=AVAILABLE, progress=_progress("downloading", chunk=1, of=4))
        for ui in (UiState(), UiState(verifying=True), UiState(confirming=True), UiState(**ASKED)):
            self.assertIs(update_phase(view, _facts(checking=True), ui, NOW), Phase.INSTALLING)

    def test_a_stale_failure_from_before_the_request_is_not_this_installs_answer(self):
        old = _progress("failed", error={"code": 5})
        ui = UiState(**ASKED, install_baseline=old)
        view = _view(available=AVAILABLE, progress=old, outcome=("failed", "x"))
        self.assertIs(update_phase(view, _facts(), ui, NOW), Phase.STARTING)

    def test_a_code_11_failure_is_a_finish_not_a_failure(self):
        view = _view(available=AVAILABLE, progress=_progress("failed", error={"code": 11}),
                     finish_pending=True, finish_via="usb", outcome=("failed", "x"))
        self.assertIs(update_phase(view, _facts(), UiState(**ASKED), NOW), Phase.AVAILABLE)


class Machine(_Files):
    """Transitions, driven through the browser with a fake clock."""

    def setUp(self):
        super().setUp()
        self.put("status.json", _status("current"))
        self.b = self.browser()
        self.open_software(self.b)

    # -- helpers -----------------------------------------------------------

    @property
    def card(self):
        return self.b._software_card()

    @property
    def phase(self):
        return self.card.phase

    @property
    def shown(self):
        label, lines = self.b._software_lines["software_check_rect"]
        return label, " ".join(lines)

    def tick(self, seconds=2.5):
        self.now[0] += seconds
        self.b._poll_update_status()

    def settle(self):
        self.tick()
        self.tick()

    def write_progress(self, state, **kw):
        path = self.put("update-progress.json", {"schema": 1, "state": state, "source": "online",
                                                 "version": "2026.12.20", **kw}, where=self.run)
        self._n = getattr(self, "_n", 0) + 1
        os.utime(path, ns=(10**18 + 900 + self._n,) * 2)

    def execute(self, hit, rc=0):
        with mock.patch("subprocess.run", return_value=mock.Mock(returncode=rc, stderr="")) as run:
            self.b._execute_settings_hit(hit, (0, 0))
        return run

    def tap(self):
        """Tap the primary card where it is."""
        with mock.patch("subprocess.run", return_value=mock.Mock(returncode=0, stderr="")) as run:
            hit = self.hit_center(self.b, self.b.software_check_rect)
            if hit:
                self.b._execute_settings_hit(hit, (0, 0))
        return hit, run

    def make_available(self):
        self.put("status.json", _status())
        self.settle()
        self.assertIs(self.phase, Phase.AVAILABLE)

    def confirm_open(self):
        self.make_available()
        self.tap()
        answer_check(self, "ok")
        self.settle()
        self.assertIs(self.phase, Phase.CONFIRMING)
        self.b._draw_calibrate_confirm()

    def start_install(self):
        self.confirm_open()
        with mock.patch("subprocess.run", return_value=mock.Mock(returncode=0, stderr="")) as run:
            self.tap_confirm(self.b, "yes")
        return run

    # -- checking ----------------------------------------------------------

    def test_idle_to_checking_to_idle_up_to_date(self):
        self.assertIs(self.phase, Phase.IDLE)
        hit, _ = self.tap()
        self.assertEqual(hit, "software_check")
        self.assertIs(self.phase, Phase.CHECKING)
        self.assertEqual(self.shown, ("Check for updates", "Checking…"))
        self.assertIsNone(self.hit_center(self.b, self.b.software_check_rect))
        answer_check(self, "ok")
        self.settle()
        self.assertIs(self.phase, Phase.IDLE)
        self.assertIn("Up to date", self.shown[1])

    def test_idle_to_checking_to_available(self):
        self.tap()
        answer_check(self, "ok", status=_status())
        self.settle()
        self.assertIs(self.phase, Phase.AVAILABLE)
        self.assertEqual(self.shown[0], "Install update")
        self.assertIn("Version 2026.12.20 is ready", self.shown[1])

    def test_a_check_that_never_answers_returns_to_idle(self):
        self.tap()
        self.now[0] += 31
        self.b._poll_update_status()
        self.assertIs(self.phase, Phase.IDLE)

    # -- verifying and confirming -----------------------------------------

    def test_available_to_verifying_to_confirming_on_the_same_build(self):
        self.make_available()
        hit, run = self.tap()
        self.assertEqual(hit, "software_install")
        self.assertIs(self.phase, Phase.VERIFYING)
        self.assertEqual(self.shown, ("Install update", "Checking for a newer version…"))
        self.assertIsNone(self.hit_center(self.b, self.b.software_check_rect))
        answer_check(self, "ok")
        self.settle()
        self.assertEqual(self.b.screen_state, Screen.CALIBRATE_CONFIRM)
        self.assertIs(self.phase, Phase.CONFIRMING)

    def test_verifying_to_available_with_the_note_on_a_newer_build(self):
        self.make_available()
        self.tap()
        newer = _status(build=NEW_BUILD + 1000)
        newer["available"]["version"] = "2026.12.21"
        answer_check(self, "ok", status=newer)
        self.settle()
        self.assertIs(self.phase, Phase.AVAILABLE)
        self.assertEqual(self.b.screen_state, Screen.SETTINGS)
        self.assertIn("Version 2026.12.21 is ready", self.shown[1])
        self.assertIn("Newer than 2026.12.20, found just now", self.shown[1])

    def test_verifying_to_idle_when_the_release_is_withdrawn(self):
        self.make_available()
        self.tap()
        answer_check(self, "ok", status=_status("current"))
        self.settle()
        self.assertIs(self.phase, Phase.IDLE)
        self.assertEqual(self.b.screen_state, Screen.SETTINGS)

    def test_a_failed_recheck_still_confirms(self):
        self.make_available()
        self.tap()
        answer_check(self, "offline")
        self.settle()
        self.assertIs(self.phase, Phase.CONFIRMING)

    def test_verifying_off_screen_goes_back_to_available(self):
        self.make_available()
        self.tap()
        self.b.screen_state = Screen.BROWSER
        answer_check(self, "ok")
        self.settle()
        self.assertIs(self.phase, Phase.AVAILABLE)
        self.assertEqual(self.b.screen_state, Screen.BROWSER)

    def test_confirming_cancel_goes_back_to_available(self):
        self.confirm_open()
        self.tap_confirm(self.b, "no")
        self.assertIs(self.phase, Phase.AVAILABLE)
        self.assertEqual(self.b.screen_state, Screen.SETTINGS)

    def test_leaving_the_confirm_screen_any_other_way_is_not_confirming(self):
        self.confirm_open()
        self.b.screen_state = Screen.SETTINGS
        self.tick()
        self.assertIs(self.phase, Phase.AVAILABLE)

    # -- starting and installing ------------------------------------------

    def test_confirming_ok_to_starting_to_installing_when_the_progress_file_appears(self):
        run = self.start_install()
        self.assertEqual(run.call_args.args[0], INSTALL_CMD)
        self.assertIs(self.phase, Phase.STARTING)
        self.assertEqual(self.shown, ("Installing", "Starting…"))
        self.assertIsNone(self.hit_center(self.b, self.b.software_check_rect))
        self.tick(5)
        self.assertIs(self.phase, Phase.STARTING)
        self.write_progress("downloading", chunk=3, of=32)
        self.tick()
        self.assertIs(self.phase, Phase.INSTALLING)
        self.assertEqual(self.shown, ("Installing", "Version 2026.12.20 Downloading 3 of 32"))
        self.assertAlmostEqual(self.card.fraction, 3 / 32)

    def test_starting_to_failed_after_the_timeout_and_retry_checks_again(self):
        self.start_install()
        self.now[0] += START_TIMEOUT_S - 1
        self.b._poll_update_status()
        self.assertIs(self.phase, Phase.STARTING)
        self.tick(2)
        self.assertIs(self.phase, Phase.FAILED)
        self.assertEqual(self.shown, ("Update failed", "The update did not start"))
        hit, run = self.tap()
        self.assertEqual(hit, "software_retry")
        self.assertEqual(run.call_args.args[0][-1], "mpe-update-check.service")
        self.assertIs(self.phase, Phase.CHECKING)
        answer_check(self, "ok")
        self.settle()
        self.assertIs(self.phase, Phase.AVAILABLE)

    def test_installing_fails_with_the_reason_then_retry(self):
        self.start_install()
        self.write_progress("downloading", chunk=1, of=4)
        self.tick()
        self.write_progress("failed", error={"code": 4, "message": "x"})
        self.tick()
        self.assertIs(self.phase, Phase.FAILED)
        self.assertEqual(self.shown, ("Update failed", "The update's signature is not trusted"))
        self.assertEqual(self.b.software_outcome_rect.h, 0)  # the card already says it
        self.tap()
        self.assertIs(self.phase, Phase.CHECKING)

    def test_a_stale_failure_on_disk_does_not_fail_the_next_install(self):
        self.write_progress("failed", error={"code": 5, "message": "x"})
        self.tick()
        self.start_install()
        self.assertIs(self.phase, Phase.STARTING)

    def test_installing_to_restarting_to_finish_pending_on_a_stick_refusal(self):
        self.start_install()
        self.write_progress("verifying")
        self.tick()
        self.assertIs(self.phase, Phase.INSTALLING)
        self.write_progress("restarting", restart_at=self.now[0] + 100)
        self.tick()
        self.assertIs(self.phase, Phase.RESTARTING)
        self.assertGreater(self.b.software_cancel_rect.h, 0)
        self.assertEqual(self.b.software_cancel_rect.y, self.b.software_check_rect.bottom + 8)
        self.write_progress("failed", error={"code": 11, "message": "x"})
        self.tick()
        self.assertIs(self.phase, Phase.FINISH_PENDING)
        self.assertEqual(self.shown[0], "Finish update")
        self.assertEqual(self.b.software_cancel_rect.h, 0)

    def test_installing_to_restarting_to_cancelled_returns_to_a_normal_card(self):
        self.start_install()
        self.write_progress("restarting", restart_at=self.now[0] + 100)
        self.tick()
        self.assertIs(self.phase, Phase.RESTARTING)
        self.write_progress("cancelled")
        self.tick()
        self.assertIs(self.phase, Phase.AVAILABLE)
        self.assertIn("Install cancelled", " ".join(self.b._software_lines["software_outcome_rect"][1]))
        # the install bookkeeping is gone: a later failure from elsewhere is not "this" install
        self.assertIsNone(self.b._update_card_controller().ui.install_asked_at)

    def test_a_progress_record_with_no_tap_is_installing(self):
        """An install started over SSH."""
        self.write_progress("downloading", chunk=2, of=8)
        self.tick()
        self.assertIs(self.phase, Phase.INSTALLING)
        self.assertEqual(self.shown[0], "Installing")
        self.assertIsNone(self.hit_center(self.b, self.b.software_check_rect))

    def test_the_root_subtitle_says_installing_for_starting_installing_and_restarting(self):
        self.b._settings_view = "root"
        self.assertNotEqual(self.b._software_root_subtitle(), "Installing update…")
        self.b._settings_view = "software"
        self.start_install()
        self.assertEqual(self.b._software_root_subtitle(), "Installing update…")
        self.write_progress("downloading", chunk=1, of=4)
        self.tick()
        self.assertEqual(self.b._software_root_subtitle(), "Installing update…")
        self.write_progress("restarting", restart_at=self.now[0] + 100)
        self.tick()
        self.assertEqual(self.b._software_root_subtitle(), "Installing update…")

    def test_the_card_keeps_one_slot(self):
        """Version, then the one primary card, in every phase."""
        tops = set()
        for build in (lambda: None, self.make_available):
            build()
            tops.add((self.b.software_version_rect.bottom, self.b.software_check_rect.y))
        self.write_progress("downloading", chunk=1, of=4)
        self.tick()
        tops.add((self.b.software_version_rect.bottom, self.b.software_check_rect.y))
        self.assertEqual(len(tops), 1)

    def test_a_usb_install_goes_through_the_same_machine(self):
        self.put("settings.json", {"schema": 1, "beta": False, "allow_unsigned": False})
        offer = {"version": "2026.12.22", "build": NEW_BUILD + 5, "path": "/x/y.mpeu", "payload_bytes": 5,
                 "manifest_sha256": "cd" * 32, "signature": "release-key", "summary": "s"}
        self.put("usb-update.json", {"schema": 1, "updated": 1, "offers": [offer]}, where=self.run)
        self.settle()
        self.assertGreater(self.b.software_usb_rect.h, 0)
        self.execute("software_usb_install")
        self.assertEqual(self.b.screen_state, Screen.CALIBRATE_CONFIRM)
        self.b._draw_calibrate_confirm()
        with mock.patch("subprocess.run", return_value=mock.Mock(returncode=0, stderr="")):
            self.tap_confirm(self.b, "yes")
        self.assertIs(self.phase, Phase.STARTING)
        self.assertEqual(self.b.software_usb_rect.h, 0)  # the offer row hides while installing
        self.write_progress("reading", chunk=1, of=4, source="usb")
        self.tick()
        self.assertIs(self.phase, Phase.INSTALLING)
        self.assertEqual(self.b.software_usb_rect.h, 0)


class HardwareRegression(_Files):
    """2026-12-16: the owner tapped Install, confirmed, and the main card read
    "Check for updates" while chunk 3 of 32 downloaded. Written against what
    the browser shows, so it runs unchanged on the code before the state machine."""

    def label(self, b):
        return b._software_lines["software_check_rect"][0]

    def test_the_card_reads_installing_from_the_confirm_tap_to_the_end(self):
        self.put("status.json", _status())
        b = self.browser()
        self.open_software(b)
        self.assertEqual(self.label(b), "Install update")
        run_ok = mock.Mock(returncode=0, stderr="")
        with mock.patch("subprocess.run", return_value=run_ok):
            b._execute_settings_hit("software_install", (0, 0))
            answer_check(self, "ok")
            self.now[0] += 2.5
            b._poll_update_status()
        self.assertEqual(b.screen_state, Screen.CALIBRATE_CONFIRM)
        b._draw_calibrate_confirm()
        with mock.patch("subprocess.run", return_value=run_ok):
            self.tap_confirm(b, "yes")
        # request written, installer has not written a progress record yet
        self.assertTrue((self.run / "update-request.json").exists())
        self.now[0] += 2.5
        b._poll_update_status()
        self.assertEqual(self.label(b), "Installing")
        # the installer's first record
        path = self.put("update-progress.json", {"schema": 1, "state": "downloading", "source": "online",
                                                 "chunk": 3, "of": 32}, where=self.run)
        os.utime(path, ns=(10**18 + 77,) * 2)
        self.now[0] += 2.5
        b._poll_update_status()
        self.assertEqual(self.label(b), "Installing")
        self.assertIn("Downloading 3 of 32", " ".join(b._software_lines["software_check_rect"][1]))


if __name__ == "__main__":
    unittest.main()
