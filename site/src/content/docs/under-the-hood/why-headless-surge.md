---
title: Why headless Surge
description: Why Surge XT runs without its own editor, where the samplers fit, and how this compares with Zynthian.
type: explanation
sidebar:
  order: 2
---

On your computer, Surge XT is a plugin and an app with a large editor window. On the Pi it runs as `surge-xt-cli`, the command-line build, with no window and no desktop behind it. Nothing is spent drawing screens, so more of the Pi goes to sound. The reference Pi 5 plays at a 96-sample buffer, two periods, about 4 ms ([measurements](/reference/measurements/)).

## The touch screen takes the editor's place

Surge's editor is made for a mouse and a big monitor. The module's touch screen is its own program, sized for a 5″ panel and for playing: pick a patch, set levels, add effects, save a scene. It loads patches and moves controls in Surge over OSC.

For deep sound design, you still use the full Surge XT app on your computer and send the patches over. [Edit patches in Surge XT](/your-sounds/edit-patches/) shows how.

## The samplers run beside it

Surge isn't the only engine. Two [FluidSynth](https://www.fluidsynth.org/) samplers run next to it, each playing a SoundFont such as a piano, strings or a drum kit. They're headless too, and the touch screen drives them the same way it drives Surge. All three can play at once and share one audio server, so you can layer an MPE lead over a sampled piano. [What it is](/start-here/what-it-is/) has more on where the sounds come from.

## MPE is always on

Surge leaves MPE off unless something turns it on. On the module it's always on, so a Seaboard or Lightpad plays with per-finger bends, pressure and timbre straight away, and a patch change doesn't switch it off.

## Why not Zynthian

[Zynthian](https://zynthian.org/) is a multi-engine workstation for the Pi, and a good one. For a long time, keeping MPE on in Surge XT there meant opening Surge's own window over VNC after every start. In August 2026 Zynthian [announced MPE support](https://discourse.zynthian.org/t/mpe-now-supported-on-zynthian-with-surge-xt-and-potentially-others/13568) in its own interface, starting with Surge XT in its testing release. If you'd rather have a general-purpose workstation, it's worth a look.

This project is narrower on purpose. It's one instrument built around an MPE controller and a small touch screen: Surge for expressive sounds, samplers for recorded ones, tuned for low latency on a Pi 5.
