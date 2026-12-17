#!/usr/bin/env bash
# Pull device-specific state off the appliance into a portable state/ tree.
#
#   ./scripts/provision/capture-external-state.sh [OUTPUT_DIR]
#   ./scripts/provision/capture-external-state.sh --check [OUTPUT_DIR]
#   ./scripts/provision/capture-external-state.sh --local [OUTPUT_DIR]
#   ./scripts/provision/capture-external-state.sh --local --stdout   (tar of the capture on stdout)
#
# READ-ONLY ON THE DEVICE. Laptop mode never changes the appliance: no git stash,
# checkout, fetch or reset in its checkout, no scratch files left behind. It asks
# the device to build the capture in RAM (--local --stdout), streams it back as a
# tar, and the scratch directory is removed on exit. If the device's checkout is too
# old to do that, the script refuses and says so; updating the checkout is the
# owner's act, never a side effect of taking a backup.
#
# Default OUTPUT_DIR (laptop): state/<host-label>-YYYY-MM-DD beside repo
# Default OUTPUT_DIR (--local on Pi): state/local-YYYY-MM-DD beside repo
#
# Superset of backup-appliance-state.sh — use this for golden-image workflows.
# See docs/PI4-GOLDEN-IMAGE.md

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
PATHS_LIST="${MPE_EXTERNAL_STATE_PATHS_LIST:-$REPO_ROOT/config/platform/external-state-paths.list}"

# Bump when capture output shape changes — _verify_capture_artifacts enforces this.
CAPTURE_SCHEMA_VERSION=2

CHECK=false
LOCAL=false
STDOUT=false
OUTPUT=""

while [ $# -gt 0 ]; do
    case "$1" in
        --check) CHECK=true; shift ;;
        --local) LOCAL=true; shift ;;
        --stdout) STDOUT=true; shift ;;
        -*) echo "Unknown option: $1" >&2; exit 2 ;;
        *)
            if [ -n "$OUTPUT" ]; then
                echo "ERROR: unexpected argument: $1" >&2
                exit 2
            fi
            OUTPUT="$1"
            shift
            ;;
    esac
done

_read_paths() {
    [ -f "$PATHS_LIST" ] || { echo "ERROR: missing $PATHS_LIST" >&2; exit 1; }
    grep -v '^#' "$PATHS_LIST" | grep -v '^[[:space:]]*$' || true
}

_is_never_capture() {
    local rel="$1"
    case "$rel" in
        .ssh|.ssh/*|*/.ssh|*/.ssh/*) return 0 ;;
    esac
    case "$rel" in
        .mpe_clock_*.json) return 0 ;;
    esac
    case "$rel" in
        */tailscale/*|tailscale/*|var/lib/tailscale/*) return 0 ;;
    esac
    return 1
}

# shellcheck source=../lib/secret-patterns.sh
source "$SCRIPT_DIR/../lib/secret-patterns.sh"

_credential_scan() {
    if grep -rqiE "$MPE_SECRET_REGEX" "$1" 2>/dev/null; then
        echo "ERROR: credential-shaped content in captured state — refusing to write." >&2
        echo "  (includes Tailscale auth keys and SSH/GitHub tokens)" >&2
        exit 1
    fi
}

_capture_systemd_dropins() {
    local dest="$1"
    local drop_dest="$dest/etc/systemd-dropins"
    local d unit base

    mkdir -p "$drop_dest"
    shopt -s nullglob
    for d in /etc/systemd/system/*.service.d; do
        unit="$(basename "$d")"
        base="${unit%.service.d}"
        case "$base" in
            mpe-*|surge-*|sl-*|touch-*)
                rm -rf "$drop_dest/$unit"
                cp -a "$d" "$drop_dest/$unit"
                echo "  captured systemd drop-in: $unit"
                ;;
        esac
    done
    shopt -u nullglob
}

_capture_boot_dsi_snippet() {
    local dest="$1"
    local cfg snip

    snip="$dest/boot/dsi-config.snippet"
    mkdir -p "$(dirname "$snip")"
    for cfg in /boot/firmware/config.txt /boot/config.txt; do
        if [ -f "$cfg" ]; then
            {
                echo "# source: $cfg"
                grep -E 'dtoverlay=|display_auto_detect' "$cfg" 2>/dev/null || true
                # Per-device overlays now live in the fragment config.txt includes.
                if [ -f "$(dirname "$cfg")/mpe-device.txt" ]; then
                    echo "# source: $(dirname "$cfg")/mpe-device.txt"
                    cat "$(dirname "$cfg")/mpe-device.txt"
                fi
            } >"$snip"
            echo "  captured boot DSI snippet from $cfg"
            return 0
        fi
    done
    echo "  skip (missing): boot config.txt"
}

_verify_capture_artifacts() {
    local dest="$1"
    local fail=0

    if [ ! -f "$dest/platform.json" ]; then
        echo "ERROR: capture incomplete — missing platform.json" >&2
        fail=1
    fi
    if [ ! -f "$dest/boot/dsi-config.snippet" ]; then
        echo "ERROR: capture incomplete — missing boot/dsi-config.snippet" >&2
        fail=1
    fi
    if [ ! -f "$dest/MANIFEST.md" ] || ! grep -q '## Platform / kernel' "$dest/MANIFEST.md" 2>/dev/null; then
        echo "ERROR: capture incomplete — MANIFEST missing platform section" >&2
        fail=1
    fi
    if [ "$fail" -ne 0 ]; then
        echo "  Capture schema v${CAPTURE_SCHEMA_VERSION} requires current scripts on the appliance." >&2
        echo "  On Pi: cd ~/MPE-Module && git fetch origin && git checkout dev && git pull --ff-only" >&2
        exit 1
    fi
}

_write_manifest() {
    local dest="$1"
    local git_rev model plat_section restore_label

    # shellcheck source=../lib/detect-pi-platform.sh
    source "$SCRIPT_DIR/../lib/detect-pi-platform.sh"
    # shellcheck source=../lib/write-platform-manifest.sh
    source "$SCRIPT_DIR/../lib/write-platform-manifest.sh"
    # shellcheck source=../lib/paths.sh
    source "$SCRIPT_DIR/../lib/paths.sh"
    git_rev="$(cd "${MPE_MODULE_REPO:-$REPO_ROOT}" && git rev-parse --short HEAD 2>/dev/null || echo unknown)"
    model="$(mpe_pi_model_string 2>/dev/null || tr -d '\0' < /proc/device-tree/model 2>/dev/null || echo unknown)"
    plat_section="$(mpe_platform_manifest_markdown)"
    restore_label="${MPE_STATE_RESTORE_LABEL:-state/$(basename "$dest")}"

    # shellcheck source=../lib/surge-build-provenance.sh
    source "$SCRIPT_DIR/../lib/surge-build-provenance.sh"
    surge_prov_section="$(mpe_surge_provenance_markdown)"
    surge_prov_json="$(mpe_surge_provenance_json)"

    cat >"$dest/MANIFEST.md" <<EOF
# External state capture

*Captured: $(date -Iseconds)*

| Field | Value |
|---|---|
| Hostname | $(hostname) |
| User | $(id -un) |
| Model | $model |
| MPE-Module | $git_rev |
| Capture schema | v${CAPTURE_SCHEMA_VERSION} |

## Surge CLI (installed)

$surge_prov_section

## Platform / kernel

$plat_section

Restore with:

\`\`\`bash
./scripts/provision/apply-external-state.sh --state ${restore_label}
\`\`\`

See \`docs/PI4-GOLDEN-IMAGE.md\`.
EOF
    mpe_platform_manifest_json >"$dest/platform.json"
    printf '%s\n' "$surge_prov_json" >"$dest/surge-provenance.json"
}

_capture_on_appliance() {
    local dest="$1"
    local rel remote home dest_sub

    # shellcheck source=../lib/paths.sh
    source "$SCRIPT_DIR/../lib/paths.sh"
    mpe_apply_pi_home
    home="${MPE_HOME:-$HOME}"

    mkdir -p "$dest/home" "$dest/etc/mpe"

    while IFS= read -r rel; do
        [ -n "$rel" ] || continue
        if _is_never_capture "$rel"; then
            echo "  skip (excluded): $rel"
            continue
        fi
        if [[ "$rel" == /* ]]; then
            remote="$rel"
            case "$rel" in
                /etc/mpe/mpe.env) dest_sub="$dest/etc/mpe/mpe.env" ;;
                *)
                    echo "WARNING: skipping unsupported absolute path: $rel" >&2
                    continue
                    ;;
            esac
        else
            remote="$home/$rel"
            dest_sub="$dest/home/$rel"
        fi

        if [ ! -e "$remote" ]; then
            echo "  skip (missing): $rel"
            continue
        fi

        mkdir -p "$(dirname "$dest_sub")"
        if [ -d "$remote" ]; then
            rm -rf "$dest_sub"
            cp -a "$remote" "$dest_sub"
        else
            cp -a "$remote" "$dest_sub"
        fi
        echo "  captured: $rel"
    done < <(_read_paths)

    _capture_systemd_dropins "$dest"
    _capture_boot_dsi_snippet "$dest"
    _write_manifest "$dest"
    _verify_capture_artifacts "$dest"
    _credential_scan "$dest"
    echo ""
    echo "Captured into: $dest"
    find "$dest" -type f | sed "s|^|  |"
}

if [ "$STDOUT" = true ] && [ "$LOCAL" != true ]; then
    echo "ERROR: --stdout needs --local." >&2
    exit 2
fi

if [ "$LOCAL" = true ]; then
    if [ "$CHECK" = true ]; then
        echo "ERROR: --check is only supported from the laptop." >&2
        exit 2
    fi
    if [ "$STDOUT" = true ]; then
        # Progress goes to stderr; fd 3 carries the tar. The capture is built in
        # RAM (runtime dir, /dev/shm) and removed on exit: nothing persists.
        exec 3>&1 1>&2
        _scratch_base="${XDG_RUNTIME_DIR:-/dev/shm}"
        if [ ! -d "$_scratch_base" ] || [ ! -w "$_scratch_base" ]; then
            echo "ERROR: no writable RAM-backed directory (XDG_RUNTIME_DIR or /dev/shm)." >&2
            echo "  Refusing to stage the capture on persistent storage." >&2
            exit 1
        fi
        _scratch="$(mktemp -d "$_scratch_base/mpe-capture.XXXXXX")"
        trap 'rm -rf "$_scratch"' EXIT
        _capture_on_appliance "$_scratch/capture"
        tar -C "$_scratch/capture" -cf - . >&3
        exit 0
    fi
    if [ -z "$OUTPUT" ]; then
        OUTPUT="$REPO_ROOT/state/local-$(date +%Y-%m-%d)"
    fi
    _capture_on_appliance "$OUTPUT"
    exit 0
fi

# shellcheck source=../lib/paths.sh
source "$SCRIPT_DIR/../lib/paths.sh"

if [ -z "$OUTPUT" ]; then
    host_label="${PI_HOST%%.*}"
    OUTPUT="$REPO_ROOT/state/${host_label}-$(date +%Y-%m-%d)"
fi

if [ -z "${PI_USER:-}" ]; then
    echo "ERROR: PI_USER not set. Set config/mpe.env or export PI_USER." >&2
    exit 1
fi

if ! mpe_pi_ssh "echo ok" >/dev/null 2>&1; then
    echo "ERROR: cannot reach $PI_USER@$PI_HOST" >&2
    exit 1
fi

repo_path="$(mpe_pi_repo_path)"
restore_label="state/$(basename "$OUTPUT")"
laptop_rev="$(cd "$REPO_ROOT" && git rev-parse HEAD 2>/dev/null || echo unknown)"

# Read-only: looks at the device's checkout, never changes it.
_check_pi_repo_for_capture() {
    local script="scripts/provision/capture-external-state.sh" schema streams pi_rev
    schema="$(mpe_pi_ssh "cd \"$repo_path\" && grep -m1 '^CAPTURE_SCHEMA_VERSION=' $script" 2>/dev/null | cut -d= -f2 || true)"
    streams="$(mpe_pi_ssh "cd \"$repo_path\" && grep -c -e '--stdout' $script" 2>/dev/null || true)"
    if [ "$schema" != "$CAPTURE_SCHEMA_VERSION" ] || [ "${streams:-0}" -lt 1 ] 2>/dev/null; then
        echo "ERROR: the device's MPE-Module checkout cannot take a read-only capture" >&2
        echo "  (capture schema there: '${schema:-unknown}', need v${CAPTURE_SCHEMA_VERSION} with --stdout)." >&2
        echo "  This script does not touch the device's checkout. Update it the usual way" >&2
        echo "  (deploy the branch), then run this again." >&2
        exit 1
    fi
    pi_rev="$(mpe_pi_ssh "cd \"$repo_path\" && git rev-parse HEAD" 2>/dev/null || echo unknown)"
    if [ "$pi_rev" != "$laptop_rev" ] && [ "$laptop_rev" != unknown ]; then
        echo "WARNING: device at $pi_rev, laptop at $laptop_rev (informational; nothing was changed)." >&2
    fi
    echo "  device MPE-Module: $pi_rev"
}

# Stream the capture from the device into DIR. Nothing is written on the device.
_pull_capture() {
    local dest="$1"
    mkdir -p "$dest"
    mpe_pi_ssh "cd \"$repo_path\" && MPE_STATE_RESTORE_LABEL='$restore_label' \
        ./scripts/provision/capture-external-state.sh --local --stdout" </dev/null | tar -xf - -C "$dest"
}

_check_pi_repo_for_capture

if [ "$CHECK" = true ]; then
    if [ ! -d "$OUTPUT" ]; then
        echo "ERROR: no state dir at $OUTPUT" >&2
        exit 1
    fi
    tmp="$(mktemp -d)"
    trap 'rm -rf "$tmp"' EXIT
    _pull_capture "$tmp"
    _verify_capture_artifacts "$tmp"
    if diff -rq "$OUTPUT" "$tmp" >/dev/null 2>&1; then
        echo "  no drift — $OUTPUT matches the appliance"
        exit 0
    fi
    echo "  DRIFT between $OUTPUT and the appliance:"
    diff -rq "$OUTPUT" "$tmp" 2>&1 | sed 's/^/    /'
    echo "  Re-run without --check to refresh."
    exit 1
fi

# Pull into a staging dir first so a failed transfer cannot wipe a good capture.
stage="$(mktemp -d)"
trap 'rm -rf "$stage"' EXIT
_pull_capture "$stage"
_verify_capture_artifacts "$stage"
_credential_scan "$stage"
mkdir -p "$OUTPUT"
rm -rf "${OUTPUT:?}"/*
cp -a "$stage"/. "$OUTPUT"/
echo ""
echo "Captured from $PI_USER@$PI_HOST into: $OUTPUT"
