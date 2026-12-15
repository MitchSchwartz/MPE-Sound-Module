#!/usr/bin/env bash
# First-boot provisioning on a freshly flashed or cloned Pi 4 image.
# Run ON the Pi once (or via flash-and-provision.sh from the laptop).
#
#   sudo ./scripts/provision/first-boot.sh
#   MPE_HOSTNAME=mpe-bench ./scripts/provision/first-boot.sh
#
# Idempotent — skips if /var/lib/mpe/first-boot.stamp exists unless --force.
#
# In an offline image build (MPE_OFFLINE_BUILD=1, scripts/lib/offline-build.sh)
# it runs in the image root's chroot: MPE_PI_USER and --platform are required,
# nothing is started and the hostname is left to the seal.
#   MPE_OFFLINE_BUILD=1 MPE_PI_USER=pi ./scripts/provision/first-boot.sh --platform pi5

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
STAMP="/var/lib/mpe/first-boot.stamp"
FORCE=false

# shellcheck source=SCRIPTDIR/../lib/offline-build.sh
source "$SCRIPT_DIR/../lib/offline-build.sh"

while [ $# -gt 0 ]; do
    case "$1" in
        --force) FORCE=true; shift ;;
        --platform) mpe_platform_arg "${2:-}" || exit 2; shift 2 ;;
        *) echo "Usage: $0 [--force] [--platform pi4|pi5]" >&2; exit 2 ;;
    esac
done
mpe_offline_require_platform || exit 2

if [ "$(id -u)" -ne 0 ] && [ "$FORCE" != true ]; then
    echo "ERROR: run as root (sudo) on the Pi." >&2
    exit 1
fi

if [ -f "$STAMP" ] && [ "$FORCE" != true ]; then
    echo "first-boot: already completed ($STAMP)"
    echo "  Re-run with --force to repeat."
    exit 0
fi

# shellcheck source=../lib/paths.sh
source "$SCRIPT_DIR/../lib/paths.sh"

if mpe_offline; then
    APPLIANCE_USER="$(mpe_offline_user)" || exit 1
else
    APPLIANCE_USER="${MPE_PI_USER:-$(logname 2>/dev/null || true)}"
fi
if [ -z "$APPLIANCE_USER" ]; then
    echo "ERROR: cannot determine the appliance user. Set MPE_PI_USER." >&2
    exit 1
fi
if id "$APPLIANCE_USER" &>/dev/null; then
    :
else
    echo "ERROR: user $APPLIANCE_USER does not exist." >&2
    exit 1
fi

if [ -n "${MPE_HOSTNAME:-}" ]; then
    echo "Setting hostname: $MPE_HOSTNAME"
    # Offline: hostnamectl needs a running systemd-hostnamed; the seal writes the image's hostname.
    mpe_runtime_only hostnamectl set-hostname "$MPE_HOSTNAME"
fi

# mpe_sudo: sudo resets the environment; in an offline build it hands the switch,
# the user and the platform on (plain sudo otherwise).
echo "=== configure-pi-paths (units + /etc/mpe/mpe.env paths) ==="
mpe_sudo -u "$APPLIANCE_USER" env MPE_PI_USER="$APPLIANCE_USER" HOME="/home/$APPLIANCE_USER" \
    bash -lc "cd '$REPO_ROOT' && ./scripts/configure-pi-paths.sh --local --force"

echo "=== player env parity (board-specific tuning) ==="
mpe_sudo -u "$APPLIANCE_USER" bash -lc "cd '$REPO_ROOT' && ./scripts/apply-player-env-parity.sh"

echo "=== DSI config.txt (touch panel overlay) ==="
if grep -Eq '^MPE_UI_MODE="?touch"?$' /etc/mpe/mpe.env 2>/dev/null; then
    "$REPO_ROOT/scripts/apply-dsi-config.sh"
    "$REPO_ROOT/scripts/apply-dsi-cmdline.sh" || true
else
    echo "  MPE_UI_MODE != touch — skip DSI config.txt"
fi

echo "=== JACK RT limits (shell / harness) ==="
"$REPO_ROOT/scripts/install-jack-audio-limits.sh"

echo "=== GPL compliance payload (licenses + corresponding source) ==="
"$REPO_ROOT/scripts/install-license-payload.sh"

echo "=== install systemd units ==="
"$REPO_ROOT/scripts/install-units.sh"

echo "=== appliance hygiene ==="
"$REPO_ROOT/scripts/apply-appliance-hygiene.sh"

echo "=== udev rules ==="
mpe_sudo -u "$APPLIANCE_USER" bash -lc "cd '$REPO_ROOT' && ./scripts/install-udev-rules.sh" || true

echo "=== enable core services ==="
# shellcheck source=../lib/mpe-services.sh
source "$SCRIPT_DIR/../lib/mpe-services.sh"
mpe_enable_core_services

if grep -Eq '^MPE_PEAK_METER="?1"?$' /etc/mpe/mpe.env 2>/dev/null; then
    systemctl enable mpe-peak-meter.service 2>/dev/null || true
fi

mkdir -p /var/lib/mpe
date -Iseconds >"$STAMP"
if mpe_offline; then
    # `hostname` in a chroot is the build host's name.
    echo "hostname=$(cat /etc/hostname 2>/dev/null || true)" >>"$STAMP"
else
    echo "hostname=$(hostname)" >>"$STAMP"
fi
echo "user=$APPLIANCE_USER" >>"$STAMP"
echo "repo=$REPO_ROOT" >>"$STAMP"
git -C "$REPO_ROOT" rev-parse HEAD 2>/dev/null >>"$STAMP" || true

echo ""
echo "first-boot: complete"
echo "  Stamp: $STAMP"
echo "  Optional: ./scripts/provision/apply-external-state.sh --state <capture> --local"
echo "  Reboot recommended: sudo reboot"
