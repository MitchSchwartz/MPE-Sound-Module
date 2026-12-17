#!/bin/bash
# Are the appliance's units running the code that is installed?
#
# Factored out of scripts/deployed-version.sh so the same check can serve a git
# checkout (reference time: when HEAD last moved) and an installed image
# (reference time: boot, since an image changes only across a reboot). The
# unit list is the engine authority's (patch_browser/engine_switch.py), and its
# off-units are exempt: an engine the owner switched off is not a mismatch.

# mpe_repo_long_running_units REPO — every long-running unit this repo ships
# (config/*.service, Type simple or forking, or no Type), one per line, without
# the boot/shutdown animations. One-shot setup units (usb-audio-gadget, the
# governors, IRQ affinity) are not code that keeps running, so they are left out:
# restarting usb-audio-gadget would also drop the host's USB audio.
mpe_repo_long_running_units() {
    local repo="$1" f name type
    for f in "$repo"/config/*.service; do
        [ -f "$f" ] || continue
        name=$(basename "$f" .service)
        case "$name" in
            *animation|mpe-shutdown-splash) continue ;;
        esac
        type=$(sed -n 's/^Type=//p' "$f" | tail -1)
        case "${type:-simple}" in
            simple|forking|exec|notify) printf '%s\n' "$name" ;;
        esac
    done
}

# mpe_units_health_units REPO — the units to check: MPE_UNITS when set, else
# jackd, Surge, every engine unit in start order, the touch UI and the peak meter, plus
# every other long-running repo unit that is running now. Until 2026-12-14 the
# list stopped at the first group, so a deploy that left the pressure remapper,
# poly governor, clock input, FX host and watchdogs on old code read "OK".
mpe_units_health_units() {
    local repo="$1" listed extra u
    if [ -n "${MPE_UNITS:-}" ]; then
        printf '%s' "$MPE_UNITS"
        return 0
    fi
    # shellcheck source=engine-switch-check.sh
    source "$repo/scripts/lib/engine-switch-check.sh"
    # surge-xt-cli is required, not "checked when running": on 2026-12-14 a failed
    # Surge dropped out of the running-units sweep and the check said OK.
    listed="mpe-jackd surge-xt-cli $(mpe_engine_all_units | tr '\n' ' ')touch-patch-browser mpe-peak-meter"
    extra=""
    while IFS= read -r u; do
        case " $listed " in *" $u "*) continue ;; esac
        systemctl is-active --quiet "$u" 2>/dev/null && extra="$extra $u"
    done < <(mpe_repo_long_running_units "$repo")
    printf '%s' "$listed$extra"
}

# mpe_units_health_table REPO REF_EPOCH UNITS — print one line per unit and
# return 1 when any unit that should run is not active, or started before
# REF_EPOCH (it is running code older than what is installed). REF_EPOCH 0
# means unknown: an active unit then reads `unknown`, not a mismatch.
mpe_units_health_table() {
    local repo="$1" ref_epoch="$2" units="$3" rc=0
    local u state ts started_epoch verdict off_unit off_why
    # Units of engines the authority says should not run (patch_browser/engine_switch.py),
    # with its reason for each: not running is correct for them, so they are not a
    # mismatch. The reason is the authority's text, shown as it comes.
    declare -A off_reason=()
    if [ -f "$repo/patch_browser/engine_switch.py" ]; then
        while IFS=$'\t' read -r off_unit off_why; do
            [ -n "$off_unit" ] && off_reason[$off_unit]="$off_why"
        done < <(python3 -I "$repo/patch_browser/engine_switch.py" off-units 2>/dev/null)
    fi

    printf '%-24s %-9s %-21s %s\n' UNIT STATE STARTED CODE
    for u in $units; do
        state=$(systemctl is-active "$u" 2>/dev/null || true)
        ts=$(systemctl show "$u" -p ActiveEnterTimestamp --value 2>/dev/null)
        started_epoch=$(date -d "$ts" +%s 2>/dev/null || echo 0)
        if [ "$state" != "active" ] && [ -n "${off_reason[$u]:-}" ]; then
            verdict="(${off_reason[$u]})"
        elif [ "$state" != "active" ]; then
            verdict="(not active)"; rc=1
        elif [ "$started_epoch" = "0" ] || [ "$ref_epoch" = "0" ]; then
            verdict="unknown"
        elif [ "$started_epoch" -lt "$ref_epoch" ]; then
            verdict="STALE — predates checkout, restart it"; rc=1
        else
            verdict="current"
        fi
        printf '%-24s %-9s %-21s %s\n' "$u" "${state:-?}" "${ts:-?}" "$verdict"
    done
    return $rc
}

# mpe_release_json — where an installed image records what it is. Overridable
# for tests; an appliance never sets it.
mpe_release_json() {
    printf '%s' "${MPE_RELEASE_JSON:-/usr/lib/mpe/release.json}"
}

# mpe_release_field FILE KEY — one top-level string/number field, empty if absent.
mpe_release_field() {
    python3 -I -c '
import json, sys
try:
    v = json.load(open(sys.argv[1], encoding="utf-8")).get(sys.argv[2], "")
except (OSError, ValueError, AttributeError):
    v = ""
print(v if isinstance(v, (str, int, float)) else "")
' "$1" "$2" 2>/dev/null
}

# mpe_boot_epoch — when this boot started (seconds since the epoch), 0 if unknown.
mpe_boot_epoch() {
    local bt
    bt="$(awk '/^btime /{print $2; exit}' "${MPE_PROC_STAT:-/proc/stat}" 2>/dev/null)"
    case "$bt" in
        '' | *[!0-9]*) echo 0 ;;
        *) echo "$bt" ;;
    esac
}
