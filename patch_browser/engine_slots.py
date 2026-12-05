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
optional line 2 `bank program`. Switching FONT restarts `mpe-sampler.service`,
because the engine's stdin is an unlinked FIFO and there is no command channel
to change a font in place. Switching only the PRESET restarts nothing: the
router sees the file's mtime move and sends bank select + program change.
"""

from __future__ import annotations

import os
import subprocess
import tempfile
import collections
import threading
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
    """What a slot plays. Sampler A always plays something: its saved choice, or
    the default font. Sampler B has no default: None when nothing readable is
    chosen (the slot is empty)."""
    chosen = load_choice(choice_path, slot)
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


# --- geometry -----------------------------------------------------------------

SLOT_GAP = 6
SLOT_MAX_W = 176
SLOT_MIN_W = 96


def slot_widths(available: int, naturals: list[int], *, reserve: int) -> list[int]:
    """Width of each slot: its natural width, within [SLOT_MIN_W, SLOT_MAX_W],
    shrunk evenly so that `reserve` px stay free for what shares the bar."""
    count = len(naturals)
    if count == 0:
        return []
    widths = [max(SLOT_MIN_W, min(SLOT_MAX_W, n)) for n in naturals]
    room = available - reserve - SLOT_GAP * (count - 1)
    over = sum(widths) - room
    while over > 0 and any(w > SLOT_MIN_W for w in widths):
        for i, w in enumerate(widths):
            if over > 0 and w > SLOT_MIN_W:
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
    if current is not None and not current.fallback and current.path == path:
        return True
    return str(path) in (marker_offsets() or {})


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


def engine_generation() -> tuple[int, int] | None:
    """Which engine process the command channel belongs to. `start-sampler.sh`
    makes the FIFO anew at every start and never touches it while the engine runs,
    so its (inode, change time) is the same for the life of one engine and differs
    for the next, even when ALSA gives the restarted engine the same client id.
    None when there is no channel (an engine from before there was one)."""
    try:
        info = cmd_fifo_path().stat()
    except OSError:
        return None
    return info.st_ino, info.st_ctime_ns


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
    return fonts is not None and str(path) in fonts


def select_preset(path: Path, preset: Preset | None, *, sampler_off: bool,
                  slot: str = SLOT_A) -> tuple[bool, str | None]:
    """Make a font (and preset) play: save the slot's choice, and restart the
    unit only when the engine does not hold the font at all (a preset on a loaded
    font, at any offset, is applied over MIDI by the router, which reads the
    offset from the ready marker). Returns (applied,
    error): (False, None) means it was already playing."""
    current = effective_soundfont(slot=slot)
    running = font_running(path, sampler_off=sampler_off, slot=slot)
    same = (running and current is not None and not current.fallback and current.path == path)
    if same and (preset is None or preset == current.preset):
        return False, None
    try:
        set_choice(path, preset=preset, slot=slot)
    except OSError:
        return False, "Could not save the SoundFont choice"
    if not running and not restart_sampler():
        return False, "Could not restart the sampler"
    return True, None


def empty_slot(slot: str = SLOT_B, marker: Path | None = None) -> tuple[bool, str | None]:
    """Sampler B's "Empty this slot": forget its choice, so the router stops
    sending to it. The unit restarts only when B's font was loaded just for B
    (listed at an offset, and not the font A plays); a font shared with A, or
    one A has since taken, stays loaded and nothing restarts. Returns (done,
    error)."""
    chosen = effective_soundfont(slot=slot)
    try:
        choice_file(slot).unlink(missing_ok=True)
    except OSError:
        return False, "Could not empty the slot"
    if chosen is None:
        return True, None
    offset = (marker_offsets(marker) or {}).get(str(chosen.path), 0)
    other = effective_soundfont(slot=SLOT_A if slot == SLOT_B else SLOT_B)
    only_for_this_slot = offset != 0 and not (other is not None and other.path == chosen.path)
    if only_for_this_slot and not restart_sampler():
        return False, "Could not restart the sampler"
    return True, None


def restart_sampler() -> bool:
    """Switch the sampler on (if it was off) and restart it onto the saved
    SoundFont. `restart` also starts a stopped unit."""
    return _remember(engine_switch.ENGINE_SAMPLER, False) and _apply_background(
        engine_switch.ENGINE_SAMPLER, True, "restart"
    )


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
