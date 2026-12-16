---
title: Routing and layering
description: Choose which slot each controller plays, layer several slots from one keyboard, and shift a slot by octaves.
type: how-to
sidebar:
  order: 4
---

Routing decides which slot (Surge, Sampler A, Sampler B) each controller plays. Layering lets one controller play several slots at once.

![MIDI routing: each controller's slot, and Layer](../../../assets/screens/routing.png)

## Open the routing sheet

Either:

- Open **⋯** › **MIDI routing**, or
- Tap the controller name at the bottom of a Rack card or the Patch screen.

Each connected controller has a row with one button per slot. Tap **Done** when you're finished.

## Move a controller to another slot

With **Layer** off, tap the slot. The controller moves there.

A slot that can't play is greyed out: Sampler B while it's empty, and both sampler slots while the sampler is off.

## Layer several slots

1. Switch **Layer** on at the end of the controller's row.
2. Tick each slot you want it to play.

Untick every slot and the controller plays nothing until you tick one again. Switch **Layer** off with several ticked and the controller keeps the first of them, in Surge, A, B order.

## Shift a slot by octaves

Each slot has an **Oct** fader, from −3 to +3 octaves. Use it to put a bass an octave under a pad, both played from the same keys.

**Oct** is on the open Rack card and the Patch screen. Notes you're holding keep the octave they started with, so changing it mid-phrase won't leave a note stuck. Loading a different patch into the slot sets **Oct** back to 0.

## Scenes and routing

A scene saves the routing of every controller it names. If one of them isn't plugged in, it's listed greyed out under the connected ones, with its saved route.
