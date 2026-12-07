"""Which kind of controller is this? Pure classification, no I/O.

Plan: docs/CLASSIC-MIDI-PLAN.md §3.1. Priority order:

  1. MPE Configuration Message (RPN 6) — the standards-correct signal, needs no
     device list and works for hardware nobody has heard of.
  2. Known-device table — MPE devices that never send MCM. The ROLI path today.
  3. Default CLASSIC.

Defaulting to classic is deliberate. An unknown keyboard is far more likely to
be an ordinary one, and the two errors are not symmetric: classic-treated-as-MPE
bends 24x too wide (plan §1.A), while MPE-treated-as-classic merely loses
per-note expression. Surge does not filter master-channel notes (plan §7.2), so
a misclassified device PLAYS, wrongly, rather than falling silent — which is why
every result carries a ``reason`` the UI can show. A classification you cannot
see is one you cannot debug.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from scripts.midi_translate import (
    CC_DATA_ENTRY_MSB,
    CC_RPN_LSB,
    CC_RPN_MSB,
    CONTROL_CHANGE,
)

KIND_MPE = "mpe"
KIND_CLASSIC = "classic"

RPN_MPE_CONFIGURATION = 6
LOWER_ZONE_MASTER = 0   # MIDI channel 1
UPPER_ZONE_MASTER = 15  # MIDI channel 16

# Devices that are MPE but do not announce it. Matched case-insensitively
# against the ALSA client name.
KNOWN_MPE_PORT_PATTERNS: tuple[str, ...] = (
    r"lumi",
    r"seaboard",
    r"roli",
    r"linnstrument",
    r"osmose",
    r"continuum",
)
# USB vendor IDs, lowercase hex. 2af4 = ROLI.
KNOWN_MPE_USB_VENDORS: frozenset[str] = frozenset({"2af4"})

REASON_MCM = "announced MPE (MCM)"
REASON_KNOWN_NAME = "known MPE device (name)"
REASON_KNOWN_USB = "known MPE device (USB id)"
REASON_DEFAULT = "no MPE signal — treated as classic"
REASON_OVERRIDE = "manual override"


@dataclass(frozen=True)
class Classification:
    """What the router decided, and why. ``reason`` is shown in the UI."""

    kind: str
    reason: str
    member_channels: int | None = None

    @property
    def is_mpe(self) -> bool:
        return self.kind == KIND_MPE


class MpeConfigDetector:
    """Watches a device's stream for an MPE Configuration Message.

    MCM is RPN 6 on channel 1 (lower zone) or 16 (upper), sent as three CCs
    (plan §7.4)::

        CC 101 = 6      RPN MSB
        CC 100 = 0      RPN LSB
        CC 6   = count  member channels; 0 disables the zone

    RPN state is per channel: a device may address the lower zone while an RPN
    is half-selected on another channel, and mixing them would read a bend-range
    message as a zone declaration.
    """

    def __init__(self) -> None:
        self._rpn: dict[int, tuple[int | None, int | None]] = {}
        self.member_channels: int | None = None

    @property
    def seen(self) -> bool:
        """True once a zone-ENABLING MCM has been seen.

        ``mm = 0`` disables the zone, so it is an MCM but not evidence of an
        MPE device — treating it as such would classify a device as MPE at the
        moment it said it was not.
        """
        return bool(self.member_channels)

    def feed(self, msg: list[int]) -> bool:
        """Consume one message. Returns True if it completed an MCM."""
        if len(msg) < 3 or msg[0] & 0xF0 != CONTROL_CHANGE:
            return False
        channel = msg[0] & 0x0F
        cc, value = msg[1], msg[2]
        msb, lsb = self._rpn.get(channel, (None, None))

        if cc == CC_RPN_MSB:
            self._rpn[channel] = (value, lsb)
            return False
        if cc == CC_RPN_LSB:
            self._rpn[channel] = (msb, value)
            return False
        if cc == CC_DATA_ENTRY_MSB:
            if (msb, lsb) != (RPN_MPE_CONFIGURATION, 0):
                return False
            if channel not in (LOWER_ZONE_MASTER, UPPER_ZONE_MASTER):
                return False  # MCM is only valid on a zone master
            if not 0 <= value <= 15:
                return False
            self.member_channels = value
            self._rpn.pop(channel, None)
            return True
        return False


def name_looks_mpe(port_name: str) -> bool:
    lowered = (port_name or "").lower()
    return any(re.search(p, lowered) for p in KNOWN_MPE_PORT_PATTERNS)


def classify_port(
    port_name: str,
    *,
    usb_vendors: frozenset[str] | set[str] | None = None,
    detector: MpeConfigDetector | None = None,
    override: str | None = None,
) -> Classification:
    """Decide what a port is. Cheap and repeatable — call again on hot-plug."""
    if override in (KIND_MPE, KIND_CLASSIC):
        return Classification(kind=override, reason=REASON_OVERRIDE)
    if detector is not None and detector.seen:
        return Classification(
            kind=KIND_MPE,
            reason=REASON_MCM,
            member_channels=detector.member_channels,
        )
    if name_looks_mpe(port_name):
        return Classification(kind=KIND_MPE, reason=REASON_KNOWN_NAME)
    if usb_vendors and KNOWN_MPE_USB_VENDORS & {v.lower() for v in usb_vendors}:
        return Classification(kind=KIND_MPE, reason=REASON_KNOWN_USB)
    return Classification(kind=KIND_CLASSIC, reason=REASON_DEFAULT)


# Ports the router must never bind, matched case-insensitively as substrings.
#
# These are exclusions of *policy*, not of classification -- each one would
# classify perfectly well, and binding it would still be wrong:
#
#   Midi Through      ALSA's loopback. Surge reads it; binding it would feed
#                     the router's own output back to itself.
#   RtMidi output     the router's own virtual output port.
#   APC mini mk2 Control
#                     the looper's control surface. Its clip-launch and
#                     transport presses are notes on the wire; routing them
#                     would play them as pitches while launching clips.
#                     The APC's *Notes* port is a separate ALSA port and is
#                     deliberately NOT excluded.
#   APC MINI MIDI     the mk1's ONLY port. The rule above is mk2-shaped: it
#                     assumes a device that splits control and notes across two
#                     ports, so excluding one leaves the other free to play.
#                     The mk1 has no Notes mode at all -- one port carries the
#                     grid, and nothing else -- so the mk2 token never matched
#                     and the router bound the whole surface as a keyboard.
#                     Measured 2026-09-06: with an mk1 on the desk the router
#                     logged "Listening: APC MINI:APC MINI MIDI 1 16:0
#                     [classic]" and every pad played a pitch in Surge.
#                     The token is "apc mini midi", not "apc mini": the latter
#                     would also swallow the mk2's Notes port, which is the one
#                     APC port that IS meant to reach the synth.
ROUTER_PORT_EXCLUSIONS = (
    "midi through",
    "rtmidi output",
    "apc mini mk2 control",
    "apc mini midi",
)

# Ports the router binds but that are not instruments a player routes: the
# looper's own ALSA client (`mpe-looper:sooperlooper`, `mpe-looper-apc-*`).
# Kept bound -- what it sends today still reaches Surge (realtime clock bytes
# pass through when MPE_MIDI_CLOCK_THROUGH is on) -- and only hidden from the
# MIDI routing menu. Moving one into ROUTER_PORT_EXCLUSIONS is a behaviour
# change to the live router and needs its own evidence.
# Also a keyboard's EDITOR port (VI61's "VI61 EDITOR In"): the vendor's
# settings software talks SysEx on it, and no one plays notes through it, so a
# second VI61 row in the menu is noise.
NOT_ROUTABLE_PORTS = ("mpe-looper", " editor")


def is_routable_controller(port_name: str, extra=()) -> bool:
    """Should this port get a row in the MIDI routing menu?"""
    if is_router_excluded(port_name, extra):
        return False
    lowered = port_name.lower()
    return not any(token in lowered for token in NOT_ROUTABLE_PORTS)


def is_router_excluded(port_name: str, extra=()) -> bool:
    lowered = port_name.lower()
    tokens = tuple(ROUTER_PORT_EXCLUSIONS) + tuple(extra)
    return any(token in lowered for token in tokens)


class BehaviouralMpeDetector:
    """Spot an MPE controller that never announced itself.

    Classification is declarative: a device is MPE if it sends an MPE
    Configuration Message, or if its port name / USB vendor is one we
    recognise. A controller that does neither is treated as classic --
    and then the translator re-allocates channels for a device that was
    already assigning them correctly. It still makes sound, so nothing
    errors; only the per-note expression quietly collapses.

    That is the failure shape this appliance keeps producing: a reading
    that looks the same whether it is working or broken. This detector
    is the behavioural cross-check.

    The evidence required is deliberately narrow, because a false
    positive is worse than a miss: promoting a genuine classic keyboard
    to MPE would scatter its notes across channels it never intended.
    A classic keyboard plays on ONE channel. So we require pitch bend on
    at least two distinct channels that have each also carried a note --
    per-note bend on separate channels is the defining MPE behaviour and
    no single-channel instrument can produce it.

    Notably NOT sufficient on their own:
      - notes on many channels (a multi-timbral split does this)
      - bend on one channel (every classic keyboard with a wheel)
    """

    #: Distinct channels needing both a note and a bend before we call it.
    REQUIRED_CHANNELS = 2

    def __init__(self) -> None:
        self._noted: set[int] = set()
        self._bent: set[int] = set()

    @property
    def evidence_channels(self) -> frozenset[int]:
        """Channels that have carried both a note and a pitch bend."""
        return frozenset(self._noted & self._bent)

    @property
    def looks_like_mpe(self) -> bool:
        return len(self.evidence_channels) >= self.REQUIRED_CHANNELS

    def observe(self, message) -> bool:
        """Feed one inbound message. Returns True once, on the transition
        to looks_like_mpe, so the caller can act without re-triggering."""
        data = list(message or [])
        if len(data) < 2 or data[0] < 0x80 or data[0] >= 0xF0:
            return False
        was = self.looks_like_mpe
        status, channel = data[0] & 0xF0, data[0] & 0x0F
        if status == 0x90 and len(data) >= 3 and data[2] > 0:
            self._noted.add(channel)
        elif status == 0xE0:
            self._bent.add(channel)
        else:
            return False
        return self.looks_like_mpe and not was

    def reset(self) -> None:
        self._noted.clear()
        self._bent.clear()


def parse_overrides(spec: str | None) -> tuple[tuple[str, str], ...]:
    """Parse MPE_MIDI_OVERRIDE, e.g. "keystation=classic,osmose=mpe".

    Each entry is `port-substring=kind`, matched case-insensitively.
    Order is preserved so the first match wins, which lets a specific
    rule sit in front of a broad one. Malformed or unknown-kind entries
    are dropped rather than raising: a typo in an env var must not stop
    the appliance from booting with MIDI.
    """
    out: list[tuple[str, str]] = []
    for chunk in (spec or "").split(","):
        chunk = chunk.strip()
        if not chunk or "=" not in chunk:
            continue
        needle, _, kind = chunk.partition("=")
        needle, kind = needle.strip().lower(), kind.strip().lower()
        if not needle or kind not in (KIND_MPE, KIND_CLASSIC):
            continue
        out.append((needle, kind))
    return tuple(out)


def override_for(port_name: str, overrides) -> str | None:
    """The configured kind for this port, or None. First match wins."""
    lowered = port_name.lower()
    for needle, kind in overrides:
        if needle in lowered:
            return kind
    return None


def parse_extra_exclusions(spec: str | None) -> tuple[str, ...]:
    """Parse MPE_ROUTER_EXCLUDE, a comma-separated list of substrings.

    Lets a port be kept away from the router without a code change --
    e.g. a DIN jack on an audio interface that carries something the
    synth should not play.
    """
    return tuple(
        chunk.strip().lower()
        for chunk in (spec or "").split(",")
        if chunk.strip()
    )
