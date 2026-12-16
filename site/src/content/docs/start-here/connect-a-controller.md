---
title: Connect a controller
description: Plug in an MPE controller or a plain MIDI keyboard and choose which sound it plays.
type: tutorial
sidebar:
  order: 5
---

Plug your controller into one of the Pi's USB ports. It connects on its own; there's nothing to set.

## What works

- MPE controllers, such as a Roli Seaboard or a LinnStrument. They pass straight through to the synth.
- Plain MIDI keyboards. They play the module with no setting changed and no restart.

You can plug in both kinds at once. The module tells them apart and handles each one separately.

What you get depends on what the controller sends. A keyboard with no aftertouch sends no pressure, and pads without velocity play every note at full velocity.

## Choose what it plays

Each controller plays one or more slots on the Rack: Surge, Sampler A or Sampler B.

1. On the Rack, tap the controller name at the bottom of a card.
2. Tap the slot you want the controller to play.
3. Tap **Done**.

[Routing and layering](/play/routing-and-layering/) shows how to play several slots from one keyboard.

## If you hear nothing

1. Check the controller shows on a card. A card that reads **No controller** has nothing routed to it.
2. Open **⋯** › **MIDI routing** and check the controller is listed with a slot selected.
3. Check the level: tap **OUT** in the top bar and raise **Vol**.

To see what the controller sends, run `aseqdump -p <controller-port>` on the Pi over SSH. An MPE controller shows notes on channels 2 to 15, with per-note pitch bend and CC 74 as you play.
