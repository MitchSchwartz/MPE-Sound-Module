#!/bin/bash
# Install or refresh Pi path config and systemd units.
# From PC:  ./scripts/configure-pi-paths.sh [--force]
# On Pi:    ./scripts/configure-pi-paths.sh --local [--force]
#
# Point the device at a personal library checkout (the template is its `upstream` remote):
#   ./scripts/configure-pi-paths.sh --local --personal-repo PATH --paths-only
#     rewrites ONLY MPE_PERSONAL_REPO in /etc/mpe/mpe.env (old file kept as
#     mpe.env.pre-library.<ts>; undo = copy it back). No unit install, no restart:
#     the device keeps playing. Idempotent.
#   ./scripts/configure-pi-paths.sh --local --personal-repo PATH --force
#     the full regeneration, with that repo as MPE_PERSONAL_REPO.
# Either form also makes sure the checkout has an `upstream` remote when
# MPE_LIBRARY_UPSTREAM_URL is set in the environment (never written to a file here).
#
# Rewrite only the keys this script owns in /etc/mpe/mpe.env, carry every other
# key forward, and do nothing else (no unit install, no compile, no restart, no git):
#   ./scripts/configure-pi-paths.sh --local --env-only
# The A/B installer runs this on the first boot of a new slot. Idempotent: an
# unchanged file is not rewritten.

set -e

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
# shellcheck source=lib/paths.sh
source "$SCRIPT_DIR/lib/paths.sh"
# shellcheck source=lib/mpe-services.sh
source "$SCRIPT_DIR/lib/mpe-services.sh"

FORCE=false
LOCAL_FLAG=false
PATHS_ONLY=false
ENV_ONLY=false
PERSONAL_ARG=""
while [ $# -gt 0 ]; do
    case "$1" in
        --local) LOCAL_FLAG=true; shift ;;
        --force) FORCE=true; shift ;;
        --paths-only) PATHS_ONLY=true; shift ;;
        --env-only) ENV_ONLY=true; shift ;;
        --personal-repo) PERSONAL_ARG="${2:?--personal-repo needs a path}"; shift 2 ;;
        *) echo "Unknown option: $1" >&2; exit 2 ;;
    esac
done
if [ "$PATHS_ONLY" = true ] && [ -z "$PERSONAL_ARG" ]; then
    echo "ERROR: --paths-only needs --personal-repo PATH" >&2
    exit 2
fi
if [ "$ENV_ONLY" = true ] && [ "$PATHS_ONLY" = true ]; then
    echo "ERROR: --env-only and --paths-only are different modes; pick one" >&2
    exit 2
fi
# MPE_APPLIANCE_ENV_FILE: test harness only (same spirit as MPE_ENV_FILE).
APPLIANCE_ENV="${MPE_APPLIANCE_ENV_FILE:-/etc/mpe/mpe.env}"

# An offline image build (MPE_OFFLINE_BUILD=1) is always --local and never asks
# the device tree (the build host's is not the appliance's).
_is_pi() {
    [ -f /proc/device-tree/model ] && grep -qi raspberry /proc/device-tree/model 2>/dev/null
}

# Make sure the library checkout has the template as `upstream`. Only acts when
# MPE_LIBRARY_UPSTREAM_URL is set; the URL lives in the environment, not in a file.
_ensure_library_upstream() {
    local repo="${MPE_PERSONAL_REPO:-}" name="${MPE_LIBRARY_UPSTREAM_REMOTE:-upstream}" url cur
    [ -n "$repo" ] && [ -e "$repo/.git" ] || return 0
    url="${MPE_LIBRARY_UPSTREAM_URL:-}"
    cur="$(git -C "$repo" remote get-url "$name" 2>/dev/null || true)"
    if [ -z "$url" ]; then
        [ -n "$cur" ] || echo "  note: $repo has no '$name' remote; set MPE_LIBRARY_UPSTREAM_URL and re-run to add it"
        return 0
    fi
    if [ -z "$cur" ]; then
        git -C "$repo" remote add "$name" "$url"
        echo "  added remote '$name'"
    elif [ "$cur" != "$url" ]; then
        git -C "$repo" remote set-url "$name" "$url"
        echo "  updated remote '$name'"
    else
        echo "  remote '$name' already set"
    fi
}

# Rewrite one key in /etc/mpe/mpe.env, keeping the previous file. Idempotent.
_set_personal_repo_only() {
    local repo="$1" env="$APPLIANCE_ENV" new bk n
    if [ ! -f "$env" ]; then
        echo "ERROR: $env does not exist; run without --paths-only first." >&2
        exit 1
    fi
    if grep -qxF "MPE_PERSONAL_REPO=$repo" "$env"; then
        echo "MPE_PERSONAL_REPO already $repo in $env; nothing to change."
    else
        # Never reuse a name: a same-second second run must not overwrite the original backup.
        bk="$env.pre-library.$(date +%s)"; n=1
        while [ -e "$bk" ]; do n=$((n + 1)); bk="$env.pre-library.$(date +%s)-$n"; done
        sudo cp -a "$env" "$bk"
        new="$( { grep -v '^MPE_PERSONAL_REPO=' "$env" || true; echo "MPE_PERSONAL_REPO=$repo"; } )"
        printf '%s\n' "$new" | sudo tee "$env" >/dev/null
        echo "MPE_PERSONAL_REPO=$repo written (previous file kept as $env.pre-library.*)."
    fi
    _ensure_library_upstream
    echo "Services were not restarted. The browser picks the new value up on its next start."
}

# One KEY's value from the appliance env file (last occurrence, quotes stripped).
_appliance_env_var() {
    [ -f "$APPLIANCE_ENV" ] || return 1
    grep -E "^${1}=" "$APPLIANCE_ENV" 2>/dev/null | tail -1 | cut -d= -f2- | tr -d '"' | tr -d "'"
}

# Keys this script OWNS — it regenerates them from the current values, so the
# old file's copies are stale by definition. Everything else in the existing
# file is a deliberate appliance tuning and is carried forward verbatim.
#
# This used to be the other way round: a hand-maintained allowlist of four
# keys survived and everything else was silently dropped. MPE_CPU_GOVERNOR
# was not on that list, so every `--force` un-pinned the CPU governor — and
# --force is what deploy-all.sh, deploy-crash-fixes.sh, deploy-boot-animation.sh,
# setup-touch-pi.sh, `mpe engine sync-units` and the AGENTS.md "apply branch"
# workflow all run. A routine deploy quietly reverted a latency fix, with no
# message and nothing to grep for afterwards. MPE_JACK_BUFFER was in the same
# position. Preserve-by-default means the next tunable added to mpe.env does
# not have to be remembered here to survive.
_owned_keys="MPE_PI_USER MPE_HOME MPE_MODULE_REPO MPE_PERSONAL_REPO \
MPE_SURGE_ROOT MPE_SURGE_DOCS MPE_SURGE_LOG MPE_FAVORITES_NAME MPE_UI_MODE \
MPE_AUDIO_PROFILE MPE_JACK_BUFFER MPE_SURGE_BUFFER_SIZE MPE_SURGE_SAMPLE_RATE MPE_DAC_VOLUME_DB"

# Print the regenerated appliance env file: owned keys from the current values,
# then every other KEY=value line of the existing file, verbatim and in order.
# Sets _carried (the carried lines) as a side effect; call it directly, not in $().
_render_appliance_env() {
    local _preserved_audio_profile="" _preserved_surge_buffer="" _preserved_jack_buffer=""
    local _preserved_surge_sample_rate="" _preserved_dac_volume_db="" _line _key
    if [ -f "$APPLIANCE_ENV" ]; then
        _preserved_audio_profile="$(_appliance_env_var MPE_AUDIO_PROFILE || true)"
        _preserved_surge_buffer="$(_appliance_env_var MPE_SURGE_BUFFER_SIZE || true)"
        _preserved_jack_buffer="$(_appliance_env_var MPE_JACK_BUFFER || true)"
        _preserved_surge_sample_rate="$(_appliance_env_var MPE_SURGE_SAMPLE_RATE || true)"
        _preserved_dac_volume_db="$(_appliance_env_var MPE_DAC_VOLUME_DB || true)"
    fi
    _carried=""
    if [ -f "$APPLIANCE_ENV" ]; then
        while IFS= read -r _line; do
            case "$_line" in
                ""|\#*) continue ;;
                *=*) ;;
                *) continue ;;
            esac
            _key="${_line%%=*}"
            case " $_owned_keys " in
                *" $_key "*) continue ;;
            esac
            _carried="${_carried}${_line}"$'\n'
        done < "$APPLIANCE_ENV"
    fi
    if [ -n "$_preserved_audio_profile" ]; then
        MPE_AUDIO_PROFILE="$_preserved_audio_profile"
    fi
    # Logs moved from $HOME to /run/mpe/log (scripts/lib/paths.sh). An env file
    # written before then pins the old default; nobody chose it, so it follows
    # the move. Any other value was a choice and is kept.
    case "$LOG_FILE" in
        "$HOME/surge-cli.log" | "${MPE_HOME:-$HOME}/surge-cli.log")
            LOG_FILE="$MPE_LOG_DIR/surge-cli.log" ;;
    esac
    {
        echo "MPE_PI_USER=$MPE_PI_USER"
        echo "MPE_HOME=$HOME"
        echo "MPE_MODULE_REPO=$MPE_MODULE_REPO"
        echo "MPE_PERSONAL_REPO=${MPE_PERSONAL_REPO:-$HOME/MPE-Library}"
        echo "MPE_SURGE_ROOT=$MPE_SURGE_ROOT"
        echo "MPE_SURGE_DOCS=\"$MPE_SURGE_DOCS\""
        echo "MPE_SURGE_LOG=$LOG_FILE"
        echo "MPE_FAVORITES_NAME=\"$MPE_FAVORITES_NAME\""
        echo "MPE_UI_MODE=\"$MPE_UI_MODE\""
        echo "MPE_AUDIO_PROFILE=${MPE_AUDIO_PROFILE:-standalone}"
        # The two keys are deliberately independent (spec D6) and must not be
        # written equal: MPE_JACK_BUFFER is the graph period, MPE_SURGE_BUFFER_SIZE
        # only feeds calibration + MIDI offset. Preserve each on its own terms.
        if [ -n "$_preserved_jack_buffer" ]; then
            echo "MPE_JACK_BUFFER=$_preserved_jack_buffer"
        else
            echo "MPE_JACK_BUFFER=256"
        fi
        if [ -n "$_preserved_surge_buffer" ]; then
            echo "MPE_SURGE_BUFFER_SIZE=$_preserved_surge_buffer"
        else
            echo "MPE_SURGE_BUFFER_SIZE=1024"
        fi
        if [ -n "$_preserved_surge_sample_rate" ]; then
            echo "MPE_SURGE_SAMPLE_RATE=$_preserved_surge_sample_rate"
        else
            echo "MPE_SURGE_SAMPLE_RATE=48000"
        fi
        if [ -n "$_preserved_dac_volume_db" ]; then
            echo "MPE_DAC_VOLUME_DB=$_preserved_dac_volume_db"
        else
            echo "MPE_DAC_VOLUME_DB=-30"
        fi
        if [ -n "$_carried" ]; then
            echo ""
            echo "# Carried forward from the previous /etc/mpe/mpe.env."
            printf '%s' "$_carried"
        fi
    }
}

# Regenerate the appliance env file (owned keys rewritten, the rest carried).
# Written to a temp file beside it, then renamed: a power cut leaves the old
# file or the new one, never half of one. Returns 1 when nothing changed.
_write_appliance_env() {
    local dir tmp new
    MPE_PI_USER="${MPE_PI_USER:-$(whoami)}"
    new="$(mktemp)"
    _render_appliance_env >"$new"
    if [ -f "$APPLIANCE_ENV" ] && cmp -s "$new" "$APPLIANCE_ENV"; then
        rm -f "$new"
        echo "  $APPLIANCE_ENV unchanged"
        return 1
    fi
    dir="$(dirname "$APPLIANCE_ENV")"
    sudo mkdir -p "$dir"
    tmp="$dir/.mpe.env.new.$$"
    sudo tee "$tmp" <"$new" >/dev/null
    rm -f "$new"
    sudo chmod 644 "$tmp"
    sudo mv -f "$tmp" "$APPLIANCE_ENV"
    if [ -n "$_carried" ]; then
        echo "  preserved appliance tunings:" \
             "$(printf '%s' "$_carried" | cut -d= -f1 | tr '\n' ' ')"
    fi
    return 0
}

_run_env_only() {
    if [ -n "$PERSONAL_ARG" ]; then
        if [ ! -d "$PERSONAL_ARG" ]; then
            echo "ERROR: --personal-repo $PERSONAL_ARG is not a directory" >&2
            exit 1
        fi
        MPE_PERSONAL_REPO="$(cd "$PERSONAL_ARG" && pwd)"
    fi
    echo "Rewriting the owned keys of $APPLIANCE_ENV (no units, no build, no restart)"
    _write_appliance_env || true
}

_run_on_pi() {
    if [ -n "$PERSONAL_ARG" ]; then
        if [ ! -d "$PERSONAL_ARG" ]; then
            echo "ERROR: --personal-repo $PERSONAL_ARG is not a directory" >&2
            exit 1
        fi
        MPE_PERSONAL_REPO="$(cd "$PERSONAL_ARG" && pwd)"
    fi
    if [ "$PATHS_ONLY" = true ]; then
        _set_personal_repo_only "$MPE_PERSONAL_REPO"
        return 0
    fi
    MPE_PI_USER="${MPE_PI_USER:-$(whoami)}"
    MPE_SCRIPTS_DIR="$MPE_MODULE_REPO/scripts"

    if [ ! -d "$MPE_MODULE_REPO" ]; then
        echo "ERROR: MPE-Module not found at $MPE_MODULE_REPO"
        exit 1
    fi

    echo "Pi path configuration"
    echo "  User:           $MPE_PI_USER"
    echo "  MPE-Module:     $MPE_MODULE_REPO"
    echo "  Assets repo:    ${MPE_PERSONAL_REPO:-"(not cloned yet)"}"
    echo "  Surge root:     $MPE_SURGE_ROOT"
    echo "  Favorites name: $MPE_FAVORITES_NAME"
    echo "  UI mode:        $MPE_UI_MODE"
    echo "  Audio profile:  ${MPE_AUDIO_PROFILE:-standalone}"
    echo ""

    _ensure_library_upstream
    if [ "$FORCE" = true ] || [ ! -f "$APPLIANCE_ENV" ]; then
        echo "Writing $APPLIANCE_ENV ..."
        # Returns 1 when the file is already current; under set -e that must
        # not end the run (a second --force on a built unit hit exactly this).
        _write_appliance_env || true
    else
        echo "Keeping existing $APPLIANCE_ENV (use --force to rewrite paths; audio profile preserved on --force)"
    fi

    mpe_source_appliance_env

    _install_service() {
        local src="$1"
        local name
        name="$(basename "$src")"
        sed \
            -e "s|@MPE_PI_USER@|$MPE_PI_USER|g" \
            -e "s|@MPE_MODULE_REPO@|$MPE_MODULE_REPO|g" \
            -e "s|@MPE_SCRIPTS_DIR@|$MPE_SCRIPTS_DIR|g" \
            "$src" | sudo tee "/etc/systemd/system/$name" > /dev/null
        echo "  ✓ $name"
    }

    echo "Building compiled peak meter (Phase 5)..."
    "$MPE_MODULE_REPO/scripts/build-mpe-peak-meter.sh" --required
    echo ""

    echo "Installing systemd units..."
    for svc in "$MPE_MODULE_REPO/config/"*.service; do
        [ -f "$svc" ] || continue
        _install_service "$svc"
    done

    _install_usb_gadget_dropin() {
        local dropin_dir="/etc/systemd/system/usb-audio-gadget.service.d"
        local mpe_home="${MPE_HOME:-$HOME}"
        sudo mkdir -p "$dropin_dir"
        sudo tee "$dropin_dir/home.conf" > /dev/null <<EOF
[Service]
Environment=HOME=$mpe_home
EOF
        echo "  ✓ usb-audio-gadget.service.d/home.conf (HOME=$mpe_home)"
    }
    _install_usb_gadget_dropin

    mpe_retire_touch_shutdown_animation_unit
    mpe_sudo_sctl daemon-reload
    echo ""
    echo "Enabling services (MPE_UI_MODE=$MPE_UI_MODE)..."
    echo "Installing udev rules..."
    "$MPE_MODULE_REPO/scripts/install-udev-rules.sh"
    mpe_enable_core_services
    echo ""
    echo "Applying Phase 0 appliance hygiene (timers, services, IRQ, cmdline)..."
    mpe_sudo "$MPE_MODULE_REPO/scripts/apply-appliance-hygiene.sh" || true
    echo ""
    echo "Done. Restart: sudo systemctl restart surge-xt-cli $(mpe_patch_browser_unit)"
}

if [ "$LOCAL_FLAG" = true ] || mpe_offline || _is_pi; then
    if [ "$ENV_ONLY" = true ]; then
        _run_env_only
    else
        _run_on_pi
    fi
else
    echo "Configuring Pi at $PI_USER@$PI_HOST via SSH..."
    _extra=""
    [ "$FORCE" = true ] && _extra=" --force"
    [ "$PATHS_ONLY" = true ] && _extra="$_extra --paths-only"
    [ "$ENV_ONLY" = true ] && _extra="$_extra --env-only"
    [ -n "$PERSONAL_ARG" ] && _extra="$_extra --personal-repo '$PERSONAL_ARG'"
    if [ -n "$PI_MPE_MODULE" ]; then
        mpe_pi_ssh "cd '$PI_MPE_MODULE' && ./scripts/configure-pi-paths.sh --local$_extra"
    else
        mpe_pi_ssh 'cd "${MPE_MODULE_REPO:-$HOME/MPE-Module}" && ./scripts/configure-pi-paths.sh --local'"$_extra"
    fi
fi
