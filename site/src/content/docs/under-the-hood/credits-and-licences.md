---
title: Credits and licences
description: Who made the parts this module is built on, and the licences they come under.
type: explanation
sidebar:
  order: 5
---

The sound engine is [Surge XT](https://surge-synthesizer.github.io/), made by the Surge Synth Team and licensed under GPL-3.0. Its 639 factory patches are the team's work, and its 2,553 third-party patches come from the Surge community. None of the engine or the patches is this project's work.

The two samplers run [FluidSynth](https://www.fluidsynth.org/), licensed under LGPL-2.1 or later, as a separate program. Their default sounds are the FluidR3 GM SoundFont by Frank Wen, from Debian's `fluid-soundfont-gm` package, under the MIT licence.

This project runs Surge as a separate program and talks to it over OSC, MIDI and JACK, and FluidSynth over its command shell. Every component, its licence and where to get its source are listed in [`THIRD-PARTY-NOTICES.md`](https://github.com/MitchSchwartz/MPE-Sound-Module/blob/main/THIRD-PARTY-NOTICES.md). This repo's own licence is [`LICENSE`](https://github.com/MitchSchwartz/MPE-Sound-Module/blob/main/LICENSE).
