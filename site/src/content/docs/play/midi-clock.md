---
title: MIDI clock
description: Sync the module with a looper pedal such as the Boss RC-5, and line your notes up with its beat.
type: how-to
sidebar:
  order: 9
---

The module can follow a looper pedal's tempo over USB. The reference pedal is a [Boss RC-5](https://www.boss.info/global/products/rc-5/); its manuals are on [Boss's support page](https://www.boss.info/global/products/rc-5/support/).

By default the pedal leads: it sends clock and the module follows. Playing solo with a looper, you'll usually play in free time or let the first loop or the pedal's tap tempo set the grid, so the synth follows the looper, not the other way round.

## Connect the pedal

1. Plug the RC-5 into the Pi with a USB Type-B cable (the kind a printer uses). No MIDI interface is needed.
2. On the RC-5, set **MENU** › **SYNC** to **MIDI** or **AUTO**, so it sends clock while it plays or records.

With the controller, the audio stick and a foot pedal already on the Pi, use a powered USB hub.

## Install the clock service

Run this once on the Pi:

```bash
cd ~/MPE-Module
./scripts/install-midi-clock-service.sh
```

Listening is on by default and starts at boot. The settings, in `/etc/mpe/mpe.env`:

```bash
# The pedal leads (recommended)
MPE_MIDI_CLOCK_IN_ENABLED=1
MPE_MIDI_CLOCK_IN_PORT=RC-5

# The Pi leads (optional; switch listening off, or run both only if you know the routing)
# MPE_MIDI_CLOCK_OUT_ENABLED=1
# MPE_MIDI_CLOCK_BPM=120
```

[mpe.env settings](/reference/mpe-env/) lists them all.

| Service | Script | Does |
|---|---|---|
| `midi-clock-in` | `midi-clock-in.py` | Listens to the pedal's clock (the default) |
| `midi-clock-out` | `midi-clock-out.py` | Sends clock from the Pi (optional) |

The tempo and transport are written to `/run/mpe/midi-clock.json` (`MPE_MIDI_CLOCK_STATE_FILE` moves it), and the screen reads them from there.

## Check it's working

Start a loop on the RC-5. With the looper switched on, the tempo shows in the Looper tab in the top bar while the clock runs: the BPM, with a dot while the pedal is playing. **⋯** › **Show tempo bar** hides or shows it.

To check from the command line:

```bash
./scripts/midi-clock-in.py --list-ports
./scripts/midi-clock-in.py          # play the RC-5, watch the BPM; Ctrl+C to stop
cat /run/mpe/midi-clock.json
```

## Line notes up with the beat

The module can move your notes onto the pedal's grid, and play them slightly early so Surge sounds in time with the pedal.

Open **⋯** › **Looper** › **Sync & timing**:

- Quantize to a beat, 8th, 16th or 32nd note, or leave it off.
- Switch triplets on for a triplet grid (three notes in the space of two).
- Keep the automatic buffer offset on, so notes land in time with the pedal.

Changes are saved in `/etc/mpe/mpe.env` and restart `mpe-pressure-remap.service`.

Quantize only works while `midi-clock-in` is running and the pedal is sending clock. Without clock, notes play straight through, still with the offset.

The same settings in `mpe.env`:

| Setting | Default | Does |
|---|---|---|
| `MPE_MIDI_QUANTIZE` | `off` | `beat` (a quarter note), `8th`, `16th`, `32nd` or `off` |
| `MPE_MIDI_QUANTIZE_TRIPLET` | `0` | `1` for a triplet grid |
| `MPE_MIDI_OUTPUT_OFFSET_AUTO` | `1` | Works the offset out from the audio buffer and sample rate |
| `MPE_MIDI_OUTPUT_OFFSET_MS` | worked out | Your own offset in ms; negative plays notes earlier |
| `MPE_MIDI_CLOCK_THROUGH` | `1` | Advanced: passes clock from your controller (not the pedal) on to Surge |

## Send clock from the Pi instead

If you want a fixed tempo before you start recording on the pedal, the Pi can send clock to it. This is set in `mpe.env` only, with `MPE_MIDI_CLOCK_OUT_ENABLED` and `MPE_MIDI_CLOCK_BPM` (as above); there's no screen setting for it yet ([#42](https://github.com/MitchSchwartz/MPE-Sound-Module/issues/42)).

MIDI thru is tracked in [#40](https://github.com/MitchSchwartz/MPE-Sound-Module/issues/40).
