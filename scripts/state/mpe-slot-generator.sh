#!/bin/sh
# systemd generator: publish the running slot (update plan, task 2.2).
# Installed as /usr/lib/systemd/system-generators/mpe-slot. systemd runs it at
# boot and at every daemon-reload, before any unit starts.
#
# Reads mpe.slot= from /proc/cmdline (the same parser as the initramfs) and writes
# /run/mpe/slot ("a" or "b"). On a boot without boot=mpe, or with a malformed
# command line, it writes nothing: a reader that finds no slot file must treat
# the slot as unknown. It emits no units and always exits 0, as generators must.
#
# Test hooks: MPE_CMDLINE (file), MPE_RUN_DIR, MPE_BOOT_FUNCTIONS.

MPE_BOOT_FUNCTIONS="${MPE_BOOT_FUNCTIONS:-/usr/lib/mpe/boot-functions.sh}"
# shellcheck source=config/initramfs/scripts/mpe-functions
. "$MPE_BOOT_FUNCTIONS" || exit 0

cmdline="$(cat "${MPE_CMDLINE:-/proc/cmdline}" 2>/dev/null)" || exit 0

_kmsg() {
    if [ -w /dev/kmsg ] && [ -z "${MPE_CMDLINE:-}" ]; then
        echo "mpe-slot: $*" >/dev/kmsg 2>/dev/null || true
    else
        echo "mpe-slot: $*" >&2
    fi
}

mpe_parse_cmdline "$cmdline"
rc=$?
if [ "$rc" -eq 2 ]; then
    exit 0
fi
if [ "$rc" -ne 0 ]; then
    _kmsg "not publishing a slot: $MPE_PARSE_ERROR"
    rm -f "$MPE_RUN_DIR/slot" 2>/dev/null
    exit 0
fi

mkdir -p "$MPE_RUN_DIR" 2>/dev/null || exit 0
tmp="$MPE_RUN_DIR/.slot.$$"
if printf '%s\n' "$MPE_SLOT" >"$tmp" 2>/dev/null; then
    mv -f "$tmp" "$MPE_RUN_DIR/slot" 2>/dev/null || rm -f "$tmp"
fi
exit 0
