#!/usr/bin/env bash
# Install the boot=mpe pieces into a root filesystem (update plan, task 2.2).
# The seal step (scripts/image/seal-appliance.sh, task 2.1) calls this on the
# build device before capture; it is also safe to run against a mounted tree.
#
# Usage:
#   sudo scripts/state/install-boot-mpe.sh [--root DIR] [--update-initramfs] [--dry-run]
#
#   --root DIR           tree to install into (default /). Paths below are inside it.
#   --update-initramfs   run update-initramfs -u -k all afterwards (only with --root /)
#   --dry-run            print every action, change nothing
#
# What it installs:
#   /etc/initramfs-tools/hooks/mpe                  config/initramfs/hooks/mpe
#   /etc/initramfs-tools/scripts/mpe                config/initramfs/scripts/mpe
#   /etc/initramfs-tools/scripts/mpe-functions      config/initramfs/scripts/mpe-functions
#   /usr/lib/mpe/boot-functions.sh                  the same functions, for the tools below
#   /usr/share/mpe/initramfs/e2fsck.conf            config/initramfs/e2fsck.conf
#   /usr/share/mpe/state-binds.list                 config/platform/state-binds.list
#   /usr/lib/systemd/system-generators/mpe-slot     scripts/state/mpe-slot-generator.sh
#   /usr/lib/mpe/reboot-if-trial                    scripts/state/reboot-if-trial.sh
#   /usr/lib/mpe/overlay-audit                      scripts/state/overlay-audit.sh
#   /usr/lib/mpe/mpe-state-grow                     scripts/state/mpe_state_grow.py
#   /usr/lib/systemd/system/mpe-state-{grow,hostkeys}.service, enabled
#   /etc/systemd/system/{emergency,rescue}.service.d/mpe-reboot-if-trial.conf
#   /etc/systemd/journald.conf.d/mpe-volatile.conf  Storage=volatile, RuntimeMaxUse=64M
#   /etc/systemd/system.conf.d/mpe-watchdog.conf    RuntimeWatchdogSec=15
#   /etc/ssh/sshd_config.d/mpe-state.conf           HostKey /state/etc/ssh/... then /etc/ssh/...
#   /usr/share/mpe/boot/{config.txt.mpe,cmdline.mpe}  lines the image's boot files need
# and removes the / and /boot/firmware lines from /etc/fstab: the initramfs mounts
# both, and an fstab line for / would make systemd-remount-fs remount the overlay.
#
# It does not write config.txt or cmdline.txt (per-slot boot files belong to the
# release and flash-image tooling) and does not touch /boot/firmware.
#
# Test hook: none needed; --root points it at a fake tree.

set -euo pipefail

_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(cd "$_DIR/../.." && pwd)"
ROOT=/
DRY=false
UPDATE_INITRAMFS=false
HOSTKEY_TYPES=(ssh_host_ed25519_key ssh_host_ecdsa_key ssh_host_rsa_key)

while [ $# -gt 0 ]; do
    case "$1" in
        --root) ROOT="${2:?--root needs a directory}"; shift 2 ;;
        --dry-run) DRY=true; shift ;;
        --update-initramfs) UPDATE_INITRAMFS=true; shift ;;
        -h | --help) sed -n '2,38p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
        *) echo "install-boot-mpe: unknown option $1" >&2; exit 2 ;;
    esac
done
ROOT="${ROOT%/}"
[ -n "$ROOT" ] || ROOT=""
if [ -n "$ROOT" ] && [ ! -d "$ROOT" ]; then
    echo "install-boot-mpe: --root $ROOT is not a directory" >&2
    exit 2
fi

_run() {
    if [ "$DRY" = true ]; then
        echo "would: $*"
    else
        "$@"
    fi
}

put() {  # MODE SRC DEST(in-root)
    local mode="$1" src="$2" dest="$ROOT$3"
    [ -f "$src" ] || { echo "install-boot-mpe: missing $src" >&2; exit 1; }
    if [ -f "$dest" ] && cmp -s "$src" "$dest" \
        && [ "$(stat -c %a "$dest")" = "$mode" ]; then
        echo "unchanged  $3"
        return
    fi
    if [ "$DRY" = true ]; then
        echo "would install  $3 (mode $mode)"
        return
    fi
    install -D -m "$mode" "$src" "$dest"
    echo "installed  $3"
}

put_text() {  # MODE DEST(in-root) ; content on stdin
    local mode="$1" dest="$ROOT$2" tmp
    tmp="$(mktemp)"
    cat >"$tmp"
    put "$mode" "$tmp" "$2"
    rm -f "$tmp"
}

enable_unit() {  # UNIT TARGET
    local link="$ROOT/etc/systemd/system/$2.wants/$1"
    if [ -L "$link" ] && [ "$(readlink "$link")" = "/usr/lib/systemd/system/$1" ]; then
        echo "unchanged  enable $1"
        return
    fi
    if [ "$DRY" = true ]; then
        echo "would enable  $1 ($2)"
        return
    fi
    mkdir -p "$(dirname "$link")"
    ln -sfn "/usr/lib/systemd/system/$1" "$link"
    echo "enabled    $1 ($2)"
}

# sshd: host keys on /state first, the image's /etc/ssh second (the phase 1
# drop-in, same file name, same order).
sshd_dropin() {
    echo "# Written by scripts/state/install-boot-mpe.sh (boot=mpe image)."
    echo "# Host keys live on /state (mpe-state-hostkeys.service creates them on first"
    echo "# boot). /etc/ssh is the fallback, as in phase 1's setup-state-partition.sh."
    local k
    for k in "${HOSTKEY_TYPES[@]}"; do
        echo "HostKey /state/etc/ssh/$k"
        echo "HostKey /etc/ssh/$k"
    done
}

# Print FSTAB without the lines that mount / or /boot/firmware (or /boot).
fstab_without_root_and_boot() {
    awk '
        /^[[:space:]]*#/ || NF < 2 { print; next }
        $2 == "/" || $2 == "/boot/firmware" || $2 == "/boot" { next }
        { print }
    ' "$1"
}

clean_fstab() {
    local f="$ROOT/etc/fstab" new
    [ -f "$f" ] || { echo "unchanged  /etc/fstab (none)"; return; }
    new="$(fstab_without_root_and_boot "$f")"
    if [ "$new" = "$(cat "$f")" ]; then
        echo "unchanged  /etc/fstab"
        return
    fi
    local verb=removed
    [ "$DRY" = true ] && verb="would remove"
    awk -v verb="$verb" '!/^[[:space:]]*#/ && NF >= 2 && ($2 == "/" || $2 == "/boot/firmware" || $2 == "/boot") { print verb "  fstab: " $0 }' "$f"
    if [ "$DRY" = false ]; then
        printf '%s\n' "$new" >"$f.mpe-new"
        mv -f "$f.mpe-new" "$f"
    fi
}

main() {
    [ "$DRY" = true ] && echo "DRY RUN: nothing will be changed."
    if [ "$DRY" = false ] && [ -z "$ROOT" ] && [ "$(id -u)" -ne 0 ]; then
        echo "install-boot-mpe: run as root, or give --root / --dry-run" >&2
        exit 1
    fi

    put 755 "$REPO/config/initramfs/hooks/mpe" /etc/initramfs-tools/hooks/mpe
    put 644 "$REPO/config/initramfs/scripts/mpe" /etc/initramfs-tools/scripts/mpe
    put 644 "$REPO/config/initramfs/scripts/mpe-functions" /etc/initramfs-tools/scripts/mpe-functions
    put 644 "$REPO/config/initramfs/scripts/mpe-functions" /usr/lib/mpe/boot-functions.sh
    put 644 "$REPO/config/initramfs/e2fsck.conf" /usr/share/mpe/initramfs/e2fsck.conf
    put 644 "$REPO/config/platform/state-binds.list" /usr/share/mpe/state-binds.list

    put 755 "$REPO/scripts/state/mpe-slot-generator.sh" /usr/lib/systemd/system-generators/mpe-slot
    put 755 "$REPO/scripts/state/reboot-if-trial.sh" /usr/lib/mpe/reboot-if-trial
    put 755 "$REPO/scripts/state/overlay-audit.sh" /usr/lib/mpe/overlay-audit
    put 755 "$REPO/scripts/state/mpe_state_grow.py" /usr/lib/mpe/mpe-state-grow

    put 644 "$REPO/config/boot-mpe/mpe-state-grow.service" /usr/lib/systemd/system/mpe-state-grow.service
    put 644 "$REPO/config/boot-mpe/mpe-state-hostkeys.service" /usr/lib/systemd/system/mpe-state-hostkeys.service
    enable_unit mpe-state-grow.service multi-user.target
    enable_unit mpe-state-hostkeys.service multi-user.target

    put 644 "$REPO/config/boot-mpe/reboot-if-trial.conf" /etc/systemd/system/emergency.service.d/mpe-reboot-if-trial.conf
    put 644 "$REPO/config/boot-mpe/reboot-if-trial.conf" /etc/systemd/system/rescue.service.d/mpe-reboot-if-trial.conf
    put 644 "$REPO/config/boot-mpe/journald-mpe.conf" /etc/systemd/journald.conf.d/mpe-volatile.conf
    put 644 "$REPO/config/boot-mpe/system-watchdog.conf" /etc/systemd/system.conf.d/mpe-watchdog.conf
    sshd_dropin | put_text 644 /etc/ssh/sshd_config.d/mpe-state.conf

    put 644 "$REPO/config/boot-mpe/config.txt.mpe" /usr/share/mpe/boot/config.txt.mpe
    put 644 "$REPO/config/boot-mpe/cmdline.mpe" /usr/share/mpe/boot/cmdline.mpe

    clean_fstab

    if [ "$UPDATE_INITRAMFS" = true ]; then
        if [ -n "$ROOT" ]; then
            echo "install-boot-mpe: --update-initramfs needs --root / (run it inside the target system)" >&2
            exit 1
        fi
        _run update-initramfs -u -k all
    fi
}

main
