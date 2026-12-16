#!/usr/bin/env bash
# Seal a freshly built appliance into a release root. Runs ON the device, as root,
# once, as the last step before the laptop captures it. One-way: the device is not
# a working mutable unit afterwards (toolchain gone, code moved, identity stripped).
#
#   sudo ./scripts/image/seal-appliance.sh --yes [--version 2026.12.14] [--build 202612141530]
#        [--hostname mpe] [--surge-commit SHA] [--skip-initramfs] [--no-poweroff]
#        [--base-image-sha256 SHA]
#        [--platform pi5]
#   ./scripts/image/seal-appliance.sh --dry-run     # prints every action, changes nothing
#
# Only on a clean Workflow D build (docs/PI4-GOLDEN-IMAGE.md), never on a unit that
# has been played: no --state capture applied, no --library-repo. Nothing private may
# reach an image, and this script only strips the paths it knows about.
#
# Steps:
#   1  preflight: a clean git checkout, a Surge binary, the boot side's installer
#   2  drop ignored files from the checkout (native/ build output stays)
#   3  build the native binaries once
#   4  pip install the Python deps as root (system-wide, not in the home directory)
#   5  move code to /opt/mpe/MPE-Module and Surge to /opt/mpe/surge (root-owned,
#      no .git, Python precompiled); ~/MPE-Module and ~/surge become symlinks
#   6  /etc/mpe/mpe.env rewritten for the /opt paths (configure-pi-paths.sh
#      --env-only), and its owned keys saved as /usr/share/mpe/mpe.env.image;
#      the release public keys (config/image/keys/*.gpg) in /usr/share/mpe/keys/
#   7  units and udev rules re-rendered for /opt (install-units.sh,
#      install-udev-rules.sh); sudoers.d paths rewritten; refuses if any file in
#      /etc, /usr/local or the crontabs still names the old checkout
#   8  /usr/lib/mpe/release.json (version, build, git sha, Surge provenance, built_by:
#      offline under MPE_OFFLINE_BUILD=1, else device; base_image_sha256: the pinned
#      base image's, from --base-image-sha256 or MPE_BASE_IMAGE_SHA256, required
#      offline and refused otherwise)
#   9  GPL payload stamped for the moved binary (install-license-payload.sh)
#  10  purge the toolchain and -dev packages, apt clean; then the package list
#      (/usr/lib/mpe/packages.txt) and its sha256 in release.json
#  11  the boot side's initramfs (scripts/image/install-initramfs.sh)
#  12  image /etc/fstab (no root or boot line) and a generic hostname
#  13  sanitize-for-clone.sh --strip-authorized-keys; the build device's
#      credentials: the Imager/cloud-init seed on the boot partition, cloud-init
#      state and logs, netplan and wpa_supplicant Wi-Fi files, cloud-config with a
#      credential key, every /etc/shadow password hash locked to '*', cloud-init
#      disabled (/etc/cloud/cloud-init.disabled)
#  14  seed /usr/share/mpe/state-template from the bind list
#  15  verify: sanitize-for-clone --verify, install-license-payload --verify, no
#      compiler, no .git, release.json readable, no build credential left
#  16  sync and power off
# Layout contract: docs/IMAGE-LAYOUT.md.
#
# Offline image build (MPE_OFFLINE_BUILD=1, scripts/lib/offline-build.sh): the seal
# runs in the image root's chroot. The platform comes from --platform (required)
# instead of /proc/device-tree/model, nothing running is stopped or restarted, and
# it never powers off. The rest of the preflight is unchanged.
#
# Test hooks: MPE_SEAL_ROOT prefixes every system path (default: empty = the real /).
# Sourcing the script defines the functions without running anything.

set -euo pipefail

_SEAL_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
_SEAL_REPO="$(cd "$_SEAL_DIR/../.." && pwd)"
# shellcheck source=SCRIPTDIR/../lib/offline-build.sh
source "$_SEAL_REPO/scripts/lib/offline-build.sh"

R="${MPE_SEAL_ROOT:-}"
# Where this script's helpers are read from. The checkout it runs from moves to
# /opt in step 5, so from then on they are read there.
SEAL_TOOLS="$_SEAL_REPO"
OPT_IN_SYSTEM=/opt/mpe
TEMPLATE_IN_SYSTEM=/usr/share/mpe/state-template
RELEASE_IN_SYSTEM=/usr/lib/mpe/release.json
PACKAGES_IN_SYSTEM=/usr/lib/mpe/packages.txt
ENV_IMAGE_IN_SYSTEM=/usr/share/mpe/mpe.env.image

DRY=false
YES=false
VERSION=""
BUILD=""
HOSTNAME_NEW="mpe"
SURGE_COMMIT_ARG=""
SKIP_INITRAMFS=false
POWEROFF=true
BASE_IMAGE_SHA256="${MPE_BASE_IMAGE_SHA256:-}"
PLATFORM=""

# Paths in the home directory that never go into the state template, as tar
# --anchored patterns relative to the home directory. Secrets, history, caches,
# build trees, user pip packages, private content.
SEAL_HOME_EXCLUDES=(
    ./.ssh ./.gnupg ./.git-credentials ./.gitconfig ./.config/gh
    ./.bash_history ./.zsh_history ./.python_history ./.lesshst ./.viminfo ./.wget-hsts
    ./.sudo_as_admin_successful ./.cache ./.local/lib ./.local/bin ./.local/state
    ./src ./surge-src ./MPE-Library ./MPE-Personal ./mpe-assets
    "./Documents/Surge XT/Patches/*" "./.mpe_clock_*.json" "*.tmp"
    "./.mpe/state/logs/*"
)
# Bind targets that are per-device identity: an empty directory in the template.
SEAL_EMPTY_TARGETS=(/etc/NetworkManager/system-connections /var/lib/tailscale /etc/ssh)

_die() { echo "seal-appliance: REFUSED — $*" >&2; exit 1; }
_step() { echo ""; echo "[$1/16] $2"; }

_run() {
    if [ "$DRY" = true ]; then
        echo "  would: $*"
    else
        "$@"
    fi
}

# _write FILE [MODE]: stdin to FILE (atomic rename). Dry run prints it instead.
_write() {
    local file="$1" mode="${2:-644}" tmp
    if [ "$DRY" = true ]; then
        echo "  would write $file:"
        sed 's/^/      | /' | head -20
        return 0
    fi
    mkdir -p "$(dirname "$file")"
    tmp="$(mktemp "$(dirname "$file")/.seal.XXXXXX")"
    cat >"$tmp"
    chmod "$mode" "$tmp"
    mv -f "$tmp" "$file"
}

# seal_binds USER: the bind list, "SOURCE TARGET TYPE WHEN" per line, from the same
# parser setup-state-partition.sh uses (in a subshell: it sets its own globals).
seal_binds() {
    bash -c 'source "$1" && state_binds_read "$2" "$3"' _ \
        "$SEAL_TOOLS/scripts/state/setup-state-partition.sh" \
        "${MPE_STATE_BINDS_LIST:-$SEAL_TOOLS/config/platform/state-binds.list}" "$1"
}

# seal_firstboot_units: Raspberry Pi OS first-boot units (one per line). Host keys
# are mpe-state-hostkeys.service's job and the resize is mpe-state-grow's (2.2).
seal_firstboot_units() {
    python3 -I "$SEAL_TOOLS/scripts/image/mpe_release.py" firstboot-units
}

# seal_mask_firstboot SYSROOT: mask each first-boot unit (a /dev/null link in
# /etc/systemd/system overrides any enablement) and drop its /etc wants links.
seal_mask_firstboot() {
    local sysroot="$1" unit
    mkdir -p "$sysroot/etc/systemd/system"
    while read -r unit; do
        [ -n "$unit" ] || continue
        rm -f "$sysroot"/etc/systemd/system/*.wants/"$unit"
        ln -sfn /dev/null "$sysroot/etc/systemd/system/$unit"
    done < <(seal_firstboot_units)
}

# seal_mount_points SYSROOT USER: every bind target exists in the root (empty
# directory, or empty file for a file bind) so the image has its mount point.
seal_mount_points() {
    local sysroot="$1" user="$2" _src tgt typ _when
    while read -r _src tgt typ _when; do
        [ -n "$tgt" ] || continue
        case "$typ" in
            dir | hostkeys) mkdir -p "$sysroot$tgt" ;;
            file) mkdir -p "$(dirname "$sysroot$tgt")"; [ -e "$sysroot$tgt" ] || : >"$sysroot$tgt" ;;
        esac
    done < <(seal_binds "$user")
}

# seal_copy_tree SRC DEST [tar exclude args...]: copy SRC's contents into DEST,
# ownership, modes, links and xattrs kept.
seal_copy_tree() {
    local src="$1" dest="$2"
    shift 2
    mkdir -p "$dest"
    [ -d "$src" ] || return 0
    tar -C "$src" --anchored "$@" --xattrs --acls --numeric-owner -cf - . \
        | tar -C "$dest" --xattrs --acls --numeric-owner -xpf -
}

# seal_seed_template SYSROOT DEST USER HOSTNAME: lay DEST out like /state, from the
# bind list: the home directory without SEAL_HOME_EXCLUDES, per-device identity
# empty, machine-id empty, a generic hostname, the boot fragment.
seal_seed_template() {
    local sysroot="$1" dest="$2" user="$3" host="$4"
    local src tgt typ _when rel ex args=() empty frag
    for ex in "${SEAL_HOME_EXCLUDES[@]}"; do args+=("--exclude=$ex"); done
    while read -r src tgt typ _when; do
        [ -n "$src" ] || continue
        rel="${src#/state/}"
        empty=false
        for ex in "${SEAL_EMPTY_TARGETS[@]}"; do [ "$tgt" = "$ex" ] && empty=true; done
        case "$typ" in
            dir)
                if [ "$empty" = true ]; then
                    mkdir -p "$dest/$rel"
                elif [ "$tgt" = "/home/$user" ]; then
                    seal_copy_tree "$sysroot$tgt" "$dest/$rel" "${args[@]}"
                elif [ "$tgt" = /etc/mpe ]; then
                    # mpe.env only: its .pre-library/.bak copies and a pending
                    # change belong to the build device.
                    mkdir -p "$dest/$rel"
                    [ -f "$sysroot/etc/mpe/mpe.env" ] && cp -a "$sysroot/etc/mpe/mpe.env" "$dest/$rel/"
                else
                    seal_copy_tree "$sysroot$tgt" "$dest/$rel" --exclude=./first-boot.stamp
                fi
                ;;
            file)
                mkdir -p "$(dirname "$dest/$rel")"
                case "$tgt" in
                    /etc/machine-id) : >"$dest/$rel" ;;
                    /etc/hostname) printf '%s\n' "$host" >"$dest/$rel" ;;
                    *) [ -f "$sysroot$tgt" ] && cp -a "$sysroot$tgt" "$dest/$rel" ;;
                esac
                chmod 644 "$dest/$rel"
                ;;
            hostkeys)
                mkdir -p "$dest/$rel"
                chmod 755 "$dest/$rel"
                ;;
        esac
    done < <(seal_binds "$user")
    for frag in "$sysroot/boot/firmware/mpe-device.txt" "$sysroot/boot/mpe-device.txt"; do
        if [ -f "$frag" ]; then
            mkdir -p "$dest/boot"
            cp "$frag" "$dest/boot/mpe-device.txt"
            chmod 644 "$dest/boot/mpe-device.txt"
            break
        fi
    done
}

# seal_boot_dirs SYSROOT: the boot partition's mount point(s), as --boot arguments.
seal_boot_dirs() {
    if [ -d "$1/boot/firmware" ]; then printf -- '--boot\n%s\n' "$1/boot/firmware"; fi
}

# seal_credential_problems SYSROOT: every build device credential still present,
# one line each (the same check make-release.sh refuses on). Exit 1 if any.
seal_credential_problems() {
    local sysroot="${1:-/}" boots=()
    mapfile -t boots < <(seal_boot_dirs "$1")
    python3 -I "$SEAL_TOOLS/scripts/image/mpe_release.py" credentials --root "$sysroot" "${boots[@]}"
}

# seal_strip_credentials SYSROOT USER: remove what Raspberry Pi Imager and
# cloud-init left on the build device (Wi-Fi PSK, password hash, SSH keys, in the
# boot seed, cloud-init's copies of it, netplan, logs), lock every password hash
# in the shadow files, and switch cloud-init off. The list is mpe_release.py's
# (credentials --files), the one make-release.sh checks.
#
# cloud-init is disabled with its marker file rather than purged: the generator
# checks /etc/cloud/cloud-init.disabled before any stage runs (verified on a Pi 5
# by apply-appliance-hygiene.sh, Documents/DECISIONS.md), it removes no package,
# and it is one file make-release can check. Left on, cloud-init would find a new
# instance on every boot of the read-only root and run its per-instance modules
# again, host key regeneration included. The flashed unit's SSH access does not
# come from cloud-init: ssh.service stays enabled in the root, host keys are made
# on /state by mpe-state-hostkeys.service, and the operator's public key is put
# on /state by make-flash-image.sh --authorized-keys. With every hash locked,
# key login is the only login.
seal_strip_credentials() {
    local sysroot="${1:-/}" user="$2" f out boots=() files=()
    mapfile -t boots < <(seal_boot_dirs "$1")
    out="$(python3 -I "$SEAL_TOOLS/scripts/image/mpe_release.py" credentials --root "$sysroot" \
        "${boots[@]}" --files)" || _die "could not list the build device's credentials"
    [ -z "$out" ] || mapfile -t files <<<"$out"
    for f in "${files[@]}"; do
        _run rm -rf -- "$f"
    done
    [ "${#files[@]}" -gt 0 ] || echo "  no Imager seed, cloud-init state, netplan or Wi-Fi files"
    if [ "$DRY" = true ]; then
        out="$(python3 -I "$SEAL_TOOLS/scripts/image/mpe_release.py" lock-shadow --root "$sysroot" \
            --dry-run 2>&1)" || out="(shadow files not readable: run as root to see them)"
        [ -z "$out" ] || printf '%s\n' "$out" | sed 's/^/  would lock password: /'
        echo "  would write /etc/cloud/cloud-init.disabled"
    else
        out="$(python3 -I "$SEAL_TOOLS/scripts/image/mpe_release.py" lock-shadow --root "$sysroot")" \
            || _die "could not lock the password hashes in the shadow files"
        [ -z "$out" ] || printf '%s\n' "$out" | sed 's/^/  password locked: /'
        mkdir -p "$sysroot/etc/cloud"
        : >"$sysroot/etc/cloud/cloud-init.disabled"
        chmod 644 "$sysroot/etc/cloud/cloud-init.disabled"
    fi
    # Key login only from here on: without a NOPASSWD rule the operator cannot sudo.
    if [ -n "$user" ] && ! grep -rqsE "^[[:space:]]*${user}[[:space:]].*NOPASSWD:[[:space:]]*ALL[[:space:]]*\$" \
        "$sysroot/etc/sudoers" "$sysroot/etc/sudoers.d"; then
        echo "  WARN: no '$user ... NOPASSWD: ALL' sudoers rule: with the password locked, $user cannot sudo"
    fi
}

# seal_install_keys SRC_DIR: the release public keys (*.gpg) into $R/usr/share/mpe/keys/.
# Refuses when SRC_DIR holds none: an image with no key verifies no update.
seal_install_keys() {
    local src="$1" k n=0
    install -d -m 755 "$R/usr/share/mpe/keys"
    for k in "$src"/*.gpg; do
        [ -f "$k" ] || continue
        install -m 644 "$k" "$R/usr/share/mpe/keys/${k##*/}"
        n=$((n + 1))
    done
    [ "$n" -gt 0 ] || _die "no release keys in $src"
}

# seal_owned_env RENDERED_ENV: the owned-key block of a configure-pi-paths.sh
# rendering (everything before the "Carried forward" section).
seal_owned_env() {
    awk '/^# Carried forward/ { exit } { print }' "$1" | sed -e :a -e '/^\n*$/{$d;N;ba' -e '}'
}

# seal_elf_files DIR...: regular files under DIR that are ELF binaries or libraries.
seal_elf_files() {
    local f
    find "$@" -type f \( -perm -u+x -o -name '*.so' -o -name '*.so.*' \) -print0 2>/dev/null \
        | while IFS= read -r -d '' f; do
            [ "$(head -c4 "$f" 2>/dev/null | od -An -c | tr -d ' ')" = '177ELF' ] && printf '%s\n' "$f"
        done
}

# seal_ldd_missing FILE...: "FILE: lib" for every shared library that does not resolve.
seal_ldd_missing() {
    local f
    for f in "$@"; do
        ldd "$f" 2>/dev/null | awk -v f="$f" '/not found/ { print f ": " $1 }'
    done
}

# The purge's toolchain names; every installed -dev package is added to them.
SEAL_TOOLCHAIN=(build-essential cmake gcc g++ make pkg-config)

# seal_protected_packages: packages installed by name (apt-mark showmanual), less
# the toolchain and the -dev packages the purge is meant to take. A purge that
# would remove one of these takes something the appliance asked for.
seal_protected_packages() {
    "${SEAL_APT_MARK:-apt-mark}" showmanual 2>/dev/null \
        | grep -v -e '-dev$' | grep -vxF -f <(printf '%s\n' "${SEAL_TOOLCHAIN[@]}") || true
}

# seal_purge_removes PKG...: every package `apt-get purge PKG...` would remove
# (simulated: apt-get -s prints a Purg or Remv line for each).
seal_purge_removes() {
    "${SEAL_APT_GET:-apt-get}" -s purge "$@" 2>/dev/null | awk '$1 == "Purg" || $1 == "Remv" { print $2 }'
}

# seal_dev_purge_list PROTECTED_FILE DEV...: the -dev packages that are safe to
# purge, one per line. A -dev package whose purge would remove a protected one
# stays, with a note on stderr. On trixie python3-numpy depends on
# python3-numpy-dev, so purging every -dev took numpy and with it python3-pygame:
# the first sealed image had no touch UI.
seal_dev_purge_list() {
    local protected="$1" pkg hit
    shift
    for pkg in "$@"; do
        hit="$(seal_purge_removes "$pkg" | grep -xF -f "$protected" | tr '\n' ' ' || true)"
        if [ -n "$hit" ]; then
            echo "  keeping $pkg: purging it would remove ${hit% }" >&2
            continue
        fi
        echo "$pkg"
    done
}

# seal_runtime_packages FILE...: the packages that own the shared libraries FILE
# links against. They are marked manual before the -dev purge, so autoremove
# cannot take a library Surge or a native binary needs at run time.
seal_runtime_packages() {
    local f lib
    for f in "$@"; do
        ldd "$f" 2>/dev/null | awk '$2 == "=>" && $3 ~ /^\// { print $3 }'
    done | sort -u | while read -r lib; do
        dpkg -S "$(readlink -f "$lib")" 2>/dev/null || dpkg -S "$lib" 2>/dev/null \
            || dpkg -S "/usr$lib" 2>/dev/null || true
    done | cut -d: -f1 | sort -u
}

# seal_old_path_refs OLD...: files under /etc, /usr/local and the crontabs that
# still name OLD (the checkout or Surge before the move).
seal_old_path_refs() {
    local d pat=()
    for d in "$@"; do pat+=(-e "$d"); done
    # /etc/mpe is per-device state (its backups name the old paths); it is not image content.
    for d in "$R/etc" "$R/usr/local" "$R/var/spool/cron"; do
        [ -d "$d" ] || continue
        grep -rlsIF --exclude-dir=mpe "${pat[@]}" "$d" 2>/dev/null || true
    done
}

# seal_built_by: how this root was built, for release.json. make-release.sh
# refuses anything but offline (docs/IMAGE-LAYOUT.md, "release.json").
seal_built_by() {
    if [ "${MPE_OFFLINE_BUILD:-0}" = 1 ]; then echo offline; else echo device; fi
}

seal_is_sha256() {
    [ "${#1}" -eq 64 ] && case "$1" in *[!0-9a-f]*) return 1 ;; esac
}

# seal_record_packages SYSROOT: the installed package list (mpe_release.py
# package-list, the same reader make-release.sh checks it with) into
# PACKAGES_IN_SYSTEM, and its sha256 into release.json's package_list_sha256.
seal_record_packages() {
    local sysroot="${1:-}" list
    list="$(python3 -I "$SEAL_TOOLS/scripts/image/mpe_release.py" package-list --root "${sysroot:-/}")" \
        || return 1
    printf '%s\n' "$list" | _write "$sysroot$PACKAGES_IN_SYSTEM"
    python3 -I - "$sysroot$RELEASE_IN_SYSTEM" "$sysroot$PACKAGES_IN_SYSTEM" <<'PY' || return 1
import hashlib, json, os, sys
rj, pl = sys.argv[1:3]
release = json.load(open(rj, encoding="utf-8"))
release["package_list_sha256"] = hashlib.sha256(open(pl, "rb").read()).hexdigest()
tmp = rj + ".seal-tmp"
with open(tmp, "w", encoding="utf-8") as f:
    f.write(json.dumps(release, indent=2, sort_keys=True) + "\n")
os.chmod(tmp, 0o644)
os.replace(tmp, rj)
PY
    echo "  package list: $(wc -l <"$sysroot$PACKAGES_IN_SYSTEM") packages, sha256 in release.json"
}

_seal_main() {
    while [ $# -gt 0 ]; do
        case "$1" in
            --dry-run) DRY=true; shift ;;
            --yes) YES=true; shift ;;
            --version) VERSION="${2:?}"; shift 2 ;;
            --build) BUILD="${2:?}"; shift 2 ;;
            --hostname) HOSTNAME_NEW="${2:?}"; shift 2 ;;
            --surge-commit) SURGE_COMMIT_ARG="${2:?}"; shift 2 ;;
            --skip-initramfs) SKIP_INITRAMFS=true; shift ;;
            --no-poweroff) POWEROFF=false; shift ;;
            --base-image-sha256) BASE_IMAGE_SHA256="${2:?}"; shift 2 ;;
            --platform) PLATFORM="${2:?}"; shift 2 ;;
            -h | --help) sed -n '2,54p' "$0"; exit 0 ;;
            *) echo "Unknown option: $1" >&2; exit 2 ;;
        esac
    done

    if [ "$DRY" = false ]; then
        [ "$(id -u)" -eq 0 ] || _die "run as root (sudo), or use --dry-run"
        [ "$YES" = true ] || _die "sealing is one-way; pass --yes (or --dry-run to see the plan)"
    fi
    [ -n "$VERSION" ] || VERSION="$(date -u +%Y.%m.%d)"
    # UTC to the second: the trial and rollback match slots and results by build,
    # so two releases must never share one (two CI runs in one minute did).
    [ -n "$BUILD" ] || BUILD="$(date -u +%Y%m%d%H%M%S)"
    case "$VERSION" in
        20[0-9][0-9].[0-9][0-9].[0-9][0-9] | 20[0-9][0-9].[0-9][0-9].[0-9][0-9].[0-9]*) ;;
        *) _die "--version must be CalVer YYYY.MM.DD[.N], got $VERSION" ;;
    esac
    case "$BUILD" in '' | *[!0-9]*) _die "--build must be an integer, got $BUILD" ;; esac
    case "$HOSTNAME_NEW" in '' | *[!a-z0-9-]*) _die "--hostname must be lowercase letters, digits and -" ;; esac
    local built_by
    built_by="$(seal_built_by)"
    if [ "$built_by" = offline ]; then
        seal_is_sha256 "$BASE_IMAGE_SHA256" \
            || _die "an offline build needs --base-image-sha256 (64 lowercase hex), got '$BASE_IMAGE_SHA256'"
    elif [ -n "$BASE_IMAGE_SHA256" ]; then
        _die "--base-image-sha256 is for offline builds (MPE_OFFLINE_BUILD=1): a booted device was not built from a pinned image"
    fi

    # ---------------------------------------------------------------- 1
    _step 1 "Preflight"
    local user home src_repo src_surge env_file
    env_file="$R/etc/mpe/mpe.env"
    # shellcheck source=../lib/appliance-user.sh
    source "$_SEAL_REPO/scripts/lib/appliance-user.sh"
    user="$(MPE_APPLIANCE_ENV_FILE="$env_file" mpe_appliance_user)" || _die "no appliance user"
    home="$R/home/$user"
    [ -d "$home" ] || _die "$home does not exist"
    _envv() { { grep -E "^$1=" "$env_file" 2>/dev/null || true; } | tail -1 | cut -d= -f2- | tr -d "\"'"; }
    src_repo="$R$(_envv MPE_MODULE_REPO)"
    [ "$src_repo" != "$R" ] || src_repo="$home/MPE-Module"
    src_surge="$R$(_envv MPE_SURGE_ROOT)"
    [ "$src_surge" != "$R" ] || src_surge="$home/surge"
    local dest_repo="$R$OPT_IN_SYSTEM/MPE-Module" dest_surge="$R$OPT_IN_SYSTEM/surge"
    [ ! -e "$R$RELEASE_IN_SYSTEM" ] || _die "already sealed ($RELEASE_IN_SYSTEM exists)"
    [ ! -e "$dest_repo" ] || _die "$OPT_IN_SYSTEM/MPE-Module already exists"
    if mpe_offline; then
        # The build host's device tree is not the target's: the platform is given.
        [ "$PLATFORM" = pi5 ] || _die "offline build: pass --platform pi5 (got '${PLATFORM:-none}')"
        POWEROFF=false
    elif [ -n "$PLATFORM" ]; then
        [ "$PLATFORM" = pi5 ] || _die "--platform must be pi5 (got $PLATFORM)"
    elif [ -z "$R" ] && ! grep -qa "Raspberry Pi 5" /proc/device-tree/model 2>/dev/null; then
        [ "$DRY" = true ] && echo "  WARN: not a Raspberry Pi 5" || _die "not a Raspberry Pi 5"
    fi
    [ -d "$src_repo/.git" ] || _die "$src_repo is not a git checkout"
    if [ -z "$R" ] && [ "$(realpath "$src_repo")" != "$(realpath "$_SEAL_REPO")" ]; then
        _die "run the seal script from the checkout being sealed ($src_repo), not $_SEAL_REPO"
    fi
    # Root reading the user's checkout: git refuses it as "dubious ownership"
    # unless told this one directory is safe. A refused status prints nothing,
    # which would read as clean, so its exit status is checked.
    _git() { git -c safe.directory="$src_repo" -C "$src_repo" "$@"; }
    local git_status git_sha
    git_status="$(_git status --porcelain)" || _die "git status failed in $src_repo"
    [ -z "$git_status" ] || _die "$src_repo has uncommitted or untracked changes: an image comes from a commit"
    git_sha="$(_git rev-parse HEAD)" || _die "git rev-parse failed in $src_repo"
    local surge_cli="$src_surge/build/surge_xt_products/surge-xt-cli"
    [ -x "$surge_cli" ] || _die "no Surge binary at $surge_cli"
    local initramfs_installer="$src_repo/scripts/image/install-initramfs.sh"
    if [ "$SKIP_INITRAMFS" = false ] && [ ! -x "$initramfs_installer" ]; then
        _die "no scripts/image/install-initramfs.sh (the boot=mpe side); --skip-initramfs to seal without it"
    fi
    echo "  user $user, checkout $src_repo at $git_sha"
    echo "  release $VERSION build $BUILD, hostname $HOSTNAME_NEW"

    # ---------------------------------------------------------------- 2
    _step 2 "Drop ignored files from the checkout (native/ stays)"
    local f
    while IFS= read -r f; do
        [ -n "$f" ] || continue
        case "$f" in native/*) continue ;; esac
        _run rm -rf "${src_repo:?}/$f"
    done < <(_git ls-files --others --ignored --exclude-standard --directory)

    # ---------------------------------------------------------------- 3
    _step 3 "Build the native binaries once"
    _run "$src_repo/scripts/build-mpe-peak-meter.sh" --required
    _run "$src_repo/scripts/build-mpe-fx-host.sh" --required
    _run "$src_repo/scripts/build-mpe-live-monitor.sh" --required
    _run "$src_repo/scripts/build-mpe-xrun-probe.sh"

    # ---------------------------------------------------------------- 4
    _step 4 "Python deps as root (system-wide)"
    # python-rtmidi comes from apt on Pi 5 (install-pi5-player-tier3.sh).
    grep -v '^python-rtmidi' "$src_repo/requirements.txt" | grep -v '^#' | grep -v '^[[:space:]]*$' \
        | _write "$R/root/.mpe-seal-requirements.txt"
    _run pip3 install --break-system-packages --no-cache-dir -r "$R/root/.mpe-seal-requirements.txt"
    _run rm -f "$R/root/.mpe-seal-requirements.txt"

    # ---------------------------------------------------------------- 5
    _step 5 "Code to $OPT_IN_SYSTEM (root-owned, no .git, precompiled)"
    _run mkdir -p "$R$OPT_IN_SYSTEM"
    _run mv "$src_repo" "$dest_repo"
    _run mv "$src_surge" "$dest_surge"
    _run rm -rf "$dest_repo/.git"
    _run chown -R root:root "$dest_repo" "$dest_surge"
    _run chmod -R go-w "$dest_repo" "$dest_surge"
    _run python3 -m compileall -q -f "$dest_repo"
    _run ln -sfn "$OPT_IN_SYSTEM/MPE-Module" "$home/MPE-Module"
    _run ln -sfn "$OPT_IN_SYSTEM/surge" "$home/surge"
    _run chown -h "$user:" "$home/MPE-Module" "$home/surge"
    # Nothing moves in a dry run: the helpers stay where this script is.
    [ "$DRY" = true ] || SEAL_TOOLS="$dest_repo"
    local repo="$SEAL_TOOLS"

    # ---------------------------------------------------------------- 6
    _step 6 "/etc/mpe/mpe.env for the /opt paths; $ENV_IMAGE_IN_SYSTEM"
    local tmp_env
    tmp_env="$(mktemp)"
    { grep -vE '^(MPE_MODULE_REPO|MPE_SURGE_ROOT)=' "$env_file" || true
      echo "MPE_MODULE_REPO=$OPT_IN_SYSTEM/MPE-Module"
      echo "MPE_SURGE_ROOT=$OPT_IN_SYSTEM/surge"; } >"$tmp_env"
    _run env MPE_ENV_FILE="$tmp_env" MPE_APPLIANCE_ENV_FILE="$env_file" HOME="/home/$user" \
        "$repo/scripts/configure-pi-paths.sh" --local --env-only
    if [ "$DRY" = false ]; then
        seal_owned_env "$env_file" | _write "$R$ENV_IMAGE_IN_SYSTEM"
    else
        echo "  would write $ENV_IMAGE_IN_SYSTEM: the owned keys of the rewritten mpe.env"
    fi
    rm -f "$tmp_env"
    if [ "$DRY" = false ]; then
        seal_install_keys "$repo/config/image/keys"
    else
        echo "  would copy config/image/keys/*.gpg to /usr/share/mpe/keys/"
    fi

    # ---------------------------------------------------------------- 7
    _step 7 "Units and udev rules for $OPT_IN_SYSTEM"
    _run env MPE_PI_USER="$user" MPE_MODULE_REPO="$OPT_IN_SYSTEM/MPE-Module" "$repo/scripts/install-units.sh"
    _run env MPE_PI_USER="$user" MPE_MODULE_REPO="$OPT_IN_SYSTEM/MPE-Module" "$repo/scripts/install-udev-rules.sh"
    local old_repo="${src_repo#"$R"}" old_surge="${src_surge#"$R"}" s
    for s in "$R"/etc/sudoers.d/*; do
        [ -f "$s" ] || continue
        grep -qF -e "$old_repo" -e "$old_surge" "$s" || continue
        echo "  sudoers: $s names the old checkout; rewriting"
        if [ "$DRY" = false ]; then
            sed -e "s|$old_repo|$OPT_IN_SYSTEM/MPE-Module|g" -e "s|$old_surge|$OPT_IN_SYSTEM/surge|g" "$s" >"$s.seal"
            visudo -cf "$s.seal" >/dev/null || { rm -f "$s.seal"; _die "rewritten $s does not parse"; }
            chmod 440 "$s.seal"
            mv -f "$s.seal" "$s"
        fi
    done
    if [ "$DRY" = false ]; then
        local left
        left="$(seal_old_path_refs "$old_repo" "$old_surge")"
        [ -z "$left" ] || { echo "$left" >&2; _die "these files still name $old_repo or $old_surge"; }
    else
        echo "  would check /etc, /usr/local and crontabs for $old_repo and $old_surge"
    fi

    # ---------------------------------------------------------------- 8
    _step 8 "$RELEASE_IN_SYSTEM"
    local prov surge_commit
    # shellcheck source=../lib/surge-build-provenance.sh
    source "$SEAL_TOOLS/scripts/lib/surge-build-provenance.sh"
    local cli_now="$dest_surge/build/surge_xt_products/surge-xt-cli"
    [ "$DRY" = true ] && cli_now="$surge_cli"
    prov="$(mpe_surge_provenance_json "$cli_now")"
    surge_commit="$(python3 -I -c 'import json,sys; print(json.loads(sys.argv[1]).get("surge_commit",""))' "$prov")"
    if [ -n "$SURGE_COMMIT_ARG" ]; then
        surge_commit="$SURGE_COMMIT_ARG"
    fi
    case "$surge_commit" in
        [0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f]*) ;;
        *) _die "cannot tell which Surge commit the binary is ('$surge_commit'); pass --surge-commit SHA" ;;
    esac
    case "$surge_commit" in *[!0-9a-f]*) _die "--surge-commit must be hex, got $surge_commit" ;; esac
    python3 -I - "$VERSION" "$BUILD" "$git_sha" "$prov" "$surge_commit" "$built_by" "$BASE_IMAGE_SHA256" \
        <<'PY' | _write "$R$RELEASE_IN_SYSTEM"
import json, sys, time
version, build, sha, prov, commit, built_by, base_sha = sys.argv[1:8]
surge = json.loads(prov)
surge["surge_commit"] = commit
# package_list_sha256 is filled in after the purge (step 10), when the list is final.
print(json.dumps({"schema": 1, "version": version, "build": int(build), "git_sha": sha,
                  "platform": "pi5", "built_by": built_by, "base_image_sha256": base_sha,
                  "package_list_sha256": "",
                  "sealed_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                  "surge": surge}, indent=2, sort_keys=True))
PY

    # ---------------------------------------------------------------- 9
    _step 9 "GPL payload for the moved binary"
    _run env SURGE_CLI="$OPT_IN_SYSTEM/surge/build/surge_xt_products/surge-xt-cli" \
        "$repo/scripts/install-license-payload.sh"

    # ---------------------------------------------------------------- 10
    _step 10 "Purge the toolchain and -dev packages"
    local dev_pkgs=()
    if command -v dpkg-query >/dev/null 2>&1; then
        mapfile -t dev_pkgs < <(dpkg-query -W -f='${Package}\t${Status}\n' 2>/dev/null \
            | awk -F'\t' '$2 ~ / installed$/ && $1 ~ /-dev$/ { print $1 }')
    fi
    local elfs=() keep=()
    if [ "$DRY" = false ]; then
        mapfile -t elfs < <(seal_elf_files "$dest_repo/native" "$dest_surge/build" \
            "$R"/usr/local/lib/python3*)
        mapfile -t keep < <(seal_runtime_packages "${elfs[@]}")
        echo "  shipped binaries: ${#elfs[@]}; their runtime packages, kept: ${keep[*]:-none}"
        [ "${#keep[@]}" -eq 0 ] || apt-mark manual "${keep[@]}" >/dev/null
    else
        echo "  would mark manual the packages owning the libraries Surge and native/ link against"
    fi
    if [ "$DRY" = false ]; then
        local protected safe=() lost
        protected="$(mktemp)"
        seal_protected_packages >"$protected"
        mapfile -t safe < <(seal_dev_purge_list "$protected" "${dev_pkgs[@]}")
        lost="$(seal_purge_removes "${SEAL_TOOLCHAIN[@]}" "${safe[@]}" | grep -xF -f "$protected" || true)"
        rm -f "$protected"
        [ -z "$lost" ] || { echo "$lost" >&2; _die "the purge would remove packages installed by name (above)"; }
        dev_pkgs=("${safe[@]}")
    else
        echo "  would keep any -dev package whose purge removes a package installed by name"
    fi
    _run env DEBIAN_FRONTEND=noninteractive apt-get purge -y \
        "${SEAL_TOOLCHAIN[@]}" "${dev_pkgs[@]}"
    _run env DEBIAN_FRONTEND=noninteractive apt-get autoremove --purge -y
    _run apt-get clean
    if [ "$DRY" = false ] && [ "${#elfs[@]}" -gt 0 ]; then
        local missing
        missing="$(seal_ldd_missing "${elfs[@]}")"
        [ -z "$missing" ] || { echo "$missing" >&2; _die "the purge took a library a shipped binary needs"; }
    fi
    if [ "$DRY" = true ]; then
        echo "  would write $PACKAGES_IN_SYSTEM (dpkg-query) and its sha256 into $RELEASE_IN_SYSTEM"
    else
        seal_record_packages "$R" || _die "could not record the package list"
    fi

    # ---------------------------------------------------------------- 11
    _step 11 "initramfs boot=mpe (the boot side)"
    if [ "$SKIP_INITRAMFS" = true ]; then
        echo "  skipped (--skip-initramfs): this root will NOT boot in the A/B layout"
    else
        _run "$repo/scripts/image/install-initramfs.sh"
    fi

    # ---------------------------------------------------------------- 12
    _step 12 "Image /etc/fstab, hostname $HOSTNAME_NEW, Pi OS first-boot units off"
    if [ "$DRY" = true ]; then
        echo "  would mask: $(seal_firstboot_units | tr '\n' ' ')"
    else
        seal_mask_firstboot "$R"
    fi
    _write "$R/etc/fstab" <<'EOF'
# MPE A/B image. The initramfs (boot=mpe) mounts the root, /state and its binds,
# and the slot's boot partition on /boot/firmware read-only. Nothing else belongs here.
# Layout: docs/IMAGE-LAYOUT.md in MPE-Module.
proc /proc proc defaults 0 0
EOF
    printf '%s\n' "$HOSTNAME_NEW" | _write "$R/etc/hostname"
    if [ -f "$R/etc/hosts" ]; then
        if [ "$DRY" = true ]; then
            echo "  would set the 127.0.1.1 line of /etc/hosts to $HOSTNAME_NEW"
        else
            sed -i "s/^127\.0\.1\.1[[:space:]].*/127.0.1.1\t$HOSTNAME_NEW/" "$R/etc/hosts"
        fi
    fi

    # ---------------------------------------------------------------- 13
    _step 13 "Strip per-device identity and the build device's credentials"
    if [ "$DRY" = true ]; then
        echo "  would run: sanitize-for-clone.sh --strip-authorized-keys (machine-id, SSH host keys,"
        echo "             authorized_keys, Tailscale, Wi-Fi profiles, shell history, first-boot stamp)"
    else
        "$repo/scripts/provision/sanitize-for-clone.sh" --strip-authorized-keys
    fi
    seal_strip_credentials "$R" "$user"

    # ---------------------------------------------------------------- 14
    _step 14 "State template at $TEMPLATE_IN_SYSTEM"
    if [ "$DRY" = true ]; then
        echo "  would seed $TEMPLATE_IN_SYSTEM from the bind list (home without: ${SEAL_HOME_EXCLUDES[*]})"
    else
        # R is empty on a real seal (the real /): guard the path, never R.
        rm -rf -- "$R${TEMPLATE_IN_SYSTEM:?}"
        seal_seed_template "$R" "$R$TEMPLATE_IN_SYSTEM" "$user" "$HOSTNAME_NEW"
        cp "$env_file" "$R$TEMPLATE_IN_SYSTEM/etc/mpe/mpe.env"
        seal_mount_points "$R" "$user"
    fi

    # ---------------------------------------------------------------- 15
    _step 15 "Verify"
    if [ "$DRY" = true ]; then
        echo "  would run: sanitize-for-clone.sh --verify, install-license-payload.sh --verify"
        echo "  would check: no compiler, no .git in $OPT_IN_SYSTEM/MPE-Module, release.json readable,"
        echo "               no build device credential (mpe_release.py credentials)"
    else
        "$repo/scripts/provision/sanitize-for-clone.sh" --verify
        SURGE_CLI="$OPT_IN_SYSTEM/surge/build/surge_xt_products/surge-xt-cli" \
            "$repo/scripts/install-license-payload.sh" --verify
        local cc
        for cc in gcc cc g++ cmake; do
            ! command -v "$cc" >/dev/null 2>&1 || _die "$cc is still installed"
        done
        [ ! -e "$dest_repo/.git" ] || _die "$dest_repo/.git still exists"
        local creds
        creds="$(seal_credential_problems "$R")" || { echo "$creds" >&2; _die "build device credentials left (above)"; }
        local unit
        while read -r unit; do
            [ "$(readlink "$R/etc/systemd/system/$unit")" = /dev/null ] || _die "$unit is not masked"
        done < <(seal_firstboot_units)
        [ -f "$R/usr/share/mpe/boot/cmdline.mpe" ] && [ -f "$R/usr/share/mpe/boot/config.txt.mpe" ] \
            || [ "$SKIP_INITRAMFS" = true ] || _die "no /usr/share/mpe/boot/{cmdline.mpe,config.txt.mpe} (boot side)"
        MPE_RELEASE_JSON="$R$RELEASE_IN_SYSTEM" bash -c \
            'source "$1"; v="$(mpe_release_field "$MPE_RELEASE_JSON" version)"; [ -n "$v" ]' _ \
            "$repo/scripts/lib/units-health.sh" || _die "release.json does not read back"
        echo "  sealed: release $VERSION build $BUILD"
    fi

    # ---------------------------------------------------------------- 16
    _step 16 "Power off"
    _run sync
    if [ "$POWEROFF" = true ]; then
        echo "  Capture next, on the laptop: docs/PI4-GOLDEN-IMAGE.md Workflow E."
        if [ "$DRY" = true ]; then _run systemctl poweroff; else mpe_sctl poweroff; fi
    else
        if mpe_offline; then
            echo "  offline build: nothing to power off"
        else
            echo "  --no-poweroff: power it off yourself before capture"
        fi
    fi
}

if [ "${BASH_SOURCE[0]}" = "$0" ]; then
    _seal_main "$@"
fi
