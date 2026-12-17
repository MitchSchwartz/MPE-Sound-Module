#!/bin/bash
# Runs on the unit (piped through ssh by deploy-all.sh) in place of the plain
# `git pull`. The image's app tree is read-only; dev mode puts a checkout there.
#
# Exit codes:
#   0   dev mode: pulled into the checkout, the caller skips its own pull
#   20  not an image (a development checkout): the caller pulls as before
#   3   an image without dev mode: refused
#   4   dev mode is set but not applied yet (no bind): refused
#   5   the pull into the checkout failed
#
# Paths come from the environment so tests can use a temp root.

CMDLINE="${MPE_DEV_CMDLINE:-/proc/cmdline}"
FLAG="${MPE_DEV_FLAG:-/state/mpe/dev-mode}"
CHECKOUT="${MPE_DEV_CHECKOUT:-/state/dev/MPE-Module}"
TARGET="${MPE_DEV_TARGET:-/opt/mpe/MPE-Module}"
MOUNTS="${MPE_DEV_MOUNTS:-/proc/self/mounts}"

if ! grep -qE '(^|[[:space:]])mpe\.slot=[ab]([[:space:]]|$)' "$CMDLINE" 2>/dev/null; then
    exit 20
fi
if [ ! -e "$FLAG" ]; then
    echo "This unit runs from its image; turn on dev mode: scripts/dev-mode.sh on" >&2
    exit 3
fi
if ! awk -v t="$TARGET" '$2 == t { found = 1 } END { exit !found }' "$MOUNTS" 2>/dev/null; then
    echo "Dev mode is on but not applied yet: reboot the unit, then deploy again." >&2
    exit 4
fi
echo "Dev mode: git pull --ff-only in $CHECKOUT"
if ! git -C "$CHECKOUT" pull --ff-only; then
    echo "The pull into the dev checkout failed." >&2
    exit 5
fi
exit 0
