#!/usr/bin/env bash
# Build a release from a sealed appliance root: signed (.mpeu) on the laptop, or
# the unsigned loose parts with --no-sign (CI; scripts/image/sign-release.sh then
# checks, signs and packs them on the laptop).
#
#   sudo ./scripts/image/make-release.sh \
#       --root /mnt/mpe-root --boot /mnt/mpe-boot --base-list base-files.txt \
#       --surge-src ~/src/surge --key KEYID --out ~/mpe-releases \
#       [--denylist ~/private/mpe-denylist.txt] [--summary "One or two sentences."] \
#       [--min-bootloader VERSION] [--gnupghome DIR]
#   sudo ./scripts/image/make-release.sh --no-sign --root R --boot B --base-list F \
#       --surge-src S --out DIR [--summary ...] [--min-bootloader ...]
#
# --root   the sealed root filesystem, read-only (seal-appliance.sh ran on it).
#          Its release.json must say built_by "offline", with the base image sha
#          that config/platform/base-image.<platform> pins at the release's
#          git_sha (read from this repository's history), and a package list
#          that matches its hash and the root's dpkg database
# --boot   the same build's boot partition, read-only
# --base-list  the base image's recorded path list (mpe_release.py base-list,
#          made from the pinned image before the build). Every path in the root
#          must come from it, a package, the build, or config/image/allowed-*.txt
# --no-sign  write the loose parts (squashfs, boot.tar, manifest.json, Surge
#          source, SOURCES, package list, base list) and no signature, no .mpeu;
#          --key is not needed
# --surge-src  a Surge git checkout at exactly the commit in the root's
#          release.json, submodules initialised and clean (GPL-3.0 corresponding source)
# --key    the gpg key that signs manifest.json. Run with sudo and the key is used
#          as the invoking user (gpg runs as $SUDO_USER, with their keyring)
# --denylist  optional file of private strings (one per line, # comments) that must
#          not appear anywhere in the release. Never commit it: it is refused if it
#          lives inside this repo.
#
# Steps: refuse an unsealed root, a root not built offline from the pinned base
# image (mpe_release.py identity), a root with a path the allowlist cannot
# account for (mpe_release.py allowlist), or a root or boot partition that still holds the
# build device's credentials (Imager/cloud-init seed, cloud-init state, netplan,
# an unlocked /etc/shadow hash: mpe_release.py credentials); leak-scan the root and
# the boot files (a secret-shaped hit in a file byte-identical to its Debian package
# or to this repository at the sealed commit is listed as public and passes); mksquashfs (zstd) without the per-device paths; boot.tar with
# cmdline.txt.in; the Surge source tarball and the SOURCES notice; manifest.json with per-member offsets, sizes,
# sha256 and 32 MiB chunk hashes; gpg --detach-sign; one ustar .mpeu
# (system.squashfs, boot.tar, manifest.json, manifest.json.sig). Every output must
# stay under 2 GiB (GitHub's per-asset limit) and the squashfs must fit its 4 GiB
# slot; otherwise nothing is written. Layout and formats: docs/IMAGE-LAYOUT.md.
#
# Outputs in --out, all named mpe-<version>.*:
#   .mpeu  .manifest.json  .manifest.json.sig  .surge-source.tar.gz  .SOURCES.md
#   .packages.txt  .base-files.txt
# With --no-sign: .system.squashfs  .boot.tar  .manifest.json  .surge-source.tar.gz
#   .SOURCES.md  .packages.txt  .base-files.txt
#
# Run as root (sudo) on a real root: a non-root mksquashfs cannot read root-only
# files, and the leak scan refuses a file it could not read. Tests run it unprivileged
# against a fake tree.
#
# Test hooks: MPE_RELEASE_MAX_BYTES (the 2 GiB limit), MPE_RELEASE_CHUNK_BYTES,
# MPE_RELEASE_PIN_REPO (the git repository the base image pin is read from;
# default this one: a test's fixture release names a commit of its own repo).

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
PY="$SCRIPT_DIR/mpe_release.py"
SLOT_BYTES=$((4 * 1024 * 1024 * 1024))

ROOT=""
BOOT=""
OUT=""
KEY=""
SURGE_SRC=""
DENYLIST=""
SUMMARY=""
MIN_BOOTLOADER=""
GNUPGHOME_ARG=""
BASE_LIST=""
SIGN=true

usage() {
    sed -n '2,35p' "$0" >&2
    exit 2
}

while [ $# -gt 0 ]; do
    case "$1" in
        --root) ROOT="${2:?}"; shift 2 ;;
        --boot) BOOT="${2:?}"; shift 2 ;;
        --out) OUT="${2:?}"; shift 2 ;;
        --key) KEY="${2:?}"; shift 2 ;;
        --surge-src) SURGE_SRC="${2:?}"; shift 2 ;;
        --denylist) DENYLIST="${2:?}"; shift 2 ;;
        --summary) SUMMARY="${2:?}"; shift 2 ;;
        --min-bootloader) MIN_BOOTLOADER="${2:?}"; shift 2 ;;
        --gnupghome) GNUPGHOME_ARG="${2:?}"; shift 2 ;;
        --base-list) BASE_LIST="${2:?}"; shift 2 ;;
        --no-sign) SIGN=false; shift ;;
        -h | --help) usage ;;
        *) echo "Unknown option: $1" >&2; usage ;;
    esac
done

# shellcheck source=../lib/secret-patterns.sh
source "$REPO_ROOT/scripts/lib/secret-patterns.sh"
# shellcheck source=../lib/boot-fragment.sh
source "$REPO_ROOT/scripts/lib/boot-fragment.sh"

die() { echo "make-release: REFUSED — $*" >&2; exit 1; }
step() { echo ""; echo "[$1] $2"; }

[ -n "$ROOT" ] && [ -n "$BOOT" ] && [ -n "$OUT" ] && [ -n "$SURGE_SRC" ] && [ -n "$BASE_LIST" ] \
    || { echo "make-release: --root, --boot, --out, --base-list and --surge-src are required" >&2; usage; }
if [ "$SIGN" = true ]; then
    [ -n "$KEY" ] || { echo "make-release: --key is required (or --no-sign for the unsigned parts)" >&2; usage; }
elif [ -n "$KEY" ]; then
    die "--key and --no-sign together: the unsigned parts are signed by sign-release.sh"
fi
tools=(mksquashfs unsquashfs tar gzip python3 git)
[ "$SIGN" = true ] && tools+=(gpg)
for tool in "${tools[@]}"; do
    command -v "$tool" >/dev/null 2>&1 || die "$tool is not installed"
done
[ -f "$BASE_LIST" ] || die "--base-list $BASE_LIST does not exist"
[ -d "$ROOT" ] || die "--root $ROOT is not a directory"
[ -d "$BOOT" ] || die "--boot $BOOT is not a directory"
ROOT="$(cd "$ROOT" && pwd)"
BOOT="$(cd "$BOOT" && pwd)"

_inside_repo() {
    local p
    p="$(realpath -m "$1")"
    case "$p/" in "$REPO_ROOT"/*) return 0 ;; esac
    return 1
}
if [ -n "$DENYLIST" ]; then
    [ -f "$DENYLIST" ] || die "--denylist $DENYLIST does not exist"
    _inside_repo "$DENYLIST" && die "the denylist is inside the public repo ($DENYLIST); keep it outside"
fi
_inside_repo "$OUT" && die "--out is inside the repo; release artifacts never go in a checkout"

# gpg runs as the user who ran sudo, with their keyring; root's keyring holds nothing.
_as_invoker() {
    if [ "$(id -u)" = 0 ] && [ -n "${SUDO_USER:-}" ] && [ "$SUDO_USER" != root ]; then
        sudo -u "$SUDO_USER" -H "$@"
    else
        "$@"
    fi
}
_gpg() {
    if [ -n "$GNUPGHOME_ARG" ]; then
        _as_invoker gpg --homedir "$GNUPGHOME_ARG" "$@"
    else
        _as_invoker gpg "$@"
    fi
}

# --------------------------------------------------------- what stays out
# Contents of every bind target (they live on /state), plus runtime and caches.
# Paths are relative to the root, mksquashfs -wildcards syntax (* stays in one
# path component; a matched directory goes with everything under it). A * does
# not match a leading dot there, so every "contents of DIR" exclusion carries a
# .* twin. The directories themselves stay: they are the mount points.
EXCLUDES=(root/.bash_history root/.cache 'lost+found')
_exclude_contents() {  # DIR (relative): everything in it, dotfiles included
    EXCLUDES+=("$1/*" "$1/.*")
}
# Every home's contents: the bind target home and any other user's alike.
for d in 'home/*' state var/log var/cache/apt tmp var/tmp boot/firmware proc sys dev run; do
    _exclude_contents "$d"
done
# The appliance user names the home bind; the template's mpe.env carries it.
BIND_USER="$(sed -n 's/^MPE_PI_USER=//p' "$ROOT/usr/share/mpe/state-template/etc/mpe/mpe.env" 2>/dev/null \
    | tail -n1 | tr -d "\"'")"
case "$BIND_USER" in '' | *[!a-z0-9_-]*) BIND_USER='*' ;; esac
# The bind list is read by the same parser as setup-state-partition.sh, in a
# subshell: sourcing it here would overwrite this script's ROOT.
BINDS_OUT="$(bash -c 'source "$1" && state_binds_read "$2" "$3"' _ \
    "$REPO_ROOT/scripts/state/setup-state-partition.sh" \
    "$REPO_ROOT/config/platform/state-binds.list" "$BIND_USER")" || die "cannot read config/platform/state-binds.list"
BIND_DIRS=()
while read -r _src tgt typ _when; do
    rel="${tgt#/}"
    case "$typ" in
        dir) _exclude_contents "$rel"; BIND_DIRS+=("$rel") ;;
        hostkeys) EXCLUDES+=("$rel/ssh_host_*") ;;
        file) ;;  # kept as the bind's mount point (machine-id is checked empty below)
    esac
done <<<"$BINDS_OUT"

# ------------------------------------------------------------ 1. sealed?
step 1/10 "Is this a sealed root, built offline from the pinned image?"
RELEASE_JSON="$ROOT/usr/lib/mpe/release.json"
[ -f "$RELEASE_JSON" ] || die "no usr/lib/mpe/release.json: run scripts/image/seal-appliance.sh on the device first"
_rj() {
    python3 -I -c '
import json, sys
d = json.load(open(sys.argv[1], encoding="utf-8"))
for k in sys.argv[2].split("."):
    d = d.get(k, "") if isinstance(d, dict) else ""
print(d)' "$RELEASE_JSON" "$1"
}
VERSION="$(_rj version)"
BUILD="$(_rj build)"
SURGE_COMMIT="$(_rj surge.surge_commit)"
case "$VERSION" in
    20[0-9][0-9].[0-9][0-9].[0-9][0-9] | 20[0-9][0-9].[0-9][0-9].[0-9][0-9].[0-9]*) ;;
    *) die "release.json version '$VERSION' is not CalVer (YYYY.MM.DD[.N])" ;;
esac
case "$BUILD" in '' | *[!0-9]*) die "release.json build '$BUILD' is not an integer" ;; esac
echo "  release $VERSION, build $BUILD"

problems=()
[ -d "$ROOT/opt/mpe/MPE-Module" ] || problems+=("no /opt/mpe/MPE-Module (code not moved)")
[ -e "$ROOT/opt/mpe/MPE-Module/.git" ] && problems+=("/opt/mpe/MPE-Module still has .git")
[ -d "$ROOT/usr/share/mpe/state-template" ] || problems+=("no /usr/share/mpe/state-template")
for cc in usr/bin/gcc usr/bin/cc usr/bin/g++ usr/bin/cmake; do
    [ -e "$ROOT/$cc" ] && problems+=("toolchain still installed: /$cc")
done
shopt -s nullglob dotglob
for f in "$ROOT"/etc/ssh/ssh_host_*; do problems+=("SSH host key present: ${f#"$ROOT"}"); done
for f in "$ROOT"/var/lib/tailscale/*; do problems+=("Tailscale state present: ${f#"$ROOT"}"); done
for f in "$ROOT"/etc/NetworkManager/system-connections/*; do problems+=("network profile present: ${f#"$ROOT"}"); done
for f in "$ROOT"/root/.ssh/authorized_key[s] "$ROOT"/root/.ssh/id_*; do problems+=("root SSH key file present: ${f#"$ROOT"}"); done
shopt -u nullglob dotglob
[ -s "$ROOT/etc/machine-id" ] && problems+=("/etc/machine-id is not empty")
[ "$BIND_USER" = '*' ] && problems+=("no MPE_PI_USER in the state template's etc/mpe/mpe.env")
# The boot side's reference lines (task 2.2, config/boot-mpe/), installed by
# install-initramfs.sh: without them the boot files cannot be made for boot=mpe.
REF="$ROOT/usr/share/mpe/boot"
for f in cmdline.mpe config.txt.mpe; do
    [ -f "$REF/$f" ] || problems+=("no ${REF#"$ROOT"}/$f (the boot side is not installed: install-initramfs.sh)")
done
# The update installer's tools: a release that cannot write the next one into
# its inactive slot can only be replaced by reflashing.
for t in mkfs.vfat mcopy mdel mtype gpgv; do
    [ -x "$ROOT/usr/sbin/$t" ] || [ -x "$ROOT/usr/bin/$t" ] \
        || problems+=("no $t (the update installer needs it: install-pi5-day0-tier1.sh installs mtools and dosfstools)")
done
# Pi OS first-boot units must be masked: host keys and the resize are /state's.
while read -r unit; do
    [ -n "$unit" ] || continue
    [ "$(readlink "$ROOT/etc/systemd/system/$unit" 2>/dev/null)" = /dev/null ] && continue
    for f in "$ROOT"/etc/systemd/system/*.wants/"$unit" "$ROOT"/lib/systemd/system/*.wants/"$unit" \
             "$ROOT"/usr/lib/systemd/system/*.wants/"$unit"; do
        [ -e "$f" ] || [ -L "$f" ] || continue
        problems+=("Pi OS first-boot unit enabled, not masked: ${f#"$ROOT"}")
    done
done < <(python3 -I "$PY" firstboot-units)
# The build device's credentials: Raspberry Pi Imager's cloud-init seed on the
# boot partition (Wi-Fi PSK, password hash, SSH keys), cloud-init's copies of it,
# netplan, logs, unlocked password hashes. seal-appliance.sh removes them; a
# root or boot partition that still has one was not sealed.
cred_rc=0
cred_out="$(python3 -I "$PY" credentials --root "$ROOT" --boot "$BOOT")" || cred_rc=$?
case "$cred_rc" in
    0) ;;
    1) while IFS= read -r line; do problems+=("build device credential: $line"); done <<<"$cred_out" ;;
    *) die "the credential check could not run (mpe_release.py credentials, exit $cred_rc)" ;;
esac
if [ "${#problems[@]}" -gt 0 ]; then
    printf '  %s\n' "${problems[@]}" >&2
    die "the root is not sealed (${#problems[@]} problem(s) above)"
fi
echo "  sealed: code in /opt/mpe, no .git, no toolchain, no host keys, network identity or build credentials"
# How the root was built. The pin is read from this repository's history at the
# release's git_sha, never from a file the root carries.
id_args=(--root "$ROOT" --repo "${MPE_RELEASE_PIN_REPO:-$REPO_ROOT}")
if ! command -v dpkg-query >/dev/null 2>&1; then
    echo "  NOTE: no dpkg-query here: packages.txt is checked against its hash only, not the dpkg database"
    id_args+=(--no-dpkg-query)
fi
id_rc=0
id_out="$(python3 -I "$PY" identity "${id_args[@]}")" || id_rc=$?
case "$id_rc" in
    0) ;;
    1) printf '  %s\n' "$id_out" >&2; die "the root's release identity is wrong (above)" ;;
    *) die "the identity check could not run (mpe_release.py identity, exit $id_rc)" ;;
esac
echo "  built offline from base image $(_rj base_image_sha256 | cut -c1-16)..., package list $(_rj package_list_sha256 | cut -c1-16)..."

# ------------------------------------------------------------ 2. allowlist
step 2/10 "Allowlist: every path from the base image, a package, the build or config/image/"
_allowlist() {  # ROOT [args...]: refuse on any path the guard cannot account for
    local dir="$1" rc=0
    shift
    python3 -I "$PY" allowlist --root "$dir" --base-list "$BASE_LIST" \
        --allowed-paths "$REPO_ROOT/config/image/allowed-paths.txt" \
        --allowed-generated "$REPO_ROOT/config/image/allowed-generated.txt" \
        --units-from "$REPO_ROOT/config" "$@" >&2 || rc=$?
    case "$rc" in
        0) ;;
        1) die "paths in $dir are not from the base image, a package, the build or the allowlist (listed above)" ;;
        *) die "the allowlist guard could not run or could not read every path in $dir (exit $rc; run with sudo)" ;;
    esac
}
allow_args=()
for e in "${EXCLUDES[@]}"; do allow_args+=(--exclude "$e"); done
_allowlist "$ROOT" "${allow_args[@]}"
echo "  every path accounted for"

# ------------------------------------------------------------ 2. leak scan
step 3/10 "Leak scan (secret shapes${DENYLIST:+ and the private denylist})"
# A real root carries secret-shaped text that is public: crypto test vectors and
# cloud-init examples from Debian packages, and this repository's own secret
# patterns and test fixtures. A hit in a file byte-identical to its dpkg package
# or to this repository at the sealed commit is listed as "public:" and passes;
# any other hit, and every denylist hit, refuses the release.
_scan() {  # DIR [scan args...]
    local dir="$1" rc=0
    shift
    local args=("$@")
    [ -n "$DENYLIST" ] && args+=(--denylist "$DENYLIST")
    python3 -I "$PY" scan --root "$dir" --regex "$MPE_SECRET_REGEX" "${args[@]}" || rc=$?
    case "$rc" in
        0) ;;
        1) die "secret-shaped or denylisted content in $dir (files listed above)" ;;
        *) die "the leak scan could not read every file in $dir (run with sudo)" ;;
    esac
}
root_scan_args=(--public-dpkg --public-git "$REPO_ROOT" "$(_rj git_sha)" opt/mpe/MPE-Module)
for e in "${EXCLUDES[@]}"; do root_scan_args+=(--exclude "$e"); done
_scan "$ROOT" "${root_scan_args[@]}"
_scan "$BOOT"
echo "  clean"

mkdir -p "$OUT"
OUT="$(cd "$OUT" && pwd)"
WORK="$(mktemp -d "$OUT/.make-release.XXXXXX")"
trap 'rm -rf "$WORK"' EXIT
chmod 755 "$WORK"
if [ "$(id -u)" = 0 ] && [ -n "${SUDO_UID:-}" ]; then
    chown "$SUDO_UID:${SUDO_GID:-$SUDO_UID}" "$WORK"
fi

# ------------------------------------------------------------ 3. squashfs
step 4/10 "mksquashfs (zstd)"
printf '%s\n' "${EXCLUDES[@]}" >"$WORK/excludes"
mksquashfs "$ROOT" "$WORK/system.squashfs" -comp zstd -noappend -no-progress \
    -wildcards -ef "$WORK/excludes" >"$WORK/mksquashfs.log" 2>&1 \
    || { cat "$WORK/mksquashfs.log" >&2; die "mksquashfs failed"; }
unsquashfs -l "$WORK/system.squashfs" >"$WORK/listing" 2>/dev/null \
    || die "unsquashfs cannot list the image it just made"
grep -qx 'squashfs-root/usr/lib/mpe/release.json' "$WORK/listing" || die "release.json is not in the squashfs"
grep -qx 'squashfs-root/usr/share/mpe/state-template' "$WORK/listing" || die "the state template is not in the squashfs"
if grep -E '^squashfs-root/(home/[^/]+/.+|etc/ssh/ssh_host_[^/]*|var/lib/tailscale/[^/]+|etc/NetworkManager/system-connections/[^/]+|state/[^/]+)$' \
    "$WORK/listing" >&2; then
    die "an excluded path is inside the squashfs (listed above)"
fi
# Every bind directory is in the image, empty: the initramfs binds /state over it.
for rel in "${BIND_DIRS[@]}"; do
    grep -qxF "squashfs-root/$rel" "$WORK/listing" || die "bind target /$rel is not in the squashfs (no mount point)"
    if grep -F "squashfs-root/$rel/" "$WORK/listing" >&2; then
        die "bind target /$rel is not empty in the squashfs (listed above)"
    fi
done
SQUASH_BYTES="$(stat -c %s "$WORK/system.squashfs")"
[ "$SQUASH_BYTES" -le "$SLOT_BYTES" ] || die "the squashfs ($SQUASH_BYTES bytes) does not fit a 4 GiB system slot"
chmod 644 "$WORK/system.squashfs"

# ------------------------------------------------------------ 4. boot.tar
step 5/10 "boot.tar with cmdline.txt.in"
[ -f "$BOOT/config.txt" ] || die "no config.txt in $BOOT"
[ -f "$BOOT/cmdline.txt" ] || die "no cmdline.txt in $BOOT"
mkdir "$WORK/boot"
cp -r --preserve=timestamps "$BOOT"/. "$WORK/boot/"
rm -f "$WORK/boot/cmdline.txt" "$WORK/boot/$MPE_BOOT_FRAGMENT_NAME" "$WORK/boot/mpe-slot.json" \
    "$WORK/boot/autoboot.txt" "$WORK/boot"/config.txt.bak* "$WORK/boot"/cmdline.txt.bak*
# Never the Imager/cloud-init seed, whatever step 1 let through (FAT names, any case).
while IFS= read -r f; do
    [ -n "$f" ] && rm -rf -- "$f"
done < <(python3 -I "$PY" credentials --boot "$WORK/boot" --files)
python3 -I "$PY" credentials --boot "$WORK/boot" >&2 || die "boot.tar would carry a first-boot seed (above)"
mpe_boot_with_include "$BOOT/config.txt" >"$WORK/config.with-include"
python3 -I "$PY" config-txt --lines "$REF/config.txt.mpe" "$WORK/config.with-include" \
    >"$WORK/boot/config.txt" || die "could not add the boot side's lines to config.txt"
python3 -I "$PY" cmdline-template --require "$REF/cmdline.mpe" "$BOOT/cmdline.txt" \
    >"$WORK/boot/cmdline.txt.in" || die "could not derive cmdline.txt.in from $BOOT/cmdline.txt"
echo "  cmdline.txt.in: $(cat "$WORK/boot/cmdline.txt.in")"
_scan "$WORK/boot"
tar --format=gnu --owner=0 --group=0 --numeric-owner --sort=name \
    -C "$WORK/boot" -cf "$WORK/boot.tar" .
chmod 644 "$WORK/boot.tar"

# ------------------------------------------------------------ 5. Surge source (D1)
step 6/10 "Surge source at the built commit (GPL-3.0 corresponding source)"
case "$SURGE_COMMIT" in
    '' | unknown | *[!0-9a-f]*) die "release.json has no usable surge.surge_commit ('$SURGE_COMMIT')" ;;
esac
[ -d "$SURGE_SRC" ] || die "--surge-src $SURGE_SRC is not a directory"
# git as the invoking user: as root it refuses their checkout ("dubious ownership").
head="$(_as_invoker git -C "$SURGE_SRC" rev-parse HEAD 2>/dev/null)" || die "--surge-src $SURGE_SRC is not a git checkout"
case "$head" in
    "$SURGE_COMMIT"*) ;;
    *) die "--surge-src is at $head, the image was built from $SURGE_COMMIT" ;;
esac
surge_status="$(_as_invoker git -C "$SURGE_SRC" status --porcelain --ignore-submodules=none)" \
    || die "git status failed in --surge-src"
[ -z "$surge_status" ] || die "--surge-src has local changes: the source must be exactly the built commit"
SURGE_TAR="mpe-$VERSION.surge-source.tar.gz"
_as_invoker git -C "$SURGE_SRC" ls-files -z --recurse-submodules >"$WORK/surge-files" \
    || die "git ls-files failed in --surge-src"
tar --format=gnu --owner=0 --group=0 --numeric-owner --sort=name --null \
    -C "$SURGE_SRC" -T "$WORK/surge-files" --transform "s,^,surge-$SURGE_COMMIT/," \
    -cf "$WORK/surge-source.tar"
mkdir -p "$WORK/surge-extra/surge-$SURGE_COMMIT/mpe-build"
build_script="$ROOT/opt/mpe/MPE-Module/scripts/build-surge.sh"
[ -f "$build_script" ] || die "the image has no scripts/build-surge.sh to ship with the source"
cp "$build_script" "$WORK/surge-extra/surge-$SURGE_COMMIT/mpe-build/"
prov="$ROOT/usr/share/doc/mpe/licenses/PROVENANCE.txt"
[ -f "$prov" ] && cp "$prov" "$WORK/surge-extra/surge-$SURGE_COMMIT/mpe-build/"
tar --format=gnu --owner=0 --group=0 --numeric-owner -C "$WORK/surge-extra" \
    -rf "$WORK/surge-source.tar" "surge-$SURGE_COMMIT/mpe-build"
gzip -n -9 -c "$WORK/surge-source.tar" >"$WORK/$SURGE_TAR"
rm -f "$WORK/surge-source.tar"

# ------------------------------------------------------------ 6. SOURCES notice
step 7/10 "SOURCES notice"
SOURCES="mpe-$VERSION.SOURCES.md"
GIT_SHA="$(_rj git_sha)"
{
    cat <<EOF
# Sources for MPE release $VERSION (build $BUILD)

This release is a complete system image. It contains free software under the GNU GPL and other licenses. This notice says where the source of each part is.

## MPE-Module

The appliance code, commit \`$GIT_SHA\`, is published in this repository at that commit.

## Surge XT (GPL-3.0-or-later)

The image runs Surge XT built unmodified from upstream commit \`$SURGE_COMMIT\` (https://github.com/surge-synthesizer/surge).

The complete corresponding source is published beside this release as \`$SURGE_TAR\`: every file of that commit, submodules included, plus \`mpe-build/build-surge.sh\`, the script and flags the binary was built with, and \`mpe-build/PROVENANCE.txt\` when present.

The same build script, the GPL texts and the provenance of the installed binary are inside the image, under \`/usr/share/doc/mpe/licenses/\`.

## Raspberry Pi OS packages

The rest of the image is Raspberry Pi OS (Debian trixie, arm64) packages, unmodified. Many are GPL-licensed. Each package's source is available from the Raspberry Pi and Debian archives at the version listed below, for example with \`apt-get source <source-package>=<version>\` on a Raspberry Pi OS system, or from https://snapshot.debian.org/ for Debian packages. Each package's license is in \`/usr/share/doc/<package>/copyright\` inside the image.

| Package | Version | Source package and version |
|---|---|---|
EOF
    python3 -I "$PY" dpkg-packages "$ROOT" | awk -F'\t' '{printf "| %s | %s | %s |\n", $1, $2, $3}'
} >"$WORK/$SOURCES" || die "could not list the image's packages (var/lib/dpkg/status)"
PACKAGES="mpe-$VERSION.packages.txt"
BASE_FILES="mpe-$VERSION.base-files.txt"
cp "$ROOT/usr/lib/mpe/packages.txt" "$WORK/$PACKAGES"
cp "$BASE_LIST" "$WORK/$BASE_FILES"
chmod 644 "$WORK/$PACKAGES" "$WORK/$BASE_FILES"

# ------------------------------------------------------------ 8. manifest + signature
step 8/10 "manifest.json${KEY:+ and its signature (key $KEY)}"
summary="${SUMMARY:-MPE release $VERSION.}"
python3 -I "$PY" manifest --release-json "$RELEASE_JSON" \
    --member "system.squashfs=$WORK/system.squashfs" --member "boot.tar=$WORK/boot.tar" \
    --source "$SURGE_TAR=$WORK/$SURGE_TAR" --source "$SOURCES=$WORK/$SOURCES" \
    --source "$PACKAGES=$WORK/$PACKAGES" --source "$BASE_FILES=$WORK/$BASE_FILES" \
    --summary "$summary" ${MIN_BOOTLOADER:+--min-bootloader "$MIN_BOOTLOADER"} \
    --out "$WORK/manifest.json" || die "could not build manifest.json"
chmod 644 "$WORK/manifest.json"
if [ "$(id -u)" = 0 ] && [ -n "${SUDO_UID:-}" ]; then
    chown "$SUDO_UID:${SUDO_GID:-$SUDO_UID}" "$WORK/manifest.json"
fi
if [ "$SIGN" = true ]; then
_gpg --batch --yes --local-user "$KEY" --detach-sign \
    --output "$WORK/manifest.json.sig" "$WORK/manifest.json" \
    || die "gpg could not sign with key $KEY"
_gpg --batch --verify "$WORK/manifest.json.sig" "$WORK/manifest.json" 2>"$WORK/gpg-verify.log" \
    || { cat "$WORK/gpg-verify.log" >&2; die "the new signature does not verify"; }
else
    echo "  unsigned (--no-sign): scripts/image/sign-release.sh signs it on the laptop"
fi

# ------------------------------------------------------------ 9. container
MPEU="mpe-$VERSION.mpeu"
if [ "$SIGN" = true ]; then
    step 9/10 "$MPEU"
    python3 -I "$PY" pack --out "$WORK/$MPEU" \
        --member "system.squashfs=$WORK/system.squashfs" --member "boot.tar=$WORK/boot.tar" \
        --member "manifest.json=$WORK/manifest.json" --member "manifest.json.sig=$WORK/manifest.json.sig" \
        || die "could not write the container"
    python3 -I "$PY" verify "$WORK/$MPEU" || die "the container does not verify against its own manifest"
else
    step 9/10 "No container: the loose parts, for sign-release.sh"
    mv "$WORK/system.squashfs" "$WORK/mpe-$VERSION.system.squashfs"
    mv "$WORK/boot.tar" "$WORK/mpe-$VERSION.boot.tar"
fi

# ------------------------------------------------------------ 9. size guard, publish locally
step 10/10 "Size guard and outputs"
LIMIT="${MPE_RELEASE_MAX_BYTES:-$((2 * 1024 * 1024 * 1024))}"
cp "$WORK/manifest.json" "$WORK/mpe-$VERSION.manifest.json"
if [ "$SIGN" = true ]; then
    cp "$WORK/manifest.json.sig" "$WORK/mpe-$VERSION.manifest.json.sig"
    ASSETS=("$MPEU" "mpe-$VERSION.manifest.json" "mpe-$VERSION.manifest.json.sig")
else
    ASSETS=("mpe-$VERSION.system.squashfs" "mpe-$VERSION.boot.tar" "mpe-$VERSION.manifest.json")
fi
ASSETS+=("$SURGE_TAR" "$SOURCES" "$PACKAGES" "$BASE_FILES")
for a in "${ASSETS[@]}"; do
    size="$(stat -c %s "$WORK/$a")"
    if [ "$size" -ge "$LIMIT" ]; then
        die "$a is $size bytes, at or over the $LIMIT-byte asset limit: nothing written"
    fi
done
for a in "${ASSETS[@]}"; do
    [ -e "$OUT/$a" ] && die "$OUT/$a already exists; remove it or pick another --out"
done
for a in "${ASSETS[@]}"; do
    mv "$WORK/$a" "$OUT/$a"
    if [ "$(id -u)" = 0 ] && [ -n "${SUDO_UID:-}" ]; then
        chown "$SUDO_UID:${SUDO_GID:-$SUDO_UID}" "$OUT/$a"
    fi
done

_mib() { awk -v b="$1" 'BEGIN { printf "%.1f MiB", b / 1048576 }'; }
BOOT_BYTES="$(du -sb "$WORK/boot" | cut -f1)"
echo ""
echo "Size report"
printf '  %-22s %14s  %s\n' "system.squashfs" "$(_mib "$SQUASH_BYTES")" "slot 4096 MiB ($((SQUASH_BYTES * 100 / SLOT_BYTES))% used)"
printf '  %-22s %14s  %s\n' "boot files" "$(_mib "$BOOT_BYTES")" "partition 256 MiB"
for a in "${ASSETS[@]}"; do
    size="$(stat -c %s "$OUT/$a")"
    printf '  %-22s %14s  %s\n' "${a#"mpe-$VERSION".}" "$(_mib "$size")" "asset limit $(_mib "$LIMIT")"
done
echo ""
if [ "$SIGN" = false ]; then
    echo "make-release: done -> unsigned parts in $OUT"
    echo "  Sign and pack on the laptop: scripts/image/sign-release.sh $OUT --key KEYID"
    exit 0
fi
echo "make-release: done -> $OUT/$MPEU"
echo "  Verify: python3 $PY verify $OUT/$MPEU"
echo "  Flash image: scripts/image/make-flash-image.sh --mpeu $OUT/$MPEU --out <file>.img"
