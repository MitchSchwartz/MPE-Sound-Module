#!/bin/bash
# shellcheck shell=bash
# Offline image build mode: MPE_OFFLINE_BUILD=1.
#
# The image root is built without ever booting it (scripts/image/build-image.sh,
# run in a chroot on a build host). Nothing is running in that root: no systemd,
# no udev, no network manager, no audio. The install scripts it runs (the on-device
# half of build-appliance.sh, first-boot.sh, the seal) must then only write files.
# Under the switch they:
#
#   - never start, stop, restart, reload or query a running unit; systemctl's
#     enable, disable and mask still run (they only write links), without --now
#   - never call udevadm, hostnamectl, iw, nmcli, tailscale, reboot or poweroff
#   - never write /sys or /proc, and never read /proc/device-tree: the platform
#     is given (--platform pi5, or MPE_PLATFORM)
#   - take the appliance user from MPE_PI_USER, never from whoami, logname,
#     id -un or the caller's $HOME
#
# Anything they skip that the appliance needs at run time happens at boot instead
# (mpe-irq-affinity.service, mpe-cpu-governor.service, the udev rules and the
# config files read at boot).
#
# Without the switch every helper here runs its command unchanged: the dev
# workflow over SSH (deploy-all.sh, build-appliance.sh) behaves as before.

# True when this run builds an image offline.
mpe_offline() {
    [ "${MPE_OFFLINE_BUILD:-0}" = 1 ]
}

_mpe_offline_skip() {
    echo "offline build: skipped: $*" >&2
}

# _mpe_sctl_filter SUDO ARGS...: run systemctl (through sudo when SUDO=1), keeping
# only the verbs that write unit links when the build is offline.
_mpe_sctl_filter() {
    local use_sudo="$1" a verb="" args=()
    shift
    if ! mpe_offline; then
        if [ "$use_sudo" = 1 ]; then sudo systemctl "$@"; else systemctl "$@"; fi
        return
    fi
    for a in "$@"; do
        [ "$a" = --now ] && continue
        args+=("$a")
        if [ -z "$verb" ]; then
            case "$a" in -*) ;; *) verb="$a" ;; esac
        fi
    done
    case "$verb" in
        enable | disable | mask | unmask | is-enabled | list-unit-files | preset | cat)
            if [ "$use_sudo" = 1 ]; then sudo systemctl "${args[@]}"; else systemctl "${args[@]}"; fi
            ;;
        is-active | is-failed | status)
            # Nothing runs in an image being built: "not active" is the true answer.
            return 3
            ;;
        *)
            _mpe_offline_skip "systemctl $*"
            return 0
            ;;
    esac
}

# mpe_sctl ARGS...: `systemctl ARGS...`, offline-safe (see the header).
mpe_sctl() {
    _mpe_sctl_filter 0 "$@"
}

# mpe_sudo_sctl ARGS...: `sudo systemctl ARGS...`, offline-safe.
mpe_sudo_sctl() {
    _mpe_sctl_filter 1 "$@"
}

# mpe_runtime_only CMD...: run CMD on a running system; skip it in an offline build.
# For commands that only act on a live system: udevadm, hostnamectl, iw, nmcli,
# tailscale, free, and writes to /sys or /proc.
mpe_runtime_only() {
    if mpe_offline; then
        _mpe_offline_skip "$*"
        return 0
    fi
    "$@"
}

# mpe_sudo [-u USER] [-n] CMD...: `sudo ... CMD`. sudo resets the environment, so
# in an offline build the switch, the appliance user and the platform are handed
# over explicitly; otherwise this is plain sudo.
mpe_sudo() {
    local opts=()
    while [ $# -gt 0 ]; do
        case "$1" in
            -u) opts+=("$1" "$2"); shift 2 ;;
            -n | -H) opts+=("$1"); shift ;;
            *) break ;;
        esac
    done
    if mpe_offline; then
        sudo "${opts[@]}" env MPE_OFFLINE_BUILD=1 "MPE_PI_USER=${MPE_PI_USER:-}" \
            "MPE_PLATFORM=${MPE_PLATFORM:-}" "$@"
    else
        sudo "${opts[@]}" "$@"
    fi
}

# mpe_offline_user: print MPE_PI_USER. In an offline build it is required: the
# build runs as root on a build host, so who is running says nothing about the
# appliance user. Returns 1 (with a message) when it is missing.
mpe_offline_user() {
    if [ -z "${MPE_PI_USER:-}" ]; then
        echo "ERROR: offline build (MPE_OFFLINE_BUILD=1): set MPE_PI_USER" >&2
        return 1
    fi
    printf '%s\n' "$MPE_PI_USER"
}

# mpe_platform_arg VALUE: validate a --platform argument and export it as
# MPE_PLATFORM for this script and everything it runs.
mpe_platform_arg() {
    case "${1:-}" in
        pi4 | pi5) MPE_PLATFORM="$1"; export MPE_PLATFORM ;;
        *) echo "ERROR: --platform must be pi4 or pi5 (got '${1:-}')" >&2; return 2 ;;
    esac
}

# mpe_offline_require_platform: in an offline build the platform must be given
# (the build host's device tree is not the target's). Returns 1 when it is not.
mpe_offline_require_platform() {
    mpe_offline || return 0
    case "${MPE_PLATFORM:-}" in
        pi4 | pi5) return 0 ;;
    esac
    echo "ERROR: offline build (MPE_OFFLINE_BUILD=1): pass --platform pi4|pi5 or set MPE_PLATFORM" >&2
    return 1
}
