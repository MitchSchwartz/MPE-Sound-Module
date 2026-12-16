---
title: USB audio and session record
description: Send the module's sound to a computer over one USB cable, or record a whole looping session.
type: how-to
sidebar:
  order: 10
---

At a desk, the module can send its sound to a computer over USB. The computer sees it as an ordinary audio input, so there's no aux cable.

There are three audio modes:

| Mode | Sound goes to | The computer records |
|---|---|---|
| `standalone` (default) | The audio stick's 3.5 mm output | Nothing |
| `usb-host` | The computer, over USB-C | The synth |
| `usb-host-session` | The audio stick, as usual | What comes back from your looper pedal |

USB audio is fine for recording. It isn't fast enough to monitor through while you play, so keep your headphones on the audio stick.

## Before you start

- You'll need a Pi 4 or Pi 5. A Pi 3 can't do this.
- Use a data-capable USB cable from the computer to the Pi's USB-C port.
- Power the Pi through its GPIO 5 V pins or a separate supply, not through the same USB-C port. A USB-C dock that powers the Pi on the data port can stop the computer from seeing it.
- On a Pi 4, boot with the USB-C cable unplugged and plug it in once the Pi is up. A computer connected during boot can stop the Pi from starting.

## One-time setup

The Pi's USB-C port has to be switched to device mode in `/boot/firmware/config.txt`. On a Pi 4 it goes in a `[pi4]` section:

```ini
[pi4]
dtoverlay=dwc2,dr_mode=peripheral
```

Don't put it under `[all]`: that turns off the USB-A ports your controller and audio stick use.

Reboot once with the USB-C cable unplugged. [`docs/USB-AUDIO-HOST.md`](https://github.com/MitchSchwartz/MPE-Sound-Module/blob/main/docs/USB-AUDIO-HOST.md) has the full checklist and the Pi 5 notes.

## Send the synth to a computer

1. On the module, open **⋯** › **Audio…** and switch **USB Audio** on. The audio badge in the top bar changes to **USB**.
2. On the computer, choose the module as an **input** (a recording device), not an output. It's named **MPE Sound Module** or **USB Audio Passthrough**, at 48 kHz stereo.
3. Arm a track in your recording software and play.

To go back to the 3.5 mm output, switch **USB Audio** off. The computer keeps the device, so you won't need to restart your recording software; its input just goes quiet.

## Record a looping session

The `usb-host-session` mode records the whole loop mix (synth, looper pedal and its return) on the computer.

1. Set `MPE_AUDIO_PROFILE=usb-host-session` in `/etc/mpe/mpe.env`, run `./scripts/configure-pi-paths.sh --local --force`, and reboot.
2. Split the audio stick's output to your headphones and the looper's input.
3. Connect the looper's output to the audio stick's mic input.
4. On the computer, record from the module's USB input as above.

The mic input is mono; the module sends it to the computer as stereo. Keep the looper's output level low so the mic input doesn't clip.

[`docs/USB-SESSION-RECORD.md`](https://github.com/MitchSchwartz/MPE-Sound-Module/blob/main/docs/USB-SESSION-RECORD.md) has the signal chain.
