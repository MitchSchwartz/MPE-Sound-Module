#!/usr/bin/env bash
# Install the appliance's systemd units from config/ into /etc/systemd/system.
#
#   sudo ./scripts/install-units.sh            # install + reproduce enable state
#   sudo ./scripts/install-units.sh --dry-run  # show what would change
#   sudo ./scripts/install-units.sh --diff     # diff repo copies vs installed
#
# Idempotent. Reproduces the RECORDED enable state rather than enabling
# everything: three units are deliberately disabled on the appliance and one is
# static (no [Install] section). Blanket `systemctl enable *` would change the
# instrument's boot behaviour.
#
# Captured from the live appliance 2026-08-16. If you change enablement on the
# Pi, update ENABLED/DISABLED below or the next restore silently reverts it.

set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
# config/ holds the templates and is the single source of truth. There used to be a
# second, pre-rendered copy in systemd/ that this script read instead — two committed
# copies of every unit, and adding to one silently missed the other (2026-08-17: the
# looper units landed in config/ only and this script failed with "No such file or
# directory" on the appliance). Rendering here means configure-pi-paths.sh and this
# script install byte-identical files from one source.
SRC="$ROOT/config"
DEST="/etc/systemd/system"

# Units that must be enabled at boot.
ENABLED=(
    # Dev mode's bind of /state/dev/MPE-Module over the app tree. Skipped by
    # ConditionPathExists unless /state/mpe/dev-mode exists (scripts/dev-mode.sh).
    mpe-dev-mode
    mpe-irq-affinity
    mpe-jackd
    surge-xt-cli
    surge-watchdog
    surge-poly-governor
    mpe-cpu-governor
    mpe-audio-profile-sync
    mpe-pressure-remap
    mpe-shutdown-splash
    midi-clock-in
    # The trunk's level stage (start-mpe-fx-host.sh): every patch's
    # normalization and the trim-mode Vol fader live in it.
    mpe-fx-host
    # The A/B update's boot-time halves (docs/IMAGE-LAYOUT.md). Both are skipped by
    # ConditionPathExists unless an update is open, so on every other boot they
    # cost nothing. mpe-update-install is in neither list: started on request only.
    mpe-update-rollback-restore
    mpe-update-health
    # The hourly update check. A timer: its entry carries the suffix, the rest are
    # services. It starts mpe-update-check.service, which has no [Install].
    mpe-update-check.timer
    # The engine units (mpe-sampler, mpe-sooperlooper) are added below, from the
    # authority's list. They are enabled CONSTANTLY: whether an engine runs is the
    # owner's switch, not systemd's enable state (patch_browser/engine_switch.py is
    # the one authority, asked by scripts/engine-gate.sh as each unit's
    # ExecCondition). With no owner choice an engine takes
    # its default from engine_switch.DEFAULTS. `mpe looper on` (or the touch UI
    # toggle) survives a reboot, and enable state is no longer a second switch
    # that can disagree with the first.
    # The always-on watchdog is appended below with the engine units: both are
    # the authority's to name (engine_switch.WATCHDOG_UNIT, UNITS).
    # mpe-looper-session is not here: udev starts it when an APC is plugged in
    # (config/99-apc-looper.rules), and it has no [Install] section. See DISABLED.
)

# shellcheck source=lib/engine-switch-check.sh
source "$ROOT/scripts/lib/engine-switch-check.sh"
# systemctl goes through mpe_sctl: an offline image build (MPE_OFFLINE_BUILD=1)
# writes the enable links and starts, stops or reloads nothing.
# shellcheck source=SCRIPTDIR/lib/offline-build.sh
source "$ROOT/scripts/lib/offline-build.sh"
mapfile -t _ENGINE_ENABLE < <(mpe_engine_enable_units "$ROOT/config")
if [ "${#_ENGINE_ENABLE[@]}" -eq 0 ]; then
    echo "ERROR: patch_browser/engine_switch.py listed no engine units to enable." >&2
    exit 1
fi
ENABLED+=("${_ENGINE_ENABLE[@]}" "$(mpe_engine_watchdog_unit)")

# Installed but deliberately NOT enabled. Present so the file exists for manual
# start or for a future profile that turns them on.
#
# Do NOT add mpe-peak-meter or mpe-live-monitor here. The meter gates on MPE_PEAK_METER inside
# start-mpe-peak-meter.sh (exit 0 when off), so it is safe to leave enabled — and
# listing it ran `systemctl disable` on every deploy, silently switching the OUT
# meter off again with MPE_PEAK_METER=1 still set and nothing in the journal.
# mpe-live-monitor gates the same way on MPE_LIVE_MONITOR and is omitted for the
# same reason.
# A unit that disables itself on each provisioning run is the ghost-unit pattern
# (Documents/DECISIONS.md 2026-08-15: a state that reads the same broken or fine).
# mpe-restart-bench is in NEITHER list on purpose. It is a manually-triggered
# recovery oneshot (#112) and has no [Install] section, so it cannot be enabled
# at boot and does not need disabling either. Adding it to DISABLED would run
# `systemctl disable` against a unit with no install target on every deploy.
DISABLED=(
    midi-clock-out
    boot-animation
    mic-to-uac2-bridge
    # mpe-bench retired 2026-08-17: it existed so a hardware test could free the APC
    # with `systemctl stop`, but the APC is now held by mpe-looper-session.service, so
    # stopping mpe-bench would have freed nothing. The agent's sudoers grant in
    # The agent provisioning script names mpe-looper-session instead.
    # Phase 3M 2026-08-18: bench + HUD merged into mpe-looper-session.service.
    mpe-apc-bench
    sl-hud-monitor
    # mpe-looper-session has no [Install] section since 2026-10-11. udev
    # starts it when an APC is plugged in (config/99-apc-looper.rules). It
    # stays in this list because `systemctl disable` removes the leftover
    # multi-user.target.wants link on appliances that enabled it before then.
    # Without that, the unit would still start at boot with no APC (one
    # clean exit 69, no restart loop, but a start for nothing).
    mpe-looper-session
    # Phase 1 snapshot publisher. Installed, not started: measured at 0.39% of a
    # core at 1 Hz (2026-08-19), which clears criterion 7 comfortably. But it is a new always-on poll on an
    # instrument whose scarcest resource is CPU, so switching it on is an operator
    # decision, not a deploy side effect. Enable with:
    #   sudo systemctl enable --now mpe-session-publisher
    mpe-session-publisher
)

# No [Install] section — cannot be enabled, only pulled in by another unit.
STATIC=(
    foot-pedal
)

MODE="install"
case "${1:-}" in
    --dry-run) MODE="dry-run" ;;
    --diff)    MODE="diff" ;;
    "")        ;;
    *) echo "Unknown option: $1" >&2; exit 2 ;;
esac

if [ "$MODE" = "install" ] && [ "$(id -u)" -ne 0 ]; then
    echo "ERROR: run as root (sudo) to install." >&2
    exit 1
fi

[ -d "$SRC" ] || { echo "ERROR: $SRC not found." >&2; exit 1; }

# Template substitutions, matching configure-pi-paths.sh:_install_service so both
# installers produce identical files. MPE_MODULE_REPO defaults to the repo this
# script is running from, which is the only answer that cannot be wrong.
# shellcheck source=lib/appliance-user.sh
source "$ROOT/scripts/lib/appliance-user.sh"
APPLIANCE_USER="$(mpe_appliance_user)" || exit 1
MODULE_REPO="${MPE_MODULE_REPO:-$ROOT}"
SCRIPTS_DIR="${MPE_SCRIPTS_DIR:-$MODULE_REPO/scripts}"

if [ ! -d "/home/$APPLIANCE_USER" ]; then
    echo "ERROR: /home/$APPLIANCE_USER does not exist — units reference it in" >&2
    echo "       ExecStart and WorkingDirectory. Set MPE_PI_USER or create the user." >&2
    exit 1
fi

render_unit() {
    sed \
        -e "s|@MPE_PI_USER@|$APPLIANCE_USER|g" \
        -e "s|@MPE_MODULE_REPO@|$MODULE_REPO|g" \
        -e "s|@MPE_SCRIPTS_DIR@|$SCRIPTS_DIR|g" \
        "$1"
}

RENDER_TMP="$(mktemp -d)"
trap 'rm -rf "$RENDER_TMP"' EXIT

changed=0
for f in "$SRC"/*.service "$SRC"/*.timer; do
    unit="$(basename "$f")"
    rendered="$RENDER_TMP/$unit"
    render_unit "$f" > "$rendered"
    # A placeholder that survives rendering would install a unit pointing at a
    # literal "@MPE_...@" path — enabled, never running, exactly the ghost-unit
    # failure this repo already paid for once (a310449).
    if grep -q '@MPE_[A-Z_]*@' "$rendered"; then
        echo "ERROR: $unit still has unsubstituted placeholders after rendering:" >&2
        grep -o '@MPE_[A-Z_]*@' "$rendered" | sort -u | sed 's/^/       /' >&2
        exit 1
    fi
    case "$MODE" in
        diff)
            if [ -f "$DEST/$unit" ]; then
                if ! diff -q "$rendered" "$DEST/$unit" >/dev/null 2>&1; then
                    echo "--- DRIFT: $unit"
                    diff -u "$DEST/$unit" "$rendered" || true
                    changed=1
                fi
            else
                echo "--- MISSING on system: $unit"
                changed=1
            fi
            ;;
        dry-run)
            if [ ! -f "$DEST/$unit" ]; then
                echo "  would install (new):     $unit"
            elif ! diff -q "$rendered" "$DEST/$unit" >/dev/null 2>&1; then
                echo "  would overwrite (drift): $unit"
            else
                echo "  unchanged:               $unit"
            fi
            ;;
        install)
            install -m 0644 -o root -g root "$rendered" "$DEST/$unit"
            echo "  installed: $unit"
            ;;
    esac
done

# NetworkManager dispatcher: asks for an update check when a network joins. A
# plain script, no placeholders, root 0755. Installed here so the dev install and
# the offline image build (seal-appliance.sh step 7 runs this script) both get it.
NM_SRC="$SRC/nm-dispatcher/90-mpe-update"
NM_DEST="/etc/NetworkManager/dispatcher.d/90-mpe-update"
case "$MODE" in
    diff)
        if [ ! -f "$NM_DEST" ]; then
            echo "--- MISSING on system: $NM_DEST"; changed=1
        elif ! diff -q "$NM_SRC" "$NM_DEST" >/dev/null 2>&1; then
            echo "--- DRIFT: $NM_DEST"; diff -u "$NM_DEST" "$NM_SRC" || true; changed=1
        fi
        ;;
    dry-run)
        if [ ! -f "$NM_DEST" ]; then echo "  would install (new):     $NM_DEST"
        elif ! diff -q "$NM_SRC" "$NM_DEST" >/dev/null 2>&1; then echo "  would overwrite (drift): $NM_DEST"
        else echo "  unchanged:               $NM_DEST"; fi
        ;;
    install)
        install -d -m 0755 -o root -g root "$(dirname "$NM_DEST")"
        install -m 0755 -o root -g root "$NM_SRC" "$NM_DEST"
        echo "  installed: $NM_DEST"
        ;;
esac

if [ "$MODE" != "install" ]; then
    [ "$MODE" = "diff" ] && [ "$changed" -eq 0 ] && echo "  no drift — installed units match the repo"
    exit 0
fi

# An enabled unit whose ExecStart does not exist is the worst of both worlds:
# `systemctl is-enabled` says enabled, nothing reports failed, and the thing
# never runs. That is how mpe-looper.service skipped every boot for five days
# unnoticed. Check before enabling, and say so loudly.
# Checks EVERY absolute path on the ExecStart line, not just the first token.
# `ExecStart=/usr/bin/python3 /path/to/script.py` would otherwise only verify the
# interpreter — which always exists — so a deleted script passed silently. That is
# the exact failure this guard exists to catch, and sl-watchdog.service is that
# shape, so the guard was blind on the unit it was written alongside.
echo "Checking ExecStart targets of units about to be enabled ..."
missing_exec=0
# mpe-looper-session is udev-started, not enabled, but it carries the engine
# gate like the rest, so a missing gate must warn for it too.
for u in "${ENABLED[@]}" mpe-looper-session; do
    # A timer has no Exec lines; the service it starts is checked on its own.
    case "$u" in *.timer) continue ;; esac
    # The RENDERED copy — the template's @MPE_MODULE_REPO@ is not a path on disk,
    # so checking the template would warn on every unit and mean nothing.
    # Every Exec* line, not just ExecStart. ExecCondition counts: a gate that is
    # missing or not executable makes systemd skip the unit with nothing failed
    # (the ghost-unit pattern), so engine-gate.sh is checked like any start path. An ExecStartPre pointing at a missing
    # script fails the unit exactly as hard as a missing ExecStart, and this guard
    # was blind to it -- which is how a `-`-less ExecStartPre could have thrashed
    # mpe-jackd forever with nothing reporting it.
    exec_lines="$(sed -n 's/^Exec\(Condition\|Start\|StartPre\|StartPost\|Stop\|StopPost\|Reload\)=//p' \
        "$RENDER_TMP/$u.service")"
    [ -n "$exec_lines" ] || continue
  while IFS= read -r exec_line; do
    [ -n "$exec_line" ] || continue
    # Strip systemd's leading modifiers (-, @, :, +, !) and note whether `-` was
    # among them. A `-` means systemd tolerates failure, so a missing path there
    # is a deliberate choice rather than a fault.
    #
    # Tolerance is decided from the LEADING MODIFIER RUN only. Asking "does the
    # text before the first slash contain a hyphen" skipped
    # `ExecStart=sudo-wrapper /path/x.sh` entirely — a false negative in the guard
    # whose whole job is catching missing paths, which is strictly worse than the
    # blindness it replaced.
    _tolerant=0
    while [ -n "$exec_line" ]; do
        case "$exec_line" in
            -*)        _tolerant=1; exec_line="${exec_line#?}" ;;
            [@:+!]*)   exec_line="${exec_line#?}" ;;
            *) break ;;
        esac
    done
    [ "$_tolerant" = 1 ] && continue
    for tok in $exec_line; do
        case "$tok" in
            /*) ;;
            *) continue ;;
        esac
        if [ ! -e "$tok" ]; then
            echo "  WARNING: $u is enabled but an Exec path is missing: $tok" >&2
            missing_exec=1
        fi
    done
  done <<EOF_EXEC_LINES
$exec_lines
EOF_EXEC_LINES
done
if [ "$missing_exec" -eq 1 ]; then
    echo "  ^ These units will start-fail or silently skip. Fix before relying on" >&2
    echo "    this appliance being restored." >&2
fi

# Phase 3M upgrade: stop retired looper client units so they release UDP
# 9953 and the APC MIDI port before enabling the merged session.
RETIRED_LOOPER_CLIENTS=(mpe-apc-bench sl-hud-monitor)
for u in "${RETIRED_LOOPER_CLIENTS[@]}"; do
    if mpe_sctl is-active --quiet "$u.service" 2>/dev/null; then
        echo "  stopping retired unit: $u (merged into mpe-looper-session)"
        mpe_sctl stop --now "$u.service" 2>/dev/null || true
    fi
done

echo "Reloading systemd ..."
mpe_sctl daemon-reload

echo "Applying recorded enable state ..."
for u in "${ENABLED[@]}"; do
    case "$u" in *.timer) unit="$u" ;; *) unit="$u.service" ;; esac
    mpe_sctl enable "$unit" >/dev/null 2>&1 && echo "  enabled:  $u"
done
for u in "${DISABLED[@]}"; do
    mpe_sctl disable "$u.service" >/dev/null 2>&1 || true
    echo "  disabled: $u (intentional)"
done
for u in "${STATIC[@]}"; do
    echo "  static:   $u (no [Install]; started on demand)"
done

echo ""
echo "Done. Units installed but NOT started — this script does not restart audio."
echo "Start the graph deliberately:"
echo "  sudo systemctl start mpe-jackd surge-xt-cli"
echo "The looper is the owner's switch, not an enable state: mpe looper on|off."
echo "Verify:  mpe jack status   (expect xruns: 0)"
