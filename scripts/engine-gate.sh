#!/usr/bin/env bash
# ExecCondition= for the engine units the owner can switch off from the touch
# UI (mpe-sampler, mpe-sooperlooper). Exit 0: run. Exit 1: skip the unit, which
# systemd treats as a clean "not started", not a failure, so Restart= does not
# fire. The decision is the file patch_browser/engine_switch.py writes.
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "$(readlink -f "$0" 2>/dev/null || echo "$0")")" && pwd)"
# shellcheck source=lib/paths.sh
source "$SCRIPT_DIR/lib/paths.sh"
# shellcheck source=lib/audio-engine.sh
source "$SCRIPT_DIR/lib/audio-engine.sh"

engine="${1:?usage: engine-gate.sh <sampler|looper>}"
if mpe_engine_off "$engine"; then
    echo "engine-gate: $engine is switched off (touch UI) — not starting"
    exit 1
fi
