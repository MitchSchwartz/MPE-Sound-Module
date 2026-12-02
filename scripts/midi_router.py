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
from typing import Callable, Mapping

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
    TARGET_SAMPLER,
    TARGET_SURGE,
    device_display_name,
    device_key,
)
from patch_browser.pressure_midi import remap_midi_message  # noqa: E402


# --- the sampler target -------------------------------------------------------

KIND_SAMPLER = "sampler"

DEFAULT_SAMPLER_SF2 = "/usr/share/sounds/sf2/FluidR3_GM.sf2"

#: The ALSA sequencer client the engine unit registers (`midi.alsa_seq.id` in
#: scripts/start-sampler.sh). Matched as a substring of the output port name.
SAMPLER_CLIENT_NAME = "mpe-sampler"


@dataclass(frozen=True)
class SamplerConfig:
    """The sampler's settings, parsed once from the environment.

    Off by default, and while off nothing in this module or the daemon
    behaves differently: `is_sampler_source` is False for every port.
    `channel` is zero-based here (the env is 1-16, as a player counts).

    `routes` are the per-device choices saved from the touch menu
    ({device key: target}, `patch_browser.midi_routing`). They are not in the
    environment: `from_env` leaves them empty and the daemon adds them with
    `with_routes` whenever the saved file changes.
    """

    enabled: bool = False
    sources: tuple[str, ...] = ()
    channel: int | None = None
    soundfont: str = DEFAULT_SAMPLER_SF2
    routes: Mapping[str, str] = field(default_factory=dict, compare=False)

    def with_routes(self, routes: Mapping[str, str]) -> "SamplerConfig":
        return replace(self, routes=dict(routes))

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> "SamplerConfig":
        env = os.environ if env is None else env
        return cls(
            enabled=env.get("MPE_SAMPLER", "0").strip() not in ("", "0"),
            sources=parse_extra_exclusions(env.get("MPE_SAMPLER_SOURCES")),
            channel=_parse_channel(env.get("MPE_SAMPLER_CHANNEL")),
            soundfont=(env.get("MPE_SAMPLER_SF2") or "").strip() or DEFAULT_SAMPLER_SF2,
        )


def _parse_channel(spec: str | None) -> int | None:
    """1-16 -> 0-15. Anything else is "no rewrite", never a guess."""
    try:
        value = int((spec or "").strip())
    except ValueError:
        return None
    return value - 1 if 1 <= value <= 16 else None


def is_sampler_source(
    port_name: str,
    sampler: SamplerConfig | None,
    extra_exclusions=(),
) -> bool:
    """THE decision: does everything this input port plays go to FluidSynth?

    The only place the question is answered. Port selection, binding and the
    menu's rows all ask here, so they cannot disagree. In order:

      1. the sampler off: nothing is a source
      2. an excluded port: never a source
      3. a saved route for this device (the touch menu): that route
      4. the `MPE_SAMPLER_SOURCES` list: a match is a source
      5. otherwise Surge
    """
    if sampler is None or not sampler.enabled:
        return False
    if not is_routable_controller(port_name, extra_exclusions):
        return False
    saved = sampler.routes.get(device_key(port_name))
    if saved is not None:
        return saved == TARGET_SAMPLER
    lowered = port_name.lower()
    return any(token in lowered for token in sampler.sources)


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
    _seen: int = field(default=0, repr=False)
    _promoted: bool = field(default=False, repr=False)

    @property
    def was_promoted(self) -> bool:
        return self._promoted

    @property
    def targets_sampler(self) -> bool:
        return self.target == TARGET_SAMPLER

    @property
    def is_classic(self) -> bool:
        return self.kind == KIND_CLASSIC

    @property
    def messages_seen(self) -> int:
        return self._seen

    def apply(self, raw: list[int], floor: float) -> list[list[int]]:
        """Transform one inbound message into zero or more outbound ones."""
        self._seen += 1
        if self.target == TARGET_SAMPLER:
            return [self._to_sampler(raw)]
        if self.translator is None:
            # MPE path: byte-identical to the pre-router daemon.
            out = remap_midi_message(raw, floor)
            return [out] if out else []

        # A device classified classic that behaves like MPE was misjudged.
        # Left alone it still makes sound, so nothing errors -- only its
        # per-note expression collapses, silently. Promote it instead.
        if self.detector is not None and self.detector.observe(raw):
            return self._promote(raw, floor)

        return self.translator.translate(raw)

    def _to_sampler(self, raw: list[int]) -> list[int]:
        """Bytes in, bytes out. No remap, no translation, no promotion: the
        sampler wants the controller's own stream. The one edit is the
        optional channel rewrite (e.g. 10 for General MIDI drums), and it
        touches channel-voice messages only -- system messages carry no
        channel."""
        out = list(raw)
        if self.channel is not None and out and 0x80 <= out[0] < 0xF0:
            out[0] = (out[0] & 0xF0) | self.channel
        return out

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
        """Release anything held. Called on unplug so a yanked cable
        cannot leave a note sounding forever."""
        if self.translator is None:
            return []
        return self.translator.all_notes_off()


def bind_source(
    port_name: str,
    classification: Classification,
    *,
    on_promote: Callable[[str], None] | None = None,
    sampler: SamplerConfig | None = None,
    extra_exclusions=(),
) -> SourceBinding:
    if is_sampler_source(port_name, sampler, extra_exclusions):
        return SourceBinding(
            port_name=port_name,
            kind=KIND_SAMPLER,
            target=TARGET_SAMPLER,
            channel=sampler.channel,
        )
    if classification.kind == KIND_CLASSIC:
        return SourceBinding(
            port_name=port_name,
            kind=KIND_CLASSIC,
            translator=ClassicToMpe(),
            detector=BehaviouralMpeDetector(),
            on_promote=on_promote,
        )
    return SourceBinding(port_name=port_name, kind=KIND_MPE, translator=None)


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
            and not is_sampler_source(name, sampler, extra_exclusions)
        ):
            continue
        selected.append(name)
    return selected


def routable_devices(
    port_names,
    bound: Mapping[str, SourceBinding],
    *,
    sampler: SamplerConfig | None,
    extra_exclusions=(),
    classify: Callable[[str], Classification],
) -> list[dict]:
    """The rows of the routing menu: every connected controller, once.

    A controller is any input port the router does not exclude, so the menu and
    the binding share one exclusion list. `bound` maps port name to the open
    binding; a port nobody bound (classic routing off) is still listed, marked
    `bound: False`, with the target it would take. The kind is the controller's
    (mpe/classic), never "sampler".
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
        binding = bound.get(name)
        if binding is not None:
            target = binding.target
            kind = binding.kind if binding.kind != KIND_SAMPLER else classify(name).kind
        else:
            target = (
                TARGET_SAMPLER
                if is_sampler_source(name, sampler, extra_exclusions)
                else TARGET_SURGE
            )
            kind = classify(name).kind
        rows.append(
            {
                "key": key,
                "name": device_display_name(name),
                "kind": kind,
                "target": target,
                "bound": binding is not None,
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
