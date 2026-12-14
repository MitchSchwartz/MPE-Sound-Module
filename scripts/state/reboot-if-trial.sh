#!/bin/sh
# Reboot out of emergency or rescue mode when this is a trial (tryboot) boot.
# Update plan §4, task 2.2. Installed as /usr/lib/mpe/reboot-if-trial and run as
# ExecStartPre=- of emergency.service and rescue.service (config/boot-mpe/).
#
# The appliance has no keyboard: a trial boot stuck in emergency mode would sit
# there until someone pulls the power. The tryboot flag is one-shot (the firmware
# clears it when it uses it), so a plain reboot lands in the committed slot.
#
# Trial detection: /proc/device-tree/chosen/bootloader/tryboot, a big-endian u32,
# "Set to 1 if the tryboot flag was set at boot" (Raspberry Pi documentation,
# configuration/reference.adoc, "Common bootloader properties /chosen/bootloader").
#
# Decision (print with --decide; first word is the verdict):
#   tryboot = 1, no mpe.noreboot on the cmdline -> reboot
#   tryboot = 1, mpe.noreboot                     -> stay (developer keeps the shell)
#   tryboot = 0                                    -> stay (committed slot: rebooting would loop)
#   property missing or unreadable or not 4 bytes  -> stay (cannot tell; never guess a reboot)
#
# Test hooks: MPE_DT_BOOTLOADER, MPE_CMDLINE (file), MPE_BOOT_FUNCTIONS,
# MPE_REBOOT_CMD (default: systemctl --no-block reboot, then reboot -f).

MPE_BOOT_FUNCTIONS="${MPE_BOOT_FUNCTIONS:-/usr/lib/mpe/boot-functions.sh}"
# shellcheck source=config/initramfs/scripts/mpe-functions
. "$MPE_BOOT_FUNCTIONS" || { echo "reboot-if-trial: cannot load $MPE_BOOT_FUNCTIONS" >&2; exit 0; }

decide() {
    tb="$(mpe_read_dt_u32 "$MPE_DT_BOOTLOADER/tryboot")" || {
        echo "stay tryboot-unknown"; return 0; }
    if [ "$tb" != 1 ]; then
        echo "stay not-trial"; return 0
    fi
    noreboot=0
    set -f
    # shellcheck disable=SC2013  # the cmdline is one line of words
    for tok in $(cat "${MPE_CMDLINE:-/proc/cmdline}" 2>/dev/null); do
        case "$tok" in mpe.noreboot | mpe.noreboot=1) noreboot=1 ;; esac
    done
    set +f
    if [ "$noreboot" = 1 ]; then
        echo "stay trial-noreboot"; return 0
    fi
    echo "reboot trial"
}

verdict="$(decide)"
if [ "${1:-}" = --decide ]; then
    echo "$verdict"
    exit 0
fi

echo "reboot-if-trial: $verdict"
case "$verdict" in
    reboot*)
        echo "reboot-if-trial: a trial boot reached emergency/rescue mode; rebooting into the committed slot"
        sync
        if [ -n "${MPE_REBOOT_CMD:-}" ]; then
            sh -c "$MPE_REBOOT_CMD"
        else
            systemctl --no-block reboot || reboot -f
        fi ;;
esac
exit 0
