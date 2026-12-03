#!/usr/bin/env bash
# ExecCondition= for the engine units the owner can switch off (mpe-sampler,
# mpe-sooperlooper, mpe-looper-session). Exit 0: run. Exit 1: skip the unit,
# which systemd treats as a clean "not started", not a failure, so Restart=
# does not fire.
#
# The decision is patch_browser/engine_switch.py's, asked once per unit start
# (never from a periodic loop). The gate is FAIL-OPEN: it exits 1 only on a
# positive "off" answer. A broken library, a missing interpreter, a timeout or an
# unknown engine all start the unit, because a gate that fails closed makes the
# engine vanish with no failed unit. Never exit 255 (systemd: "not found").
# No errexit, nounset or ERR trap: every command that can fail is already in a `||`
# context, so those would only add a way to exit non-zero by accident. The one
# `exit 1` below is the positive off answer.

engine="${1:-}"
here="$(cd "$(dirname "$(readlink -f "$0" 2>/dev/null || echo "$0")")" 2>/dev/null && pwd)" || here=""
repo="${here%/scripts}"

out=""
rc=0
out="$(timeout 5 python3 -I "$repo/patch_browser/engine_switch.py" check "$engine" 2>/dev/null)" || rc=$?

if [ "$rc" -eq 10 ]; then
    case "$out" in
        *decision=off-*)
            echo "engine-gate: ${out#*reason=} ($engine) — not starting"
            exit 1
            ;;
    esac
fi
if [ "$rc" -ne 0 ]; then
    echo "engine-gate: could not decide (rc=$rc) — starting (fail-open)"
fi
exit 0
