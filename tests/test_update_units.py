"""Task 4.2 of the update-check plan: the check's service, timer and NetworkManager dispatcher.

The dispatcher runs under a fake `systemctl` on PATH; the unit files are read as text.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
CONFIG = REPO / "config"
DISPATCHER = CONFIG / "nm-dispatcher" / "90-mpe-update"
INSTALL_UNITS = REPO / "scripts" / "install-units.sh"
SERVICE = CONFIG / "mpe-update-check.service"
TIMER = CONFIG / "mpe-update-check.timer"

sys.path.insert(0, str(REPO / "scripts" / "image"))
import mpe_release  # noqa: E402


def _directive(text: str, key: str) -> list[str]:
    return re.findall(rf"^{re.escape(key)}=(.*)$", text, re.M)


class ServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.text = SERVICE.read_text(encoding="utf-8")

    def test_it_is_a_low_priority_oneshot_with_no_install_section(self) -> None:
        self.assertIn("Type=oneshot", self.text)
        self.assertEqual(_directive(self.text, "Nice"), ["19"])
        self.assertEqual(_directive(self.text, "CPUAffinity"), ["0 1"])
        self.assertEqual(_directive(self.text, "IOSchedulingClass"), ["idle"])
        self.assertEqual(_directive(self.text, "TimeoutStartSec"), ["150"])
        self.assertNotRegex(self.text, r"(?m)^\[Install\]")

    def test_it_waits_for_the_network_and_the_clock(self) -> None:
        after = " ".join(_directive(self.text, "After")).split()
        self.assertIn("network-online.target", after)
        self.assertIn("time-sync.target", after)

    def test_exec_start_is_the_checkers_run_command(self) -> None:
        self.assertEqual(_directive(self.text, "ExecStart"),
                         ["/usr/bin/python3 -I @MPE_MODULE_REPO@/scripts/update/mpe_check.py run"])
        self.assertTrue((REPO / "scripts/update/mpe_check.py").is_file())

    def test_the_rollback_restore_unit_names_it(self) -> None:
        restore = (CONFIG / "mpe-update-rollback-restore.service").read_text(encoding="utf-8")
        before = " ".join(_directive(restore, "Before")).split()
        self.assertIn("mpe-update-check.service", before)


class TimerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.text = TIMER.read_text(encoding="utf-8")

    def test_cadence(self) -> None:
        self.assertEqual(_directive(self.text, "OnBootSec"), ["2min"])
        self.assertEqual(_directive(self.text, "OnUnitActiveSec"), ["1h"])
        self.assertEqual(_directive(self.text, "AccuracySec"), ["5min"])
        self.assertEqual(_directive(self.text, "WantedBy"), ["timers.target"])

    def test_it_is_enabled_by_install_units(self) -> None:
        body = INSTALL_UNITS.read_text(encoding="utf-8").split("ENABLED=(", 1)[1].split("\n)", 1)[0]
        entries = [ln.split("#", 1)[0].strip() for ln in body.splitlines()]
        self.assertIn("mpe-update-check.timer", entries)

    def test_install_units_installs_timers_and_the_dispatcher(self) -> None:
        text = INSTALL_UNITS.read_text(encoding="utf-8")
        self.assertIn('"$SRC"/*.timer', text)
        self.assertIn("/etc/NetworkManager/dispatcher.d", text)
        self.assertIn("90-mpe-update", text)


class ImageAllowlistTests(unittest.TestCase):
    def test_config_unit_paths_lists_the_timer_and_its_wants_link(self) -> None:
        paths = mpe_release.config_unit_paths(CONFIG)
        self.assertIn("etc/systemd/system/mpe-update-check.timer", paths)
        self.assertIn("etc/systemd/system/timers.target.wants/mpe-update-check.timer", paths)
        self.assertIn("etc/systemd/system/mpe-update-check.service", paths)

    def test_the_dispatcher_path_is_in_the_allowlist(self) -> None:
        exact = mpe_release.read_allowed_paths(CONFIG / "image" / "allowed-paths.txt")
        self.assertTrue(any("etc/NetworkManager/dispatcher.d/90-mpe-update" in e for e in exact))


@unittest.skipUnless(shutil.which("sh"), "needs sh")
class DispatcherTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.log = self.tmp / "calls.log"
        fake = self.tmp / "bin" / "systemctl"
        fake.parent.mkdir()
        fake.write_text(f'#!/bin/sh\necho "$*" >> "{self.log}"\n')
        fake.chmod(0o755)

    def run_dispatcher(self, *args: str, state: str | None = None) -> list[str]:
        env = {"PATH": f"{self.tmp / 'bin'}:/usr/bin:/bin"}
        if state is not None:
            env["CONNECTIVITY_STATE"] = state
        p = subprocess.run([str(DISPATCHER), *args], env=env, capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, p.stderr)
        return self.log.read_text().splitlines() if self.log.exists() else []

    START = ["start --no-block mpe-update-check.service"]

    def test_up_starts_the_check(self) -> None:
        self.assertEqual(self.run_dispatcher("wlan0", "up"), self.START)

    def test_connectivity_full_starts_the_check(self) -> None:
        self.assertEqual(self.run_dispatcher("wlan0", "connectivity-change", state="FULL"), self.START)

    def test_connectivity_below_full_does_nothing(self) -> None:
        for state in ("LIMITED", "PORTAL", "NONE", "UNKNOWN"):
            self.assertEqual(self.run_dispatcher("wlan0", "connectivity-change", state=state), [], state)

    def test_down_and_other_actions_do_nothing(self) -> None:
        for action in ("down", "dhcp4-change", "pre-up", "hostname"):
            self.assertEqual(self.run_dispatcher("wlan0", action, state="FULL"), [], action)

    def test_it_is_root_executable_posix_sh(self) -> None:
        self.assertTrue(os.access(DISPATCHER, os.X_OK))
        self.assertTrue(DISPATCHER.read_text().startswith("#!/bin/sh"))

    @unittest.skipUnless(shutil.which("shellcheck"), "shellcheck not installed (CI has it)")
    def test_shellcheck(self) -> None:
        p = subprocess.run(["shellcheck", "-S", "error", "-s", "sh", str(DISPATCHER)],
                           capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)


if __name__ == "__main__":
    unittest.main()
