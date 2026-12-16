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
3. Drag an effect's slider to set its level, from 0 to 100 %. You'll hear the change as you drag.
4. Tap the check button at the top right, or anywhere outside the list, to close it.

Surge's effects run in this order, one row each: Tube drive, Auto-wah, Phaser, Flanger, Chorus, Rotary, Tremolo.

An unticked effect's slider is greyed out and keeps its level for when you tick it again. Ticking or unticking one doesn't move the depth or any other level.

Surge's list also has a **Dry bass** setting. It keeps the lowest notes out of the effects, so the bass stays clean.

## Set the depth

The **FX** fader moves every ticked effect together and keeps their levels in proportion: each plays at the depth times its own level. At 0 you hear the patch dry.

With no effect ticked, the fader is greyed out and reads 0, and a knob set to drive the effects moves nothing. Tick an effect and the patch's depth comes back.

The label names the effects that are on, in the order they run (such as **Tube+Chorus**), or counts them (**3 FX**) when the names don't fit, or reads **No FX**.

## What each patch remembers

Each patch keeps which effects are on, its depth and each effect's level. They're saved about a second after your last change, and before the next patch loads.

A patch you've never set plays with no effects, depth 0 and every level at 100 %. It never inherits what the last patch used.

## On a sampler slot

A sampler slot has two effects, **Reverb** (MIDI CC 91) and **Chorus** (CC 93), each with its own level under the same **FX** fader. There's no **Dry bass**.

## Drive the effects from your mod wheel

With effects on, a **Mod knob** switch sits next to **Norm.** It decides what your controller's mod wheel or knob (CC 1) moves for this patch:

- Off: the patch's own modulation. The switch is labelled **Patch mod**.
- On: the effect depth. The switch carries the **FX** fader's label (the effect names, a count, or **No FX**).

A toast confirms each flip, as **Mod knob → …**. Flipping it only changes where the knob goes; the depth and Surge's mod wheel value stay as they were.

Each patch remembers its setting. A patch you've never switched follows the **Mod wheel** default in **⋯**.

A patch with no mod-wheel routing has no switch; the knob always moves the effects. On a sampler slot the switch is always shown.
