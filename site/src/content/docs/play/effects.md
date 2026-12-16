---
title: Effects
description: Switch effects on for a patch, set each one's level, and control them all with the FX fader.
type: how-to
sidebar:
  order: 5
---

Each patch keeps its own effects. One **FX** fader sets how much of them you hear.

![Effects: each effect on or off with its own level](../../../assets/screens/effects.png)

Surge's effects are opt-in. They need `MPE_FX_HOST` switched on in `/etc/mpe/mpe.env` (see [mpe.env settings](/reference/mpe-env/)).

## Choose the effects

1. Tap the **FX** label under the fader (the small caret marks it as a button). It works on a Rack card and on the Patch screen.
2. Tick each effect you want. Untick one to switch it off.
3. Drag an effect's slider to set its level. You'll hear the change as you drag.
4. Tap the check button at the top right, or anywhere outside the list, to close it.

Surge's effects run in this order: Tube drive, Auto-wah, Phaser, Flanger, Chorus, Rotary, Tremolo.

Surge's list also has a **Dry bass** setting. It keeps the lowest notes out of the effects, so the bass stays clean.

## Set the depth

The **FX** fader moves every ticked effect together and keeps their levels in proportion. At 0 you hear the patch dry.

With no effect ticked, the fader is greyed out and reads 0. Tick an effect and its depth comes back.

The label names the effects that are on (such as **Tube+Chorus**), or counts them (**3 FX**), or reads **No FX**.

## On a sampler slot

A sampler slot has two effects, **Reverb** and **Chorus**, each with its own level under the same **FX** fader.

## Drive the effects from your mod wheel

With effects on, a **Mod knob** switch sits next to **Norm.** It decides what your controller's mod wheel or knob moves for this patch: the patch's own modulation, or the effect depth. Each patch remembers its setting.

A patch with no mod-wheel routing has no switch; the knob always moves the effects.
