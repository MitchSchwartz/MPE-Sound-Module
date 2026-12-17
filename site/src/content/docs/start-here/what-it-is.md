---
title: What it is
description: A Raspberry Pi that runs Surge XT in MPE mode and two FluidSynth samplers with a touch screen, so an MPE controller becomes a standalone instrument.
type: explanation
sidebar:
  order: 1
---

The MPE Sound Module turns an MPE controller, such as a Roli Seaboard or a LinnStrument, or a plain USB MIDI keyboard, into an instrument that needs no laptop. You plug the controller into a Raspberry Pi, turn it on, and play.

![The Rack: Surge and two samplers side by side, each with Level, Mod and FX faders](../../../assets/screens/rack.png)

## What's inside

The sound engine is [Surge XT](https://surge-synthesizer.github.io/), the free, open-source synth, running headless on the Pi and always in MPE mode. Each note gets its own channel, so per-finger bends, pressure and timbre work the way MPE controllers expect.

Two samplers sit beside Surge. Each runs [FluidSynth](https://www.fluidsynth.org/), which plays SoundFonts: recorded instruments such as pianos, strings and drum kits. All three can play at once, from one keyboard or from several.

The 5″ touch screen boots straight to the Rack, where you pick patches, set levels and save the whole setup as a scene.

## Where the sounds come from

Building Surge XT gives you its stock library: 639 factory patches and 2,553 from the Surge community. You can design your own in the normal Surge XT app on your computer and send them to the device. [Edit patches in Surge XT](/your-sounds/edit-patches/) shows how.

The samplers come with FluidR3 GM, a free General MIDI SoundFont with a full set of standard instruments and drum kits. It's installed from Debian's `fluid-soundfont-gm` package. You can add your own `.sf2` and `.sf3` SoundFonts as well. [Add patches and SoundFonts](/your-sounds/add-patches-and-soundfonts/) shows how.

[Credits and licences](/under-the-hood/credits-and-licences/) lists who made each part and the terms it comes under.

Plain MIDI keyboards work too. A keyboard without MPE plays the module with no setting to change.

## Where it stands

This is a reference design for builders, not a finished product. Expect SSH, git and a compiler, or an AI assistant to walk you through them.

- The synth and the touch screen on a Pi 5 hold up for hours of playing.
- The looper runs on a Pi 5 and is still being polished.
- The encoder and OLED prototype is no longer developed. It only browses Surge patches.
- It needs a Pi 5. The Pi 4 isn't supported any more: the samplers and layering have never been tested on one.

Use it at your own risk. It is DIY hardware running a realtime audio stack, and things can go wrong.

## Next

[What you need](/start-here/what-you-need/) lists the parts.
