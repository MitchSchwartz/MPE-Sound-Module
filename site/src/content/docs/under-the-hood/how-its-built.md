---
title: How it's built
description: The parts of the system and how sound gets from your fingers to the speakers.
type: explanation
sidebar:
  order: 1
---

A controller's notes go through a MIDI router, which sorts MPE from plain MIDI and sends each to the slots it plays. Surge XT runs as a headless command-line program, two FluidSynth samplers run beside it, and every audio program on the Pi shares one JACK audio server that drives the USB audio stick.

The touch screen is a separate Python program. It talks to Surge over OSC and to the samplers through FluidSynth's command shell. The services, what starts them and the order they start in are mapped in [`docs/CODE-MAP.md`](https://github.com/MitchSchwartz/MPE-Sound-Module/blob/main/docs/CODE-MAP.md).
