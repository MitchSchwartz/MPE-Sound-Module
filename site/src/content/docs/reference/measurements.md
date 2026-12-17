---
title: Latency and measurements
description: How fast and how stable the module is, measured on the reference units.
type: reference
sidebar:
  order: 5
---

These numbers come from the reference Pi 5 (and, for comparison, the reference Pi 4) at 48 kHz. Each one is dated and names what was measured. Your module will land near them if it matches the [parts list](/start-here/what-you-need/), but a different DAC, buffer or patch set moves them.

## Buffer and latency

| What | Result | Measured |
|---|---|---|
| Pi 5 buffer at bring-up | 128 samples × 2 periods, 48 kHz: 5.3 ms of buffering. Played as a daily instrument from that day | 2026-08-23 |
| Pi 5 buffer for later measurements | 96 samples × 2 periods: 4.0 ms of buffering | 2026-09-02 and 2026-10-12 |
| Key to sound, inside the module | Surge turns an incoming MIDI note into audio in 3.3 ms (median of 30 notes, 2.9 to 4.8 ms) at 96 × 2 | 2026-09-02 |
| USB DAC output | About 1.3 ms (± 0.4 ms) for the FiiO KA1, measured with a loopback cable | 2026-09-02 |
| Pi 4 | Could not be made reliable at 512 × 2 (21.3 ms). The limit was the work Surge does in each audio callback. I/O, the audio driver, scheduling and compiler settings were each tested and ruled out | 2026-08-23 |

Adding the 2026-09-02 pieces gives about 8.6 ms from a MIDI note arriving to sound leaving the KA1, at 96 × 2. Your controller's own USB delay comes on top.

## How much you can play at once

Measured on the Pi 5 at 96 × 2 on 2026-10-12, with the effects host running and the looper on the audio graph. A voice count is clean when the audio held without dropouts for 20 seconds.

| What | Result |
|---|---|
| Heavy patch (Crystals) | 10 voices clean with all five effects on, 11 with effects bypassed. Each voice costs about 3.7 points of audio load |
| Medium patch (Cloud Horn) | 18 voices, with an occasional dropout at 18. Each voice costs about 2.1 points |
| All five effects on | Under one voice's worth of load (+0.35 points) |
| Voice cap | The poly governor caps voices at 18 when it starts and on every patch load, the most any patch held in this test. It lowers the cap further as load rises |
| Looper | 15 loops. SooperLooper 1.7.9 on the Pi 5 reports more, but only loops 0 to 14 work (2026-08-27) |

The governor's settings and how it reacts are on [GitHub](https://github.com/MitchSchwartz/MPE-Sound-Module/blob/main/docs/POLY-GOVERNOR.md).
