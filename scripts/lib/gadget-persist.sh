#!/bin/bash
# USB gadget persist helpers — keep UAC2 bound for stable host DAW/PipeWire nodes.

mpe_gadget_persist_enabled() {
    case "${MPE_USB_GADGET_PERSIST:-1}" in
        1 | true | yes | on | TRUE | YES | ON) return 0 ;;
        *) return 1 ;;
    esac
}

# Start/bind the gadget when routing to the host OR when persist keeps the link up.
mpe_gadget_should_bind() {
    case "${MPE_AUDIO_PROFILE:-standalone}" in
        usb-host | usb-host-session) return 0 ;;
    esac
    mpe_gadget_persist_enabled
}

# True when this box can act as a USB peripheral at all: a UDC already exists, or
# the boot config asks for one (any uncommented dr_mode=peripheral line, in
# config.txt or in the per-device fragment mpe-device.txt beside it when
# config.txt includes it; see boot-fragment.sh). A fresh build has neither until
# setup-pi5-usb-host.sh runs, and enabling the gadget there only leaves a failed
# unit behind. Either signal alone keeps the gadget enabled.
# An offline image build (MPE_OFFLINE_BUILD=1) asks the boot config only: the
# UDCs in /sys are the build host's.
mpe_gadget_hw_configured() {
    local udc_dir="${MPE_UDC_DIR:-/sys/class/udc}"
    local cfg="${MPE_BOOT_CONFIG:-}" frag
    if [ "${MPE_OFFLINE_BUILD:-0}" != 1 ] && [ -d "$udc_dir" ] \
        && [ -n "$(ls -A "$udc_dir" 2>/dev/null)" ]; then
        return 0
    fi
    if [ -z "$cfg" ]; then
        cfg=/boot/firmware/config.txt
        [ -f "$cfg" ] || cfg=/boot/config.txt
    fi
    grep -Eq '^[[:space:]]*[^#]*dr_mode=peripheral' "$cfg" 2>/dev/null && return 0
    frag="$(dirname "$cfg")/mpe-device.txt"
    grep -Eq '^[[:space:]]*include[[:space:]]+mpe-device\.txt[[:space:]]*$' "$cfg" 2>/dev/null \
        && grep -Eq '^[[:space:]]*[^#]*dr_mode=peripheral' "$frag" 2>/dev/null
}
