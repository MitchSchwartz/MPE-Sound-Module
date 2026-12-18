#!/usr/bin/env bash
# Dev mode on the image: run the app from a git checkout on /state instead of the
# image's own tree, so a code change can be tested without a 40-minute image build.
#
#   sudo scripts/dev-mode.sh on [--branch X]   clone or update the checkout, set the flag
#   sudo scripts/dev-mode.sh off               remove the flag (the checkout stays)
#        scripts/dev-mode.sh status            flag, checkout branch and commit, bind
#   sudo scripts/dev-mode.sh deploy [--branch X]  fast-forward the checkout to X (default: the
#                                          branch it is on), restart the MPE services, print
#                                          "deployed <branch> <sha>". Exit 2 dev mode off,
#                                          64 bad branch name, 3 local changes or no fast-forward,
#                                          4 CI gate refused (MPE_DEPLOY_SKIP_CI_GATE=1 skips it).
#                                          Run as /opt/mpe/MPE-Module/scripts/dev-mode.sh; works
#                                          with dev mode on (the checkout's copy) or off (the image's).
#
# With the flag set, mpe-dev-mode.service binds the checkout over the app tree at
# boot, before any MPE service starts. `on` and `off` take effect at the next boot.
# While it is on the unit does not check for or install updates.
#
# Paths come from the environment so tests can use a temp root:
#   MPE_DEV_FLAG      /state/mpe/dev-mode
#   MPE_DEV_CHECKOUT  /state/dev/MPE-Module
#   MPE_DEV_TARGET    /opt/mpe/MPE-Module
#   MPE_DEV_MOUNTS    /proc/self/mounts
#   MPE_DEV_REPO_URL  the public repository
#   MPE_DEV_SERVICES_LIB  the file that defines mpe_restart_core_services
#   MPE_DEV_IMAGE_TREE    the image's own app tree, under the bind
#                         (/run/mpe-overlay/lower/opt/mpe/MPE-Module)

set -euo pipefail

FLAG="${MPE_DEV_FLAG:-/state/mpe/dev-mode}"
CHECKOUT="${MPE_DEV_CHECKOUT:-/state/dev/MPE-Module}"
TARGET="${MPE_DEV_TARGET:-/opt/mpe/MPE-Module}"
MOUNTS="${MPE_DEV_MOUNTS:-/proc/self/mounts}"
REPO_URL="${MPE_DEV_REPO_URL:-https://github.com/MitchSchwartz/MPE-Sound-Module.git}"
IMAGE_TREE="${MPE_DEV_IMAGE_TREE:-/run/mpe-overlay/lower/opt/mpe/MPE-Module}"

# shellcheck source=lib/dev-native.sh
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib/dev-native.sh"

die() { echo "dev-mode: $*" >&2; exit 1; }

# git against a checkout that another user owns (root runs status; the appliance
# user owns the files): no "dubious ownership" refusal for read-only questions.
rgit() { git -c safe.directory='*' -C "$CHECKOUT" "$@"; }

is_checkout() { [ -d "$CHECKOUT/.git" ]; }

bind_active() {
    [ -r "$MOUNTS" ] && awk -v t="$TARGET" '$2 == t { found = 1 } END { exit !found }' "$MOUNTS"
}

# The appliance user owns the checkout, so `mpe deploy` (an ssh login as that user)
# can pull into it. Only when running as root.
owner() {
    local u="${MPE_PI_USER:-${SUDO_USER:-}}"
    if [ -z "$u" ] && [ -f /etc/mpe/mpe.env ]; then
        u="$(grep -E '^MPE_PI_USER=' /etc/mpe/mpe.env | tail -1 | cut -d= -f2- | tr -d "\"'" || true)"
    fi
    printf '%s' "$u"
}

cmd_on() {
    local branch=dev
    while [ $# -gt 0 ]; do
        case "$1" in
            --branch) [ $# -ge 2 ] || die "--branch needs a name"; branch="$2"; shift 2 ;;
            *) die "unknown option: $1" ;;
        esac
    done
    mkdir -p "$(dirname "$CHECKOUT")" "$(dirname "$FLAG")"
    if is_checkout; then
        echo "Updating $CHECKOUT to $branch ..."
        rgit fetch origin "$branch"
        rgit checkout "$branch" 2>/dev/null || rgit checkout -b "$branch" "origin/$branch"
        rgit merge --ff-only "origin/$branch"
    else
        [ ! -e "$CHECKOUT" ] || [ -z "$(ls -A "$CHECKOUT")" ] || die "$CHECKOUT exists and is not a git checkout"
        echo "Cloning $branch into $CHECKOUT ..."
        git clone --branch "$branch" "$REPO_URL" "$CHECKOUT"
    fi
    mpe_dev_seed_native "$IMAGE_TREE" "$CHECKOUT"
    if [ "$(id -u)" = 0 ]; then
        local u; u="$(owner)"
        if [ -n "$u" ]; then
            chown -R "$u:" "$CHECKOUT"
        else
            echo "dev-mode: no appliance user known (set MPE_PI_USER); the checkout stays root-owned, so a deploy cannot pull into it" >&2
        fi
    fi
    : > "$FLAG"
    echo "Dev mode is on: $(rgit rev-parse --abbrev-ref HEAD) at $(rgit rev-parse --short HEAD)."
    echo "Reboot to apply it. Then deploy with: mpe deploy"
}

cmd_off() {
    rm -f "$FLAG"
    echo "Dev mode is off. Reboot to run from the image again. The checkout in $CHECKOUT is kept."
}

cmd_status() {
    if [ -e "$FLAG" ]; then echo "flag: on"; else echo "flag: off"; fi
    if is_checkout; then
        echo "checkout: $(rgit rev-parse --abbrev-ref HEAD) $(rgit rev-parse --short HEAD)"
    else
        echo "checkout: none"
    fi
    if bind_active; then echo "bind: active"; else echo "bind: not active"; fi
    if [ -e "$FLAG" ] && ! bind_active; then
        echo "The flag is set but the app still runs from the image: reboot to apply it."
    elif [ ! -e "$FLAG" ] && bind_active; then
        echo "The flag is off but the bind is still active: reboot to return to the image."
    fi
}

cmd_deploy() {
    local branch="" given=0
    while [ $# -gt 0 ]; do
        case "$1" in
            --branch) [ $# -ge 2 ] || { echo "dev-mode: --branch needs a name" >&2; return 64; }
                      branch="$2"; given=1; shift 2 ;;
            *) echo "dev-mode: unknown option: $1" >&2; return 64 ;;
        esac
    done
    if [ "$given" = 1 ] && ! printf '%s' "$branch" | grep -qE '^[A-Za-z0-9._/-]{1,100}$'; then
        echo "dev-mode: bad branch name" >&2; return 64
    fi
    case "$branch" in -*) echo "dev-mode: bad branch name" >&2; return 64 ;; esac
    if [ ! -e "$FLAG" ] || ! is_checkout; then
        echo "Dev mode is off: run scripts/dev-mode.sh on" >&2; return 2
    fi
    if ! bind_active; then
        echo "Dev mode is on but not applied yet: reboot the unit, then deploy again." >&2; return 2
    fi
    [ -n "$branch" ] || branch="$(rgit rev-parse --abbrev-ref HEAD)"
    if [ -n "$(rgit status --porcelain)" ]; then
        echo "The dev checkout has local changes; not touching it." >&2; return 3
    fi
    rgit fetch origin "$branch" || { echo "Could not fetch $branch." >&2; return 3; }
    # CI gate, taken from the commit being deployed (the checkout's own copy may be
    # older). Red, unjudged or unreachable refuses with the checkout untouched.
    local sha gate rc=0
    sha="$(rgit rev-parse "origin/$branch")"
    if [ "${MPE_DEPLOY_SKIP_CI_GATE:-0}" = 1 ]; then
        echo "dev-mode: !! CI gate SKIPPED for $sha (MPE_DEPLOY_SKIP_CI_GATE=1)"
    else
        gate="$(mktemp)"
        if rgit show "origin/$branch:scripts/ci_gate.py" > "$gate" 2>/dev/null; then
            (cd "$CHECKOUT" && python3 "$gate" --sha "$sha") || rc=$?
        else
            echo "dev-mode: scripts/ci_gate.py is missing from $branch, so $sha cannot be gated." >&2
            rc=1
        fi
        rm -f "$gate"
        if [ "$rc" != 0 ]; then
            echo "dev-mode: CI gate refused $sha. Nothing changed. Set MPE_DEPLOY_SKIP_CI_GATE=1 to skip it." >&2
            return 4
        fi
    fi
    if ! { rgit checkout "$branch" 2>/dev/null || rgit checkout -b "$branch" "origin/$branch"; }; then
        echo "Could not switch to $branch." >&2; return 3
    fi
    rgit merge --ff-only "origin/$branch" >/dev/null || { echo "$branch cannot be fast-forwarded." >&2; return 3; }
    mpe_dev_seed_native "$IMAGE_TREE" "$CHECKOUT" "$(owner)"
    local lib="${MPE_DEV_SERVICES_LIB:-$TARGET/scripts/lib/mpe-services.sh}"
    ( export MPE_MODULE_REPO="$TARGET"; source "$lib"; mpe_restart_core_services ) \
        || echo "dev-mode: some services did not restart cleanly" >&2
    echo "deployed $(rgit rev-parse --abbrev-ref HEAD) $(rgit rev-parse --short HEAD)"
}

# One line, so the whole dispatch is read before a deploy pull rewrites this file
# (it can be the checkout's own copy).
main() {
    case "${1:-}" in
        on)     shift; cmd_on "$@" ;;
        off)    cmd_off ;;
        status) cmd_status ;;
        deploy) shift; cmd_deploy "$@" ;;
        *) echo "usage: dev-mode.sh on [--branch X] | off | status | deploy [--branch X]" >&2; return 2 ;;
    esac
}
main "$@"; exit $?
