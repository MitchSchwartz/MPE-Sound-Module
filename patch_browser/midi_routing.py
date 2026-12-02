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

The decision itself is `scripts/midi_router.is_sampler_source` and nowhere
else. This module only holds what that decision is given: the saved routes,
the stable name they are keyed by, and the file the menu reads.

Precedence, for the record: saved route > `MPE_SAMPLER_SOURCES` > Surge.
Exclusions and `MPE_SAMPLER=0` beat all three.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping

from patch_browser.json_store import atomic_write_json, read_json_dict

TARGET_SURGE = "surge"
TARGET_SAMPLER = "sampler"
TARGETS = (TARGET_SURGE, TARGET_SAMPLER)

ROUTING_FILE = Path.home() / ".patch_browser_midi_routing.json"
LIVE_DEVICES_FILE = Path(os.environ.get("MPE_RUN_DIR") or "/run/mpe") / "midi-devices.state"

#: Shown in the menu when the sampler engine is not enabled on this unit.
SAMPLER_OFF_NOTE = "Sampler is off on this unit (MPE_SAMPLER)."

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

def load_routes(path: Path | None = None) -> dict[str, str]:
    """Saved routes, {device key: target}. A missing, corrupt or wrongly shaped
    file is no routes at all, so the router falls back to the env list; one bad
    entry does not discard the good ones."""
    raw = read_json_dict(path or ROUTING_FILE, label="MIDI routing").get("routes")
    if not isinstance(raw, dict):
        return {}
    return {k: v for k, v in raw.items() if isinstance(k, str) and v in TARGETS}


def store_stamp(path: Path | None = None) -> int | None:
    """What a cheap change check compares: the file's mtime, None when absent."""
    try:
        return (path or ROUTING_FILE).stat().st_mtime_ns
    except OSError:
        return None


def set_route(key: str, target: str, path: Path | None = None) -> None:
    """Save one device's route (atomic: temp file + rename)."""
    if target not in TARGETS:
        raise ValueError(f"unknown MIDI route target {target!r}")
    target_path = path or ROUTING_FILE
    routes = load_routes(target_path)
    routes[key] = target
    atomic_write_json(target_path, {"routes": routes})


# --- what is connected --------------------------------------------------------

@dataclass(frozen=True)
class LiveDevices:
    sampler_enabled: bool
    devices: tuple[Mapping[str, object], ...]


def write_live_devices(
    devices: list[dict], *, sampler_enabled: bool, path: Path | None = None
) -> None:
    atomic_write_json(
        path or LIVE_DEVICES_FILE,
        {"sampler_enabled": bool(sampler_enabled), "devices": devices},
        sort_keys=False,
    )


def read_live_devices(path: Path | None = None) -> LiveDevices:
    """The daemon's current device list; empty when it has published nothing."""
    raw = read_json_dict(path or LIVE_DEVICES_FILE, label="MIDI devices")
    rows = raw.get("devices")
    devices = tuple(
        row
        for row in (rows if isinstance(rows, list) else ())
        if isinstance(row, dict) and isinstance(row.get("key"), str) and row.get("target") in TARGETS
    )
    return LiveDevices(sampler_enabled=bool(raw.get("sampler_enabled")), devices=devices)
