---
title: Foot pedal
description: Add a USB footswitch for sustain, reverb and chorus without taking your hands off the keys.
type: how-to
sidebar:
  order: 8
---

:::caution[Untested lately]
The foot pedal hasn't been tested in a long time. It may need fixing, or remapping for your pedal. It only controls Surge: it isn't set up for the FluidSynth samplers yet, though it probably could be.
:::

A three-pedal USB footswitch gives you sustain, reverb and chorus while you play.

The reference pedal is an iKKEGOL USB triple foot pedal (optical switches, three programmable keys). On the Pi it shows up as a PCsensor FootSwitch, USB ID `1a86:e026`, at `/dev/input/by-id/usb-PCsensor_FootSwitch-event-kbd`.

## Set it up

Run this once on the Pi:

```bash
cd ~/MPE-Module
scripts/install-foot-pedal-service.sh
```

After that, plugging the pedal in starts it, and unplugging it stops it. Nothing runs while the pedal isn't connected.

## What each pedal does

| Pedal | Sends | Does |
|---|---|---|
| Left | CC 91, plus two Surge parameters | Reverb and a softer attack, in both of the patch's scenes |
| Middle | CC 93 | Chorus depth |
| Right | CC 64, with a fade | Sustain |

The right pedal fades notes out when you lift it, so they don't stop dead. Set the fade in `config/pedal-config.json`:

```json
{
  "sustain_fade_enabled": true,
  "sustain_fade_duration": 1.0,
  "sustain_fade_curve": "linear"
}
```

The fade lasts 1 second by default. The curve is `linear` or `exponential`.

## How it works

[`scripts/pedal-to-osc.py`](https://github.com/MitchSchwartz/MPE-Sound-Module/blob/main/scripts/pedal-to-osc.py) reads the pedal and sends Surge MIDI CCs or parameter changes over OSC, on port 53280.

The udev rule `config/99-foot-pedal.rules` starts and stops `config/foot-pedal.service` as the pedal comes and goes.

## Use a different pedal

Any USB footswitch can work, with any number of pedals:

1. Plug it in and find the key codes it sends, with `evtest` or `sudo libinput debug-events`.
2. Find its vendor and product ID with `lsusb`, and put them in `config/99-foot-pedal.rules`.
3. Map the key codes to what you want in `PEDAL_MAPPING` in `scripts/pedal-to-osc.py`.

`PEDAL_MAPPING` is keyed by the key code. Each pedal can send:

- one MIDI CC: `{'cc': 91}`
- several CCs or parameters at once: `{'multi': [...]}`
- a Surge parameter by its OSC path, with its own on and off values: `{'osc_path': '...', 'value_on': ..., 'value_off': ...}`

Surge itself needs no changes: it all goes through the MIDI CCs and OSC parameters Surge already has.
