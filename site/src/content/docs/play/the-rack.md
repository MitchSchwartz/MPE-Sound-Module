---
title: The Rack
description: The home screen. Each slot in use has a card with its patch, its faders and the controller that plays it.
type: how-to
sidebar:
  order: 1
---

The Rack is where the module starts. Every slot in use (Surge, Sampler A, Sampler B) has a card, side by side.

![The Rack: Surge and two samplers, each with Level, Mod and FX](../../../assets/screens/rack.png)

Each card's **Patch ›** opens that slot's [Patch screen](/play/patches/), and **‹ Rack** brings you back. There's no separate playing mode. Settings, the routing sheet and every other popup close back to the screen that opened them.

## The top bar

From left to right:

- **Scenes** opens your saved scenes. It reads **Scenes ▾** until a scene is loaded, then the scene's name. A dot after the name means something the scene keeps has changed since it loaded. See [Scenes](/play/scenes/).
- The Looper tab shows only while the looper is switched on. On the Rack, a tap opens the active slot's Patch screen with the looper songs pane open; closing the pane brings you back. See [Looper](/play/looper/).
- The audio badge shows where the sound is going (**Analog** or **USB**). Tap it to open the audio settings.
- **OUT** holds the master **Vol** and the level meter. Tap it for the **Vol** fader; tap anywhere else to close it. The cards have no Vol of their own.
- **CPU** shows how hard the engine is working.
- **⋯** opens the [settings](/reference/system-settings/).

## On each card

- The top line names the slot, with the font or folder under it, and the patch name below that.
- **Level**, **Mod** and **FX** are the faders you'll reach for most. See [Faders](/play/faders/).
- Tap the **FX** label to choose that slot's effects. The Rack stays up, and the change affects that slot alone.
- Tap the controller name at the bottom to change which controller plays this slot. It reads **No controller** when none does.
- Tap **Patch ›** to browse patches for this slot.

The heading itself takes no tap.

## Show every fader for one slot

Tap **⤢** on a card. It opens with every fader the slot has (plus **★**, **Norm.**, the **Mod knob** switch and the **FX** label), and the other slots shrink to strips beside it. Tap a strip to open that slot instead, or **⤡** to go back to the cards.

With only one slot in use, its card is open all the time, with the routing chip at its bottom left. It has no **⤡**; when a second slot joins, the Rack goes back to cards.

## Add a sampler slot

While fewer than three slots are in use, a **+** column shows at the right. Tap it to start the sampler if it's off, or to pick a font for Sampler B. B joins the Rack once you tap a preset.

## Empty a sampler slot

1. Tap **×** on the Sampler card.
2. The popup, **Empty Sampler A?**, says what you'll free: **Frees ~N MB**, or **Font stays loaded (used by B)** when the other slot plays the same font. Tap **Empty**, or **Cancel** to keep it.

The other slot keeps playing. Surge can't be emptied. To switch the sampler off entirely, use the **Sampler** switch in **⋯**.

An emptied slot stays empty after a restart. With both slots empty, the sampler still starts on its default font, which no slot plays.

## The release 1 layout

Setting `MPE_RACK_HOME=0` in `/etc/mpe/mpe.env` turns the Rack off. The Patch screen is then home, the Looper icon sits in the navigator header, and a long press on Sampler B's tab offers **Empty this slot**.
