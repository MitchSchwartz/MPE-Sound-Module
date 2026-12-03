"""Every path that starts the engine must say so.

The bench re-applies grid config when it sees ``looper.engine.started``
(`sooperlooper-apc-bench.py:333`). A path that starts a fresh engine without
emitting it leaves a split brain: the engine has never heard of the grid, and
the bench believes it already applied one. Nothing on the surface distinguishes
that from a working session until a clip records to the wrong length.

`mpe-sooperlooper.service` emits via `ExecStartPost`. `restart-sooperlooper.sh`
— the documented remedy for an orphan, and the one you reach for mid-session —
launched the binary directly with `setsid nohup`, so that hook never fired and
`mpe looper sl-restart` was the split brain.

Positive controls included, so this cannot pass by finding no starters.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
EVENT = "looper.engine.started"

#: Launching the engine binary directly, as opposed to talking to systemd.
STARTS_ENGINE = re.compile(r"\$\{SOOP_BIN\}|\bsooperlooper\s+-q\b")

#: An actual emit CALL, not the event named in a comment. The first version of
#: this file matched the bare string anywhere in the script, and a comment
#: mentioning the event satisfied it — so deleting the emit while leaving the
#: comment that explains it passed. That is the "prose cannot fail a build"
#: failure this branch exists to end, reproduced inside its own guard.
EMITS = re.compile(r"^\s*mpe_session_event_emit\s+looper\.engine\.started",
                   re.MULTILINE)


def shell_scripts() -> list[Path]:
    return sorted(REPO.glob("scripts/**/*.sh"))


def starters() -> list[Path]:
    return [p for p in shell_scripts() if STARTS_ENGINE.search(p.read_text())]


class EngineStartAnnouncesItselfTests(unittest.TestCase):

    def test_the_scan_finds_the_starters_we_know_about(self) -> None:
        """Positive control: an empty list would make the check below vacuous."""
        names = {p.name for p in starters()}
        self.assertIn("restart-sooperlooper.sh", names)
        self.assertTrue(len(names) >= 1)

    def test_every_engine_starter_emits_the_event(self) -> None:
        silent = [
            p.relative_to(REPO).as_posix()
            for p in starters()
            if not EMITS.search(p.read_text())
        ]
        self.assertEqual(
            silent, [],
            f"these start a fresh engine without emitting {EVENT}, so the bench "
            "keeps applying the previous engine's grid to a process that has "
            "never heard of it",
        )

    def test_the_systemd_path_still_emits_via_its_hook(self) -> None:
        """The service does it with ExecStartPost rather than inline."""
        unit = (REPO / "config" / "mpe-sooperlooper.service").read_text()
        hook = re.search(r"^ExecStartPost=.*?(\S+\.sh)\s*$", unit, re.MULTILINE)
        self.assertIsNotNone(hook, "no ExecStartPost on the sooperlooper unit")
        target = REPO / "scripts" / "sooperlooper" / Path(hook.group(1)).name
        self.assertTrue(target.is_file(), f"{target} is missing")
        self.assertTrue(EMITS.search(target.read_text()))


# --- a switched-off engine must not be started by any other route ------------------

#: Reads the authority, in any of the ways a script may.
ASKS_AUTHORITY = re.compile(r"mpe_engine_switched_off|mpe_engine_off|mpe_measure_require_engine|engine_switch")

#: Run by a unit whose ExecCondition is the gate, so systemd asks the authority
#: before this ever runs. Each is checked against its unit below.
GATED_BY_UNIT = {"scripts/sooperlooper/run-sooperlooper.sh": "mpe-sooperlooper"}


#: The engine binary launched by name, however the variable is quoted.
LAUNCHES_BINARY = re.compile(r'\$\{?SOOP_BIN\}?"?\s+-q\b|\bsooperlooper\s+-q\b')


def launchers() -> list[Path]:
    return [p for p in shell_scripts() if LAUNCHES_BINARY.search(p.read_text())]


def direct_starters() -> list[Path]:
    return [p for p in launchers() if p.relative_to(REPO).as_posix() not in GATED_BY_UNIT]


class OffEngineIsNotStartedBypassingTheGateTests(unittest.TestCase):
    def test_the_scan_finds_the_direct_starters_we_know_about(self) -> None:
        """Positive control, in the shape of the check above."""
        names = {p.relative_to(REPO).as_posix() for p in launchers()}
        self.assertIn("scripts/sooperlooper/restart-sooperlooper.sh", names)
        self.assertIn("scripts/sooperlooper/run-sooperlooper.sh", names)
        self.assertIn("scripts/sooperlooper/smoke-16-loops.sh", names)

    def test_every_direct_starter_asks_the_authority(self) -> None:
        silent = [p.relative_to(REPO).as_posix() for p in direct_starters()
                  if not ASKS_AUTHORITY.search(p.read_text())]
        self.assertEqual(silent, [], "these launch the engine outside systemd without asking whether it "
                         "should run, so the owner's off switch does not hold for them")

    def test_a_script_run_by_a_unit_is_gated_by_that_unit(self) -> None:
        for script, unit in GATED_BY_UNIT.items():
            text = (REPO / "config" / f"{unit}.service").read_text()
            self.assertIn("ExecCondition=@MPE_MODULE_REPO@/scripts/engine-gate.sh looper", text)
            self.assertIn(f"ExecStart=@MPE_MODULE_REPO@/{script}", text)

    def test_the_shell_callers_that_start_engine_units_ask_first_or_are_gated(self) -> None:
        """`systemctl start` of an engine unit is safe (the unit's gate skips it) but a measurement
        run that assumes a looper is invalid when it is skipped, so those ask first."""
        for rel in ("scripts/measure-soak.sh", "scripts/measure-latency-run.sh"):
            self.assertIn("mpe_measure_require_engine looper", (REPO / rel).read_text(), rel)


class OffEngineScriptsRefuseOrSkipTests(unittest.TestCase):
    """The other direct launchers, run for real against stubs with the looper
    switched off: smoke-16 refuses, the bootstrap skips restart and health."""

    def setUp(self) -> None:
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        self.bin = self.dir / "bin"
        self.bin.mkdir()
        self.calls = self.dir / "calls"
        for name in ("sudo", "systemctl", "ldd"):
            (self.bin / name).write_text(f'#!/bin/sh\necho "{name} $@" >> "{self.calls}"\nexit 0\n')
            (self.bin / name).chmod(0o755)
        self.off = self.dir / "engines"

    def env(self, engines: str, **extra):
        self.off.write_text(engines)
        return {**os.environ, "PATH": f"{self.bin}:{os.environ['PATH']}", "MPE_ENGINES_OFF_FILE": str(self.off),
                "MPE_ENGINES_STATE_FILE": str(self.dir / "published"), **extra}

    def test_smoke_16_refuses_when_off(self) -> None:
        script = REPO / "scripts" / "sooperlooper" / "smoke-16-loops.sh"
        r = subprocess.run(["bash", str(script)], env=self.env("looper=off\n", MPE_SOOPERLOOPER_BIN=str(self.dir / "absent")),
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.assertIn("switched off", r.stderr)

    def test_smoke_16_gets_past_the_refusal_when_on(self) -> None:
        script = REPO / "scripts" / "sooperlooper" / "smoke-16-loops.sh"
        r = subprocess.run(["bash", str(script)], env=self.env("looper=on\n", MPE_SOOPERLOOPER_BIN=str(self.dir / "absent")),
                           capture_output=True, text=True, timeout=60)
        self.assertNotEqual(r.returncode, 3, r.stdout + r.stderr)

    def bootstrap(self, engines: str):
        mpe_env = self.dir / "mpe.env"
        mpe_env.write_text("")
        fake_bin = self.dir / "sooperlooper"
        fake_bin.write_text("#!/bin/sh\nexit 0\n")
        fake_bin.chmod(0o755)
        marker = self.dir / "launched"
        # a throwaway repo copy so the restart and health scripts are recorders
        root = self.dir / "repo"
        shutil.copytree(REPO / "scripts", root / "scripts", ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copytree(REPO / "patch_browser", root / "patch_browser", ignore=shutil.ignore_patterns("__pycache__"))
        for rel, body in (("scripts/install-idle-sink.sh", "exit 0\n"),
                          ("scripts/sooperlooper/restart-sooperlooper.sh", f'echo restart >> "{marker}"\n'),
                          ("scripts/sooperlooper/sl-health.py", f'open("{marker}", "a").write("health\\n")\n')):
            (root / rel).write_text(("#!/bin/sh\n" if rel.endswith(".sh") else "") + body)
        r = subprocess.run(["bash", str(root / "scripts" / "bootstrap-pi5-looper.sh")],
                           env=self.env(engines, MPE_ENV_FILE=str(mpe_env), MPE_SOOPERLOOPER_BIN=str(fake_bin)),
                           capture_output=True, text=True, timeout=60)
        return r, (marker.read_text() if marker.exists() else "")

    def test_bootstrap_skips_restart_and_health_when_off(self) -> None:
        r, launched = self.bootstrap("looper=off\n")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(launched, "")
        self.assertIn("switched off", r.stdout)

    def test_bootstrap_restarts_and_checks_health_when_on(self) -> None:
        r, launched = self.bootstrap("looper=on\n")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(launched.split(), ["restart", "health"])


class RestartScriptRefusesWhenOffTests(unittest.TestCase):
    SCRIPT = REPO / "scripts" / "sooperlooper" / "restart-sooperlooper.sh"

    def setUp(self) -> None:
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        self.bin = self.dir / "bin"
        self.bin.mkdir()
        self.calls = self.dir / "calls"
        unit_installed = '[ "$1" = cat ] && exit "${UNIT_CAT_RC:-1}"'
        for name, body in {
            "jack_lsp": "#!/bin/sh\nexit 0\n",
            "systemctl": f'#!/bin/sh\necho "systemctl $@" >> "{self.calls}"\n{unit_installed}\nexit 0\n',
            "sudo": f'#!/bin/sh\necho "sudo $@" >> "{self.calls}"\nexit 0\n',
            "pgrep": "#!/bin/sh\nexit 1\n",
            "pkill": f'#!/bin/sh\necho "pkill $@" >> "{self.calls}"\nexit 0\n',
        }.items():
            (self.bin / name).write_text(body)
            (self.bin / name).chmod(0o755)

    def run_script(self, engines: str, unit_installed: bool):
        off = self.dir / "engines"
        off.write_text(engines)
        env = {**os.environ, "PATH": f"{self.bin}:{os.environ['PATH']}", "MPE_ENGINES_OFF_FILE": str(off),
               "UNIT_CAT_RC": "0" if unit_installed else "1", "MPE_SOOPERLOOPER_BIN": str(self.dir / "absent"),
               "MPE_SL_ENGINE_LOG": str(self.dir / "log")}
        return subprocess.run(["bash", str(self.SCRIPT)], env=env, capture_output=True, text=True, timeout=60)

    def test_off_refuses_on_the_unit_path(self) -> None:
        r = self.run_script("looper=off\n", unit_installed=True)
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.assertIn("switched off", r.stderr)
        self.assertFalse(self.calls.exists() and "restart" in self.calls.read_text())

    def test_off_refuses_on_the_manual_path(self) -> None:
        r = self.run_script("looper=off\n", unit_installed=False)
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.assertNotIn("binary not found", r.stderr, "it must refuse before it tries to launch anything")

    def test_on_gets_past_the_refusal_on_both_paths(self) -> None:
        manual = self.run_script("looper=on\n", unit_installed=False)
        self.assertEqual(manual.returncode, 1, manual.stdout + manual.stderr)
        self.assertIn("binary not found", manual.stderr)
        unit = self.run_script("looper=on\n", unit_installed=True)
        self.assertTrue("restart mpe-sooperlooper.service" in self.calls.read_text(), unit.stdout + unit.stderr)
        self.assertIn("sudo -n systemctl restart", self.calls.read_text())

    def test_an_installed_but_not_enabled_unit_is_still_the_unit_path(self) -> None:
        """restart-sooperlooper.sh once claimed the unit had been enabled since 2026-09-07 and went
        manual when it was not. The owner's switch decides; the enable state does not."""
        text = self.SCRIPT.read_text()
        self.assertNotIn("is-enabled", text)
        self.assertIn("systemctl cat mpe-sooperlooper.service", text)


if __name__ == "__main__":
    unittest.main()
