"""Run the real touch UI off-screen, against a fixed fake library.

Import order matters: `prepare()` points HOME, the run directory and every
library path at a fresh temporary tree before anything in `patch_browser` is
imported, because several of its modules read those paths at import time.
`build()` then builds the browser the way tests/test_touch_browser_smoke.py
does, with real pygame on SDL's dummy driver instead of a fake.

Nothing here can reach the hardware or the network:

- the Surge, CPU and backlight monitors are fakes, and so is the display;
- the patch loader is the real one with its OSC client replaced by a
  recorder and no stage-gain sender;
- `guard()` makes any outgoing socket send and any subprocess raise, so a code
  path this file did not think of fails loudly instead of reaching out.
"""

from __future__ import annotations

import atexit
import json
import os
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
WIDTH, HEIGHT = 800, 480
FPS = 30

# --- the fake library ----------------------------------------------------------

#: Surge patches, folder -> names. Empty .fxp files: the scanner reads names
#: and folders only.
SURGE_LIBRARY: dict[str, list[str]] = {
    "Basses": ["Acid Reese", "Deep Sub", "Fingered Bass", "Rubber Bass", "Sync Bass",
               "Wobble", "Zap Bass"],
    "Keys": ["Electric Piano", "Glass Keys", "Soft Clav", "Tine Piano", "Vibes"],
    "Leads": ["Bright Saw", "Hollow Lead", "Mono Square", "Screamer", "Whistle"],
    "Pads": ["Air Choir", "Dark Swell", "Slow Strings", "Warm Pad", "Wide Pad"],
    "Plucks": ["Bell Pluck", "Harp Pluck", "Koto", "Marimba", "Short Pluck"],
    "Sequences": ["Arp Pulse", "Gated Chords", "Step Bass"],
}

#: The Surge patches in Quick Select.
QUICK_SELECT = ["Deep Sub", "Electric Piano", "Glass Keys", "Bright Saw",
                "Warm Pad", "Bell Pluck"]

#: SoundFonts, file name -> (bank, program, preset name).
SOUNDFONTS: dict[str, list[tuple[int, int, str]]] = {
    "FluidR3_GM.sf2": [
        (0, 0, "Yamaha Grand Piano"), (0, 1, "Bright Yamaha Grand"), (0, 4, "Rhodes EP"),
        (0, 16, "Drawbar Organ"), (0, 24, "Nylon String Guitar"), (0, 32, "Acoustic Bass"),
        (0, 48, "Strings"), (0, 52, "Choir Aahs"), (0, 56, "Trumpet"), (0, 73, "Flute"),
    ],
    "Big.sf2": [(0, 0, "Grand"), (0, 1, "Upright"), (0, 2, "Felt Piano")],
}

CONTROLLERS = [
    {"key": "Seaboard RISE 2:Seaboard RISE 2 MIDI 1", "name": "Seaboard RISE 2 MIDI 1",
     "kind": "mpe", "targets": ["surge"], "bound": True},
    {"key": "LUMI Keys BLOCK:LUMI Keys BLOCK MIDI 1", "name": "LUMI Keys BLOCK MIDI 1",
     "kind": "mpe", "targets": ["sampler_a"], "bound": True},
    {"key": "Keystation 61:Keystation 61 MIDI 1", "name": "Keystation 61 MIDI 1",
     "kind": "classic", "targets": ["sampler_b"], "bound": True},
]


def _sf2(path: Path, presets) -> None:
    """A SoundFont with a preset header and nothing else (tests/sf2_builder.py)."""
    records = b"".join(struct.pack("<20sHHHIII", name.encode(), program, bank, 0, 0, 0, 0)
                       for bank, program, name in presets)
    records += struct.pack("<20sHHHIII", b"EOP", 0, 0, 0, 0, 0, 0)
    phdr = b"phdr" + struct.pack("<I", len(records)) + records
    pdta = b"LIST" + struct.pack("<I", 4 + len(phdr)) + b"pdta" + phdr
    smpl = b"smpl" + struct.pack("<I", 8) + b"\0" * 8
    sdta = b"LIST" + struct.pack("<I", 4 + len(smpl)) + b"sdta" + smpl
    info = b"LIST" + struct.pack("<I", 4) + b"INFO"
    body = b"sfbk" + info + sdta + pdta
    path.write_bytes(b"RIFF" + struct.pack("<I", len(body)) + body)


class Paths:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.run = root / "run"
        self.surge_data = root / "surge-data"
        self.factory = self.surge_data / "patches_factory"
        self.sf2 = root / "sf2"


#: The tree `prepare()` made, for a step that needs it.
PATHS: list = []


def prepare(extra_library: dict[str, list[str]] | None = None) -> Paths:
    """Make the temporary tree and point the environment at it. Call once,
    before importing pygame or anything from patch_browser. `extra_library`
    adds folders of Surge patches for one shot (`Shot.library`), so the
    library every other shot sees stays as it is."""
    root = Path(tempfile.mkdtemp(prefix="docs-capture-"))
    atexit.register(shutil.rmtree, root, ignore_errors=True)
    p = Paths(root)
    PATHS[:] = [p]
    for d in (p.run, p.factory, p.sf2, root / "surge-docs" / "Patches"):
        d.mkdir(parents=True, exist_ok=True)
    for folder, names in {**SURGE_LIBRARY, **(extra_library or {})}.items():
        (p.factory / folder).mkdir()
        for name in names:
            (p.factory / folder / f"{name}.fxp").write_bytes(b"")
    for fname, presets in SOUNDFONTS.items():
        _sf2(p.sf2 / fname, presets)
    # Theme: Soft, with the default accent, Minimal style (white text).
    (root / ".patch_browser_ui.json").write_text(
        json.dumps({"theme_mode": "soft", "accent_style": "minimal"}))
    # What is playing: a Surge patch restored at start, a preset in each sampler.
    (root / ".patch_browser_last_patch.json").write_text(json.dumps(
        {"category": "Basses", "patch_path": str(p.factory / "Basses" / "Acid Reese.fxp")}))
    (root / ".patch_browser_sampler_soundfont").write_text(f"{p.sf2 / 'FluidR3_GM.sf2'}\n0 0\n")
    (root / ".patch_browser_sampler_b_soundfont").write_text(f"{p.sf2 / 'Big.sf2'}\n0 0\n")
    (p.run / "sampler-ready").write_text(
        f"{p.sf2 / 'FluidR3_GM.sf2'}\t0\n{p.sf2 / 'Big.sf2'}\t128\n")
    env = {
        "SDL_VIDEODRIVER": "dummy",
        "SDL_AUDIODRIVER": "dummy",
        "HOME": str(root),
        "MPE_HOME": str(root),
        "MPE_RUN_DIR": str(p.run),
        "MPE_STATE_DIR": str(root / "state"),
        "MPE_UPDATE_STATE_DIR": str(root / "state" / "update"),
        "MPE_RELEASE_JSON": str(root / "release.json"),
        "MPE_SURGE_RESOURCES": str(p.surge_data),
        "MPE_SURGE_DOCS": str(root / "surge-docs"),
        "MPE_PERSONAL_REPO": str(root / "no-library"),
        "MPE_SAMPLER_SF2": str(p.sf2 / "FluidR3_GM.sf2"),
        "MPE_SCREEN_RECORD_PIPE": str(root / "no-pipe"),
        "MPE_TOUCH_EVDEV": "0",
        "MPE_FX_HOST": "1",
        "MPE_ENV_FILE": "",  # never the laptop's /etc/mpe/mpe.env
        "PYGAME_HIDE_SUPPORT_PROMPT": "1",
        "TZ": "UTC",
    }
    os.environ.update(env)
    time.tzset()  # TZ=UTC takes effect now: a time on screen reads the same on any machine
    for key in ("MPE_TOUCH_WINDOWED", "MPE_TOUCH_SCRIPT", "DISPLAY", "WAYLAND_DISPLAY"):
        os.environ.pop(key, None)
    if str(REPO) not in sys.path:
        sys.path.insert(0, str(REPO))
    return p


# --- the guards ----------------------------------------------------------------

#: Canned answers for the system commands the UI asks, by the command's first
#: words. Anything else answers "failed", with no output. Nothing is executed.
#: An answer can be a function of the whole command, returning (code, output),
#: for a shot that stands in for a script (see `script_succeeds`).
COMMAND_ANSWERS: dict[tuple[str, ...], object] = {
    ("nmcli", "-t", "-f", "active,ssid"): (0, "yes:Studio\n"),
}

#: Every command the UI tried, for a shot that wants to know.
COMMANDS_SEEN: list[list[str]] = []


class FakePopen:
    """Popen's surface, answering from COMMAND_ANSWERS and running nothing."""

    def __init__(self, args, *a, text=None, universal_newlines=None, encoding=None, **k):
        argv = [str(x) for x in (args if isinstance(args, (list, tuple)) else [args])]
        COMMANDS_SEEN.append(argv)
        code, out = 1, ""
        for prefix, answer in COMMAND_ANSWERS.items():
            if tuple(argv[: len(prefix)]) == prefix:
                code, out = answer(argv) if callable(answer) else answer
                break
        self.args = args
        self.pid = 0
        self.returncode = code
        self._text = bool(text or universal_newlines or encoding)
        self._out = out if self._text else out.encode()
        self._err = "" if self._text else b""
        self.stdin = None
        self.stdout = None
        self.stderr = None

    def communicate(self, *a, **k):
        return self._out, self._err

    def wait(self, *a, **k):
        return self.returncode

    def poll(self):
        return self.returncode

    def kill(self):
        pass

    terminate = kill

    def send_signal(self, *_a):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


#: The faces the UI asks for first (TouchPatchBrowser._load_font, the terminal).
UI_FONTS = ("dejavusans", "dejavusansmono")


def guard() -> None:
    """Nothing leaves the process: no network send, and no subprocess is run
    (they get FakePopen's canned answers).

    pygame finds system fonts by running fc-list once, so the font list is
    read here, before subprocesses are cut off. The UI asks for DejaVu Sans
    first, as the appliance has it; without it every text width would differ,
    so it is an error, not a fallback."""
    import pygame

    pygame.font.init()
    for name in UI_FONTS:
        if not pygame.font.match_font(name):
            raise SystemExit(f"docs-capture: font {name!r} not found (install fonts-dejavu-core)")

    def no_net(self, *a, **k):
        raise OSError("docs-capture: network blocked")

    for name in ("connect", "connect_ex", "send", "sendto", "sendall"):
        setattr(socket.socket, name, no_net)
    subprocess.Popen = FakePopen  # type: ignore[misc]
    os.system = lambda *a, **k: 1  # type: ignore[assignment]
    for name in ("execv", "execve", "execvp", "execvpe", "fork", "forkpty", "posix_spawn", "posix_spawnp"):
        if hasattr(os, name):
            setattr(os, name, _refuse(name))


def _refuse(name):
    def refused(*a, **k):
        raise OSError(f"docs-capture: os.{name} blocked")
    return refused


# --- the clock -----------------------------------------------------------------

class Clock:
    """Stands in for time.monotonic/time.time/time.sleep. Each frame moves it on
    by exactly 1/FPS; a sleep just moves it on. Starts at a fixed instant so
    anything that prints a time prints the same one every run."""

    EPOCH = 1_797_000_000.0  # a fixed wall-clock instant (2026-12)

    def __init__(self) -> None:
        self.t = 1000.0

    def monotonic(self) -> float:
        return self.t

    def time(self) -> float:
        return self.EPOCH + self.t

    def sleep(self, s: float) -> None:
        self.t += max(0.0, float(s))

    def advance(self, s: float) -> None:
        self.t += s

    def install(self) -> None:
        time.monotonic = self.monotonic  # type: ignore[assignment]
        time.time = self.time  # type: ignore[assignment]
        time.sleep = self.sleep  # type: ignore[assignment]
        time.perf_counter = self.monotonic  # type: ignore[assignment]


# --- background work -------------------------------------------------------------

#: Seconds a stood-in background job (an audio switch) takes on the fake clock.
#: Shorter than the 3 to 5 s the appliance takes to restart Surge, to keep clips small.
JOB_S = 2.0

#: (due time, function) for the background jobs started and not yet run.
JOBS: list[tuple[float, object]] = []


class DeferredThread:
    """threading.Thread's surface for the UI's background jobs: the target runs
    on the main thread once the fake clock has moved on JOB_S, between two
    frames. A real thread would finish at a different frame each run."""

    def __init__(self, target=None, args=(), kwargs=None, daemon=None, name=None, **_k):
        self._call = (target, tuple(args), dict(kwargs or {}))

    def start(self) -> None:
        target, args, kwargs = self._call
        JOBS.append((_CLOCK[0].t + JOB_S, lambda: target(*args, **kwargs)))

    def join(self, *_a) -> None:
        pass

    def is_alive(self) -> bool:
        return False


_CLOCK: list = [None]


def run_due_jobs(clock) -> None:
    due = [job for job in JOBS if job[0] <= clock.t]
    for job in due:
        JOBS.remove(job)
        job[1]()


def script_succeeds(script: str, effect=None) -> None:
    """Answer `sudo <repo>/scripts/<script> ...` with success, as the appliance
    would, after calling effect(argv) for what the script changes (an env var
    the UI then reads back). Nothing runs."""
    path = str(REPO / "scripts" / script)

    def answer(argv):
        if effect is not None:
            effect(argv)
        return 0, ""

    COMMAND_ANSWERS[("sudo", path)] = answer


def systemctl_succeeds() -> None:
    """Answer the engine switches' `sudo -n systemctl ...` with success, as the
    appliance does when a unit starts or stops, and run their background batch
    on the fake clock (DeferredThread) so it ends at the same frame every run.
    Nothing runs."""
    import threading

    from patch_browser import engine_slots

    COMMAND_ANSWERS[("sudo", "-n", "systemctl")] = (0, "")
    engine_slots.threading = SimpleNamespace(Thread=DeferredThread, Lock=threading.Lock)


#: The Wi‑Fi networks a scan finds: (name, signal %, security, in use, saved).
#: Made-up names; "Studio" is the one the unit is on (see COMMAND_ANSWERS).
WIFI_NETWORKS = [
    ("Studio", 82, "WPA2", True, True),
    ("Rehearsal Room", 64, "WPA2", False, False),
    ("Venue Guest", 51, "--", False, False),
    ("Backstage", 38, "WPA2 WPA3", False, False),
]


def wifi_answers() -> None:
    """Answer the Wi‑Fi screen's nmcli calls from WIFI_NETWORKS (a scan, the
    saved profiles, a saved network's key) and run its scan on the fake clock
    (DeferredThread), so the list appears at the same frame every run. Nothing
    runs and nothing is joined."""
    import threading

    from patch_browser import touch_browser_wifi_modal

    rows = []
    for i, (ssid, signal, security, in_use, _saved) in enumerate(WIFI_NETWORKS, start=1):
        bssid = "\\:".join(["02", "00", "00", "00", "00", f"{i:02d}"])
        rows.append(f"{bssid}:{ssid}:{signal}:{security}:{'*' if in_use else ''}")
    scan = (0, "\n".join(rows) + "\n")
    COMMAND_ANSWERS[("nmcli", "-t", "-f", "BSSID,SSID,SIGNAL,SECURITY,IN-USE")] = scan
    COMMAND_ANSWERS[("sudo", "-n", "nmcli", "-t", "-f", "BSSID,SSID,SIGNAL,SECURITY,IN-USE")] = scan
    saved = [ssid for ssid, *_r, is_saved in WIFI_NETWORKS if is_saved]
    COMMAND_ANSWERS[("nmcli", "-t", "-f", "NAME,TYPE", "connection", "show")] = (
        0, "".join(f"{ssid}:802-11-wireless\n" for ssid in saved))
    for ssid in saved:
        COMMAND_ANSWERS[("nmcli", "-s", "-g", "802-11-wireless-security.psk", "connection", "show", ssid)] = (
            0, "not-a-real-key\n")
    touch_browser_wifi_modal.threading = SimpleNamespace(Thread=DeferredThread, Lock=threading.Lock)


#: What a released unit reports: /usr/lib/mpe/release.json's fields.
RELEASE = {"version": "2026.12.01.1", "build": 101}


def released_unit(browser, paths: Paths | None = None) -> None:
    """Make the Software rows read as on a unit installed from a release image
    instead of "Development checkout". The UI decides that from two inputs
    (patch_browser/update_status.py): release.json exists, and the kernel
    command line names one boot slot (`mpe.slot=`). Both are faked here, in
    the temporary tree, with a last check that found nothing newer; the
    browser's update reader is rebuilt to read them. Product code is untouched."""
    from patch_browser.update_status import UpdatePaths, UpdateStatusReader

    paths = paths or PATHS[0]
    state, run = paths.root / "state" / "update", paths.run
    state.mkdir(parents=True, exist_ok=True)
    release = Path(os.environ["MPE_RELEASE_JSON"])
    release.write_text(json.dumps(RELEASE))
    cmdline = paths.root / "cmdline"
    cmdline.write_text("console=tty1 root=/dev/mmcblk0p2 mpe.slot=a quiet\n")
    # A fixed past date: the row prints it as a date, not "today", on any day.
    (state / "status.json").write_text(json.dumps({
        "installed": RELEASE, "result": "current", "checked_at": "2026-12-01T18:00:00Z"}))
    browser._update_reader = UpdateStatusReader(UpdatePaths(
        state_dir=state, run_dir=run, release_json=release, cmdline=cmdline,
        dev_flag=paths.root / "no-dev-mode", dev_checkout=paths.root / "no-dev-checkout"))
    browser._update_layout_stale = True


# --- the app -------------------------------------------------------------------

class FakeOsc:
    """Records what the loader would have sent to Surge."""

    def __init__(self) -> None:
        self.sent: list[tuple[str, list]] = []

    def send_message(self, address, args) -> None:
        self.sent.append((address, list(args) if isinstance(args, (list, tuple)) else [args]))


def build(paths: Paths, clock: Clock, favorites: list[str] | tuple[str, ...] = ()):
    """The browser, built and laid out, on an 800x480 off-screen surface.
    `favorites` adds patches to Quick Select for one shot (`Shot.favorites`)."""
    import pygame

    pygame.init()
    screen = pygame.display.set_mode((WIDTH, HEIGHT))

    from patch_browser import midi_routing, surge_audio, touch_browser_prefs
    from patch_browser import touch_browser_app as app
    from patch_browser import engine_slots, patch_loader, soundfont_catalog
    from patch_browser.engine_state_monitor import EngineStateMonitor
    from patch_browser.looper_clock_monitor import LooperClockMonitor

    # The audio switches' background jobs run on the fake clock (DeferredThread),
    # and audio settings never come from the laptop's /etc/mpe/mpe.env.
    _CLOCK[0] = clock
    touch_browser_prefs.threading = SimpleNamespace(Thread=DeferredThread)
    surge_audio.MPE_ENV_PATH = paths.root / "no-mpe.env"

    # The Sampler's SoundFonts come from the fixture only, never the laptop's.
    roots = (("system", paths.sf2),)
    engine_slots.SYSTEM_SF_ROOTS = roots
    engine_slots.SYSTEM_SF_DIRS = (paths.sf2,)
    if hasattr(soundfont_catalog, "SYSTEM_SF_DIRS"):
        soundfont_catalog.SYSTEM_SF_DIRS = (paths.sf2,)

    midi_routing.write_live_devices(
        [dict(row) for row in CONTROLLERS], sampler_enabled=True, sampler_provisioned=True,
    )

    class Loader(patch_loader.PatchLoader):
        """The real loader, minus Surge: sends are recorded, a load is confirmed."""

        def __init__(self, **kw):
            kw["stage_sender"] = None
            super().__init__(**kw)
            self.osc_client = FakeOsc()
            self.osc_enabled = True

        def _confirm_patch_loaded(self, *a, **k):
            return True

    surge = mock.Mock()
    surge.get_status_summary.return_value = {"status": "Running", "details": "ok", "can_restart": False}
    surge.get_pid.return_value = 4242
    surge.check_health.return_value = (True, "ok")
    cpu = mock.Mock()
    cpu.snapshot.return_value = {"online": True, "percent": 12.5}
    backlight = mock.Mock()
    backlight.get_percent.return_value = 100
    patches = [
        mock.patch.object(app, "PatchLoader", Loader),
        mock.patch.object(app, "SurgeMonitor", return_value=surge),
        mock.patch.object(app, "SurgeCpuMonitor", return_value=cpu),
        mock.patch.object(app, "BacklightController", return_value=backlight),
        mock.patch.object(app, "evdev_bridge_enabled", return_value=False),
        mock.patch.object(app, "acquire_browser_display", return_value=screen),
        mock.patch.object(app, "clear_browser_ready_flag"),
        mock.patch.object(app, "signal_browser_ready"),
        mock.patch.object(app, "clear_update_ready"),
        mock.patch.object(app, "signal_update_ready"),
        mock.patch.object(LooperClockMonitor, "start"),
        mock.patch.object(EngineStateMonitor, "start"),
        mock.patch.object(app.TouchPatchBrowser, "_start_background_scan"),
        mock.patch.object(app.TouchPatchBrowser, "_wait_for_initial_scan"),
        mock.patch.object(app.TouchPatchBrowser, "_paint_boot_splash_frame"),
        mock.patch.object(app.TouchPatchBrowser, "_start_evdev_touch_bridge"),
    ]
    for p in patches:
        p.start()
    browser = app.TouchPatchBrowser()
    # The scans the browser starts in threads, run to the end here, so the
    # first frame already has every library.
    for provider in browser.providers.values():
        provider.start_scan()
        provider.catalog.wait_for_scan(timeout=60)
    # Quick Select, added the way the heart adds a patch; then the scan again,
    # as the browser rescans after a change.
    scanner = browser.surge_scanner
    for name in [*QUICK_SELECT, *favorites]:
        scanner.add_patch_to_favorites(surge_patch(browser, name))
    scanner.scan_patches()
    browser._scan_dirty = True
    browser._boot_splash_done = True
    return browser


# --- driving the run loop ------------------------------------------------------

class Finger:
    """Where the scripted finger is, for the marker."""

    def __init__(self) -> None:
        self.down = False
        self.pos: tuple[int, int] | None = None
        self.down_at = 0.0
        self.trail: list[tuple[int, int]] = []
        self.taps: list[tuple[tuple[int, int], float]] = []  # (pos, time lifted)
        self.hold_s = 0.0  # >0 while a long-press is scripted: the ring fills over it


class Driver:
    """Runs the browser's own `run()` loop, one scripted frame at a time.

    `pygame.event.get` hands the loop the next frame's events from a script
    (an iterator of event lists), and `pygame.time.Clock` is replaced by one
    whose `tick` hands the frame just drawn to `on_frame` and moves the clock on
    by exactly 1/FPS. The loop itself is untouched.
    """

    def __init__(self, browser, clock: Clock) -> None:
        self.b = browser
        self.clock = clock
        self.finger = Finger()

    def run(self, frames, on_frame=None) -> int:
        """Run until `frames` (an iterable of per-frame event lists) runs out.
        Returns the number of frames drawn."""
        import pygame

        source = iter(frames)
        state = {"done": False, "count": 0}
        driver = self

        def get(*_a, **_k):
            try:
                return next(source)
            except StopIteration:
                state["done"] = True
                driver.b._running = False
                return []

        class TickClock:
            def tick(self, *_a):
                if not state["done"]:
                    state["count"] += 1
                    if on_frame is not None:
                        on_frame(driver)
                driver.clock.advance(1.0 / FPS)
                run_due_jobs(driver.clock)
                return int(1000 / FPS)

            def get_time(self):
                return int(1000 / FPS)

        self.b._running = True
        with mock.patch.object(pygame.event, "get", get), \
                mock.patch.object(pygame.time, "Clock", TickClock), \
                mock.patch.object(pygame, "quit"), \
                mock.patch("signal.signal"):
            self.b.run()
        return state["count"]

    def idle(self, n: int) -> None:
        self.run([[]] * n)


# --- the state every shot starts from --------------------------------------------

def surge_patch(browser, name: str) -> dict:
    """The scanner's entry for a fixture patch, by name."""
    for rows in browser.surge_scanner.patches.values():
        for row in rows:
            if row.get("name") == name and not row.get("favorite_view"):
                return row
    raise KeyError(name)


def set_fader(browser, engine: str, channel_id: str, value: float) -> None:
    """Move one slot's fader the way the Rack's own fader does: its control,
    through that slot's view."""
    from patch_browser.mixer_controls import SlotView

    view = SlotView(browser, engine)
    for control in browser.providers[engine].mixer_controls():
        if control.spec.channel_id == channel_id:
            control.write(view, value, persist=True)
            if hasattr(control, "persist"):
                control.persist(view)
            return
    raise KeyError(channel_id)


def seed(browser, paths: Paths) -> None:
    """What the screenshots show: Acid Reese in Surge, a piano in each sampler,
    Tube drive at 50% and some Mod on each slot, and three saved scenes, the
    current one loaded."""
    from patch_browser import rack_scenes as rs
    from patch_browser.fx_host_protocol import EFFECT_TUBE_DRIVE
    from patch_browser.mixer_controls import SlotView

    for engine, mod in (("surge", 93), ("sampler", 40), ("sampler_b", 40)):
        fx = SlotView(browser, engine).fx_model
        if not fx.is_on(EFFECT_TUBE_DRIVE):
            fx.toggle_effect(EFFECT_TUBE_DRIVE)
        set_fader(browser, engine, "effect", 0.5)
        set_fader(browser, engine, "patch_mod", mod)

    # The Vol chip at -21 dB.
    from patch_browser.mixer_controls import VolumeControl

    vol = VolumeControl()
    trim = next(i / 1000 for i in range(1001) if vol.format(i / 1000) == "-21")
    vol.write(browser, trim, persist=True)

    store = browser.scene_store
    font_a = str(paths.sf2 / "FluidR3_GM.sf2")
    older = [
        ("Glass Keys", rs.SceneState(surge=_scene_surge(browser, "Glass Keys"), sampler_on=False)),
        ("Warm Pad +1", rs.SceneState(
            surge=_scene_surge(browser, "Warm Pad"), sampler_on=True,
            a=rs.SlotPreset(font_a, 0, 48, "Strings"), b=None)),
    ]
    for name, state in older:
        store.put(rs.RackScene(store.new_id(), name, state, True, store.take_use()))
    browser._save_current_as_scene()
    clear_toast(browser)


def _scene_surge(browser, name: str):
    from patch_browser import rack_scenes as rs

    row = surge_patch(browser, name)
    return rs.SurgePatch(row["path"], row.get("stable_key"), row["name"], row.get("category", ""))


def clear_toast(browser) -> None:
    browser.toast_message = ""
    browser.toast_until = 0.0
    browser.toast_action = None
