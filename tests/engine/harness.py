"""The real SooperLooper, in a container, driven over OSC from a test.

Why this exists (2026-09-07): every looper regression of the last month lived
in a dimension the test double cannot express -- loop length, quantize, phase,
what a `/set` does -- because `tests/fake_sl_engine.py` discards every `/set`
and takes the loop length as a parameter. A claim about the engine is worth
something only if the engine can contradict it. This module hands a test the
engine: SooperLooper 1.7.9, the appliance's version with the appliance's liblo
patch, on a headless JACK dummy backend, launched the way the appliance
launches it (`run-engine.sh` mirrors `run-sooperlooper.sh`), on the
appliance's OSC port.

Opt-in: `MPE_ENGINE_TESTS=1` and a working `docker`. Otherwise every test
that uses this skips with a reason, so `unittest discover` and the
fake-engine suite are unaffected. First use builds the image (minutes; see
the Dockerfile); after that it is cached.

Time is real. The dummy backend runs at wall-clock speed, so a one-cycle take
at 120 BPM costs two seconds of test time. That is the price of an honest
clock and it is paid on purpose: the fake's `boundary()` was a clock that
ticked when the test told it to.

The engine's OSC port is bound in the host network namespace (`--network
host`), which is what lets replies reach a listener on 127.0.0.1 without any
port plumbing. While a test runs, 9951/udp is open on the laptop.

The wire is UDP and the harness treats it that way (2026-12-07, after the
engine CI job failed 7 times in 52 runs with "loop 0: no answer to get
state"; all 7 on AWS-hosted runners, none in 89 runs on Azure ones, so
"only dev fails" was a proxy for which pool the job landed in). Two rules:

* Flow control. `reset()` alone is 245 datagrams sent back to back, and the
  engine's socket holds about 220 of them (MEASURED: froze the container,
  sent the burst, the socket queued 212 kB and dropped 25). Whenever
  SooperLooper's OSC thread loses the CPU for the few milliseconds a burst
  takes, the tail of the burst is gone -- on the CI runner's kernel silently
  at the receiver, on newer kernels as EAGAIN at our non-blocking sender.
  So `send` never has more than `FLOW_WINDOW` datagrams the engine has not
  provably read: past that it waits for a `/ping` round trip. The engine's
  OSC thread reads its socket in order, so any answer to request N proves
  everything up to N was read.
* Questions are retried, answers are tagged. A `/get` is idempotent, so a
  lost request or reply is resent within a bounded deadline. Each send
  carries its own return path (`/r/<seq>`), so a late answer to an earlier
  question can never be read as the answer to this one.

Neither rule resends a command (`hit`, `set`): those are not idempotent
(`pause`, `record` and `overdub` toggle), and with the window they are not
lost in the first place.
"""

from __future__ import annotations

import atexit
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

from tests import conftest  # noqa: F401 -- puts scripts/sooperlooper on sys.path

from sl_grid_sync import apply_grid_sync, set_grid_active
from sl_loop_states import EMPTY_STATES, SL_STATE_OFF, SL_STATE_OFF_MUTED

IMAGE = "mpe-sl-engine:1.7.9"
CONTEXT = Path(__file__).resolve().parent
OSC_PORT = 9951
NUM_LOOPS = 15
ENV_FLAG = "MPE_ENGINE_TESTS"
SKIP_REASON = f"real-engine tests are opt-in: set {ENV_FLAG}=1 with docker available"
#: One JACK period at the harness's rate and period size (run-engine.sh).
PERIOD_S = 256 / 48000
#: Most datagrams in flight that the engine has not provably read: about a
#: tenth of what its socket holds (~220 at the kernel default rmem).
FLOW_WINDOW = 24
#: A request with no answer is resent this often...
RESEND_S = 0.25
#: ...for this long, by default, before `get` gives up and returns None.
GET_TIMEOUT_S = 3.0
#: How long a flow-control barrier may wait before the engine counts as
#: having stopped reading OSC.
BARRIER_TIMEOUT_S = 10.0


def enabled() -> bool:
    return os.environ.get(ENV_FLAG, "").strip().lower() not in ("", "0", "off", "false")


def docker_ok() -> bool:
    if shutil.which("docker") is None:
        return False
    try:
        return subprocess.run(["docker", "info"], capture_output=True, timeout=20).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def cycle_s(bpm: float, eighth_per_cycle: int = 8) -> float:
    """Seconds per cycle for an internal-tempo grid: eighths x (30 / BPM)."""
    return eighth_per_cycle * 30.0 / bpm


class Engine:
    """One SooperLooper process in one container, and a way to ask it things.

    `send(path, args)` has the signature `sl_grid_sync` expects, so the grid
    is applied to the real engine by the production code that applies it on
    the appliance -- not by a test's paraphrase of it.
    """

    _shared: Engine | None = None

    @classmethod
    def shared(cls) -> Engine:
        """One engine per test process; stopped at interpreter exit."""
        if cls._shared is None:
            cls._shared = cls().start()
            atexit.register(cls._shared.stop)
        return cls._shared

    def __init__(self, *, port: int = OSC_PORT, num_loops: int = NUM_LOOPS) -> None:
        self.port = port
        self.num_loops = num_loops
        self.name = f"mpe-sl-engine-{os.getpid()}"
        self.sent: list[tuple[str, list]] = []
        self.pong: tuple | None = None
        self.listen_port = 0
        self._sock: socket.socket | None = None
        self._server = None
        self._lock = threading.Lock()
        self._answered = threading.Condition(self._lock)
        #: Answers by request tag. A tag is the sequence number of the
        #: datagram that asked, so it also says how far the engine has read.
        self._answers: dict[int, tuple] = {}
        self._pending: set[int] = set()  # tags a `_request` is still waiting on
        self._seq = 0      # datagrams sent
        self._acked = 0    # highest datagram the engine has provably read
        self._last_send = 0.0  # monotonic time of the last datagram a caller sent

    # --- lifecycle --------------------------------------------------------
    @staticmethod
    def ensure_image() -> None:
        if subprocess.run(["docker", "image", "inspect", IMAGE],
                          capture_output=True).returncode == 0:
            return
        extra = os.environ.get("MPE_ENGINE_BUILD_ARGS", "").split()
        subprocess.run(["docker", "build", *extra, "-t", IMAGE, str(CONTEXT)], check=True)

    def start(self) -> Engine:
        from pythonosc import dispatcher as osc_dispatcher
        from pythonosc import osc_server

        self.ensure_image()
        disp = osc_dispatcher.Dispatcher()
        disp.set_default_handler(self._on_message)
        self._server = osc_server.ThreadingOSCUDPServer(("127.0.0.1", 0), disp)
        self.listen_port = self._server.server_address[1]
        threading.Thread(target=self._server.serve_forever, daemon=True).start()

        subprocess.run(
            ["docker", "run", "-d", "--rm", "--network", "host", "--name", self.name,
             "-e", f"ENGINE_LOOPS={self.num_loops}", "-e", f"ENGINE_OSC_PORT={self.port}",
             IMAGE],
            check=True, capture_output=True,
        )
        # Blocking on purpose. python-osc's client socket is non-blocking, so a
        # full send buffer raised EAGAIN into the test instead of waiting.
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self._sock.settimeout(5.0)
        threading.Thread(target=self._drain, daemon=True).start()
        # Ready means the engine answers, not that the container started.
        self.pong = self._request("/ping", lambda path: [self.returl, path], 30.0)
        if self.pong is None:
            logs = self.logs()
            self.stop()
            raise RuntimeError(f"engine never answered /ping on {self.port}:\n{logs}")
        return self

    def socket_drops(self) -> int | None:
        """Datagrams the kernel dropped at the engine's OSC socket (it lives in
        the host network namespace, so /proc/net/udp shows it)."""
        try:
            for line in Path("/proc/net/udp").read_text().splitlines()[1:]:
                f = line.split()
                if int(f[1].rsplit(":", 1)[1], 16) == self.port:
                    return int(f[-1])
        except (OSError, ValueError, IndexError):
            pass
        return None

    def stop(self) -> None:
        drops = self.socket_drops()
        if drops is not None:
            print(f"engine OSC socket: {drops} datagram(s) dropped by the kernel",
                  file=sys.stderr)
        # Evidence for a late bar (see the bar-wait note at the top of test_engine_claims): what
        # jackd and SooperLooper said about xruns or a late cycle.
        try:
            noted = [ln for ln in self.logs().splitlines()
                     if any(w in ln.lower() for w in ("xrun", "late", "delay", "timeout", "zombie"))]
        except OSError:
            noted = []
        print(f"engine log: {len(noted)} xrun/late line(s)", file=sys.stderr)
        for ln in noted[-10:]:
            print(f"  {ln}", file=sys.stderr)
        subprocess.run(["docker", "rm", "-f", self.name], capture_output=True)
        if self._server is not None:
            self._server.shutdown()
            self._server = None
        if self._sock is not None:
            self._sock.close()
            self._sock = None
        if Engine._shared is self:
            Engine._shared = None

    def logs(self) -> str:
        out = subprocess.run(["docker", "logs", self.name], capture_output=True, text=True)
        return out.stdout + out.stderr

    # --- wire -------------------------------------------------------------
    @property
    def returl(self) -> str:
        return f"127.0.0.1:{self.listen_port}"  # the bench's format (sl_osc_session.returl)

    def send(self, path: str, args) -> None:
        # python-osc takes a scalar or a list; the bench sends both shapes
        # (`"mute_on"` and `["quantize", 1.0]`). Keep the record normalised.
        args = [args] if isinstance(args, (str, int, float)) else list(args)
        self._flow()
        self._transmit(path, lambda _seq: args)

    #: The bench's OSC client spells it this way; production helpers that take
    #: an `osc` argument (`stop_all_loops`, `settle_stop_all`) can be handed
    #: the engine directly.
    send_message = send

    def hit(self, loop: int, verb: str) -> None:
        self.send(f"/sl/{loop}/hit", [verb])

    def set(self, loop: int, ctrl: str, value: float) -> None:
        self.send(f"/sl/{loop}/set", [ctrl, float(value)])

    def gset(self, ctrl: str, value: float) -> None:
        self.send("/set", [ctrl, float(value)])

    def _drain(self) -> None:
        """Between bursts, confirm what the last burst left unconfirmed.

        Without this a long burst (`set_grid_active` is 90 datagrams) leaves up
        to `FLOW_WINDOW - 1` unconfirmed, and the next short burst crosses the
        window and gets a /ping round trip in its middle. A burst a test sends
        must reach the engine as one burst: the Stop All tests are about which
        JACK period `mute_on`, `trigger` and `pause_on` land in. So the window
        is emptied here, off the test's thread, once the caller has been quiet
        for a moment. The ping is fire-and-forget and blocks nothing.
        """
        quiet_s, every_s = 0.02, 0.1
        last_ping = 0.0
        while self._sock is not None:
            time.sleep(quiet_s)
            now = time.monotonic()
            with self._lock:
                behind = self._seq - self._acked
                quiet = now - self._last_send >= quiet_s
            if behind and quiet and now - last_ping >= every_s:
                last_ping = now
                try:
                    self._transmit("/ping", lambda seq: [self.returl, f"/a/{seq}"],
                                   record=False, caller=False)
                except (OSError, AttributeError):  # closed under us by stop()
                    return

    def _transmit(self, path: str, make_args, *, record: bool = True,
                  caller: bool = True) -> int:
        """One datagram out; returns its sequence number.

        `make_args(seq)` builds the arguments, so a request can carry the
        number of the very datagram that asks it.
        """
        from pythonosc.osc_message_builder import OscMessageBuilder

        with self._lock:
            self._seq += 1
            seq = self._seq
            args = make_args(seq)
            builder = OscMessageBuilder(address=path)
            for arg in args:
                builder.add_arg(arg)
            self._sock.sendto(builder.build().dgram, ("127.0.0.1", self.port))
            if caller:
                self._last_send = time.monotonic()
        if record:
            self.sent.append((path, args))
        return seq

    def _flow(self) -> None:
        """Wait until the engine has read all but `FLOW_WINDOW` of what we sent."""
        with self._lock:
            behind = self._seq - self._acked
        if behind < FLOW_WINDOW:
            return
        if self._request("/ping", lambda path: [self.returl, path], BARRIER_TIMEOUT_S) is None:
            raise RuntimeError(
                f"engine stopped reading OSC: no /pong in {BARRIER_TIMEOUT_S:.0f} s "
                f"with {behind} datagrams unconfirmed")

    def _on_message(self, addr: str, *args) -> None:
        # Every request's return path is `/a/<tag>` (see `_request`).
        try:
            tag = int(addr.rsplit("/", 1)[1])
        except (IndexError, ValueError):
            return
        with self._answered:
            if tag in self._pending:  # a straggler for a finished call is dropped
                self._answers[tag] = tuple(args)
            # The engine reads its socket in order and answers only after
            # reading the request, so everything up to `tag` has been read.
            self._acked = max(self._acked, tag)
            self._answered.notify_all()

    def _request(self, path: str, make_args, timeout: float, accept=lambda a: True):
        """Ask an idempotent question, resending until answered or `timeout`.

        `make_args(return_path)` builds the arguments. Every send gets its own
        return path, and only answers to this call's sends are accepted, so a
        straggler from an earlier question is ignored. Any of this call's
        answers is a reading taken after the call began; the first to arrive
        wins. Returns the answer's arguments, or None.
        """
        deadline = time.monotonic() + timeout
        tags: list[int] = []
        record = path != "/ping"  # `sent` is what the test said, not flow control
        try:
            while True:
                def build(seq: int) -> list:
                    self._pending.add(seq)  # under the lock, before the send
                    tags.append(seq)
                    return make_args(f"/a/{seq}")
                self._transmit(path, build, record=record)
                resend_at = min(deadline, time.monotonic() + RESEND_S)
                with self._answered:
                    while True:
                        for t in tags:
                            ans = self._answers.get(t)
                            if ans is not None and accept(ans):
                                return ans
                        left = resend_at - time.monotonic()
                        if left <= 0:
                            break
                        self._answered.wait(left)
                if time.monotonic() >= deadline:
                    return None
        finally:
            with self._lock:
                for t in tags:
                    self._pending.discard(t)
                    self._answers.pop(t, None)

    def get(self, loop: int, ctrl: str, timeout: float = GET_TIMEOUT_S):
        """Ask the engine; return the value or None if it never answered."""
        self._flow()
        ans = self._request(
            f"/sl/{loop}/get", lambda path: [ctrl, self.returl, path], timeout,
            accept=lambda a: len(a) >= 3 and int(a[0]) == loop and str(a[1]) == ctrl)
        return None if ans is None else ans[2]

    def gget(self, ctrl: str, timeout: float = GET_TIMEOUT_S):
        """Global `/get`; the engine answers these with a negative loop index."""
        self._flow()
        ans = self._request(
            "/get", lambda path: [ctrl, self.returl, path], timeout,
            accept=lambda a: len(a) >= 3 and int(a[0]) < 0 and str(a[1]) == ctrl)
        return None if ans is None else ans[2]

    # --- questions a test asks ---------------------------------------------
    def state(self, loop: int) -> int:
        val = self.get(loop, "state")
        if val is None:
            raise RuntimeError(f"loop {loop}: no answer to get state")
        return int(round(val))

    def loop_len(self, loop: int) -> float:
        val = self.get(loop, "loop_len")
        if val is None:
            raise RuntimeError(f"loop {loop}: no answer to get loop_len")
        return float(val)

    def wait_state(self, loop: int, want: int, timeout: float = 5.0) -> bool:
        """Poll until the loop reports `want`; False if it never does."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.state(loop) == want:
                return True
            time.sleep(0.02)
        return False

    def wait_state_in(self, loop: int, wanted, timeout: float = 5.0) -> int | None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            s = self.state(loop)
            if s in wanted:
                return s
            time.sleep(0.02)
        return None

    # --- shared setup --------------------------------------------------------
    def reset(self) -> None:
        """Every loop empty, no grid, recording starts on silence.

        `rec_thresh` is forced to 0 because the dummy backend's inputs are
        silence and a threshold would leave every take in WAIT_START forever.
        The appliance's value is its own business; this is the harness saying
        what it needs.
        """
        # The grid comes down before the clear. A test that failed mid-bar can
        # leave a quantized `mute_on` or `trigger` pending; with the grid still
        # up, that event lands after the `undo_all` and leaves a full loop in
        # MUTE (CI 2026-12-17: one failed test took the next one's setUp with
        # it, "loop 0 would not go OFF on reset (state=10)").
        # The appliance's resting state, sent by the appliance's own code: the
        # bench applies `apply_grid_sync` at startup (internal tempo clock,
        # default BPM) and `set_grid_active(active=False)` when the grid drops.
        # An earlier version of this reset set sync_source to NONE instead and
        # measured a different engine: with no sync source a record start is
        # never quantized. Fidelity here is the whole point.
        apply_grid_sync(self.send, num_loops=self.num_loops)
        set_grid_active(self.send, num_loops=self.num_loops, active=False)
        for loop in range(self.num_loops):
            self.hit(loop, "undo_all")
        for loop in range(self.num_loops):
            self.set(loop, "rec_thresh", 0.0)
        # MEASURED 2026-09-07: undo_all empties a PLAYING, PAUSED or WAIT_START
        # loop to OFF, but a muted empty loop stays OFF_MUTED (20) through it.
        # Only mute_off lifts that, so Stop All's mute_on on an empty pad
        # outlives a clear -- which is why EMPTY_STATES has two members.
        # Reset is setup, not a claim, so a loop that is still full gets a
        # second clear (`undo_all` on an empty loop does nothing) before the
        # harness gives up.
        for loop in range(self.num_loops):
            for _attempt in range(2):
                if self.wait_state_in(loop, EMPTY_STATES, timeout=2.0) is not None:
                    break
                self.hit(loop, "undo_all")
            if self.wait_state_in(loop, EMPTY_STATES, timeout=2.0) == SL_STATE_OFF_MUTED:
                self.hit(loop, "mute_off")
            if not self.wait_state(loop, SL_STATE_OFF, timeout=2.0):
                raise RuntimeError(
                    f"loop {loop} would not go OFF on reset (state={self.state(loop)})")
        self.sent.clear()

    def grid(self, bpm: float = 120.0, eighth_per_cycle: int = 8) -> float:
        """Establish the grid the way the appliance does; return the cycle in seconds."""
        apply_grid_sync(self.send, num_loops=self.num_loops,
                        eighth_per_cycle=eighth_per_cycle, bpm=bpm)
        set_grid_active(self.send, num_loops=self.num_loops, active=True)
        return cycle_s(bpm, eighth_per_cycle)
