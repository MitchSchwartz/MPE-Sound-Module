---
title: What you need
description: The parts for the touch build, the recommended way to build the module.
type: reference
sidebar:
  order: 2
---

These are the parts the software is tested against. Other screens and boards may work, but nobody has checked them.

## Touch build

| Part | What to get | Notes |
|---|---|---|
| Computer | Raspberry Pi 5, 4 GB | The board the project is built and tested on |
| Screen | Freenove 5″ IPS DSI touch panel, 800×480 (FNK0078A) | Connects by ribbon cable, not HDMI. Comes with cables and a stand |
| Audio out | Creative Sound Blaster Play! 3 (SB1730) | A USB stick, not a DAC HAT |
| Storage | microSD card, 32 GB or more, UHS-I | |
| Power | Official Raspberry Pi 27 W (5 V, 5 A) supply | An undersized supply causes audio glitches |
| Cable | USB cable for your controller | |
| Case (optional) | SmartiPi Touch case | The Freenove stand also works |

You'll also need an MPE controller, or any USB MIDI keyboard, and headphones or speakers.

## For playing into a computer

If you want the module's audio on a computer over USB, you'll also need a USB-C data cable from the computer to the Pi. In that setup, power the Pi through its GPIO 5 V pins or a barrel supply, so the USB-C port is free for the computer. [USB audio and session record](/play/usb-audio/) has the details.

## Memory

| RAM | Synth and touch screen | With the looper |
|---|---|---|
| 4 GB | Yes, the reference | Tight, but measured |
| 2 GB | Probably not; untested | No |

## Not supported

- 7″ panels: the screen layout is drawn for 800×480.
- HDMI touch monitors: not tested with this software.

## Older build: encoder and OLED

A 1.3″ OLED and one rotary encoder replace the touch screen in the original build. It still works but isn't polished. [Encoder and OLED build](/build/encoder-build/) lists its parts.

The full parts list, with part numbers, is in [`REFERENCE_BOM.md`](https://github.com/MitchSchwartz/MPE-Sound-Module/blob/main/REFERENCE_BOM.md).
