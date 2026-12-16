---
title: Calibrate loudness
description: Measure every patch once so they all play at a similar level, and set how much a light touch does.
type: how-to
sidebar:
  order: 3
---

Surge patches are made at very different volumes. Calibrating measures each one once and stores a level for it, so changing patches doesn't make you reach for the volume.

The same run measures how loud each patch is under a light touch. That sets the default for the **Touch** fader.

## Run it from the screen

1. Open **⋯** › **Audio…**.
2. Tap **Calibrate missing patches** to measure only the patches that have no level yet. Tap **Force full re-calibration** to measure everything again.
3. Read the confirmation and tap **Start**.

A progress screen takes over while it runs, showing each patch name and how far it has got. Don't play while it measures.

Each patch takes about 20 to 25 seconds, so a shortlist of 16 patches takes about 6 minutes. The whole library of 3,192 patches takes most of a day.

**Cancel** stops the run and keeps every level it has already saved. When it finishes, the module restarts and returns to the Rack.

## Switch loudness matching on or off

- For one patch: tick or untick **Norm.** under its faders.
- For every patch at once: the **Patch normalization** switch in **⋯** › **Audio…**.

Switching it off keeps the measurements, so turning it back on needs no new run.

## Trim one patch

The **Norm** fader shows while **Norm.** is ticked. Drag it to nudge that patch's level; double-tap to go back to the measured level.

## Run it over SSH

On the Pi, `./scripts/calibrate-with-loader.sh` runs the same thing with the progress screen. Add `--force` to measure everything again, or `--favorites-only` to measure only Quick Select.

All the options, and how the measurement works, are in [`docs/PATCH_NORMALIZATION.md`](https://github.com/MitchSchwartz/MPE-Sound-Module/blob/main/docs/PATCH_NORMALIZATION.md).
