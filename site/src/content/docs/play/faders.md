---
title: Faders
description: What each fader does, what it starts at, and what a double-tap resets it to.
type: how-to
sidebar:
  order: 6
---

The faders are performance controls on top of the patch. They never change the patch file.

![Surge's Patch screen: the browser on the left, and Level, Mod, the effect fader (here Tube), Oct, Tail, Touch and Norm on the right](../../../assets/screens/patch.png)

## Using a fader

- Put your finger anywhere on the fader's track and drag. The value follows your finger from where it was; a press alone never moves it, and nothing changes until your finger has moved a few pixels.
- Drag past the end of the track and back, and the value turns round at once.
- Double-tap a fader to reset it.
- A tap on the value or the name under a fader does nothing (except **FX**, which opens the effect list).

When you lift your finger, the last moment of drift as it rolls off the glass is undone, so the value you let go at is the one that's kept. A real move in that moment still counts.

The same grab rule applies to every slider: brightness, the colour picker and the effect levels.

## What each one does

| Fader | What it does | Range | Starts at | Double-tap resets to |
|---|---|---|---|---|
| **Vol** | Master volume, under **OUT** in the top bar | −∞ to 0 dB | Where you left it | 0 dB |
| **Level** | The slot's level, up or down from its loudness-matched level | ±30 dB | 0 (the matched level) | The loaded scene's level, or the matched level |
| **Mod** | An on-screen mod wheel for the patch | 0 to 127 | 0 | 0 |
| **FX** | Depth of the patch's effects. See [Effects](/play/effects/) | 0 to full | The patch's saved depth | 0 |
| **Oct** | Shifts the slot by whole octaves. See [Routing and layering](/play/routing-and-layering/) | −3 to +3 | 0 | The loaded scene's octave, or 0 |
| **Tail** | Makes the patch's sustain, decay and release longer or shorter | −50 to +50 | 0, the patch as it was made | 0 |
| **Touch** | How much a light press does: the pressure floor for MPE | −50 to +50 | The floor [calibration](/your-sounds/calibrate-loudness/) set for this patch | That floor |
| **Norm** | Trims the patch's loudness-matched level. Shows only while **Norm.** is ticked | −30 to +30 dB | 0, the level [calibration](/your-sounds/calibrate-loudness/) matched this patch to | 0 |

**Touch** and **Norm** both start from the same [calibration](/your-sounds/calibrate-loudness/) run, which plays each patch and stores two numbers. One is the level that brings the patch in line with the others: **Norm** trims up or down from it. The other is how much lift the patch needs under a light press: **Touch** starts there.

A Rack card shows **Level**, **Mod** and **FX**. Open the card, or the Patch screen, for the rest. They're always in this order: Level, Mod, FX, Oct, then Tail, Touch and Norm.

**Vol** reads in dB below full, with 0 at the top and −∞ (silence) at the bottom. Each step of travel is the same number of dB.

**Tail** scales the patch's amp envelope from a quarter as long to four times as long; 0 in the middle is the patch unchanged.

**Touch** starts where calibration put it, and your drag adds to or takes from that. Below 0 gives less lift than calibration chose. Double-tap clears your change. See [Calibrate loudness](/your-sounds/calibrate-loudness/).

**Oct** steps in whole octaves, with a mark at each step, and the handle always rests on one.

**Mod** is a performance control, not saved with the patch. It keeps its value when you change patches and is sent again to each new one.

**Tail**, **Touch**, **Norm** and the effects are remembered for each patch; **Vol** is one setting for the whole module. [Files the module keeps](/reference/state-files/) lists where each is saved.

## On a sampler slot

A sampler slot's faders are **Level**, **Mod**, **FX**, **Oct**, **Tail** and **Norm**; there's no **Touch**.

![Sampler A's Patch screen: Yamaha Grand Piano loaded, the presets grouped by instrument on the left, and Level, Mod, FX, Oct, Tail and Norm on the right](../../../assets/screens/faders-sampler.png)


- **Mod** sends the mod wheel to the SoundFont, which is vibrato in most General MIDI fonts.
- **Tail** lengthens or shortens the font's decay and release.
- **Norm** is the slot's level. When the audio stick's own volume can be set, **Vol** moves that; when it can't, the sampler follows **Vol** too.

Both sampler slots share Quick Select and the settings for each preset (Norm, Tail, effects), but each keeps its own place in the list, its own preset and its own effect depth. They're saved apart from Surge's.

## Mod on a patch without a mod wheel

If a patch has nothing routed to the mod wheel, **Mod** is greyed out, reads 0 and ignores touches. Nothing is sent to Surge. Your value comes back on the next patch that uses the wheel.

## Mod and your controller's knob

With effects on, the **Mod** handle follows your controller's mod wheel or knob too, while the knob is set to drive the patch. Fader and knob move the same value, and the last one moved wins.

After a patch load, a switch flip or a move on screen, the knob doesn't jump the value to where the knob sits. Its first move changes the value in the direction you turn, by the share of the knob's remaining travel you covered, and the two meet at either end. The fader always shows the value in force, not where the knob is.

## Loudness matching

**Norm.** under the faders switches loudness matching on or off for one patch. [Calibrate loudness](/your-sounds/calibrate-loudness/) explains where the matched levels come from.

## Touches in general

- A button acts only if your press started on it. A swipe that starts in a list and ends over a button presses nothing, and neither does a press that moves more than about 28 pixels.
- In the settings panel, rows act when you lift your finger, so you can scroll without setting anything off.
