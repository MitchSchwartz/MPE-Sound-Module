---
title: USB audio and session record
description: Send the module's sound to a computer over one USB cable, or record a whole looping session.
type: how-to
sidebar:
  order: 10
---

At a desk, the module can send its sound to a computer over USB. The computer sees it as an ordinary audio input (a standard USB Audio Class 2 device), so there's no aux cable and nothing to install on the computer.

There are three audio modes, set by `MPE_AUDIO_PROFILE` in `/etc/mpe/mpe.env`:

| Mode | On screen | Sound goes to | The computer records |
|---|---|---|---|
| `standalone` (default) | **Analog** | The audio stick's 3.5 mm output | Nothing |
| `usb-host` | **USB direct** | The computer, over USB-C, while it's recording | The synth |
| `usb-host-session` | Not in the menu | The audio device, as usual | Whatever comes into the audio device's input, such as a looper pedal's return ([details](#record-a-looping-session)) |

USB audio is fine for recording. It isn't fast enough to monitor through while you play, so keep your headphones on the audio stick, or monitor through your recording software.

## Before you start

- You'll need a Pi 4 or Pi 5. A Pi 3 can't do this. Your controller and audio stick stay on the USB-A ports.
- Use a data-capable USB cable from the computer to the Pi's USB-C port. On a Pi 4, a USB-A (computer) to USB-C (Pi) cable is the one to use.
- Power the Pi through its GPIO 5 V pins or the official supply, not through the same USB-C port. A USB-C dock that powers the Pi on the data port can leave the link stuck at `not attached` (check with `cat /sys/class/udc/*/state` on the Pi), even while MIDI reaches Surge. That's a Pi 4 hardware limit.
- On a Pi 4, boot with the USB-C cable unplugged and plug it in once the Pi is up. A computer connected during boot can hang the Pi at the four raspberries, before SSH starts. [`docs/PI-BOOT-RECOVERY.md`](https://github.com/MitchSchwartz/MPE-Sound-Module/blob/main/docs/PI-BOOT-RECOVERY.md) has the recovery steps.

## One-time setup on a Pi 4

:::caution
The Pi 4 isn't supported, and this hasn't been tested on one recently. See [What you need](/start-here/what-you-need/#raspberry-pi-4).
:::

The Pi's USB-C port has to be switched to device mode in `/boot/firmware/config.txt`. On a Pi 4 it goes in a `[pi4]` section:

```ini
[pi4]
dtoverlay=dwc2,dr_mode=peripheral
```

Don't put it under `[all]`: that turns off the USB-A ports your controller and audio stick use. Don't load the old `g_audio` or `g_midi` modules either; the module sets the USB device up itself.

Then:

1. Unplug the USB-C cable from the computer.
2. Add the `[pi4]` lines above.
3. Set `MPE_AUDIO_PROFILE=usb-host` in `/etc/mpe/mpe.env`.
4. Run `./scripts/configure-pi-paths.sh --local --force` and `sudo systemctl enable usb-audio-gadget.service`.
5. Reboot, and wait for SSH (about 90 seconds).
6. Check: `ls /sys/class/udc/` lists something, `./scripts/setup-usb-audio-gadget.sh status` says bound, and `aplay -l` shows **UAC2Gadget**.
7. Only now plug the computer into the Pi's USB-C port. On the computer, `lsusb` should list `1d6b:0104` (USB Audio Passthrough).

## One-time setup on a Pi 5

One script does it, with the Pi powered from GPIO or the official supply:

```bash
cd ~/MPE-Module
sudo ./scripts/setup-pi5-usb-host.sh             # set up; reboot yourself
sudo ./scripts/setup-pi5-usb-host.sh --reboot    # set up and reboot (unplug USB-C first)
sudo ./scripts/setup-pi5-usb-host.sh --verify    # checks only, after the reboot
```

Pi 5 and CM5 images often ship `dtoverlay=dwc2,dr_mode=host` under `[cm5]`. Leave that as it is.

## Send the synth to a computer

1. On the module, open **⋯** › **Audio…** › **Output mode** and choose **USB direct**. The audio badge in the top bar changes to **USB**.

   ![The Audio output menu with Analog chosen and USB direct below it](../../../assets/screens/output-mode.png)

2. On the computer, choose the module as an **input** (a recording device), not an output. It's named **MPE Sound Module** or **USB Audio Passthrough**, at 48 kHz stereo. On Linux it's in `arecord -l` and in REAPER's ALSA inputs (often as `hw:Passthrough`); in `pavucontrol` look under Recording. On Windows and macOS it's under Sound settings › Input.
3. Arm a track in your recording software and play.

The first time you arm a track after boot, the module restarts Surge onto USB, which takes about 3 to 5 seconds; the badge shows **Sync** meanwhile.

The mode stays set through reboots and through `configure-pi-paths.sh --local --force` after a `git pull`.

Without the screen, the same switch is:

```bash
sudo systemctl start usb-audio-gadget.service
sudo systemctl restart surge-xt-cli.service
```

## Go back to the 3.5 mm output

Choose **Analog** in **Output mode**, or:

```bash
# MPE_AUDIO_PROFILE=standalone in /etc/mpe/mpe.env, then:
sudo ./scripts/set-audio-profile.sh standalone
```

The computer keeps the USB device, so you won't need to restart your recording software; its input just goes quiet until you switch back. That's `MPE_USB_GADGET_PERSIST=1`, the default, and it costs the computer nothing.

To remove the device from the computer as well:

```bash
# MPE_USB_GADGET_PERSIST=0 in /etc/mpe/mpe.env, then:
sudo ./scripts/set-audio-profile.sh standalone
# or, once:
sudo ./scripts/setup-usb-audio-gadget.sh destroy
```

## How the sound switches

In USB direct mode, Surge plays to USB only while the computer is actually recording from it. The rest of the time it plays out of the module as usual.

| The computer is | Surge plays to |
|---|---|
| Not recording (track disarmed) | The audio stick if one is plugged in; otherwise the Pi 4's headphone jack, or a silent stand-in device |
| Recording, at 48 kHz | The computer, over USB |

Each change restarts Surge, a gap of about 3 to 5 seconds with **Sync** on the badge. Your recording software stays open throughout.

So while the computer is recording, the 3.5 mm output is silent. If it stays silent when you think nothing is recording:

- Disarm every track that uses the module's input.
- Remove any lasting PipeWire links to it (in qpwgraph, for example).
- Don't make the module the computer's default ALSA capture device; that can keep PipeWire holding it open. Use the named device in `config/host/asoundrc.mpe-pi` instead (`cp config/host/asoundrc.mpe-pi ~/.asoundrc`, which adds `pcm.mpe_pi`).
- To get the 3.5 mm output whatever the computer does, switch **Output mode** back to **Analog**.

The Pi 5 has no headphone jack, and its HDMI reports nothing connected without a screen, so it needs the silent stand-in device. `scripts/install-idle-sink.sh` installs it (an ALSA `snd-dummy` card, card 8). Only `bootstrap-pi5-looper.sh` runs that script, not every deploy, so a Pi 5 set up another way may not have it.

The USB device itself can't stand in: until the computer starts recording, it has no clock, and writing to it fails after a second. A loopback device (`snd-aloop`) can't either, because it only runs while something reads it.

## On a Linux computer

Record from the hardware device, `hw:N,0`. The `plughw:N,0` version has recorded silence while `hw` worked:

```bash
arecord -l
arecord -D hw:N,0 -f S16_LE -r 48000 -c 2 -d 5 /tmp/mpe-host-capture.wav
```

If arming a track first takes a moment too long, this optional PipeWire tweak stops the device sleeping:

```bash
./scripts/setup-host-usb-monitor.sh               # install
./scripts/setup-host-usb-monitor.sh --uninstall   # remove
```

## Checks on the Pi

```bash
./scripts/usb-host-verify.sh                 # mode, USB device and Surge, with hints for the computer
./scripts/setup-usb-audio-gadget.sh status
./scripts/test-audio-detection.sh
aplay -l
sudo MPE_AUDIO_PROFILE=usb-host ./scripts/setup-usb-audio-gadget.sh start --dry-run   # changes nothing
```

`speaker-test` to the USB device reports `I/O error -5` when the computer isn't recording. That's expected.

| File | Does |
|---|---|
| `scripts/setup-usb-audio-gadget.sh` | Creates or removes the USB audio device |
| `config/usb-audio-gadget.service` | Creates it at boot in USB modes |
| `mpe-audio-profile-sync.service` | At boot, before Surge, sets the services to match `MPE_AUDIO_PROFILE` |
| `scripts/uac2-stall-watchdog.sh`, `config/uac2-stall-watchdog.service` | Watch for the computer starting and stopping recording, and restart Surge onto the right output |
| `scripts/detect-audio-device.sh` | Picks Surge's output |
| `scripts/lib/uac2-host-route.sh`, `scripts/lib/uac2-card.sh` | Shared helpers for the two above |
| `scripts/usb-host-verify.sh` | The checks above |
| `scripts/setup-host-usb-monitor.sh` | The optional Linux tweak |

Plans for sending separate stems over the same cable are in [`docs/USB-MULTICHANNEL-STEMS.md`](https://github.com/MitchSchwartz/MPE-Sound-Module/blob/main/docs/USB-MULTICHANNEL-STEMS.md). The research behind USB audio is in [`docs/USB-AUDIO-PASSTHROUGH-PLAN.md`](https://github.com/MitchSchwartz/MPE-Sound-Module/blob/main/docs/USB-AUDIO-PASSTHROUGH-PLAN.md) and [`docs/USB-AUDIO-PASSTHROUGH-SPIKE.md`](https://github.com/MitchSchwartz/MPE-Sound-Module/blob/main/docs/USB-AUDIO-PASSTHROUGH-SPIKE.md).

## Record a looping session

In `usb-host-session` mode the computer doesn't record the synth. It records whatever comes into the audio device's input, sent over the same USB cable. Surge keeps playing to the audio device as usual.

It's meant for a looper pedal. The synth goes out to the pedal, the pedal's mix comes back into the input, and the computer records the whole session: synth, loops and all.

:::caution[Untested lately]
This mode hasn't been tested recently. It needs an audio device with an input: the FiiO KA1 is output only. It was built around the Sound Blaster Play! 3's mic input, matched by its product name, which is why it's hidden from the **Output mode** menu. [#136](https://github.com/MitchSchwartz/MPE-Sound-Module/issues/136) tracks what it needs to come back.
:::

```text
Controller → Pi (Surge) → audio stick OUT ──→ looper IN
                              │                  │
                         headphones         [loops]
                                                 │
                         audio stick MIC IN ← looper OUT
                              │
                         mic → USB bridge → computer records
```

1. Do the one-time USB setup above.
2. Set `MPE_AUDIO_PROFILE=usb-host-session` in `/etc/mpe/mpe.env`, then run `./scripts/configure-pi-paths.sh --local --force` and reboot, or restart the services: `sudo systemctl restart usb-audio-gadget uac2-stall-watchdog surge-xt-cli`.
3. Split the audio stick's output to your headphones and the looper's input.
4. Connect the looper's output to the audio stick's mic input. It's a mic-level jack, not a line input.
5. On the computer, record from the module's USB input as above. The module starts its mic bridge (`mic-to-uac2-bridge`) when the computer starts recording.

```bash
arecord -D hw:N,0 -f S16_LE -r 48000 -c 2 -d 10 /tmp/session.wav
```

Your headphones hear the dry synth, the same as the looper's input. The loops are on the recording, not in your headphones, unless you monitor in your recording software.

| Mode | Surge plays to while the computer records | The computer hears |
|---|---|---|
| `usb-host` | The computer, directly | The synth only |
| `usb-host-session` | The audio stick, always | The looper's mix |

The mic input is mono; the module sends it to the computer as stereo. Keep the looper's **LOOP LEVEL** low so the mic input doesn't clip. The return path adds some delay, which is fine for recording but not for monitoring loops in headphones.
