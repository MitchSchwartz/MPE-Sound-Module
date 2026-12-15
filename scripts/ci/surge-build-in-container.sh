#!/usr/bin/env bash
# Build (or re-check) the Pi 5 surge-xt-cli for CI. Runs inside a Debian trixie
# arm64 container, the same Debian release and compiler the appliance has, started
# by .github/workflows/surge-build.yml. The build itself is scripts/build-surge.sh
# --arch a76 (-mcpu=cortex-a76), and the sidecar is written by
# scripts/install-surge-from-build.sh, exactly as on a Pi.
#
# Usage: surge-build-in-container.sh --commit SHA --out DIR [--build]
#   --build  build from source at SHA into DIR (cache miss)
#   without  only re-check the binary and sidecar already in DIR (cache hit)
#
# Either way it then checks: `file` says aarch64, `--version` carries the commit,
# and the sidecar names the same commit and cortex-a76.

set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
COMMIT=""
OUT=""
BUILD=false

usage() {
    echo "Usage: $0 --commit SHA --out DIR [--build]" >&2
    exit 1
}

while [ $# -gt 0 ]; do
    case "$1" in
        --commit) COMMIT="${2:?}"; shift 2 ;;
        --out) OUT="${2:?}"; shift 2 ;;
        --build) BUILD=true; shift ;;
        -h|--help) usage ;;
        *) echo "Unknown arg: $1" >&2; usage ;;
    esac
done

{ [ -n "$COMMIT" ] && [ -n "$OUT" ]; } || usage
case "$COMMIT" in
    *[!0-9a-f]*|"") echo "ERROR: --commit must be a full hex SHA, got '$COMMIT'" >&2; exit 1 ;;
esac
[ "${#COMMIT}" -eq 40 ] || { echo "ERROR: --commit must be 40 hex digits, got ${#COMMIT}" >&2; exit 1; }

die() { echo "ERROR: $*" >&2; exit 1; }

# Build dependencies: the Surge list from scripts/install-pi5-day0-tier1.sh
# (without jackd2, alsa-utils and rt-tests, which only the running appliance
# needs), plus `file` for the check below. The same list is needed on a cache
# hit, because `--version` loads the binary's shared libraries.
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq --no-install-recommends \
    build-essential cmake git ca-certificates file \
    libcairo2-dev libxkbcommon-x11-dev libxkbcommon-dev \
    libxcb-cursor-dev libxcb-keysyms1-dev libxcb-util-dev \
    libxrandr-dev libxinerama-dev libxcursor-dev \
    libasound2-dev libjack-jackd2-dev libfreetype6-dev libglu1-mesa-dev \
    >/dev/null

echo "== toolchain"
grep PRETTY_NAME /etc/os-release
gcc --version | head -1
cmake --version | head -1

mkdir -p "$OUT"
cli="$OUT/surge-xt-cli"
sidecar="$OUT/surge-xt-cli.provenance"

if [ "$BUILD" = true ]; then
    # build-surge.sh clones into SURGE_SRC and builds into SURGE_SRC/build-a76;
    # install-surge-from-build.sh finds the artifact there and installs it to
    # SURGE_CLI with the sidecar beside it. MPE_ENV_FILE= keeps paths.sh from
    # sourcing any env file.
    export SURGE_SRC=/surge-src
    export LOG=/surge-build-a76.log
    git config --global --add safe.directory '*'
    start=$(date +%s)
    "$ROOT/scripts/build-surge.sh" --arch a76 --commit "$COMMIT"
    end=$(date +%s)
    echo "== build-surge.sh wall time: $((end - start)) s"
    # The container's writable layer is on the runner's disk, so this is the
    # peak the build reached (the source tree and build directory still exist).
    echo "== disk after the build"
    df -h / "$OUT"
    du -sh "$SURGE_SRC" 2>/dev/null || true
    SURGE_CLI="$cli" MPE_ENV_FILE="" "$ROOT/scripts/install-surge-from-build.sh" --arch a76
fi

[ -x "$cli" ] || die "no binary at $cli"
[ -f "$sidecar" ] || die "no provenance sidecar at $sidecar"

echo "== checks"
file_out="$(file -b "$cli")"
echo "file: $file_out"
case "$file_out" in
    *aarch64*) ;;
    *) die "binary is not aarch64" ;;
esac

ver="$("$cli" --version 2>&1 | head -1)" || die "--version failed"
echo "version: $ver"
short="${COMMIT:0:7}"
case "$ver" in
    *"$short"*) ;;
    *) die "--version does not carry commit $short" ;;
esac

# shellcheck source=scripts/lib/surge-build-provenance.sh
source "$ROOT/scripts/lib/surge-build-provenance.sh"
side_commit="$(mpe_surge_read_provenance_field commit "$sidecar")"
side_mcpu="$(mpe_surge_read_provenance_field mcpu "$sidecar")"
side_sha="$(mpe_surge_read_provenance_field sha256 "$sidecar")"
case "$COMMIT" in
    "$side_commit"*) ;;
    *) die "sidecar commit '$side_commit' is not a prefix of $COMMIT" ;;
esac
[ "${#side_commit}" -ge 7 ] || die "sidecar commit '$side_commit' is too short"
[ "$side_mcpu" = cortex-a76 ] || die "sidecar mcpu is '$side_mcpu', want cortex-a76"
[ "$side_sha" = "$(sha256sum "$cli" | awk '{print $1}')" ] || die "sidecar sha256 does not match the binary"

echo "== sidecar"
cat "$sidecar"
echo "== shared libraries"
readelf -d "$cli" | awk '/NEEDED/ {print $NF}'
echo "== newest glibc symbol version required"
objdump -T "$cli" | grep -o 'GLIBC_[0-9.]*' | sort -uV | tail -1
ls -l "$cli"
