---
title: MIDI clock
description: Sync the module with a looper pedal such as the Boss RC-5, and line your notes up with its beat.
type: how-to
sidebar:
  order: 9
---

The module can follow a looper pedal's tempo over USB. The reference pedal is a Boss RC-5.

## Connect the pedal

1. Plug the RC-5 into the Pi with a USB Type-B cable (the kind a printer uses). No MIDI interface is needed.
2. On the RC-5, set **MENU** › **SYNC** to **MIDI** or **AUTO**, so it sends clock while it plays.

With the controller, the audio stick and a foot pedal already on the Pi, use a powered USB hub.

## Install the clock service

Run this once on the Pi:

```bash
cd ~/MPE-Module
./scripts/install-midi-clock-service.sh
```

The example settings have the Pi listening for clock from a port named `RC-5`. See `MPE_MIDI_CLOCK_IN_ENABLED` and `MPE_MIDI_CLOCK_IN_PORT` in [mpe.env settings](/reference/mpe-env/).

## Check it's working

Start a loop on the RC-5. With the looper switched on, the tempo shows in the Looper tab in the top bar while the clock runs.

## Line notes up with the beat

Open **⋯** › **Looper** › **Sync & timing**:

- Quantize to a beat, 8th, 16th or 32nd note, or leave it off.
- Switch triplets on for a triplet grid.
- Keep the automatic buffer offset on, so notes land in time with the pedal.

Quantize only works while the pedal is sending clock. Without clock, notes play straight through.

## Send clock from the Pi instead

If you want a fixed tempo before you record, the Pi can send clock to the pedal. This is set in `mpe.env` only (`MPE_MIDI_CLOCK_OUT_ENABLED` and `MPE_MIDI_CLOCK_BPM`). The full notes are in [`docs/MIDI-CLOCK.md`](https://github.com/MitchSchwartz/MPE-Sound-Module/blob/main/docs/MIDI-CLOCK.md).
