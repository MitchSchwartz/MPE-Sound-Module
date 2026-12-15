#!/usr/bin/env bash
# Idempotently configure the boot config for the Freenove 5″ DSI touch panel.
# Sets dtoverlay=vc4-kms-dsi-7inch and disables display_auto_detect (commented).
#
# The overlay line lives in the per-device fragment mpe-device.txt (block "dsi"),
# which config.txt includes; see scripts/lib/boot-fragment.sh and
# docs/STATE-PARTITION.md. The first run moves an overlay line already in
# config.txt into the fragment. Two edits stay in config.txt, in place, because a
# later line cannot undo them: display_auto_detect=1 and any other active
# dtoverlay= line are commented out (except the USB gadget's dwc2 peripheral
# line, which apply-usb-gadget-config.sh owns).
#
# Usage (on Pi, root):
#   sudo ./scripts/apply-dsi-config.sh [--dry-run] [--verify]
#
# See docs/PI5-PLAYER-SETUP-LOG.md §C3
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
OVERLAY="vc4-kms-dsi-7inch"
BLOCK=dsi
MARKER='# Freenove 5″ DSI touch — apply-dsi-config.sh'

while [ $# -gt 0 ]; do
    case "$1" in
        --dry-run) DRY=true; shift ;;
        --verify) VERIFY=true; shift ;;
        # The board, instead of the device tree (an offline image build has none).
        --platform) mpe_platform_arg "${2:-}" || exit 2; shift 2 ;;
        -h|--help)
            echo "Usage: sudo $0 [--dry-run] [--verify] [--platform pi4|pi5]" >&2
            exit 0
            ;;
        *) echo "Unknown option: $1" >&2; exit 2 ;;
    esac
done

if [ "$VERIFY" = true ] && [ "$DRY" = true ]; then
    echo "ERROR: --verify and --dry-run are mutually exclusive." >&2
    exit 2
fi

mpe_offline_require_platform || exit 2
if ! mpe_is_raspberry_pi; then
    echo "apply-dsi-config: not a Raspberry Pi — skipping" >&2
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

if [ "$VERIFY" = true ]; then
    if ! grep -qE "^[[:space:]]*dtoverlay=${OVERLAY}" "$CONFIG" \
        && ! { mpe_boot_include_present "$CONFIG" && grep -qE "^[[:space:]]*dtoverlay=${OVERLAY}" "$FRAGMENT" 2>/dev/null; }; then
        _verify_fail "missing active dtoverlay=${OVERLAY} in $FRAGMENT (included from $CONFIG) or $CONFIG"
    fi
    if grep -qE '^[[:space:]]*display_auto_detect=1' "$CONFIG"; then
        _verify_fail "display_auto_detect=1 is still active (should be commented out)"
    fi
    echo "apply-dsi-config --verify: ok ($CONFIG)"
    exit 0
fi

plat="$(mpe_detect_pi_platform)"
echo "apply-dsi-config: platform=$plat model=$(mpe_pi_model_string)"

work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
mpe_boot_fragment_read >"$work/frag.old"

# 1. Move overlay lines already in config.txt into the fragment. This runs before
#    step 2, which would otherwise see the line as "another overlay".
mpe_boot_extract "$CONFIG" "^dtoverlay=${OVERLAY}" "$MARKER" "$work/cfg.1" "$work/pairs"
pairs=()
while IFS= read -r p; do pairs+=("$p"); done <"$work/pairs"
if [ "${#pairs[@]}" -gt 0 ]; then
    echo "Moving ${#pairs[@]} DSI overlay line(s) from config.txt into $MPE_BOOT_FRAGMENT_NAME"
fi

# 2. In-place disables in config.txt (unchanged behaviour).
: >"$work/cfg.2"
while IFS= read -r line || [ -n "$line" ]; do
    stripped="${line#"${line%%[![:space:]]*}"}"
    case "$stripped" in
        display_auto_detect=1)
            echo "#${stripped}  # disabled by apply-dsi-config.sh" >>"$work/cfg.2"
            continue
            ;;
        dtoverlay=dwc2,dr_mode=peripheral*)
            # The USB gadget's line: apply-usb-gadget-config.sh moves it to the
            # fragment. Disabling it here used to switch the gadget off whenever
            # this script ran after that one.
            ;;
        dtoverlay=*)
            echo "# ${stripped}  # disabled by apply-dsi-config.sh" >>"$work/cfg.2"
            continue
            ;;
    esac
    printf '%s\n' "$line" >>"$work/cfg.2"
done <"$work/cfg.1"

# 3. The fragment block.
mpe_fragment_without_block "$BLOCK" <"$work/frag.old" >"$work/frag.rest"
if mpe_fragment_has_block "$BLOCK" <"$work/frag.old" && [ "${#pairs[@]}" -eq 0 ]; then
    cp "$work/frag.old" "$work/frag.new"
else
    [ "${#pairs[@]}" -gt 0 ] || pairs=("all"$'\t'"dtoverlay=${OVERLAY}")
    { cat "$work/frag.rest"; mpe_fragment_block "$BLOCK" "${pairs[@]}"; } >"$work/frag.new"
fi

# 4. config.txt includes the fragment.
mpe_boot_with_include "$work/cfg.2" >"$work/cfg.new"

cfg_changed=false; frag_changed=false
cmp -s "$work/cfg.new" "$CONFIG" || cfg_changed=true
cmp -s "$work/frag.new" "$work/frag.old" || frag_changed=true
if mpe_state_mounted && ! cmp -s "$work/frag.new" "$FRAGMENT"; then
    frag_changed=true  # the boot copy lags the canonical one
fi

if [ "$cfg_changed" = false ] && [ "$frag_changed" = false ]; then
    echo "DSI overlay already configured — no change"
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
    mpe_boot_rw_run "$(dirname "$CONFIG")" cp "$CONFIG" "${CONFIG}.bak.$(date +%Y%m%d%H%M%S)"
    mpe_boot_install_file "$work/cfg.new" "$CONFIG"
    echo "Updated $CONFIG (backup saved alongside)"
fi
echo "Reboot required for overlay changes."
