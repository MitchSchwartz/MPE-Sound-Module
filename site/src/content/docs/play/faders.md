---
title: Faders
description: What each fader does, what it starts at, and what a double-tap resets it to.
type: how-to
sidebar:
  order: 6
---

The faders are performance controls on top of the patch. They never change the patch file.

## Using a fader

- Put your finger anywhere on the fader's track and drag. The value follows your finger from where it was; a press alone never moves it.
- Double-tap a fader to reset it.
- A tap on the value or the name under a fader does nothing (except **FX**, which opens the effect list).

## What each one does

| Fader | What it does | Double-tap resets to |
|---|---|---|
| **Vol** | Master volume, under **OUT** in the top bar | 0 dB |
| **Level** | The slot's level, up or down from its loudness-matched level | The loaded scene's level, or the matched level |
| **Mod** | An on-screen mod wheel for the patch | 0 |
| **FX** | Depth of the patch's effects. See [Effects](/play/effects/) | 0 |
| **Oct** | Shifts the slot by whole octaves, −3 to +3. See [Routing and layering](/play/routing-and-layering/) | The loaded scene's octave, or 0 |
| **Tail** | Makes the patch's sustain, decay and release longer or shorter. 0 is the patch as it was made | 0 |
| **Touch** | How much a light press does: the pressure floor for MPE | The calibrated value |
| **Norm** | The patch's loudness-matched level. Shows only while **Norm.** is ticked | The calibrated value |

A Rack card shows **Level**, **Mod** and **FX**. Open the card, or the Patch screen, for the rest.

A sampler slot has no **Touch** fader.

## Mod on a patch without a mod wheel

If a patch has nothing routed to the mod wheel, **Mod** is greyed out and reads 0.

## Loudness matching

**Norm.** under the faders switches loudness matching on or off for one patch. [Calibrate loudness](/your-sounds/calibrate-loudness/) explains where the matched levels come from.
