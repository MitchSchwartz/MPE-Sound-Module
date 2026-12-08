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
# change is made in the running engine through the command channel below (this
# unit restarts only as the fallback); a preset change does neither. A readable choice beats
# MPE_SAMPLER_SF2; an unreadable one is reported and MPE_SAMPLER_SF2 plays.
#
# Sampler B (a second slot on the same engine) has its own choice file,
# ~/.patch_browser_sampler_b_soundfont (MPE_SAMPLER_B_SF2_CHOICE overrides it).
# patch_browser/sampler_fonts.py plans the fonts: A's stays the positional
# argument; a different B font is loaded from a generated -f file at bank offset
# 4096; the same font in both is loaded once.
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
# Sampler A emptied from the Rack: its choice file says `@empty` (engine_slots.
# A_EMPTY). Not an unreadable font: the engine starts without a font for A.
# patch_browser/sampler_fonts.py then makes B's font (if any) the positional one.
A_EMPTY=0
if [ -r "$CHOICE_FILE" ]; then
    CHOSEN=""
    read -r CHOSEN < "$CHOICE_FILE" || true
    if [ "$CHOSEN" = "@empty" ]; then
        A_EMPTY=1
    elif [ -n "$CHOSEN" ] && [ -f "$CHOSEN" ] && [ -r "$CHOSEN" ]; then
        SF2="$CHOSEN"
    else
        say "chosen soundfont unreadable: ${CHOSEN:-<empty>} — falling back to $SF2"
    fi
fi
if [ "$A_EMPTY" -eq 0 ] && [ ! -r "$SF2" ]; then
    say "soundfont not found or unreadable: $SF2 — not starting (install fluid-soundfont-gm or set MPE_SAMPLER_SF2)"
    exit 0
fi

if ! command -v fluidsynth >/dev/null 2>&1; then
    say "ERROR: fluidsynth is not installed — not starting (apt install fluidsynth)"
    exit 0
fi

if [ "$CHECK_ONLY" -eq 1 ]; then
    if [ "$A_EMPTY" -eq 1 ]; then
        say "enabled: Sampler A is empty"
    else
        say "enabled: $SF2"
    fi
    exit 0
fi

# "The fonts are in memory" marker. fluidsynth.c main() (FluidSynth 2.4, the order
# is the same in every 2.x) loads the positional fonts (fluid_synth_sfload)
# BEFORE it creates the MIDI driver (new_fluid_midi_driver, the ALSA sequencer
# port) and BEFORE the audio driver (new_fluid_audio_driver, the JACK client
# and its ports), so A's font is in memory once the `mpe-sampler:` JACK ports
# exist. A font from a -f config file is NOT: MEASURED 2026-12-05, the port was up
# at 0.06 s and the offset font logged loaded at 0.18 s. So the marker waits for the
# ports AND for each -f font's `loaded SoundFont has ID` line, found in the
# engine's output (ENGINE_LOG). The marker lists each font, `path<TAB>offset` (the bare path at offset 0, which
# an older UI reads whole), which is what the router and the touch UI read the bank offsets from. A stale
# marker from the last run is removed here so only this run can write one. The UI
# (engine_slots.font_ready) accepts it only for a font it lists and only if it was
# written after the request.
READY_FILE="${MPE_SAMPLER_READY_FILE:-$(mpe_run_dir)/sampler-ready}"
rm -f "$READY_FILE"

# The font plan: the -f config for a Sampler B font that differs from A's, and the
# marker's content. A plan that cannot be made (no Python, an error) is A alone.
RUN_DIR="$(mpe_run_dir)"
FONT_CFG="$RUN_DIR/sampler-fonts.cfg"
FONT_MARKER="$RUN_DIR/sampler-fonts.marker"
ENGINE_LOG="$RUN_DIR/sampler-engine.log"
rm -f "$FONT_CFG" "$FONT_MARKER" "$ENGINE_LOG"
# The gain this engine runs at: the touch UI reads it (not the env file, which can
# change without a restart) to turn a preset's measured loudness into CC 7
# (patch_browser/sampler_calibration.py). The validated value, written whole.
printf '%s\n' "$GAIN" > "$RUN_DIR/sampler-gain.tmp" && mv -f "$RUN_DIR/sampler-gain.tmp" "$RUN_DIR/sampler-gain" \
    || say "could not record the engine gain - the UI assumes 0.2"
PLAN_ARGS=()
[ "$A_EMPTY" -eq 1 ] && PLAN_ARGS=(--a-empty)
PYTHONPATH="$SCRIPT_DIR/.." python3 -m patch_browser.sampler_fonts "$SF2" "$RUN_DIR" "${PLAN_ARGS[@]}" \
    || say "font plan failed - Sampler B is not loaded"
[ -s "$FONT_MARKER" ] || printf '%s\n' "$SF2" > "$FONT_MARKER"
if [ "$A_EMPTY" -eq 1 ]; then
    # The plan's first marker line is the positional font: B's, or the default
    # when both slots are empty. Tab-split, as the marker is `path<TAB>offset`.
    SF2="$(head -n 1 "$FONT_MARKER" | cut -f1)"
    if [ ! -r "$SF2" ]; then
        say "soundfont not found or unreadable: $SF2 - not starting (install fluid-soundfont-gm or set MPE_SAMPLER_SF2)"
        exit 0
    fi
fi
FONT_ARGS=()
EXPECT_LOADS=0
if [ -s "$FONT_CFG" ]; then
    FONT_ARGS=(-f "$FONT_CFG")
    EXPECT_LOADS="$(grep -c '^load ' "$FONT_CFG" || true)"
fi

# Write the marker whenever the ports appear and every -f font has loaded, wired
# or not: "the fonts are in memory" is one fact and "the edges are wired" another.
# The wait is bounded and one-shot (it runs at engine start, never on a timer). The
# touch UI waits engine_slots.LOAD_TIMEOUT_S (90 s) for the marker, so this gives
# up first, at 80 s: the UI never gives up on a font this script is still waiting
# for (a test holds the two). If the ports are up but an extra font never logged
# its load, the marker lists A's font alone (A's is loaded) and says so. The
# routing authority decides the edge; wiring only asks it to run, and
# MPE_SAMPLER_WIRE=0 skips that (tests), not the marker.
READY_WAIT_S="${MPE_SAMPLER_READY_WAIT_S:-80}"
(
    ports_up=0
    for _ in $(seq 1 $((READY_WAIT_S * 2))); do
        if mpe_jack_lsp 2>/dev/null | grep -q '^mpe-sampler:'; then
            ports_up=1
            loads="$(grep -c 'loaded SoundFont has ID' "$ENGINE_LOG" 2>/dev/null || true)"
            if [ "${loads:-0}" -ge "$EXPECT_LOADS" ]; then
                cat "$FONT_MARKER" > "$READY_FILE.tmp" && mv -f "$READY_FILE.tmp" "$READY_FILE" || true
                if [ "${MPE_SAMPLER_WIRE:-1}" != "0" ]; then
                    "$SCRIPT_DIR/restore-direct-monitor-path.sh" || true
                fi
                exit 0
            fi
        fi
        sleep 0.5
    done
    if [ "$ports_up" -eq 1 ]; then
        say "a font did not load within ${READY_WAIT_S} s - the ready marker lists the first font only"
        head -n 1 "$FONT_MARKER" > "$READY_FILE.tmp" && mv -f "$READY_FILE.tmp" "$READY_FILE" || true
        if [ "${MPE_SAMPLER_WIRE:-1}" != "0" ]; then
            "$SCRIPT_DIR/restore-direct-monitor-path.sh" || true
        fi
    else
        say "engine did not appear on the JACK graph within ${READY_WAIT_S} s — no ready marker, not wired"
    fi
) &

# stdin is held open by a FIFO this process opens read-write, instead of
# passing -i -s. fluidsynth exits at once under -i without -s, and -s starts
# its TCP command server (a network listener, which this appliance does not
# want). Without -i it runs its interactive shell on stdin; a descriptor that
# is its own writer never reaches EOF, so the shell sits idle and the process
# stays up. No helper process is left behind when the engine dies.
# The FIFO has a fixed name in the run directory, owner-only, and stays there
# while the engine runs: it is the command channel. The touch UI writes the
# shell's `unload` and `load` to it, to change one slot's font without
# restarting the engine (engine_slots.swap_fonts). It is removed and made again
# at each start, so a stale one from an earlier engine is never written to; its
# permissions keep every other user out, and there is still no network shell.
CMD_FIFO="${MPE_SAMPLER_CMD_FIFO:-$RUN_DIR/sampler-cmd}"
rm -f "$CMD_FIFO" "$CMD_FIFO.gen"
(umask 077 && mkfifo -m 600 "$CMD_FIFO")
exec 3<>"$CMD_FIFO"
# Which engine the channel belongs to: this shell's pid (exec keeps it for
# fluidsynth) and the start time. The router tells a font swap from a restart by
# it. Not the FIFO's inode, which a filesystem may hand straight back after rm,
# nor its change time, which every command written to it moves.
printf '%s %s\n' "$$" "$(date +%s%N)" > "$CMD_FIFO.gen"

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
# The engine's output goes to the unit's log as before and, through tee, to
# ENGINE_LOG, where the watcher above finds the load lines. (A process
# substitution, not a pipe: exec keeps this shell's pid and its fd 3.)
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
    "${FONT_ARGS[@]}" \
    "$SF2" <&3 > >(tee "$ENGINE_LOG") 2>&1
