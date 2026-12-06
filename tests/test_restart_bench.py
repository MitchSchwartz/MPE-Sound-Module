"""Tests for the restart bench result reader (#112)."""

from __future__ import annotations

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from patch_browser.restart_bench import FRESH_WINDOW_S, read_result

OK_RESULT = """started=1000
unit.mpe-pressure-remap=ok
unit.mpe-jackd=ok
unit.surge-xt-cli=ok
patch_reload=delegated-to-browser-startup
finished=1011
result=ok
"""

PARTIAL_RESULT = """started=1000
unit.mpe-pressure-remap=ok
unit.no-such-unit=restart-failed
unit.surge-watchdog=ok
patch_reload=delegated-to-browser-startup
finished=1001
result=partial
"""

# The sequence writes as it goes, so this is a reachable state: it was
# interrupted by the very failure it was trying to repair.
HALF_WRITTEN = """started=1000
unit.mpe-pressure-remap=ok
unit.mpe-jackd=ok
"""


class RestartBenchResultTests(unittest.TestCase):
    def _write(self, text: str) -> Path:
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = Path(tmp.name) / "restart-bench.result"
        path.write_text(text, encoding="utf-8")
        return path

    def test_ok_result(self) -> None:
        res = read_result(self._write(OK_RESULT))
        assert res is not None
        self.assertTrue(res.complete)
        self.assertEqual(res.result, "ok")
        self.assertEqual(res.failed_units, [])
        self.assertEqual(res.summary(), "Everything restarted")

    def test_partial_names_the_failed_unit(self) -> None:
        """A summary that says only 'partial' is useless while something is broken."""
        res = read_result(self._write(PARTIAL_RESULT))
        assert res is not None
        self.assertEqual(res.result, "partial")
        self.assertEqual(res.failed_units, ["no-such-unit"])
        self.assertIn("no-such-unit", res.summary())

    def test_half_written_is_not_complete(self) -> None:
        res = read_result(self._write(HALF_WRITTEN))
        assert res is not None
        self.assertFalse(res.complete)
        self.assertIn("did not finish", res.summary())

    def test_missing_file_returns_none(self) -> None:
        res = read_result(Path("/nonexistent/restart-bench.result"))
        self.assertIsNone(res)

    def test_empty_file_returns_none(self) -> None:
        self.assertIsNone(read_result(self._write("   \n")))

    def test_malformed_lines_are_skipped(self) -> None:
        res = read_result(self._write("garbage\nstarted=1\nresult=ok\nfinished=2\n"))
        assert res is not None
        self.assertTrue(res.complete)

    def test_non_numeric_timestamps_do_not_raise(self) -> None:
        res = read_result(self._write("started=abc\nfinished=xyz\nresult=ok\n"))
        assert res is not None
        self.assertFalse(res.complete)

    def test_freshness_window(self) -> None:
        res = read_result(self._write(OK_RESULT))
        assert res is not None
        self.assertTrue(res.is_fresh(res.finished + 1))
        self.assertFalse(res.is_fresh(res.finished + FRESH_WINDOW_S + 1))

    def test_stale_result_is_not_fresh(self) -> None:
        """A reboot hours later must not resurrect an old toast."""
        res = read_result(self._write(OK_RESULT))
        assert res is not None
        self.assertFalse(res.is_fresh(res.finished + 86_400))

    def test_multiple_failures_are_counted(self) -> None:
        res = read_result(
            self._write(
                "started=1\nunit.a=restart-failed\nunit.b=not-ready\n"
                "unit.c=ok\nfinished=2\nresult=partial\n"
            )
        )
        assert res is not None
        self.assertEqual(res.failed_units, ["a", "b"])
        self.assertIn("2 services", res.summary())


if __name__ == "__main__":
    unittest.main()


class TestStrayReapReporting(unittest.TestCase):
    """The reap line explains a wedge nothing else surfaces (2026-08-26)."""

    def _read(self, body: str):
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "r"
            p.write_text(body, encoding="utf-8")
            return read_result(p)

    _OK = "started=100\nunit.mpe-jackd=ok\nfinished=110\nresult=ok\n"

    def test_no_stray_is_not_mentioned(self) -> None:
        r = self._read(self._OK.replace("started=", "reap.sooperlooper=none\nstarted="))
        self.assertEqual(r.reap_sooperlooper, "none")
        self.assertEqual(r.summary(), "Everything restarted")

    def test_reaped_stray_is_surfaced(self) -> None:
        r = self._read(self._OK.replace("started=", "reap.sooperlooper=reaped-1\nstarted="))
        self.assertIn("stray looper", r.summary())

    def test_failed_reap_does_not_claim_success(self) -> None:
        body = "reap.sooperlooper=failed\nstarted=100\nfinished=110\nresult=partial\n"
        r = self._read(body)
        self.assertEqual(r.reap_sooperlooper, "failed")
        self.assertNotEqual(r.summary(), "Everything restarted")

    def test_absent_key_defaults_empty(self) -> None:
        r = self._read(self._OK)
        self.assertEqual(r.reap_sooperlooper, "")
        self.assertEqual(r.summary(), "Everything restarted")


# --- the sequence skips an engine the owner switched off -----------------------------

import os
import shutil
import stat
import subprocess
import tempfile

REPO = Path(__file__).resolve().parents[1]
BENCH = REPO / "scripts" / "restart-bench.sh"


class OffEngineIsNotAFailure(unittest.TestCase):
    """The bench restarted mpe-sooperlooper unconditionally. With the looper off the unit's
    gate skips it, `is-active` says inactive, and the toast named the looper as broken."""

    def setUp(self) -> None:
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        self.bin = self.dir / "bin"
        self.bin.mkdir()
        self.calls = self.dir / "systemctl.calls"
        for name, body in {
            "systemctl": f'#!/bin/sh\necho "$@" >> "{self.calls}"\nexit 0\n',
            "sudo": '#!/bin/sh\nif [ "$1" = -n ]; then shift; fi\nexec "$@"\n',
            "pgrep": "#!/bin/sh\nexit 1\n",
        }.items():
            (self.bin / name).write_text(body)
            (self.bin / name).chmod(0o755 | stat.S_IXUSR)
        self.home = self.dir / "appliance-home"
        self.home.mkdir()
        self.result = self.dir / "result"

    def run_bench(self, units: str, switch: str | None):
        if switch is not None:
            (self.home / ".patch_browser_engines_off").write_text(switch)
        env = {
            "PATH": f"{self.bin}:{os.environ['PATH']}",
            "HOME": str(self.dir / "root-home"),  # a root unit's home, not the appliance user's
            "MPE_HOME": str(self.home),
            "MPE_RUN_DIR": str(self.dir),
            "MPE_RESTART_BENCH_UNITS": units,
            "MPE_RESTART_BENCH_RESULT": str(self.result),
            "MPE_RESTART_BENCH_LOCK": str(self.dir / "lock"),
        }
        return subprocess.run(["bash", str(BENCH)], env=env, capture_output=True, text=True, timeout=60)

    def test_an_off_looper_is_not_restarted_and_is_not_a_failure(self) -> None:
        r = self.run_bench("fake-a:active mpe-sooperlooper:engine:looper", "looper=off\n")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        res = read_result(self.result)
        assert res is not None
        self.assertEqual(res.units["mpe-sooperlooper"], "off")
        self.assertEqual(res.result, "ok")
        self.assertEqual(res.failed_units, [])
        self.assertEqual(res.summary(), "Everything restarted")
        self.assertNotIn("mpe-sooperlooper", self.calls.read_text(), "an off engine must not be restarted")
        self.assertIn("fake-a.service", self.calls.read_text(), "control: the other units still restart")

    def test_a_looper_that_should_run_is_restarted(self) -> None:
        r = self.run_bench("fake-a:active mpe-sooperlooper:engine:looper", "looper=on\n")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        res = read_result(self.result)
        assert res is not None
        self.assertEqual(res.units["mpe-sooperlooper"], "ok")
        self.assertIn("mpe-sooperlooper.service", self.calls.read_text())

    def test_no_owner_choice_means_the_default_off(self) -> None:
        self.run_bench("mpe-sooperlooper:engine:looper", None)
        res = read_result(self.result)
        assert res is not None
        self.assertEqual(res.units["mpe-sooperlooper"], "off")

    def test_off_is_not_counted_as_failed(self) -> None:
        res = read_result(self._write_result("unit.mpe-sooperlooper=off\nunit.a=ok\nfinished=2\nresult=ok\nstarted=1\n"))
        assert res is not None
        self.assertEqual(res.failed_units, [])

    def _write_result(self, text: str) -> Path:
        path = self.dir / "r2"
        path.write_text(text)
        return path
