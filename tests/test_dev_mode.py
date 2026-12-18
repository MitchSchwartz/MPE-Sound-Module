"""Dev mode on the image: the app runs from a checkout on /state (scripts/dev-mode.sh,
config/mpe-dev-mode.service, the deploy guard, and the update check's refusal)."""

from __future__ import annotations

import contextlib
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
CONFIG = REPO / "config"
UNIT = CONFIG / "mpe-dev-mode.service"
DEV_MODE = REPO / "scripts" / "dev-mode.sh"
GUARD = REPO / "scripts" / "lib" / "dev-deploy-guard.sh"

sys.path.insert(0, str(REPO / "scripts" / "update"))
sys.path.insert(0, str(REPO / "scripts" / "image"))
import mpe_check  # noqa: E402
import mpe_release  # noqa: E402
import mpe_trial  # noqa: E402

GIT_ENV = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
           "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid",
           "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_SYSTEM": "/dev/null"}


def directive(text: str, name: str) -> list[str]:
    return [m.group(1).strip() for m in re.finditer(rf"(?m)^{name}=(.*)$", text)]


def git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True,
                          env={**os.environ, **GIT_ENV}).stdout.strip()


class UnitTests(unittest.TestCase):
    def setUp(self) -> None:
        self.text = UNIT.read_text(encoding="utf-8")

    def test_it_runs_only_with_the_flag_and_a_checkout(self) -> None:
        cond = directive(self.text, "ConditionPathExists")
        self.assertIn("/state/mpe/dev-mode", cond)
        self.assertIn("/state/dev/MPE-Module/.git", cond)

    def test_it_binds_the_checkout_over_the_app_tree(self) -> None:
        start = directive(self.text, "ExecStart")
        self.assertEqual(start, ["/usr/bin/mount --bind /state/dev/MPE-Module /opt/mpe/MPE-Module"])
        self.assertEqual(directive(self.text, "Type"), ["oneshot"])
        self.assertEqual(directive(self.text, "RemainAfterExit"), ["yes"])

    def test_it_is_ordered_before_every_unit_that_reads_the_app_tree(self) -> None:
        before = " ".join(directive(self.text, "Before")).split()
        self.assertIn("sysinit.target", before)
        for unit in sorted(CONFIG.glob("*.service")):
            if unit == UNIT:
                continue
            body = unit.read_text(encoding="utf-8")
            if "@MPE_MODULE_REPO@" not in " ".join(directive(body, "Exec.*")):
                continue
            if "DefaultDependencies=no" in body:
                # sysinit.target does not hold these back: they must be named
                self.assertIn(unit.name, before, unit.name)
            else:
                self.assertNotIn("DefaultDependencies=no", body)

    def test_it_is_enabled_and_part_of_the_image(self) -> None:
        text = (REPO / "scripts" / "install-units.sh").read_text(encoding="utf-8")
        body = text.split("ENABLED=(", 1)[1].split("\n)", 1)[0]
        self.assertIn("mpe-dev-mode", [ln.split("#", 1)[0].strip() for ln in body.splitlines()])
        paths = mpe_release.config_unit_paths(CONFIG)
        self.assertIn("etc/systemd/system/mpe-dev-mode.service", paths)
        self.assertIn("etc/systemd/system/sysinit.target.wants/mpe-dev-mode.service", paths)


class Repos(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.origin = self.root / "origin"
        self.origin.mkdir()
        git(self.origin, "init", "-q", "-b", "dev")
        (self.origin / "a.txt").write_text("1")
        self.commit("one")
        self.checkout = self.root / "state" / "dev" / "MPE-Module"
        self.flag = self.root / "state" / "mpe" / "dev-mode"
        self.target = self.root / "opt" / "MPE-Module"
        self.mounts = self.root / "mounts"
        self.mounts.write_text("")
        self.cmdline = self.root / "cmdline"
        self.cmdline.write_text("quiet mpe.slot=a\n")

    def commit(self, msg: str, name: str = "a.txt") -> None:
        (self.origin / name).write_text(msg)
        git(self.origin, "add", "-A")
        git(self.origin, "commit", "-q", "-m", msg)

    def env(self, **extra: str) -> dict:
        return {**os.environ, **GIT_ENV, "MPE_DEV_FLAG": str(self.flag),
                "MPE_DEV_CHECKOUT": str(self.checkout), "MPE_DEV_TARGET": str(self.target),
                "MPE_DEV_MOUNTS": str(self.mounts), "MPE_DEV_CMDLINE": str(self.cmdline),
                "MPE_DEV_REPO_URL": str(self.origin), "MPE_PI_USER": "", **extra}

    def run_sh(self, script: Path, *args: str, stdin=None, **extra: str) -> subprocess.CompletedProcess:
        return subprocess.run(["bash", str(script), *args], capture_output=True, text=True,
                              env=self.env(**extra), timeout=60, stdin=stdin)

    def bind(self) -> None:
        self.mounts.write_text(f"/dev/x {self.target} ext4 rw 0 0\n")


class DevModeScript(Repos):
    def test_on_clones_sets_the_flag_and_status_reports(self) -> None:
        p = self.run_sh(DEV_MODE, "on")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertTrue(self.flag.exists())
        self.assertEqual(git(self.checkout, "rev-parse", "--abbrev-ref", "HEAD"), "dev")
        self.assertIn("Reboot", p.stdout)
        s = self.run_sh(DEV_MODE, "status").stdout
        self.assertIn("flag: on", s)
        self.assertIn(f"checkout: dev {git(self.origin, 'rev-parse', '--short', 'HEAD')}", s)
        self.assertIn("bind: not active", s)
        self.assertIn("reboot to apply", s)
        self.bind()
        self.assertIn("bind: active", self.run_sh(DEV_MODE, "status").stdout)

    def test_on_takes_a_branch_and_updates_an_existing_checkout(self) -> None:
        git(self.origin, "checkout", "-q", "-b", "feat/x")
        self.commit("two", "b.txt")
        git(self.origin, "checkout", "-q", "dev")
        self.assertEqual(self.run_sh(DEV_MODE, "on", "--branch", "feat/x").returncode, 0)
        self.assertEqual(git(self.checkout, "rev-parse", "--abbrev-ref", "HEAD"), "feat/x")
        self.commit("three")
        self.assertEqual(self.run_sh(DEV_MODE, "on").returncode, 0)
        self.assertEqual(git(self.checkout, "rev-parse", "--abbrev-ref", "HEAD"), "dev")
        self.assertEqual((self.checkout / "a.txt").read_text(), "three")

    def test_off_removes_the_flag_and_keeps_the_checkout(self) -> None:
        self.run_sh(DEV_MODE, "on")
        p = self.run_sh(DEV_MODE, "off")
        self.assertEqual(p.returncode, 0)
        self.assertFalse(self.flag.exists())
        self.assertTrue((self.checkout / ".git").is_dir())
        self.assertIn("flag: off", self.run_sh(DEV_MODE, "status").stdout)

    def test_status_needs_no_network_and_no_checkout(self) -> None:
        s = self.run_sh(DEV_MODE, "status", MPE_DEV_REPO_URL="/nonexistent").stdout
        self.assertIn("flag: off", s)
        self.assertIn("checkout: none", s)


class DeployGuard(Repos):
    def guard(self) -> subprocess.CompletedProcess:
        with open(GUARD) as f:
            return subprocess.run(["bash", "-s"], stdin=f, capture_output=True, text=True,
                                  env=self.env(), timeout=60)

    def test_an_image_without_dev_mode_refuses(self) -> None:
        p = self.guard()
        self.assertEqual(p.returncode, 3)
        self.assertIn("This unit runs from its image; turn on dev mode: scripts/dev-mode.sh on", p.stderr)

    def test_dev_mode_set_but_not_applied_refuses(self) -> None:
        self.run_sh(DEV_MODE, "on")
        self.assertEqual(self.guard().returncode, 4)

    def test_in_dev_mode_it_pulls_into_the_checkout(self) -> None:
        self.run_sh(DEV_MODE, "on")
        self.bind()
        self.commit("newer")
        p = self.guard()
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual((self.checkout / "a.txt").read_text(), "newer")

    def test_a_development_checkout_is_left_to_the_plain_pull(self) -> None:
        self.cmdline.write_text("quiet\n")
        self.assertEqual(self.guard().returncode, 20)

    def test_deploy_all_asks_the_guard_before_pulling(self) -> None:
        text = (REPO / "scripts" / "deploy-all.sh").read_text(encoding="utf-8")
        self.assertLess(text.index("dev-deploy-guard.sh"), text.index('git pull" ||'))


class DeployEntryPoint(Repos):
    """dev-mode.sh deploy: the one on-unit entry point the laptop calls."""

    def setUp(self) -> None:
        super().setUp()
        (self.origin / "scripts").mkdir()
        self.gate_ok = True
        self.write_gate(0)
        self.services = self.root / "services.sh"
        self.restarts = self.root / "restarts.log"
        self.services.write_text(f'mpe_restart_core_services() {{ echo restarted "$MPE_MODULE_REPO" >> {self.restarts}; }}\n')
        self.run_sh(DEV_MODE, "on")
        self.bind()

    def write_gate(self, code: int) -> None:
        (self.origin / "scripts" / "ci_gate.py").write_text(
            f"import sys\nprint('gate', sys.argv[1:])\nsys.exit({code})\n")
        self.commit_all("gate")

    def commit_all(self, msg: str) -> None:
        git(self.origin, "add", "-A")
        git(self.origin, "commit", "-q", "--allow-empty", "-m", msg)

    def deploy(self, *args: str, **extra: str) -> subprocess.CompletedProcess:
        return self.run_sh(DEV_MODE, "deploy", *args, MPE_DEV_SERVICES_LIB=str(self.services), **extra)

    def test_dev_mode_off_exits_2(self) -> None:
        self.flag.unlink()
        p = self.deploy()
        self.assertEqual(p.returncode, 2)
        self.assertIn("Dev mode is off: run scripts/dev-mode.sh on", p.stderr)

    def test_a_bad_branch_name_exits_64(self) -> None:
        for bad in ("a b", "x;rm", "$(x)", "", "-x", "a" * 101):
            self.assertEqual(self.deploy("--branch", bad).returncode, 64, bad)
        self.assertFalse(self.restarts.exists())

    def test_local_changes_exit_3(self) -> None:
        (self.checkout / "a.txt").write_text("edited")
        p = self.deploy()
        self.assertEqual(p.returncode, 3)
        self.assertEqual((self.checkout / "a.txt").read_text(), "edited")
        self.assertFalse(self.restarts.exists())

    def test_a_branch_that_cannot_fast_forward_exits_3(self) -> None:
        git(self.checkout, "-c", "user.name=t", "-c", "user.email=t@e.invalid",
            "commit", "-q", "--allow-empty", "-m", "local")
        self.commit("remote")
        self.assertEqual(self.deploy().returncode, 3)
        self.assertFalse(self.restarts.exists())

    def test_happy_path_deploys_restarts_and_prints_the_last_line(self) -> None:
        git(self.origin, "checkout", "-q", "-b", "feat/y")
        self.commit("y")
        git(self.origin, "checkout", "-q", "dev")
        p = self.deploy("--branch", "feat/y")
        self.assertEqual(p.returncode, 0, p.stderr)
        sha = git(self.origin, "rev-parse", "--short", "feat/y")
        self.assertEqual(p.stdout.strip().splitlines()[-1], f"deployed feat/y {sha}")
        self.assertEqual((self.checkout / "a.txt").read_text(), "y")
        self.assertIn(f"restarted {self.target}", self.restarts.read_text())

    def test_the_gate_comes_from_the_target_commit_and_a_red_one_refuses(self) -> None:
        before = git(self.checkout, "rev-parse", "HEAD")
        self.write_gate(1)
        p = self.deploy()
        self.assertEqual(p.returncode, 4)
        self.assertEqual(git(self.checkout, "rev-parse", "HEAD"), before)
        self.assertFalse(self.restarts.exists())

    def test_a_commit_without_the_gate_refuses(self) -> None:
        git(self.origin, "rm", "-q", "scripts/ci_gate.py")
        self.commit_all("no gate")
        self.assertEqual(self.deploy().returncode, 4)

    def test_the_skip_flag_deploys_and_says_so(self) -> None:
        self.write_gate(1)
        p = self.deploy(MPE_DEPLOY_SKIP_CI_GATE="1")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("CI gate SKIPPED", p.stdout)
        self.assertTrue(p.stdout.strip().splitlines()[-1].startswith("deployed dev "))



class NativeSeeding(DeployEntryPoint):
    """The image has no compiler and the binaries are gitignored: dev mode copies
    the image's binary when the checkout's sources match the image's."""

    def setUp(self) -> None:
        super().setUp()
        self.image = self.root / "image"
        img = self.image / "native" / "mpe-x"
        img.mkdir(parents=True)
        (img / "mpe-x.c").write_text("int main(){return 0;}\n")
        (img / "Makefile").write_text("all:\n")
        (img / "mpe-x").write_text("#!/bin/sh\necho image-binary\n")
        (img / "mpe-x").chmod(0o755)
        src = self.origin / "native" / "mpe-x"
        src.mkdir(parents=True)
        (src / "mpe-x.c").write_text("int main(){return 0;}\n")
        (src / "Makefile").write_text("all:\n")
        (self.origin / ".gitignore").write_text("native/mpe-x/mpe-x\n")
        self.commit_all("native")
        self.bin = self.checkout / "native" / "mpe-x" / "mpe-x"

    def deploy(self, *args: str, **extra: str) -> subprocess.CompletedProcess:
        return super().deploy(*args, MPE_DEV_IMAGE_TREE=str(self.image), **extra)

    def test_matching_sources_get_the_image_binary_newer_than_its_sources(self) -> None:
        p = self.deploy()
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(self.bin.read_text(), (self.image / "native/mpe-x/mpe-x").read_text())
        self.assertTrue(os.access(self.bin, os.X_OK))
        self.assertGreaterEqual(self.bin.stat().st_mtime,
                                (self.checkout / "native/mpe-x/mpe-x.c").stat().st_mtime)
        self.assertIn("mpe-x copied from the image", p.stdout)
        self.assertEqual(git(self.checkout, "status", "--porcelain"), "")

    def test_changed_sources_get_no_binary_and_a_reason(self) -> None:
        self.assertEqual(self.deploy().returncode, 0)
        self.assertTrue(self.bin.exists())
        (self.origin / "native/mpe-x/mpe-x.c").write_text("int main(){return 1;}\n")
        self.commit_all("change native")
        p = self.deploy()
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertFalse(self.bin.exists())
        self.assertIn("native/mpe-x differs from the image's", p.stderr)

    def test_on_seeds_too(self) -> None:
        self.bin.unlink(missing_ok=True)
        p = self.run_sh(DEV_MODE, "on", MPE_DEV_IMAGE_TREE=str(self.image))
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertTrue(self.bin.exists())

    def test_no_image_tree_is_not_an_error(self) -> None:
        p = super().deploy(MPE_DEV_IMAGE_TREE=str(self.root / "nowhere"))
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("no image tree", p.stderr)


class DispatchShape(unittest.TestCase):
    def test_the_dispatch_is_one_line_so_a_pull_cannot_rewrite_it_mid_run(self) -> None:
        # The script can be the checkout's own copy (through the bind): bash reads a
        # script as it runs, so the last statement must run everything and exit.
        last = [ln for ln in DEV_MODE.read_text().splitlines() if ln.strip()][-1]
        self.assertEqual(last, 'main "$@"; exit $?')


class UpdateCheckInDevMode(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        t = Path(self._tmp.name)
        (t / "run").mkdir()
        (t / "cmdline").write_text("mpe.slot=a\n")
        (t / "release.json").write_text(json.dumps({"version": "v", "build": 5}))
        (t / "synced").write_text("")
        self.flag = t / "dev-mode"
        self.paths = mpe_check.Paths(
            update_dir=t / "update", run_dir=t / "run", cmdline=t / "cmdline",
            release_json=t / "release.json", proc_stat=t / "stat", synchronized=t / "synced",
            keys_dir=t / "keys", trusted_dir=t / "trusted", tracker=t / "run" / "tr",
            meter=t / "run" / "m", hud=t / "run" / "h", api="http://127.0.0.1:9", repo="x/y",
            dev_flag=self.flag)

    def test_no_request_is_made_and_the_outcome_says_dev_mode(self) -> None:
        self.flag.write_text("")
        with mock.patch("urllib.request.urlopen") as urlopen:
            out = mpe_check.run_check(self.paths, 1000.0, 10.0)
        urlopen.assert_not_called()
        self.assertEqual(out, "dev-mode")
        rec = json.loads((self.paths.run_dir / "update-check.json").read_text())
        self.assertEqual(rec["outcome"], "dev-mode")

    def test_without_the_flag_the_check_goes_on_as_before(self) -> None:
        with mock.patch("urllib.request.urlopen", side_effect=OSError("down")) as urlopen:
            out = mpe_check.run_check(self.paths, 1000.0, 10.0)
        urlopen.assert_called()
        self.assertNotEqual(out, "dev-mode")


class InstallRefused(unittest.TestCase):
    def test_the_installer_refuses_while_dev_mode_is_on(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            state = Path(d)
            (state / "mpe").mkdir()
            (state / "mpe" / "dev-mode").write_text("")
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                rc = mpe_trial.main(["--state-dir", d, "start", "--source", "/nonexistent.mpeu"])
            self.assertEqual(rc, mpe_trial.EXIT_STATE)
            self.assertIn("Turn off dev mode to install updates", err.getvalue())


if __name__ == "__main__":
    unittest.main()
