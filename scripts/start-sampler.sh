#!/usr/bin/env bash
# Start the sample player: FluidSynth as a JACK client beside Surge XT.
#
# Which MIDI devices feed it is the router's business (mpe-pressure-remap.py,
# MPE_SAMPLER_SOURCES); this script only runs the engine. Settings, all from
# /etc/mpe/mpe.env:
#   Whether it runs is not decided here: the unit's gate asks patch_browser/engine_switch.py.
#   MPE_SAMPLER_SF2  soundfont path (default: Debian's fluid-soundfont-gm).
#   MPE_SAMPLER_GAIN FluidSynth's master gain, 0-10 (default 0.2, FluidSynth's
#                    own). The one-time level that matches the sampler to Surge.
#
# The touch UI saves the SoundFont and preset a tap chose in
# ~/.patch_browser_sampler_soundfont (MPE_SAMPLER_SF2_CHOICE overrides the
# location). Line 1 is the font's path, the only line read here; line 2, the
# preset, is the router's (it sends bank select + program change). A font
# change restarts this unit; a preset change does not. A readable choice beats
# MPE_SAMPLER_SF2; an unreadable one is reported and MPE_SAMPLER_SF2 plays.
#
# "No soundfont" exits 0, not non-zero: the unit has Restart=on-failure, so a
# failure exit would loop every few seconds forever on a machine where the
# answer will not change. The line below is the report. Whether the sampler
# should run at all is not asked here: the unit's ExecCondition gate
# (engine-gate.sh) skips it when the owner has it switched off.
#
# Audio: mpe-sampler:left/right go straight to system:playback_1/2 and to the
# OUT meter's inputs. Not through the FX host, not looped. That edge is decided by
# patch_browser/audio_routing.py (sampler_edges) and applied by
# restore-direct-monitor-path.sh; nothing here connects a port.
#
# --check answers "would this start?" without reaching the binary.
set -euo pipefail

CHECK_ONLY=0
if [ "${1:-}" = "--check" ]; then
    CHECK_ONLY=1
fi

SCRIPT_DIR="$(cd "$(dirname "$(readlink -f "$0" 2>/dev/null || echo "$0")")" && pwd)"
# shellcheck source=lib/paths.sh
source "$SCRIPT_DIR/lib/paths.sh"
# shellcheck source=lib/audio-engine.sh
source "$SCRIPT_DIR/lib/audio-engine.sh"

say() { echo "mpe-sampler: $*"; }

SF2="${MPE_SAMPLER_SF2:-/usr/share/sounds/sf2/FluidR3_GM.sf2}"
GAIN="${MPE_SAMPLER_GAIN:-0.2}"
if ! [[ "$GAIN" =~ ^[0-9]+(\.[0-9]+)?$ ]] || awk -v g="$GAIN" 'BEGIN{exit !(g > 10)}'; then
    say "MPE_SAMPLER_GAIN=$GAIN is not a number from 0 to 10 — using 0.2"
    GAIN=0.2
fi
CHOICE_FILE="${MPE_SAMPLER_SF2_CHOICE:-$HOME/.patch_browser_sampler_soundfont}"
if [ -r "$CHOICE_FILE" ]; then
    CHOSEN=""
    read -r CHOSEN < "$CHOICE_FILE" || true
    if [ -n "$CHOSEN" ] && [ -f "$CHOSEN" ] && [ -r "$CHOSEN" ]; then
        SF2="$CHOSEN"
    else
        say "chosen soundfont unreadable: ${CHOSEN:-<empty>} — falling back to $SF2"
    fi
fi
if [ ! -r "$SF2" ]; then
    say "soundfont not found or unreadable: $SF2 — not starting (install fluid-soundfont-gm or set MPE_SAMPLER_SF2)"
    exit 0
fi

if ! command -v fluidsynth >/dev/null 2>&1; then
    say "ERROR: fluidsynth is not installed — not starting (apt install fluidsynth)"
    exit 0
fi

if [ "$CHECK_ONLY" -eq 1 ]; then
    say "enabled: $SF2"
    exit 0
fi

# "The font is in memory" marker. fluidsynth.c main() (FluidSynth 2.4, the order
# is the same in every 2.x) loads the command-line fonts (fluid_synth_sfload)
# BEFORE it creates the MIDI driver (new_fluid_midi_driver, the ALSA sequencer
# port) and BEFORE the audio driver (new_fluid_audio_driver, the JACK client
# and its ports). So the `mpe-sampler:` JACK ports can only exist once the font
# is loaded: the process merely existing, or its ALSA port, says nothing, and a
# stale marker from the last run is removed here so only this run can write one.
# The touch UI (engine_slots.font_ready) accepts it only for the font it asked
# for and only if it was written after the request.
READY_FILE="${MPE_SAMPLER_READY_FILE:-$(mpe_run_dir)/sampler-ready}"
rm -f "$READY_FILE"

# Write the marker whenever the ports appear, wired or not: "the font is in
# memory" is one fact and "the edges are wired" another. The wait is bounded and
# one-shot (it runs at engine start, never on a timer). The touch UI waits
# engine_slots.LOAD_TIMEOUT_S (90 s) for the marker, so this gives up first, at
# 80 s: the UI never gives up on a font this script is still waiting for (a test
# holds the two). The routing authority decides the edge; wiring only asks it
# to run, and MPE_SAMPLER_WIRE=0 skips that (tests), not the marker.
READY_WAIT_S="${MPE_SAMPLER_READY_WAIT_S:-80}"
(
    for _ in $(seq 1 $((READY_WAIT_S * 2))); do
        if mpe_jack_lsp 2>/dev/null | grep -q '^mpe-sampler:'; then
            # The ports exist, so the font is loaded (see READY_FILE above).
            printf '%s\n' "$SF2" > "$READY_FILE.tmp" && mv -f "$READY_FILE.tmp" "$READY_FILE" || true
            if [ "${MPE_SAMPLER_WIRE:-1}" != "0" ]; then
                "$SCRIPT_DIR/restore-direct-monitor-path.sh" || true
            fi
            exit 0
        fi
        sleep 0.5
    done
    say "engine did not appear on the JACK graph within ${READY_WAIT_S} s — no ready marker, not wired"
) &

# stdin is held open by a FIFO this process opens read-write, instead of
# passing -i -s. fluidsynth exits at once under -i without -s, and -s starts
# its TCP command server (a network listener, which this appliance does not
# want). Without -i it runs its interactive shell on stdin; a descriptor that
# is its own writer never reaches EOF, so the shell sits idle and the process
# stays up. No helper process is left behind when the engine dies.
STDIN_FIFO="$(mktemp -u)"
mkfifo "$STDIN_FIFO"
exec 3<>"$STDIN_FIFO"
rm -f "$STDIN_FIFO"

# Reverb and chorus are ON (the touch UI's Reverb and Chorus sliders are MIDI
# CC 91/93 sends into them, applied by the router, which sends the stored
# depth and levels again whenever the engine appears; dry only when none was
# ever set). Polyphony 16:
# the CPU is spoken for (see AGENTS.md).
# synth.midi-bank-select=mma: bank = CC0 * 128 + CC32, so bank 128 (a drum kit)
# is selectable on channel 1 and a melodic bank returns. MEASURED 2026-12-02,
# FluidSynth 2.4.8, FluidR3_GM, bank+program over CC: gs/gm cannot reach bank
# 128 at all (7-bit CC 0), xg reaches it but stays a drum kit after CC 0 = 0.
# The router's encoding is midi_router.sampler_preset_messages (a test holds
# the two together).
# synth.gain is MPE_SAMPLER_GAIN (default 0.2, fluidsynth's own): the level
# set once to match Surge, read on the OUT meter. -r follows the JACK server, which must match.
exec fluidsynth \
    -a jack -m alsa_seq \
    -r "$(mpe_jack_rate)" \
    -o synth.reverb.active=1 \
    -o synth.chorus.active=1 \
    -o synth.polyphony=16 \
    -o synth.cpu-cores=1 \
    -o synth.gain="$GAIN" \
    -o synth.lock-memory=1 \
    -o synth.midi-bank-select=mma \
    -o audio.jack.autoconnect=0 \
    -o audio.jack.id=mpe-sampler \
    -o midi.alsa_seq.id=mpe-sampler \
    "$SF2" <&3
