#!/bin/bash
# Prepare a SmartiPi touch Pi for the touch patch browser — run ON the Pi.
#
# Prerequisites: Pi OS Lite (Trixie), repo cloned, Surge CLI built (BUILD-FROM-ZERO steps 1–3).
#
# Usage:
#   cd ~/MPE-Module
#   git checkout feature/touch-patch-browser-ui   # until merged to main
#   export MPE_UI_MODE=touch      # or set MPE_UI_MODE="touch" in /etc/mpe/mpe.env
#   ./scripts/setup-touch-pi.sh
#
# Offline image build (scripts/lib/offline-build.sh): the platform is given.
#   MPE_OFFLINE_BUILD=1 MPE_PI_USER=pi MPE_UI_MODE=touch ./scripts/setup-touch-pi.sh --platform pi5

set -e

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
# shellcheck source=SCRIPTDIR/lib/offline-build.sh
source "$SCRIPT_DIR/lib/offline-build.sh"
while [ $# -gt 0 ]; do
    case "$1" in
        --platform) mpe_platform_arg "${2:-}" || exit 2; shift 2 ;;
        *) echo "Usage: $0 [--platform pi4|pi5]" >&2; exit 2 ;;
    esac
done
mpe_offline_require_platform || exit 2
# shellcheck source=lib/paths.sh
source "$SCRIPT_DIR/lib/paths.sh"

if [ -n "${MPE_PLATFORM:-}" ]; then
    :  # given: the device tree is not read
elif [ ! -f /proc/device-tree/model ] || ! grep -qi raspberry /proc/device-tree/model 2>/dev/null; then
    echo "WARNING: this script is intended to run on a Raspberry Pi."
fi

echo "Touch Pi setup"
echo "  Repo:         $MPE_MODULE_REPO"
echo "  MPE_UI_MODE:  ${MPE_UI_MODE:-oled}"
echo ""

if [ "${MPE_UI_MODE:-oled}" != touch ]; then
    echo "ERROR: Set MPE_UI_MODE=touch in /etc/mpe/mpe.env (or export it) before running."
    echo "  export MPE_UI_MODE=touch"
    exit 1
fi

echo "[1/4] Installing OS packages (pygame, SDL, pip)..."
sudo apt update
sudo apt install -y \
    python3-pygame \
    libsdl2-2.0-0 \
    libsdl2-image-2.0-0 \
    libsdl2-mixer-2.0-0 \
    libsdl2-ttf-2.0-0 \
    python3-pip \
    python3-rtmidi

echo "[2/4] Installing Python dependencies (OSC, etc.)..."
if pip3 install --break-system-packages -r "$MPE_MODULE_REPO/requirements.txt"; then
    :
elif pip3 install -r "$MPE_MODULE_REPO/requirements.txt"; then
    :
else
    echo "ERROR: pip install failed. On Trixie try: pip3 install --break-system-packages -r requirements.txt"
    exit 1
fi

echo "[3/4] Installing udev rules (backlight, USB audio, Roli)..."
"$MPE_MODULE_REPO/scripts/install-udev-rules.sh"

echo "[4/5] DSI boot config (config.txt overlay + cmdline)..."
if [ "$(id -u)" -eq 0 ]; then
    "$MPE_MODULE_REPO/scripts/apply-dsi-config.sh"
    "$MPE_MODULE_REPO/scripts/apply-dsi-cmdline.sh" || true
else
    mpe_sudo "$MPE_MODULE_REPO/scripts/apply-dsi-config.sh"
    mpe_sudo "$MPE_MODULE_REPO/scripts/apply-dsi-cmdline.sh" || true
fi

echo "[5/5] Installing systemd units and enabling touch browser..."
"$MPE_MODULE_REPO/scripts/configure-pi-paths.sh" --local --force

echo ""
echo "Smoke test (optional, over SSH with desktop or HDMI debug):"
echo "  MPE_TOUCH_WINDOWED=1 $MPE_MODULE_REPO/scripts/start-touch-patch-browser.sh"
echo ""
echo "Check services:"
echo "  systemctl status surge-xt-cli touch-patch-browser"
echo ""
echo "Touch UI sudoers (once): see https://soundmodule.mitchschwartz.co/build/touch-build/#let-the-screen-restart-services"
_sudoers_user="$(if mpe_offline; then echo "$MPE_PI_USER"; else whoami; fi)"
echo "  sudo visudo  →  $_sudoers_user ALL=(ALL) NOPASSWD: /sbin/poweroff, /sbin/reboot, /bin/systemctl, $MPE_MODULE_REPO/scripts/set-audio-profile.sh, $MPE_MODULE_REPO/scripts/set-surge-audio.sh"
