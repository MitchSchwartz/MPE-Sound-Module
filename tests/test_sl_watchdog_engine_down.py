"""A stopped looper must not be reported as an orphaned one.

Both look identical on the JACK graph — no `mpe-looper:*` client either way —
but they need opposite responses. An orphan is a live process silently
discarding every `/set` and `/hit`, and it needs a human immediately. A stopped
engine is the ordinary state of an appliance nobody has started the looper on.

This matters now that sl-watchdog runs as a boot service: conflating the two
means every boot alarms ORPHAN every 10 s until someone starts the looper, and a
watchdog that cries wolf on a healthy appliance gets ignored on a sick one.
"""

from __future__ import annotations

import importlib.util
import json
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location(
    "sl_watchdog", REPO / "scripts/sooperlooper/sl-watchdog.py")
sl_watchdog = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sl_watchdog)


GRAPH_WITHOUT_LOOPER = """Surge XT:out_1
   system:playback_1
system:playback_1
   Surge XT:out_1
"""


class EngineDownTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(self.enterContext(
            __import__("tempfile").TemporaryDirectory()))
        self.alarm = self.tmp / "alarm.json"
        self.meter = self.tmp / "meter.state"
        self.meter.write_text(
            f"xruns=0\nupdated={int(__import__('time').time())}\n", encoding="utf-8")
        switch = mock.patch.object(sl_watchdog, "LOOPER_SWITCH", mock.Mock(decision=lambda: sl_watchdog.engine_switch.Decision.RUN))
        switch.start()
        self.addCleanup(switch.stop)
        patcher = mock.patch.object(sl_watchdog, "ALARM_FILE", self.alarm)
        patcher.start()
        self.addCleanup(patcher.stop)
        meter_patch = mock.patch.object(sl_watchdog, "METER_STATE_FILE", self.meter)
        meter_patch.start()
        self.addCleanup(meter_patch.stop)

    def _run_once(self, *, engine_up: bool) -> dict:
        snap = sl_watchdog.GraphSnapshot(True, False, False, "meter")
        with mock.patch.object(sl_watchdog, "read_graph_snapshot",
                               return_value=snap), \
             mock.patch.object(sl_watchdog, "engine_running",
                               return_value=engine_up), \
             mock.patch.object(sl_watchdog, "Osc") as osc, \
             mock.patch.object(sl_watchdog, "capture_wedge_diagnostics",
                               return_value={}):
            osc.return_value.start.return_value = mock.MagicMock()
            sl_watchdog.main(["--once", "--skip-source-check"])
        return json.loads(self.alarm.read_text())

    def test_no_process_reports_engine_down_not_orphan(self) -> None:
        alarm = self._run_once(engine_up=False)
        self.assertEqual("engine-down", alarm["state"])

    def test_engine_down_is_not_reported_as_ok(self) -> None:
        """The quiet failure: `state: ok` on an appliance with no looper."""
        alarm = self._run_once(engine_up=False)
        self.assertNotEqual("ok", alarm["state"])

    def test_live_process_without_jack_client_is_still_an_orphan(self) -> None:
        """The fix must not blunt the alarm it was carved out of."""
        alarm = self._run_once(engine_up=True)
        self.assertEqual("orphan", alarm["state"])

    def test_unknown_process_state_alarms_without_asserting_it_is_up(self) -> None:
        """proc scan failing is not evidence the process is alive.

        Still alarms — loud on the control path — but the detail must not claim
        a live process we never confirmed.
        """
        snap = sl_watchdog.GraphSnapshot(True, False, False, "meter")
        with mock.patch.object(sl_watchdog, "read_graph_snapshot",
                               return_value=snap), \
             mock.patch.object(sl_watchdog, "engine_running", return_value=None), \
             mock.patch.object(sl_watchdog, "Osc") as osc, \
             mock.patch.object(sl_watchdog, "capture_wedge_diagnostics",
                               return_value={}):
            osc.return_value.start.return_value = mock.MagicMock()
            sl_watchdog.main(["--once", "--skip-source-check"])
        alarm = json.loads(self.alarm.read_text())
        self.assertEqual("orphan", alarm["state"])
        self.assertIn("UNKNOWN", alarm["detail"])
        self.assertNotIn("process is up", alarm["detail"])

    def test_engine_down_exits_clean(self) -> None:
        """`--once` is a health gate; a deliberately stopped looper isn't a fault."""
        snap = sl_watchdog.GraphSnapshot(True, False, False, "meter")
        with mock.patch.object(sl_watchdog, "read_graph_snapshot",
                               return_value=snap), \
             mock.patch.object(sl_watchdog, "engine_running", return_value=False), \
             mock.patch.object(sl_watchdog, "Osc") as osc:
            osc.return_value.start.return_value = mock.MagicMock()
            self.assertEqual(0, sl_watchdog.main(["--once", "--skip-source-check"]))


class LooperSwitchedOffTests(unittest.TestCase):
    """The watchdog always runs. Off, it drops the looper checks and keeps Surge's."""

    def setUp(self) -> None:
        self.tmp = Path(self.enterContext(__import__("tempfile").TemporaryDirectory()))
        self.alarm = self.tmp / "alarm.json"
        self.meter = self.tmp / "meter.state"
        self.meter.write_text(f"xruns=0\nupdated={int(__import__('time').time())}\n", encoding="utf-8")
        self.owner_file = self.tmp / "engines"
        for name, value in (("ALARM_FILE", self.alarm), ("METER_STATE_FILE", self.meter),
                            ("LOOPER_SWITCH", sl_watchdog.engine_switch.CachedDecision(
                                "looper", self.owner_file, {}))):
            patcher = mock.patch.object(sl_watchdog, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def run_once(self, snap, *, governor=None, extra=None):
        extra = extra or {}
        with mock.patch.object(sl_watchdog, "read_graph_snapshot", return_value=snap), \
             mock.patch.object(sl_watchdog, "engine_running", return_value=False) as running, \
             mock.patch.object(sl_watchdog, "Osc") as osc, \
             mock.patch.object(sl_watchdog, "capture_wedge_diagnostics", return_value={}), \
             mock.patch.object(sl_watchdog, "wait_for_live_path", return_value=True), \
             mock.patch.object(sl_watchdog, "read_governor", return_value=governor), \
             mock.patch.object(sl_watchdog, "repair_governor", return_value=(True, "ok")) as repair, \
             mock.patch.object(sl_watchdog, "GOVERNOR_TARGET", "performance" if governor else ""), \
             mock.patch.object(sl_watchdog.subprocess, "run", return_value=mock.Mock(returncode=0, stdout="", stderr="")) as run:
            osc.return_value.start.return_value = mock.MagicMock()
            rc = sl_watchdog.main(["--once", "--skip-source-check"])
        return rc, json.loads(self.alarm.read_text()), running, osc, repair, run

    def test_no_owner_choice_defaults_to_off_and_says_off_default_not_engine_down(self) -> None:
        snap = sl_watchdog.GraphSnapshot(True, False, False, "meter", True)
        rc, alarm, running, osc, _repair, _run = self.run_once(snap)
        self.assertEqual("off-default", alarm["state"])
        self.assertEqual("off-default", alarm["looper"])
        self.assertEqual(0, rc)
        running.assert_not_called()
        osc.return_value.start.return_value.get.assert_not_called()

    def test_an_owner_switch_off_says_off_owner(self) -> None:
        self.owner_file.write_text("looper=off\n")
        snap = sl_watchdog.GraphSnapshot(True, False, False, "meter", True)
        _rc, alarm, *_ = self.run_once(snap)
        self.assertEqual(("off-owner", "off-owner"), (alarm["state"], alarm["looper"]))

    def test_an_orphan_or_engine_down_alarm_does_not_fire_for_a_switched_off_looper(self) -> None:
        snap = sl_watchdog.GraphSnapshot(True, False, False, "meter", True)
        _rc, alarm, *_ = self.run_once(snap)
        self.assertNotIn(alarm["state"], ("orphan", "engine-down", "wedged"))

    def test_the_cpu_governor_is_still_repaired(self) -> None:
        snap = sl_watchdog.GraphSnapshot(True, False, False, "meter", True)
        _rc, alarm, _running, _osc, repair, _run = self.run_once(snap, governor="ondemand")
        repair.assert_called_once()
        self.assertEqual("off-default", alarm["looper"])

    def test_surges_live_path_is_still_repaired(self) -> None:
        snap = sl_watchdog.GraphSnapshot(True, False, False, "meter", False)
        _rc, _alarm, _running, _osc, _repair, run = self.run_once(snap)
        scripts = [call.args[0][1] for call in run.call_args_list]
        self.assertTrue(any(path.endswith("restore-direct-monitor-path.sh") for path in scripts), scripts)

    def test_the_common_out_repair_is_skipped(self) -> None:
        snap = sl_watchdog.GraphSnapshot(True, False, False, "meter", True)
        *_, run = self.run_once(snap)
        self.assertFalse(any("wire-jack-graph" in str(call.args[0]) for call in run.call_args_list))

    def test_switched_on_the_looper_checks_run_again(self) -> None:
        sl_watchdog.engine_switch.set_off("looper", False, self.owner_file)
        snap = sl_watchdog.GraphSnapshot(True, False, False, "meter", True)
        _rc, alarm, running, *_ = self.run_once(snap)
        self.assertEqual("engine-down", alarm["state"])
        running.assert_called()

    def test_the_switch_costs_a_stat_not_a_fork(self) -> None:
        text = (REPO / "scripts/sooperlooper/sl-watchdog.py").read_text()
        self.assertIn("engine_switch.CachedDecision", text)
        self.assertNotIn("engine_switch.py", text)


if __name__ == "__main__":
    unittest.main()
