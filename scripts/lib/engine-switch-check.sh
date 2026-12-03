#!/bin/bash
# One-shot callers (deploy, restart, measurement scripts) ask the authority
# through its command line: patch_browser/engine_switch.py exits 10 when the
# engine should not run. This forks Python, so it is for scripts that run once,
# never for a loop. Loops read the authority's published answer
# (mpe_engine_off, audio-engine.sh).
#
# Fail-open like the unit gate: only a positive off answer is "off".
_MPE_ENGINE_SWITCH_PY="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." 2>/dev/null && pwd)/patch_browser/engine_switch.py"

# mpe_engine_switched_off <engine>   true (0) only when the authority says the
# engine should not run, for either reason; mpe_engine_decision says which.
mpe_engine_switched_off() {
    local rc=0
    [ -f "$_MPE_ENGINE_SWITCH_PY" ] || return 1
    python3 -I "$_MPE_ENGINE_SWITCH_PY" check "${1:?engine required}" >/dev/null 2>&1 || rc=$?
    [ "$rc" -eq 10 ]
}

# mpe_engine_publish   ask the authority to publish its answer now. For anything
# that writes the owner's switch file by another route (a restore): the shell
# loops read the published answer, so a file changed behind the authority's back
# leaves them on the old one until an engine unit next starts.
mpe_engine_publish() {
    [ -f "$_MPE_ENGINE_SWITCH_PY" ] || return 0
    python3 -I "$_MPE_ENGINE_SWITCH_PY" publish || echo "WARNING: the engine switch's published answer could not be refreshed" >&2
}

# mpe_engine_ensure_published   when the published answer is absent (after a
# boot where no engine gate has run yet), ask the authority to publish it, once
# per process: a loop that finds it missing every cycle must not fork every
# cycle. Needs audio-engine.sh (mpe_engine_published_path).
mpe_engine_ensure_published() {
    local f
    [ -n "${_MPE_ENGINE_PUBLISH_TRIED:-}" ] && return 0
    mpe_engine_published_path f
    [ -f "$f" ] && return 0
    _MPE_ENGINE_PUBLISH_TRIED=1
    mpe_engine_publish
}

# mpe_engine_decision <engine>   the authority's decision word (run, off-owner,
# off-unprovisioned), empty when it cannot be asked. For messages and records:
# which way an engine is off is the authority's answer, never inferred here.
mpe_engine_decision() {
    local out
    [ -f "$_MPE_ENGINE_SWITCH_PY" ] || return 0
    out="$(python3 -I "$_MPE_ENGINE_SWITCH_PY" check "${1:?engine required}" 2>/dev/null)" || true
    out="${out#*decision=}"
    printf '%s\n' "${out%% *}"
}

# mpe_engine_unprovisioned <engine>   true (0) only when the authority says the
# unit lacks what the engine needs. Not the owner's switch.
mpe_engine_unprovisioned() {
    local rc=0
    [ -f "$_MPE_ENGINE_SWITCH_PY" ] || return 1
    python3 -I "$_MPE_ENGINE_SWITCH_PY" provisioned "${1:?engine required}" >/dev/null 2>&1 || rc=$?
    [ "$rc" -eq 10 ]
}

# mpe_engine_all_units   every unit an engine owns, one per line, start order.
mpe_engine_all_units() {
    [ -f "$_MPE_ENGINE_SWITCH_PY" ] || return 1
    python3 -I "$_MPE_ENGINE_SWITCH_PY" all-units
}

# mpe_engine_watchdog_unit   the always-on watchdog's unit (not an engine's).
mpe_engine_watchdog_unit() {
    [ -f "$_MPE_ENGINE_SWITCH_PY" ] || return 1
    python3 -I "$_MPE_ENGINE_SWITCH_PY" watchdog-unit
}

# mpe_engine_primary_unit <engine>   the engine's own unit (first in start order).
mpe_engine_primary_unit() {
    [ -f "$_MPE_ENGINE_SWITCH_PY" ] || return 1
    python3 -I "$_MPE_ENGINE_SWITCH_PY" units "${1:?engine required}" | head -n 1
}

# mpe_engine_enable_units <config dir>   the engine units that can be enabled at
# boot, one per line: those whose unit file has an [Install] section. The
# udev-started session has none, so it is never listed. Both installers ask this,
# so neither carries a list of engine units of its own.
mpe_engine_enable_units() {
    local conf="${1:?config dir required}" unit
    while IFS= read -r unit; do
        grep -q '^\[Install\]' "$conf/$unit.service" 2>/dev/null && printf '%s\n' "$unit"
    done < <(mpe_engine_all_units)
    return 0
}

# mpe_engine_gate_present <repo>   warn when the gate every engine unit's
# ExecCondition names is missing or not executable: systemd then skips the unit
# with nothing failed. install-units.sh checks every Exec path; the other
# installer asks this, so both report the same fact.
mpe_engine_gate_present() {
    local repo="${1:?repo required}"
    [ -x "$repo/scripts/engine-gate.sh" ] && return 0
    echo "WARNING: $repo/scripts/engine-gate.sh is missing or not executable: every engine unit will be skipped with nothing failed" >&2
    return 1
}
