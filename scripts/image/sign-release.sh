#!/usr/bin/env bash
# Check, sign and pack a release's unsigned parts (make-release.sh --no-sign, as CI
# makes them). Runs on the laptop: the release key never leaves it.
#
#   sudo ./scripts/image/sign-release.sh DIR --key KEYID --channel beta|stable \
#       [--gnupghome DIR] [--denylist ~/private/mpe-denylist.txt] [--attest-repo OWNER/REPO]
#
# DIR      the parts, all named mpe-<version>.*: system.squashfs, boot.tar,
#          manifest.json, surge-source.tar.gz, SOURCES.md, packages.txt,
#          base-files.txt (the CI workflow artifact, downloaded)
# --key    the gpg key that signs manifest.json (as the invoking user under sudo)
# --channel  where the release is published: beta is a GitHub pre-release (only
#          units with beta updates on see it), stable a normal release (every unit).
#          Required, so a stable release is never the default. Only changes the
#          printed gh command; nothing is published by this script.
# --denylist  private strings that must appear nowhere (one per line, # comments);
#          refused if it lives inside this repo, as with make-release.sh
# --attest-repo  check each part's build attestation with
#          gh attestation verify FILE --repo OWNER/REPO. Without it the parts'
#          provenance is not checked, and the script says so.
#
# Steps:
#   1  attestation of every part (when --attest-repo is given)
#   2  every part against manifest.json: sizes, sha256, chunk hashes, the
#      offsets the container will give the payloads (mpe_release.py check-parts)
#   3  unpack the squashfs and boot.tar into a temporary directory in DIR
#   4  on what was unpacked, here and not trusting CI's pass: the release
#      identity (built_by offline, the base image pin at the release's git_sha in
#      this repository, the package list), the manifest naming the same release,
#      the build credentials check, the allowlist guard against the release's own
#      base list, and the leak scan with the private denylist
#   5  gpg-sign manifest.json, pack mpe-<version>.mpeu in the container order and
#      verify it (mpe_release.py pack, verify)
# Refuses on any mismatch and writes nothing then. Outputs in DIR:
#   mpe-<version>.mpeu  mpe-<version>.manifest.json.sig
#
# Run with sudo on a real release: unsquashfs as a user cannot recreate root-only
# files, and a file the scans cannot read refuses the release. Tests run it
# unprivileged on a fake release.
#
# Test hook: MPE_RELEASE_PIN_REPO (as in make-release.sh).

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
PY="$SCRIPT_DIR/mpe_release.py"

DIR=""
KEY=""
GNUPGHOME_ARG=""
DENYLIST=""
ATTEST_REPO=""
CHANNEL=""

usage() {
    sed -n '2,20p' "$0" >&2
    exit 2
}

while [ $# -gt 0 ]; do
    case "$1" in
        --key) KEY="${2:?}"; shift 2 ;;
        --gnupghome) GNUPGHOME_ARG="${2:?}"; shift 2 ;;
        --channel) CHANNEL="${2:?}"; shift 2 ;;
        --denylist) DENYLIST="${2:?}"; shift 2 ;;
        --attest-repo) ATTEST_REPO="${2:?}"; shift 2 ;;
        -h | --help) usage ;;
        -*) echo "Unknown option: $1" >&2; usage ;;
        *) [ -z "$DIR" ] || { echo "one DIR only" >&2; usage; }; DIR="$1"; shift ;;
    esac
done

# shellcheck source=../lib/secret-patterns.sh
source "$REPO_ROOT/scripts/lib/secret-patterns.sh"

die() { echo "sign-release: REFUSED — $*" >&2; exit 1; }
step() { echo ""; echo "[$1] $2"; }

[ -n "$DIR" ] && [ -n "$KEY" ] || { echo "sign-release: DIR and --key are required" >&2; usage; }
case "$CHANNEL" in
    beta | stable) ;;
    '') echo "sign-release: --channel beta|stable is required" >&2; usage ;;
    *) echo "sign-release: --channel must be beta or stable, got $CHANNEL" >&2; usage ;;
esac
for tool in unsquashfs gpg tar python3 git; do
    command -v "$tool" >/dev/null 2>&1 || die "$tool is not installed"
done
[ -d "$DIR" ] || die "$DIR is not a directory"
DIR="$(cd "$DIR" && pwd)"
case "$ATTEST_REPO" in
    '' | [A-Za-z0-9]*/[A-Za-z0-9]*) ;;
    *) die "--attest-repo must be OWNER/REPO, got $ATTEST_REPO" ;;
esac
case "$ATTEST_REPO" in */*/*) die "--attest-repo must be OWNER/REPO, got $ATTEST_REPO" ;; esac

_inside_repo() {
    local p
    p="$(realpath -m "$1")"
    case "$p/" in "$REPO_ROOT"/*) return 0 ;; esac
    return 1
}
if [ -n "$DENYLIST" ]; then
    [ -f "$DENYLIST" ] || die "--denylist $DENYLIST does not exist"
    _inside_repo "$DENYLIST" && die "the denylist is inside the public repo ($DENYLIST); keep it outside"
fi
_inside_repo "$DIR" && die "$DIR is inside the repo; release artifacts never go in a checkout"

_as_invoker() {
    if [ "$(id -u)" = 0 ] && [ -n "${SUDO_USER:-}" ] && [ "$SUDO_USER" != root ]; then
        sudo -u "$SUDO_USER" -H "$@"
    else
        "$@"
    fi
}
_gpg() {
    if [ -n "$GNUPGHOME_ARG" ]; then
        _as_invoker gpg --homedir "$GNUPGHOME_ARG" "$@"
    else
        _as_invoker gpg "$@"
    fi
}

# The parts, named from the one manifest in DIR.
shopt -s nullglob
manifests=("$DIR"/mpe-*.manifest.json)
shopt -u nullglob
[ "${#manifests[@]}" -eq 1 ] || die "expected one mpe-*.manifest.json in $DIR, found ${#manifests[@]}"
MANIFEST="${manifests[0]}"
VERSION="$(python3 -I -c 'import json,sys; print(json.load(open(sys.argv[1]))["version"])' "$MANIFEST")" \
    || die "cannot read the version from $MANIFEST"
case "$VERSION" in
    20[0-9][0-9].[0-9][0-9].[0-9][0-9] | 20[0-9][0-9].[0-9][0-9].[0-9][0-9].[0-9]*) ;;
    *) die "manifest version '$VERSION' is not CalVer (YYYY.MM.DD[.N])" ;;
esac
P="$DIR/mpe-$VERSION"
SQUASH="$P.system.squashfs"
BOOTTAR="$P.boot.tar"
BASE_FILES="$P.base-files.txt"
MPEU="$P.mpeu"
SIG="$P.manifest.json.sig"
for f in "$SQUASH" "$BOOTTAR" "$BASE_FILES"; do
    [ -f "$f" ] || die "no ${f##*/} in $DIR"
done
for f in "$MPEU" "$SIG"; do
    [ ! -e "$f" ] || die "${f##*/} already exists in $DIR: this release is already signed"
done

# ------------------------------------------------------------ 1. attestation
step 1/5 "Build attestation"
if [ -n "$ATTEST_REPO" ]; then
    command -v gh >/dev/null 2>&1 || die "gh is not installed (needed for --attest-repo)"
    for f in "$P".*; do
        _as_invoker gh attestation verify "$f" --repo "$ATTEST_REPO" >/dev/null \
            || die "${f##*/} has no valid build attestation from $ATTEST_REPO"
        echo "  attested: ${f##*/}"
    done
else
    echo "  NOTE: no --attest-repo: the parts' build attestation is NOT checked."
    echo "        Their content is still checked below; where they were built is not."
fi

# ------------------------------------------------------------ 2. parts vs manifest
step 2/5 "Every part against manifest.json"
python3 -I "$PY" check-parts --dir "$DIR" | sed 's/^/  /' \
    || die "the parts do not match their manifest (above)"

# ------------------------------------------------------------ 3. unpack
step 3/5 "Unpack the squashfs and boot.tar"
WORK="$(mktemp -d "$DIR/.sign-release.XXXXXX")"
trap 'rm -rf "$WORK"' EXIT
chmod 700 "$WORK"
unsquashfs -no-progress -d "$WORK/root" "$SQUASH" >"$WORK/unsquashfs.log" 2>&1 \
    || { cat "$WORK/unsquashfs.log" >&2; die "unsquashfs could not unpack the system image (run with sudo)"; }
mkdir "$WORK/boot"
tar -C "$WORK/boot" --no-same-owner -xf "$BOOTTAR" || die "boot.tar does not unpack"
ROOT="$WORK/root"

# ------------------------------------------------------------ 4. checks, here
step 4/5 "Identity, credentials, allowlist and leak scan, on the laptop"
id_args=(--root "$ROOT" --repo "${MPE_RELEASE_PIN_REPO:-$REPO_ROOT}" --manifest "$MANIFEST")
if ! command -v dpkg-query >/dev/null 2>&1; then
    echo "  NOTE: no dpkg-query here: packages.txt is checked against its hash only"
    id_args+=(--no-dpkg-query)
fi
rc=0
out="$(python3 -I "$PY" identity "${id_args[@]}")" || rc=$?
case "$rc" in
    0) echo "  identity: built offline from the pinned base image" ;;
    1) printf '  %s\n' "$out" >&2; die "the release identity is wrong (above)" ;;
    *) die "the identity check could not run (exit $rc)" ;;
esac
rc=0
out="$(python3 -I "$PY" credentials --root "$ROOT" --boot "$WORK/boot")" || rc=$?
case "$rc" in
    0) echo "  credentials: none" ;;
    1) printf '  %s\n' "$out" >&2; die "build device credentials in the release (above)" ;;
    *) die "the credential check could not run (exit $rc)" ;;
esac
rc=0
python3 -I "$PY" allowlist --root "$ROOT" --base-list "$BASE_FILES" \
    --allowed-paths "$REPO_ROOT/config/image/allowed-paths.txt" \
    --allowed-generated "$REPO_ROOT/config/image/allowed-generated.txt" \
    --units-from "$REPO_ROOT/config" >&2 || rc=$?
case "$rc" in
    0) echo "  allowlist: every path accounted for" ;;
    1) die "paths in the system image are not from the base image, a package, the build or the allowlist (above)" ;;
    *) die "the allowlist guard could not run or read every path (exit $rc; run with sudo)" ;;
esac
GIT_SHA="$(python3 -I -c 'import json,sys; print(json.load(open(sys.argv[1]))["git_sha"])' "$MANIFEST")"
_scan() {  # DIR [scan args...]
    local d="$1" rc=0
    shift
    local args=("$@")
    [ -n "$DENYLIST" ] && args+=(--denylist "$DENYLIST")
    python3 -I "$PY" scan --root "$d" --regex "$MPE_SECRET_REGEX" "${args[@]}" || rc=$?
    case "$rc" in
        0) ;;
        1) die "secret-shaped or denylisted content in ${d#"$WORK"/} (files listed above)" ;;
        *) die "the leak scan could not read every file in ${d#"$WORK"/} (run with sudo)" ;;
    esac
}
_scan "$ROOT" --public-dpkg --public-git "$REPO_ROOT" "$GIT_SHA" opt/mpe/MPE-Module
_scan "$WORK/boot"
echo "  leak scan${DENYLIST:+ and denylist}: clean"

# ------------------------------------------------------------ 5. sign and pack
step 5/5 "Sign manifest.json (key $KEY) and pack ${MPEU##*/}"
cp "$MANIFEST" "$WORK/manifest.json"
chmod 644 "$WORK/manifest.json"
if [ "$(id -u)" = 0 ] && [ -n "${SUDO_UID:-}" ]; then
    chown "$SUDO_UID:${SUDO_GID:-$SUDO_UID}" "$WORK" "$WORK/manifest.json"
fi
_gpg --batch --yes --local-user "$KEY" --detach-sign \
    --output "$WORK/manifest.json.sig" "$WORK/manifest.json" || die "gpg could not sign with key $KEY"
_gpg --batch --verify "$WORK/manifest.json.sig" "$WORK/manifest.json" 2>"$WORK/gpg-verify.log" \
    || { cat "$WORK/gpg-verify.log" >&2; die "the new signature does not verify"; }
python3 -I "$PY" pack --out "$WORK/out.mpeu" \
    --member "system.squashfs=$SQUASH" --member "boot.tar=$BOOTTAR" \
    --member "manifest.json=$WORK/manifest.json" --member "manifest.json.sig=$WORK/manifest.json.sig" \
    || die "could not write the container"
python3 -I "$PY" verify "$WORK/out.mpeu" | sed 's/^/  /' \
    || die "the container does not verify against its manifest"
LIMIT="${MPE_RELEASE_MAX_BYTES:-$((2 * 1024 * 1024 * 1024))}"
size="$(stat -c %s "$WORK/out.mpeu")"
[ "$size" -lt "$LIMIT" ] || die "${MPEU##*/} is $size bytes, at or over the $LIMIT-byte asset limit"
mv "$WORK/manifest.json.sig" "$SIG"
mv "$WORK/out.mpeu" "$MPEU"
if [ "$(id -u)" = 0 ] && [ -n "${SUDO_UID:-}" ]; then
    chown "$SUDO_UID:${SUDO_GID:-$SUDO_UID}" "$SIG" "$MPEU"
fi
chmod 644 "$SIG" "$MPEU"
echo ""
echo "sign-release: done -> $MPEU"
PRE=""
[ "$CHANNEL" = beta ] && PRE=" --prerelease"
echo "  Publish ($CHANNEL, by hand): gh release create v$VERSION$PRE $MPEU ${P}.manifest.json $SIG \\"
echo "      ${P}.surge-source.tar.gz ${P}.SOURCES.md ${P}.packages.txt ${P}.base-files.txt"
