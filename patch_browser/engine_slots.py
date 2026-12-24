"""The now-playing slots in the top bar, and the Sampler's SoundFont state.

What a slot says (each engine's provider asks for its own), which SoundFont the
sampler plays, and where the Sampler looks for SoundFonts. Nothing here draws.

Decisions that live elsewhere and are only read here:

  whether the sampler exists    `midi_routing.read_live_devices().sampler_provisioned`
                                (the router relays `engine_switch.provisioned`).
                                An owner-off sampler still exists: its slot
                                stays and reads Off, and its Settings switch (or a tap
                                on a preset) turns it on
  which controller feeds it     the live device row's `target`, as the router
                                published it; nothing here reads the saved routes
  which SoundFont is playing    CHOICE_FILE if it names a readable file, else
                                the `MPE_SAMPLER_SF2` default. `start-sampler.sh`
                                applies the same rule at engine start; this file
                                is how the touch UI hands it a choice.

Two Sampler slots share one engine. Sampler A is today's sampler: its names and
meaning are unchanged, and every function here defaults to it. Sampler B has its
own choice file (`CHOICE_FILE_B`) and no default font: it is empty until a preset
is chosen.

The choice file is plain text a shell script reads: line 1 the font's path,
optional line 2 `bank program`. Switching FONT changes it in the running engine,
for the slot that changed only: the engine's stdin is a FIFO in the run
directory (`start-sampler.sh`), and `swap_fonts` writes the FluidSynth shell's
`unload` and `load` to it, then rewrites the ready marker. Only when that
cannot be done (no channel, no reader, a load that never reports) does it
restart `mpe-sampler.service`, which cuts both slots. Switching only the PRESET
does neither: the router sees the file's mtime move and sends bank select +
program change.
"""

from __future__ import annotations

import errno
import os
import re
import secrets
import subprocess
import tempfile
import collections
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping

from patch_browser import engine_switch, midi_routing
from patch_browser.patch_scanner import resolve_personal_repo
from patch_browser.soundfont_presets import Preset, default_preset, find_preset, read_presets

ENGINE_SURGE = engine_switch.ENGINE_SURGE
ENGINE_SAMPLER = engine_switch.ENGINE_SAMPLER
#: Sampler B's tab. Not an `engine_switch` engine: it has no unit and no switch
#: of its own, it shares the Sampler's (one process, one Settings row).
ENGINE_SAMPLER_B = "sampler_b"

#: The two Sampler slots, named as the routing names them. Every function below
#: that reads or writes one slot's state takes `slot`, and means Sampler A when
#: it is not given: today's Sampler is Sampler A, its files keep their names.
SLOT_A = midi_routing.TARGET_SAMPLER_A
SLOT_B = midi_routing.TARGET_SAMPLER_B

#: The one Python owner (the router imports it); `start-sampler.sh` spells it
#: once more, because a unit start has no Python to ask, and a test holds the two.
DEFAULT_SF2 = "/usr/share/sounds/sf2/FluidR3_GM.sf2"
#: The system SoundFont directories, each with the label its presets' keys
#: carry. The labels differ: two files of one name, one in each directory,
#: must not share a key (and so a favourite, an FX setup and a Norm trim).
SYSTEM_SF_ROOTS = (
    ("system", Path("/usr/share/sounds/sf2")),
    ("system-sf3", Path("/usr/share/sounds/sf3")),
)
#: The directories alone: the one list the catalog scans.
SYSTEM_SF_DIRS = tuple(directory for _label, directory in SYSTEM_SF_ROOTS)
SF_SUFFIXES = (".sf2", ".sf3")
MAX_LISTED = 300

CHOICE_FILE = (Path(os.environ["MPE_SAMPLER_SF2_CHOICE"]) if os.environ.get("MPE_SAMPLER_SF2_CHOICE")
               else engine_switch.appliance_home() / ".patch_browser_sampler_soundfont")
#: Sampler B's choice, the same two-line format. B has no default font: with no
#: choice (or an unreadable one) the slot is empty.
CHOICE_FILE_B = (Path(os.environ["MPE_SAMPLER_B_SF2_CHOICE"]) if os.environ.get("MPE_SAMPLER_B_SF2_CHOICE")
                 else engine_switch.appliance_home() / ".patch_browser_sampler_b_soundfont")


def choice_file(slot: str = SLOT_A) -> Path:
    """Where a slot's choice is saved. Looked up per call, so a test (or a
    caller) that replaces the module's path is followed."""
    return CHOICE_FILE_B if slot == SLOT_B else CHOICE_FILE

SURGE_LABEL = "SURGE"
SAMPLER_LABELS = {SLOT_A: "SAMPLER A", SLOT_B: "SAMPLER B"}
EMPTY_TITLE = "Empty"
NO_CONTROLLER = "No controller"
OFF_TITLE = "Off"


# --- which SoundFont ----------------------------------------------------------

#: What Sampler A's choice file says once its slot was emptied (the Rack's
#: "Empty this slot"). A is the engine's positional font and has a default, so
#: "no file" cannot mean empty for it, as it does for B. `start-sampler.sh` reads
#: it at engine start: B's font (if any) becomes the positional font at offset 0,
#: and with B empty too the engine loads the default font that no slot plays
#: (`sampler_fonts.plan_fonts_a_empty`). The slot stays empty (nothing is sent
#: to it) until a preset is tapped.
A_EMPTY = "@empty"


def default_soundfont() -> Path:
    return Path((os.environ.get("MPE_SAMPLER_SF2") or "").strip() or DEFAULT_SF2)


def _readable_file(path: Path) -> bool:
    return path.is_file() and os.access(path, os.R_OK)


@dataclass(frozen=True)
class Choice:
    """What a tap on a preset saved: a SoundFont and, once a preset was picked, its
    bank and program (both None for an old one-line file)."""

    font: Path
    bank: int | None = None
    program: int | None = None


def load_choice(path: Path | None = None, slot: str = SLOT_A) -> Choice | None:
    """The saved choice, or None when nothing is saved. Line 1 is the font's
    path (what `start-sampler.sh` reads); line 2, if any, is `bank program`."""
    try:
        lines = (path or choice_file(slot)).read_text(encoding="utf-8").splitlines()
        font = lines[0].strip()
    except (OSError, IndexError, UnicodeDecodeError):
        return None
    if not font:
        return None
    try:
        bank, program = (int(n) for n in lines[1].split())
    except (IndexError, ValueError):
        bank = program = None
    return Choice(Path(font), bank, program)


def choice_stamp(path: Path | None = None, slot: str = SLOT_A) -> int | None:
    try:
        return (path or choice_file(slot)).stat().st_mtime_ns
    except OSError:
        return None


def set_choice(sf: Path, path: Path | None = None, preset: Preset | None = None,
               slot: str = SLOT_A) -> None:
    """Save the chosen SoundFont and preset (atomic: temp file + rename)."""
    target = path or choice_file(slot)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=target.parent, prefix=f".{target.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(f"{sf}\n")
            if preset is not None:
                handle.write(f"{preset.bank} {preset.program}\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, target)
    except Exception:
        Path(tmp).unlink(missing_ok=True)
        raise


@dataclass(frozen=True)
class EffectiveSoundfont:
    path: Path
    #: True when a saved choice exists but cannot be used, so the default plays.
    fallback: bool
    #: The preset in force: the saved one if the font has it, else the font's
    #: first. None when the file's presets cannot be read.
    preset: Preset | None = None


def effective_soundfont(choice_path: Path | None = None, slot: str = SLOT_A) -> EffectiveSoundfont | None:
    """What a slot plays. Sampler A plays something: its saved choice, or the
    default font; None only once it was emptied (`A_EMPTY`). Sampler B has no
    default: None when nothing readable is chosen (the slot is empty)."""
    chosen = load_choice(choice_path, slot)
    if slot == SLOT_A and chosen is not None and str(chosen.font) == A_EMPTY:
        return None
    if chosen is not None and _readable_file(chosen.font):
        font, fallback = chosen.font, False
    elif slot == SLOT_B:
        return None
    else:
        font, fallback = default_soundfont(), chosen is not None
        chosen = None
    presets = read_presets(font)
    preset = default_preset(presets)
    if chosen is not None:
        preset = find_preset(presets, chosen.bank, chosen.program) or preset
    return EffectiveSoundfont(font, fallback, preset)


def sampler_preset(choice_path: Path | None = None, slot: str = SLOT_A) -> Preset | None:
    """The preset the engine should be playing, or None when the font cannot be
    read (or Sampler B is empty). The router sends it; the navigator and the
    slot show it."""
    effective = effective_soundfont(choice_path, slot)
    return None if effective is None else effective.preset


def soundfont_display_name(path: Path) -> str:
    """`FluidR3_GM.sf2` -> `FluidR3 GM`."""
    return " ".join(path.stem.replace("_", " ").replace("-", " ").split()) or path.name


# --- the SoundFont list --------------------------------------------------------

def soundfont_roots(module_repo: Path | None = None) -> list[tuple[str, Path]]:
    """Where SoundFonts are looked for, each with the label its presets' keys
    carry (`sampler_items.preset_key`): the system directories and the personal
    library checkout's `assets/soundfonts` (the checkout is found the way the
    patch scanner finds it)."""
    roots = list(SYSTEM_SF_ROOTS)
    personal = resolve_personal_repo(module_repo)
    if personal is not None:
        roots.append(("library", personal / "assets" / "soundfonts"))
    return roots


def soundfont_dirs(module_repo: Path | None = None) -> list[Path]:
    """The directories of `soundfont_roots`: the one list the catalog scans."""
    return [directory for _label, directory in soundfont_roots(module_repo)]


def list_soundfonts(dirs: list[Path] | None = None) -> list[Path]:
    """Every .sf2/.sf3 under the directories, one entry per real file, sorted
    by display name. Walks the disk: call when the catalog scans, not per frame."""
    seen: dict[Path, Path] = {}
    for root in dirs if dirs is not None else soundfont_dirs():
        if not root.is_dir():
            continue
        for found in sorted(root.rglob("*")):
            if found.suffix.lower() in SF_SUFFIXES and _readable_file(found):
                seen.setdefault(found.resolve(), found)
    ordered = sorted(seen.values(), key=lambda p: (soundfont_display_name(p).lower(), str(p)))
    return ordered[:MAX_LISTED]


# --- slot text ----------------------------------------------------------------

def controller_short_name(name: str) -> str:
    """`LUMI Keys BLOCK MIDI 1` -> `LUMI`: the brand word, enough to tell
    controllers apart on a 110 px slot."""
    words = name.split()
    while len(words) > 1 and (words[-1].isdigit() or words[-1].upper() == "MIDI"):
        words.pop()
    return words[0] if words else name


def sampler_controllers(devices: tuple[Mapping[str, object], ...], slot: str = SLOT_A) -> list[str]:
    return slot_controllers(devices, slot)


def slot_controllers(devices: tuple[Mapping[str, object], ...], slot: str) -> list[str]:
    """Short names of the connected controllers the router says play a slot (a
    target: Surge or a Sampler slot).
    The router's published `target` is the only answer: which route beats which
    is decided once, by `midi_router.sampler_targets`, never again here. A
    controller that plays several slots is listed on each of them."""
    names: list[str] = []
    for row in devices:
        key = str(row.get("key", ""))
        if slot not in midi_routing.row_targets(row):
            continue
        short = controller_short_name(str(row.get("name") or midi_routing.device_display_name(key)))
        if short and short not in names:
            names.append(short)
    return names


def controllers_text(names: list[str]) -> str:
    if not names:
        return NO_CONTROLLER
    if len(names) <= 2:
        return ", ".join(names)
    return f"{names[0]}, {names[1]} +{len(names) - 2}"


@dataclass(frozen=True)
class Slot:
    engine: str
    label: str
    title: str
    subtitle: str
    #: The controllers the slot plays, as its subtitle ends with them. Empty when
    #: the line says something else (a recovery hint), so it is not a button.
    controllers: str = ""


def surge_slot(info: Mapping[str, object] | None, subtitle_override: str | None = None,
               live: midi_routing.LiveDevices | None = None) -> Slot:
    """Patch name big, `category · controllers` small (with `live`; without it
    the category alone)."""
    info = info or {}
    title = str(info.get("name") or "No patch loaded")
    detail = str(info.get("category") or ("" if info else "Select a patch from the left list"))
    if subtitle_override or live is None:
        return Slot(ENGINE_SURGE, SURGE_LABEL, title, subtitle_override or detail)
    controllers = controllers_text(slot_controllers(live.devices, midi_routing.TARGET_SURGE))
    return Slot(ENGINE_SURGE, SURGE_LABEL, title, f"{detail} \u00b7 {controllers}" if detail else controllers,
                controllers)


def sampler_slot(live: midi_routing.LiveDevices, sf: EffectiveSoundfont | None, off: bool = False,
                 slot: str = SLOT_A) -> Slot:
    """Preset name big, `font · controllers` small. A font whose presets cannot
    be read shows its own name big and just the controllers. Sampler B with no
    font reads Empty."""
    controllers = controllers_text(sampler_controllers(live.devices, slot))
    engine = ENGINE_SAMPLER_B if slot == SLOT_B else ENGINE_SAMPLER
    label = SAMPLER_LABELS[slot]
    if off:
        return Slot(engine, label, OFF_TITLE, controllers, controllers)
    if sf is None:
        return Slot(engine, label, EMPTY_TITLE, controllers, controllers)
    font = soundfont_display_name(sf.path) + (" (default)" if sf.fallback else "")
    if sf.preset is None:
        return Slot(engine, label, font, controllers, controllers)
    return Slot(engine, label, sf.preset.name, f"{font} \u00b7 {controllers}", controllers)


def build_slots(providers, live: midi_routing.LiveDevices, hint: str | None = None) -> list[Slot]:
    """One slot per provider that has one on this unit, in tab order. The
    providers decide: Surge always, the sampler whenever the unit has one,
    switched off or not (the Off slot is how the owner turns it back on)."""
    return [slot for slot in (provider.slot(live, hint) for provider in providers) if slot is not None]


@dataclass(frozen=True)
class RackSlots:
    """Which slots the Rack shows, in tab order, and what its "+" does."""

    engines: tuple[str, ...]
    #: None (no "+"), ADD_SAMPLER_ON (the Sampler is off), or ADD_SAMPLER_A /
    #: ADD_SAMPLER_B (the first Sampler slot with no preset).
    add: str | None = None


#: Both Sampler slots, in tab order.
SAMPLER_ENGINES = (ENGINE_SAMPLER, ENGINE_SAMPLER_B)

ADD_SAMPLER_ON = "sampler_on"
ADD_SAMPLER_A = "sampler_a"
ADD_SAMPLER_B = "sampler_b"

#: The slot a "+" action opens a Patch screen for.
ADD_ENGINE = {ADD_SAMPLER_A: ENGINE_SAMPLER, ADD_SAMPLER_B: ENGINE_SAMPLER_B}


def rack_slots(providers, live: midi_routing.LiveDevices) -> RackSlots:
    """The slots in use. Surge always. A Sampler slot while the unit has a
    sampler, it is on, and the slot has a preset (either slot can be emptied on
    its own, and the other keeps playing). The "+" is offered while the unit has
    a sampler: turning it on when it is off, otherwise filling the first empty
    slot, A before B."""
    by_engine = {p.engine: p for p in providers}
    engines: list[str] = []
    if ENGINE_SURGE in by_engine:
        engines.append(ENGINE_SURGE)
    sampler = by_engine.get(ENGINE_SAMPLER)
    if sampler is None or not live.sampler_provisioned:
        return RackSlots(tuple(engines))
    if sampler.off:
        return RackSlots(tuple(engines), ADD_SAMPLER_ON)
    add = None
    for engine, action in ((ENGINE_SAMPLER, ADD_SAMPLER_A), (ENGINE_SAMPLER_B, ADD_SAMPLER_B)):
        provider = by_engine.get(engine)
        if provider is None:
            continue
        if provider.effective_font() is not None:
            engines.append(engine)
        elif add is None:
            add = action
    return RackSlots(tuple(engines), add)


# --- geometry -----------------------------------------------------------------

SLOT_GAP = 6
SLOT_MAX_W = 176
SLOT_MIN_W = 72


def slot_widths(available: int, naturals: list[int], *, reserve: int) -> list[int]:
    """Width of each slot: its natural width, within [SLOT_MIN_W, SLOT_MAX_W],
    shrunk, the widest first, so that `reserve` px stay free for what shares the
    bar: a short name keeps the room it needs while a long one gives way."""
    count = len(naturals)
    if count == 0:
        return []
    widths = [max(SLOT_MIN_W, min(SLOT_MAX_W, n)) for n in naturals]
    room = available - reserve - SLOT_GAP * (count - 1)
    over = sum(widths) - room
    while over > 0 and any(w > SLOT_MIN_W for w in widths):
        widest = max(widths)
        for i, w in enumerate(widths):
            if over > 0 and w == widest:
                widths[i] -= 1
                over -= 1
    return widths


# --- switching ----------------------------------------------------------------

_failures: "collections.deque[str]" = collections.deque(maxlen=8)


def take_failure() -> str | None:
    """The oldest unreported failure of a background switch (a refused sudo, a
    non-zero systemctl, a timeout, or a choice saved but not published), or
    None. The UI thread polls this: the worker thread never touches the UI."""
    try:
        return _failures.popleft()
    except IndexError:
        return None


def _apply_background(engine: str, on: bool, verb: str | None = None) -> bool:
    """Run the authority's `sudo -n systemctl` batch for an engine, in the
    background because a unit's stop can take seconds. Returns False only when
    it could not be started. `-n`: a sudo password prompt must fail at once, not
    hold this thread until the timeout."""
    commands = engine_switch.apply_argv(engine, on, verb)

    def run() -> None:
        for argv in commands:
            try:
                code = subprocess.run(argv, check=False, capture_output=True, timeout=30).returncode
            except (OSError, subprocess.SubprocessError) as exc:
                _failures.append(f"{engine}: {type(exc).__name__}")
                return
            if code:
                _failures.append(f"{engine}: systemctl exited {code}")
                return

    try:
        threading.Thread(target=run, name=f"engine-{engine}", daemon=True).start()
    except RuntimeError:
        return False
    return True


def _remember(engine: str, off: bool) -> bool:
    """Persist the switch first: the units' gate reads it at every start."""
    try:
        published = engine_switch.set_off(engine, off)
    except OSError:
        return False
    if not published:
        _failures.append(f"{engine}: saved, but status readers were not updated")
    return True


def font_running(path: Path, *, sampler_off: bool, slot: str = SLOT_A) -> bool:
    """`path` is loaded by the engine (or is loading for the slot): selecting a
    preset in it is a program change, instant, with nothing to wait for. A font
    the ready marker lists counts at whichever offset it was loaded, so Sampler B
    can take Sampler A's font (and the reverse) with no restart. Sampler B,
    empty, has nothing running of its own."""
    if sampler_off:
        return False
    current = effective_soundfont(slot=slot)
    if current is not None and not current.fallback and _same_font(current.path, path):
        return True
    return _loaded_key(path, marker_offsets() or {}) is not None


def ready_path() -> Path:
    override = os.environ.get("MPE_SAMPLER_READY_FILE")
    if override:
        return Path(override)
    from patch_browser.mpe_run_dir import run_dir

    return run_dir() / "sampler-ready"


#: How long the UI waits for `font_ready` after a request. `start-sampler.sh`
#: waits for the same signal (its READY_WAIT_S) for less, never more.
LOAD_TIMEOUT_S = 90.0


def cmd_fifo_path() -> Path:
    """The engine's command channel: the FIFO `start-sampler.sh` makes in the run
    directory and holds open as the engine's stdin."""
    override = os.environ.get("MPE_SAMPLER_CMD_FIFO")
    if override:
        return Path(override)
    from patch_browser.mpe_run_dir import run_dir

    return run_dir() / "sampler-cmd"


def engine_generation() -> str | None:
    """Which engine process the command channel belongs to: the stamp
    `start-sampler.sh` writes beside the FIFO at every start (its pid and start
    time). It is the same for the life of one engine and differs for the next,
    even when ALSA gives the restarted engine the same client id. Not the FIFO's
    inode (a filesystem may reuse it straight after rm; CI's did) and not its
    change time (every swap command written to it moves that; seen on the device
    2026-12-05). None when there is no stamp (an engine from before there was one)."""
    try:
        text = Path(f"{cmd_fifo_path()}.gen").read_text(encoding="utf-8").strip()
    except (OSError, ValueError):
        return None
    return text or None


def marker_offsets(marker: Path | None = None) -> dict[str, int] | None:
    """The fonts the engine has loaded, from the ready marker: {path: bank
    offset}. None when there is no marker (the engine is not ready, or never
    wrote one). One `path<TAB>offset` line per font; a line with no offset is
    offset 0. The one place the offsets are read: nothing recomputes them."""
    try:
        text = (marker or ready_path()).read_text()
    except (OSError, ValueError):
        # ValueError covers UnicodeDecodeError: a torn or garbled marker must not
        # take the router daemon down, it is simply not a marker.
        return None
    fonts: dict[str, int] = {}
    for line in text.splitlines():
        path, _, offset = line.partition("\t")
        if not path.strip():
            continue
        try:
            fonts[str(Path(path))] = int(offset) if offset.strip() else 0
        except ValueError:
            continue
    return fonts


def font_ready(path: Path, since: float, marker: Path | None = None) -> bool:
    """The engine has `path` loaded, as of a request made at wall-clock `since`.

    The signal is a marker file scripts/start-sampler.sh writes once the engine's
    JACK ports exist AND every font it loads from a config file has logged its
    load line (the ports appear before those fonts finish loading). It lists each
    loaded font, `path<TAB>offset`. The script removes the marker when it starts,
    so a marker listing this font written after `since` is from the engine that
    was started for this request. A watcher that asks every frame resolves
    `ready_path()` once and passes it as `marker`: a frame then costs one stat
    and one small read, not a run-directory lookup."""
    marker = marker or ready_path()
    try:
        if marker.stat().st_mtime < since:
            return False
    except OSError:
        return False
    fonts = marker_offsets(marker)
    return fonts is not None and _loaded_key(path, fonts) is not None


# --- a font change in the running engine ------------------------------------------

#: How long one shell query (`fonts`, `unload`) may take to answer. A load has
#: LOAD_TIMEOUT_S.
QUERY_TIMEOUT_S = 8.0
#: How often the engine's output is looked at while a command is pending. Only a
#: background thread waits, never the UI.
_POLL_S = 0.02

SWAP_LINK_STEM = "sampler-swap"
ENGINE_LOG_NAME = "sampler-engine.log"

_LOADED_RE = re.compile(r"loaded SoundFont has ID (\d+) and bankofs=(\d+)")
_FONT_ROW_RE = re.compile(r"^\s*(\d+)\s+(\S.*?)\s*$")


def engine_log_path() -> Path:
    """The engine's own output, as `start-sampler.sh` tees it."""
    from patch_browser.mpe_run_dir import run_dir

    return run_dir() / ENGINE_LOG_NAME


class SwapFailed(Exception):
    """A swap that could not be made in the running engine: the caller restarts."""


def _same_font(a: str | Path, b: str | Path) -> bool:
    if str(a) == str(b):
        return True
    try:
        return Path(a).resolve() == Path(b).resolve()
    except OSError:
        return False


def font_key(path: str | Path) -> str:
    """One spelling per font file: the resolved path, so a symlink and its
    target (or two spellings of one path) are the same font, as the engine's
    dedupe and `fonts` table count them (C11). The spelling as given when it
    cannot be resolved."""
    try:
        return str(Path(path).resolve())
    except (OSError, RuntimeError):
        return str(path)


def resolved_offsets(fonts: Mapping[str, int] | None) -> dict[str, int] | None:
    """`marker_offsets` keyed by `font_key`, for a caller that looks fonts up
    often (the router): resolve once per marker, not once per lookup."""
    if fonts is None:
        return None
    return {font_key(path): offset for path, offset in fonts.items()}


def _loaded_key(path: Path, fonts: Mapping[str, int]) -> str | None:
    """The marker's own spelling of a font the engine holds, whichever way the
    path is written; None when it is not loaded."""
    for key in fonts:
        if _same_font(key, path):
            return key
    return None


def load_command(font: Path, offset: int, *, reset: bool) -> str:
    """FluidSynth's shell command to load a font at a bank offset. The one place it
    is written: the start config (`sampler_fonts.write_plan`) and the running swap
    both use it. The shell refuses an explicit offset of 0, which has to be left
    out instead. `reset` re-selects every channel's preset after the load."""
    command = f"load {font} {int(reset)}"
    return f"{command} {offset}" if offset else command


def _open_command_channel() -> int:
    """The write end of the engine's command FIFO, non-blocking. ENXIO is the
    engine being gone (the FIFO has no reader), ENOENT its never having made one:
    both are the caller's cue to restart instead."""
    return os.open(cmd_fifo_path(), os.O_WRONLY | os.O_NONBLOCK)


class _Shell:
    """Commands to the engine's shell and what it printed back, found in the
    engine log. Every command is followed by an `echo <token>`, so "the answer
    is complete" is a line in the log, not a guess about timing: a load runs on
    the shell thread and the echo comes after it."""

    def __init__(self, fd: int, log: Path) -> None:
        self.fd = fd
        self.log = log

    def _size(self) -> int:
        try:
            return self.log.stat().st_size
        except OSError:
            return 0

    def run(self, command: str, timeout: float) -> str:
        token = f"swap-{secrets.token_hex(6)}"
        start = self._size()
        try:
            os.write(self.fd, f"{command}\necho {token}\n".encode())
        except OSError as exc:  # EPIPE: no reader any more; EAGAIN: it is not reading
            raise SwapFailed(f"cannot write to the engine: {exc}") from exc
        deadline = time.monotonic() + timeout
        while True:
            try:
                with open(self.log, "rb") as handle:
                    handle.seek(start)
                    text = handle.read().decode("utf-8", "replace")
            except OSError:
                text = ""
            if token in text:
                return text.split(token)[0]
            if time.monotonic() >= deadline:
                raise SwapFailed(f"no answer to {command.split()[0]!r}")
            time.sleep(_POLL_S)

    def font_ids(self) -> dict[str, int]:
        """{resolved path: id} from the engine's `fonts` table. The path is as it
        was loaded: a symlink shows as the symlink, so it is resolved."""
        ids: dict[str, int] = {}
        seen_header = False
        for raw in self.run("fonts", QUERY_TIMEOUT_S).splitlines():
            line = re.sub(r"^(?:>\s*)+", "", raw)
            if line.strip().startswith("ID") and "Name" in line:
                seen_header = True
                continue
            row = _FONT_ROW_RE.match(line)
            if seen_header and row:
                try:
                    ids[str(Path(row.group(2)).resolve())] = int(row.group(1))
                except OSError:
                    continue
        return ids

    def unload(self, font_id: int) -> None:
        out = self.run(f"unload {font_id} 0", QUERY_TIMEOUT_S)
        if "error" in out.lower() or "failed" in out.lower():
            raise SwapFailed(f"unload {font_id} refused: {out.strip()}")

    def load(self, link: Path, offset: int) -> int:
        out = self.run(load_command(link, offset, reset=False), LOAD_TIMEOUT_S)
        found = _LOADED_RE.search(out)
        if found is None:
            raise SwapFailed(f"load of {link.name} did not report: {out.strip()[:120]}")
        return int(found.group(1))


def _write_marker(fonts: list[tuple[str, int]], marker: Path | None = None) -> None:
    """Rewrite the ready marker, atomically: A's font first, `path<TAB>offset`,
    the bare path at offset 0 (the format `start-sampler.sh` writes). Its mtime
    always moves forward, so a router that compares mtimes sees the change."""
    marker = marker or ready_path()
    try:
        before = marker.stat().st_mtime_ns
    except OSError:
        before = 0
    tmp = marker.with_name(marker.name + ".swap.tmp")
    tmp.write_text("".join(f"{path}\t{offset}\n" if offset else f"{path}\n" for path, offset in fonts),
                   encoding="utf-8")
    os.replace(tmp, marker)
    if marker.stat().st_mtime_ns <= before:
        bumped = before + 1_000_000
        os.utime(marker, ns=(bumped, bumped))


def _wanted_fonts() -> list[Path]:
    """The fonts the engine should hold, A's first, each file once."""
    wanted: list[Path] = []
    for slot in (SLOT_A, SLOT_B):
        chosen = effective_soundfont(slot=slot)
        if chosen is not None and not any(_same_font(chosen.path, have) for have in wanted):
            wanted.append(chosen.path)
    return wanted


def swap_fonts(shell: _Shell, marker: Path | None = None) -> None:
    """Make the engine hold what the two slots' choices need, loading and
    unloading only the difference. Unloads go first, to keep the peak memory
    down; a font that stays loaded is not touched, so the slot that plays it hears
    nothing. The offset of a new font is whichever of 0 and the bank offset is
    free, and a font loaded at the bank offset must pass `b_refusal`. The ready
    marker is rewritten after the unloads and again once every load has
    reported. Raises SwapFailed for anything the caller should answer with a
    restart."""
    from patch_browser import sampler_fonts

    marker = marker or ready_path()
    found = marker_offsets(marker)
    if found is None:
        # No marker file: the engine is not known to be up. An empty marker is
        # different: a running engine holding no font (every Sampler slot
        # emptied) is a valid state to swap into.
        raise SwapFailed("the engine has no ready marker")
    loaded = dict(found)
    wanted = _wanted_fonts()
    keep = {key: off for key, off in loaded.items() if any(_same_font(key, w) for w in wanted)}
    gone = [key for key in loaded if key not in keep]
    arriving = [path for path in wanted if _loaded_key(path, keep) is None]
    if not gone and not arriving:
        return
    # Decide every offset before the first command: a swap that cannot be made
    # must not be half made.
    offsets: dict[Path, int] = {}
    taken = set(keep.values())
    for path in arriving:
        free = next((o for o in (0, sampler_fonts.B_BANK_OFFSET) if o not in taken), None)
        if free is None:
            raise SwapFailed("no free bank offset")
        if free == sampler_fonts.B_BANK_OFFSET and sampler_fonts.b_refusal(None, path):
            raise SwapFailed(f"{path.name} cannot load at bank {sampler_fonts.B_BANK_OFFSET}")
        offsets[path] = free
        taken.add(free)
    ids = shell.font_ids() if gone else {}
    if gone and not ids:
        raise SwapFailed("the engine's font table could not be read")
    for key in gone:
        target = str(Path(key).resolve())
        font_id = ids.get(target)
        if font_id is not None:
            shell.unload(font_id)
        _drop_swap_link(target)
    if gone:
        _write_marker(_ordered(wanted, keep), marker)
    now_loaded = dict(keep)
    for path in arriving:
        link = _swap_link(path)
        shell.load(link, offsets[path])
        now_loaded[str(path)] = offsets[path]
    _write_marker(_ordered(wanted, now_loaded), marker)


def _ordered(wanted: list[Path], loaded: Mapping[str, int]) -> list[tuple[str, int]]:
    ordered: list[tuple[str, int]] = []
    for path in wanted:
        key = _loaded_key(path, loaded)
        if key is not None:
            ordered.append((key, loaded[key]))
    return ordered


def _swap_link(path: Path) -> Path:
    """A symlink to the font in the run directory, which is what the shell is
    told to load: the shell splits a line on spaces, so a path with one in it
    cannot be passed whole. The name is new each time, so a stale one is never
    reused."""
    from patch_browser.mpe_run_dir import run_dir

    link = run_dir() / f"{SWAP_LINK_STEM}-{secrets.token_hex(4)}{path.suffix.lower()}"
    os.symlink(path.resolve(), link)
    return link


def _drop_swap_link(resolved_target: str) -> None:
    """Remove the link made here for a font that was just unloaded, found by what
    it points at. A font the engine started with has none of these."""
    from patch_browser.mpe_run_dir import run_dir

    for link in run_dir().glob(f"{SWAP_LINK_STEM}-*"):
        try:
            if link.is_symlink() and str(link.resolve()) == resolved_target:
                link.unlink(missing_ok=True)
        except OSError:
            continue


_swap_state = threading.Lock()
_swap_pending = False
_swap_running = False


def _swap_worker(fd: int) -> None:
    global _swap_pending, _swap_running
    try:
        shell = _Shell(fd, engine_log_path())
        while True:
            with _swap_state:
                if not _swap_pending:
                    _swap_running = False
                    return
                _swap_pending = False
            try:
                swap_fonts(shell)
            except (SwapFailed, OSError, ValueError) as exc:
                with _swap_state:
                    _swap_pending = False
                    _swap_running = False
                _failures.append(f"sampler: font swap failed ({exc}); restarting")
                restart_sampler()
                return
    finally:
        os.close(fd)


def _request_swap() -> bool:
    """Change the engine's fonts to what the choices say, in the background (a
    load can take seconds and the UI must not wait). False when it cannot even be
    started (no command channel, no reader: the engine is not there): the caller
    restarts. A request made while one runs is not lost: the worker looks again
    when it finishes."""
    global _swap_pending, _swap_running
    try:
        fd = _open_command_channel()
    except OSError:
        return False
    with _swap_state:
        _swap_pending = True
        if _swap_running:
            os.close(fd)
            return True
        _swap_running = True
    try:
        threading.Thread(target=_swap_worker, args=(fd,), name="sampler-font-swap", daemon=True).start()
    except RuntimeError:
        with _swap_state:
            _swap_running = False
        os.close(fd)
        return False
    return True


def _change_fonts() -> bool:
    """A font changed: swap it in the running engine, or restart when the engine
    cannot take a swap (not ready, or no command channel)."""
    if marker_offsets() is not None and _request_swap():
        return True
    return restart_sampler()


def select_preset(path: Path, preset: Preset | None, *, sampler_off: bool,
                  slot: str = SLOT_A) -> tuple[bool, str | None]:
    """Make a font (and preset) play: save the slot's choice, and change the
    engine's fonts only when it does not hold the font at all, in place and for
    this slot only (`swap_fonts`; a restart is the fallback). A preset on a
    loaded font, at any offset, is applied over MIDI by the router, which reads
    the offset from the ready marker. Returns (applied,
    error): (False, None) means it was already playing."""
    current = effective_soundfont(slot=slot)
    running = font_running(path, sampler_off=sampler_off, slot=slot)
    same = (running and current is not None and not current.fallback and _same_font(current.path, path))
    if same and (preset is None or preset == current.preset):
        return False, None
    try:
        set_choice(path, preset=preset, slot=slot)
    except OSError:
        return False, "Could not save the SoundFont choice"
    if not running:
        if not _change_fonts():
            return False, "Could not restart the sampler"
    elif marker_offsets() is not None and held_differs():
        # The slot moved to a font the engine already holds (the other slot's):
        # a program change, but its old font may now be wanted by no slot. The
        # swap unloads it and touches nothing else (C20). Only a swap: if the
        # command channel is not there the font stays resident, which costs
        # memory, never a restart that would cut both slots.
        _request_swap()
    return True, None


def empty_slot(slot: str = SLOT_B, marker: Path | None = None) -> tuple[bool, str | None]:
    """A Sampler slot's "Empty this slot": forget its choice, so the router stops
    sending to it. The slot's font is unloaded only when it was loaded just for
    this slot (listed in the marker, and not the font the other slot plays),
    without touching the other slot; a font the other slot also plays stays
    loaded. B's choice file is removed; A's is marked `A_EMPTY`, since A without
    a file plays the default font. Returns (done, error)."""
    chosen = effective_soundfont(slot=slot)
    try:
        if slot == SLOT_A:
            _write_choice_text(f"{A_EMPTY}\n", SLOT_A)
        else:
            choice_file(slot).unlink(missing_ok=True)
    except OSError:
        return False, "Could not empty the slot"
    if chosen is None:
        return True, None
    loaded = marker_offsets(marker) or {}
    other = effective_soundfont(slot=SLOT_A if slot == SLOT_B else SLOT_B)
    only_for_this_slot = (_loaded_key(chosen.path, loaded) is not None
                          and not (other is not None and _same_font(other.path, chosen.path)))
    if only_for_this_slot and not _change_fonts():
        return False, "Could not restart the sampler"
    return True, None


def held_differs(marker: Path | None = None) -> bool:
    """The fonts the engine holds (the ready marker) are not what the two
    choices want, each file once. No marker counts as different: what the
    engine holds is not known."""
    loaded = marker_offsets(marker)
    if loaded is None:
        return True
    wanted = _wanted_fonts()
    if any(_loaded_key(path, loaded) is None for path in wanted):
        return True
    return any(not any(_same_font(key, w) for w in wanted) for key in loaded)


def apply_choices(a: Choice | None, b: Choice | None, *, sampler_off: bool,
                  marker: Path | None = None) -> tuple[bool, str | None]:
    """Write both Sampler slots' choices in one go (a Rack scene), A then B: a
    slot given None is emptied (A's file says `A_EMPTY`, B's is removed). Then
    one `_change_fonts()`, only when the engine runs and the fonts it holds
    differ from what the choices want: a scene that changes only presets on
    loaded fonts is program changes the router sends, with no swap. A slot
    whose file already says what the scene wants is not written: the router
    follows each file's mtime, so a rewrite would send bank select and program
    change to a slot that did not change (release 1: only the slot that
    changed is cut). Returns (fonts_changed, error); with the Sampler off
    nothing is requested."""
    try:
        for slot, choice in ((SLOT_A, a), (SLOT_B, b)):
            if _choice_unchanged(slot, choice):
                continue
            if choice is not None:
                preset = None if choice.bank is None or choice.program is None else Preset(
                    choice.bank, choice.program, "")
                set_choice(Path(choice.font), preset=preset, slot=slot)
            elif slot == SLOT_A:
                _write_choice_text(f"{A_EMPTY}\n", SLOT_A)
            else:
                choice_file(slot).unlink(missing_ok=True)
    except OSError:
        return False, "Could not save the SoundFont choice"
    if sampler_off or not held_differs(marker):
        return False, None
    if not _change_fonts():
        return False, "Could not restart the sampler"
    return True, None


def _choice_unchanged(slot: str, choice: Choice | None) -> bool:
    """The slot already plays `choice`: its file names the same font, and the
    same bank and program, or a preset that resolves to them (scenes store the
    EFFECTIVE preset: an old one-line file, or a preset the font no longer has,
    plays the font's first one). For None, A's file says `A_EMPTY` or B has no
    file. A with no file plays the default font at its effective preset, which
    counts as that choice too."""
    saved = load_choice(slot=slot)
    if choice is None:
        if slot == SLOT_A:
            return saved is not None and str(saved.font) == A_EMPTY
        return not choice_file(slot).exists()
    if saved is not None:
        if str(saved.font) != str(choice.font):
            return False
        if (saved.bank, saved.program) == (choice.bank, choice.program):
            return True
    elif slot != SLOT_A or choice_file(slot).exists():
        return False
    effective = effective_soundfont(slot=slot)
    if effective is None or effective.fallback or str(effective.path) != str(choice.font):
        return False
    preset = effective.preset
    if saved is None and (choice.bank is None or choice.program is None):
        return True
    playing = (None, None) if preset is None else (preset.bank, preset.program)
    return playing == (choice.bank, choice.program)


def _write_choice_text(text: str, slot: str) -> None:
    """Replace a slot's choice file with `text`, atomically."""
    target = choice_file(slot)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=target.parent, prefix=f".{target.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, target)
    except Exception:
        Path(tmp).unlink(missing_ok=True)
        raise


#: Wall-clock time of the last sampler restart this process asked for (a swap
#: failure's fallback included), until `restart_in_progress` sees it finish.
_restart_requested_at: float | None = None


def restart_sampler() -> bool:
    """Switch the sampler on (if it was off) and restart it onto the saved
    SoundFont. `restart` also starts a stopped unit."""
    global _restart_requested_at
    requested_at = time.time()
    started = _remember(engine_switch.ENGINE_SAMPLER, False) and _apply_background(
        engine_switch.ENGINE_SAMPLER, True, "restart"
    )
    if started:
        _restart_requested_at = requested_at
    return started


def restart_in_progress(marker: Path | None = None) -> bool:
    """A restart this process asked for has not written its ready marker yet
    (`start-sampler.sh` removes the marker when it starts and writes it once the
    fonts are in), and `LOAD_TIMEOUT_S` has not passed. One stat while it runs,
    none once it is over."""
    global _restart_requested_at
    since = _restart_requested_at
    if since is None:
        return False
    if time.time() - since > LOAD_TIMEOUT_S:
        _restart_requested_at = None
        return False
    try:
        if (marker or ready_path()).stat().st_mtime >= since:
            _restart_requested_at = None
            return False
    except OSError:
        pass  # no marker: the engine is still starting
    return True


def stop_sampler() -> bool:
    """Settings > Sampler, off: stop now and stay off through a reboot."""
    return _remember(engine_switch.ENGINE_SAMPLER, True) and _apply_background(
        engine_switch.ENGINE_SAMPLER, False
    )


def set_looper(on: bool) -> bool:
    """The Settings toggle. Off stops the whole looper stack and keeps it off
    through a reboot, a udev APC start and the watchdog's reconcile; on starts
    it, as `mpe looper on` does. The router is untouched: it keeps the
    `mpe-looper` port bound for clock, which only exists while the looper runs."""
    return _remember(engine_switch.ENGINE_LOOPER, not on) and _apply_background(engine_switch.ENGINE_LOOPER, on)
