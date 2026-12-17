#!/usr/bin/env bash
# Idempotently set dwc2 USB-C peripheral mode for UAC2 gadget (usb-host profile).
#
# Pi 5: RP1 USB-A host ports (Sound Blaster, LUMI) stay host — only SoC USB-C flips.
# Pi 4: peripheral belongs under [pi4] only (not [all]) — see docs/USB-AUDIO-HOST.md.
#
# The overlay line lives in the per-device fragment mpe-device.txt (block
# "usb-gadget"), which config.txt includes; see scripts/lib/boot-fragment.sh and
# docs/STATE-PARTITION.md. The first run moves a peripheral line already in
# config.txt into the fragment and leaves config.txt otherwise byte-identical.
# An active dr_mode=host line in config.txt is commented out in place (a later
# overlay line cannot undo an earlier one).
#
# Usage (on Pi, root):
#   sudo ./scripts/apply-usb-gadget-config.sh [--dry-run] [--verify] [--remove]
#     --remove  drop the usb-gadget block from the fragment (no peripheral overlay)
#
# Reboot with USB-C data unplugged from the laptop, then plug in after SSH is up.
#
# Test hooks: MPE_BOOT_DIR, MPE_STATE_ROOT, MPE_STATE_MOUNTED (boot-fragment.sh),
# MPE_DT_MODEL_FILE (detect-pi-platform.sh).

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib/detect-pi-platform.sh
source "$SCRIPT_DIR/lib/detect-pi-platform.sh"
# shellcheck source=lib/boot-fragment.sh
source "$SCRIPT_DIR/lib/boot-fragment.sh"

DRY=false
VERIFY=false
REMOVE=false
PERIPHERAL='dtoverlay=dwc2,dr_mode=peripheral'
BLOCK=usb-gadget
MARKER='# MPE USB host audio — apply-usb-gadget-config.sh'

while [ $# -gt 0 ]; do
    case "$1" in
        --dry-run) DRY=true; shift ;;
        --verify) VERIFY=true; shift ;;
        --remove) REMOVE=true; shift ;;
        -h|--help)
            echo "Usage: sudo $0 [--dry-run] [--verify] [--remove]" >&2
            exit 0
            ;;
        *) echo "Unknown option: $1" >&2; exit 2 ;;
    esac
done

if [ "$VERIFY" = true ] && { [ "$DRY" = true ] || [ "$REMOVE" = true ]; }; then
    echo "ERROR: --verify cannot be combined with --dry-run or --remove." >&2
    exit 2
fi

if ! mpe_is_raspberry_pi; then
    echo "apply-usb-gadget-config: not a Raspberry Pi — skipping" >&2
    exit 0
fi

CONFIG="$(mpe_boot_config_path)"
if [ ! -f "$CONFIG" ]; then
    echo "ERROR: config.txt not found under $(mpe_boot_dir) (or /boot/firmware, /boot)" >&2
    exit 1
fi
FRAGMENT="$(mpe_boot_fragment_path)"

if [ "$(id -u)" -ne 0 ] && [ "$VERIFY" = false ] && [ "$DRY" = false ]; then
    echo "ERROR: run as root (sudo $0)" >&2
    exit 1
fi

_verify_fail() {
    echo "VERIFY FAIL: $*" >&2
    exit 1
}

_active_in() {  # REGEX FILE
    grep -qE "^[[:space:]]*$1" "$2" 2>/dev/null
}

_has_active_host() { _active_in 'dtoverlay=dwc2,dr_mode=host' "$CONFIG"; }

if [ "$VERIFY" = true ]; then
    if _active_in "$PERIPHERAL" "$CONFIG"; then
        where="$CONFIG"
    elif mpe_boot_include_present "$CONFIG" && _active_in "$PERIPHERAL" "$FRAGMENT"; then
        where="$FRAGMENT"
    else
        _verify_fail "missing active $PERIPHERAL in $FRAGMENT (included from $CONFIG) or $CONFIG"
    fi
    if _has_active_host; then
        _verify_fail "dtoverlay=dwc2,dr_mode=host still active (conflicts with gadget)"
    fi
    echo "apply-usb-gadget-config --verify: ok ($where)"
    exit 0
fi

plat="$(mpe_detect_pi_platform)"
echo "apply-usb-gadget-config: platform=$plat model=$(mpe_pi_model_string)"

work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
mpe_boot_fragment_read >"$work/frag.old"

# 1. Move peripheral lines already in config.txt into the fragment.
mpe_boot_extract "$CONFIG" "^$PERIPHERAL" "$MARKER" "$work/cfg.1" "$work/pairs"
pairs=()
while IFS= read -r p; do pairs+=("$p"); done <"$work/pairs"
if [ "${#pairs[@]}" -gt 0 ]; then
    echo "Moving ${#pairs[@]} peripheral line(s) from config.txt into $MPE_BOOT_FRAGMENT_NAME"
fi

# 2. Comment out an active host line (in place: it cannot be undone from later).
: >"$work/cfg.2"
while IFS= read -r line || [ -n "$line" ]; do
    stripped="${line#"${line%%[![:space:]]*}"}"
    if [ "$REMOVE" = false ] && [ "$stripped" = 'dtoverlay=dwc2,dr_mode=host' ]; then
        echo "#$stripped  # disabled by apply-usb-gadget-config.sh" >>"$work/cfg.2"
    else
        printf '%s\n' "$line" >>"$work/cfg.2"
    fi
done <"$work/cfg.1"

# 3. The fragment block.
mpe_fragment_without_block "$BLOCK" <"$work/frag.old" >"$work/frag.rest"
if [ "$REMOVE" = true ]; then
    cp "$work/frag.rest" "$work/frag.new"
elif mpe_fragment_has_block "$BLOCK" <"$work/frag.old" && [ "${#pairs[@]}" -eq 0 ]; then
    cp "$work/frag.old" "$work/frag.new"
else
    if [ "${#pairs[@]}" -eq 0 ]; then
        case "$plat" in
            pi4) pairs=("[pi4]"$'\t'"$PERIPHERAL") ;;
            pi5) pairs=("[pi5]"$'\t'"$PERIPHERAL") ;;
            *) pairs=("all"$'\t'"$PERIPHERAL") ;;
        esac
    fi
    { cat "$work/frag.rest"; mpe_fragment_block "$BLOCK" "${pairs[@]}"; } >"$work/frag.new"
fi

# 4. config.txt includes the fragment (not needed just to remove a block).
if [ "$REMOVE" = true ] && ! mpe_boot_include_present "$work/cfg.2"; then
    cp "$work/cfg.2" "$work/cfg.new"
else
    mpe_boot_with_include "$work/cfg.2" >"$work/cfg.new"
fi

cfg_changed=false; frag_changed=false
cmp -s "$work/cfg.new" "$CONFIG" || cfg_changed=true
cmp -s "$work/frag.new" "$work/frag.old" || frag_changed=true
if mpe_state_mounted && ! cmp -s "$work/frag.new" "$FRAGMENT"; then
    frag_changed=true  # the boot copy lags the canonical one
fi

if [ "$cfg_changed" = false ] && [ "$frag_changed" = false ]; then
    if [ "$REMOVE" = true ]; then
        echo "no usb-gadget block in $MPE_BOOT_FRAGMENT_NAME — no change"
    else
        echo "dwc2 peripheral already configured — no change"
    fi
    exit 0
fi

if [ "$DRY" = true ]; then
    if [ "$cfg_changed" = true ]; then
        echo "would change $CONFIG:"
        diff -u "$CONFIG" "$work/cfg.new" | tail -n +3 || true
    fi
    if [ "$frag_changed" = true ]; then
        echo "would write $MPE_BOOT_FRAGMENT_NAME:"
        cat "$work/frag.new"
    fi
    exit 0
fi

# Fragment first: config.txt's include then points at a file that already exists.
if [ "$frag_changed" = true ]; then
    mpe_boot_fragment_commit "$work/frag.new"
fi
if [ "$cfg_changed" = true ]; then
    mpe_boot_rw_run "$(dirname "$CONFIG")" cp "$CONFIG" "${CONFIG}.bak.usb-gadget.$(date +%Y%m%d%H%M%S)"
    mpe_boot_install_file "$work/cfg.new" "$CONFIG"
    echo "Updated $CONFIG (backup saved alongside)"
fi
if [ "$REMOVE" = true ]; then
    echo "Reboot required: the dwc2 peripheral overlay is no longer loaded."
else
    echo "Reboot required. Unplug USB-C data from the laptop before reboot."
fi
