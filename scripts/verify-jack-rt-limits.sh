#!/usr/bin/env bash
# Verify jackd2 RT limits and audio group — non-zero ulimit -r required for trustworthy JACK.
# jackd2's debconf question decides whether RT limits are written; a "no" (or a
# skipped pre-seed) leaves ulimit -r at 0. install-pi5-day0-tier1.sh pre-seeds it.
#
# Offline image build (MPE_OFFLINE_BUILD=1): the user argument is required and the
# login ulimit -r check is skipped (no login exists in an image being built); the
# limits file, the group and jackd are still checked.
set -euo pipefail

fail=0
offline=false
[ "${MPE_OFFLINE_BUILD:-0}" = 1 ] && offline=true
if [ "$offline" = true ] && [ -z "${1:-}" ]; then
    echo "ERROR: offline build (MPE_OFFLINE_BUILD=1): pass the appliance user" >&2
    exit 2
fi
user="${1:-$(id -un)}"

if [ ! -f /etc/security/limits.d/audio.conf ]; then
    echo "FAIL: /etc/security/limits.d/audio.conf missing (jackd2 RT prompt likely answered no)" >&2
    echo "  Repair: sudo ./scripts/install-jack-audio-limits.sh" >&2
    fail=1
else
    echo "OK: /etc/security/limits.d/audio.conf present"
fi

if id -nG "$user" 2>/dev/null | tr ' ' '\n' | grep -qx audio; then
    echo "OK: user $user is in group audio"
else
    echo "FAIL: user $user not in group audio (sudo usermod -aG audio $user, re-login)" >&2
    fail=1
fi

# Read the limit from a FRESH login: group membership and limits.d only apply at login,
# so the calling session (e.g. the ssh session that just ran usermod) still reads 0.
# Plain `su -` prompts for a password when not root and fell back to that stale
# session, failing every first provisioning run (rehearsal 2026-12-14). `sudo -n su -`
# opens a real login non-interactively; the last fallback stays the current session.
if [ "$offline" = true ]; then
    echo "offline build: skipped: ulimit -r for $user (needs a login on the running unit)" >&2
    rt_limit=""
else
    rt_limit="$( (sudo -n su - "$user" -c 'ulimit -r' || su - "$user" -c 'ulimit -r' || ulimit -r) 2>/dev/null </dev/null | tail -1)"
fi
if [ "$offline" = true ]; then
    :
elif [ "${rt_limit:-0}" -gt 0 ] 2>/dev/null; then
    echo "OK: ulimit -r = $rt_limit (for user $user)"
else
    echo "FAIL: ulimit -r is zero for $user — JACK runs without RT priority" >&2
    fail=1
fi

if command -v jackd >/dev/null 2>&1; then
    echo "OK: jackd $(jackd --version 2>&1 | head -1)"
else
    echo "FAIL: jackd not installed" >&2
    fail=1
fi

exit "$fail"
