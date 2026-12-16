#!/usr/bin/env bash
# Build a release's parts from the pinned Raspberry Pi OS image without booting
# it (spec: offline-image-build, "The build, step by step"). Runs as root on an
# arm64 Linux host: GitHub's ubuntu-24.04-arm runner (.github/workflows/
# image-build.yml), or a laptop under qemu-user-static with binfmt.
#
#   sudo scripts/image/build-image.sh --version 2026.12.16 --platform pi5 \
#       --surge-bin DIR/surge-xt-cli [--work DIR] [--out DIR] [--commit SHA] \
#       [--base-xz FILE] [--grow SIZE] [--keep-work]
#
# --version   release CalVer, YYYY.MM.DD[.N]
# --platform  pi5 (the only platform with a base image pin)
# --surge-bin the cortex-a76 surge-xt-cli from .github/workflows/surge-build.yml,
#             with its provenance sidecar beside it (surge-xt-cli.provenance)
# --work      scratch directory, outside this repo (default
#             ${RUNNER_TEMP:-/var/tmp}/mpe-image-build); must be empty or absent
# --out       where make-release.sh writes the loose parts (default WORK/out)
# --commit    the MPE-Module commit to build (default: this checkout's HEAD);
#             it must be in this checkout's history
# --base-xz   a local copy of the pinned .img.xz instead of downloading it; its
#             sha256 is checked against the pin all the same
# --grow      how much to grow the image file for the install (default 4G)
#
# Steps (the spec's numbering):
#   1  refuse to start without MPE_BUILD_MIN_FREE_GB (default 12) free in --work;
#      the first CI build peaked at about 8 GiB above where it started
#   2  download the pinned image, check its sha256, decompress, delete the .xz;
#      record the base root's path list (mpe_release.py base-list) and remove
#      the runtime state the base image itself ships (listed in the log)
#   3  grow the image; loop-mount root, and boot at /boot/firmware inside it;
#      bind /dev and /dev/pts, a fresh proc, sysfs read-only, never the host's
#      /run; resolv.conf copied in as a plain file after saving the base one;
#      a policy-rc.d that refuses every service start
#   4  the appliance user pi (uid/gid 1000, locked password, the groups the
#      units were built with, login shell bash, config/image/sudoers.d rule)
#   5  ssh enabled, userconfig.service masked (what Imager did)
#   6  MPE-Module cloned at the exact commit into /home/pi/MPE-Module
#   7  the Surge binary and its sidecar placed; Surge source at the pinned
#      commit, with submodules, checked out outside the root
#   8  the installs, in the chroot, in build-appliance.sh's order, with
#      MPE_OFFLINE_BUILD=1 MPE_PI_USER=pi HOME=/home/pi and --platform pi5
#   9  mpe_release.py credentials --root: no runtime state may be listed
#  10  seal-appliance.sh in the chroot
#   9b the build's own traces removed: base resolv.conf restored, policy-rc.d,
#      any qemu helper and the installers' temp files gone; checked, with the
#      mpe boot script in both initramfs images (lsinitramfs)
#  11  unmount; make-release.sh --no-sign on the root and boot, read-only
# (12, the upload and attestation, is the workflow's.)
#
# The trace cleanup runs after the seal, not before it: the seal's step 4 runs
# pip, which needs the network, and with it the build's resolv.conf. The
# runtime-state check (9) still runs before the seal.
#
# A trap unmounts everything and detaches the loop devices on any exit.
#
# Sourcing the script defines the functions without running anything (tests).
# Test hooks: MPE_BASE_PIN (the pin file), MPE_BINFMT_DIR.

set -euo pipefail

BI_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BI_REPO="$(cd "$BI_DIR/../.." && pwd)"
BI_PY="$BI_DIR/mpe_release.py"

BI_USER=pi
BI_UID=1000
BI_GID=1000
#: The appliance user's groups: the set the units were built with (Imager's).
BI_GROUPS=(users adm dialout audio netdev video plugdev cdrom games input gpio spi i2c render sudo)
BI_SUDOERS_SRC="$BI_REPO/config/image/sudoers.d/010_pi-nopasswd"
BI_NM_WIRED_SRC="$BI_REPO/config/image/NetworkManager/conf.d/10-mpe-wired-default.conf"
BI_KEYS_SRC="$BI_REPO/config/image/keys"
BI_SURGE_URL=https://github.com/surge-synthesizer/surge.git
BI_PUBLIC_URL=https://github.com/MitchSchwartz/MPE-Sound-Module.git
#: Root-relative files the installers leave behind (install-pi5-player-tier3.sh).
BI_TEMP_LEFTOVERS=(tmp/mpe-requirements-no-rtmidi.txt)

VERSION=""
PLATFORM=""
SURGE_BIN=""
WORK=""
OUT=""
COMMIT=""
BASE_XZ=""
GROW="4G"
MIN_FREE_GB="${MPE_BUILD_MIN_FREE_GB:-12}"

# Set as the build goes; the cleanup trap reads them.
BI_MOUNTS=()
BI_LOOPS=()
BI_QEMU_HELPER=""
ROOT_MNT=""
ROOT_LOOP=""
BOOT_LOOP=""
IMG=""
BASE_SHA=""
SURGE_COMMIT=""

bi_log() { echo "build-image: $*"; }
bi_die() { echo "build-image: REFUSED — $*" >&2; exit 1; }
bi_step() { echo ""; echo "[$1] $2"; bi_df; }

bi_usage() {
    sed -n '2,24p' "${BASH_SOURCE[0]}" >&2
    exit 2
}

# bi_df: free and used space where the build works (the runner's disk budget).
bi_df() {
    [ -n "$WORK" ] && [ -d "$WORK" ] || return 0
    df -Pk "$WORK" | awk 'NR == 2 { printf "  disk: %.1f GiB used, %.1f GiB free\n", $3 / 1048576, $4 / 1048576 }'
}

bi_args() {
    while [ $# -gt 0 ]; do
        case "$1" in
            --version) VERSION="${2:?--version needs a value}"; shift 2 ;;
            --platform) PLATFORM="${2:?--platform needs a value}"; shift 2 ;;
            --surge-bin) SURGE_BIN="${2:?--surge-bin needs a path}"; shift 2 ;;
            --work) WORK="${2:?--work needs a path}"; shift 2 ;;
            --out) OUT="${2:?--out needs a path}"; shift 2 ;;
            --commit) COMMIT="${2:?--commit needs a sha}"; shift 2 ;;
            --base-xz) BASE_XZ="${2:?--base-xz needs a path}"; shift 2 ;;
            --grow) GROW="${2:?--grow needs a size}"; shift 2 ;;
            -h | --help) bi_usage ;;
            *) echo "build-image: unknown option: $1" >&2; bi_usage ;;
        esac
    done
    [[ "$VERSION" =~ ^20[0-9]{2}\.[0-9]{2}\.[0-9]{2}(\.[0-9]+)?$ ]] \
        || bi_die "--version must be CalVer YYYY.MM.DD[.N], got '${VERSION}'"
    [ "$PLATFORM" = pi5 ] || bi_die "--platform must be pi5 (the only base image pin), got '${PLATFORM}'"
    [ -n "$SURGE_BIN" ] || bi_die "--surge-bin is required: the surge-build.yml artifact (surge-xt-cli and its .provenance)"
    case "$GROW" in '' | *[!0-9KMG]*) bi_die "--grow must be a size like 4G, got '$GROW'" ;; esac
    WORK="${WORK:-${RUNNER_TEMP:-/var/tmp}/mpe-image-build}"
    WORK="$(realpath -m "$WORK")"
    OUT="$(realpath -m "${OUT:-$WORK/out}")"
    local p
    for p in "$WORK" "$OUT"; do
        case "$p/" in "$BI_REPO"/*) bi_die "$p is inside the repo; the build works and writes outside it" ;; esac
    done
}

# bi_preflight: root, an arm64 host (or binfmt for aarch64), the tools.
bi_preflight() {
    [ "$(id -u)" -eq 0 ] || bi_die "run as root (sudo): the build mounts loop devices and chroots"
    local t
    for t in curl xz sha256sum sfdisk losetup mount umount e2fsck resize2fs chroot python3 git \
             mksquashfs unsquashfs tar gzip truncate; do
        command -v "$t" >/dev/null 2>&1 || bi_die "$t is not installed"
    done
    if [ "$(uname -m)" != aarch64 ] && ! bi_binfmt_interpreter >/dev/null; then
        bi_die "not an arm64 host and no binfmt entry for aarch64 (install qemu-user-static)"
    fi
    [ -f "$SURGE_BIN" ] || bi_die "--surge-bin $SURGE_BIN does not exist"
    [ -f "$SURGE_BIN.provenance" ] || bi_die "no provenance sidecar at $SURGE_BIN.provenance"
    if [ -n "$BASE_XZ" ]; then
        [ -f "$BASE_XZ" ] || bi_die "--base-xz $BASE_XZ does not exist"
        BASE_XZ="$(realpath "$BASE_XZ")"
    fi
    if [ -z "$COMMIT" ]; then
        COMMIT="$(bi_git -C "$BI_REPO" rev-parse HEAD)" || bi_die "cannot read this checkout's HEAD"
    fi
    COMMIT="$(bi_git -C "$BI_REPO" rev-parse --verify "$COMMIT^{commit}")" \
        || bi_die "--commit $COMMIT is not a commit in $BI_REPO"
    SURGE_COMMIT="$(tr -d '[:space:]' <"$BI_REPO/config/platform/surge-commit")"
    [[ "$SURGE_COMMIT" =~ ^[0-9a-f]{40}$ ]] || bi_die "config/platform/surge-commit is not one full commit"
    if [ -e "$WORK" ] && [ -n "$(ls -A "$WORK" 2>/dev/null)" ]; then
        bi_die "--work $WORK is not empty; remove it or pick another"
    fi
    mkdir -p "$WORK" "$OUT"
}

# Root reading a checkout owned by someone else: git refuses it as "dubious
# ownership" unless told otherwise.
bi_git() { git -c safe.directory='*' "$@"; }

# ------------------------------------------------------------------ cleanup
# bi_chroot_pids ROOT: processes whose root directory is ROOT (left running by
# a package script, e.g. gpg-agent); they would keep the mounts busy.
bi_chroot_pids() {
    local root="$1" p r
    [ -n "$root" ] || return 0
    for p in /proc/[0-9]*; do
        r="$(readlink "$p/root" 2>/dev/null)" || continue
        [ "$r" = "$root" ] && echo "${p#/proc/}"
    done
    return 0
}

# bi_cleanup: unmount in reverse order, detach the loop devices. Safe to run
# twice and on any exit; never fails.
bi_cleanup() {
    local i m pid
    set +e
    for pid in $(bi_chroot_pids "$ROOT_MNT"); do
        echo "build-image: cleanup: stopping process $pid left in the chroot" >&2
        kill "$pid" 2>/dev/null
    done
    for ((i = ${#BI_MOUNTS[@]} - 1; i >= 0; i--)); do
        m="${BI_MOUNTS[i]}"
        umount "$m" 2>/dev/null || umount -l "$m" 2>/dev/null \
            || echo "build-image: cleanup: could not unmount $m" >&2
    done
    BI_MOUNTS=()
    for ((i = ${#BI_LOOPS[@]} - 1; i >= 0; i--)); do
        losetup -d "${BI_LOOPS[i]}" 2>/dev/null \
            || echo "build-image: cleanup: could not detach ${BI_LOOPS[i]}" >&2
    done
    BI_LOOPS=()
    set -e
    return 0
}

bi_install_trap() {
    trap 'bi_cleanup' EXIT
    trap 'exit 130' INT
    trap 'exit 143' TERM
}

# bi_mount ARGS... MOUNTPOINT: mount, and record the mount point for the trap.
bi_mount() {
    local target="${*: -1}"
    mount "$@"
    BI_MOUNTS+=("$target")
}

# bi_umount_all: unmount everything mounted so far (the loops stay attached).
bi_umount_all() {
    local i
    for ((i = ${#BI_MOUNTS[@]} - 1; i >= 0; i--)); do
        umount "${BI_MOUNTS[i]}" || bi_die "cannot unmount ${BI_MOUNTS[i]}"
        unset 'BI_MOUNTS[i]'
    done
    BI_MOUNTS=()
}

# ------------------------------------------------------------------- step 1
# bi_disk_check DIR: refuse with less than MIN_FREE_GB free on DIR's filesystem.
bi_disk_check() {
    local dir="$1" avail_kb need_kb
    avail_kb="$(df -Pk "$dir" | awk 'NR == 2 { print $4 }')"
    need_kb=$((MIN_FREE_GB * 1024 * 1024))
    case "$avail_kb" in '' | *[!0-9]*) bi_die "cannot read the free space on $dir" ;; esac
    if [ "$avail_kb" -lt "$need_kb" ]; then
        bi_die "$((avail_kb / 1024)) MiB free on $dir, the build needs ${MIN_FREE_GB} GiB (MPE_BUILD_MIN_FREE_GB)"
    fi
    bi_log "$((avail_kb / 1024)) MiB free on $dir (needs ${MIN_FREE_GB} GiB)"
}

bi_step_disk() {
    bi_step "1/12" "Disk check"
    bi_disk_check "$WORK"
}

# ------------------------------------------------------------------- step 2
bi_pin_file() { echo "${MPE_BASE_PIN:-$BI_REPO/config/platform/base-image.$PLATFORM}"; }

# bi_fetch_base: the pinned .img.xz (downloaded, or --base-xz), its sha256
# checked, decompressed to WORK/base.img; the downloaded .xz is deleted.
bi_fetch_base() {
    local pin url xz got
    pin="$(bi_pin_file)"
    url="$(python3 -I "$BI_PY" base-pin --field url "$pin")" || bi_die "cannot read the base image pin $pin"
    BASE_SHA="$(python3 -I "$BI_PY" base-pin --field sha256 "$pin")" || bi_die "cannot read the base image pin $pin"
    if [ -n "$BASE_XZ" ]; then
        xz="$BASE_XZ"
        bi_log "base image: $xz (local copy of $url)"
    else
        xz="$WORK/base.img.xz"
        bi_log "base image: downloading $url"
        curl -fsSL --retry 3 --retry-delay 5 -o "$xz" "$url" || bi_die "download failed: $url"
    fi
    got="$(sha256sum "$xz" | awk '{ print $1 }')"
    if [ "$got" != "$BASE_SHA" ]; then
        [ -n "$BASE_XZ" ] || rm -f "$xz"
        bi_die "base image sha256 mismatch: got $got, the pin ($pin) says $BASE_SHA"
    fi
    bi_log "base image sha256 $got matches the pin"
    IMG="$WORK/base.img"
    xz -dc "$xz" >"$IMG" || bi_die "cannot decompress $xz"
    [ -n "$BASE_XZ" ] || rm -f "$xz"
    bi_log "decompressed: $(du -h --apparent-size "$IMG" | cut -f1)"
}

# bi_part_offsets IMG N: "OFFSET SIZE" in bytes of partition N.
bi_part_offsets() {
    sfdisk -J "$1" | python3 -I -c '
import json, sys
t = json.load(sys.stdin)["partitiontable"]
n = int(sys.argv[1])
ss = int(t.get("sectorsize", 512))
p = t["partitions"][n - 1]
print(p["start"] * ss, p["size"] * ss)' "$2"
}

# bi_attach VAR IMG N: a loop device over partition N of IMG, into VAR, and
# recorded for the trap (no subshell: the record must survive).
bi_attach() {
    local off size dev
    read -r off size < <(bi_part_offsets "$2" "$3") || bi_die "cannot read partition $3 of $2"
    dev="$(losetup --find --show --offset "$off" --sizelimit "$size" "$2")" || bi_die "losetup failed"
    BI_LOOPS+=("$dev")
    printf -v "$1" '%s' "$dev"
}

# bi_runtime_state_lines: the runtime-state lines of `mpe_release.py
# credentials` output on stdin (what a running system writes: NetworkManager,
# Bluetooth, rfkill/backlight, the random seed, swap). The other lines
# (cloud-init seed, unlocked hashes) are the seal's to remove.
bi_runtime_state_lines() {
    grep -E ': (NetworkManager runtime state|Bluetooth adapter state|per-device systemd state|systemd random seed|the build device.s swap file)' || true
}

# bi_runtime_state ROOT: runtime-state lines for ROOT.
bi_runtime_state() {
    local out rc=0
    out="$(python3 -I "$BI_PY" credentials --root "$1")" || rc=$?
    [ "$rc" -le 1 ] || bi_die "mpe_release.py credentials could not run (exit $rc)"
    printf '%s\n' "$out" | bi_runtime_state_lines
}

bi_step_base() {
    bi_step "2/12" "Base image: download, check, decompress, record"
    bi_fetch_base
    # Grow now, while nothing is attached: the root partition is the last one.
    truncate -s "+$GROW" "$IMG"
    printf ', +\n' | sfdisk --quiet --no-reread --no-tell-kernel -N 2 "$IMG" >/dev/null \
        || bi_die "cannot grow partition 2"
    bi_attach ROOT_LOOP "$IMG" 2
    bi_attach BOOT_LOOP "$IMG" 1
    local rc=0
    e2fsck -f -y "$ROOT_LOOP" >/dev/null || rc=$?
    [ "$rc" -le 1 ] || bi_die "e2fsck on the base root failed (exit $rc)"
    resize2fs "$ROOT_LOOP" >/dev/null 2>&1 || bi_die "resize2fs failed"
    ROOT_MNT="$WORK/root"
    mkdir -p "$ROOT_MNT"
    bi_mount "$ROOT_LOOP" "$ROOT_MNT"
    python3 -I "$BI_PY" base-list --root "$ROOT_MNT" >"$WORK/base-files.txt" \
        || bi_die "could not record the base root's path list"
    bi_log "base list: $(wc -l <"$WORK/base-files.txt") paths"
    # Runtime state the base image ships (Raspberry Pi's own image build left
    # it): listed here and removed before anything is installed, so the check
    # in step 9 sees only what this build wrote. The seal removes the same paths.
    local lines line path
    lines="$(bi_runtime_state "$ROOT_MNT")"
    if [ -n "$lines" ]; then
        bi_log "the base image ships runtime state; removed before the install:"
        while IFS= read -r line; do
            echo "  $line"
            path="${line%%: *}"
            rm -rf -- "${ROOT_MNT:?}$path"
        done <<<"$lines"
    fi
}

# ------------------------------------------------------------------- step 3
# bi_binfmt_interpreter: the aarch64 binfmt entry's "INTERPRETER FLAGS", or fail.
bi_binfmt_interpreter() {
    local d="${MPE_BINFMT_DIR:-/proc/sys/fs/binfmt_misc}" f
    for f in "$d"/qemu-aarch64 "$d"/qemu-aarch64-static; do
        [ -f "$f" ] || continue
        grep -qx enabled "$f" || continue
        echo "$(awk '$1 == "interpreter" { print $2 }' "$f") $(awk '$1 == "flags:" { print $2 }' "$f")"
        return 0
    done
    return 1
}

# bi_qemu_helper ROOT: on a non-arm64 host whose binfmt entry lacks the F flag
# (interpreter opened at registration), copy the interpreter into ROOT and
# record it, so step 9b removes it.
bi_qemu_helper() {
    local root="$1" interp flags
    [ "$(uname -m)" != aarch64 ] || return 0
    read -r interp flags < <(bi_binfmt_interpreter) || bi_die "no aarch64 binfmt entry"
    case "$flags" in *F*) bi_log "binfmt aarch64 has the F flag: no qemu helper in the root"; return 0 ;; esac
    [ ! -e "$root$interp" ] || bi_die "the root already has $interp"
    mkdir -p "$(dirname "$root$interp")"
    cp "$interp" "$root$interp"
    BI_QEMU_HELPER="$interp"
    bi_log "qemu helper copied in: $interp (removed after the seal)"
}

# bi_resolv_install ROOT SAVE: save ROOT's resolv.conf (file or link) to SAVE,
# then put the host's in as a plain file.
bi_resolv_install() {
    local root="$1" save="$2"
    if [ -e "$root/etc/resolv.conf" ] || [ -L "$root/etc/resolv.conf" ]; then
        cp -a --no-dereference "$root/etc/resolv.conf" "$save"
    else
        : >"$save.absent"
    fi
    rm -f "$root/etc/resolv.conf"
    cat /etc/resolv.conf >"$root/etc/resolv.conf"
    chmod 644 "$root/etc/resolv.conf"
}

# bi_resolv_restore ROOT SAVE: put the base image's resolv.conf back as it was.
bi_resolv_restore() {
    local root="$1" save="$2"
    rm -f "$root/etc/resolv.conf"
    if [ ! -e "$save.absent" ]; then
        cp -a --no-dereference "$save" "$root/etc/resolv.conf"
    fi
}

# bi_resolv_same ROOT SAVE: ROOT's resolv.conf is the base one, byte for byte
# (or the same link target).
bi_resolv_same() {
    local root="$1" save="$2" f="$1/etc/resolv.conf"
    if [ -e "$save.absent" ]; then
        [ ! -e "$f" ] && [ ! -L "$f" ]
    elif [ -L "$save" ]; then
        [ -L "$f" ] && [ "$(readlink "$f")" = "$(readlink "$save")" ]
    else
        [ -f "$f" ] && [ ! -L "$f" ] && cmp -s "$f" "$save"
    fi
}

# bi_policy_rc_install ROOT: a policy-rc.d that refuses every service start.
bi_policy_rc_install() {
    local f="$1/usr/sbin/policy-rc.d"
    [ ! -e "$f" ] || bi_die "the base image already has /usr/sbin/policy-rc.d"
    printf '#!/bin/sh\n# build-image.sh: nothing starts in an image being built.\nexit 101\n' >"$f"
    chmod 755 "$f"
}

bi_step_mounts() {
    bi_step "3/12" "Mounts, resolv.conf, policy-rc.d"
    local r="$ROOT_MNT"
    bi_mount -t vfat "$BOOT_LOOP" "$r/boot/firmware"
    bi_mount --bind /dev "$r/dev"
    bi_mount --bind /dev/pts "$r/dev/pts"
    bi_mount -t proc proc "$r/proc"
    bi_mount -t sysfs -o ro sysfs "$r/sys"
    # Never the host's /run: nothing in the root may see a running system.
    bi_resolv_install "$r" "$WORK/resolv.conf.base"
    bi_policy_rc_install "$r"
    bi_qemu_helper "$r"
}

# ------------------------------------------------------------- chroot runners
BI_PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin

# bi_chroot_root CMD...: CMD in the root as root, with a clean environment
# (nothing from the build host's, CI's included, reaches the image).
bi_chroot_root() {
    chroot "$ROOT_MNT" /usr/bin/env -i PATH="$BI_PATH" HOME=/root LANG=C.UTF-8 \
        DEBIAN_FRONTEND=noninteractive "$@"
}

# bi_offline_env: the environment every step-8 script runs with.
bi_offline_env() {
    echo PATH="$BI_PATH" LANG=C.UTF-8 DEBIAN_FRONTEND=noninteractive \
        MPE_OFFLINE_BUILD=1 MPE_PI_USER="$BI_USER" MPE_PLATFORM="$PLATFORM" HOME="/home/$BI_USER"
}

# bi_install_root SCRIPT_LINE: a step-8 command as root, in the checkout.
bi_install_root() {
    # shellcheck disable=SC2046  # bi_offline_env prints KEY=value words
    chroot "$ROOT_MNT" /usr/bin/env -i $(bi_offline_env) \
        bash -c "cd /home/$BI_USER/MPE-Module && $1"
}

# bi_install_pi SCRIPT_LINE: a step-8 command as the appliance user, as
# build-appliance.sh runs it over SSH (its sudo calls need step 4's rule).
bi_install_pi() {
    # shellcheck disable=SC2046
    chroot "$ROOT_MNT" /usr/bin/setpriv --reuid="$BI_UID" --regid="$BI_GID" --init-groups \
        /usr/bin/env -i $(bi_offline_env) USER="$BI_USER" LOGNAME="$BI_USER" \
        bash -c "cd /home/$BI_USER/MPE-Module && $1"
}

# ------------------------------------------------------------------- step 4
bi_step_user() {
    bi_step "4/12" "The appliance user ($BI_USER)"
    local r="$ROOT_MNT" line uid gid home
    line="$(grep -E "^$BI_USER:" "$r/etc/passwd" || true)"
    if [ -z "$line" ]; then
        bi_chroot_root useradd --uid "$BI_UID" --user-group --create-home \
            --home-dir "/home/$BI_USER" --shell /bin/bash "$BI_USER"
    else
        # Raspberry Pi OS ships the account (nologin shell) for userconfig to rename.
        IFS=: read -r _ _ uid gid _ home _ <<<"$line"
        if [ "$uid" != "$BI_UID" ] || [ "$gid" != "$BI_GID" ] || [ "$home" != "/home/$BI_USER" ]; then
            bi_die "the base image's $BI_USER is uid $uid gid $gid home $home, not $BI_UID/$BI_GID /home/$BI_USER"
        fi
        bi_chroot_root usermod --shell /bin/bash "$BI_USER"
        bi_chroot_root mkdir -p "/home/$BI_USER"
    fi
    local g
    for g in "${BI_GROUPS[@]}"; do
        grep -q "^$g:" "$r/etc/group" || bi_chroot_root groupadd --system "$g"
    done
    bi_chroot_root usermod --append --groups "$(IFS=,; echo "${BI_GROUPS[*]}")" "$BI_USER"
    bi_chroot_root passwd --lock "$BI_USER" >/dev/null
    bi_chroot_root chown "$BI_UID:$BI_GID" "/home/$BI_USER"
    install -m 440 -o 0 -g 0 "$BI_SUDOERS_SRC" "$r/etc/sudoers.d/010_pi-nopasswd"
    bi_chroot_root visudo -cf /etc/sudoers.d/010_pi-nopasswd >/dev/null \
        || bi_die "config/image/sudoers.d/010_pi-nopasswd does not parse"
    bi_log "$(bi_chroot_root id "$BI_USER")"
}

# ------------------------------------------------------------------- step 5
bi_step_imager() {
    bi_step "5/12" "What Imager did: ssh on, userconfig masked"
    bi_chroot_root systemctl enable ssh.service
    bi_chroot_root systemctl disable userconfig.service 2>/dev/null || true
    bi_chroot_root systemctl mask userconfig.service
    # userconf-pi's sshd drop-in sets a "SSH may not work until a valid user has
    # been set up" banner; its first-boot service deletes it once the user exists.
    # The user exists already (step 4) and that service is masked, so delete it here.
    rm -f "$ROOT_MNT/etc/ssh/sshd_config.d/rename_user.conf"
    # The image ships no NetworkManager profiles (the release scan refuses any), so
    # the wired port's defaults are a global default, not a profile.
    install -D -m 644 "$BI_NM_WIRED_SRC" "$ROOT_MNT/etc/NetworkManager/conf.d/10-mpe-wired-default.conf"
    bi_install_keys "$ROOT_MNT"
}

# bi_install_keys ROOT: the release public keys (config/image/keys/*.gpg, binary
# exports) into ROOT/usr/share/mpe/keys/, where mpe_update.py and mpe_check.py look
# first. Refuses an empty source: an image with no key verifies nothing.
bi_install_keys() {
    local root="$1" k n=0
    install -d -m 755 "$root/usr/share/mpe/keys"
    for k in "$BI_KEYS_SRC"/*.gpg; do
        [ -f "$k" ] || continue
        install -m 644 "$k" "$root/usr/share/mpe/keys/${k##*/}"
        n=$((n + 1))
    done
    [ "$n" -gt 0 ] || bi_die "no release keys in $BI_KEYS_SRC"
    bi_log "$n release key(s) in /usr/share/mpe/keys"
}

# ------------------------------------------------------------------- step 6
bi_step_code() {
    bi_step "6/12" "MPE-Module at $COMMIT"
    local dest="$ROOT_MNT/home/$BI_USER/MPE-Module"
    bi_git clone --quiet --no-local --no-checkout "$BI_REPO" "$dest"
    bi_git -C "$dest" checkout --quiet --detach "$COMMIT"
    bi_git -C "$dest" remote set-url origin "$BI_PUBLIC_URL"
    chown -R "$BI_UID:$BI_GID" "$dest"
    [ "$(bi_git -C "$dest" rev-parse HEAD)" = "$COMMIT" ] || bi_die "the clone is not at $COMMIT"
    [ -z "$(bi_git -C "$dest" status --porcelain)" ] || bi_die "the clone is not clean"
}

# ------------------------------------------------------------------- step 7
# bi_check_surge_sidecar BIN SIDECAR COMMIT: the sidecar names BIN's sha256,
# a prefix of COMMIT and cortex-a76 (the Surge job checked the same).
bi_check_surge_sidecar() {
    local bin="$1" side="$2" commit="$3" s_sha s_commit s_mcpu
    s_sha="$(awk -F= '$1 == "sha256" { print $2; exit }' "$side")"
    s_commit="$(awk -F= '$1 == "commit" { print $2; exit }' "$side")"
    s_mcpu="$(awk -F= '$1 == "mcpu" { print $2; exit }' "$side")"
    [ "$s_sha" = "$(sha256sum "$bin" | awk '{ print $1 }')" ] || bi_die "the Surge sidecar's sha256 is not the binary's"
    case "$commit" in
        "$s_commit"*) [ "${#s_commit}" -ge 7 ] ;;
        *) false ;;
    esac || bi_die "the Surge sidecar names commit '$s_commit', the pin is $commit"
    [ "$s_mcpu" = cortex-a76 ] || bi_die "the Surge binary is for '$s_mcpu', a pi5 needs cortex-a76"
}

bi_step_surge() {
    bi_step "7/12" "Surge binary and source ($SURGE_COMMIT)"
    bi_check_surge_sidecar "$SURGE_BIN" "$SURGE_BIN.provenance" "$SURGE_COMMIT"
    local d="$ROOT_MNT/home/$BI_USER/surge/build/surge_xt_products"
    mkdir -p "$d"
    # The sidecar is the Surge job's (install-surge-from-build.sh wrote it there);
    # it is copied as is: the binary cannot run here before its libraries are installed.
    install -m 755 "$SURGE_BIN" "$d/surge-xt-cli"
    install -m 644 "$SURGE_BIN.provenance" "$d/surge-xt-cli.provenance"
    chown -R "$BI_UID:$BI_GID" "$ROOT_MNT/home/$BI_USER/surge"
    local src="$WORK/surge-src"
    git init --quiet "$src"
    git -C "$src" remote add origin "$BI_SURGE_URL"
    git -C "$src" fetch --quiet --depth 1 origin "$SURGE_COMMIT"
    git -C "$src" checkout --quiet --detach FETCH_HEAD
    git -C "$src" submodule update --quiet --init --recursive --depth 1 \
        || git -C "$src" submodule update --quiet --init --recursive \
        || bi_die "cannot check out Surge's submodules"
    [ "$(git -C "$src" rev-parse HEAD)" = "$SURGE_COMMIT" ] || bi_die "Surge source is not at $SURGE_COMMIT"
    # make-release.sh runs git as the user who ran sudo, on their own checkout.
    if [ -n "${SUDO_UID:-}" ]; then
        chown -R "$SUDO_UID:${SUDO_GID:-$SUDO_UID}" "$src"
    fi
    bi_log "Surge source: $(du -sh "$src" | cut -f1)"
}

# ------------------------------------------------------------------- step 8
# bi_patch_sets SRC DEST: Surge's factory and third-party sets from the source
# tree into the Surge resources path (deploy-all.sh copied them from the
# private library).
bi_patch_sets() {
    local src="$1/resources/data" dest="$2" set
    mkdir -p "$dest"
    for set in patches_factory patches_3rdparty; do
        [ -d "$src/$set" ] || bi_die "Surge source has no resources/data/$set"
        cp -a --no-preserve=ownership "$src/$set" "$dest/"
    done
}

# bi_touch_mode ROOT: MPE_UI_MODE="touch" in /etc/mpe/mpe.env (build-appliance.sh
# step 5): an appliance setting, never the repo's config/mpe.env.
bi_touch_mode() {
    local env="$1/etc/mpe/mpe.env"
    mkdir -p "$1/etc/mpe"
    if grep -q '^MPE_UI_MODE=' "$env" 2>/dev/null; then
        sed -i 's|^MPE_UI_MODE=.*|MPE_UI_MODE="touch"|' "$env"
    else
        echo 'MPE_UI_MODE="touch"' >>"$env"
    fi
}

bi_step_install() {
    bi_step "8/12" "Install (offline, in the chroot)"
    echo "  8.1 install-pi5-day0-tier1.sh"
    bi_install_pi "./scripts/install-pi5-day0-tier1.sh"
    echo "  8.2 install-pi5-player-tier3.sh"
    bi_install_pi "./scripts/install-pi5-player-tier3.sh"
    echo "  8.3 patch sets from the Surge source"
    bi_patch_sets "$WORK/surge-src" "$ROOT_MNT/home/$BI_USER/surge/resources/data"
    chown -R "$BI_UID:$BI_GID" "$ROOT_MNT/home/$BI_USER/surge"
    echo "  8.4 setup-touch-pi.sh"
    bi_touch_mode "$ROOT_MNT"
    bi_install_pi "MPE_UI_MODE=touch ./scripts/setup-touch-pi.sh --platform $PLATFORM"
    echo "  8.5 native instruments"
    bi_install_pi "./scripts/build-mpe-peak-meter.sh --required && ./scripts/build-mpe-xrun-probe.sh"
    echo "  8.6 first-boot.sh"
    bi_install_root "./scripts/provision/first-boot.sh --platform $PLATFORM"
}

# ------------------------------------------------------------------- step 9
bi_step_check_runtime() {
    bi_step "9/12" "No runtime state in the root (before the seal)"
    local lines
    lines="$(bi_runtime_state "$ROOT_MNT")"
    if [ -n "$lines" ]; then
        printf '  %s\n' "$lines" >&2
        bi_die "the build wrote runtime state (above): something ran that must not"
    fi
    bi_log "credentials --root: no runtime state"
}

# ------------------------------------------------------------------ step 10
bi_step_seal() {
    bi_step "10/12" "Seal (in the chroot)"
    # shellcheck disable=SC2016  # expanded by the inner bash, from its arguments
    chroot "$ROOT_MNT" /usr/bin/env -i PATH="$BI_PATH" LANG=C.UTF-8 DEBIAN_FRONTEND=noninteractive \
        HOME=/root MPE_OFFLINE_BUILD=1 MPE_PI_USER="$BI_USER" MPE_PLATFORM="$PLATFORM" \
        bash -c 'cd "$1" && exec ./scripts/image/seal-appliance.sh --yes --no-poweroff --version "$2" --surge-commit "$3" --platform "$4" --base-image-sha256 "$5"' _ \
        "/home/$BI_USER/MPE-Module" "$VERSION" "$SURGE_COMMIT" "$PLATFORM" "$BASE_SHA"
}

# ----------------------------------------------------------------- step 9b
# bi_remove_traces ROOT: the build's own files out of the root.
bi_remove_traces() {
    local root="$1" f
    bi_resolv_restore "$root" "$WORK/resolv.conf.base"
    rm -f "$root/usr/sbin/policy-rc.d"
    [ -z "$BI_QEMU_HELPER" ] || rm -f "$root$BI_QEMU_HELPER"
    for f in "${BI_TEMP_LEFTOVERS[@]}"; do rm -f "${root:?}/$f"; done
}

# bi_trace_problems ROOT: what is left of the build in ROOT, one line each.
bi_trace_problems() {
    local root="$1" f
    bi_resolv_same "$root" "$WORK/resolv.conf.base" || echo "/etc/resolv.conf is not the base image's"
    [ ! -e "$root/usr/sbin/policy-rc.d" ] || echo "/usr/sbin/policy-rc.d is still there"
    for f in "$root"/usr/bin/qemu-*-static "$root"/usr/libexec/qemu-binfmt/*; do
        [ -e "$f" ] && echo "qemu helper left: ${f#"$root"}"
    done
    for f in "${BI_TEMP_LEFTOVERS[@]}"; do
        [ ! -e "$root/$f" ] || echo "/$f is still there"
    done
    return 0
}

# bi_initramfs_problems: each initramfs image without the mpe boot script.
bi_initramfs_problems() {
    local img list
    for img in initramfs_2712 initramfs8; do
        if ! list="$(bi_chroot_root lsinitramfs "/boot/firmware/$img" 2>/dev/null)"; then
            echo "lsinitramfs cannot read /boot/firmware/$img"
            continue
        fi
        grep -qE '(^|/)scripts/mpe$' <<<"$list" || echo "/boot/firmware/$img has no scripts/mpe"
    done
}

bi_step_traces() {
    bi_step "9b/12" "The build's traces out; resolv.conf, policy-rc.d, qemu, initramfs checked"
    bi_remove_traces "$ROOT_MNT"
    local problems
    problems="$(bi_trace_problems "$ROOT_MNT"; bi_initramfs_problems)"
    if [ -n "$problems" ]; then
        printf '  %s\n' "$problems" >&2
        bi_die "the root still carries the build's traces (above)"
    fi
    bi_log "resolv.conf is the base image's; no policy-rc.d, no qemu helper; scripts/mpe in initramfs_2712 and initramfs8"
}

# ------------------------------------------------------------------ step 11
bi_step_release() {
    bi_step "11/12" "Unmount; make-release.sh --no-sign"
    bi_umount_all
    local rc=0
    e2fsck -f -n "$ROOT_LOOP" >/dev/null 2>&1 || rc=$?
    [ "$rc" -eq 0 ] || bi_die "e2fsck finds problems in the built root (exit $rc)"
    mkdir -p "$WORK/boot"
    bi_mount -o ro "$ROOT_LOOP" "$ROOT_MNT"
    bi_mount -t vfat -o ro "$BOOT_LOOP" "$WORK/boot"
    "$BI_REPO/scripts/image/make-release.sh" --no-sign --root "$ROOT_MNT" --boot "$WORK/boot" \
        --base-list "$WORK/base-files.txt" --surge-src "$WORK/surge-src" --out "$OUT" \
        --summary "MPE release $VERSION, built offline from $COMMIT."
}

BI_STEPS=(bi_step_disk bi_step_base bi_step_mounts bi_step_user bi_step_imager bi_step_code
          bi_step_surge bi_step_install bi_step_check_runtime bi_step_seal bi_step_traces
          bi_step_release)

bi_main() {
    bi_args "$@"
    bi_preflight
    bi_install_trap
    local start s
    start=$(date +%s)
    bi_log "release $VERSION ($PLATFORM) from $COMMIT; work $WORK, out $OUT"
    for s in "${BI_STEPS[@]}"; do
        "$s"
    done
    bi_cleanup
    bi_log "done in $(( $(date +%s) - start )) s; parts in $OUT"
}

if [ "${BASH_SOURCE[0]}" = "$0" ]; then
    bi_main "$@"
fi
