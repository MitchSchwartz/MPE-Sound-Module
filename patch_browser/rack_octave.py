"""Each slot's Oct: whole octaves up or down, applied by the MIDI router on the
way to that slot.

Oct is per slot (Surge, Sampler A, Sampler B) and belongs to the setup, like
Level (`rack_levels`): it is part of a Rack scene, and a patch swap resets it,
because a setting made for one patch does not carry to another. An entry
carries the patch it was set on, and the swap paths clear an entry whose patch
is not the incoming one (`SlotOctaves.clear_unless`).

The live values survive a restart in their own file,
`~/.patch_browser_rack_octave.json` (or `MPE_RACK_OCTAVE_FILE`), beside the
other live Rack state:

    {"version": 1, "slots": {"surge": {"octave": 1, "patch": "/p/Lead.fxp"}}}

Keys are engine ids (`engine_switch.ENGINE_SURGE`, `ENGINE_SAMPLER`,
`ENGINE_SAMPLER_B`); a patch id is the one a Level pin carries
(`rack_levels.surge_patch_id`, `sampler_patch_id`). A slot with no entry is at
0. The UI is the only writer (on each step of the Oct fader, a patch swap, a scene load); the
router reads the file when it changes (`OctaveFile`: mtime, inode, size), one stat per poll.

The router's side is `OctaveShifter`: it moves note-on, note-off and poly
aftertouch by 12 x Oct per leg, and remembers the shift each held note started
with, so its note-off and aftertouch use that shift whatever Oct, the route or
the leg does in the meantime. A note shifted outside 0..127 is not sent, nor
its note-off or aftertouch.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from patch_browser.json_store import atomic_write_json

VERSION = 1
OCTAVE_FILE_ENV = "MPE_RACK_OCTAVE_FILE"
#: Oct reaches this many octaves down and up. The one number for the range:
#: clamping, the Oct fader's ends and steps, and every read from a file use it.
OCTAVE_RANGE = 3
OCTAVE_MIN = -OCTAVE_RANGE
OCTAVE_MAX = OCTAVE_RANGE
SEMITONES = 12
MINUS = "−"

#: Engine id (the UI's key) to the router's target for the same slot.
_ENGINE_TARGETS = {"surge": "surge", "sampler": "sampler_a", "sampler_b": "sampler_b"}


def octave_path() -> Path:
    override = (os.environ.get(OCTAVE_FILE_ENV) or "").strip()
    return Path(override) if override else Path.home() / ".patch_browser_rack_octave.json"


def clamp_octave(value: object) -> int:
    """A stored Oct as an int in OCTAVE_MIN..OCTAVE_MAX; anything that is not a
    whole number is 0."""
    if isinstance(value, bool):
        return 0
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    if not isinstance(value, int):
        return 0
    return max(OCTAVE_MIN, min(OCTAVE_MAX, value))


def format_octave(octave: int) -> str:
    """`0`, `+1`, `−2` (a real minus sign)."""
    octave = int(octave)
    if octave > 0:
        return f"+{octave}"
    if octave < 0:
        return f"{MINUS}{-octave}"
    return "0"


def _same_patch(a: object, b: object) -> bool:
    if not a or not b:
        return False
    return os.path.normpath(str(a)) == os.path.normpath(str(b))


def _read_slots(path: Path) -> dict[str, tuple[int, str | None]]:
    """{engine: (octave, patch)} from the file; anything unreadable is no entry."""
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as exc:
        print(f"Warning: could not read the Rack octaves {path}: {exc}")
        return {}
    slots = raw.get("slots") if isinstance(raw, dict) and raw.get("version", VERSION) == VERSION else None
    out: dict[str, tuple[int, str | None]] = {}
    if isinstance(slots, dict):
        for engine, item in slots.items():
            if not isinstance(engine, str) or not isinstance(item, dict):
                continue
            octave = clamp_octave(item.get("octave"))
            patch = item.get("patch")
            if octave:
                out[engine] = (octave, patch if isinstance(patch, str) and patch else None)
    return out


class SlotOctaves:
    """The live Oct by engine (the UI's). `path=None` keeps it in memory only."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path
        self._slots: dict[str, tuple[int, str | None]] = _read_slots(path) if path is not None else {}

    @classmethod
    def default(cls) -> "SlotOctaves":
        return cls(octave_path())

    def get(self, engine: str) -> int:
        entry = self._slots.get(engine)
        return entry[0] if entry is not None else 0

    def patch(self, engine: str) -> str | None:
        entry = self._slots.get(engine)
        return entry[1] if entry is not None else None

    def for_patch(self, engine: str, patch_id: str | None) -> int:
        """The slot's Oct when it was set on `patch_id`, else 0 (what a scene saves)."""
        entry = self._slots.get(engine)
        return entry[0] if entry is not None and _same_patch(entry[1], patch_id) else 0

    def set(self, engine: str, octave: int, patch_id: str | None, *, persist: bool = True) -> bool:
        """Set one slot's Oct on `patch_id` (0 removes the entry). True when it changed."""
        octave = clamp_octave(octave)
        before = self._slots.get(engine)
        if octave == 0:
            self._slots.pop(engine, None)
        else:
            self._slots[engine] = (octave, patch_id)
        changed = before != self._slots.get(engine)
        if changed and persist:
            self.save()
        return changed

    def clear_unless(self, engine: str, patch_id: str | None, *, persist: bool = True) -> bool:
        """A patch swap: the slot goes back to 0 unless its Oct was set on
        `patch_id` (the same patch reloaded keeps it). True when it changed."""
        entry = self._slots.get(engine)
        if entry is None or (patch_id is not None and _same_patch(entry[1], patch_id)):
            return False
        return self.set(engine, 0, None, persist=persist)

    def stamp(self) -> tuple:
        """What changes whenever an Oct does (the scene dot's refresh key)."""
        return tuple(sorted((k, v[0], v[1]) for k, v in self._slots.items()))

    def save(self) -> None:
        if self.path is None:
            return
        data = {"version": VERSION, "slots": {
            k: {"octave": v[0], "patch": v[1]} for k, v in sorted(self._slots.items())}}
        try:
            atomic_write_json(self.path, data, sort_keys=False)
        except OSError as exc:
            print(f"Warning: could not save the Rack octaves {self.path}: {exc}")


# --- the router's side ---------------------------------------------------------

def target_octaves(path: Path | None = None) -> dict[str, int]:
    """{router target: Oct} from the live file; a slot not listed is at 0."""
    out: dict[str, int] = {}
    for engine, (octave, _patch) in _read_slots(path or octave_path()).items():
        target = _ENGINE_TARGETS.get(engine)
        if target is not None:
            out[target] = octave
    return out


class OctaveFile:
    """The router's view of the live file: re-read only when its stat changes.
    `refresh` is one stat(); call it at most every poll interval."""

    def __init__(self, path: Path | None = None) -> None:
        self._path = path
        self._stamp: tuple[int, int, int] | None = None
        self.octaves: dict[str, int] = {}
        self.refresh()

    @property
    def path(self) -> Path:
        return self._path or octave_path()

    def refresh(self) -> bool:
        """True when the file changed and was read again."""
        try:
            st = self.path.stat()
            # The writer replaces the file (a new inode), so two writes in one
            # coarse mtime tick still read as a change.
            stamp = (st.st_mtime_ns, st.st_ino, st.st_size)
        except OSError:
            stamp = None
        if stamp == self._stamp:
            return False
        self._stamp = stamp
        self.octaves = target_octaves(self.path) if stamp is not None else {}
        return True

    def get(self, target: str) -> int:
        return self.octaves.get(target, 0)


#: All sound off, all notes off: each ends the channel's notes.
ALL_NOTES_OFF_CCS = (120, 123)


class OctaveShifter:
    """Shifts one leg's notes by its slot's Oct, keeping each held note's shift.

    Held notes are keyed by (port, target, channel, note) as the controller sent
    them, not by the leg object, so a rebuilt leg on the same port and target
    still ends a note with the shift it started with, and two controllers on one
    slot keep separate records. The record of a note goes at its note-off; one
    whose note-off never arrives (the leg was released, which ended the note)
    is replaced by the key's next note-on.

    A second note-on for a key that is still held, at a different shift (Oct
    was stepped in between), first ends the note that is sounding at the old
    number: one record per key can then never leave a note without its off.

    A record also goes when its note is ended some other way: the inputs close
    (`clear`), its leg is released (`end_leg`), or the controller sends CC 123
    or CC 120 on its channel. A stale record could otherwise send an off that
    cuts a different held note. A late note-off for a dropped record is shifted
    by the current Oct, so at Oct 0 the stream is exactly what came in."""

    def __init__(self) -> None:
        #: key -> the shift its note-on had.
        self._held: dict[tuple, int] = {}

    def held_count(self) -> int:
        return len(self._held)

    def clear(self) -> None:
        """Every record goes: the inputs closed, and each leg's reset ended
        what it held. A device still plugged in starts again at the current Oct."""
        self._held.clear()

    def end_leg(self, port: str, target: str) -> None:
        """A released or retired leg: its release ended the notes it held."""
        for key in [k for k in self._held if k[0] == port and k[1] == target]:
            del self._held[key]

    def end_channel(self, port: str, target: str, channel: int) -> None:
        """All notes off (CC 123) or all sound off (CC 120) from the controller,
        on one channel of one leg."""
        for key in [k for k in self._held if k[:3] == (port, target, channel)]:
            del self._held[key]

    def apply(self, port: str, target: str, message: list[int], octave: int) -> list[list[int]]:
        """The messages the leg should see, in order: usually the one message
        (shifted), none when its note, shifted, is outside 0..127, and a note-off ahead of a retriggered note-on whose shift
        changed. Anything without a note number passes unchanged (CC 120 and
        CC 123 also end that channel's records)."""
        if len(message) < 3:
            return [message]
        status = message[0] & 0xF0
        if status == 0xB0 and message[1] in ALL_NOTES_OFF_CCS:
            self.end_channel(port, target, message[0] & 0x0F)
            return [message]
        if status not in (0x80, 0x90, 0xA0):
            return [message]
        key = (port, target, message[0] & 0x0F, message[1])
        current = SEMITONES * clamp_octave(octave)
        out: list[list[int]] = []
        if status == 0x90 and message[2] > 0:
            shift = current
            old = self._held.get(key)
            if old is not None and old != shift:
                ended = _shifted([0x80 | (message[0] & 0x0F), message[1], 0], old)
                if ended is not None:
                    out.append(ended)
            self._held[key] = shift
        elif status == 0xA0:
            shift = self._held.get(key, current)
        else:  # note-off, or note-on at velocity 0
            shift = self._held.pop(key, current)
        shifted = _shifted(message, shift)
        if shifted is not None:
            out.append(shifted)
        return out


def _shifted(message: list[int], shift: int) -> list[int] | None:
    """`message` with its note moved by `shift` semitones; None outside 0..127."""
    if shift == 0:
        return message
    note = message[1] + shift
    if not 0 <= note <= 127:
        return None
    return [message[0], note, *message[2:]]
