#!/bin/bash
# Enable/restart the correct patch browser UI based on MPE_UI_MODE (oled | touch).

# shellcheck source=engine-switch-check.sh
source "${BASH_SOURCE[0]%/*}/engine-switch-check.sh"
# Every systemctl call goes through mpe_sctl / mpe_sudo_sctl: in an offline image
# build (MPE_OFFLINE_BUILD=1) they only enable, disable and mask; nothing starts.
# shellcheck source=SCRIPTDIR/offline-build.sh
source "${BASH_SOURCE[0]%/*}/offline-build.sh"

_mpe_ui_mode_normalized() {
    # Units get MPE_UI_MODE through EnvironmentFile; sudo, ssh and the dev-mode
    # deploy do not. Ask the appliance's own file before defaulting, or a touch
    # unit restarts the OLED browser, which stops the touch one (2026-12-17).
    local mode="${MPE_UI_MODE:-}"
    [ -n "$mode" ] || mode="$(mpe_read_appliance_env_var MPE_UI_MODE 2>/dev/null || true)"
    case "${mode:-oled}" in
        touch) echo touch ;;
        oled | encoder | *) echo oled ;;
    esac
}

mpe_patch_browser_unit() {
    if [ "$(_mpe_ui_mode_normalized)" = touch ]; then
        echo touch-patch-browser.service
    else
        echo patch-browser.service
    fi
}

# Read one KEY=value from /etc/mpe/mpe.env (appliance canon — not repo config/mpe.env).
# MPE_APPLIANCE_ENV points elsewhere (tests).
mpe_read_appliance_env_var() {
    local key="$1"
    local file="${MPE_APPLIANCE_ENV:-/etc/mpe/mpe.env}"
    [ -f "$file" ] || return 1
    grep -E "^${key}=" "$file" 2>/dev/null | tail -1 | cut -d= -f2- | tr -d '"' | tr -d "'"
}

# Reload runtime profile from the appliance env file.
mpe_source_appliance_env() {
    if [ -n "${MPE_ENV_FILE+x}" ]; then
        if [ -n "$MPE_ENV_FILE" ] && [ -f "$MPE_ENV_FILE" ]; then
            # shellcheck disable=SC1091
            set -a
            source "$MPE_ENV_FILE"
            set +a
        fi
        MPE_AUDIO_PROFILE="${MPE_AUDIO_PROFILE:-standalone}"
        export MPE_AUDIO_PROFILE
        # shellcheck source=audio-engine.sh
        source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/audio-engine.sh"
        mpe_export_synced_buffer_env
        return 0
    fi
    if [ ! -f /etc/mpe/mpe.env ]; then
        return 0
    fi
    # shellcheck disable=SC1091
    set -a
    source /etc/mpe/mpe.env
    set +a
    MPE_AUDIO_PROFILE="${MPE_AUDIO_PROFILE:-standalone}"
    export MPE_AUDIO_PROFILE
    # shellcheck source=audio-engine.sh
    source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/audio-engine.sh"
    mpe_export_synced_buffer_env
}

mpe_retire_touch_shutdown_animation_unit() {
    local legacy=touch-shutdown-animation.service
    local shipped="${MPE_MODULE_REPO:-}/config/touch-shutdown-animation.service"
    mpe_sudo_sctl disable --now "$legacy" 2>/dev/null || true
    if [ ! -f "$shipped" ] && [ -f "/etc/systemd/system/$legacy" ]; then
        sudo rm -f "/etc/systemd/system/$legacy"
        echo "  Removed stale $legacy (use mpe-shutdown-splash.service)"
        mpe_sudo_sctl daemon-reload
    fi
}


mpe_enable_patch_browser_ui() {
    local mode unit other
    mode="$(_mpe_ui_mode_normalized)"
    if [ "$mode" = touch ]; then
        unit=touch-patch-browser.service
        other=patch-browser.service
        mpe_retire_touch_shutdown_animation_unit
        mpe_sudo_sctl disable --now boot-animation.service shutdown-animation.service 2>/dev/null || true
        mpe_sudo_sctl enable touch-boot-animation.service mpe-shutdown-splash.service 2>/dev/null || true
    else
        unit=patch-browser.service
        other=touch-patch-browser.service
        mpe_sudo_sctl disable --now touch-boot-animation.service mpe-shutdown-splash.service 2>/dev/null || true
        mpe_sudo_sctl enable boot-animation.service shutdown-animation.service 2>/dev/null || true
    fi

    mpe_sudo_sctl disable --now "$other" 2>/dev/null || true
    mpe_sudo_sctl enable --now "$unit"
    echo "  Patch browser UI: $mode ($unit enabled, $other disabled)"
}

mpe_enable_usb_audio_gadget() {
    # shellcheck source=lib/gadget-persist.sh
    source "${BASH_SOURCE[0]%/*}/gadget-persist.sh"
    # Host-route watcher starts after Surge via surge-xt-cli.service ExecStartPost
    # (start-uac2-watchdog-if-needed.sh). Never start it here — boot sync and profile
    # switches both run before Surge is listening.

    if [ "${MPE_AUDIO_PROFILE:-standalone}" = "usb-host" ] \
        || [ "${MPE_AUDIO_PROFILE:-standalone}" = "usb-host-session" ]; then
        mpe_sudo_sctl enable --now usb-audio-gadget.service 2>/dev/null || true
        mpe_sudo_sctl enable uac2-stall-watchdog.service 2>/dev/null || true
        echo "  USB audio gadget: enabled (MPE_AUDIO_PROFILE=${MPE_AUDIO_PROFILE})"
        echo "  UAC2 host-route watcher: enabled (starts after Surge)"
    else
        mpe_sudo_sctl disable --now uac2-stall-watchdog.service 2>/dev/null || true
        mpe_sudo_sctl disable --now mic-to-uac2-bridge.service 2>/dev/null || true
        if mpe_gadget_persist_enabled && ! mpe_gadget_hw_configured; then
            mpe_sudo_sctl disable --now usb-audio-gadget.service 2>/dev/null || true
            mpe_sudo_sctl reset-failed usb-audio-gadget.service 2>/dev/null || true
            echo "  USB audio gadget: not configured (no UDC, no dr_mode=peripheral) — run setup-pi5-usb-host.sh to enable"
        elif mpe_gadget_persist_enabled; then
            mpe_sudo_sctl enable --now usb-audio-gadget.service 2>/dev/null || true
            echo "  USB audio gadget: kept bound (MPE_USB_GADGET_PERSIST=1; Surge on analog)"
        else
            mpe_sudo_sctl disable --now usb-audio-gadget.service 2>/dev/null || true
            echo "  USB audio gadget: disabled (MPE_USB_GADGET_PERSIST=0)"
        fi
    fi
}

mpe_enable_audio_profile_sync() {
    mpe_sudo_sctl enable mpe-audio-profile-sync.service 2>/dev/null || true
}

mpe_enable_core_services() {
    mpe_enable_usb_audio_gadget
    mpe_enable_audio_profile_sync
    mpe_sudo_sctl enable mpe-cpu-governor.service 2>/dev/null || true
    mpe_sudo_sctl enable --now mpe-jackd.service 2>/dev/null || true
    mpe_sudo_sctl enable --now mpe-pressure-remap.service 2>/dev/null || true
    if [ "$(mpe_read_appliance_env_var MPE_MIDI_CLOCK_IN_ENABLED 2>/dev/null || echo 1)" = "1" ]; then
        mpe_sudo_sctl enable --now midi-clock-in.service 2>/dev/null || true
    fi
    mpe_sudo_sctl enable --now surge-poly-governor.service 2>/dev/null || true
    mpe_sudo_sctl enable --now surge-xt-cli.service 2>/dev/null || true
    mpe_sudo_sctl enable surge-watchdog.service 2>/dev/null || true
    # The engine units are enabled constantly, as install-units.sh does, from the
    # same list (the authority's): the owner's switch (engine_switch.py, asked by
    # engine-gate.sh) decides whether they run. mpe-looper-session is udev-started
    # and has no [Install], so the list leaves it out.
    local engine_units=() _eu
    while IFS= read -r _eu; do engine_units+=("$_eu.service"); done \
        < <(mpe_engine_enable_units "$MPE_MODULE_REPO/config")
    if [ "${#engine_units[@]}" -eq 0 ]; then
        echo "WARNING: no engine units to enable (patch_browser/engine_switch.py all-units gave none)" >&2
    fi
    engine_units+=("$(mpe_engine_watchdog_unit).service")
    mpe_sudo_sctl enable "${engine_units[@]}" 2>/dev/null || true
    mpe_engine_gate_present "$MPE_MODULE_REPO" || true
    mpe_enable_patch_browser_ui
}

mpe_restart_core_services() {
    local browser u
    browser="$(mpe_patch_browser_unit)"
    # Every long-running repo unit that is running gets the new code, not only
    # Surge and the UI (2026-12-14: a deploy left eight units on day-old code,
    # and the remapper read live pressure from a path the new UI no longer wrote).
    # jackd first: its PartOf clients come back with it. Units not running are
    # left alone: an engine switched off or an opt-in unit stays as it is.
    mpe_sudo_sctl restart mpe-jackd.service 2>/dev/null || true
    # shellcheck source=units-health.sh
    source "${BASH_SOURCE[0]%/*}/units-health.sh"
    while IFS= read -r u; do
        case "$u" in mpe-jackd|surge-xt-cli|patch-browser|touch-patch-browser|mpe-peak-meter) continue ;; esac
        mpe_sctl is-active --quiet "$u.service" 2>/dev/null || continue
        mpe_sudo_sctl restart "$u.service" 2>/dev/null || true
    done < <(mpe_repo_long_running_units "${MPE_MODULE_REPO:-${BASH_SOURCE[0]%/scripts/lib/*}}")
    mpe_sudo_sctl restart surge-xt-cli.service 2>/dev/null || true
    if [ "$(_mpe_ui_mode_normalized)" = oled ]; then
        mpe_sudo_sctl restart boot-animation.service 2>/dev/null || true
    elif [ "$(_mpe_ui_mode_normalized)" = touch ]; then
        mpe_sudo_sctl restart touch-boot-animation.service 2>/dev/null || true
    fi
    if mpe_sctl is-enabled --quiet "$browser" 2>/dev/null; then
        mpe_sudo_sctl restart "$browser" 2>/dev/null || true
    else
        mpe_sudo_sctl start "$browser" 2>/dev/null || true
    fi
    mpe_restart_peak_meter
}

# mpe-peak-meter is PartOf=mpe-jackd.service. PartOf propagates BOTH stop and
# restart, so an ordinary `systemctl restart mpe-jackd` brings the meter back on
# its own -- and every path in audio-engine.sh uses restart. Those are fine.
#
# The hole is a jackd STOP:
#   * `systemctl stop mpe-jackd` stops the meter, and a later `start` of
#     mpe-jackd starts nothing that is PartOf it
#
# The unit then sits inactive with Result=success and ExecMainStatus=0, looking
# entirely healthy, while the meter reads zero forever -- indistinguishable from
# real silence. Found 2026-09-02 when Mitch noticed his meter was off after
# measure-dac-loopback.sh stopped the graph outright.
#
# A jackd crash or kill used to be the second half of this hole: the client
# exited 0 on JACK's shutdown callback, so Restart=on-failure never fired. Since
# 2026-10-11 it exits 1 there (mpe-peak-meter.c, end of main), and systemd
# restarts it. That half no longer needs this workaround; the stop half does.
#
# Start (not restart) and only when enabled: the unit is opt-in, gated on
# MPE_PEAK_METER=1, and starting a disabled one would defeat that. `start` on an
# already-running unit is a no-op, which is what we want here.
mpe_restart_peak_meter() {
    mpe_sctl is-enabled --quiet mpe-peak-meter.service 2>/dev/null || return 0
    mpe_sudo_sctl start mpe-peak-meter.service 2>/dev/null || true
}
