#!/usr/bin/env bash
# Pi 5 day-0 Tier 1 apt — build + JACK smoke path. No touch UI (Tier 3).
# Canon: docs/measurements/PROMPT-PI5-DAY0.md §1a
#
# Run ON the Pi (Mitch gate: sudo apt). Idempotent.
# Offline image build (MPE_OFFLINE_BUILD=1, scripts/lib/offline-build.sh): MPE_PI_USER
# is required, and the checks that need a running unit (a login's ulimit -r, free) are skipped.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
# shellcheck source=SCRIPTDIR/lib/offline-build.sh
source "$SCRIPT_DIR/lib/offline-build.sh"

echo "=== Pi 5 day-0 Tier 1 apt ==="

# jackd2 RT limits — non-interactive "yes" (auto-no silently breaks latency)
if command -v debconf-set-selections >/dev/null 2>&1; then
    echo "jackd2 jackd/tweak_rt_limits boolean true" | sudo debconf-set-selections
fi

sudo apt update
sudo apt install -y \
    build-essential cmake git jackd2 alsa-utils rt-tests \
    libcairo2-dev libxkbcommon-x11-dev libxkbcommon-dev \
    libxcb-cursor-dev libxcb-keysyms1-dev libxcb-util-dev \
    libxrandr-dev libxinerama-dev libxcursor-dev \
    libasound2-dev libjack-jackd2-dev libfreetype6-dev libglu1-mesa-dev

# mpe-sampler (MPE_SAMPLER=1 in player-env-parity.pi5.env) needs fluidsynth and the
# default soundfont; without them it logs "soundfont not found" and stays inactive.
# --no-install-recommends: fluidsynth recommends qsynth, a desktop GUI.
sudo apt install -y --no-install-recommends fluidsynth fluid-soundfont-gm
# The update installer (scripts/update/mpe_update.py) formats and fills the inactive
# boot partition with these. Installed by name, so the seal's autoremove keeps them.
sudo apt install -y --no-install-recommends mtools dosfstools
# The package enables a per-user fluidsynth.service that starts on any login (ssh
# included) and opens the audio device beside JACK. mpe-sampler runs its own.
mpe_sudo_sctl --global mask fluidsynth.service

if mpe_offline; then
    PI_USER="$(mpe_offline_user)"
else
    PI_USER="${MPE_PI_USER:-$(id -un)}"
fi
if ! id -nG "$PI_USER" 2>/dev/null | tr ' ' '\n' | grep -qx audio; then
    echo "Adding $PI_USER to group audio ..."
    sudo usermod -aG audio "$PI_USER"
    echo "NOTE: log out and back in (or reboot) so ulimit -r applies to $PI_USER"
fi

echo ""
echo "=== JACK RT limits file (repair path) ==="
sudo "$REPO_ROOT/scripts/install-jack-audio-limits.sh"

echo ""
echo "=== RT / JACK verification ==="
if ! "$REPO_ROOT/scripts/verify-jack-rt-limits.sh" "$PI_USER"; then
    echo ""
    echo "Fix RT limits before trusting any latency number." >&2
    exit 1
fi

echo ""
echo "=== Memory (swap guidance) ==="
if mpe_offline; then
    # free reports the build host's memory, not the appliance's.
    _mpe_offline_skip "free (memory of a running unit)"
else
    free -h
    total_mb="$(free -m | awk '/^Mem:/{print $2}')"
fi
if mpe_offline; then
    :
elif [ "${total_mb:-0}" -ge 7000 ] 2>/dev/null; then
    echo "OK: ${total_mb}MB RAM — skip swap for Surge build on 8GB Pi 5"
else
    echo "NOTE: ${total_mb}MB RAM — if the build runs out of memory, see https://soundmodule.mitchschwartz.co/build/build-from-source/#if-the-build-runs-out-of-memory"
fi

echo ""
echo "Tier 1 complete. Next: scripts/build-surge.sh --arch a76 && scripts/install-surge-from-build.sh --arch a76"
echo "Instruments (Tier 2): scripts/build-mpe-peak-meter.sh --required && scripts/build-mpe-xrun-probe.sh"
