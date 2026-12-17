"""The code root is relocatable: nothing the appliance runs assumes /home/pi.

Phase 0.2 of the update plan. In an image the code lives at /opt/mpe/MPE-Module
and Surge at /opt/mpe/surge, read-only, owned by root. A literal /home/pi or
~/MPE-Module in anything a unit runs is a path that will not exist there, and a
start script that compiles into native/ will fail halfway on a read-only tree.
"""

from __future__ import annotations

import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]

BANNED = re.compile(
    r"/home/pi\b"
    r"|~/MPE-Module"
    r"|\$HOME/MPE-Module|\$\{HOME\}/MPE-Module"
    r"|home\(\)\s*/\s*[\"']MPE-Module[\"']"
)

#: Literals that are legitimate, each with the reason. Keyed by (file, the
#: offending text on that line); a line number would rot on the next edit.
ALLOWED: dict[tuple[str, str], str] = {
    ("scripts/lib/paths.sh", "printf '%s' '${MPE_MODULE_REPO:-$HOME/MPE-Module}'"):
        "laptop side: the remote default for an existing Pi clone, expanded on the Pi "
        "(single-quoted, so it is the Pi's $HOME and the Pi's MPE_MODULE_REPO)",
    ("scripts/configure-pi-paths.sh", "mpe_pi_ssh 'cd \"${MPE_MODULE_REPO:-$HOME/MPE-Module}\""):
        "laptop side (`configure-pi-paths.sh` without --local): the same remote default",
}

#: Not reachable from a unit, but run on the appliance to report what it runs.
EXTRA_APPLIANCE_SCRIPTS = ("scripts/deployed-version.sh",)

_UNIT_REF = re.compile(r"@(MPE_MODULE_REPO|MPE_SCRIPTS_DIR)@/([\w./-]+\.(?:sh|py))")
_SCRIPT_TOKEN = re.compile(r"[\w.-]+\.(?:sh|py)\b")


def _is_comment(line: str) -> bool:
    return line.lstrip().startswith("#")


def unit_invoked_scripts() -> list[str]:
    """Every script a shipped unit runs, then everything those mention by name
    outside a comment (sourced libs, helpers they call), transitively. Generous on
    purpose: a false inclusion costs an allowlist entry, a miss costs a boot."""
    by_name = {p.name: p.relative_to(REPO).as_posix()
               for p in (REPO / "scripts").rglob("*") if p.suffix in (".sh", ".py")}
    queue: list[str] = []
    for unit in sorted((REPO / "config").glob("*.service")):
        for var, rel in _UNIT_REF.findall(unit.read_text()):
            if var == "MPE_SCRIPTS_DIR":
                rel = f"scripts/{rel}"
            queue.append(rel)
    seen: set[str] = set()
    while queue:
        rel = queue.pop()
        if rel in seen or not (REPO / rel).is_file():
            continue
        seen.add(rel)
        for line in (REPO / rel).read_text(errors="replace").splitlines():
            if _is_comment(line):
                continue
            for token in _SCRIPT_TOKEN.findall(line):
                if token in by_name:
                    queue.append(by_name[token])
    return sorted(seen)


def lint_scope() -> list[str]:
    scope = set(unit_invoked_scripts()) | set(EXTRA_APPLIANCE_SCRIPTS)
    scope |= {p.relative_to(REPO).as_posix() for p in (REPO / "patch_browser").rglob("*.py")}
    scope |= {p.relative_to(REPO).as_posix() for p in (REPO / "scripts" / "sooperlooper").glob("*.py")}
    return sorted(scope)


def find_hardcoded_home_paths() -> list[str]:
    hits: list[str] = []
    for rel in lint_scope():
        for n, line in enumerate((REPO / rel).read_text(errors="replace").splitlines(), 1):
            if _is_comment(line) or not BANNED.search(line):
                continue
            if any(rel == f and text in line for (f, text) in ALLOWED):
                continue
            hits.append(f"{rel}:{n}: {line.strip()}")
    return hits


class NoHardCodedHomePaths(unittest.TestCase):
    def test_scope_is_discovered_not_listed(self) -> None:
        scope = unit_invoked_scripts()
        # Known members: if these vanish, discovery broke, not the tree.
        for rel in ("scripts/start-surge-cli.sh", "scripts/lib/paths.sh",
                    "scripts/surge-watchdog.sh", "scripts/midi-clock-in.py",
                    "scripts/sooperlooper/sl-watchdog.py"):
            self.assertIn(rel, scope)

    def test_no_home_pi_or_home_checkout_literals(self) -> None:
        self.assertEqual(find_hardcoded_home_paths(), [],
                         "use MPE_MODULE_REPO / MPE_SURGE_ROOT / the paths helpers, "
                         "or add an ALLOWED entry with the reason")

    def test_every_allowlist_entry_still_matches(self) -> None:
        for (rel, text), why in ALLOWED.items():
            body = (REPO / rel).read_text()
            self.assertIn(text, body, f"stale ALLOWED entry ({why})")

    def test_lint_catches_what_it_is_for(self) -> None:
        for bad in ('REPO="${MPE_MODULE_REPO:-/home/pi/MPE-Module}"',
                    "cd ~/MPE-Module && make", 'X="$HOME/MPE-Module/x"',
                    'p = Path.home() / "MPE-Module"'):
            self.assertTrue(BANNED.search(bad), bad)
        self.assertFalse(BANNED.search('REPO="${MPE_MODULE_REPO:-$(dirname "$0")/..}"'))


class DeployedVersionFindsItsOwnCheckout(unittest.TestCase):
    """Without MPE_MODULE_REPO it reported "no repo at /home/pi/MPE-Module" on any
    unit whose user is not `pi`, or whose code is not in the home dir."""

    def test_default_repo_is_the_checkout_it_runs_from(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "opt" / "mpe" / "MPE-Module"
            (repo / "scripts" / "lib").mkdir(parents=True)
            shutil.copy2(REPO / "scripts" / "deployed-version.sh", repo / "scripts")
            subprocess.run(["git", "init", "-q", str(repo)], check=True)
            subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t",
                            "commit", "-q", "--allow-empty", "-m", "x"], check=True)
            bin_dir = Path(tmp) / "bin"
            bin_dir.mkdir()
            (bin_dir / "systemctl").write_text("#!/bin/sh\ncase \"$1\" in is-active) echo active;; esac\n")
            (bin_dir / "systemctl").chmod(0o755)
            env = {k: v for k, v in os.environ.items() if k != "MPE_MODULE_REPO"}
            env.update({"PATH": f"{bin_dir}:{env['PATH']}", "MPE_UNITS": "x",
                        "HOME": str(Path(tmp) / "home")})
            out = subprocess.run(["bash", str(repo / "scripts" / "deployed-version.sh")],
                                 env=env, capture_output=True, text=True, timeout=30)
            self.assertIn(f"repo:   {repo}", out.stdout, out.stderr)
            self.assertNotIn("no repo at", out.stderr)


class StartScriptsDoNotCompileIntoAReadOnlyTree(unittest.TestCase):
    """Build-if-missing stays on a writable checkout; a read-only tree fails loudly
    without running the builder."""

    def _tree(self, tmp: Path, name: str, start: str) -> tuple[Path, Path]:
        repo = tmp / "repo"
        shutil.copytree(REPO / "scripts" / "lib", repo / "scripts" / "lib")
        shutil.copy2(REPO / "scripts" / start, repo / "scripts" / start)
        builder = repo / "scripts" / f"build-{name}.sh"
        marker = tmp / "builder-ran"
        builder.write_text(
            "#!/bin/bash\n"
            f"touch '{marker}'\n"
            f"printf '#!/bin/sh\\nexit 0\\n' > '{repo}/native/{name}/{name}'\n"
            f"chmod +x '{repo}/native/{name}/{name}'\n"
        )
        builder.chmod(0o755)
        (repo / "native" / name).mkdir(parents=True)
        return repo, marker

    def _run(self, repo: Path, start: str, env_extra: dict) -> subprocess.CompletedProcess:
        env = dict(os.environ, MPE_ENV_FILE="", MPE_MODULE_REPO=str(repo),
                   MPE_RUN_DIR=str(repo.parent / "run"), **env_extra)
        return subprocess.run(["bash", str(repo / "scripts" / start)], env=env,
                              capture_output=True, text=True, timeout=30)

    def _check(self, name: str, start: str, env_extra: dict) -> None:
        if os.geteuid() == 0:
            self.skipTest("root can write a 0555 directory")
        with tempfile.TemporaryDirectory() as tmp:
            repo, marker = self._tree(Path(tmp), name, start)
            native = repo / "native" / name
            native.chmod(0o555)
            try:
                p = self._run(repo, start, env_extra)
            finally:
                native.chmod(0o755)
            self.assertNotEqual(p.returncode, 0, p.stdout + p.stderr)
            self.assertIn("not writable", p.stderr)
            self.assertFalse(marker.exists(), "the builder must not run on a read-only tree")

        with tempfile.TemporaryDirectory() as tmp:
            repo, marker = self._tree(Path(tmp), name, start)
            self._run(repo, start, env_extra)
            self.assertTrue(marker.exists(), "a writable tree still builds a missing binary")

    def test_peak_meter(self) -> None:
        self._check("mpe-peak-meter", "start-mpe-peak-meter.sh", {"MPE_PEAK_METER": "1"})

    def test_live_monitor(self) -> None:
        self._check("mpe-live-monitor", "start-mpe-live-monitor.sh", {"MPE_LIVE_MONITOR": "1"})

    def test_fx_host(self) -> None:
        self._check("mpe-fx-host", "start-mpe-fx-host.sh", {"MPE_FX_HOST": "1"})


class BuildApplianceLeavesTheRepoEnvAlone(unittest.TestCase):
    """build-appliance.sh appended MPE_UI_MODE=touch to the repo's config/mpe.env,
    which paths.sh then sources over the appliance's own /etc/mpe/mpe.env."""

    def test_no_write_to_repo_config_env(self) -> None:
        body = (REPO / "scripts" / "image" / "build-appliance.sh").read_text()
        code = [line for line in body.splitlines() if not _is_comment(line)]
        self.assertFalse([line for line in code if re.search(r">>?\s*config/mpe\.env", line)])
        self.assertTrue([line for line in code if "MPE_UI_MODE" in line and "/etc/mpe/mpe.env" in line])


class SurgeRootIsHonoured(unittest.TestCase):
    def test_patch_scanner_follows_mpe_surge_root(self) -> None:
        code = ("import sys; sys.path.insert(0, sys.argv[1]);"
                "from patch_browser import patch_scanner as p;"
                "print(p.SURGE_PATCH_DIRS[0]); print(p.SURGE_PATCH_DIRS[1])")
        env = {k: v for k, v in os.environ.items() if k != "MPE_SURGE_RESOURCES"}
        env["MPE_SURGE_ROOT"] = "/opt/mpe/surge"
        out = subprocess.run([sys.executable, "-c", code, str(REPO)], env=env,
                             capture_output=True, text=True, timeout=30, check=True)
        self.assertEqual(out.stdout.splitlines(), [
            "/opt/mpe/surge/resources/data/patches_factory",
            "/opt/mpe/surge/resources/data/patches_3rdparty",
        ])


if __name__ == "__main__":
    unittest.main()
