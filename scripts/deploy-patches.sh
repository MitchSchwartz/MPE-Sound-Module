#!/bin/bash
# Deploy custom user patches only (fast daily workflow)

set -e

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
# shellcheck source=lib/paths.sh
source "$SCRIPT_DIR/lib/paths.sh"
# shellcheck source=lib/patch-format-revision.sh
source "$SCRIPT_DIR/lib/patch-format-revision.sh"
mpe_require_personal

PATCHES_SRC="$MPE_ASSETS_DIR/user-data/Patches"

echo "======================================="
echo "  Deploy Custom Patches"
echo "======================================="
echo ""
echo "Target: $PI_USER@$PI_HOST"
echo ""

if [ ! -d "$PATCHES_SRC" ]; then
    echo "❌ ERROR: $PATCHES_SRC not found"
    exit 1
fi

# The appliance engine is pinned; a patch written by a newer Surge loads there
# and silently defaults what it cannot read. Refuse it here, before the network.
if ! mpe_patch_revision_check "$PATCHES_SRC"; then
    echo ""
    echo "❌ ERROR: patches above the pinned engine's format revision (max ${MPE_PATCH_REVISION_MAX})"
    echo ""
    echo "The Pi runs surge-xt-cli @ 253f8d86. It would load these and quietly"
    echo "default every parameter it does not recognise — no error, wrong sound."
    echo "Re-save them from a Surge at or below that revision, or move the pin."
    exit 1
fi

if ! mpe_pi_ssh "echo Connected" > /dev/null; then
    echo "❌ ERROR: Cannot connect to Pi"
    exit 1
fi

# Refuse before anything is sent if the roots are wired to the library (see refuse-linked-roots.sh).
if ! { echo "$(mpe_pi_source_line) || exit 2"; /bin/cat "$SCRIPT_DIR/lib/refuse-linked-roots.sh"; } | mpe_pi_ssh bash -s; then
    echo "❌ Deploy refused: patch roots are linked to the personal library."
    exit 1
fi

cd "$MPE_ASSETS_DIR/user-data" && tar czf /tmp/user-patches.tar.gz Patches/
scp -i "$SSH_KEY" /tmp/user-patches.tar.gz "$PI_USER@$PI_HOST:/tmp/"

# A Pi whose Patches folder links into its own clone of the assets repo gets
# patches with git pull. Unpacking here would leave uncommitted copies in that
# clone, and the next pull would refuse to overwrite them.
if ! mpe_pi_ssh bash -s <<EOF
$(mpe_pi_source_line)
_dest="\$(readlink -f "\$MPE_SURGE_DOCS/Patches" 2>/dev/null || true)"
if [ -L "\$MPE_SURGE_DOCS/Patches" ] && git -C "\$_dest" rev-parse --is-inside-work-tree >/dev/null 2>&1; then
    rm -f /tmp/user-patches.tar.gz
    echo "The Pi's Patches folder is a link into a git clone (\$_dest)."
    echo "Push your assets repo, then on the Pi: cd \$(git -C "\$_dest" rev-parse --show-toplevel) && git pull"
    exit 3
fi
mkdir -p "\$MPE_SURGE_DOCS"
cd "\$MPE_SURGE_DOCS"
tar xzf /tmp/user-patches.tar.gz
rm /tmp/user-patches.tar.gz
EOF
then
    rm -f /tmp/user-patches.tar.gz
    echo "Nothing was copied." >&2
    exit 1
fi

rm /tmp/user-patches.tar.gz

# The browser's unit depends on the Pi's UI mode, so it is looked up on the Pi.
# shellcheck disable=SC2016  # expanded on the device, deliberately
mpe_pi_ssh "$(mpe_pi_source_line)"' && source "$MPE_MODULE_REPO/scripts/lib/mpe-services.sh" && sudo systemctl restart surge-xt-cli "$(mpe_patch_browser_unit)"' 2>/dev/null || true

echo ""
echo "✅ Custom patches deployed"
echo "Personal repo: $MPE_PERSONAL_REPO"
echo ""
