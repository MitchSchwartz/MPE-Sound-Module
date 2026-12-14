"""Tests for MIDI clock timing and port discovery."""

import os
import signal
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
import unittest.mock
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]

from patch_browser.midi_clock import (
    MidiClockTracker,
    bpm_from_tick_interval,
    find_clock_input_port_index,
    find_clock_output_port_index,
    looper_hud_label,
    read_clock_state,
    should_skip_clock_port,
    stabilize_display_bpm,
    tick_interval_seconds,
    write_clock_state,
)


class TestTickInterval(unittest.TestCase):
    def test_120_bpm(self) -> None:
        self.assertAlmostEqual(tick_interval_seconds(120.0), 60.0 / 120.0 / 24.0)

    def test_bpm_from_interval_round_trip(self) -> None:
        interval = tick_interval_seconds(92.0)
        self.assertAlmostEqual(bpm_from_tick_interval(interval), 92.0, places=3)

    def test_rejects_non_positive_bpm(self) -> None:
        with self.assertRaises(ValueError):
            tick_interval_seconds(0)


class TestPortDiscovery(unittest.TestCase):
    def test_skips_internal_ports(self) -> None:
        ports = [
            "Surge XT CLI:Surge XT CLI MIDI 1 14:0",
            "Midi Through:Midi Through Port-0 14:0",
            "UM-ONE:UM-ONE MIDI 1 20:0",
        ]
        self.assertEqual(find_clock_output_port_index(ports), 2)

    def test_prefer_looper_input(self) -> None:
        ports = [
            "LUMI Keys:LUMI Keys MIDI 1 20:0",
            "Boss RC-5:Boss RC-5 MIDI 1 21:0",
        ]
        self.assertEqual(find_clock_input_port_index(ports), 1)

    def test_prefer_substring(self) -> None:
        ports = [
            "interface A: MIDI 1 20:0",
            "Boss RC-5:Boss RC-5 MIDI 1 21:0",
        ]
        self.assertEqual(
            find_clock_output_port_index(ports, prefer_substring="RC-5"),
            1,
        )

    def test_should_skip_surge(self) -> None:
        self.assertTrue(should_skip_clock_port("Surge XT CLI MIDI 1"))


class TestMidiClockTracker(unittest.TestCase):
    def test_tracks_bpm_from_clock(self) -> None:
        tracker = MidiClockTracker(stale_after_s=10.0, ema_alpha=1.0)
        t0 = 1000.0
        interval = tick_interval_seconds(120.0)
        tracker.on_message([0xFA], t0)
        tick = 0
        t = t0
        while tick < 72:
            t += interval
            tracker.on_message([0xF8], t)
            tick += 1
        snap = tracker.snapshot(now=t)
        self.assertTrue(snap["synced"])
        self.assertTrue(snap["running"])
        self.assertIsNotNone(snap["bpm"])
        self.assertAlmostEqual(float(snap["bpm"]), 120.0, delta=1.0)

    def test_display_hysteresis(self) -> None:
        self.assertEqual(stabilize_display_bpm(110.4, 110), 110)
        self.assertEqual(stabilize_display_bpm(110.59, 110), 110)
        self.assertEqual(stabilize_display_bpm(111.0, 110), 111)
        self.assertEqual(stabilize_display_bpm(108.3, 110), 108)

    def test_stop_clears_running(self) -> None:
        tracker = MidiClockTracker()
        tracker.on_message([0xFA], 1.0)
        tracker.on_message([0xFC], 1.1)
        snap = tracker.snapshot(now=1.2)
        self.assertFalse(snap["running"])


class TestClockStateFile(unittest.TestCase):
    def test_read_write_round_trip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "clock.json"
            write_clock_state(
                {
                    "connected": True,
                    "synced": True,
                    "running": True,
                    "bpm": 110,
                    "port": "Boss RC-5",
                    "updated_at": time.monotonic(),
                },
                path=path,
            )
            snap = read_clock_state(path=path, stale_after_s=30.0)
            self.assertTrue(snap["daemon_online"])
            self.assertTrue(snap["synced"])
            self.assertEqual(snap["bpm"], 110)

    def test_looper_hud_label(self) -> None:
        self.assertEqual(looper_hud_label({"bpm": 120}), "120")
        self.assertEqual(looper_hud_label({"connected": True}), "")

    def test_looper_hud_should_show(self) -> None:
        from patch_browser.midi_clock import looper_hud_should_show

        self.assertFalse(looper_hud_should_show({"connected": False}))
        self.assertFalse(looper_hud_should_show({"connected": True, "bpm": None, "running": False}))
        self.assertTrue(looper_hud_should_show({"connected": True, "bpm": 120}))
        self.assertFalse(looper_hud_should_show({"connected": True, "bpm": 120}, user_enabled=False))


class TestTempoBarFallback(unittest.TestCase):
    """The header tempo bar has two producers; exactly one should claim a snapshot.

    Regression guard for 2026-08-26: the sweep (looper_hud.should_show) needs
    sl["bpm"], published only by mpe-looper-session, which is not started at
    boot. With the looper off the badge vanished silently even while the MIDI
    clock daemon was connected and synced.
    """

    def _paths(self, snapshot: dict) -> tuple[bool, bool]:
        from patch_browser.looper_hud import should_show as sweep_should_show
        from patch_browser.midi_clock import looper_hud_should_show as tempo_should_show

        sl = snapshot.get("sl") or {}
        sweep = sweep_should_show(sl)
        return sweep, (not sweep and tempo_should_show(snapshot))

    def test_looper_running_uses_sweep(self) -> None:
        sweep, tempo = self._paths({"connected": True, "bpm": 120, "sl": {"bpm": 120}})
        self.assertTrue(sweep)
        self.assertFalse(tempo)

    def test_looper_off_but_clock_synced_uses_tempo_readout(self) -> None:
        sweep, tempo = self._paths({"connected": True, "bpm": 120, "sl": {}})
        self.assertFalse(sweep)
        self.assertTrue(tempo)

    def test_no_tempo_source_draws_nothing(self) -> None:
        sweep, tempo = self._paths({"connected": True, "bpm": None, "running": False, "sl": {}})
        self.assertFalse(sweep)
        self.assertFalse(tempo)


# The writer loop the daemon runs, minus the MIDI port: install the module's
# SIGTERM support (when it has one) and publish as fast as possible, so most of
# the process's time is spent inside write_clock_state, between creating its
# temp file and renaming it into place. A SIGTERM that lands there is exactly
# the shutdown that leaked one ~/.mpe_clock_*.json per stop on the live unit.
_WRITER_LOOP = textwrap.dedent(
    """
    import sys, time
    sys.path.insert(0, sys.argv[1])
    from patch_browser import midi_clock
    install = getattr(midi_clock, "install_sigterm_stop", None)
    stop = install() if install else None
    print("ready", flush=True)
    n = 0
    while stop is None or not stop.is_set():
        midi_clock.write_clock_state({"connected": True, "bpm": 120, "updated_at": time.monotonic(), "n": n})
        n += 1
    """
)


def _leftovers(*dirs: Path) -> list[str]:
    out: list[str] = []
    for d in dirs:
        if not d.is_dir():
            continue
        for p in d.iterdir():
            if p.name.startswith(".mpe_clock_") or p.name.endswith(".tmp"):
                out.append(str(p))
    return out


class SigtermLeavesNoClockTempFiles(unittest.TestCase):
    """21 ``~/.mpe_clock_*.json`` were found on the live unit: one per stop that
    landed mid-write. A stop must leave nothing behind, in $HOME or the run dir."""

    TRIALS = 12

    def test_sigterm_mid_write_leaves_no_temp_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"
            run = Path(tmp) / "run"
            home.mkdir()
            run.mkdir()
            env = {**os.environ, "HOME": str(home), "MPE_RUN_DIR": str(run)}
            env.pop("MPE_MIDI_CLOCK_STATE_FILE", None)
            codes: list[int] = []
            for trial in range(self.TRIALS):
                proc = subprocess.Popen(
                    [sys.executable, "-c", _WRITER_LOOP, str(REPO)],
                    env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                )
                if proc.stdout.readline().strip() != "ready":
                    proc.kill()
                    self.fail(f"writer did not start: {proc.communicate()[1]}")
                time.sleep(0.05 + 0.013 * trial)
                proc.send_signal(signal.SIGTERM)
                proc.communicate(timeout=10)
                codes.append(proc.returncode)
            # Measured against the old writer (mkstemp in $HOME, fsync, no
            # handler): 4 of 12 stops left a temp file behind.
            self.assertEqual(_leftovers(home, run), [], "SIGTERM left temp files behind")
            self.assertEqual(codes, [0] * self.TRIALS, "SIGTERM did not exit cleanly")


class ClockStateIsRuntimeData(unittest.TestCase):
    """``updated_at`` is a CLOCK_MONOTONIC reading, meaningless after a reboot, so
    the file belongs in the runtime dir and never in $HOME."""

    def test_default_path_is_under_the_run_dir_not_home(self) -> None:
        from patch_browser import midi_clock

        with tempfile.TemporaryDirectory() as tmp:
            run = Path(tmp) / "run"
            env = {"MPE_RUN_DIR": str(run), "HOME": str(Path(tmp) / "home")}
            with unittest.mock.patch.dict(os.environ, env):
                os.environ.pop("MPE_MIDI_CLOCK_STATE_FILE", None)
                path = midi_clock.clock_state_path()
            self.assertEqual(path.parent, run)
            self.assertNotIn(str(Path(tmp) / "home"), str(path))

    def test_env_override_is_honoured(self) -> None:
        from patch_browser import midi_clock

        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "elsewhere.json"
            with unittest.mock.patch.dict(os.environ, {"MPE_MIDI_CLOCK_STATE_FILE": str(target)}):
                self.assertEqual(midi_clock.clock_state_path(), target)

    def test_updated_at_is_monotonic(self) -> None:
        snap = MidiClockTracker().snapshot()
        self.assertAlmostEqual(snap["updated_at"], time.monotonic(), delta=1.0)

    def test_writer_start_sweeps_stale_home_temp_files(self) -> None:
        from patch_browser import midi_clock

        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            for name in (".mpe_clock_abc.json", ".mpe_clock_x1y2.json"):
                (home / name).write_text("{}")
            keep = home / ".mpe_clock_notes.txt"
            keep.write_text("not ours")
            other = home / ".patch_browser_favorites.json"
            other.write_text("{}")
            removed = midi_clock.sweep_stale_clock_tempfiles(home)
            self.assertEqual(removed, 2)
            self.assertEqual(sorted(p.name for p in home.iterdir()),
                             [".mpe_clock_notes.txt", ".patch_browser_favorites.json"])

    def test_write_does_not_fsync(self) -> None:
        from patch_browser import midi_clock

        with tempfile.TemporaryDirectory() as tmp:
            with unittest.mock.patch("os.fsync") as fsync:
                midi_clock.write_clock_state({"bpm": 1}, path=Path(tmp) / "c.json")
            fsync.assert_not_called()


class DaemonStopsCleanlyOnSigterm(unittest.TestCase):
    """The real daemon, with a stand-in rtmidi that sees no ports: SIGTERM (what
    systemd sends first) must exit 0, publish into the run dir, and sweep the
    temp files earlier stops left in $HOME."""

    def test_daemon_sigterm(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"
            run = Path(tmp) / "run"
            stub = Path(tmp) / "stub"
            for d in (home, run, stub):
                d.mkdir()
            (stub / "rtmidi.py").write_text(
                "class MidiIn:\n"
                "    def get_ports(self):\n        return []\n"
                "    def ignore_types(self, **kw):\n        pass\n"
            )
            (home / ".mpe_clock_leaked1.json").write_text("{}")
            env = {**os.environ, "HOME": str(home), "MPE_RUN_DIR": str(run),
                   "PYTHONPATH": str(stub)}
            env.pop("MPE_MIDI_CLOCK_STATE_FILE", None)
            proc = subprocess.Popen(
                [sys.executable, str(REPO / "scripts" / "midi-clock-in.py")],
                env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )
            deadline = time.monotonic() + 10
            state = run / "midi-clock.json"
            while time.monotonic() < deadline and not state.exists():
                time.sleep(0.05)
            proc.send_signal(signal.SIGTERM)
            out, err = proc.communicate(timeout=10)
            self.assertTrue(state.exists(), f"no state in run dir; stdout={out!r} stderr={err!r}")
            self.assertEqual(proc.returncode, 0, err)
            self.assertEqual(_leftovers(home, run), [])
            self.assertFalse((home / ".mpe_midi_clock_state.json").exists())


if __name__ == "__main__":
    unittest.main()
