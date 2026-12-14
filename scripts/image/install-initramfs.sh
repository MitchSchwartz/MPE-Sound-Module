#!/usr/bin/env bash
# Boot side entry point for the seal step (docs/IMAGE-LAYOUT.md "Boot side entry
# point"; update plan task 2.2). Root, idempotent. Installs the boot=mpe
# initramfs script and hook, the mpe-slot generator and the rest of the boot
# pieces into the running system, then rebuilds the initramfs.
#
# Usage: sudo scripts/image/install-initramfs.sh [--dry-run]
#
# All the work is in scripts/state/install-boot-mpe.sh; see docs/BOOT-MPE.md.
set -euo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
exec "$here/../state/install-boot-mpe.sh" --update-initramfs "$@"
