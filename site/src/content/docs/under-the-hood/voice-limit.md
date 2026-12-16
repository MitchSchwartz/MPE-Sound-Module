---
title: Voice limit
description: How the module keeps dense playing from overloading the Pi.
type: explanation
sidebar:
  order: 3
---

Hold enough notes on a heavy patch and the Pi runs out of time to compute them, which you'd hear as crackle. A background process watches the audio load and lowers the number of voices Surge may play, then raises it again when there's room.

You can switch it off in **⋯** › **Audio…** › **Dynamic voice limit**. How it decides is in [`docs/POLY-GOVERNOR.md`](https://github.com/MitchSchwartz/MPE-Sound-Module/blob/main/docs/POLY-GOVERNOR.md), and its settings are on [mpe.env settings](/reference/mpe-env/).
