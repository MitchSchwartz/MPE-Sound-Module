#!/bin/bash
# One-shot callers (deploy, restart, measurement scripts) ask the authority
# through its command line: patch_browser/engine_switch.py exits 10 when the
# engine should not run. This forks Python, so it is for scripts that run once,
# never for a loop. Loops read the authority's published answer
# (mpe_engine_off, audio-engine.sh).
#
# Fail-open like the unit gate: only a positive off answer is "off".
_MPE_ENGINE_SWITCH_PY="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." 2>/dev/null && pwd)/patch_browser/engine_switch.py"

# mpe_engine_switched_off <engine>   true (0) only when the authority says off.
mpe_engine_switched_off() {
    local rc=0
    [ -f "$_MPE_ENGINE_SWITCH_PY" ] || return 1
    python3 -I "$_MPE_ENGINE_SWITCH_PY" check "${1:?engine required}" >/dev/null 2>&1 || rc=$?
    [ "$rc" -eq 10 ]
}

# mpe_engine_unprovisioned <engine>   true (0) only when the authority says the
# unit lacks what the engine needs. Not the owner's switch.
mpe_engine_unprovisioned() {
    local rc=0
    [ -f "$_MPE_ENGINE_SWITCH_PY" ] || return 1
    python3 -I "$_MPE_ENGINE_SWITCH_PY" provisioned "${1:?engine required}" >/dev/null 2>&1 || rc=$?
    [ "$rc" -eq 10 ]
}
