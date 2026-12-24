#!/bin/bash
# Prepare DSI kmsdrm for touch-patch-browser (systemd ExecStartPre).
# Clears stale pygame DRM holders and waits for the card if there were any.
#
# A running boot splash is left alone: it keeps animating while the browser loads,
# and the browser asks it for the panel when it is ready to draw
# (dsi_splash.acquire_browser_display, which stops the unit if it doesn't answer).
#
# Idempotent; no-op on laptop / windowed dev (MPE_TOUCH_WINDOWED=1 or DISPLAY set).

set -euo pipefail

# Windowed/dev check before paths.sh (local config/mpe.env may be incomplete on laptops).
if [ "${MPE_TOUCH_WINDOWED:-}" = "1" ] || [ -n "${DISPLAY:-}" ]; then
    echo "prepare-dsi-display: windowed/dev mode — skipping DRM prep" >&2
    exit 0
fi

SCRIPT_DIR="$(cd "$(dirname "$(readlink -f "$0" 2>/dev/null || echo "$0")")" && pwd)"
# shellcheck source=lib/paths.sh
source "$SCRIPT_DIR/lib/paths.sh"

BOOT_UNIT="touch-boot-animation.service"
DRM_WAIT_S="${MPE_DRM_RELEASE_WAIT_S:-1.5}"
TERM_WAIT_S=2
SELF_PID=$$
KILLED_ANY=0

_log() {
    echo "prepare-dsi-display: $*" >&2
}

_should_run() {
    if [ ! -f /proc/device-tree/model ] || ! grep -qi raspberry /proc/device-tree/model 2>/dev/null; then
        _log "not a Raspberry Pi — skipping DRM prep"
        return 1
    fi
    return 0
}

# The running splash unit's own process, or nothing.
_boot_splash_pid() {
    local pid
    systemctl is-active --quiet "$BOOT_UNIT" 2>/dev/null || return 0
    pid="$(systemctl show -p MainPID --value "$BOOT_UNIT" 2>/dev/null || true)"
    [ "${pid:-0}" -gt 0 ] 2>/dev/null && echo "$pid"
    return 0
}

_cmdline_matches_script() {
    local pid="$1"
    local script="$2"
    local cmdline=""
    [ -d "/proc/$pid" ] || return 1
    cmdline="$(tr '\0' ' ' <"/proc/$pid/cmdline" 2>/dev/null || true)"
    case "$cmdline" in
        *"$script"*) return 0 ;;
        *) return 1 ;;
    esac
}

_stale_pids() {
    local script="$1" keep="$2" pid
    while read -r pid; do
        [ -z "$pid" ] && continue
        [ "$pid" = "$SELF_PID" ] && continue
        [ "$pid" = "$keep" ] && continue
        _cmdline_matches_script "$pid" "$script" || continue
        echo "$pid"
    done < <(pgrep -f "$script" 2>/dev/null || true)
}

# TERM, up to TERM_WAIT_S to close the display, then KILL. *keep* is left alone.
_kill_stale_script() {
    local script="$1" keep="${2:-}" pid deadline
    [ -n "$(_stale_pids "$script" "$keep")" ] || return 0
    KILLED_ANY=1
    for pid in $(_stale_pids "$script" "$keep"); do
        _log "sending SIGTERM to stale $script pid=$pid"
        kill -TERM "$pid" 2>/dev/null || true
    done
    deadline=$((SECONDS + TERM_WAIT_S))
    while [ "$SECONDS" -lt "$deadline" ]; do
        [ -n "$(_stale_pids "$script" "$keep")" ] || return 0
        sleep 0.1
    done
    for pid in $(_stale_pids "$script" "$keep"); do
        _log "sending SIGKILL to stale $script pid=$pid"
        kill -KILL "$pid" 2>/dev/null || true
    done
}

_wait_for_drm_release() {
    _log "waiting ${DRM_WAIT_S}s for DRM release"
    sleep "$DRM_WAIT_S"
}

main() {
    local splash
    if ! _should_run; then
        exit 0
    fi
    splash="$(_boot_splash_pid)"
    _kill_stale_script "touch_patch_browser.py"
    _kill_stale_script "touch_boot_splash.py" "$splash"
    if [ "$KILLED_ANY" -eq 1 ]; then
        _wait_for_drm_release
    fi
    if [ -n "$splash" ]; then
        _log "ready (boot splash pid=$splash keeps the panel until the browser asks)"
    else
        _log "ready"
    fi
}

main "$@"
