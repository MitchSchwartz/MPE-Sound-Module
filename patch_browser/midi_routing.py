"""Which MIDI input goes to Surge and which to the sampler: the saved routing.

Two files, deliberately different in lifetime:

  ROUTING_FILE        the choice. In the user's home like the other settings
                      (`~/.patch_browser_*.json`), so it survives a reboot --
                      a gig depends on the routing staying where it was put.
                      Written by the touch UI, read by the router daemon.
  LIVE_DEVICES_FILE   what is connected right now. On tmpfs, rewritten by the
                      router daemon whenever its bindings change, read by the
                      touch UI to draw the menu. It is the daemon's own view,
                      so the menu cannot offer a device the daemon would not
                      bind (the looper's port, Midi Through, ...).

The decision itself is `scripts/midi_router.sampler_targets` and nowhere
else. This module only holds what that decision is given: the saved routes,
the stable name they are keyed by, and the file the menu reads.

A route is one target or several: Surge, Sampler A, Sampler B. It is stored as
a string when it is one target (older code reads that) and as a list when it is
several. An empty list is an unassigned controller (Layer on, every slot
unticked): it plays nothing. That is not the same as no saved route, which
falls back to the env list and then Surge. The old name "sampler" is Sampler A. Each device also has a `multi`
flag, the mode its row in the routing sheet is in (a tap moves the controller,
or a tap ticks and unticks slots).

Precedence, for the record: saved route > `MPE_SAMPLER_SOURCES` > Surge.
Exclusions, a unit with no sampler and the owner's switch (`engine_switch`)
beat all three: while the sampler is not running every route plays Surge, and
the saved choices come back with it.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping

from patch_browser.json_store import atomic_write_json, read_json_dict

TARGET_SURGE = "surge"
TARGET_SAMPLER_A = "sampler_a"
TARGET_SAMPLER_B = "sampler_b"
#: In slot order: a route's targets are always kept in this order.
TARGETS = (TARGET_SURGE, TARGET_SAMPLER_A, TARGET_SAMPLER_B)
SAMPLER_TARGETS = (TARGET_SAMPLER_A, TARGET_SAMPLER_B)
#: What a route called its one sampler before there were two.
LEGACY_TARGET_SAMPLER = "sampler"

ROUTING_FILE = Path.home() / ".patch_browser_midi_routing.json"
LIVE_DEVICES_FILE = Path(os.environ.get("MPE_RUN_DIR") or "/run/mpe") / "midi-devices.state"

#: Shown in the menu while the sampler is not running. Two causes, two notes:
#: the owner switched it off (tap the Sampler slot to bring it back), or this
#: unit has no sampler at all.
SAMPLER_OFF_NOTE = "Sampler is switched off. Tap the Sampler slot to turn it on."
SAMPLER_ABSENT_NOTE = "This unit has no sampler."
#: Shown while Sampler B has no preset: a controller cannot be sent to an empty slot.
SAMPLER_B_EMPTY_NOTE = "Sampler B is empty. Pick a preset on its tab first."

# rtmidi names an ALSA port "<client>:<port name> <client id>:<port id>". The
# trailing id pair is assigned at plug time and changes on every re-plug.
_ALSA_IDS = re.compile(r"\s+\d+:\d+$")


def device_key(port_name: str) -> str:
    """The stable name a route is saved under: the port name without the ALSA
    client and port numbers, which change every time the device is replugged."""
    return _ALSA_IDS.sub("", (port_name or "").strip())


def device_display_name(port_name: str) -> str:
    """What a row calls the device: the port name, without the client prefix."""
    key = device_key(port_name)
    return key.split(":", 1)[1] if ":" in key else key


# --- the saved routes ---------------------------------------------------------

def normalize_targets(value: object) -> tuple[str, ...] | None:
    """A stored route (string or list) as a tuple of targets in slot order, or
    None when it is not a route: wrongly shaped, or naming a target that does
    not exist. An empty list is a route: the controller is unassigned, and the
    tuple is empty. "sampler" is Sampler A."""
    items = [value] if isinstance(value, str) else value
    if not isinstance(items, (list, tuple)):
        return None
    wanted: set[str] = set()
    for item in items:
        if item == LEGACY_TARGET_SAMPLER:
            item = TARGET_SAMPLER_A
        if item not in TARGETS:
            return None
        wanted.add(item)
    return tuple(t for t in TARGETS if t in wanted)


def toggled(targets: tuple[str, ...], target: str) -> tuple[str, ...]:
    """`targets` with `target` ticked or unticked, in slot order. Unticking the
    last one leaves the controller unassigned: ()."""
    wanted = set(targets) ^ {target}
    return tuple(t for t in TARGETS if t in wanted)


def row_targets(row: Mapping[str, object]) -> tuple[str, ...]:
    """The targets a live device row plays: its `targets`, or, for a row that
    only has the single `target`, that one. Empty when the row names neither,
    and for an unassigned controller (`targets` is an empty list)."""
    found = normalize_targets(row.get("targets")) if "targets" in row else None
    if found is not None:
        return found
    return normalize_targets(row.get("target")) or ()


def load_routes(path: Path | None = None) -> dict[str, tuple[str, ...]]:
    """Saved routes, {device key: targets}. A missing, corrupt or wrongly shaped
    file is no routes at all, so the router falls back to the env list; one bad
    entry does not discard the good ones. An unassigned device is kept, as ();
    a device with no entry is not in the result."""
    raw = read_json_dict(path or ROUTING_FILE, label="MIDI routing").get("routes")
    if not isinstance(raw, dict):
        return {}
    routes: dict[str, tuple[str, ...]] = {}
    for key, value in raw.items():
        targets = normalize_targets(value) if isinstance(key, str) else None
        if targets is not None:
            routes[key] = targets
    return routes


def load_multi(path: Path | None = None) -> dict[str, bool]:
    """The devices whose row is in multi-select mode ({device key: True}); a
    device not listed is in single mode."""
    raw = read_json_dict(path or ROUTING_FILE, label="MIDI routing").get("multi")
    if not isinstance(raw, dict):
        return {}
    return {k: True for k, v in raw.items() if isinstance(k, str) and v is True}


def store_stamp(path: Path | None = None) -> int | None:
    """What a cheap change check compares: the file's mtime, None when absent."""
    try:
        return (path or ROUTING_FILE).stat().st_mtime_ns
    except OSError:
        return None


def _stored(targets) -> str | list[str]:
    """One target as a string, several (or none: unassigned) as a list. Sampler A alone keeps the old
    name "sampler": code from before the two slots reads only "surge" and
    "sampler", so a downgrade still finds the route."""
    if len(targets) == 1:
        return LEGACY_TARGET_SAMPLER if targets[0] == TARGET_SAMPLER_A else targets[0]
    return list(targets)


def set_route(
    key: str, target: str | list[str] | tuple[str, ...], path: Path | None = None,
    *, multi: bool | None = None,
) -> None:
    """Save one device's route (atomic: temp file + rename). One target is
    written as a string, several as a list. `multi` sets the row's mode; left
    as None the device keeps the mode it had."""
    targets = normalize_targets(target)
    if targets is None:
        raise ValueError(f"unknown MIDI route target {target!r}")
    target_path = path or ROUTING_FILE
    routes: dict[str, str | list[str]] = {
        k: _stored(v) for k, v in load_routes(target_path).items()
    }
    routes[key] = _stored(targets)
    flags = load_multi(target_path)
    if multi is not None:
        if multi:
            flags[key] = True
        else:
            flags.pop(key, None)
    payload: dict[str, object] = {"routes": routes}
    if flags:
        payload["multi"] = flags
    atomic_write_json(target_path, payload)


def set_routes(
    routes: Mapping[str, object], multi: Mapping[str, bool] | None = None, path: Path | None = None,
) -> None:
    """Save several devices' routes and Layer flags in one atomic write (a Rack
    scene). Each device in `routes` or `multi` takes the given targets and its
    flag (`multi[key]` true, else single mode); every other device keeps its
    route and flag. Stored as `set_route` stores them (`_stored`), so Sampler A
    alone is still written as "sampler"."""
    multi = multi or {}
    target_path = path or ROUTING_FILE
    stored: dict[str, str | list[str]] = {k: _stored(v) for k, v in load_routes(target_path).items()}
    for key, value in routes.items():
        targets = normalize_targets(value)
        if targets is None:
            raise ValueError(f"unknown MIDI route target {value!r}")
        stored[key] = _stored(targets)
    flags = load_multi(target_path)
    for key in set(routes) | set(multi):
        if multi.get(key) is True:
            flags[key] = True
        else:
            flags.pop(key, None)
    payload: dict[str, object] = {"routes": stored}
    if flags:
        payload["multi"] = flags
    atomic_write_json(target_path, payload)


# --- what is connected --------------------------------------------------------

@dataclass(frozen=True)
class LiveDevices:
    """What the router daemon published. `sampler_enabled` is whether the
    sampler is RUNNING (it can take a route); `sampler_provisioned` is whether
    this unit has one at all, so an owner-off sampler keeps its slot and can
    be switched back on. Both are the authority's answers, relayed."""

    sampler_enabled: bool
    devices: tuple[Mapping[str, object], ...]
    sampler_provisioned: bool | None = None

    def __post_init__(self) -> None:
        if self.sampler_provisioned is None:
            object.__setattr__(self, "sampler_provisioned", self.sampler_enabled)


def write_live_devices(
    devices: list[dict], *, sampler_enabled: bool, sampler_provisioned: bool | None = None,
    path: Path | None = None,
) -> None:
    if sampler_provisioned is None:
        sampler_provisioned = sampler_enabled
    atomic_write_json(
        path or LIVE_DEVICES_FILE,
        {"sampler_enabled": bool(sampler_enabled), "sampler_provisioned": bool(sampler_provisioned),
         "devices": devices},
        sort_keys=False,
    )


def read_live_devices(path: Path | None = None) -> LiveDevices:
    """The daemon's current device list; empty when it has published nothing.
    A row with an empty `targets` list is an unassigned controller and is kept
    (its `target` is None); a row naming no target at all is dropped."""
    raw = read_json_dict(path or LIVE_DEVICES_FILE, label="MIDI devices")
    rows = raw.get("devices")
    devices = tuple(
        {**row, "targets": list(targets), "target": targets[0] if targets else None}
        for row in (rows if isinstance(rows, list) else ())
        if isinstance(row, dict) and isinstance(row.get("key"), str)
        for targets in (row_targets(row),)
        if targets or row.get("targets") == []
    )
    provisioned = raw.get("sampler_provisioned")
    return LiveDevices(
        sampler_enabled=bool(raw.get("sampler_enabled")),
        devices=devices,
        sampler_provisioned=provisioned if isinstance(provisioned, bool) else None,
    )
