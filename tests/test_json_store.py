"""Tests for atomic JSON store helpers."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from patch_browser.json_store import atomic_write_json, read_json_dict


class JsonStoreTests(unittest.TestCase):
    def test_round_trip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "state.json"
            payload = {"alpha": {"gain_db": 1.5}, "beta": {"enabled": True}}
            atomic_write_json(path, payload)
            loaded = read_json_dict(path)
            self.assertEqual(loaded, payload)

    def test_read_missing_returns_empty_dict(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "missing.json"
            self.assertEqual(read_json_dict(path), {})

    def test_read_invalid_json_returns_empty_dict(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "bad.json"
            path.write_text("{not json", encoding="utf-8")
            self.assertEqual(read_json_dict(path), {})

    def test_read_undecodable_bytes_returns_empty_dict(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "bytes.json"
            path.write_bytes(b'{"a": "\xff\xfe"}')
            self.assertEqual(read_json_dict(path), {})


class AStateFileThatCannotBeDecodedDoesNotStopTheUi(unittest.TestCase):
    """A non-UTF-8 byte in any sampler state file reads as empty, as a missing
    file does: the catalog and the stores are built unconditionally at boot."""

    ENV = (
        "MPE_SAMPLER_FAVORITES_FILE", "MPE_SAMPLER_METADATA_FILE", "MPE_SAMPLER_PRESET_FX_FILE",
        "MPE_SAMPLER_PRESET_HOLD_FILE", "MPE_SAMPLER_PRESET_NORM_FILE",
    )

    def test_every_sampler_state_file_degrades_to_default(self) -> None:
        import os
        from unittest import mock

        from patch_browser.sampler_stores import SamplerStores
        from patch_browser.soundfont_catalog import SoundfontCatalog

        with tempfile.TemporaryDirectory() as tmp:
            env = {}
            for name in self.ENV:
                path = Path(tmp) / name
                path.write_bytes(b"\xff\xfe not utf-8")
                env[name] = str(path)
            with mock.patch.dict(os.environ, env):
                SoundfontCatalog().scan()
                stores = SamplerStores.default()
            self.assertEqual(stores.norm.get_trim_db("x", stable_key="sf:a/b.sf2@0:0"), 0.0)


class MissingFileIsSilent(unittest.TestCase):
    """A file that does not exist is the normal state for the request and
    handoff files this helper reads, and the docstring already promises
    {} for missing. Warning on it put ~419 journald writes per second on
    the remapper's hot path (measured 2026-08-28).
    """

    def test_absent_file_returns_empty_without_printing(self):
        import io
        from contextlib import redirect_stdout

        buf = io.StringIO()
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "not-there.json"
            with redirect_stdout(buf):
                result = read_json_dict(missing, label="governor-fade-request")
        self.assertEqual(result, {})
        self.assertEqual(buf.getvalue(), "", "absent file must not log")

    def test_corrupt_file_still_warns(self):
        """Silencing ENOENT must not silence real problems."""
        import io
        from contextlib import redirect_stdout

        buf = io.StringIO()
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "bad.json"
            bad.write_text("{not json")
            with redirect_stdout(buf):
                result = read_json_dict(bad, label="bad file")
        self.assertEqual(result, {})
        self.assertIn("bad file", buf.getvalue())


class RuntimeHandoffFilesLiveInTheRunDir(unittest.TestCase):
    """Handoff files rewritten at runtime and never needed across a reboot moved
    from $HOME (the SD card) to the runtime dir. Resolved in a fresh interpreter,
    since the module constants are computed at import."""

    def test_handoffs_resolve_under_run_dir_not_home(self) -> None:
        import json
        import os
        import subprocess
        import sys

        repo = Path(__file__).resolve().parents[1]
        code = (
            "import json, runpy, sys; sys.path.insert(0, sys.argv[1]);"
            "from patch_browser import surge_playback, patch_pressure, sl_hud_state, midi_clock;"
            "wd = runpy.run_path(sys.argv[1] + '/scripts/sooperlooper/sl-watchdog.py', run_name='x');"
            "print(json.dumps({'poly': str(surge_playback.POLY_STATE_FILE),"
            " 'pressure_live': str(patch_pressure.LIVE_STATE_FILE),"
            " 'hud': str(sl_hud_state.SL_HUD_STATE_FILE),"
            " 'clock': str(midi_clock.clock_state_path()),"
            " 'sl_watchdog': str(wd['ALARM_FILE'])}))"
        )
        overrides = ("MPE_POLY_STATE_FILE", "MPE_PRESSURE_LIVE_FILE", "MPE_SL_HUD_STATE_FILE",
                     "MPE_MIDI_CLOCK_STATE_FILE", "MPE_SL_WATCHDOG_ALARM_FILE")
        with tempfile.TemporaryDirectory() as tmp:
            run = Path(tmp) / "run"
            home = Path(tmp) / "home"
            home.mkdir()
            env = {k: v for k, v in os.environ.items() if k not in overrides}
            env.update({"MPE_RUN_DIR": str(run), "HOME": str(home)})
            out = subprocess.run([sys.executable, "-c", code, str(repo)], env=env,
                                 capture_output=True, text=True, timeout=60)
            self.assertEqual(out.returncode, 0, out.stderr)
            got = json.loads(out.stdout.strip().splitlines()[-1])
            for name, path in got.items():
                self.assertEqual(Path(path).parent, run, name)
            self.assertEqual(list(home.iterdir()), [], "nothing may be created in $HOME")
