#!/usr/bin/env bash
# Start the trunk insert: the stage gain, then the effects.
#
# Always, whatever MPE_FX_HOST says. The insert carries the trunk's level
# (per-patch normalization, device mode's headroom and the trim-mode Vol
# fader: patch_normalization.stage_db), so without it every patch plays as
# authored and the fader does nothing. MPE_FX_HOST gates only the effects: the
# policy, its UI and the CC 1 route (fx_host_protocol.enabled). With the flag
# off nothing sends `chain`, and the insert is the stage alone.
#
# --check answers "would this start?" and exits 0 without reaching the binary —
# the same reason as start-mpe-live-monitor.sh: a test that ran this for real on
# a machine with jackd would move the trunk and then SIGKILL the one process
# that could give it back.
set -euo pipefail

CHECK_ONLY=0
if [ "${1:-}" = "--check" ]; then
    CHECK_ONLY=1
fi

SCRIPT_DIR="$(cd "$(dirname "$(readlink -f "$0" 2>/dev/null || echo "$0")")" && pwd)"
# shellcheck source=lib/paths.sh
source "$SCRIPT_DIR/lib/paths.sh"

if [ "$CHECK_ONLY" -eq 1 ]; then
    echo "mpe-fx-host: enabled (the stage gain runs whatever MPE_FX_HOST=${MPE_FX_HOST:-0} says)"
    exit 0
fi

BIN="$MPE_MODULE_REPO/native/mpe-fx-host/mpe-fx-host"
FX_DIR="$MPE_MODULE_REPO/native/mpe-fx-host"
# shellcheck source=lib/native-bin.sh
source "$SCRIPT_DIR/lib/native-bin.sh"
mpe_native_require mpe-fx-host "$BIN" "$MPE_MODULE_REPO/scripts/build-mpe-fx-host.sh" || exit 1
# The binary is gitignored, so a pull leaves the old one in place. An old host
# ignores the `gain` datagram while the browser has stopped cutting in Surge,
# which plays every normalization cut and the Vol fader at full. Rebuild
# whenever a source is newer, and refuse to start a binary that failed to.
# A read-only tree (the image's code tree) cannot rebuild, and the image ships
# no `make`: there the binary counts as current unless a C source or header
# beside it is newer, and a stale one is refused, loudly. Until 2026-12-16 this
# asked `make -q`, which on the image failed for want of `make`, so the stage
# gain never started there (570 restarts in one boot). Dev mode on the image is
# the same case with a writable tree: no `make`, so the mtime check applies, and
# dev-mode.sh has copied in the image's binary when the sources match it.
if mpe_native_dir_writable "$FX_DIR" && command -v make >/dev/null 2>&1; then
    if ! make -s -C "$FX_DIR" all; then
        echo "mpe-fx-host: rebuild failed; not starting a possibly stale binary" >&2
        exit 1
    fi
elif [ -n "$(find "$FX_DIR" -maxdepth 1 -type f \( -name '*.c' -o -name '*.h' \) -newer "$BIN" -print -quit)" ]; then
    echo "mpe-fx-host: $BIN is older than its sources and $FX_DIR is not writable (read-only code tree); not starting a possibly stale binary" >&2
    exit 1
fi
if [ ! -x "$BIN" ]; then
    echo "mpe-fx-host: binary missing after build" >&2
    exit 1
fi

exec "$BIN"
