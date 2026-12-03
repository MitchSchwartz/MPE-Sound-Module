#!/usr/bin/env bash
# Start the MIDI router.
#
# These gates predate classic-MIDI support, when a ROLI was the only thing the
# daemon could bind and starting without one was pointless. With
# MPE_ROUTE_CLASSIC=1 that is no longer true: a plain keyboard is a valid and
# sufficient reason to run, and exiting here meant an appliance with only a
# classic keyboard never started the router at all -- before any Python ran,
# so nothing in the daemon's own logic could compensate.
#
# Measured on the appliance 2026-08-28: with the ROLI off the bus, the service
# reported "no Roli USB - idle exit 0" and went inactive while an APC mini mk2
# sat plugged in and ready.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$(readlink -f "$0" 2>/dev/null || echo "$0")")" && pwd)"
# shellcheck source=lib/paths.sh
source "$SCRIPT_DIR/lib/paths.sh"

ROUTE_CLASSIC="${MPE_ROUTE_CLASSIC:-0}"
# shellcheck source=lib/audio-engine.sh
source "$SCRIPT_DIR/lib/audio-engine.sh"
# shellcheck source=lib/engine-switch-check.sh
source "$SCRIPT_DIR/lib/engine-switch-check.sh"

# A sampler source is as good a reason to run as a classic keyboard: the
# daemon waits for the device and routes it to FluidSynth, with no ROLI needed.
# The question is whether this unit HAS a sampler, never whether the owner has
# it switched on: the daemon follows that switch while it runs (a route to an
# off sampler plays Surge and returns when the sampler comes back), and this
# unit has Restart=no, so exiting here would leave controllers unrouted until
# the next reboot.
if { [ "$ROUTE_CLASSIC" != "0" ] && [ -n "$ROUTE_CLASSIC" ]; } \
        || ! mpe_engine_unprovisioned sampler; then
    # Any controller will do, and the daemon waits for one rather than
    # exiting -- so blocking 15 s here for a ROLI that may never appear buys
    # nothing and delays a classic-only startup.
    :
else
    if ! lsusb 2>/dev/null | grep -qi '2af4:'; then
        echo "mpe-pressure-remap: no Roli USB and classic routing off — idle exit 0"
        exit 0
    fi

    bash "$SCRIPT_DIR/wait-for-usb-midi.sh"

    if ! aconnect -l 2>/dev/null | grep -qiE 'lumi|seaboard|roli'; then
        echo "mpe-pressure-remap: Roli USB without ALSA MIDI port — idle exit 0"
        exit 0
    fi
fi

exec python3 "$MPE_MODULE_REPO/scripts/mpe-pressure-remap.py"
