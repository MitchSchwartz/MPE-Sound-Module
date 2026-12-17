#!/usr/bin/env bash
# List every write that landed outside /state on the boot=mpe root.
# Update plan §1 "Confirm empirically" and task 2.2. Installed as
# /usr/lib/mpe/overlay-audit; runs on the appliance as any user (root sees all).
#
# The root is a squashfs with an overlay whose upper layer is a tmpfs
# (/run/mpe-overlay/rw/upper). Anything there was written by something running on
# this boot and is lost at reboot. On a correct image, after an hour of play, the
# list is empty (the hardware gate for task 2.2) or holds only writes the plan
# accepts as runtime.
#
# Output, one line per entry, sorted by path:
#   KIND<TAB>BYTES<TAB>/path/in/the/root
# KIND: file, symlink, deleted (an overlay whiteout: a file from the image was
# removed), opaque (a directory from the image was replaced), dir (only with
# --all: directories are listed only when asked, since copy-up creates parents),
# other (fifo, socket, device).
#
# Usage: overlay-audit [--upper DIR] [--all] [--check] [--count]
#   --check   exit 1 when anything is listed (for gates and the report bundle)
#   --count   print only the number of entries
# Exit 2 when the upper directory is not there (not a boot=mpe root).

set -euo pipefail

UPPER="${MPE_OVERLAY_UPPER:-/run/mpe-overlay/rw/upper}"
ALL=false
CHECK=false
COUNT=false

while [ $# -gt 0 ]; do
    case "$1" in
        --upper) UPPER="${2:?--upper needs a directory}"; shift 2 ;;
        --all) ALL=true; shift ;;
        --check) CHECK=true; shift ;;
        --count) COUNT=true; shift ;;
        -h | --help) sed -n '2,24p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
        *) echo "overlay-audit: unknown option $1" >&2; exit 2 ;;
    esac
done

if [ ! -d "$UPPER" ]; then
    echo "overlay-audit: no overlay upper directory at $UPPER (not a boot=mpe root?)" >&2
    exit 2
fi

_opaque() {  # DIR: overlayfs marks a replaced directory with an xattr
    command -v getfattr >/dev/null 2>&1 || return 1
    local v
    for attr in trusted.overlay.opaque user.overlay.opaque; do
        v="$(getfattr -n "$attr" --only-values "$1" 2>/dev/null || true)"
        [ "$v" = y ] && return 0
    done
    return 1
}

list_entries() {
    local kind size path rel
    while IFS= read -r -d '' rec; do
        kind="${rec%%|*}"; rec="${rec#*|}"
        size="${rec%%|*}"; rel="${rec#*|}"
        path="/$rel"
        case "$kind" in
            f) echo -e "file\t$size\t$path" ;;
            l) echo -e "symlink\t$size\t$path" ;;
            c) echo -e "deleted\t0\t$path" ;;
            d)
                if _opaque "$UPPER/$rel"; then
                    echo -e "opaque\t0\t$path"
                elif [ "$ALL" = true ]; then
                    echo -e "dir\t0\t$path"
                fi ;;
            *) echo -e "other\t$size\t$path" ;;
        esac
    done < <(find "$UPPER" -mindepth 1 -printf '%y|%s|%P\0')
}

out="$(list_entries | LC_ALL=C sort -t$'\t' -k3)"
n=0
[ -z "$out" ] || n="$(printf '%s\n' "$out" | wc -l)"

if [ "$COUNT" = true ]; then
    echo "$n"
else
    [ -z "$out" ] || printf '%s\n' "$out"
fi
if [ "$CHECK" = true ] && [ "$n" -gt 0 ]; then
    exit 1
fi
exit 0
