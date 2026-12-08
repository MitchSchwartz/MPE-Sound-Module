#!/usr/bin/env python3
"""Per-source MIDI transform dispatch.

The remapper daemon historically had exactly one kind of input (a ROLI)
and so applied exactly one transform to everything that arrived. Adding
classic keyboards means the transform depends on *which device* a
message came from, which the daemon's single shared callback could not
express -- every input fed one queue with no source identity.

This module is that missing identity, kept pure so the dispatch decision
is testable without hardware or an audio graph:

    binding  = bind_source(port_name, classification)
    messages = binding.apply(raw, floor)

Two invariants this module exists to protect:

1. **An MPE source's bytes are unchanged.** `apply` on an MPE binding is
   `remap_midi_message` and nothing else -- same function, same argument,
   single message in, single message out. Guarded by
   `test_mpe_binding_is_byte_identical_to_the_legacy_path`.
2. **A classic source fans out.** One input event can become several
   output messages (a note-on mid-bend emits bend *then* note-on), so
   `apply` always returns a list. The daemon must iterate it.
"""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Callable, Mapping, Sequence

sys.path.insert(0, str(Path(__file__).resolve().parent))

from midi_device import (  # noqa: E402
    KIND_CLASSIC,
    KIND_MPE,
    BehaviouralMpeDetector,
    Classification,
    is_routable_controller,
    is_router_excluded,
    parse_extra_exclusions,
)
from midi_translate import ClassicToMpe  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from patch_browser.midi_routing import (  # noqa: E402
    SAMPLER_TARGETS,
    TARGET_SAMPLER_A,
    TARGET_SAMPLER_B,
    TARGET_SURGE,
    device_display_name,
    device_key,
    normalize_targets,
)
from patch_browser import engine_switch  # noqa: E402
from patch_browser.engine_slots import DEFAULT_SF2 as DEFAULT_SAMPLER_SF2  # noqa: E402
from patch_browser.pressure_midi import remap_midi_message  # noqa: E402
from patch_browser import sampler_fx  # noqa: E402
from patch_browser.sampler_fx import CC_CHORUS, CC_REVERB  # noqa: E402


# --- the sampler target -------------------------------------------------------

KIND_SAMPLER = "sampler"

#: Zero-based: channel 1 as a player counts. The one channel Sampler A plays on
#: unless `MPE_SAMPLER_CHANNEL` says otherwise.
DEFAULT_SAMPLER_CHANNEL = 0
#: Sampler B's channel unless `MPE_SAMPLER_B_CHANNEL` says otherwise (channel 2).
DEFAULT_SAMPLER_B_CHANNEL = 1
#: Channel 10, zero-based: a drum channel in the engine, which ignores bank
#: select there. Neither slot may play on it.
PERCUSSION_CHANNEL = 9

#: The ALSA sequencer client the engine unit registers (`midi.alsa_seq.id` in
#: scripts/start-sampler.sh). Matched as a substring of the output port name.
SAMPLER_CLIENT_NAME = "mpe-sampler"


@dataclass(frozen=True)
class SamplerConfig:
    """The sampler's settings, parsed once from the environment.

    Whether it is on is `engine_switch`'s answer (the owner's switch and the
    unit's provisioning), never decided here. While off nothing in this module or the daemon
    behaves differently: `sampler_targets` is empty for every port.
    `channel` (Sampler A) and `channel_b` (Sampler B) are zero-based here (the
    env is 1-16, as a player counts): every source on a slot is rewritten onto
    that slot's channel, and which sound plays there is the preset's business
    (`sampler_preset_messages`), never the channel's.

    `routes` are the per-device choices saved from the touch menu
    ({device key: targets}, `patch_browser.midi_routing`). They are not in the
    environment: `from_env` leaves them empty and the daemon adds them with
    `with_routes` whenever the saved file changes.
    """

    enabled: bool = False
    sources: tuple[str, ...] = ()
    channel: int = DEFAULT_SAMPLER_CHANNEL
    channel_b: int = DEFAULT_SAMPLER_B_CHANNEL
    soundfont: str = DEFAULT_SAMPLER_SF2
    #: The selected preset is a drum kit (`soundfont_presets.is_drum_kit`), so
    #: no swell. Set by the daemon when the choice file changes, like routes.
    drum: bool = field(default=False, compare=False)
    #: The same for Sampler B's preset.
    drum_b: bool = field(default=False, compare=False)
    #: The mod wheel's router (`fx_policy.Cc1Router`, shared like `swell`): CC 1
    #: from a sampler source goes through it, so the wheel is Patch mod (CC 1 to
    #: the engine) or the overall effect depth exactly as on Surge. None: CC 1
    #: reaches the engine untouched.
    wheel: object = field(default=None, compare=False, repr=False)
    #: Sampler B's own wheel router: its own Patch mod / Effect switch.
    wheel_b: object = field(default=None, compare=False, repr=False)
    routes: Mapping[str, tuple[str, ...]] = field(default_factory=dict, compare=False)
    #: One swell tracker for every controller on the sampler. `replace` copies
    #: the reference, so the daemon's updated configs all share it.
    swell: "SamplerSwell" = field(default_factory=lambda: SamplerSwell(), compare=False, repr=False)
    #: Sampler B's own tracker: its channel's held notes and drum flag are its own.
    swell_b: "SamplerSwell" = field(default_factory=lambda: SamplerSwell(), compare=False, repr=False)

    def swell_for(self, slot: str) -> "SamplerSwell":
        """The held-note tracker of a slot (`slot` is a sampler target)."""
        return self.swell_b if slot == TARGET_SAMPLER_B else self.swell

    def channel_for(self, slot: str) -> int:
        """The channel a slot plays on (`slot` is a sampler target)."""
        return self.channel_b if slot == TARGET_SAMPLER_B else self.channel

    def with_routes(self, routes: Mapping[str, object]) -> "SamplerConfig":
        """Saved routes. A plain target string is one target, as a stored
        single route reads; each is kept as a tuple of targets, and an empty
        one (an unassigned controller) as ()."""
        kept = {k: normalize_targets(v) for k, v in routes.items()}
        return replace(self, routes={k: v for k, v in kept.items() if v is not None})

    def with_wheel(self, wheel) -> "SamplerConfig":
        return replace(self, wheel=wheel)

    def with_wheel_b(self, wheel) -> "SamplerConfig":
        return replace(self, wheel_b=wheel)

    def wheel_for(self, slot: str):
        """The mod-wheel router of a slot (`slot` is a sampler target)."""
        return self.wheel_b if slot == TARGET_SAMPLER_B else self.wheel

    def with_drum(self, drum: bool) -> "SamplerConfig":
        return replace(self, drum=drum)

    def with_drum_b(self, drum: bool) -> "SamplerConfig":
        return replace(self, drum_b=drum)

    def drum_for(self, slot: str) -> bool:
        return self.drum_b if slot == TARGET_SAMPLER_B else self.drum

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> "SamplerConfig":
        env = os.environ if env is None else env
        channel = _parse_channel(env.get("MPE_SAMPLER_CHANNEL"), "MPE_SAMPLER_CHANNEL", DEFAULT_SAMPLER_CHANNEL)
        channel_b = _parse_channel(
            env.get("MPE_SAMPLER_B_CHANNEL"), "MPE_SAMPLER_B_CHANNEL", DEFAULT_SAMPLER_B_CHANNEL
        )
        if channel == channel_b:
            moved = lowest_free_channel(taken={channel})
            print(
                f"midi_router: MPE_SAMPLER_CHANNEL and MPE_SAMPLER_B_CHANNEL are both channel {channel + 1}; "
                f"Sampler A keeps it, Sampler B moves to channel {moved + 1}",
                file=sys.stderr, flush=True,
            )
            channel_b = moved
        return cls(
            enabled=engine_switch.decide(engine_switch.ENGINE_SAMPLER, env=env) is engine_switch.Decision.RUN,
            sources=parse_extra_exclusions(env.get("MPE_SAMPLER_SOURCES")),
            channel=channel,
            channel_b=channel_b,
            soundfont=(env.get("MPE_SAMPLER_SF2") or "").strip() or DEFAULT_SAMPLER_SF2,
        )


def lowest_free_channel(taken: set[int]) -> int:
    """The lowest zero-based channel not in `taken` and not the drum channel."""
    return next(c for c in range(16) if c not in taken and c != PERCUSSION_CHANNEL)


def _parse_channel(spec: str | None, name: str, default: int) -> int:
    """1-16 -> 0-15; unset or empty is the default channel, and so is anything
    invalid, with a log line. Never "no rewrite": a controller's own member
    channels would land on the engine's percussion channel, and the sound is
    chosen by preset, not by channel. Channel 10 is refused for the same reason:
    it is a drum channel and ignores bank select."""
    if not (spec or "").strip():
        return default
    try:
        value = int(spec.strip())
    except ValueError:
        value = 0
    if value - 1 == PERCUSSION_CHANNEL:
        print(f"midi_router: {name}={spec!r} is channel 10, the engine's drum channel; "
              f"using channel {default + 1}", file=sys.stderr, flush=True)
        return default
    if 1 <= value <= 16:
        return value - 1
    print(f"midi_router: {name}={spec!r} is not 1-16; using the default channel",
          file=sys.stderr, flush=True)
    return default


def route_targets(
    port_name: str,
    sampler: SamplerConfig | None,
    extra_exclusions=(),
) -> tuple[str, ...]:
    """Everything an input port plays, in slot order: Surge, Sampler A, Sampler B.

    The one decision, together with `sampler_targets` (its sampler part). Port
    selection, binding and the menu's rows all ask here, so they cannot
    disagree. In order:

      1. no sampler config: Surge
      2. an excluded port: Surge
      3. an unassigned device (a saved empty route): nothing, the sampler on
         or off. Off sends sampler routes to Surge because they cannot play;
         an explicit unassign can always be honoured.
      4. the sampler off: Surge
      5. a saved route for this device (the touch menu): that route
      6. the `MPE_SAMPLER_SOURCES` list: a match plays Sampler A (the list has
         no Sampler B)
      7. otherwise Surge

    Empty means the port gets no leg at all: the daemon forwards nothing from
    it, to Surge or to either sampler slot.
    """
    if sampler is None:
        return (TARGET_SURGE,)
    if not is_routable_controller(port_name, extra_exclusions):
        return (TARGET_SURGE,)
    saved = sampler.routes.get(device_key(port_name))
    if saved is not None and not saved:
        return ()
    if not sampler.enabled:
        return (TARGET_SURGE,)
    if saved is not None:
        return tuple(saved)
    lowered = port_name.lower()
    if any(token in lowered for token in sampler.sources):
        return (TARGET_SAMPLER_A,)
    return (TARGET_SURGE,)


def sampler_targets(
    port_name: str,
    sampler: SamplerConfig | None,
    extra_exclusions=(),
) -> frozenset[str]:
    """THE decision: which sampler slots does this input port play? Empty when
    it plays none (Surge only)."""
    return frozenset(
        t for t in route_targets(port_name, sampler, extra_exclusions) if t in SAMPLER_TARGETS
    )


def all_notes_off_messages() -> list[list[int]]:
    """CC 123 on all sixteen channels: what the sampler is sent when inputs
    close, so a yanked controller cannot leave a sample ringing."""
    return [[0xB0 | channel, 123, 0] for channel in range(16)]


def find_sampler_port_index(output_ports) -> int | None:
    """Index of the engine's ALSA input port among rtmidi's output ports."""
    for index, name in enumerate(output_ports):
        if SAMPLER_CLIENT_NAME in name.lower():
            return index
    return None


#: CC 11 (expression) is the sampler's volume swell; CC 123 ends held notes.
CC_EXPRESSION = 11
CC_SUSTAIN = 64
CC_ALL_NOTES_OFF = 123
CC_ALL_SOUND_OFF = 120
CC_RESET_ALL_CONTROLLERS = 121
CC_MOD_WHEEL = 1
#: Expression with no pressure on a held note. Pressure raises it to 127, so a
#: resting finger is quieter rather than silent. One number to tune by ear.
SWELL_FLOOR = 64
#: Pressure as the sampler's volume swell (`SamplerSwell`). Off (owner,
#: 2026-12-03): it coupled the level to how hard a key was pressed and left
#: controllers without pressure 12 dB down at the floor. Pressure reaches
#: FluidSynth as it is (vibrato) until the Touch slider sets a swell amount.
PRESSURE_SWELL = False

#: Breath: on a SoundFont preset that takes its level from CC 2 (an "Expr."
#: preset, `soundfont_presets.read_breath_presets`), pressure becomes CC 2
#: instead of reaching the engine as vibrato. `0` in MPE_SAMPLER_BREATH restores
#: the old stream exactly (a kill switch while this is new); read once at start.
BREATH_ENABLED = os.environ.get("MPE_SAMPLER_BREATH", "1") != "0"
CC_BREATH = 2
#: CC 2 for a key touched with no pressure on an MPE device, and the level a
#: device with no pressure plays at. Pressure raises CC 2 from the floor to 127.
#: Measured 2026-12-06 by an offline render of MuseScore General's 92 Expr.
#: presets (calibration render settings, velocity 127, note 60, integrated
#: LUFS relative to CC 2 = 127):
#: - BREATH_FIXED: the median preset sits 6 dB under its CC 2 = 127 level at
#:   CC 2 = 84 (p10-p90 of the per-preset crossing: 81-86). That leaves 6 dB of
#:   swell above the fixed level.
#: - BREATH_FLOOR: the median preset sits 20 dB under its CC 2 = 127 level at
#:   CC 2 = 32: a touched key with no pressure plays about 20 dB under full.
#: A change to BREATH_FIXED invalidates the Expr. rows of the loudness
#: calibration (scripts/calibrate-sampler-presets.py re-measures them).
BREATH_FLOOR = 32
BREATH_FIXED = 84
#: Bank select is MSB (CC 0) and LSB (CC 32). scripts/start-sampler.sh runs the
#: engine with synth.midi-bank-select=mma, where bank = MSB * 128 + LSB: the only
#: style that reaches bank 128 (drum kits) on a melodic channel AND returns from
#: it (measured on FluidSynth 2.4.8; see the comment there).
BANK_SELECT_STYLE = "mma"
CC_BANK_MSB = 0
CC_BANK_LSB = 32


def is_preset_selection(raw: list[int]) -> bool:
    """Bank select (CC 0 or CC 32) or program change, on any channel."""
    if not raw:
        return False
    status = raw[0] & 0xF0
    if status == 0xC0:
        return True
    return status == 0xB0 and len(raw) >= 2 and raw[1] in (CC_BANK_MSB, CC_BANK_LSB)


def ends_sound(raw: list[int]) -> bool:
    """A message that can only end sound, never start it: note-off (or note-on at
    velocity 0), sustain released (CC 64 below 64), all sound off (CC 120) and all
    notes off (CC 123). A slot whose font is not in the engine still takes these:
    they cannot play the wrong font, and dropping them leaves a voice held on the
    font that is going away (cycle 1 C3)."""
    if len(raw) < 3:
        return False
    status = raw[0] & 0xF0
    if status == 0x80:
        return True
    if status == 0x90:
        return raw[2] == 0
    if status == 0xB0:
        return (raw[1] == CC_SUSTAIN and raw[2] < 64) or raw[1] in (CC_ALL_SOUND_OFF, CC_ALL_NOTES_OFF)
    return False


def sampler_preset_messages(bank: int, program: int, channel: int, bank_offset: int = 0) -> list[list[int]]:
    """Bank select then program change on a slot's channel. `bank_offset` is the
    font's: the engine loads a second font at an offset (the ready marker says
    which), and its presets are selected at offset + their own bank."""
    bank += bank_offset
    return [
        [0xB0 | channel, CC_BANK_MSB, min(bank >> 7, 127)],
        [0xB0 | channel, CC_BANK_LSB, bank & 127],
        [0xC0 | channel, program & 127],
    ]


def sampler_fx_messages(reverb: int | None, chorus: int | None, channel: int) -> list[list[int]]:
    """The reverb and chorus sends on the sampler's channel. An amount of None
    is an effect the mod wheel owns: nothing is sent for it."""
    out: list[list[int]] = []
    if reverb is not None:
        out.append([0xB0 | channel, CC_REVERB, reverb])
    if chorus is not None:
        out.append([0xB0 | channel, CC_CHORUS, chorus])
    return out


class SamplerFxSender:
    """What `fx_policy.Cc1Router` sends to, for the sampler: the same `send(mask,
    depth, levels, bass_hz)` as the FX host's sender, the effect sends as CC 91
    and CC 93 on the sampler's channel.

    `deliver(messages)` returns True when they went out (the engine is there).
    A send is skipped when it is what the engine was last given; `forget` drops
    that memory, for a restarted engine that holds its own defaults again."""

    def __init__(self, deliver: Callable[[list[list[int]]], bool], channel: Callable[[], int]) -> None:
        self._deliver = deliver
        self._channel = channel
        self._last: tuple[int, int] | None = None

    def send(self, mask: int, depth: float, levels=None, bass_hz=None) -> bool:
        reverb, chorus = sampler_fx.sends(mask, depth, levels)
        if (reverb, chorus) == self._last:
            return False
        if not self._deliver(sampler_fx_messages(reverb, chorus, self._channel())):
            return False
        self._last = (reverb, chorus)
        return True

    def forget(self) -> None:
        self._last = None


def sampler_all_notes_off_messages(*, reset_expression: bool = False) -> list[list[int]]:
    """What the sampler is sent when inputs close: end every note. Expression is
    left alone by default, because the notes' release tails are still ringing at
    the level they were played at and a reset to full would make them jump up;
    the next phrase's first note sets the level itself. A preset or drum change
    asks for the reset (`reset_expression`): its notes have ended for good."""
    out: list[list[int]] = []
    for channel in range(16):
        out.append([0xB0 | channel, CC_ALL_NOTES_OFF, 0])
        if reset_expression:
            out.append([0xB0 | channel, CC_EXPRESSION, 127])
    return out


def sampler_slot_notes_off_messages(channel: int, *, reset_expression: bool = False) -> list[list[int]]:
    """End every note on one slot's channel (a preset or drum change on that slot
    must not cut the other slot's notes), with expression back to full when asked.
    The pedal is lifted first: a note ended while the pedal is down is held by it,
    so without this the voices ring on until the next pedal press."""
    out = [[0xB0 | channel, CC_SUSTAIN, 0], [0xB0 | channel, CC_ALL_NOTES_OFF, 0]]
    if reset_expression:
        out.append([0xB0 | channel, CC_EXPRESSION, 127])
    return out


def sampler_expression_reset_messages(channel: int) -> list[list[int]]:
    """Expression back to full on the sampler's channel. A (re)connected engine
    may still hold the last swell level, and a drum kit never sends CC 11 to
    correct it."""
    return [[0xB0 | channel, CC_EXPRESSION, 127]]


class SamplerSwell:
    """Channel and key pressure from sampler sources, as CC 11.

    FluidSynth's default modulators send channel pressure to vibrato depth,
    which is the warble a pressure-sensitive controller makes on a SoundFont.
    So pressure never reaches the engine: this turns it into expression.

    ONE tracker serves every controller routed to the sampler (the config owns
    it, `SamplerConfig.swell`): expression is a single value per OUTPUT channel
    on the engine, so two controllers that each kept their own state would
    overwrite each other's level. Held notes are keyed by (owner, source
    channel, note), where the owner is the binding's port, so two devices that
    both play note 60 on channel 1 are two notes.

    The value is the max of the pressure on the notes held on that output
    channel, so held notes do not fight: an MPE source sends each note's
    pressure on its own member channel, and a source forced onto one channel
    (`MPE_SAMPLER_CHANNEL`, or its default) has all of them land on that one.

    A channel's first note sets expression to the floor BEFORE the note
    sounds, so the attack is not loud-then-dip when pressure arrives a moment
    later. That also lowers a release tail still ringing from the last note:
    expression is one value per channel, so the new note's attack and the old
    tail cannot have different levels, and the attack is the audible, deliberate
    one. The last release leaves expression where it was, so release tails
    decay at the level they were played at instead of jumping up. Pressure
    with no note held on its channel changes nothing: it is stored for the next
    note and sends no CC 11, so a trailing pressure message after a release
    cannot lift a tail. A drum kit takes no swell: while `drum` is set (the
    selected preset is bank 128, the daemon's call) pressure is simply dropped.
    """

    def __init__(self) -> None:
        self.drum = False
        #: The slot's preset takes its level from CC 2 (set by the daemon, which
        #: has it from the UI's voice file). Pressure becomes CC 2, not CC 11.
        self.breath = False
        #: Breath ended with notes (or the pedal) still sounding the old preset:
        #: pressure stays consumed until they are released, or raw pressure
        #: would reach ringing breath voices as vibrato.
        self._draining = False
        self._drain_notes: set[tuple[str, int, int]] = set()
        self._drain_pedal = False
        self._sent_breath: dict[int, int] = {}  # output channel -> last CC 2 value; absent = unknown, send
        #: Each device's kind (as the binding classified it) and which classic
        #: devices have shown pressure. Both are dropped when the leg goes.
        self._kind: dict[str, str | None] = {}
        self._switched: set[str] = set()
        self._held: set[tuple[str, int, int]] = set()  # (owner, source channel, note)
        self._channel_pressure: dict[tuple[str, int], int] = {}
        self._key_pressure: dict[tuple[str, int, int], int] = {}
        self._sent: dict[int, int] = {}  # output channel -> last CC 11 value
        # Each device's channel controls, so a device that leaves the slot puts
        # back only what it moved (cycle 1 C4, C5, C10). Kept across `clear()`:
        # ending notes does not lift a pedal or recentre a wheel.
        self._pedal: set[tuple[str, int]] = set()  # (owner, source channel) with CC 64 down
        self._bend: dict[tuple[str, int], tuple[int, int]] = {}  # off-centre pitch bend (lsb, msb)
        self._mod: dict[tuple[str, int], int] = {}  # CC 1 above 0, when the wheel is the device's own

    @staticmethod
    def is_pressure(raw: list[int]) -> bool:
        return bool(raw) and (raw[0] & 0xF0) in (0xA0, 0xD0)

    def clear(self) -> None:
        self._held.clear()
        self._channel_pressure.clear()
        self._key_pressure.clear()
        self._sent.clear()
        self._sent_breath.clear()
        self._end_drain()

    def forget_pedals(self) -> None:
        """Pedal up was sent on the slot's channel: no device holds it down now."""
        self._pedal.clear()

    def _controls(self, raw: list[int], owner: str, track_mod: bool) -> None:
        status, key = raw[0] & 0xF0, (owner, raw[0] & 0x0F)
        if status == 0xE0:
            if raw[1:3] == [0x00, 0x40]:
                self._bend.pop(key, None)
            else:
                self._bend[key] = (raw[1], raw[2])
        elif raw[1] == CC_SUSTAIN:
            if raw[2] >= 64:
                self._pedal.add(key)
            else:
                self._pedal.discard(key)
        elif raw[1] == CC_MOD_WHEEL and track_mod:
            if raw[2]:
                self._mod[key] = raw[2]
            else:
                self._mod.pop(key, None)

    def forget_levels(self) -> None:
        """The engine's expression was reset behind this tracker's back: forget
        the CC 11 and CC 2 values sent, keep the held notes and their pressure."""
        self._sent.clear()
        self._sent_breath.clear()

    def forget_owners(self) -> None:
        """The inputs were closed (unplugged, reopened): every device starts
        again from its kind's default mode."""
        self._kind.clear()
        self._switched.clear()
        # A device unplugged with its pedal down never sends the pedal-up: its
        # entry would keep a drain (and pressure consumed) going for good.
        self._pedal.clear()
        self._drain_pedal = False

    # --- breath ------------------------------------------------------------------

    def set_breath(self, on: bool) -> bool:
        """The slot's preset became (or stopped being) a breath preset. True when
        it changed. Leaving it with notes or the pedal still sounding keeps
        pressure consumed until they end; nothing is sent on the way out."""
        on = bool(on) and BREATH_ENABLED
        if on == self.breath:
            return False
        self.breath = on
        if on:
            self._end_drain()
        elif self._held or self._pedal:
            self._draining = True
            self._drain_notes = set(self._held)
            self._drain_pedal = bool(self._pedal)
        return True

    def _end_drain(self) -> None:
        self._draining = False
        self._drain_notes = set()
        self._drain_pedal = False

    def consumes_pressure(self) -> bool:
        """Pressure and a device's own CC 2 must not reach the engine as they are."""
        if self.breath:
            return True
        if self._draining:
            if (self._drain_notes & self._held) or (self._drain_pedal and self._pedal):
                return True
            self._end_drain()
        return False

    def breath_on_select(self, channel: int) -> list[list[int]]:
        """What a slot that has just become a breath preset sends, right after
        its program change: channel pressure 0 (the engine may hold a raw value
        from the previous preset, and its default pressure-to-vibrato modulator
        would stick on every note), then CC 2 at the level held notes have now.
        With nothing held, no CC 2: the next note primes it."""
        if not self.breath or self.drum:
            return []
        return [[0xD0 | channel, 0], *self._breath_for(channel, channel)]

    def _in_pressure_mode(self, owner: str) -> bool:
        return self._kind.get(owner) == KIND_MPE or owner in self._switched

    def _note_breath(self, owner: str, channel: int, note: int) -> int:
        """A held note's breath value: the fixed level for a device with no
        pressure, else the floor raised by the larger of the note's key pressure
        and its channel's pressure."""
        if not self._in_pressure_mode(owner):
            return BREATH_FIXED
        p = max(self._channel_pressure.get((owner, channel), 0), self._key_pressure.get((owner, channel, note), 0))
        return BREATH_FLOOR + p * (127 - BREATH_FLOOR) // 127

    def _breath_for(self, out_channel: int, forced: int | None) -> list[list[int]]:
        notes = self._held_on(out_channel, forced)
        if not notes:
            return []
        value = max(self._note_breath(*n) for n in notes)
        # Its own map, and an unknown channel always sends: the engine's CC 2
        # powers on at 0, so CC 11's "unknown means 127" would swallow a prime at 127.
        if self._sent_breath.get(out_channel) == value:
            return []
        self._sent_breath[out_channel] = value
        return [[0xB0 | out_channel, CC_BREATH, value]]

    def _level_for(self, out_channel: int, forced: int | None) -> list[list[int]]:
        return self._breath_for(out_channel, forced) if self.breath else self._swell_for(out_channel, forced)

    def set_drum(self, drum: bool) -> bool:
        """The selected preset became (or stopped being) a drum kit: forget what
        was held (the caller ends the notes on the engine). True when it changed."""
        if drum == self.drum:
            return False
        self.drum = drum
        self.clear()
        return True

    def _out_channel(self, source_channel: int, forced: int | None) -> int:
        return source_channel if forced is None else forced

    def _held_on(self, out_channel: int, forced: int | None) -> list[tuple[str, int, int]]:
        return [n for n in self._held if self._out_channel(n[1], forced) == out_channel]

    def _value(self, notes: list[tuple[str, int, int]]) -> int:
        best = max(
            max(self._channel_pressure.get((owner, ch), 0), self._key_pressure.get((owner, ch, note), 0))
            for owner, ch, note in notes
        )
        return SWELL_FLOOR + best * (127 - SWELL_FLOOR) // 127

    def _expression(self, out_channel: int, value: int) -> list[list[int]]:
        if not PRESSURE_SWELL:
            return []  # expression stays at full: the level is not pressure's
        if self._sent.get(out_channel, 127) == value:
            return []
        self._sent[out_channel] = value
        return [[0xB0 | out_channel, CC_EXPRESSION, value]]

    def _swell_for(self, out_channel: int, forced: int | None) -> list[list[int]]:
        notes = self._held_on(out_channel, forced)
        if not notes:
            return []
        return self._expression(out_channel, self._value(notes))

    def pressure(self, raw: list[int], forced: int | None, owner: str = "",
                 *, kind: str | None = None) -> list[list[int]]:
        """CC 2 on a breath preset, else CC 11, for a pressure message ([] while
        nothing is held there)."""
        status, source = raw[0] & 0xF0, raw[0] & 0x0F
        if kind is not None:
            self._kind[owner] = kind
        if not self.breath and self._draining:
            return []  # consumed, never stored: the preset it described is gone
        if status == 0xD0 and len(raw) >= 2:
            self._channel_pressure[(owner, source)] = raw[1]
        elif status == 0xA0 and len(raw) >= 3:
            self._key_pressure[(owner, source, raw[1])] = raw[2]
        else:
            return []
        if self.breath:
            value = raw[1] if status == 0xD0 else raw[2]
            if value > 0 and not self._in_pressure_mode(owner):
                self._switched.add(owner)  # zero never switches: some keyboards send it at power-up
            if self.drum:
                return []
            return self._breath_for(self._out_channel(source, forced), forced)
        if self.drum:
            return []
        return self._swell_for(self._out_channel(source, forced), forced)

    def track(self, raw: list[int], forced: int | None, owner: str = "",
              *, track_mod: bool = True, kind: str | None = None) -> tuple[list[list[int]], list[list[int]]]:
        """Note bookkeeping. Returns (before, after): CC 11 messages to send
        before the note message and after it. Also records the device's pedal,
        pitch bend and (with `track_mod`) mod wheel, for `release_owner`."""
        if not raw:
            return [], []
        if kind is not None:
            self._kind[owner] = kind
        status, source = raw[0] & 0xF0, raw[0] & 0x0F
        if status == 0xD0 and len(raw) >= 2:
            self._channel_pressure[(owner, source)] = raw[1]  # passed on as it is; kept for a breath preset's sake
            return [], []
        if status == 0xA0 and len(raw) >= 3:
            self._key_pressure[(owner, source, raw[1])] = raw[2]
            return [], []
        if len(raw) >= 3 and (status == 0xE0 or (status == 0xB0 and raw[1] in (CC_SUSTAIN, CC_MOD_WHEEL))):
            self._controls(raw, owner, track_mod)
        out = self._out_channel(source, forced)
        if status == 0x90 and len(raw) >= 3 and raw[2] > 0:
            first_here = not self._held_on(out, forced)
            mine = (owner, source, raw[1])
            self._held.add(mine)
            # A new note starts with no pressure of its own.
            self._key_pressure.pop(mine, None)
            if not any(n[:2] == (owner, source) and n != mine for n in self._held):
                self._channel_pressure.pop((owner, source), None)
            if self.drum:
                return [], []
            if self.breath:
                # Before the note sounds, so the attack is neither silent nor
                # loud-then-dip; the repeat filter drops what the engine has.
                return self._breath_for(out, forced), []
            if first_here:
                return self._expression(out, SWELL_FLOOR), []
            return [], []
        if status == 0xB0 and len(raw) >= 3 and raw[1] in (CC_BREATH, CC_RESET_ALL_CONTROLLERS):
            # Passed to the engine as it is: a CC 2 sets the engine's value, a
            # CC 121 zeroes it. Either way the repeat filter's record is stale.
            self._sent_breath.pop(out, None)
            if self.breath and not self.drum and raw[1] == CC_RESET_ALL_CONTROLLERS:
                # The reset zeroed CC 2 under notes still held: put their level back.
                return [], self._breath_for(out, forced)
            return [], []
        if status == 0x80 or (status == 0x90 and len(raw) >= 3):
            self._held.discard((owner, source, raw[1]))
            self._drain_notes.discard((owner, source, raw[1]))
            self._key_pressure.pop((owner, source, raw[1]), None)
            if self.drum or not self._held_on(out, forced):
                return [], []
            return [], self._level_for(out, forced)
        if status == 0xB0 and len(raw) >= 3 and raw[1] == CC_ALL_NOTES_OFF:
            return [], self.release_all()
        return [], []

    def release_owner(self, owner: str, forced: int | None) -> list[list[int]]:
        """End one device's held notes and forget its pressure, leaving every
        other device's notes and swell alone. Returns, for the engine: pedal up,
        the note-offs, expression re-derived where another device still holds a
        note on the channel, then the pitch bend and mod wheel put back. Where
        no device holds a note, expression is left where it was: the release
        tails decay at the level they were played at, and the next first note
        sets the level.

        The narrowest release MIDI allows. Notes end one by one (note-off), never
        by a channel-wide CC 123. Sustain, bend and mod are one value per channel:
        - pedal up (CC 64 = 0) only where this device has its pedal down and no
          other device does; under another device's pedal this device's notes
          ring until that pedal lifts, as they would on one keyboard;
        - pitch bend goes to another device's bend on the channel, else centre;
        - CC 1 goes to another device's value, else 0. Only when the wheel is the
          device's own: with an FX wheel router CC 1 is the slot's Patch mod, a
          value the screen shows, and it is not the device's to put back."""
        mine = sorted(n for n in self._held if n[0] == owner)
        pressured = {k for k in self._channel_pressure if k[0] == owner}
        out: list[list[int]] = []
        mine_pedal = {k for k in self._pedal if k[0] == owner}
        self._pedal -= mine_pedal
        held_down = {self._out_channel(src, forced) for _, src in self._pedal}
        for ch in sorted({self._out_channel(src, forced) for _, src in mine_pedal} - held_down):
            out.append([0xB0 | ch, CC_SUSTAIN, 0])
        channels: list[int] = []
        for _, source, note in mine:
            ch = self._out_channel(source, forced)
            out.append([0x80 | ch, note, 0])
            if ch not in channels:
                channels.append(ch)
            self._held.discard((owner, source, note))
        for key in pressured:
            self._channel_pressure.pop(key, None)
        for key in [k for k in self._key_pressure if k[0] == owner]:
            self._key_pressure.pop(key, None)
        for ch in channels:
            if self.drum:
                continue
            if self._held_on(ch, forced):
                out.extend(self._level_for(ch, forced))
            else:
                self._sent.pop(ch, None)
        out.extend(self._put_back(self._bend, owner, forced,
                                  lambda ch, v: [0xE0 | ch, v[0], v[1]], lambda ch: [0xE0 | ch, 0x00, 0x40]))
        out.extend(self._put_back(self._mod, owner, forced,
                                  lambda ch, v: [0xB0 | ch, CC_MOD_WHEEL, v], lambda ch: [0xB0 | ch, CC_MOD_WHEEL, 0]))
        self._kind.pop(owner, None)  # the next binding starts from its kind's default mode
        self._switched.discard(owner)
        return out

    def _put_back(self, table: dict, owner: str, forced: int | None, value_msg, rest_msg) -> list[list[int]]:
        """Forget `owner`'s entries in a per-channel control table; for each
        output channel it moved, the value another device left there, or rest."""
        mine = [k for k in table if k[0] == owner]
        channels = sorted({self._out_channel(src, forced) for _, src in mine})
        for key in mine:
            del table[key]
        out = []
        for ch in channels:
            other = next((v for (o, src), v in sorted(table.items()) if self._out_channel(src, forced) == ch), None)
            out.append(rest_msg(ch) if other is None else value_msg(ch, other))
        return out

    def release_all(self) -> list[list[int]]:
        """CC 123 from a controller: forget what is held. No expression is sent,
        so the tails the panic leaves ringing do not jump to full. The pedal and
        wheels stay as they are: CC 123 does not lift them."""
        self.clear()
        return []


@dataclass
class SourceBinding:
    """One open input port plus the transform its messages take."""

    port_name: str
    kind: str
    translator: ClassicToMpe | None = None
    detector: BehaviouralMpeDetector | None = None
    on_promote: Callable[[str], None] | None = None
    target: str = TARGET_SURGE
    #: Zero-based channel to rewrite channel-voice messages to; sampler only.
    channel: int | None = None
    #: Sampler only: the config's wheel router (`SamplerConfig.wheel`).
    wheel: object = None
    #: Sampler only: what the router classified the device as (`KIND_MPE` or
    #: `KIND_CLASSIC`), which `kind` (always KIND_SAMPLER here) throws away. A
    #: device with no pressure plays breath presets at a fixed level.
    device_kind: str | None = None
    #: Sampler only: the config's shared tracker (`SamplerConfig.swell`), never
    #: one per binding.
    _swell: SamplerSwell = field(default_factory=SamplerSwell, repr=False)
    _seen: int = field(default=0, repr=False)
    _promoted: bool = field(default=False, repr=False)
    #: Set when the leg is released for good (its target was unticked): messages
    #: still queued or scheduled for it are dropped, or a note-on would play with
    #: nobody left to end it.
    retired: bool = field(default=False, repr=False, compare=False)
    #: Surge legs: the channels this device's pedal holds down in the stream it
    #: sends, so a retire lifts only its own pedal (C5).
    surge_pedals: set = field(default_factory=set, repr=False, compare=False)
    #: MPE Surge legs (no translator): the (channel, note) it holds, so a retire
    #: or unplug ends its own notes, not every channel's (C5).
    _surge_held: set = field(default_factory=set, repr=False, compare=False)

    @property
    def was_promoted(self) -> bool:
        return self._promoted

    @property
    def targets_sampler(self) -> bool:
        return self.target in SAMPLER_TARGETS

    @property
    def is_classic(self) -> bool:
        return self.kind == KIND_CLASSIC

    @property
    def messages_seen(self) -> int:
        return self._seen

    def apply(self, raw: list[int], floor: float) -> list[list[int]]:
        """Transform one inbound message into zero or more outbound ones."""
        self._seen += 1
        if self.targets_sampler:
            return self._sampler_messages(raw)
        if self.translator is None:
            # MPE path: byte-identical to the pre-router daemon. What goes out
            # is only looked at (held notes, pedal), never changed.
            out = remap_midi_message(raw, floor)
            if not out:
                return []
            self._observe_surge(out)
            return [out]

        # A device classified classic that behaves like MPE was misjudged.
        # Left alone it still makes sound, so nothing errors -- only its
        # per-note expression collapses, silently. Promote it instead.
        if self.detector is not None and self.detector.observe(raw):
            msgs = self._promote(raw, floor)
        else:
            msgs = self.translator.translate(raw)
        for msg in msgs:
            self._observe_surge(msg)
        return msgs

    def _observe_surge(self, msg: list[int]) -> None:
        """Record this device's held notes (MPE path only: a translator keeps its
        own) and pedal from a message going to Surge."""
        if len(msg) < 3:
            return
        status = msg[0] & 0xF0
        if status == 0xB0:
            if msg[1] == CC_SUSTAIN:
                if msg[2] >= 64:
                    self.surge_pedals.add(msg[0] & 0x0F)
                else:
                    self.surge_pedals.discard(msg[0] & 0x0F)
            return
        if self.translator is not None or status not in (0x80, 0x90):
            return
        key = (msg[0] & 0x0F, msg[1])
        if status == 0x90 and msg[2] > 0:
            self._surge_held.add(key)
        else:
            self._surge_held.discard(key)

    def _sampler_messages(self, raw: list[int]) -> list[list[int]]:
        """The controller's own stream with the optional channel rewrite.
        Pressure goes through as it is (FluidSynth's default modulators make it
        vibrato, which leaves the level alone), or, with PRESSURE_SWELL on,
        becomes expression (`SamplerSwell`).

        The controller's own bank select (CC 0, CC 32) and program change never
        pass: the slot's preset is the slot's, so a controller cannot move it to
        another font or kit (spec decision 8)."""
        if is_preset_selection(raw):
            return []
        if SamplerSwell.is_pressure(raw) and (PRESSURE_SWELL or self._swell.consumes_pressure()):
            return self._swell.pressure(raw, self.channel, self.port_name, kind=self.device_kind)
        if self._swell.breath and len(raw) >= 3 and (raw[0] & 0xF0) == 0xB0 and raw[1] == CC_BREATH:
            # A device's own CC 2 is that device's channel pressure (the max
            # rule and the mode switch apply). On any other preset it passes.
            return self._swell.pressure([0xD0 | (raw[0] & 0x0F), raw[2]], self.channel, self.port_name,
                                        kind=self.device_kind)
        if self.wheel is not None and len(raw) >= 3 and (raw[0] & 0xF0) == 0xB0 and raw[1] == 1:
            # The router's pickup works on the master channel's CC 1; the value
            # it leaves in `probe` is what the engine is sent when it is not the
            # effect's.
            probe = [0xB0, 1, raw[2]]
            if self.wheel.consume(probe, self.port_name):
                return []
            raw = [raw[0], 1, probe[2]]
        # Always tracked: the held notes are also what ends one device's notes
        # when it moves off the sampler. With the swell off it sends nothing.
        before, after = self._swell.track(raw, self.channel, self.port_name, track_mod=self.wheel is None,
                                          kind=self.device_kind)
        return [*before, self._to_sampler(raw), *after]

    def _to_sampler(self, raw: list[int]) -> list[int]:
        """Bytes in, bytes out. No remap, no translation, no promotion: the
        sampler wants the controller's own stream. The one edit is the
        channel rewrite, and it touches channel-voice messages only -- system messages carry no
        channel."""
        out = list(raw)
        if self.channel is not None and out and 0x80 <= out[0] < 0xF0:
            out[0] = (out[0] & 0xF0) | self.channel
        return out

    def set_sampler_drum(self, drum: bool) -> None:
        """The selected preset became (or stopped being) a drum kit: forget what
        was held (the caller ends the notes on the engine)."""
        self._swell.set_drum(drum)

    def _promote(self, raw: list[int], floor: float) -> list[list[int]]:
        """Switch to the MPE path mid-stream.

        Anything the translator is holding must be released first: those
        notes were allocated onto channels this binding is about to stop
        managing, and nothing else would ever send their note-offs.
        """
        released = self.translator.all_notes_off() if self.translator else []
        self.translator = None
        self.kind = KIND_MPE
        self._promoted = True
        if self.on_promote is not None:
            self.on_promote(self.port_name)
        out = remap_midi_message(raw, floor)
        return released + ([out] if out else [])

    def reset(self) -> list[list[int]]:
        """Release anything held: note-offs for this device's own notes only.
        Called on unplug so a yanked cable cannot leave a note sounding forever,
        and when the leg is retired."""
        if self.translator is None:
            held, self._surge_held = sorted(self._surge_held), set()
            return [[0x80 | ch, note, 0] for ch, note in held]
        return self.translator.all_notes_off()


def bind_source(
    port_name: str,
    classification: Classification,
    *,
    on_promote: Callable[[str], None] | None = None,
    sampler: SamplerConfig | None = None,
    extra_exclusions=(),
    target: str | None = None,
) -> SourceBinding:
    """One leg of an input port: the binding for `target`, or for the first
    thing the port plays when none is named (`bind_sources` makes all of them)."""
    if target is None:
        targets = route_targets(port_name, sampler, extra_exclusions)
        if not targets:
            raise ValueError(f"{port_name!r} is unassigned: it has no leg to bind (use bind_sources)")
        target = targets[0]
    if target in SAMPLER_TARGETS:
        binding = SourceBinding(
            port_name=port_name,
            kind=KIND_SAMPLER,
            target=target,
            channel=sampler.channel_for(target),
            wheel=sampler.wheel_for(target),
            _swell=sampler.swell_for(target),
            device_kind=classification.kind,
        )
        binding.set_sampler_drum(sampler.drum_for(target))
        return binding
    if classification.kind == KIND_CLASSIC:
        return SourceBinding(
            port_name=port_name,
            kind=KIND_CLASSIC,
            translator=ClassicToMpe(),
            detector=BehaviouralMpeDetector(),
            on_promote=on_promote,
        )
    return SourceBinding(port_name=port_name, kind=KIND_MPE, translator=None)


def bind_sources(
    port_name: str,
    classification: Classification,
    *,
    on_promote: Callable[[str], None] | None = None,
    sampler: SamplerConfig | None = None,
    extra_exclusions=(),
) -> list[SourceBinding]:
    """Every leg of an input port, one binding per target, in slot order. A
    port that plays one thing has one leg, as it always did; an unassigned one
    has none."""
    return [
        bind_source(
            port_name, classification, on_promote=on_promote, sampler=sampler,
            extra_exclusions=extra_exclusions, target=target,
        )
        for target in route_targets(port_name, sampler, extra_exclusions)
    ]


def select_router_ports(
    port_names,
    *,
    route_classic: bool,
    is_mpe_port: Callable[[str], bool],
    extra_exclusions=(),
    sampler: SamplerConfig | None = None,
) -> list[str]:
    """Which input ports the router binds, in order.

    Pure so the phase 2 gate can be proven without hardware: with
    `route_classic=False` this must return exactly the ports the
    pre-router daemon bound, which is the ROLI ports and nothing else.
    """
    selected = []
    for name in port_names:
        if is_router_excluded(name, extra_exclusions):
            continue
        if (
            not route_classic
            and not is_mpe_port(name)
            and not sampler_targets(name, sampler, extra_exclusions)
        ):
            continue
        selected.append(name)
    return selected


def routable_devices(
    port_names,
    bound: Mapping[str, "SourceBinding | Sequence[SourceBinding]"],
    *,
    sampler: SamplerConfig | None,
    extra_exclusions=(),
    classify: Callable[[str], Classification],
) -> list[dict]:
    """The rows of the routing menu: every connected controller, once.

    A controller is any input port the router does not exclude, so the menu and
    the binding share one exclusion list. `bound` maps port name to the open
    binding, or its legs when it has several; a port nobody bound (classic routing off) is still listed, marked
    `bound: False`, with the target it would take. An open port with no legs
    (an unassigned controller, `bound` maps it to []) is bound, with no
    targets and `target` None. The kind is the controller's (mpe/classic),
    never "sampler".
    """
    rows: list[dict] = []
    seen: set[str] = set()
    for name in port_names:
        if not is_routable_controller(name, extra_exclusions):
            continue
        key = device_key(name)
        if key in seen:
            continue
        seen.add(key)
        found = bound.get(name)
        legs = [] if found is None else [found] if isinstance(found, SourceBinding) else list(found)
        binding = legs[0] if legs else None
        if binding is not None:
            targets = [leg.target for leg in legs]
            kind = binding.kind if binding.kind != KIND_SAMPLER else classify(name).kind
        else:
            targets = list(route_targets(name, sampler, extra_exclusions))
            kind = classify(name).kind
        rows.append(
            {
                "key": key,
                "name": device_display_name(name),
                "kind": kind,
                "target": targets[0] if targets else None,
                "targets": targets,
                "bound": found is not None,
            }
        )
    return rows


# Reconnect outcomes.
RECONNECT_IDLE = "idle"
RECONNECT_CLOSE = "close"
RECONNECT_REOPEN = "reopen"


def reconnect_decision(desired, connected, *, have_inputs: bool) -> str:
    """What the daemon should do about the current set of ports.

    Pure because the previous version of this decision was ROLI-shaped --
    "no ROLI on the bus" meant "close every input" -- which silently
    became wrong the moment a second kind of device could be bound:
    unplugging the MPE controller would have torn down the classic
    keyboard's port too.

    The decision is now about the *set* of router-eligible ports and has
    nothing to say about which kind of device any of them is.
    """
    desired = tuple(desired)
    connected = tuple(connected)
    if not desired:
        return RECONNECT_CLOSE if connected or have_inputs else RECONNECT_IDLE
    if desired == connected and have_inputs:
        return RECONNECT_IDLE
    return RECONNECT_REOPEN


def startup_report(opened: int, *, roli_on_bus: bool) -> str | None:
    """What to say about the input ports found at startup, or None.

    The daemon used to exit non-zero when it opened nothing. With
    `Restart=no` on the unit, that meant an appliance booted with no
    controller attached had no router at all, and plugging one in later
    did nothing until someone restarted the service by hand. Waiting is
    strictly better: the reconnect poll binds devices as they appear.
    """
    if opened > 0:
        return None
    if roli_on_bus:
        return (
            "MPE controller present on USB but no ALSA MIDI input opened — "
            "its port is not ready yet; waiting for it"
        )
    return "No MIDI inputs yet — waiting for a controller to be plugged in"
