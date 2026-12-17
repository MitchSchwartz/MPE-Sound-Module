---
title: What you need
description: The parts for the touch build, the recommended way to build the module.
type: reference
sidebar:
  order: 2
---

These are the parts the software is tested against. Other screens and boards may work, but nobody has checked them.

The Amazon IDs below are Canadian listings (amazon.ca). The same ID often works on amazon.com; if a link doesn't open in your region, search for the ID.

## Touch build

| Part | What to get | Notes |
|---|---|---|
| Computer | [Raspberry Pi 5](https://www.raspberrypi.com/products/raspberry-pi-5/), 4 GB ([documentation](https://www.raspberrypi.com/documentation/computers/raspberry-pi-5.html)) | The board the project is built and tested on |
| Screen | Freenove 5″ IPS DSI touch panel, 800×480, 5-point capacitive (FNK0078A, [maker's page](https://store.freenove.com/products/fnk0078), [setup guide](https://github.com/Freenove/Freenove_Touchscreen_Monitor_for_Raspberry_Pi), Amazon [B0B455LDKH](https://www.amazon.ca/dp/B0B455LDKH)) | Connects by ribbon cable, not HDMI. Comes with cables and a stand |
| Audio out | A USB audio interface or DAC. The reference unit uses a [FiiO KA1](https://www.fiio.com/ka1) | Most class-compliant USB audio devices work. See [Tested audio interfaces](#tested-audio-interfaces) |
| Storage | microSD card, 32 GB or more, UHS-I | See [`docs/STORAGE-ROBUSTNESS.md`](https://github.com/MitchSchwartz/MPE-Sound-Module/blob/main/docs/STORAGE-ROBUSTNESS.md) |
| Power | [Official Raspberry Pi 27 W (5 V, 5 A) supply](https://www.raspberrypi.com/products/27w-power-supply/) | An undersized supply causes audio glitches |
| Cooling | An active cooler for the Pi 5, such as the [official one](https://www.raspberrypi.com/products/active-cooler/) | Pi 5 testing stalled on a 5 V, 3 A supply with no active cooler |
| Cable | USB cable for your controller | |
| Case (optional) | [SmartiPi Touch](https://smarticase.com/) case, for a Pi 4 or Pi 5 | The Freenove stand also works |

You'll also need an MPE controller, or any USB MIDI keyboard, and headphones or speakers.

There's no OLED or rotary encoder on the touch build.

### Tested audio interfaces

Any USB audio device that works on Linux without a driver (class-compliant) should work. These have been used with the module:

| Device | Notes |
|---|---|
| [FiiO KA1](https://www.fiio.com/ka1) (USB DAC dongle) | The reference unit's output today. Output only |
| [Focusrite Scarlett](https://focusrite.com/scarlett) (USB interface) | Works |
| [Moondrop ECHO-A](https://moondroplab.com/en/products/echo-a) (USB DAC dongle) | Works. Output only |
| [Creative Sound Blaster Play! 3](https://us.creative.com/p/sound-blaster/sound-blaster-play-3) (SB1730, Amazon [B06XBZ38ZJ](https://www.amazon.ca/dp/B06XBZ38ZJ)) | The earlier reference stick. It has a mic input, which [session record](/play/usb-audio/#record-a-looping-session) uses |

### The screen's touch chip

The panel's touch controller is an EDT FT5x06. Linux drives it with `edt_ft5x06`, and the touch screen software reads it straight from `/dev/input/event*`.

### Raspberry Pi 4

:::caution[Not supported]
Build on a Pi 5. A Pi 4 can run Surge on its own, and the build pages still show the Pi 4 steps for that. Most of the other features, the samplers and layering included, have never been tested on a Pi 4 and probably don't work.
:::

Latency is the other reason. The reference Pi 5 runs at a 96-sample buffer, two periods, 48 kHz (about 4 ms). The Pi 4 couldn't be made reliable even at 512 samples, two periods (about 21 ms); [Latency and measurements](/reference/measurements/) has the numbers.

## For playing into a computer

If you want the module's audio on a computer over USB, you'll also need a USB-C data cable from the computer to the Pi. In that setup, power the Pi through its GPIO 5 V and ground pins or a barrel supply, so the USB-C port is free for the computer.

Powering the Pi through a USB-C dock on the same port that carries the audio can stop the computer from seeing it. [USB audio and session record](/play/usb-audio/) has the details.

## Memory

| RAM | Synth and touch screen | With the looper |
|---|---|---|
| 4 GB | Yes, the reference | Tight, but measured |
| 2 GB | Probably not; untested | No |

On 2 GB, Surge, the touch screen and the system leave little room. Running short of memory tends to show up as audio dropouts before anything crashes, and the looper alone adds 150 MB or more.

On a board with little memory, copy in a Surge binary built elsewhere rather than compiling on the Pi. Don't use swap on a live instrument; if you add it for a one-off build, remove it afterwards.

## Not supported

- 7″ panels, including Freenove's own 7″ models: the screen layout is drawn for 800×480 landscape.
- HDMI touch monitors, with USB touch: not tested with this software.
- DAC HATs such as HiFiBerry: audio goes out through a USB device.

## Optional extras

- A three-pedal USB footswitch. See [Foot pedal](/play/foot-pedal/).
- A looper pedal that sends MIDI clock, such as the [Boss RC-5](https://www.boss.info/global/products/rc-5/). See [MIDI clock](/play/midi-clock/).

## The encoder and OLED prototype

The first prototype used a 1.3″ OLED and one rotary encoder instead of the touch screen. It's no longer developed and only browses Surge patches. [Encoder and OLED prototype](/build/encoder-build/) keeps its parts list for anyone who already has one.
