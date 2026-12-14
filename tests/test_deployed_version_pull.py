"""deployed-version.sh after a fast-forward pull, and the unit list it checks.

Found 2026-12-14 on the Pi 5: a deploy (`git pull` on the same branch) left
eight units on day-old code and deployed-version.sh still said OK. Two causes:
the reference time was the mtime of .git/HEAD, which a pull on the same branch
never touches, and the unit list stopped at jackd, the engines, the UI and the
peak meter. Both tests here fail on the script as it was.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True,
                   capture_output=True, text=True)


class StaleAfterFastForwardPull(unittest.TestCase):
    def test_unit_started_before_the_pull_reads_stale(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            (repo / "scripts" / "lib").mkdir(parents=True)
            shutil.copy2(REPO / "scripts" / "deployed-version.sh", repo / "scripts")
            for lib in (REPO / "scripts" / "lib").glob("*.sh"):
                shutil.copy2(lib, repo / "scripts" / "lib")
            _git(repo, "init", "-q", "-b", "dev")
            _git(repo, "-c", "user.email=t@example.invalid", "-c", "user.name=t",
                 "add", "-A")
            _git(repo, "-c", "user.email=t@example.invalid", "-c", "user.name=t",
                 "commit", "-q", "-m", "a")
            # The branch was checked out long ago ...
            old = time.time() - 86400
            os.utime(repo / ".git" / "HEAD", (old, old))
            # ... the unit started an hour ago ...
            started = time.strftime("%a %Y-%m-%d %H:%M:%S",
                                    time.localtime(time.time() - 3600))
            # ... and now a pull fast-forwards the branch (HEAD file untouched).
            (repo / "new.txt").write_text("b\n")
            _git(repo, "-c", "user.email=t@example.invalid", "-c", "user.name=t",
                 "add", "new.txt")
            _git(repo, "-c", "user.email=t@example.invalid", "-c", "user.name=t",
                 "commit", "-q", "-m", "b")
            self.assertLess(os.stat(repo / ".git" / "HEAD").st_mtime, time.time() - 3600)

            bin_dir = Path(tmp) / "bin"
            bin_dir.mkdir()
            (bin_dir / "systemctl").write_text(
                "#!/bin/sh\n"
                "case \"$1\" in\n"
                "  is-active) echo active;;\n"
                f"  show) echo '{started}';;\n"
                "esac\n")
            (bin_dir / "systemctl").chmod(0o755)
            env = dict(os.environ, PATH=f"{bin_dir}:{os.environ['PATH']}",
                       MPE_UNITS="mpe-pressure-remap", MPE_MODULE_REPO=str(repo))
            out = subprocess.run(["bash", str(repo / "scripts" / "deployed-version.sh")],
                                 cwd=repo, env=env, capture_output=True, text=True)
            self.assertIn("STALE", out.stdout, out.stdout + out.stderr)
            self.assertEqual(out.returncode, 1, out.stdout + out.stderr)


class LongRunningRepoUnits(unittest.TestCase):
    def _units(self, files: dict[str, str]) -> list[str]:
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / "config"
            config.mkdir()
            for name, body in files.items():
                (config / name).write_text(body)
            out = subprocess.run(
                ["bash", "-c", f"source '{REPO}/scripts/lib/units-health.sh'; "
                               f"mpe_repo_long_running_units '{tmp}'"],
                capture_output=True, text=True, check=True)
            return out.stdout.split()

    def test_long_running_in_setup_and_animations_out(self) -> None:
        units = self._units({
            "mpe-pressure-remap.service": "[Service]\nType=simple\n",
            "surge-xt-cli.service": "[Service]\nType=forking\n",
            "midi-clock-in.service": "[Service]\nExecStart=/bin/true\n",
            "usb-audio-gadget.service": "[Service]\nType=oneshot\n",
            "touch-boot-animation.service": "[Service]\nType=simple\n",
            "mpe-shutdown-splash.service": "[Service]\nType=simple\n",
        })
        self.assertEqual(sorted(units),
                         ["midi-clock-in", "mpe-pressure-remap", "surge-xt-cli"])

    def test_the_shipped_list_covers_the_units_a_deploy_missed(self) -> None:
        out = subprocess.run(
            ["bash", "-c", f"source '{REPO}/scripts/lib/units-health.sh'; "
                           f"mpe_repo_long_running_units '{REPO}'"],
            capture_output=True, text=True, check=True).stdout.split()
        for unit in ("mpe-pressure-remap", "surge-poly-governor", "midi-clock-in",
                     "sl-watchdog", "surge-watchdog", "mpe-fx-host", "mpe-sampler"):
            self.assertIn(unit, out)
        for unit in ("usb-audio-gadget", "mpe-cpu-governor", "mpe-restart-bench"):
            self.assertNotIn(unit, out)


class SurgeIsRequired(unittest.TestCase):
    def test_a_failed_surge_is_listed(self) -> None:
        # systemctl says every unit is inactive: the running-units sweep adds
        # nothing, so only the required list can carry Surge.
        with tempfile.TemporaryDirectory() as tmp:
            bin_dir = Path(tmp)
            (bin_dir / "systemctl").write_text("#!/bin/sh\nexit 3\n")
            (bin_dir / "systemctl").chmod(0o755)
            env = dict(os.environ, PATH=f"{bin_dir}:{os.environ['PATH']}")
            env.pop("MPE_UNITS", None)
            out = subprocess.run(
                ["bash", "-c", f"source '{REPO}/scripts/lib/units-health.sh'; "
                               f"mpe_units_health_units '{REPO}'"],
                env=env, capture_output=True, text=True, check=True).stdout.split()
            self.assertIn("surge-xt-cli", out)


if __name__ == "__main__":
    unittest.main()
