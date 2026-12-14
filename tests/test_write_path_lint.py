"""scripts/lib/write_path_lint.py: persistent writes stay out of the code tree.

Phase 0.3 of the update plan. The lint is pointed at patch_browser/ and every
scripts/*.py (discovered, not listed). It found one module on dev, the
shutdown trace appending to $REPO/logs/, which 0.1 moved to MPE_STATE_DIR.
"""

from __future__ import annotations

import subprocess
import sys
import textwrap
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "scripts" / "lib"))

import write_path_lint as wpl  # noqa: E402

#: Writes into the code tree or an absolute path that are legitimate, each with
#: its reason, keyed by (module, line text) so an edit elsewhere cannot rot it.
#: After 0.1 nothing the appliance runs writes beside its code; /state itself
#: is the one absolute place a root boot helper may mark.
ALLOWED: dict[tuple[str, str], str] = {
    ("scripts/state/mpe_state_grow.py", "STAMP.parent.mkdir(parents=True, exist_ok=True)"):
        "first-boot grow stamp on /state (root oneshot, task 2.2)",
    ("scripts/state/mpe_state_grow.py", 'STAMP.write_text("ok\\n")'):
        "first-boot grow stamp on /state (root oneshot, task 2.2)",
}


def _lint(src: str) -> list[tuple[int, str]]:
    return [(f.line, f.origin) for f in wpl.lint_source(textwrap.dedent(src))]


class TheTreeIsClean(unittest.TestCase):
    def test_no_persistent_write_outside_home_run_dir_or_etc_mpe(self) -> None:
        findings = [
            f for f in wpl.lint_modules()
            if not any(f.path == mod and text in (REPO / f.path).read_text().splitlines()[f.line - 1]
                       for (mod, text) in ALLOWED)
        ]
        self.assertEqual(
            [f"{f.path}:{f.line}: {f.origin} <- {f.detail}" for f in findings], [],
            "write under Path.home(), run_dir() or /etc/mpe, or add an ALLOWED entry with the reason",
        )

    def test_scope_is_discovered(self) -> None:
        mods = wpl.discover_modules()
        for rel in ("patch_browser/shutdown_trace.py", "patch_browser/midi_clock.py",
                    "scripts/midi-clock-in.py", "scripts/sooperlooper/sl-watchdog.py"):
            self.assertIn(rel, mods)
        self.assertGreater(len(mods), 200)

    def test_it_would_have_caught_the_old_shutdown_trace(self) -> None:
        old = subprocess.run(
            ["git", "-C", str(REPO), "show", "9240e43f:patch_browser/shutdown_trace.py"],
            capture_output=True, text=True,
        )
        if old.returncode != 0:
            self.skipTest("history not available (shallow clone)")
        found = wpl.lint_source(old.stdout, path="shutdown_trace.py")
        self.assertEqual({f.origin for f in found}, {"code"})
        self.assertEqual({f.detail for f in found}, {"mkdir", "Path.open"})


class PositiveControls(unittest.TestCase):
    """Each shape the lint claims to see, forced: a lint that finds nothing
    must be shown to be able to find something."""

    def test_code_tree_writes_are_flagged(self) -> None:
        src = """
        import os, shutil, tempfile
        from pathlib import Path
        REPO_ROOT = Path(__file__).resolve().parent.parent
        LOG = REPO_ROOT / "logs" / "x.jsonl"
        def a():
            LOG.parent.mkdir(parents=True, exist_ok=True)
            with LOG.open("a") as fh:
                fh.write("x")
        def b():
            (REPO_ROOT / "state.json").write_text("{}")
            open(str(REPO_ROOT / "y"), "w").close()
            os.replace("/tmp/t", REPO_ROOT / "z")
            shutil.copy2("/tmp/t", REPO_ROOT / "native" / "bin")
            tempfile.mkstemp(dir=REPO_ROOT)
            atomic_write_json(REPO_ROOT / "s.json", {})
            os.makedirs(os.path.join(REPO_ROOT, "d"))
        """
        found = _lint(src)
        self.assertEqual(len(found), 9, found)
        self.assertEqual({o for _, o in found}, {"code"})

    def test_other_absolute_paths_are_flagged(self) -> None:
        found = _lint("""
        from pathlib import Path
        Path("/var/lib/mpe/stamp").write_text("1")
        open("/opt/mpe/x", "a")
        """)
        self.assertEqual([o for _, o in found], ["abs", "abs"])

    def test_env_override_is_judged_by_its_default(self) -> None:
        found = _lint("""
        import os
        from pathlib import Path
        P = Path(os.environ.get("X_PATH", str(Path(__file__).parent / "logs" / "t")))
        P.write_text("x")
        """)
        self.assertEqual([o for _, o in found], ["code"])


class NegativeControls(unittest.TestCase):
    def test_allowed_roots_pass(self) -> None:
        self.assertEqual(_lint("""
        import os
        from pathlib import Path
        from patch_browser.mpe_run_dir import run_dir
        Path.home().joinpath(".x.json").write_text("{}")
        (Path.home() / ".patch_browser_fx.json").write_text("{}")
        (run_dir() / "poly-state.json").write_text("{}")
        Path("/run/mpe/engine.state").write_text("x")
        Path("/tmp/mpe/log").mkdir(parents=True)
        Path("/etc/mpe/mpe.env.pending").write_text("x")
        open(os.path.expanduser("~/surge-cli-calibration.log"), "a")
        """), [])

    def test_reads_and_unknown_targets_pass(self) -> None:
        self.assertEqual(_lint("""
        from pathlib import Path
        REPO = Path(__file__).resolve().parent
        data = (REPO / "config" / "x.json").read_text()
        with open(REPO / "config" / "y.json") as fh:
            fh.read()
        with (REPO / "z").open("r") as fh:
            fh.read()
        def save(path):
            path.write_text("x")        # caller's choice: unknown
        "a/b".replace("a", "b")         # str.replace, not Path.replace
        """), [])

    def test_a_parameter_shadows_a_module_name(self) -> None:
        self.assertEqual(_lint("""
        from pathlib import Path
        path = Path(__file__).parent / "logs"
        def f(path):
            path.mkdir()
        """), [])


if __name__ == "__main__":
    unittest.main()
