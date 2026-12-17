#!/usr/bin/env bash
# What is ACTUALLY running on this appliance?
#
# Written 2026-08-26 after a full day lost to a rollback that was believed
# deployed and was not. Two distinct failures happened that day and this
# reports both:
#   1. HEAD was not the commit we thought (a "revert" landed on a descendant
#      of the very commit it was meant to remove).
#   2. Services kept running pre-checkout code, because `git checkout` does
#      not reload a running Python process.
#
# On an installed image (no .git, but /usr/lib/mpe/release.json, or
# $MPE_RELEASE_JSON) it reports the release's version and build instead, and a
# unit is judged against boot time, since an image changes only across a reboot.
# The unit check itself is scripts/lib/units-health.sh.
#
# Exit 0 = everything consistent. Exit 1 = something is stale or dirty.
set -uo pipefail

# The checkout this script runs from, unless MPE_MODULE_REPO says otherwise: no
# assumption about the user or where the code lives (/opt/mpe in an image).
REPO="${MPE_MODULE_REPO:-$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")/.." && pwd)}"
rc=0
_DV_LIB="$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")" && pwd)/lib"
# shellcheck source=lib/units-health.sh
source "$_DV_LIB/units-health.sh"

cd "$REPO" 2>/dev/null || { echo "deployed-version: FAIL — no repo at $REPO" >&2; exit 1; }

# The engine units are the authority's list (patch_browser/engine_switch.py).
UNITS="$(mpe_units_health_units "$REPO")"

# Image mode: no git checkout, but an installed release that says what it is.
# The image changes only across a reboot, so boot time is the reference a
# service must not predate.
release_json="$(mpe_release_json)"
if [ ! -e .git ] && [ -f "$release_json" ]; then
    version="$(mpe_release_field "$release_json" version)"
    build="$(mpe_release_field "$release_json" build)"
    boot_epoch="$(mpe_boot_epoch)"
    echo "repo:    $REPO"
    echo "version: ${version:-unknown}"
    echo "build:   ${build:-unknown}"
    echo "release: $release_json"
    echo "booted:  $(date -d "@$boot_epoch" '+%Y-%m-%d %H:%M:%S' 2>/dev/null || echo unknown)"
    echo
    mpe_units_health_table "$REPO" "$boot_epoch" "$UNITS" || rc=1
    echo
    if [ "$rc" = "0" ]; then
        echo "OK — every unit is running release ${version:-unknown}."
    else
        echo "MISMATCH — the running code is not release ${version:-unknown} everywhere (see above)." >&2
    fi
    exit $rc
fi

head_sha=$(git rev-parse --short HEAD 2>/dev/null)
head_sub=$(git log -1 --pretty=%s 2>/dev/null)
head_date=$(git log -1 --date=format:'%Y-%m-%d %H:%M' --pretty=%ad 2>/dev/null)
branch=$(git rev-parse --abbrev-ref HEAD 2>/dev/null)
dirty=$(git status --porcelain 2>/dev/null | wc -l | tr -d ' ')

echo "repo:   $REPO"
echo "commit: $head_sha  ($head_date)  $head_sub"
echo "branch: $branch"
if [ "$dirty" != "0" ]; then
    echo "tree:   DIRTY — $dirty uncommitted path(s); the running code is NOT this commit"
    rc=1
else
    echo "tree:   clean"
fi

# When did the working tree last change? A service started before this is stale.
# When HEAD last moved. Not the mtime of .git/HEAD: a fast-forward `git pull`
# on the same branch rewrites the branch ref, never .git/HEAD, so every unit
# started since the last branch switch read "current" after a pull (found
# 2026-12-14: eight units on day-old code, reported OK). The reflog records
# every move of HEAD, pulls included; the file mtime stays as a fallback.
checkout_epoch=$(git reflog show -1 --date=unix --format=%gd HEAD 2>/dev/null | sed -n 's/^HEAD@{\([0-9]*\)}$/\1/p')
head_mtime=$(stat -c %Y "$(git rev-parse --git-path HEAD 2>/dev/null || echo .git/HEAD)" 2>/dev/null || echo 0)
if [ -z "$checkout_epoch" ] || [ "$head_mtime" -gt "$checkout_epoch" ]; then
    checkout_epoch=$head_mtime
fi
echo "checked out: $(date -d "@$checkout_epoch" '+%Y-%m-%d %H:%M:%S' 2>/dev/null || echo unknown)"
echo

mpe_units_health_table "$REPO" "$checkout_epoch" "$UNITS" || rc=1

echo
if [ "$rc" = "0" ]; then
    echo "OK — every unit is running code from $head_sha."
else
    echo "MISMATCH — the running code is not $head_sha everywhere (see above)." >&2
fi
exit $rc
