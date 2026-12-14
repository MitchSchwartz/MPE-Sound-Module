"""Unit tests for shutdown measurement helpers."""

from __future__ import annotations

import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

from patch_browser.shutdown_trace import (
    begin_shutdown_session,
    log_shutdown_event,
    reset_shutdown_session,
    shutdown_splash_disabled,
)
from scripts import shutdown_measure as sm


class ShutdownTraceTests(unittest.TestCase):
    def test_log_shutdown_event_writes_jsonl(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "trace.jsonl"
            with mock.patch("patch_browser.shutdown_trace.TRACE_PATH", path):
                reset_shutdown_session()
                log_shutdown_event("test_event", foo="bar")
            lines = path.read_text(encoding="utf-8").strip().splitlines()
            self.assertEqual(len(lines), 1)
            row = json.loads(lines[0])
            self.assertEqual(row["event"], "test_event")
            self.assertEqual(row["foo"], "bar")
            self.assertIn("ts_epoch", row)

    def test_elapsed_s_after_session_begin(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "trace.jsonl"
            with mock.patch("patch_browser.shutdown_trace.TRACE_PATH", path):
                reset_shutdown_session()
                begin_shutdown_session("test")
                log_shutdown_event("step_two")
            rows = [json.loads(line) for line in path.read_text().splitlines()]
            self.assertEqual(rows[0]["event"], "shutdown_session_begin")
            self.assertIn("elapsed_s", rows[0])
            self.assertEqual(rows[0]["elapsed_s"], 0.0)
            self.assertIn("elapsed_s", rows[1])

    def test_shutdown_splash_disabled_env(self) -> None:
        with mock.patch.dict("os.environ", {"MPE_SHUTDOWN_SKIP_SPLASH": "1"}):
            self.assertTrue(shutdown_splash_disabled())
        with mock.patch.dict("os.environ", {}, clear=True):
            self.assertFalse(shutdown_splash_disabled())


REPO = Path(__file__).resolve().parents[1]


def _resolve_in_child(env: dict) -> dict:
    """Import shutdown_trace fresh under ``env`` and report where it writes."""
    import os
    import subprocess
    import sys

    code = (
        "import json, sys; sys.path.insert(0, sys.argv[1]);"
        "from patch_browser import shutdown_trace as t;"
        "print(json.dumps({'trace': str(t.TRACE_PATH), 'marker': str(t.MARKER_PATH)}))"
    )
    base = {k: v for k, v in os.environ.items()
            if k not in ("MPE_STATE_DIR", "MPE_SHUTDOWN_TRACE_PATH")}
    out = subprocess.run([sys.executable, "-c", code, str(REPO)], env={**base, **env},
                         capture_output=True, text=True, timeout=30, check=True)
    return json.loads(out.stdout)


class ShutdownTraceLivesOutsideTheCodeTree(unittest.TestCase):
    """It was ``$REPO/logs/shutdown-trace.jsonl``; an image mounts the code read-only."""

    def test_default_is_the_state_dir_not_the_repo(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            got = _resolve_in_child({"HOME": tmp})
        trace = Path(got["trace"])
        self.assertEqual(trace, Path(tmp) / ".mpe" / "state" / "logs" / "shutdown-trace.jsonl")
        self.assertNotIn(str(REPO), got["trace"])
        self.assertNotIn(str(REPO), got["marker"])
        self.assertEqual(Path(got["marker"]).parent, trace.parent)

    def test_mpe_state_dir_moves_it(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            got = _resolve_in_child({"MPE_STATE_DIR": f"{tmp}/st"})
        self.assertEqual(got["trace"], f"{tmp}/st/logs/shutdown-trace.jsonl")

    def test_size_cap_keeps_two_files_at_most(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "trace.jsonl"
            with mock.patch("patch_browser.shutdown_trace.TRACE_PATH", path), \
                    mock.patch.dict("os.environ", {"MPE_SHUTDOWN_TRACE_MAX_BYTES": "4096"}):
                reset_shutdown_session()
                for i in range(200):
                    log_shutdown_event("filler", n=i, pad="x" * 40)
            names = sorted(p.name for p in Path(tmp).iterdir())
            self.assertEqual(names, ["trace.jsonl", "trace.jsonl.1"])
            self.assertLess(path.stat().st_size, 4096 + 200)
            last = json.loads(path.read_text().splitlines()[-1])
            self.assertEqual(last["n"], 199)


class ShutdownMeasureParserTests(unittest.TestCase):
    def test_build_stop_spans_computes_duration(self) -> None:
        t0 = datetime(2026, 8, 2, 16, 0, 0)
        t1 = datetime(2026, 8, 2, 16, 0, 12)
        lines = [
            sm.JournalLine(t0, "surge-xt-cli.service", "Stopping Surge XT CLI Synthesizer (Headless)..."),
            sm.JournalLine(t1, "surge-xt-cli.service", "Stopped Surge XT CLI Synthesizer (Headless)."),
        ]
        spans = sm._build_stop_spans(lines)
        self.assertEqual(len(spans), 1)
        self.assertAlmostEqual(spans[0].duration_s or 0.0, 12.0)

    def test_build_stop_spans_records_timeout_note(self) -> None:
        t0 = datetime(2026, 8, 2, 16, 0, 0)
        lines = [
            sm.JournalLine(t0, "touch-patch-browser.service", "Stopping Touch Patch Browser UI..."),
            sm.JournalLine(
                datetime(2026, 8, 2, 16, 0, 10),
                "touch-patch-browser.service",
                "touch-patch-browser.service: Timed out stopping.",
            ),
        ]
        spans = sm._build_stop_spans(lines)
        self.assertEqual(len(spans), 1)
        self.assertTrue(any("Timed out" in n for n in spans[0].notes))


if __name__ == "__main__":
    unittest.main()
