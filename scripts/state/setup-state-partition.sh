#!/usr/bin/env bash
# Put the appliance's user state on a /state filesystem, bound into place by fstab.
# Phase 1 of the A/B update plan: works on today's mutable root.
#
# Usage (on the Pi, root):
#   sudo scripts/state/setup-state-partition.sh --device /dev/<partition> [--force-format]
#   sudo scripts/state/setup-state-partition.sh --image /var/lib/mpe-state.img --size 4G
#   scripts/state/setup-state-partition.sh ... --dry-run     # prints every action, changes nothing
#   sudo scripts/state/setup-state-partition.sh --undo [--dry-run]
#
# What it does, in order:
#   1. Formats the target as ext4 (label mpe-state) only when it is empty: a new
#      image file, or a device whose first MiB is zero with no signature. A target
#      that already holds an mpe-state filesystem is reused. Anything else is
#      refused unless --force-format. It always refuses the root device, the disk
#      that holds root, and anything mounted somewhere other than /state.
#   2. Makes /state immutable while empty (chattr +i), so nothing can write into
#      the bare mountpoint when the filesystem is absent, then mounts it
#      (noatime,errors=remount-ro,commit=5).
#   3. For each entry in config/platform/state-binds.list, copies the current
#      contents into /state with rsync -aHAX --numeric-ids (ownership kept), then
#      verifies the copy with a second rsync dry-run that must report nothing.
#      Only a verified copy is marked seeded (/state/.mpe-state/seeded/) and gets
#      an fstab bind. Originals are never touched: they stay underneath the bind
#      as the fallback. A seeded entry is never copied again, because after the
#      reboot /state is the live copy.
#   4. Writes the sshd drop-in that points HostKey at /state (then /etc/ssh).
#   5. Writes one marked fstab block (# BEGIN mpe-state ... # END mpe-state):
#      the /state mount plus one bind per seeded entry.
# The binds take effect at the next boot; nothing is bound under running services.
# A second run changes nothing. --undo removes the fstab block and the sshd
# drop-in and leaves /state's data and the originals where they are.
#
# Stop the MPE services before running it (a file that changes during the copy
# fails the verify, and that entry is left unbound), then reboot soon after:
# writes between the copy and the reboot go to the originals, not to /state.
#
# IF /state FAILS TO MOUNT AT BOOT (device missing, filesystem unmountable):
#   - Every fstab line carries nofail, so local-fs.target does not fail and the
#     boot continues. A missing device is waited for at most 10 s
#     (x-systemd.device-timeout); an image file is not waited for.
#   - Every bind requires /state (x-systemd.requires-mounts-for=/state), so the
#     binds fail as a dependency and mount nothing. The original directories on
#     the root filesystem, as they were when this script copied them, are what
#     the system sees. The empty mountpoint is immutable, so a bind can never pick
#     up an empty /state/home/... from the bare root either.
#   - No MPE unit names /state, so they all start: the unit boots to sound with
#     the settings from the time of the copy.
#   - sshd: the drop-in lists /state keys first and /etc/ssh second. The missing
#     /state keys are logged and skipped; the host keys are the same ones.
#   - Changes made during such a boot land in the originals and are NOT merged
#     back into /state when it mounts again.
#   - To see it: `findmnt /state` prints nothing, `systemctl --failed` lists
#     state.mount and the bind units.
# If /state mounts but one source is missing, only that bind fails (its original
# shows). If the filesystem hits an error while running, errors=remount-ro makes
# it read-only: state writes fail (the atomic JSON writers keep the old file),
# sound continues.
#
# Not in this phase: mpe-state-grow (resizing a partition on first boot). There is
# no partition layout to grow yet; it comes with the image in phase 2.
#
# Test hooks (CI runs everything without root against a fake tree):
#   MPE_STATE_SETUP_ROOT  prefix for every system path (default: empty = the real /)
#   FSTAB                 fstab to edit (default: $MPE_STATE_SETUP_ROOT/etc/fstab)
#   MPE_STATE_BINDS_LIST  the bind list (default: config/platform/state-binds.list)
#   MPE_STATE_SSHD_DROPIN the drop-in path
# Sourcing the script defines the functions without running anything.

set -euo pipefail

_STATE_SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
_STATE_REPO_ROOT="$(cd "$_STATE_SCRIPT_DIR/../.." && pwd)"

ROOT="${MPE_STATE_SETUP_ROOT:-}"
FSTAB="${FSTAB:-$ROOT/etc/fstab}"
BINDS_LIST="${MPE_STATE_BINDS_LIST:-$_STATE_REPO_ROOT/config/platform/state-binds.list}"
SSHD_DROPIN="${MPE_STATE_SSHD_DROPIN:-$ROOT/etc/ssh/sshd_config.d/mpe-state.conf}"
STATE_MNT=/state
STATE_LABEL=mpe-state
STATE_OPTS="noatime,errors=remount-ro,commit=5"
BEGIN_MARK="# BEGIN mpe-state"
END_MARK="# END mpe-state"

DRY=false
UNDO=false
FORCE_FORMAT=false
DEVICE=""
IMAGE=""
SIZE=""

# --- pure helpers (tested) -------------------------------------------------

_die() { echo "ERROR: $*" >&2; exit 1; }

_run() {
    if [ "$DRY" = true ]; then
        echo "would: $*"
    else
        "$@"
    fi
}

# state_binds_read LIST USER: print "SOURCE TARGET TYPE WHEN" per entry, with
# @MPE_PI_USER@ replaced. Exits non-zero on a malformed line.
state_binds_read() {
    local list="$1" user="$2" n=0 line src tgt typ when extra
    [ -f "$list" ] || { echo "ERROR: bind list not found: $list" >&2; return 1; }
    while IFS= read -r line || [ -n "$line" ]; do
        n=$((n + 1))
        line="${line%%#*}"
        [ -n "${line//[[:space:]]/}" ] || continue
        extra=""
        read -r src tgt typ when extra <<<"$line"
        if [ -z "$when" ] || [ -n "$extra" ]; then
            echo "ERROR: $list:$n: expected 4 fields: $line" >&2; return 1
        fi
        case "$typ" in dir | file | hostkeys) ;; *)
            echo "ERROR: $list:$n: unknown TYPE '$typ'" >&2; return 1 ;;
        esac
        case "$when" in boot | early) ;; *)
            echo "ERROR: $list:$n: unknown WHEN '$when'" >&2; return 1 ;;
        esac
        case "$src" in "$STATE_MNT"/?*) ;; *)
            echo "ERROR: $list:$n: SOURCE must be under $STATE_MNT/: $src" >&2; return 1 ;;
        esac
        case "$tgt" in /?*) ;; *)
            echo "ERROR: $list:$n: TARGET must be absolute: $tgt" >&2; return 1 ;;
        esac
        printf '%s %s %s %s\n' "${src//@MPE_PI_USER@/$user}" "${tgt//@MPE_PI_USER@/$user}" "$typ" "$when"
    done <"$list"
}

# The fstab line for the /state filesystem.
state_mount_line_device() {  # UUID
    printf 'UUID=%s %s ext4 %s,nofail,x-systemd.device-timeout=10s,x-systemd.before=local-fs.target 0 2\n' \
        "$1" "$STATE_MNT" "$STATE_OPTS"
}
state_mount_line_image() {   # in-system path of the image file
    # passno 0: systemd only fscks block devices; the ext4 journal replays on mount.
    printf '%s %s ext4 loop,%s,nofail,x-systemd.before=local-fs.target 0 0\n' \
        "$1" "$STATE_MNT" "$STATE_OPTS"
}

# One bind line. nofail: a failed bind never fails the boot. requires-mounts-for:
# no /state, no bind. before=local-fs.target: nofail drops that ordering, and
# every service is ordered after local-fs.target.
state_bind_line() {  # SOURCE TARGET
    printf '%s %s none bind,nofail,x-systemd.requires-mounts-for=%s,x-systemd.before=local-fs.target 0 0\n' \
        "$1" "$2" "$STATE_MNT"
}

# state_fstab_block MOUNT_LINE: the whole marked block; bind pairs "SOURCE TARGET"
# are read from stdin, one per line.
state_fstab_block() {
    local mount_line="$1" src tgt
    echo "$BEGIN_MARK"
    echo "# Written by scripts/state/setup-state-partition.sh; --undo removes this block."
    echo "# Binds need /state; if it does not mount they fail and the originals show."
    printf '%s\n' "$mount_line"
    while read -r src tgt; do
        [ -n "$src" ] || continue
        state_bind_line "$src" "$tgt"
    done
    echo "$END_MARK"
}

# Print FILE without the marked block (byte-for-byte otherwise).
_fstab_without_block() {
    awk -v b="$BEGIN_MARK" -v e="$END_MARK" '
        $0 == b { skip = 1; next }
        skip && $0 == e { skip = 0; next }
        !skip { print }
    ' "$1"
}

_fstab_current_block() {
    awk -v b="$BEGIN_MARK" -v e="$END_MARK" '
        $0 == b { on = 1 }
        on { print }
        on && $0 == e { exit }
    ' "$1"
}

# Replace FILE atomically with stdin, keeping mode and ownership.
_write_atomic() {
    local file="$1" tmp
    tmp="$(mktemp "$(dirname "$file")/.$(basename "$file").XXXXXX")"
    cat >"$tmp"
    if [ -e "$file" ]; then
        chmod --reference="$file" "$tmp" 2>/dev/null || true
        chown --reference="$file" "$tmp" 2>/dev/null || true
    else
        chmod 644 "$tmp"
    fi
    sync "$tmp" 2>/dev/null || true
    mv -f "$tmp" "$file"
}

# fstab_apply_block FSTAB BLOCK_FILE: install the block, replacing an old one.
# Prints "unchanged" or "updated". In dry-run prints the block instead of writing.
fstab_apply_block() {
    local fstab="$1" block="$2"
    if [ -f "$fstab" ] && [ "$(_fstab_current_block "$fstab")" = "$(cat "$block")" ]; then
        echo "unchanged"
        return 0
    fi
    if [ "$DRY" = true ]; then
        echo "would: write this block to $fstab:"
        sed 's/^/    /' "$block"
        return 0
    fi
    {
        if [ -f "$fstab" ]; then
            _fstab_without_block "$fstab"
        fi
        cat "$block"
    } | _write_atomic "$fstab"
    echo "updated"
}

# fstab_remove_block FSTAB: drop the marked block. Prints "unchanged" or "removed".
fstab_remove_block() {
    local fstab="$1"
    if [ ! -f "$fstab" ] || ! grep -qxF "$BEGIN_MARK" "$fstab"; then
        echo "unchanged"
        return 0
    fi
    if [ "$DRY" = true ]; then
        echo "would: remove the mpe-state block from $fstab"
        return 0
    fi
    _fstab_without_block "$fstab" | _write_atomic "$fstab"
    echo "removed"
}

# The sshd drop-in for the host keys present in SOURCE_DIR (in-system path),
# with TARGET_DIR's copies as fallback.
state_sshd_dropin() {  # SOURCE_DIR TARGET_DIR KEYNAME...
    local src="$1" tgt="$2" k
    shift 2
    echo "# Written by scripts/state/setup-state-partition.sh; --undo removes it."
    echo "# Host keys live on /state. If /state is not mounted those files are"
    echo "# missing, sshd skips them and uses the same keys in $tgt."
    for k in "$@"; do
        echo "HostKey $src/$k"
        echo "HostKey $tgt/$k"
    done
}

_seed_marker() {  # SOURCE (in-system) -> marker path on the real tree
    local name="${1#"$STATE_MNT"/}"
    printf '%s%s/.mpe-state/seeded/%s\n' "$ROOT" "$STATE_MNT" "${name//\//__}"
}

# --- system steps -----------------------------------------------------------

_usage() {
    sed -n '2,9p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
    exit 2
}

_is_state_mounted() {
    findmnt -rn -M "$ROOT$STATE_MNT" >/dev/null 2>&1
}

# Refuse to format: root, the disk holding root, or anything mounted elsewhere.
_check_device_safe() {
    local dev="$1" rootsrc rootdisk where
    [ -b "$dev" ] || _die "$dev is not a block device"
    rootsrc="$(findmnt -rn -o SOURCE / 2>/dev/null || true)"
    rootdisk="$(lsblk -rno PKNAME "$rootsrc" 2>/dev/null | head -1 || true)"
    if [ "$(readlink -f "$dev")" = "$(readlink -f "$rootsrc" 2>/dev/null)" ]; then
        _die "$dev is the root filesystem"
    fi
    if [ -n "$rootdisk" ] && [ "$(readlink -f "$dev")" = "/dev/$rootdisk" ]; then
        _die "$dev is the whole disk that holds the root filesystem; give a partition"
    fi
    where="$(findmnt -rn -o TARGET -S "$dev" 2>/dev/null | head -1 || true)"
    if [ -n "$where" ] && [ "$where" != "$STATE_MNT" ]; then
        _die "$dev is mounted at $where"
    fi
}

# Print "reuse", "format" or "refuse:<why>" for an existing target.
_classify_target() {
    local t="$1" fstype label
    fstype="$(blkid -p -o value -s TYPE "$t" 2>/dev/null || true)"
    label="$(blkid -p -o value -s LABEL "$t" 2>/dev/null || true)"
    if [ "$fstype" = ext4 ] && [ "$label" = "$STATE_LABEL" ]; then
        echo reuse; return
    fi
    if [ -n "$fstype" ]; then
        echo "refuse:holds a ${fstype} filesystem${label:+ labelled $label}"; return
    fi
    if [ -n "$(blkid -p -o value -s PTTYPE "$t" 2>/dev/null || true)" ]; then
        echo "refuse:holds a partition table"; return
    fi
    if [ -f "$t" ] && [ ! -s "$t" ]; then
        echo format; return
    fi
    if ! cmp -s -n 1048576 "$t" /dev/zero; then
        echo "refuse:its first MiB is not empty"; return
    fi
    echo format
}

_prepare_filesystem() {
    local t real verdict
    if _is_state_mounted; then
        echo "$STATE_MNT is already mounted ($(findmnt -rn -o SOURCE -M "$ROOT$STATE_MNT" 2>/dev/null || echo '?')); not touching the filesystem"
        return
    fi
    if [ -n "$IMAGE" ]; then
        t="$IMAGE"; real="$ROOT$IMAGE"
        if [ ! -e "$real" ]; then
            [ -n "$SIZE" ] || _die "--image $IMAGE does not exist; give --size to create it"
            echo "Creating $SIZE image $IMAGE"
            _run mkdir -p "$(dirname "$real")"
            _run fallocate -l "$SIZE" "$real"
            _run chmod 600 "$real"
            _run mkfs.ext4 -q -F -L "$STATE_LABEL" "$real"
            return
        fi
        [ -f "$real" ] || _die "$IMAGE exists and is not a regular file"
    else
        t="$DEVICE"; real="$DEVICE"
        _check_device_safe "$DEVICE"
    fi
    verdict="$(_classify_target "$real")"
    case "$verdict" in
        reuse) echo "$t already holds an $STATE_LABEL filesystem; reusing it" ;;
        format)
            echo "$t is empty; formatting"
            _run mkfs.ext4 -q -F -L "$STATE_LABEL" "$real" ;;
        refuse:*)
            if [ "$FORCE_FORMAT" = true ]; then
                echo "$t ${verdict#refuse:}; formatting anyway (--force-format)"
                _run mkfs.ext4 -q -F -L "$STATE_LABEL" "$real"
            else
                _die "$t ${verdict#refuse:}. Not formatting it; pass --force-format to erase it."
            fi ;;
    esac
}

_mount_state() {
    local mnt="$ROOT$STATE_MNT"
    if _is_state_mounted; then
        echo "$STATE_MNT is mounted"
        return
    fi
    if [ ! -d "$mnt" ]; then
        _run mkdir -p "$mnt"
    fi
    if [ "$DRY" = true ] || [ -z "$(ls -A "$mnt" 2>/dev/null)" ]; then
        # Immutable while empty: with the filesystem absent, nothing (a bind, a
        # stray writer) can create /state/home/... on the bare root.
        _run chattr +i "$mnt" || echo "  note: chattr +i $STATE_MNT failed (filesystem without the flag?)"
    else
        echo "  note: $STATE_MNT is not empty on the root filesystem; leaving it mutable"
    fi
    if [ -n "$IMAGE" ]; then
        _run mount -t ext4 -o "loop,$STATE_OPTS" "$ROOT$IMAGE" "$mnt"
    else
        _run mount -t ext4 -o "$STATE_OPTS" "$DEVICE" "$mnt"
    fi
}

# Bytes needed for the entries not yet seeded, against free space on /state.
_check_space() {
    local need=0 src tgt typ when b avail
    while read -r src tgt typ when; do
        [ -e "$ROOT$tgt" ] || continue
        [ -e "$(_seed_marker "$src")" ] && continue
        b="$(du -sxb "$ROOT$tgt" 2>/dev/null | cut -f1 || echo 0)"
        need=$((need + ${b:-0}))
    done <<<"$ENTRIES"
    echo "Data to copy: $((need / 1048576)) MiB"
    if [ "$DRY" = true ] || ! _is_state_mounted; then
        return
    fi
    avail="$(df -B1 --output=avail "$ROOT$STATE_MNT" | tail -1 | tr -d ' ')"
    # 10% margin for metadata and the inode overhead of many small files.
    if [ $((need + need / 10)) -gt "$avail" ]; then
        _die "$STATE_MNT has $((avail / 1048576)) MiB free, the copy needs about $(((need + need / 10) / 1048576)) MiB"
    fi
}

RSYNC=(rsync -aHAX --numeric-ids)

# Copy TARGET's contents to SOURCE and verify. Returns 0 only for a verified copy.
_seed_entry() {
    local src="$1" tgt="$2" typ="$3" rs rt diff
    rs="$ROOT$src"; rt="$ROOT$tgt"
    if [ "$typ" = dir ]; then
        rs="$rs/"; rt="$rt/"
    fi
    _run mkdir -p "$(dirname "$ROOT$src")"
    _run "${RSYNC[@]}" --delete "$rt" "$rs"
    [ "$DRY" = true ] && return 0
    diff="$("${RSYNC[@]}" --delete -n --itemize-changes "$rt" "$rs")"
    if [ -n "$diff" ]; then
        echo "  VERIFY FAILED for $tgt (it changed during the copy?); not binding it:" >&2
        printf '%s\n' "$diff" | head -20 | sed 's/^/    /' >&2
        return 1
    fi
    return 0
}

_mark_seeded() {
    local m
    m="$(_seed_marker "$1")"
    _run mkdir -p "$(dirname "$m")"
    if [ "$DRY" = true ]; then
        echo "would: record $1 as seeded"
    else
        date -u +%Y-%m-%dT%H:%M:%SZ >"$m"
    fi
}

_seed_hostkeys() {  # SOURCE TARGET -> sets HOSTKEYS
    local src="$1" tgt="$2" f k
    HOSTKEYS=()
    for f in "$ROOT$tgt"/ssh_host_*_key; do
        [ -f "$f" ] || continue
        k="$(basename "$f")"
        HOSTKEYS+=("$k")
    done
    if [ "${#HOSTKEYS[@]}" -eq 0 ]; then
        echo "  skip: no host keys in $tgt"
        return 1
    fi
    if [ -e "$(_seed_marker "$src")" ]; then
        echo "  $tgt host keys: already on $STATE_MNT"
        return 0
    fi
    _run mkdir -p "$ROOT$src"
    _run chmod 755 "$ROOT$src"
    local files=()
    for k in "${HOSTKEYS[@]}"; do
        files+=("$ROOT$tgt/$k")
        [ -f "$ROOT$tgt/$k.pub" ] && files+=("$ROOT$tgt/$k.pub")
    done
    _run "${RSYNC[@]}" "${files[@]}" "$ROOT$src/"
    if [ "$DRY" = false ] && [ -n "$("${RSYNC[@]}" -n --itemize-changes "${files[@]}" "$ROOT$src/")" ]; then
        echo "  VERIFY FAILED for the host keys in $tgt" >&2
        return 1
    fi
    _mark_seeded "$src"
    echo "  $tgt host keys copied: ${HOSTKEYS[*]}"
}

_install_sshd_dropin() {  # SOURCE TARGET
    local new
    new="$(state_sshd_dropin "$1" "$2" "${HOSTKEYS[@]}")"
    if [ -f "$SSHD_DROPIN" ] && [ "$(cat "$SSHD_DROPIN")" = "$new" ]; then
        echo "sshd drop-in: unchanged"
        return
    fi
    if [ "$DRY" = true ]; then
        echo "would: write $SSHD_DROPIN:"
        printf '%s\n' "$new" | sed 's/^/    /'
        return
    fi
    mkdir -p "$(dirname "$SSHD_DROPIN")"
    printf '%s\n' "$new" | _write_atomic "$SSHD_DROPIN"
    if [ -z "$ROOT" ] && command -v sshd >/dev/null 2>&1; then
        if ! sshd -t 2>&1; then
            rm -f "$SSHD_DROPIN"
            _die "sshd -t rejected the drop-in; removed it again"
        fi
    fi
    if [ -f "$ROOT/etc/ssh/sshd_config" ] \
        && ! grep -qE '^[[:space:]]*Include[[:space:]]+/etc/ssh/sshd_config\.d/' "$ROOT/etc/ssh/sshd_config"; then
        echo "  note: sshd_config has no Include of sshd_config.d; the drop-in is inert" >&2
    fi
    echo "sshd drop-in: written ($SSHD_DROPIN)"
}

# The per-device boot fragment's canonical copy lives on /state (task 1.2).
_seed_boot_fragment() {
    local boot="${MPE_BOOT_DIR:-$ROOT/boot/firmware}" dst="$ROOT$STATE_MNT/boot/mpe-device.txt"
    [ -f "$boot/mpe-device.txt" ] || return 0
    [ -e "$dst" ] && return 0
    _run mkdir -p "$(dirname "$dst")"
    _run cp -p "$boot/mpe-device.txt" "$dst"
    echo "boot fragment: canonical copy now at $STATE_MNT/boot/mpe-device.txt"
}

_mount_line() {
    local uuid
    if [ -n "$IMAGE" ]; then
        state_mount_line_image "$IMAGE"
        return
    fi
    uuid="$(blkid -p -o value -s UUID "$DEVICE" 2>/dev/null || true)"
    if [ -z "$uuid" ]; then
        [ "$DRY" = true ] || _die "no filesystem UUID on $DEVICE"
        uuid="<uuid-after-format>"
    fi
    state_mount_line_device "$uuid"
}

_daemon_reload() {
    if [ -z "$ROOT" ]; then
        _run systemctl daemon-reload
    fi
}

_undo() {
    echo "Removing the mpe-state fstab block and sshd drop-in."
    local r
    r="$(fstab_remove_block "$FSTAB")"
    echo "fstab: $r"
    if [ -f "$SSHD_DROPIN" ]; then
        _run rm -f "$SSHD_DROPIN"
        echo "sshd drop-in: removed"
    fi
    [ "$r" = unchanged ] || _daemon_reload
    echo "Left in place: $STATE_MNT and its data, every original directory."
    if _is_state_mounted; then
        echo "$STATE_MNT stays mounted until the next boot; the binds stay active until then too."
    fi
}

main() {
    while [ $# -gt 0 ]; do
        case "$1" in
            --device) DEVICE="${2:?--device needs a path}"; shift 2 ;;
            --image) IMAGE="${2:?--image needs a path}"; shift 2 ;;
            --size) SIZE="${2:?--size needs a value, e.g. 4G}"; shift 2 ;;
            --dry-run) DRY=true; shift ;;
            --undo) UNDO=true; shift ;;
            --force-format) FORCE_FORMAT=true; shift ;;
            -h | --help) _usage ;;
            *) echo "Unknown option: $1" >&2; _usage ;;
        esac
    done

    if [ "$DRY" = false ] && [ "$(id -u)" -ne 0 ]; then
        _die "run as root (sudo $0), or add --dry-run"
    fi
    [ "$DRY" = true ] && echo "DRY RUN: nothing will be changed."

    if [ "$UNDO" = true ]; then
        _undo
        return 0
    fi

    if [ -n "$DEVICE" ] && [ -n "$IMAGE" ]; then
        _die "give --device or --image, not both"
    fi
    [ -n "$DEVICE" ] || [ -n "$IMAGE" ] || _die "give --device PARTITION or --image FILE --size SIZE"
    case "$IMAGE" in "" | /*) ;; *) _die "--image must be an absolute path" ;; esac
    command -v rsync >/dev/null 2>&1 || _die "rsync is not installed"

    # shellcheck source=SCRIPTDIR/../lib/appliance-user.sh
    source "$_STATE_REPO_ROOT/scripts/lib/appliance-user.sh"
    local user
    user="$(MPE_APPLIANCE_ENV_FILE="${MPE_APPLIANCE_ENV_FILE:-$ROOT/etc/mpe/mpe.env}" mpe_appliance_user)" || exit 1
    ENTRIES="$(state_binds_read "$BINDS_LIST" "$user")" || exit 1
    echo "Appliance user: $user"
    if [ -n "$IMAGE" ]; then
        # An image under a bind target would be hidden by its own bind (a cycle).
        local _s _t _r
        while read -r _s _t _r; do
            case "$IMAGE" in "$_t"/* | "$STATE_MNT"/*)
                _die "--image $IMAGE lies under $_t, which is itself bound from $STATE_MNT; put it elsewhere (e.g. /var/lib/mpe-state.img)" ;;
            esac
        done <<<"$ENTRIES"
    fi

    _prepare_filesystem
    _mount_state
    _check_space

    local binds="" src tgt typ when have_keys=false hk_src="" hk_tgt=""
    HOSTKEYS=()
    while read -r src tgt typ when; do
        echo "- $tgt ($typ, $when)"
        if [ "$typ" = hostkeys ]; then
            if _seed_hostkeys "$src" "$tgt"; then
                have_keys=true; hk_src="$src"; hk_tgt="$tgt"
            fi
            continue
        fi
        if [ ! -e "$ROOT$tgt" ] && [ ! -L "$ROOT$tgt" ]; then
            echo "  skip: $tgt does not exist, nothing to keep (re-run once it does)"
            continue
        fi
        if [ -L "$ROOT$tgt" ]; then
            echo "  skip: $tgt is a symlink; not binding over it" >&2
            continue
        fi
        if [ "$typ" = dir ] && [ ! -d "$ROOT$tgt" ]; then
            echo "  skip: $tgt is not a directory" >&2; continue
        fi
        if [ "$typ" = file ] && [ ! -f "$ROOT$tgt" ]; then
            echo "  skip: $tgt is not a regular file" >&2; continue
        fi
        if [ -e "$(_seed_marker "$src")" ]; then
            echo "  already on $STATE_MNT"
        elif _seed_entry "$src" "$tgt" "$typ"; then
            _mark_seeded "$src"
            echo "  copied to $src"
        else
            continue
        fi
        if [ "$when" = boot ]; then
            binds="${binds}${src} ${tgt}"$'\n'
        else
            echo "  seeded only: bound by the initramfs in phase 2 (systemd reads it before fstab)"
        fi
    done <<<"$ENTRIES"

    if [ "$have_keys" = true ]; then
        _install_sshd_dropin "$hk_src" "$hk_tgt"
    fi
    _seed_boot_fragment

    local block r
    block="$(mktemp)"
    # shellcheck disable=SC2064
    trap "rm -f '$block'" EXIT
    state_fstab_block "$(_mount_line)" <<<"$binds" >"$block"
    r="$(fstab_apply_block "$FSTAB" "$block")"
    if [ "$r" = unchanged ] || [ "$r" = updated ]; then
        echo "fstab: $r"
    else
        printf '%s\n' "$r"
    fi
    [ "$r" = unchanged ] || _daemon_reload

    echo ""
    if [ "$DRY" = true ]; then
        echo "Dry run finished; nothing was changed."
    elif [ "$r" = unchanged ]; then
        echo "Nothing changed. Check after a boot: findmnt $STATE_MNT; findmnt -R -o TARGET,SOURCE | grep $STATE_MNT"
    else
        echo "Done. Reboot to activate the binds. Undo: sudo $0 --undo"
    fi
}

if [ "${BASH_SOURCE[0]}" = "$0" ]; then
    main "$@"
fi
