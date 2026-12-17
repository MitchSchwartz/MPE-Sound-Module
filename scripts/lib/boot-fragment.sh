#!/usr/bin/env bash
# shellcheck shell=bash
# Per-device boot lines live in mpe-device.txt beside config.txt, not in config.txt.
#
# config.txt ends with one include (under [all], so no earlier section filter
# makes it conditional):
#     [all]
#     include mpe-device.txt
# mpe-device.txt holds one marked block per feature, each owned by one script:
#     # BEGIN usb-gadget
#     [pi5]
#     dtoverlay=dwc2,dr_mode=peripheral
#     [all]
#     # END usb-gadget
# A block that opens a section filter closes it with [all], so the next block is
# never conditional on it.
#
# Canonical copy: when /state is mounted the scripts edit /state/boot/mpe-device.txt
# and copy it into the boot partition; otherwise they edit the boot copy. An A/B
# slot has its own boot partition, so the /state copy is what survives an update.
#
# Test hooks: MPE_BOOT_DIR (directory holding config.txt), MPE_STATE_ROOT
# (default /state), MPE_STATE_MOUNTED (1/0; default: ask mountpoint).

MPE_BOOT_FRAGMENT_NAME="mpe-device.txt"
MPE_BOOT_INCLUDE_LINE="include $MPE_BOOT_FRAGMENT_NAME"

mpe_boot_dir() {
    if [ -n "${MPE_BOOT_DIR:-}" ]; then
        printf '%s\n' "$MPE_BOOT_DIR"
    elif [ -f /boot/firmware/config.txt ]; then
        echo /boot/firmware
    else
        echo /boot
    fi
}

mpe_boot_config_path() { printf '%s/config.txt\n' "$(mpe_boot_dir)"; }
mpe_boot_fragment_path() { printf '%s/%s\n' "$(mpe_boot_dir)" "$MPE_BOOT_FRAGMENT_NAME"; }

mpe_state_mounted() {
    case "${MPE_STATE_MOUNTED:-}" in
        1) return 0 ;;
        0) return 1 ;;
    esac
    mountpoint -q "${MPE_STATE_ROOT:-/state}" 2>/dev/null
}

mpe_boot_fragment_canonical() {
    printf '%s/boot/%s\n' "${MPE_STATE_ROOT:-/state}" "$MPE_BOOT_FRAGMENT_NAME"
}

# True when CONFIG has the include line, uncommented.
mpe_boot_include_present() {
    grep -qE "^[[:space:]]*include[[:space:]]+${MPE_BOOT_FRAGMENT_NAME//./\\.}[[:space:]]*$" "$1" 2>/dev/null
}

# Print CONFIG with the include appended if missing (otherwise unchanged).
mpe_boot_with_include() {
    local cfg="$1"
    cat "$cfg"
    mpe_boot_include_present "$cfg" && return 0
    # A file without a final newline would glue the next line onto its last one.
    if [ -s "$cfg" ] && [ -n "$(tail -c1 "$cfg")" ]; then
        echo ""
    fi
    echo "# Per-device lines (USB gadget, DSI panel): scripts/lib/boot-fragment.sh"
    echo "[all]"
    echo "$MPE_BOOT_INCLUDE_LINE"
}

# The current fragment: the canonical copy when /state is mounted and has one,
# else the boot partition's copy, else nothing.
mpe_boot_fragment_read() {
    local canon boot
    canon="$(mpe_boot_fragment_canonical)"
    boot="$(mpe_boot_fragment_path)"
    if mpe_state_mounted && [ -f "$canon" ]; then
        cat "$canon"
    elif [ -f "$boot" ]; then
        cat "$boot"
    fi
}

# mpe_fragment_has_block NAME < fragment
mpe_fragment_has_block() {
    grep -qxF "# BEGIN $1"
}

# mpe_fragment_without_block NAME < fragment: the fragment minus that block.
mpe_fragment_without_block() {
    awk -v b="# BEGIN $1" -v e="# END $1" '
        $0 == b { skip = 1; next }
        skip && $0 == e { skip = 0; next }
        !skip { print }
    '
}

# mpe_fragment_block NAME "SECTION<TAB>LINE"...: a block. SECTION "all" needs no header.
mpe_fragment_block() {
    local name="$1" cur="all" pair sec line
    shift
    echo "# BEGIN $name"
    for pair in "$@"; do
        sec="${pair%%$'\t'*}"
        line="${pair#*$'\t'}"
        if [ "$sec" != "$cur" ]; then
            echo "$sec"
            cur="$sec"
        fi
        echo "$line"
    done
    [ "$cur" = all ] || echo "[all]"
    echo "# END $name"
}

# mpe_boot_extract CONFIG REGEX MARKER NEWCONFIG PAIRS
# Moves every active line matching REGEX (whole stripped line) out of CONFIG.
# Writes the rest to NEWCONFIG, byte for byte, and one "SECTION<TAB>LINE" per
# moved line to PAIRS (SECTION is the last [...] header before it, or "all").
# Also drops the comment MARKER a script wrote right before the line, the blank
# line before that, and a [pi4]/[pi5] header between MARKER and the line when
# nothing but comments and blanks follow it before the next section or EOF.
mpe_boot_extract() {
    local cfg="$1" re="$2" marker="$3" out="$4" pairs="$5"
    : >"$pairs"
    awk -v re="$re" -v marker="$marker" -v pairs="$pairs" '
        { L[NR] = $0 }
        END {
            sec = "[all]"
            for (i = 1; i <= NR; i++) {
                s = L[i]; sub(/^[ \t]+/, "", s); sub(/[ \t\r]+$/, "", s)
                if (s ~ /^\[[^]]*\]/) { sec = s; continue }
                if (s !~ re) continue
                drop[i] = 1
                printf "%s\t%s\n", (sec == "[all]" ? "all" : sec), s >> pairs
                j = i - 1; hdr = 0
                if (j >= 2 && L[j] ~ /^\[pi[45]\]$/ && L[j - 1] == marker) { hdr = j; j-- }
                if (j >= 1 && L[j] == marker) {
                    drop[j] = 1
                    if (j >= 2 && L[j - 1] == "") drop[j - 1] = 1
                    if (hdr) {
                        alone = 1
                        for (k = i + 1; k <= NR; k++) {
                            t = L[k]; sub(/^[ \t]+/, "", t)
                            if (t == "" || t ~ /^#/) continue
                            if (t ~ /^\[/) break
                            alone = 0; break
                        }
                        if (alone) drop[hdr] = 1
                    }
                }
            }
            for (i = 1; i <= NR; i++) if (!drop[i]) print L[i]
        }
    ' "$cfg" >"$out"
}

# mpe_boot_rw_run DIR CMD...: run CMD with DIR's filesystem writable.
# On the A/B image /boot/firmware is mounted read-only (docs/BOOT-MPE.md). When
# DIR sits on a read-only mount, remount it read-write, run CMD, then sync and
# remount it read-only again from an EXIT trap, so it goes back to read-only even
# when CMD fails. On any other mount (a mutable root, a rw boot partition, /state)
# CMD just runs: no findmnt result, no remount. Returns CMD's status.
# Test hooks: MPE_FINDMNT, MPE_MOUNT_CMD (default findmnt, mount).
mpe_boot_rw_run() {
    local dir="$1" target opts
    shift
    target="$("${MPE_FINDMNT:-findmnt}" -rn -o TARGET --target "$dir" 2>/dev/null | head -n 1 || true)"
    opts="$("${MPE_FINDMNT:-findmnt}" -rn -o OPTIONS --target "$dir" 2>/dev/null | head -n 1 || true)"
    case ",$opts," in
        *,ro,*) ;;
        *) "$@"; return ;;
    esac
    (
        # shellcheck disable=SC2064  # expand target now
        trap "sync; \"\${MPE_MOUNT_CMD:-mount}\" -o remount,ro '$target' \
            || echo 'WARNING: could not remount $target read-only' >&2" EXIT
        if ! "${MPE_MOUNT_CMD:-mount}" -o remount,rw "$target"; then
            echo "ERROR: cannot remount $target read-write" >&2
            exit 1
        fi
        "$@"
    )
}

_mpe_boot_install_file_raw() {
    local src="$1" dst="$2" tmp
    mkdir -p "$(dirname "$dst")"
    tmp="$(mktemp "$(dirname "$dst")/.$(basename "$dst").XXXXXX")"
    cat "$src" >"$tmp"
    chmod 644 "$tmp" 2>/dev/null || true
    sync "$tmp" 2>/dev/null || true
    mv -f "$tmp" "$dst"
}

# Replace FILE with SRC atomically (temp file in the same directory, then rename),
# remounting a read-only boot partition for the write (mpe_boot_rw_run).
mpe_boot_install_file() {
    local src="$1" dst="$2" dir
    dir="$(dirname "$dst")"
    [ -d "$dir" ] || mkdir -p "$dir"
    mpe_boot_rw_run "$dir" _mpe_boot_install_file_raw "$src" "$dst"
}

# mpe_boot_fragment_commit NEWFILE: store a new fragment. With /state mounted the
# canonical copy is written first, then copied into the boot partition.
# Prints what changed; prints nothing when both copies already match.
mpe_boot_fragment_commit() {
    local new="$1" boot canon
    boot="$(mpe_boot_fragment_path)"
    if mpe_state_mounted; then
        canon="$(mpe_boot_fragment_canonical)"
        if ! cmp -s "$new" "$canon"; then
            mpe_boot_install_file "$new" "$canon"
            echo "Updated $canon"
        fi
    fi
    if ! cmp -s "$new" "$boot"; then
        mpe_boot_install_file "$new" "$boot"
        echo "Updated $boot"
    fi
}

# Copy the canonical fragment into the boot partition when they differ (for a
# boot or install step; the apply-* scripts commit both copies themselves).
mpe_boot_fragment_sync() {
    local canon boot
    mpe_state_mounted || return 0
    canon="$(mpe_boot_fragment_canonical)"
    boot="$(mpe_boot_fragment_path)"
    [ -f "$canon" ] || return 0
    if ! cmp -s "$canon" "$boot"; then
        mpe_boot_install_file "$canon" "$boot"
        echo "Updated $boot from $canon"
    fi
}
