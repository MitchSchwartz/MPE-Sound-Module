"""configure-pi-paths.sh --env-only: owned keys rewritten, the rest carried, nothing else run.

Phase 1, task 1.2 of the update plan. On the first boot of a new A/B slot the
installer has to bring /etc/mpe/mpe.env (on /state, so it survives) in line with
the new code without reinstalling units, compiling, or restarting anything. The
owned-key rule is the one `--force` already uses: the script regenerates its own
keys and carries every other key forward verbatim (see the comment above
`_owned_keys`). This runs the real script against a temp env file, with stub
`sudo`, `systemctl`, `git` and compilers on PATH that log every call.
"""

from __future__ import annotations

import os
import re
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "configure-pi-paths.sh"

#: Keys the script owns, read from the script so the test follows it.
OWNED = re.search(r'^_owned_keys="([^"]+)"', SCRIPT.read_text(), re.MULTILINE)


class EnvOnlyTests(unittest.TestCase):

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.home = self.root / "home"
        self.home.mkdir()
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.log = self.root / "calls.log"
        # sudo runs the command (as us) and logs it; the rest only log.
        self._stub("sudo", 'echo "sudo $*" >>"$CALL_LOG"; exec "$@"')
        for name in ("systemctl", "git", "cc", "gcc", "make", "udevadm"):
            self._stub(name, f'echo "{name} $*" >>"$CALL_LOG"; exit 0')
        self.env_file = self.root / "etc-mpe" / "mpe.env"
        self.env_file.parent.mkdir()

    def _stub(self, name: str, body: str) -> None:
        p = self.bin / name
        p.write_text(f"#!/usr/bin/env bash\n{body}\n")
        p.chmod(p.stat().st_mode | stat.S_IEXEC)

    def run_cfg(self, *args: str) -> subprocess.CompletedProcess:
        env = {
            "PATH": f"{self.bin}:{os.environ['PATH']}",
            "HOME": str(self.home),
            "CALL_LOG": str(self.log),
            # paths.sh sources this file (as it sources /etc/mpe/mpe.env on the Pi).
            "MPE_ENV_FILE": str(self.env_file),
            "MPE_APPLIANCE_ENV_FILE": str(self.env_file),
            "MPE_RUN_DIR": str(self.root / "run"),
        }
        return subprocess.run(["bash", str(SCRIPT), "--local", "--env-only", *args],
                              capture_output=True, text=True, env=env)

    def calls(self) -> str:
        return self.log.read_text() if self.log.exists() else ""

    def keys(self) -> list[tuple[str, str]]:
        return [tuple(ln.split("=", 1)) for ln in self.env_file.read_text().splitlines()
                if ln and not ln.startswith("#")]  # type: ignore[misc]

    def test_owned_keys_rewritten_carried_keys_kept_nothing_else_run(self) -> None:
        self.assertIsNotNone(OWNED, "positive control: the script's owned-key list was found")
        self.env_file.write_text(
            "# an old header the owner wrote\n"
            "MPE_PI_USER=someone\n"
            f"MPE_SURGE_LOG={self.home}/surge-cli.log\n"       # the old default: follows the move
            'MPE_UI_MODE="touch"\n'
            "MPE_AUDIO_PROFILE=usb-host\n"
            "MPE_JACK_BUFFER=128\n"
            "MPE_CPU_GOVERNOR=performance\n"                  # carried
            "MPE_SL_LOOPS=15\n"                               # carried
            "MPE_USB_GADGET_PERSIST=1\n"                      # carried
            "MPE_JACK_BUFFER=128\n"                           # duplicate owned key
        )
        proc = self.run_cfg()
        self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
        out = proc.stdout + proc.stderr

        keys = self.keys()
        as_dict = dict(keys)
        owned = OWNED.group(1).replace("\\\n", " ").split()  # type: ignore[union-attr]
        self.assertIn("MPE_JACK_BUFFER", owned, "positive control: the owned list parsed")
        # Owned keys: every one written exactly once, regenerated.
        for k in owned:
            self.assertEqual([x for x, _ in keys].count(k), 1, k)
        self.assertEqual(as_dict["MPE_SURGE_LOG"], str(self.root / "run" / "log" / "surge-cli.log"))
        self.assertEqual(as_dict["MPE_JACK_BUFFER"], "128", "owned but preserved on its own terms")
        self.assertEqual(as_dict["MPE_AUDIO_PROFILE"], "usb-host")
        self.assertEqual(as_dict["MPE_UI_MODE"], '"touch"')
        self.assertEqual(as_dict["MPE_SURGE_SAMPLE_RATE"], "48000", "a missing owned key gets its default")
        self.assertEqual(as_dict["MPE_MODULE_REPO"], str(SCRIPT.parents[1]))
        # Carried keys: verbatim, in order, after the owned block.
        carried = [k for k, _ in keys if k not in owned]
        self.assertEqual(carried, ["MPE_CPU_GOVERNOR", "MPE_SL_LOOPS", "MPE_USB_GADGET_PERSIST"])
        self.assertEqual(as_dict["MPE_CPU_GOVERNOR"], "performance")
        # Nothing else ran.
        for forbidden in ("systemctl", "git ", "gcc", "cc ", "make", "udevadm"):
            self.assertNotIn(forbidden, self.calls(), f"--env-only ran {forbidden.strip()}")
        for step in ("Installing systemd units", "Building compiled peak meter",
                     "Enabling services", "Installing udev rules", "appliance hygiene"):
            self.assertNotIn(step, out)
        self.assertIn("sudo mv", self.calls(), "positive control: the stubs do log")

    def test_second_run_changes_nothing(self) -> None:
        self.env_file.write_text("MPE_PI_USER=someone\nMPE_CPU_GOVERNOR=performance\n")
        self.assertEqual(self.run_cfg().returncode, 0)
        before = self.env_file.read_bytes()
        self.log.write_text("")
        proc = self.run_cfg()
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("unchanged", proc.stdout)
        self.assertEqual(self.env_file.read_bytes(), before)
        self.assertEqual(self.calls(), "", "an unchanged file was rewritten")

    def test_no_file_yet_writes_one(self) -> None:
        proc = self.run_cfg()
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("MPE_AUDIO_PROFILE=standalone", self.env_file.read_text())
        self.assertNotIn("systemctl", self.calls())

    def test_env_only_and_paths_only_are_exclusive(self) -> None:
        proc = self.run_cfg("--paths-only", "--personal-repo", str(self.root))
        self.assertEqual(proc.returncode, 2)
        self.assertIn("different modes", proc.stderr)


if __name__ == "__main__":
    unittest.main()

    def test_force_with_current_env_continues_past_the_write(self) -> None:
        env = {
            "PATH": f"{self.bin}:{os.environ['PATH']}",
            "HOME": str(self.home),
            "CALL_LOG": str(self.log),
            "MPE_ENV_FILE": str(self.env_file),
            "MPE_APPLIANCE_ENV_FILE": str(self.env_file),
            "MPE_RUN_DIR": str(self.root / "run"),
        }
        # First write makes the file current; the --force run then finds it unchanged.
        first = self.run_cfg()
        self.assertEqual(first.returncode, 0, first.stderr)
        r = subprocess.run(["bash", str(SCRIPT), "--local", "--force"],
                           capture_output=True, text=True, env=env)
        self.assertIn("unchanged", r.stdout, "positive control: the env file was already current")
        self.assertIn("Installing systemd units", r.stdout,
                      "the run stopped at the unchanged env file instead of carrying on")
