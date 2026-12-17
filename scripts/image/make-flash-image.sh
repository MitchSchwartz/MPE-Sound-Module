#!/usr/bin/env bash
# Make a flashable A/B card image from a release (.mpeu). Rootless: no loop
# devices, no mounts, no sudo. Runs on the laptop.
#
#   ./scripts/image/make-flash-image.sh --mpeu mpe-2026.12.14.mpeu --out mpe-2026.12.14.img \
#       [--size 32GB] [--keyring release-keys.gpg] [--authorized-keys ~/.ssh/id_ed25519.pub] [--force]
#
# --size     the target card: bytes (15931539456), decimal units (16GB, 16G) or
#            binary units (29.7GiB, 29.7Gi). Default and minimum: 15,000,000,000 bytes, which
#            every card sold as 16 GB exceeds. The image file is that size, sparse:
#            only the written data takes disk space.
# --keyring  gpgv keyring with the release signing key; without it the signature is
#            not checked (the manifest hashes always are)
# --authorized-keys  per-unit provisioning: put this public key file in the appliance
#            user's ~/.ssh/authorized_keys on the state partition. Never in a release.
#            It is the only thing this script adds that the release does not carry; it
#            refuses a release whose boot.tar holds a first-boot seed (user-data etc.).
#
# Layout (docs/IMAGE-LAYOUT.md): GPT, mpe-autoboot (autoboot.txt), mpe-boot-a (the
# release's boot files, cmdline.txt for slot A, mpe-device.txt from the state
# template, mpe-slot.json written last), mpe-boot-b and mpe-system-b empty,
# mpe-system-a the squashfs, mpe-state an ext4 seeded from
# /usr/share/mpe/state-template with the image's owners and modes.
#
# Tools: sfdisk, mkfs.vfat, mtools (mcopy, mmd), mke2fs, debugfs, unsquashfs, python3.
# Write it with dd (docs/PI4-GOLDEN-IMAGE.md Workflow E).

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
PY="$SCRIPT_DIR/mpe_release.py"
TEMPLATE_PREFIX=usr/share/mpe/state-template

MPEU=""
OUT=""
SIZE=""
KEYRING=""
AUTH_KEYS=""
FORCE=false

usage() {
    sed -n '2,26p' "$0" >&2
    exit 2
}

while [ $# -gt 0 ]; do
    case "$1" in
        --mpeu) MPEU="${2:?}"; shift 2 ;;
        --out) OUT="${2:?}"; shift 2 ;;
        --size) SIZE="${2:?}"; shift 2 ;;
        --keyring) KEYRING="${2:?}"; shift 2 ;;
        --authorized-keys) AUTH_KEYS="${2:?}"; shift 2 ;;
        --force) FORCE=true; shift ;;
        -h | --help) usage ;;
        *) echo "Unknown option: $1" >&2; usage ;;
    esac
done

die() { echo "make-flash-image: REFUSED — $*" >&2; exit 1; }
step() { echo ""; echo "[$1] $2"; }

[ -n "$MPEU" ] && [ -n "$OUT" ] || usage
[ -f "$MPEU" ] || die "--mpeu $MPEU does not exist"
for tool in sfdisk mkfs.vfat mcopy mmd mke2fs debugfs unsquashfs python3 numfmt truncate dd tar; do
    command -v "$tool" >/dev/null 2>&1 || die "$tool is not installed"
done
[ -n "$KEYRING" ] && { command -v gpgv >/dev/null 2>&1 || die "gpgv is not installed"; }
if [ -e "$OUT" ] && [ "$FORCE" = false ]; then
    die "$OUT exists; --force to replace it"
fi
case "$(realpath -m "$OUT")/" in "$REPO_ROOT"/*) die "--out is inside the repo; images never go in a checkout" ;; esac
if [ -n "$AUTH_KEYS" ]; then
    [ -f "$AUTH_KEYS" ] || die "--authorized-keys $AUTH_KEYS does not exist"
    grep -q 'PRIVATE KEY' "$AUTH_KEYS" && die "--authorized-keys is a private key; give the .pub file"
fi

MIN_BYTES=15000000000
if [ -n "$SIZE" ]; then
    # numfmt reads 16G (decimal) and 16Gi (binary); accept the 16GB and 16GiB spellings too.
    case "$SIZE" in *[KMGTkmgt]B | *[KMGTkmgt]iB) size_arg="${SIZE%B}" ;; *) size_arg="$SIZE" ;; esac
    BYTES="$(numfmt --from=auto "$size_arg" 2>/dev/null)" || die "--size $SIZE is not a size"
    case "$BYTES" in '' | *[!0-9]*) die "--size $SIZE is not a whole number of bytes" ;; esac
else
    BYTES="$MIN_BYTES"
fi
[ "$BYTES" -ge "$MIN_BYTES" ] || die "--size $SIZE is $BYTES bytes; the smallest supported card is 16 GB (>= $MIN_BYTES bytes)"
BYTES=$((BYTES / 1048576 * 1048576))

OUT_DIR="$(cd "$(dirname "$OUT")" && pwd)"
WORK="$(mktemp -d "$OUT_DIR/.make-flash-image.XXXXXX")"
trap 'rm -rf "$WORK"' EXIT

# --------------------------------------------------------------- 1. verify
step 1/7 "Verify the release"
python3 -I "$PY" verify "$MPEU" || die "the release does not match its manifest"
tar -C "$WORK" -xf "$MPEU" manifest.json manifest.json.sig
if [ -n "$KEYRING" ]; then
    gpgv --keyring "$(realpath "$KEYRING")" "$WORK/manifest.json.sig" "$WORK/manifest.json" \
        || die "the manifest signature does not verify against $KEYRING"
else
    echo "  WARNING: no --keyring, the signature was NOT checked (hashes were)"
fi
VERSION="$(python3 -I "$PY" show "$MPEU" version)"
BUILD="$(python3 -I "$PY" show "$MPEU" build)"
echo "  release $VERSION build $BUILD"

# --------------------------------------------------------------- 2. payloads
step 2/7 "Extract system.squashfs and boot.tar"
python3 -I "$PY" extract "$MPEU" system.squashfs "$WORK/system.squashfs"
python3 -I "$PY" extract "$MPEU" boot.tar "$WORK/boot.tar"
mkdir "$WORK/boot"
tar -C "$WORK/boot" --no-same-owner -xf "$WORK/boot.tar"
[ -f "$WORK/boot/cmdline.txt.in" ] || die "boot.tar has no cmdline.txt.in"
# A release made before make-release.sh refused them could carry the build
# device's Imager/cloud-init seed; it would land on the card's boot partition.
python3 -I "$PY" credentials --boot "$WORK/boot" >&2 \
    || die "boot.tar carries the build device's first-boot seed or credential files (above)"
mkdir "$WORK/sq"
unsquashfs -no-progress -no-xattrs -d "$WORK/sq/root" "$WORK/system.squashfs" "$TEMPLATE_PREFIX" \
    >"$WORK/unsquashfs.log" 2>&1 || { cat "$WORK/unsquashfs.log" >&2; die "cannot extract the state template"; }
TEMPLATE="$WORK/sq/root/$TEMPLATE_PREFIX"
[ -d "$TEMPLATE" ] || die "the image has no /$TEMPLATE_PREFIX"

# --------------------------------------------------------------- 3. table
step 3/7 "Partition table ($BYTES bytes, GPT)"
truncate -s "$BYTES" "$WORK/image"
python3 -I "$PY" sfdisk-script --size "$BYTES" >"$WORK/sfdisk.in"
sfdisk --quiet --no-reread --no-tell-kernel "$WORK/image" <"$WORK/sfdisk.in" \
    || die "sfdisk could not write the table"

declare -A OFFSET SIZE_OF
while read -r num label off size _type _fs; do
    OFFSET[$num]="$off"
    SIZE_OF[$num]="$size"
    : "$label"
done < <(python3 -I "$PY" layout)

_place() {  # PARTNUM FILE: write FILE at the partition's offset, holes kept
    local n="$1" f="$2" sz
    sz="$(stat -c %s "$f")"
    [ "$sz" -le "${SIZE_OF[$n]}" ] || die "partition $n: $f is $sz bytes, the partition ${SIZE_OF[$n]}"
    dd if="$f" of="$WORK/image" bs=1M seek=$((OFFSET[$n] / 1048576)) conv=notrunc,sparse status=none
}

# --------------------------------------------------------------- 4. autoboot
step 4/7 "mpe-autoboot: autoboot.txt (A default, B on tryboot)"
python3 -I "$PY" autoboot --default 2 --tryboot 3 >"$WORK/autoboot.txt"
[ "$(stat -c %s "$WORK/autoboot.txt")" -eq 512 ] || die "autoboot.txt is not 512 bytes"
mkfs.vfat -F 16 -n MPEAUTOBOOT -C "$WORK/p1.img" $((SIZE_OF[1] / 1024)) >/dev/null
MTOOLS_SKIP_CHECK=1 mcopy -i "$WORK/p1.img" "$WORK/autoboot.txt" ::autoboot.txt
_place 1 "$WORK/p1.img"

# --------------------------------------------------------------- 5. boot A
step 5/7 "mpe-boot-a: boot files, cmdline.txt, mpe-device.txt, then mpe-slot.json"
EXTRA="$TEMPLATE/boot/cmdline.extra"
python3 -I "$PY" slot-cmdline --template "$WORK/boot/cmdline.txt.in" --slot a \
    ${EXTRA:+--extra "$EXTRA"} >"$WORK/boot/cmdline.txt"
echo "  cmdline.txt: $(cat "$WORK/boot/cmdline.txt")"
if [ -f "$TEMPLATE/boot/mpe-device.txt" ]; then
    cp "$TEMPLATE/boot/mpe-device.txt" "$WORK/boot/mpe-device.txt"
else
    : >"$WORK/boot/mpe-device.txt"
fi
python3 -I "$PY" slot-marker --slot a --manifest "$WORK/manifest.json" >"$WORK/mpe-slot.json"
mkfs.vfat -F 32 -n MPE-BOOT-A -C "$WORK/p2.img" $((SIZE_OF[2] / 1024)) >/dev/null
(
    cd "$WORK/boot"
    export MTOOLS_SKIP_CHECK=1
    find . -mindepth 1 -type d | sort | while read -r d; do mmd -i "$WORK/p2.img" "::${d#.}"; done
    find . -type f | sort | while read -r f; do mcopy -m -i "$WORK/p2.img" "$f" "::${f#.}"; done
)
# The marker last: a boot partition without it is not a bootable slot.
MTOOLS_SKIP_CHECK=1 mcopy -i "$WORK/p2.img" "$WORK/mpe-slot.json" ::mpe-slot.json
_place 2 "$WORK/p2.img"

# --------------------------------------------------------------- 6. system A
step 6/7 "mpe-system-a: system.squashfs ($(stat -c %s "$WORK/system.squashfs") bytes)"
_place 4 "$WORK/system.squashfs"

# --------------------------------------------------------------- 7. state
step 7/7 "mpe-state: ext4 from the state template"
OWNER_ADD=()
if [ -n "$AUTH_KEYS" ]; then
    home_rel="$(cd "$TEMPLATE" && find home -mindepth 1 -maxdepth 1 -type d | head -1)"
    [ -n "$home_rel" ] || die "the state template has no home directory for --authorized-keys"
    owner="$(unsquashfs -lln "$WORK/system.squashfs" "$TEMPLATE_PREFIX/$home_rel" \
        | awk -v p="squashfs-root/$TEMPLATE_PREFIX/$home_rel" '$6 == p { print $2 }')"
    [ -n "$owner" ] || die "cannot read the owner of $home_rel"
    mkdir -p "$TEMPLATE/$home_rel/.ssh"
    cp "$AUTH_KEYS" "$TEMPLATE/$home_rel/.ssh/authorized_keys"
    OWNER_ADD+=(--add "$home_rel/.ssh:${owner%/*}:${owner#*/}:040700"
                --add "$home_rel/.ssh/authorized_keys:${owner%/*}:${owner#*/}:0100600")
    echo "  authorized_keys for $home_rel (per-unit provisioning)"
fi
mke2fs -q -t ext4 -L mpe-state -E root_owner=0:0 -d "$TEMPLATE" "$WORK/p6.img" \
    "$((SIZE_OF[6] / 1024))k" || die "mke2fs failed"
python3 -I "$PY" state-owners --squashfs "$WORK/system.squashfs" --prefix "$TEMPLATE_PREFIX" \
    --image "$WORK/p6.img" "${OWNER_ADD[@]}" || die "could not set the template's owners"
_place 6 "$WORK/p6.img"

mv -f "$WORK/image" "$OUT"
echo ""
echo "make-flash-image: done -> $OUT"
echo "  $(du -h --apparent-size "$OUT" | cut -f1) apparent, $(du -h "$OUT" | cut -f1) on disk (sparse)"
echo "  slot A: release $VERSION build $BUILD; slot B empty; /state 512 MiB (grown on first boot)"
echo "  Write: sudo dd if=$OUT of=/dev/<card> bs=4M conv=fsync status=progress"
