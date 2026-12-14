#!/usr/bin/env python3
"""SooperLooper stack watchdog — repair what is safe, alarm on the rest.

Design rule, learned the hard way on 2026-08-14:

    Fail OPEN on the audio path. Fail LOUD on the control path.
    Never auto-repair anything that can destroy a take.

Those are different obligations. Audio must keep flowing; control must never
lie. A component that keeps running while reporting false state is worse than
one that stops, because every downstream symptom then points at the wrong layer.

What it repairs automatically (non-destructive, restores a known-good graph):
  * `common_out` disconnected from `system:playback` — loops audible again.
    JACK connections do not survive a SooperLooper restart, so this happens
    every time the engine is restarted without a rewire.

What it will NOT repair (destructive — alarms instead):
  * A wedged engine. Restarting SooperLooper destroys every recorded loop. In
    the middle of a set that is far worse than the wedge. It alarms, captures
    diagnostics, and waits for a human to run `mpe looper sl-restart`.

**The "wedge" was solved on 2026-08-15: it was an orphaned JACK client.**
SooperLooper survived a `jackd` restart as a process but lost its JACK client
and never re-registered. `push_nonrt_event()` is drained from the JACK process
callback, so with no callback every `/set` and `/hit` vanished while `/get` read
state directly and kept answering. Five occurrences, all misdiagnosed as an
engine fault. Spec §M has the evidence.

That is why the JACK-visibility check runs FIRST here. An orphan is
indistinguishable from a true wedge to the OSC probe, so probing first names the
wrong component. If the OSC probe ever does report a wedge on an engine that IS
on the graph, that is a genuinely new failure — the per-thread kernel dump exists
for exactly that case.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import NamedTuple

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from patch_browser import engine_switch  # noqa: E402
from patch_browser.mpe_run_dir import run_dir  # noqa: E402
from patch_browser.audio_engine import (  # noqa: E402
    jack_reachable_via_meter,
    looper_client_via_meter,
    live_path_via_monitor_state,
    looper_playback_via_meter,
    surge_playback_via_meter,
)

sys.path.insert(0, str(Path(__file__).resolve().parent))
from sl_probe import (  # noqa: E402
    ALIVE,
    PROBE_LOOP,
    check_command_path,
)

SL_HOST = os.environ.get("MPE_SL_OSC_HOST", "127.0.0.1")
SL_PORT = int(os.environ.get("MPE_SL_OSC_PORT", "9951"))
LISTEN_PORT = int(os.environ.get("MPE_SL_WATCHDOG_PORT", "9961"))
JACK_CLIENT = os.environ.get("MPE_SL_JACK_CLIENT", "mpe-looper")
INTERVAL_S = float(os.environ.get("MPE_SL_WATCHDOG_INTERVAL_S", "10"))
# Rewritten every cycle and read back by nothing in this process: runtime data.
# Was ~/.mpe_sl_watchdog.json, rewritten every 10 s on the SD card.
ALARM_FILE = Path(os.environ.get(
    "MPE_SL_WATCHDOG_ALARM_FILE", str(run_dir() / "sl-watchdog.json")))
REPO_ROOT = Path(__file__).resolve().parents[2]

# --- CPU governor -----------------------------------------------------------
# Opt-in, exactly like set-cpu-governor.sh: unset means "not managed here", not
# "performance". An appliance that never asked for a pin must not be nagged.
#
# Repair goes through `systemctl restart mpe-cpu-governor.service` rather than
# writing sysfs directly: that unit already reads MPE_CPU_GOVERNOR from
# /etc/mpe/mpe.env and runs as root, so policy stays in one place and this
# watchdog needs no privileges beyond the NOPASSWD systemctl the appliance user
# already has.
GOVERNOR_TARGET = os.environ.get("MPE_CPU_GOVERNOR", "").strip()
GOVERNOR_PATH = Path(os.environ.get(
    "MPE_CPU_GOVERNOR_PATH",
    "/sys/devices/system/cpu/cpu0/cpufreq/scaling_governor"))
GOVERNOR_UNIT = os.environ.get("MPE_CPU_GOVERNOR_UNIT", "mpe-cpu-governor.service")

# --- xruns ------------------------------------------------------------------
# SooperLooper prints "got xrun" to stdout, which restart-sooperlooper.sh
# redirects here. Until 2026-08-17 that stream went to a dead SSH pipe, so the
# appliance dropped audio continuously while every instrument reported ok.
#
# Threshold rationale, measured on this appliance the same session:
#   governor=ondemand     ~66 xruns/min
#   governor=performance  ~9 xruns/min
# 30/min sits between the two regimes: it catches the governor falling off (and
# anything else that bad) without crying wolf at the current known baseline. The
# RATE IS ALWAYS REPORTED in the alarm file regardless of the threshold — a
# number you can watch is the point; the alarm is only for the loud case.
ENGINE_LOG = Path(os.environ.get("MPE_SL_ENGINE_LOG", "/tmp/sooperlooper.log"))
METER_STATE_FILE = Path(os.environ.get("MPE_METER_STATE", "/run/mpe/meter.state"))
# The meter writes at 5 Hz; three missed writes is generous and still catches a
# dead meter well inside one watchdog cycle.
METER_STALE_AFTER_S = float(os.environ.get("MPE_METER_STALE_AFTER_S", "3.0"))
XRUN_ALARM_PER_MIN = float(os.environ.get("MPE_SL_XRUN_ALARM_PER_MIN", "30"))
XRUN_WINDOW_S = float(os.environ.get("MPE_SL_XRUN_WINDOW_S", "60"))

# A drift repaired once is housekeeping. A drift repaired over and over is a
# fight with something that keeps winning, and quietly re-pinning forever would
# hide it — the same papering-over this file exists to refuse. Past this many
# repairs in the window, keep repairing but ALARM as well, so the fight surfaces
# instead of becoming a permanent background repair. (surge-watchdog carries the
# same reasoning as its supervisor cooldown.)
GOVERNOR_FIGHT_LIMIT = int(os.environ.get("MPE_SL_GOVERNOR_FIGHT_LIMIT", "3"))
GOVERNOR_FIGHT_WINDOW_S = float(
    os.environ.get("MPE_SL_GOVERNOR_FIGHT_WINDOW_S", "600"))


def now() -> str:
    return time.strftime("%H:%M:%S")


def log(msg: str) -> None:
    print(f"[{now()}] sl-watchdog: {msg}", flush=True)


class Osc:
    def __init__(self) -> None:
        self.last: dict[str, float] = {}

    def start(self):
        from pythonosc import dispatcher as dsp
        from pythonosc import osc_server, udp_client

        d = dsp.Dispatcher()
        d.set_default_handler(
            lambda _a, *x: self.last.__setitem__(str(x[1]), x[2]) if len(x) >= 3 else None
        )
        self._srv = osc_server.ThreadingOSCUDPServer((SL_HOST, LISTEN_PORT), d)
        threading.Thread(target=self._srv.serve_forever, daemon=True).start()
        self.client = udp_client.SimpleUDPClient(SL_HOST, SL_PORT)
        return self

    def get(self, ctrl: str, loop: int = 0, timeout: float = 1.5):
        self.last.pop(ctrl, None)
        path = "/get" if loop < 0 else f"/sl/{loop}/get"
        self.client.send_message(path, [ctrl, f"{SL_HOST}:{LISTEN_PORT}", "/r"])
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if ctrl in self.last:
                return self.last[ctrl]
            time.sleep(0.03)
        return None


class GraphSnapshot(NamedTuple):
    """Graph visibility without spawning jack_lsp on the healthy path."""

    jack_reachable: bool | None
    looper_client: bool | None
    looper_playback: bool | None
    source: str
    #: Can you hear yourself play — Surge to playback, or the live monitor
    #: insert standing in for it? Last and defaulted so that every existing
    #: positional construction keeps working; None means the meter did not say.
    surge_playback: bool | None = None


def jackd_running() -> bool | None:
    """Is jackd running? Scans ``/proc/*/comm`` — no fork."""
    try:
        proc_root = Path("/proc")
        for entry in proc_root.iterdir():
            if not entry.name.isdigit():
                continue
            try:
                comm = (entry / "comm").read_text(errors="replace").strip()
            except OSError:
                continue
            if comm == "jackd":
                return True
        return False
    except OSError:
        return None


def live_monitor_enabled() -> bool:
    """Is the insert meant to be running? One law, shared with everything else.

    Imported rather than restated: `live_monitor.enabled` is the same predicate
    `start-mpe-live-monitor.sh --check` answers with and the bench decides on.
    A fourth reading of MPE_LIVE_MONITOR is how three of them ended up
    disagreeing the first time.
    """
    try:
        from live_monitor import enabled
    except ImportError:
        return False
    return enabled()


def read_graph_snapshot(*, now: float | None = None) -> GraphSnapshot:
    """Prefer meter.state. When the meter is off or stale, do not fork jack_lsp."""
    t = time.time() if now is None else now
    jack = jack_reachable_via_meter(now=t)
    looper = looper_client_via_meter(now=t)
    playback = looper_playback_via_meter(now=t)
    live = surge_playback_via_meter(now=t)
    if live is None and live_monitor_enabled():
        # Monotonic, not wall time: this sensor measures whether the file is
        # still moving, and the board has no RTC (see LiveMonitorWatcher).
        # The meter is the cheap sensor for this, but it is opt-in and off by
        # default, which left the repair arm below inert in the configuration
        # everybody actually runs. The insert publishes its own state file, so
        # ask that instead — a file read, not a jack_lsp fork, because a fork in
        # this loop is banned (scripts/lib/periodic_loop_lint.py) and the ban is
        # right: this loop runs forever on the board with the least CPU.
        live = live_path_via_monitor_state(now=time.monotonic())
    if jack is not None and looper is not None and playback is not None:
        return GraphSnapshot(jack, looper, playback, "meter", live)

    # The looper fields still answer only when the meter does. The live-path
    # field must not: it has its own sensor, and discarding it here is what kept
    # the repair arm inert through two cycles of "fixing" it — the sensor was
    # correct, the snapshot threw the answer away, and every test of the sensor
    # passed because none of them came through this function.
    return GraphSnapshot(None, None, None, "meter_stale", live)


def wait_for_playback_via_meter(*, timeout_s: float = 4.0,
                                poll_s: float = 0.2) -> bool | None:
    """After wire-jack-graph.sh, poll meter.state instead of jack_lsp."""
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        wired = looper_playback_via_meter()
        if wired is True:
            return True
        if wired is False:
            time.sleep(poll_s)
            continue
        return None
    return looper_playback_via_meter() is True


def live_path_needs_repair(snap: GraphSnapshot, *, orphan: bool, stopped: bool) -> bool:
    """Should we put Surge back on playback?

    A function, not an `if` buried in the loop, because this decision has been
    wrong in three different ways across this review — nested under a field only
    the meter answers, gated on a sensor that could not see its own subject, and
    fed by a snapshot that discarded the answer — and every one of those was
    invisible to the tests, which asserted on the sensor and never on the
    decision. Now the decision itself can be executed.

    Not while the engine is orphaned or deliberately stopped: the ports would
    not exist, and a repair that cannot work should not be attempted or logged.
    Not when JACK is known to be down, for the same reason. `None` — nobody
    knows — is not a reason to rewire anything.
    """
    if orphan or stopped:
        return False
    if snap.jack_reachable is False:
        return False
    return snap.surge_playback is False


def wait_for_live_path(*, timeout_s: float = 4.0, poll_s: float = 0.2) -> bool | None:
    """Did the repair take? Give the sensor time to say so.

    The meter republishes on a 200 ms writer and re-reads the graph every 2 s,
    and the insert writes its own state on the same 2 s wiring pass, so asking
    the instant after a repair reads the state from before it. The arm above this one learned the same
    lesson (`wait_for_playback_via_meter`): a repair that worked, reported as
    "repair did not take", every ten seconds, is how this watchdog once logged a
    problem for 45 minutes while saying nothing useful about it.
    """
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        answer = surge_playback_via_meter()
        if answer is None and live_monitor_enabled():
            answer = live_path_via_monitor_state()
        if answer is True:
            return True
        time.sleep(poll_s)
    return None


def read_governor() -> str | None:
    """Current CPU governor, or None if this board has no cpufreq."""
    try:
        return GOVERNOR_PATH.read_text(errors="replace").strip()
    except OSError:
        return None


def repair_governor() -> tuple[bool, str]:
    """Re-assert the pinned governor. Returns (repaired, detail).

    Deliberately loud at the call site: an auto-repair that logs nothing turns a
    governor that drifts into a governor that flaps, which is the same lost
    information with better symptoms. Every repair is logged with a timestamp so
    the drift becomes a dated series you can line up against deploys.
    """
    try:
        proc = subprocess.run(
            ["sudo", "-n", "systemctl", "restart", GOVERNOR_UNIT],
            capture_output=True, text=True, timeout=30)
    except Exception as exc:
        return False, f"{type(exc).__name__}: {exc}"
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "").strip().splitlines()
        return False, f"exit {proc.returncode}: {err[0] if err else 'no output'}"
    after = read_governor()
    if after != GOVERNOR_TARGET:
        return False, f"unit ran but governor is still {after!r}"
    return True, f"{GOVERNOR_TARGET} re-asserted via {GOVERNOR_UNIT}"


class XrunCounter:
    """Xruns per minute, read from the peak meter's state file.

    Was: tail /tmp/sooperlooper.log for the marker "got xrun". **That file does
    not exist on the appliance** (2026-08-20), so this counter reported 0 every
    cycle regardless of what the audio path was doing -- while measured runs in
    the same period were producing 3-7 xruns/min. The health monitor's central
    metric read identically whether the instrument was clean or faulting, which
    is precisely the failure shape docs/measurements/README.md exists to
    prevent. patch_browser.looper_health had the same hole from the journal side.

    ``/run/mpe/meter.state`` carries the real count, written by mpe-peak-meter
    from JACK's xrun callback -- the same source scripts/measure-latency-run.sh
    has always used. tmpfs, so this is a small read: no fork, consistent with
    the no-forks-in-periodic-loops doctrine in Documents/DECISIONS.md.

    A missing or stale meter returns an error string rather than 0, so "cannot
    see" is never reported as "clean".
    """

    def __init__(self, path: Path) -> None:
        self.path = path
        self._baseline: int | None = None
        self._last_total: int | None = None
        self._events: list[tuple[float, int]] = []

    def _read(self) -> tuple[int, float] | None:
        try:
            raw = self.path.read_text(encoding="utf-8")
        except OSError:
            return None
        xruns = updated = None
        for line in raw.splitlines():
            key, _, value = line.partition("=")
            try:
                if key == "xruns":
                    xruns = int(value)
                elif key == "updated":
                    updated = float(value)
            except ValueError:
                return None
        if xruns is None or updated is None:
            return None
        return xruns, updated

    def poll(self, when: float) -> tuple[int | None, str | None]:
        """New xruns since the last cycle. Returns (count, error_or_None).

        count is None when the meter cannot be read — never 0 for "cannot see".
        """
        sample = self._read()
        if sample is None:
            return None, f"no usable meter state at {self.path}"
        total, updated = sample
        age = time.time() - updated
        if age > METER_STALE_AFTER_S:
            return None, f"meter state stale ({age:.1f}s) — peak meter stopped?"
        if self._baseline is None or total < self._baseline:
            # First cycle, or the meter restarted and its counter went backwards.
            self._baseline = total
            self._last_total = total
            self._events.append((when, 0))
            return 0, None
        new = total - (self._last_total if self._last_total is not None else total)
        self._last_total = total
        self._events.append((when, max(0, new)))
        return max(0, new), None

    def rate_per_min(self, when: float) -> float | None:
        """Xruns/min over the trailing window, or None until it has a span."""
        cutoff = when - XRUN_WINDOW_S
        self._events = [(t, c) for t, c in self._events if t >= cutoff]
        if len(self._events) < 2:
            return None
        span = when - self._events[0][0]
        if span <= 0:
            return None
        # The first sample's count accrued before the window opened.
        total = sum(c for _t, c in self._events[1:])
        return round(total * 60.0 / span, 1)


def engine_running() -> bool | None:
    """Is there a SooperLooper process at all? None if we could not ask.

    An orphan and a stopped engine look identical on the JACK graph — neither
    has a `mpe-looper:*` client. They are opposite situations: an orphan is a
    live process silently discarding commands and needs a human now; a stopped
    engine is the normal state on a freshly booted appliance nobody has started
    the looper on yet. Reporting the second as the first is how a watchdog
    running at boot alarms ORPHAN every 10 s forever and teaches its operator
    to ignore it — at which point the alarm that matters is also ignored.

    Scans ``/proc/*/comm`` — no fork, unlike ``pgrep``.
    """
    try:
        proc_root = Path("/proc")
        for entry in proc_root.iterdir():
            if not entry.name.isdigit():
                continue
            try:
                comm = (entry / "comm").read_text(errors="replace").strip()
            except OSError:
                continue
            if comm == "sooperlooper":
                return True
        return False
    except OSError:
        return None


def capture_wedge_diagnostics() -> dict:
    """Evidence for the unknown wedge: what is each engine thread doing?"""
    info: dict = {"threads": []}
    try:
        pid: str | None = None
        proc_root = Path("/proc")
        for entry in proc_root.iterdir():
            if not entry.name.isdigit():
                continue
            try:
                comm = (entry / "comm").read_text(errors="replace").strip()
            except OSError:
                continue
            if comm == "sooperlooper":
                pid = entry.name
                break
        if not pid:
            return {"error": "no sooperlooper process"}
        info["pid"] = pid
        for t in Path(f"/proc/{pid}/task").iterdir():
            entry = {"tid": t.name}
            for f in ("comm", "wchan", "stat"):
                try:
                    entry[f] = (t / f).read_text(errors="replace").strip()[:200]
                except OSError:
                    pass
            info["threads"].append(entry)
    except Exception as exc:
        info["error"] = str(exc)
    return info


CURRENT_METRICS: dict = {}

#: Whether the looper should run, from the authority (engine_switch). One stat of
#: the owner's file per cycle, re-read only when its mtime moves: no fork.
LOOPER_SWITCH = engine_switch.CachedDecision(engine_switch.ENGINE_LOOPER)


def write_alarm(state: str, detail: dict) -> None:
    # Metrics ride on EVERY write, including "ok". A rate you can only see when
    # something is already wrong is not monitoring.
    payload = {"updated_at": time.time(), "state": state,
               **CURRENT_METRICS, **detail}
    tmp = ALARM_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    tmp.replace(ALARM_FILE)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--once", action="store_true", help="single pass, then exit")
    ap.add_argument("--no-repair", action="store_true",
                    help="detect and alarm only; never touch the JACK graph")
    ap.add_argument("--skip-source-check", action="store_true",
                    help="skip boot-time health-source liveness (tests only)")
    args = ap.parse_args(argv)

    if not args.skip_source_check:
        from patch_browser.health_source_liveness import verify_or_exit
        verify_or_exit("sl-watchdog")

    osc = Osc().start()
    log(f"watching every {INTERVAL_S:.0f}s — repairs JACK graph, alarms on wedge")
    wedged_since: float | None = None

    xruns = XrunCounter(METER_STATE_FILE)
    governor_repairs: list[float] = []

    while True:
        problems, repaired = [], []
        alarm_written = False
        cycle_t = time.time()

        # --- host health: xrun rate + governor ------------------------------
        # Computed FIRST so every alarm written below carries them, including
        # the orphan/wedge paths that return early from the interesting work.
        new_xruns, xrun_err = xruns.poll(cycle_t)
        rate = xruns.rate_per_min(cycle_t)
        governor = read_governor()
        CURRENT_METRICS.clear()
        CURRENT_METRICS["xruns_per_min"] = rate
        CURRENT_METRICS["xruns_last_cycle"] = new_xruns
        CURRENT_METRICS["governor"] = governor
        # This watchdog always runs: it also supervises Surge's live path and the
        # CPU governor, which nothing else does. With the looper switched off it
        # skips every check about the looper (engine down, orphan, OSC, common_out)
        # and says so in the alarm file, rather than alarming about an engine the
        # owner stopped on purpose.
        looper_decision = LOOPER_SWITCH.decision()
        looper_off = looper_decision is not engine_switch.Decision.RUN
        # The authority's own word (off-owner, off-default, off-unprovisioned):
        # the alarm says why the looper is off in the same vocabulary as status.
        CURRENT_METRICS["looper"] = looper_decision.value if looper_off else "on"
        if xrun_err:
            CURRENT_METRICS["xrun_source"] = xrun_err
            problems.append(f"xrun counter blind: {xrun_err}")

        # Safe to repair: re-pinning the governor cannot destroy a take, so it
        # belongs with the JACK reconnect below, not with the alarm-and-wait
        # cases. Opt-in — an appliance with no MPE_CPU_GOVERNOR is not managed.
        if GOVERNOR_TARGET and governor is not None and governor != GOVERNOR_TARGET:
            if args.no_repair:
                problems.append(f"governor is {governor}, expected {GOVERNOR_TARGET}")
            else:
                ok, detail = repair_governor()
                if ok:
                    repaired.append(f"governor {governor} -> {GOVERNOR_TARGET}")
                    log(f"!! GOVERNOR HAD DRIFTED to {governor} — repaired "
                        f"({detail}). Something reset it; this line is the "
                        f"timestamp to correlate against.")
                    CURRENT_METRICS["governor"] = read_governor()
                    governor_repairs.append(cycle_t)
                    governor_repairs[:] = [
                        t for t in governor_repairs
                        if t >= cycle_t - GOVERNOR_FIGHT_WINDOW_S]
                    CURRENT_METRICS["governor_repairs_in_window"] = \
                        len(governor_repairs)
                    if len(governor_repairs) > GOVERNOR_FIGHT_LIMIT:
                        problems.append(
                            f"governor repaired {len(governor_repairs)}x in the last "
                            f"{GOVERNOR_FIGHT_WINDOW_S/60:.0f} min — something is "
                            f"actively resetting it; repairing is masking a fight")
                else:
                    problems.append(f"governor is {governor}, expected "
                                    f"{GOVERNOR_TARGET}, and repair FAILED: {detail}")
                    log(f"!! governor drift NOT repaired: {detail}")

        if rate is not None and rate > XRUN_ALARM_PER_MIN:
            problems.append(f"xruns {rate}/min over the last "
                            f"{XRUN_WINDOW_S:.0f}s (threshold {XRUN_ALARM_PER_MIN}/min)")

        # --- is the engine even on JACK? ------------------------------------
        # Check this FIRST. An orphan looks exactly like a wedge to the OSC
        # probe below, and every JACK repair against it is futile — so
        # diagnosing in the other order names the wrong component.
        snap = read_graph_snapshot(now=cycle_t)
        CURRENT_METRICS["graph_source"] = snap.source
        orphan = False
        stopped = False
        # None means we could not ask (pgrep missing or timed out). That is not
        # the same as "running", so it must not be reported as one: the orphan
        # alarm below asserts a live process, and asserting it unverified is the
        # failure mode this whole file exists to avoid. Alarm anyway — loud on
        # the control path — but say which of the two we actually established.
        running = None if (snap.jack_reachable is None or looper_off) else engine_running()
        if snap.jack_reachable is None:
            jackd = jackd_running()
            if jackd is True:
                problems.append(
                    "peak-meter stale or unavailable (jackd running — meter fault)")
            elif jackd is False:
                problems.append("JACK down (jackd not running)")
            else:
                problems.append(
                    "JACK/meter state unknown (meter stale and jackd proc scan failed)")
        elif looper_off:
            pass  # switched off by the owner: no looper check applies
        elif snap.looper_client is False and running is False:
            # Not a fault. Nothing to repair, nothing to alarm — but say so
            # every cycle, because "watchdog up, engine deliberately down" and
            # "watchdog died" must not produce the same alarm file.
            stopped = True
            write_alarm("engine-down", {
                "detail": "no sooperlooper process and no JACK client — the "
                          "looper is not running",
                "action": "mpe looper sl-restart (safe: there are no loops to lose)",
            })
            alarm_written = True
        elif snap.looper_client is False:
            orphan = True
            _proc = ("process is up" if running
                     else "process state UNKNOWN (proc scan failed)")
            problems.append(f"ORPHAN: {JACK_CLIENT} {_proc} but has no JACK "
                            f"client (jackd restarted under it?)")
            write_alarm("orphan", {
                "detail": f"no {JACK_CLIENT}:* ports on the graph; commands go "
                          f"into a queue nothing drains ({_proc})",
                "action": "mpe looper sl-restart (DESTROYS loops — human call)",
                "diagnostics": capture_wedge_diagnostics(),
            })
            alarm_written = True
            log("!! ENGINE ORPHANED — on no JACK client, so every /set and /hit "
                "is silently discarded. Not auto-restarting (that would destroy "
                "your loops). Fix: mpe looper sl-restart")

        # --- audio path: safe to repair -------------------------------------
        # Pointless while orphaned: the ports being connected do not exist.
        if snap.jack_reachable and not orphan and not stopped and not looper_off:
            playback_ok = snap.looper_playback is True
            if snap.looper_playback is False:
                problems.append("common_out not connected to system:playback")
                if not args.no_repair:
                    script = REPO_ROOT / "scripts/sooperlooper/wire-jack-graph.sh"
                    try:
                        proc = subprocess.run(["bash", str(script), "connect"],
                                              capture_output=True, text=True,
                                              timeout=60)
                        if wait_for_playback_via_meter():
                            repaired.append("reconnected common_out -> playback")
                            problems.pop()
                        else:
                            # A repair that fails silently every 10s is how this
                            # watchdog logged PROBLEM for 45 minutes while saying
                            # nothing about why.
                            log(f"repair did not take: wire-jack-graph.sh exited "
                                f"{proc.returncode}")
                            for stream, text in (("out", proc.stdout),
                                                 ("err", proc.stderr)):
                                for line in (text or "").strip().splitlines():
                                    log(f"  wire-jack {stream}: {line}")
                    except Exception as exc:
                        log(f"repair failed: {exc}")
            elif snap.looper_playback is None and not playback_ok:
                problems.append("common_out playback wiring unknown (meter stale)")


        # Can Mitch hear himself play? Outside the `jack_reachable` gate above
        # on purpose: that field is answered by the meter alone, and the meter
        # is off by default, so anything nested under it does not run on the
        # appliance as configured. This arm has its own sensor and its own
        # reasons to be skipped, listed below.
        #
        # Loops reaching playback does not answer this: the live signal takes
        # its own branch of the fan-out,
        # and mpe-live-monitor removes the direct connection while it is
        # inserted. If it dies without restoring it — a segfault, an OOM
        # kill, anything ExecStopPost could not cover — nothing else in this
        # repository notices, and a silent instrument looks identical to a
        # working one in every log. Repair is the same script the unit runs.
        if live_path_needs_repair(snap, orphan=orphan, stopped=stopped):
            problems.append(
                "nothing reaches system:playback from Surge (or the FX host) or the live monitor"
            )
            if not args.no_repair:
                script = REPO_ROOT / "scripts/restore-direct-monitor-path.sh"
                try:
                    proc = subprocess.run(["bash", str(script)],
                                          capture_output=True, text=True,
                                          timeout=30)
                    if wait_for_live_path() is True:
                        repaired.append("reconnected the fan-out source -> playback")
                        problems.pop()
                    else:
                        log(f"repair did not take: "
                            f"restore-direct-monitor-path.sh exited {proc.returncode}")
                        for stream, text in (("out", proc.stdout),
                                             ("err", proc.stderr)):
                            for line in (text or "").strip().splitlines():
                                log(f"  restore {stream}: {line}")
                except Exception as exc:
                    log(f"repair failed: {exc}")

        # --- control path: NEVER auto-repair (restart destroys takes) --------
        # Skipped while orphaned: it would report WEDGED, which is true but
        # names the wrong cause and sends the next debugging session into the
        # engine internals instead of at the JACK graph.
        state = None if (orphan or stopped or looper_off) else osc.get("state")
        if orphan or stopped or looper_off:
            pass
        elif state is None:
            problems.append("engine not answering OSC")
        else:
            # Shared with sl-health. Both used to write the same control with
            # the same two alternating values, so a hand-run health check and
            # this loop could each read the other's write and report WEDGED —
            # whose remedy destroys every recorded loop. A monitoring race must
            # never recommend a data-losing action.
            verdict, detail = check_command_path(
                lambda ctrl: osc.get(ctrl, loop=PROBE_LOOP),
                lambda ctrl, val: osc.client.send_message(
                    f"/sl/{PROBE_LOOP}/set", [ctrl, val]),
                seed="sl-watchdog",
            )
            if verdict == ALIVE:
                wedged_since = None
            else:
                problems.append(f"WEDGED: {detail}")
                if wedged_since is None:
                    wedged_since = time.time()
                    diag = capture_wedge_diagnostics()
                    write_alarm("wedged", {
                        "detail": f"OSC /set ignored; /get still answers ({detail})",
                        "action": "mpe looper sl-restart (DESTROYS loops — human call)",
                        "diagnostics": diag,
                    })
                    alarm_written = True
                    log("!! ENGINE WEDGED — not auto-restarting (that would destroy "
                        "your loops). Diagnostics captured. Fix: mpe looper sl-restart")

        for r in repaired:
            log(f"repaired: {r}")
        if problems:
            log("PROBLEM: " + "; ".join(problems))
            # The rich orphan/wedge alarms above fire only on the transition,
            # because they capture per-thread diagnostics and that is not free.
            # Every other cycle still has to refresh the file, or `updated_at`
            # becomes the timestamp of a fault rather than a heartbeat and
            # nothing downstream can tell "still broken" from "watchdog died".
            if not alarm_written:
                write_alarm("problem", {"problems": problems})
        elif not alarm_written:
            # `alarm_written` is already true in the engine-down case; writing
            # "ok" over it would report a running looper on an appliance that
            # has none. Looper switched off: say that, not "ok" (which would read
            # as a healthy looper) and not "engine-down" (which is a fault).
            if looper_off:
                write_alarm(looper_decision.value, {
                    "detail": "looper not running by the engine switch: looper checks skipped; "
                              "CPU governor and Surge live-path supervision still run",
                })
            else:
                write_alarm("ok", {})

        if args.once:
            return 1 if problems else 0
        time.sleep(INTERVAL_S)


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        sys.exit(0)
