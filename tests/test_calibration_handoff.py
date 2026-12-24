"""Unit tests for browser-launched calibration teardown handoff (no systemd on Pi)."""

from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from unittest import mock

from patch_browser import calibration_teardown as ct
from patch_browser import engine_switch
from patch_browser.calibration_constants import (
    CALIBRATION_LOADER_SCRIPT,
    CALIBRATE_WITH_LOADER_SCRIPT,
    MPE_CALIB_FROM_BROWSER,
    REPO_ROOT,
)
from patch_browser.touch_ui_enums import CalibrateMode
from patch_browser.ui_theme import SOFT_THEME

import sys

if not isinstance(sys.modules.get("pygame"), mock.MagicMock):
    # This module's mocks (e.g. `screen = mock.Mock()` in
    # CalibrationLoaderLaunchTests) rely on MagicMock's magic-method
    # fallback (__rsub__ etc.) to survive real pygame draw calls. A
    # plain "not in sys.modules" guard is order-dependent: any test
    # module that runs first and installs a leaner, non-magic pygame
    # stub (valid for its own purposes) leaves this one broken.
    sys.modules["pygame"] = mock.MagicMock()

from patch_browser.touch_browser_normalization import TouchBrowserNormalizationMixin


def looper_decision(decision: engine_switch.Decision) -> mock._patch:
    """The authority's answer for the looper, whatever the host's own file says."""
    return mock.patch.object(ct.engine_switch, "decide", return_value=decision)


def _systemctl_calls(run_mock: mock.Mock, verb: str) -> list[str]:
    units: list[str] = []
    for call in run_mock.call_args_list:
        args = list(call.args[0])
        if len(args) >= 4 and args[:3] == ["sudo", "systemctl", verb]:
            unit = args[3]
            if unit.endswith(".service"):
                unit = unit[: -len(".service")]
            units.append(unit)
    return units


class LooperReconcileTests(unittest.TestCase):
    def setUp(self) -> None:
        self.enterContext(looper_decision(engine_switch.Decision.RUN))

    # APC present: these tests are about recovering stopped units. The no-APC
    # case is tests/test_looper_session_apc_absent.py.
    @mock.patch("patch_browser.calibration_teardown.apc_present", return_value=True)
    @mock.patch("patch_browser.calibration_teardown._systemctl")
    @mock.patch("patch_browser.calibration_teardown.systemd_unit_active", return_value=False)
    @mock.patch("patch_browser.calibration_teardown.maintenance_mode_active", return_value=False)
    def test_ensure_looper_starts_stopped_units(
        self, _maint: mock.Mock, _active: mock.Mock, systemctl_mock: mock.Mock,
        _apc: mock.Mock,
    ) -> None:
        ct.ensure_looper_units_running()
        started = [c.args[0] for c in systemctl_mock.call_args_list if c.args[1] == "start"]
        self.assertEqual(started, [ct.WATCHDOG_UNIT, *ct.LOOPER_UNITS_START_ORDER])

    @mock.patch("patch_browser.calibration_teardown._systemctl")
    @mock.patch("patch_browser.calibration_teardown.maintenance_mode_active", return_value=True)
    def test_ensure_looper_skips_under_maintenance(
        self, _maint: mock.Mock, systemctl_mock: mock.Mock
    ) -> None:
        ct.ensure_looper_units_running()
        systemctl_mock.assert_not_called()


class CalibrationMaintenanceFlagTests(unittest.TestCase):
    @mock.patch("patch_browser.calibration_teardown.clear_maintenance_flag")
    @mock.patch("patch_browser.calibration_teardown.set_maintenance_flag")
    @mock.patch("patch_browser.calibration_teardown.emit_event")
    @mock.patch("patch_browser.calibration_teardown.time.sleep")
    @mock.patch("patch_browser.calibration_teardown.subprocess.run")
    def test_stop_sets_maintenance_flag(
        self,
        _run: mock.Mock,
        _sleep: mock.Mock,
        _emit: mock.Mock,
        set_flag: mock.Mock,
        _clear: mock.Mock,
    ) -> None:
        ct.stop_mpe_audio_services()
        set_flag.assert_called_once()

    @mock.patch("patch_browser.calibration_teardown.clear_maintenance_flag")
    @mock.patch("patch_browser.calibration_teardown.emit_event")
    @mock.patch("patch_browser.calibration_teardown.time.sleep")
    @mock.patch("patch_browser.calibration_teardown.subprocess.run")
    def test_restore_clears_maintenance_flag(
        self,
        _run: mock.Mock,
        _sleep: mock.Mock,
        _emit: mock.Mock,
        clear_flag: mock.Mock,
    ) -> None:
        ct.restore_mpe_audio_services(restart_browser=False)
        clear_flag.assert_called_once()


class CalibrationHandoffTests(unittest.TestCase):
    def setUp(self) -> None:
        self.enterContext(looper_decision(engine_switch.Decision.RUN))
        self._env = mock.patch.dict(os.environ, {}, clear=False)
        self._env.start()
        os.environ.pop(MPE_CALIB_FROM_BROWSER, None)

    def tearDown(self) -> None:
        self._env.stop()

    @mock.patch("patch_browser.calibration_teardown.emit_event")
    @mock.patch("patch_browser.calibration_teardown.time.sleep")
    @mock.patch("patch_browser.calibration_teardown.subprocess.run")
    def test_stop_skips_touch_browser_when_from_browser(
        self, run_mock: mock.Mock, _sleep: mock.Mock, _emit: mock.Mock
    ) -> None:
        os.environ[MPE_CALIB_FROM_BROWSER] = "1"
        ct.stop_mpe_audio_services()
        stopped = _systemctl_calls(run_mock, "stop")
        self.assertNotIn("touch-patch-browser", stopped)
        self.assertIn("surge-xt-cli", stopped)

    @mock.patch("patch_browser.calibration_teardown.emit_event")
    @mock.patch("patch_browser.calibration_teardown.time.sleep")
    @mock.patch("patch_browser.calibration_teardown.subprocess.run")
    def test_stop_includes_looper_units(self, run_mock: mock.Mock, _sleep: mock.Mock, _emit: mock.Mock) -> None:
        ct.stop_mpe_audio_services()
        stopped = _systemctl_calls(run_mock, "stop")
        for unit in ct.LOOPER_UNITS_STOP_ORDER:
            self.assertIn(unit, stopped)

    @mock.patch("patch_browser.calibration_teardown.emit_event")
    @mock.patch("patch_browser.calibration_teardown.time.sleep")
    @mock.patch("patch_browser.calibration_teardown.subprocess.run")
    def test_stop_includes_touch_browser_when_not_from_browser(
        self, run_mock: mock.Mock, _sleep: mock.Mock, _emit: mock.Mock
    ) -> None:
        ct.stop_mpe_audio_services()
        stopped = _systemctl_calls(run_mock, "stop")
        self.assertIn("touch-patch-browser", stopped)
        self.assertIn("surge-xt-cli", stopped)

    @mock.patch("patch_browser.calibration_teardown.emit_event")
    @mock.patch("patch_browser.calibration_teardown.time.sleep")
    @mock.patch("patch_browser.calibration_teardown.subprocess.run")
    def test_restore_does_not_systemd_restart_browser_when_from_browser(
        self,
        run_mock: mock.Mock,
        _sleep: mock.Mock,
        _emit: mock.Mock,
    ) -> None:
        os.environ[MPE_CALIB_FROM_BROWSER] = "1"
        ct.restore_mpe_audio_services(restart_browser=True)
        started = _systemctl_calls(run_mock, "start")
        self.assertNotIn("touch-patch-browser", started)
        self.assertIn("surge-xt-cli", started)

    @mock.patch("patch_browser.calibration_teardown.apc_present", return_value=True)
    @mock.patch("patch_browser.calibration_teardown.emit_event")
    @mock.patch("patch_browser.calibration_teardown.time.sleep")
    @mock.patch("patch_browser.calibration_teardown.subprocess.run")
    def test_restore_starts_looper_units_after_surge(
        self, run_mock: mock.Mock, _sleep: mock.Mock, _emit: mock.Mock, _apc: mock.Mock
    ) -> None:
        """APC present. Without one the session is skipped: test_looper_session_apc_absent.py."""
        ct.restore_mpe_audio_services(restart_browser=False)
        started = _systemctl_calls(run_mock, "start")
        surge_idx = started.index("surge-xt-cli")
        for unit in ct.LOOPER_UNITS_START_ORDER:
            self.assertIn(unit, started)
            self.assertGreater(started.index(unit), surge_idx)

    @mock.patch("patch_browser.calibration_teardown.emit_event")
    @mock.patch("patch_browser.calibration_teardown.time.sleep")
    @mock.patch("patch_browser.calibration_teardown.subprocess.run")
    def test_restore_sync_starts_browser_when_not_from_browser(
        self, run_mock: mock.Mock, _sleep: mock.Mock, _emit: mock.Mock
    ) -> None:
        ct.restore_mpe_audio_services(restart_browser=True)
        started = _systemctl_calls(run_mock, "start")
        self.assertIn("touch-patch-browser", started)
        self.assertIn("surge-xt-cli", started)


class CalibrationLoaderLaunchTests(unittest.TestCase):
    def setUp(self) -> None:
        self.mixin = TouchBrowserNormalizationMixin.__new__(TouchBrowserNormalizationMixin)
        self.mixin._pending_calibrate_mode = CalibrateMode.MISSING_ONLY
        self.mixin._evdev_bridge = None

    def test_calibrate_with_loader_script_resolves_to_repo_root(self) -> None:
        self.assertEqual(CALIBRATE_WITH_LOADER_SCRIPT, REPO_ROOT / "scripts" / "calibrate-with-loader.sh")
        self.assertTrue(CALIBRATE_WITH_LOADER_SCRIPT.is_file())

    @mock.patch("patch_browser.touch_browser_normalization.os.execv")
    def test_launch_calibration_loader_execs_loader_directly(
        self,
        execv_mock: mock.Mock,
    ) -> None:
        self.mixin.screen = mock.Mock(**{"get_width.return_value": 800})
        self.mixin.theme = SOFT_THEME
        self.mixin._launch_calibration_loader()
        execv_mock.assert_called_once()
        argv = execv_mock.call_args.args[1]
        self.assertEqual(argv[0], sys.executable)
        self.assertEqual(Path(argv[2]), CALIBRATION_LOADER_SCRIPT)
        self.assertNotIn("--force", argv)
        self.assertIn("--favorites-only", argv)

    @mock.patch("patch_browser.touch_browser_normalization.os.execv")
    def test_launch_calibration_loader_force_appends_flag(
        self,
        execv_mock: mock.Mock,
    ) -> None:
        self.mixin.screen = mock.Mock(**{"get_width.return_value": 800})
        self.mixin.theme = SOFT_THEME
        self.mixin._pending_calibrate_mode = CalibrateMode.FORCE_FULL
        self.mixin._launch_calibration_loader()
        argv = execv_mock.call_args.args[1]
        self.assertEqual(Path(argv[2]), CALIBRATION_LOADER_SCRIPT)
        self.assertEqual(argv[-1], "--force")
        self.assertEqual(argv[-2], "--favorites-only")

    @mock.patch("patch_browser.touch_browser_normalization.sys.exit")
    @mock.patch("patch_browser.touch_browser_normalization.os.execv")
    def test_launch_calibration_loader_execv_failure_exits_cleanly(
        self,
        execv_mock: mock.Mock,
        exit_mock: mock.Mock,
    ) -> None:
        self.mixin.screen = mock.Mock(**{"get_width.return_value": 800})
        self.mixin.theme = SOFT_THEME
        execv_mock.side_effect = OSError("exec failed")
        self.mixin._launch_calibration_loader()
        exit_mock.assert_called_once_with(1)


class LooperReconcileRespectsTheAuthorityTests(unittest.TestCase):
    """The switch must actually switch (2026-08-18, reshaped 2026-12-02).

    ensure_looper_units_running() once started any unit that was not active, so
    surge-watchdog's 30 s reconcile restarted the whole stack within half a minute
    of an operator turning it off. The looper's units now follow the authority
    (engine_switch); the watchdog is not the looper's and always runs.
    """

    @mock.patch("patch_browser.calibration_teardown.maintenance_mode_active", return_value=False)
    @mock.patch("patch_browser.calibration_teardown.systemd_unit_active", return_value=False)
    @mock.patch("patch_browser.calibration_teardown.subprocess.run")
    def test_an_off_looper_is_not_started_but_the_watchdog_is(
        self, run_mock: mock.Mock, _active: mock.Mock, _maint: mock.Mock
    ) -> None:
        for decision in (engine_switch.Decision.OFF_OWNER, engine_switch.Decision.OFF_UNPROVISIONED):
            run_mock.reset_mock()
            with looper_decision(decision):
                ct.ensure_looper_units_running()
            self.assertEqual(_systemctl_calls(run_mock, "start"), [ct.WATCHDOG_UNIT], decision)

    @mock.patch("patch_browser.calibration_teardown.maintenance_mode_active", return_value=False)
    @mock.patch("patch_browser.calibration_teardown.systemd_unit_active", return_value=False)
    @mock.patch("patch_browser.calibration_teardown.subprocess.run")
    @mock.patch("patch_browser.calibration_teardown.apc_present", return_value=True)
    def test_a_looper_that_should_run_is_still_recovered(
        self, _apc: mock.Mock, run_mock: mock.Mock, _active: mock.Mock, _maint: mock.Mock,
    ) -> None:
        """The aborted-calibration recovery this function exists for must still work."""
        with looper_decision(engine_switch.Decision.RUN):
            ct.ensure_looper_units_running()
        started = _systemctl_calls(run_mock, "start")
        for unit in ct.LOOPER_UNITS_START_ORDER:
            self.assertIn(unit, started)

    @mock.patch("patch_browser.calibration_teardown.emit_event")
    @mock.patch("patch_browser.calibration_teardown.time.sleep")
    @mock.patch("patch_browser.calibration_teardown.subprocess.run")
    @mock.patch("patch_browser.calibration_teardown.apc_present", return_value=True)
    def test_restore_announces_started_only_when_the_looper_was_started(
        self, _apc: mock.Mock, run_mock: mock.Mock, _sleep: mock.Mock, emit: mock.Mock
    ) -> None:
        with looper_decision(engine_switch.Decision.OFF_OWNER):
            ct.restore_mpe_audio_services(restart_browser=False)
        names = [c.args[0] for c in emit.call_args_list]
        self.assertNotIn("looper.units.started", names, "nothing was started: the event would be false")
        started = _systemctl_calls(run_mock, "start")
        self.assertNotIn("mpe-sooperlooper", started)
        self.assertIn(ct.WATCHDOG_UNIT, started, "the watchdog always runs")
        emit.reset_mock()
        with looper_decision(engine_switch.Decision.RUN):
            ct.restore_mpe_audio_services(restart_browser=False)
        self.assertIn("looper.units.started", [c.args[0] for c in emit.call_args_list])

    def test_the_watchdog_is_not_in_the_looper_stack(self) -> None:
        self.assertNotIn(ct.WATCHDOG_UNIT, engine_switch.UNITS["looper"])


if __name__ == "__main__":
    unittest.main()
