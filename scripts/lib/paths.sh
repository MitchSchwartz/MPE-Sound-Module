#!/bin/bash
# Single path loader — PC and Pi. Override via config/mpe.env or /etc/mpe/mpe.env.

if [ -n "${BASH_SOURCE[0]}" ]; then
    _PATHS_LIB="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
else
    _PATHS_LIB="$(cd "$(dirname "$0")/lib" && pwd)"
fi
_MPE_MODULE_ROOT="$(cd "$_PATHS_LIB/../.." && pwd)"

# Offline image build (MPE_OFFLINE_BUILD=1, scripts/lib/offline-build.sh): the
# build runs as root on a build host, so the caller's $HOME says nothing about the
# appliance. The user is required and its home is /home/$MPE_PI_USER.
if [ "${MPE_OFFLINE_BUILD:-0}" = 1 ]; then
    if [ -z "${MPE_PI_USER:-}" ]; then
        echo "ERROR: offline build (MPE_OFFLINE_BUILD=1): set MPE_PI_USER" >&2
        exit 1
    fi
    export HOME="/home/$MPE_PI_USER"
fi

# MPE_ENV_FILE: test harness only — when set, skip /etc/mpe/mpe.env entirely.
# Empty MPE_ENV_FILE = hermetic (process env only). Unset = appliance default.
if [ -n "${MPE_ENV_FILE+x}" ]; then
    if [ -n "$MPE_ENV_FILE" ] && [ -f "$MPE_ENV_FILE" ]; then
        # shellcheck disable=SC1091
        source "$MPE_ENV_FILE"
    fi
elif [ -f /etc/mpe/mpe.env ]; then
    # shellcheck disable=SC1091
    source /etc/mpe/mpe.env
elif [ -f "${HOME:-/tmp}/.config/mpe/mpe.env" ]; then
    # shellcheck disable=SC1091
    source "${HOME}/.config/mpe/mpe.env"
fi

if [ -n "${MPE_CLI_CONFIG:-}" ] && [ -f "$MPE_CLI_CONFIG" ]; then
    # shellcheck disable=SC1091
    source "$MPE_CLI_CONFIG"
fi

if [ -f "$_MPE_MODULE_ROOT/config/mpe.env" ]; then
    # shellcheck disable=SC1091
    source "$_MPE_MODULE_ROOT/config/mpe.env"
fi

MPE_MODULE_REPO="${MPE_MODULE_REPO:-$_MPE_MODULE_ROOT}"

# systemd runs some oneshots as root; honor Pi user home for Surge/logs when set.
mpe_apply_pi_home() {
    if [ -n "${MPE_HOME:-}" ]; then
        export HOME="$MPE_HOME"
        return 0
    fi
    local u="${MPE_PI_USER:-}"
    if [ -z "$u" ] && [ -f /etc/mpe/mpe.env ]; then
        u="$(grep -E '^MPE_PI_USER=' /etc/mpe/mpe.env 2>/dev/null | cut -d= -f2- | tr -d '"' || true)"
    fi
    if [ "$(id -un 2>/dev/null || true)" = root ] && [ -n "$u" ] && [ -d "/home/$u" ]; then
        export HOME="/home/$u"
    fi
}

mpe_apply_pi_home

# The personal library checkout: the user's own full copy of the template
# library (patches, settings snapshots, captures). Same candidates, same order
# as patch_scanner.resolve_personal_repo(). The clean template is a git remote
# of that checkout, named `upstream`.
MPE_PERSONAL_REPO="${MPE_PERSONAL_REPO:-}"
if [ -n "$MPE_PERSONAL_REPO" ] && [ -d "$MPE_PERSONAL_REPO" ]; then
    MPE_PERSONAL_REPO="$(cd "$MPE_PERSONAL_REPO" && pwd)"
else
    for _cand in MPE-Library MPE-Personal mpe-assets; do
        if [ -d "$MPE_MODULE_REPO/../$_cand" ]; then
            MPE_PERSONAL_REPO="$(cd "$MPE_MODULE_REPO/../$_cand" && pwd)"
            break
        fi
    done
    unset _cand
fi
# Remote names and branch of the template inside the personal checkout.
MPE_LIBRARY_ORIGIN_REMOTE="${MPE_LIBRARY_ORIGIN_REMOTE:-origin}"
MPE_LIBRARY_UPSTREAM_REMOTE="${MPE_LIBRARY_UPSTREAM_REMOTE:-upstream}"
MPE_LIBRARY_UPSTREAM_REF="${MPE_LIBRARY_UPSTREAM_REF:-main}"
export MPE_LIBRARY_ORIGIN_REMOTE MPE_LIBRARY_UPSTREAM_REMOTE MPE_LIBRARY_UPSTREAM_REF
MPE_ASSETS_DIR="${MPE_PERSONAL_REPO:+$MPE_PERSONAL_REPO/assets}"

MPE_SURGE_ROOT="${MPE_SURGE_ROOT:-$HOME/surge}"
MPE_SURGE_RESOURCES="${MPE_SURGE_RESOURCES:-$MPE_SURGE_ROOT/resources/data}"
SURGE_CLI="${SURGE_CLI:-$MPE_SURGE_ROOT/build/surge_xt_products/surge-xt-cli}"
MPE_SURGE_DOCS="${MPE_SURGE_DOCS:-$HOME/Documents/Surge XT}"
MPE_SURGE_USER_DEFAULTS="${MPE_SURGE_USER_DEFAULTS:-$HOME/.local/share/Surge XT/SurgeXTUserDefaults.xml}"
# Logs are runtime data: they live in /run/mpe/log (tmpfs, empty at every boot;
# the journal keeps the history). They used to be appended to forever in $HOME
# on the SD card. MPE_LOG_DIR moves them all; MPE_SURGE_LOG etc. move one.
MPE_LOG_DIR="${MPE_LOG_DIR:-${MPE_RUN_DIR:-/run/mpe}/log}"
LOG_FILE="${MPE_SURGE_LOG:-$MPE_LOG_DIR/surge-cli.log}"
# Persistent appliance state that is not a user setting (shutdown trace, ...).
# Never the code tree: that becomes read-only in an image.
MPE_STATE_DIR="${MPE_STATE_DIR:-$HOME/.mpe/state}"

PI_HOST="${PI_HOST:-raspberrypi2.local}"
# No safe default: Raspberry Pi Imager requires a custom username per-device (no
# more shipped "pi" user), so this must come from config/mpe.env or the environment.
PI_USER="${PI_USER:-}"
SSH_KEY="${SSH_KEY:-$HOME/.ssh/surge_pi_key}"
PI_MPE_MODULE="${PI_MPE_MODULE:-}"
PI_MPE_PERSONAL="${PI_MPE_PERSONAL:-}"
MPE_FAVORITES_NAME="${MPE_FAVORITES_NAME:-!Quick Access}"
MPE_UI_MODE="${MPE_UI_MODE:-oled}"
MPE_AUDIO_PROFILE="${MPE_AUDIO_PROFILE:-standalone}"
MPE_SURGE_SAMPLE_RATE="${MPE_SURGE_SAMPLE_RATE:-48000}"

if [ -z "${SURGE_XT_DIR:-}" ]; then
    if [ -n "${USERPROFILE:-}" ] && command -v cygpath >/dev/null 2>&1; then
        SURGE_XT_DIR="$(cygpath -u "$USERPROFILE")/Documents/Surge XT"
    else
        SURGE_XT_DIR="$HOME/Documents/Surge XT"
    fi
fi
if [ -n "${USERPROFILE:-}" ] && command -v cygpath >/dev/null 2>&1; then
    _default_programdata="$(cygpath -u "$USERPROFILE")/../ProgramData/Surge XT"
else
    _default_programdata="/c/ProgramData/Surge XT"
fi
SURGE_PROGRAMDATA="${SURGE_PROGRAMDATA:-$_default_programdata}"

# mpe_prepare_log FILE: make FILE's directory exist and print the path to append
# to. /run/mpe is created by the units' RuntimeDirectory=mpe, owned by the
# appliance user; a root caller (uac2-stall-watchdog) that has to create it hands
# the new directories to MPE_PI_USER so the user's units can still write there.
# Falls back to ${TMPDIR:-/tmp}/mpe/log, like mpe_run_dir, rather than losing it.
mpe_prepare_log() {
    local file="$1" dir missing="" d
    dir="$(dirname "$file")"
    if [ ! -d "$dir" ]; then
        d="$dir"
        while [ -n "$d" ] && [ "$d" != / ] && [ ! -d "$d" ]; do
            missing="$d $missing"
            d="$(dirname "$d")"
        done
        if mkdir -p "$dir" 2>/dev/null && [ "$(id -u)" = 0 ] && [ -n "${MPE_PI_USER:-}" ] \
            && id "$MPE_PI_USER" >/dev/null 2>&1; then
            # shellcheck disable=SC2086  # word-split on purpose: one path per word
            chown "$MPE_PI_USER:" $missing 2>/dev/null || true
        fi
    fi
    if [ -d "$dir" ] && [ -w "$dir" ]; then
        printf '%s' "$file"
        return 0
    fi
    local fallback="${TMPDIR:-/tmp}/mpe/log"
    mkdir -p "$fallback" 2>/dev/null || true
    echo "WARNING: $dir not writable — logging to $fallback" >&2
    printf '%s/%s' "$fallback" "$(basename "$file")"
}

mpe_require_personal() {
    if [ -z "$MPE_PERSONAL_REPO" ] || [ ! -d "$MPE_ASSETS_DIR" ]; then
        echo "ERROR: Private assets repo not found."
        echo "Clone your personal library beside MPE-Module or set MPE_PERSONAL_REPO."
        exit 1
    fi
}

mpe_pi_repo_path() {
    if [ -n "$PI_MPE_MODULE" ]; then
        printf '%s' "$PI_MPE_MODULE"
    else
        printf '%s' '${MPE_MODULE_REPO:-$HOME/MPE-Module}'
    fi
}

mpe_pi_source_line() {
    printf 'source %s/scripts/lib/paths.sh' "$(mpe_pi_repo_path)"
}

mpe_pi_ssh() {
    if [ -z "$PI_USER" ]; then
        echo "ERROR: PI_USER not set." >&2
        echo "Copy config/mpe.env.example to config/mpe.env and set PI_USER to your Pi's login username." >&2
        exit 1
    fi
    ssh -i "$SSH_KEY" "$PI_USER@$PI_HOST" "$@"
}

mpe_pi_bash() {
    local cmd="$1"
    mpe_pi_ssh "bash -lc '$(mpe_pi_source_line); ${cmd}'"
}
