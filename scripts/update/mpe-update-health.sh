#!/usr/bin/env bash
# The trial boot's health check (mpe-update-health.service). docs/IMAGE-LAYOUT.md,
# "Trial boot, commit and rollback", is the contract.
#
# mpe_trial.py decide says what this boot is. On a trial of the pending build
# ("check"), the slot identity is checked once, then every check below is sampled
# every MPE_UPDATE_HEALTH_INTERVAL_S (2 s) until all of them pass in one round
# (commit) or MPE_UPDATE_HEALTH_DEADLINE_S (180 s) runs out (rollback, naming the
# check that was still failing). A slot that is not the one pending.json names
# cannot become it by waiting, so identity fails at once.
#
# Checks, in order (the cheap ones first; a round stops at its first failure):
#   test_hook  MPE_UPDATE_TEST_FAIL=1, or the file STATE/mpe/update/test-fail
#              (removed when used), fails the check on purpose (hardware rehearsal)
#   surge      the restart bench's gate (mpe_surge_on_jack_graph) and Surge's OSC
#              port bound (read from /proc/net/udp*, no fork)
#   audio      mpe_meter_assert_live, wired=1, surge_playback=1, and `updated`
#              advancing between samples. No test note is played.
#   browser    the touch browser wrote /run/mpe/browser-ready (once, after its first
#              frame and the last-patch restore) and has NRestarts=0
#   state      /state is the real partition (state-status) and writable
#   units      scripts/lib/units-health.sh, judged against boot time (image mode)
#
# CPU: a round of the first five checks forks pgrep, systemctl and rm once each,
# plus subshells (no python). The units check (about two systemctl calls per unit) runs only
# once the others pass. It is a one-shot at most 180 s long, once per update, never
# a periodic loop.
#
# Test hooks: MPE_UPDATE_TRIAL_PY, MPE_UPDATE_DIR, MPE_RUN_DIR, MPE_PROC_NET_UDP,
# MPE_MODULE_REPO, MPE_UPDATE_HEALTH_DEADLINE_S, MPE_UPDATE_HEALTH_INTERVAL_S.
# Sourcing this file defines the checks without running main.
set -uo pipefail

_UH_HERE="$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")" && pwd)"
REPO="${MPE_MODULE_REPO:-$(cd "$_UH_HERE/../.." && pwd)}"
TRIAL_PY="${MPE_UPDATE_TRIAL_PY:-$_UH_HERE/mpe_trial.py}"
UPDATE_DIR="${MPE_UPDATE_DIR:-/state/mpe/update}"
RUN_DIR="${MPE_RUN_DIR:-/run/mpe}"
DEADLINE_S="${MPE_UPDATE_HEALTH_DEADLINE_S:-180}"
INTERVAL_S="${MPE_UPDATE_HEALTH_INTERVAL_S:-2}"
# Surge's OSC input port: start-surge-cli.sh --osc-in-port, patch_browser/surge_monitor.py OSC_PORT.
OSC_PORT="${MPE_SURGE_OSC_PORT:-53280}"
BROWSER_UNIT=touch-patch-browser
CHECKS=(test_hook surge audio browser state units)
CHECK_MSG="" FAILED_CHECK="" FAILED_MSG=""

# shellcheck source=../lib/audio-engine.sh
source "$REPO/scripts/lib/audio-engine.sh"
# shellcheck source=../lib/units-health.sh
source "$REPO/scripts/lib/units-health.sh"

trial() { python3 -I "$TRIAL_PY" "$@"; }

check_test_hook() {
    if [ "${MPE_UPDATE_TEST_FAIL:-0}" = 1 ]; then
        CHECK_MSG="test hook (MPE_UPDATE_TEST_FAIL=1)"; return 1
    fi
    if [ -e "$UPDATE_DIR/test-fail" ]; then
        rm -f "$UPDATE_DIR/test-fail"
        CHECK_MSG="test hook ($UPDATE_DIR/test-fail)"; return 1
    fi
}

check_state() {
    local status="" f="$UPDATE_DIR/.health-write-test"
    [ -r "$RUN_DIR/state-status" ] && read -r status <"$RUN_DIR/state-status"
    case "$status" in
        mounted | mounted-unchecked) ;;
        *) CHECK_MSG="/state is not mounted (${status:-no status})"; return 1 ;;
    esac
    if { printf 'ok\n' >"$f"; } 2>/dev/null && rm -f "$f"; then
        return 0
    fi
    CHECK_MSG="/state is not writable"; return 1
}

# osc_port_live PORT — something has PORT bound (UDP, v4 or v6).
osc_port_live() {
    local want f _sl local_addr _rest
    printf -v want '%04X' "$1"
    for f in ${MPE_PROC_NET_UDP:-/proc/net/udp /proc/net/udp6}; do
        [ -r "$f" ] || continue
        while read -r _sl local_addr _rest; do
            [ "${local_addr##*:}" = "$want" ] && return 0
        done <"$f"
    done
    return 1
}

check_surge() {
    if ! mpe_surge_on_jack_graph >/dev/null 2>&1; then
        CHECK_MSG="Surge did not reach the audio graph"; return 1
    fi
    if ! osc_port_live "$OSC_PORT"; then
        CHECK_MSG="Surge is not answering on OSC port $OSC_PORT"; return 1
    fi
}

AUDIO_FIRST_UPDATED=""
check_audio() {
    local f updated
    f="$(mpe_meter_state_file)"
    if ! mpe_meter_assert_live "$f" 2>/dev/null; then
        CHECK_MSG="the output meter is not running"; return 1
    fi
    if [ "$(mpe_state_get "$f" wired)" != 1 ]; then
        CHECK_MSG="Surge is not connected to the output meter"; return 1
    fi
    if [ "$(mpe_state_get "$f" surge_playback)" != 1 ]; then
        CHECK_MSG="Surge is not connected to the audio output"; return 1
    fi
    updated="$(mpe_state_get "$f" updated)"
    [ -n "$AUDIO_FIRST_UPDATED" ] || AUDIO_FIRST_UPDATED="$updated"
    if [ "$updated" -le "$AUDIO_FIRST_UPDATED" ]; then
        CHECK_MSG="the output meter is not advancing"; return 1
    fi
}

check_browser() {
    local n
    if [ ! -e "$RUN_DIR/browser-ready" ]; then
        CHECK_MSG="the patch browser did not finish starting"; return 1
    fi
    n="$(systemctl show "$BROWSER_UNIT" -p NRestarts --value 2>/dev/null)"
    if [ "$n" != 0 ]; then
        CHECK_MSG="the patch browser restarted (NRestarts=${n:-unknown})"; return 1
    fi
}

check_units() {
    local table bad
    table="$(mpe_units_health_table "$REPO" "$(mpe_boot_epoch)" "$(mpe_units_health_units "$REPO")" 2>&1)" \
        && return 0
    bad="$(printf '%s\n' "$table" | awk '/\(not active\)|STALE/ {printf "%s%s", sep, $1; sep=", "}')"
    CHECK_MSG="services not running: ${bad:-see the journal}"
    return 1
}

# One round: every check in order, stopping at the first failure.
health_round() {
    local c
    for c in "${CHECKS[@]}"; do
        CHECK_MSG=""
        if ! "check_$c"; then
            FAILED_CHECK="$c"
            FAILED_MSG="${CHECK_MSG:-$c failed}"
            return 1
        fi
    done
}

# Sample until a round passes (0) or the deadline passes (1, FAILED_* set).
health_loop() {
    local start=$SECONDS
    FAILED_CHECK="" FAILED_MSG=""
    while :; do
        health_round && return 0
        [ "$FAILED_CHECK" = test_hook ] && return 1
        [ $((SECONDS - start + INTERVAL_S)) -gt "$DEADLINE_S" ] && return 1
        sleep "$INTERVAL_S"
    done
}

main() {
    local action problems
    action="$(trial decide)" || { echo "mpe-update-health: cannot read the update state" >&2; exit 1; }
    case "$action" in
        check)
            if ! problems="$(trial identity)"; then
                echo "mpe-update-health: wrong slot or build: $problems" >&2
                trial rollback --check identity --reason "${problems//$'\n'/; }"
                exit $?
            fi
            if health_loop; then
                echo "mpe-update-health: every check passed; committing"
                trial commit
            else
                echo "mpe-update-health: $FAILED_CHECK: $FAILED_MSG; rolling back" >&2
                trial rollback --check "$FAILED_CHECK" --reason "$FAILED_MSG"
            fi
            exit $?
            ;;
        commit) trial commit; exit $? ;;
        rollback) trial rollback; exit $? ;;
        *) echo "mpe-update-health: nothing to check ($action)"; exit 0 ;;
    esac
}

if [ "${BASH_SOURCE[0]}" = "$0" ]; then
    main "$@"
fi
