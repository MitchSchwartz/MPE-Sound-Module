---
title: Foot pedal
description: Add a USB footswitch for sustain, reverb and chorus without taking your hands off the keys.
type: how-to
sidebar:
  order: 8
---

A three-pedal USB footswitch gives you sustain, reverb and chorus while you play.

The reference pedal is an iKKEGOL USB triple foot pedal. On the Pi it shows up as a PCsensor FootSwitch, USB ID `1a86:e026`.

## Set it up

Run this once on the Pi:

```bash
cd ~/MPE-Module
scripts/install-foot-pedal-service.sh
```

After that, plugging the pedal in starts it, and unplugging it stops it. Nothing runs while the pedal isn't connected.

## What each pedal does

| Pedal | Does |
|---|---|
| Left | Reverb and a softer attack |
| Middle | Chorus depth |
| Right | Sustain |

The right pedal fades notes out when you lift it, so they don't stop dead. The fade's length and curve are in [`config/pedal-config.json`](https://github.com/MitchSchwartz/MPE-Sound-Module/blob/main/config/pedal-config.json).

## Use a different pedal

Any USB footswitch can work, with a few edits:

1. Plug it in and find the key codes it sends, with `evtest` or `sudo libinput debug-events`.
2. Find its vendor and product ID with `lsusb`, and put them in `config/99-foot-pedal.rules`.
3. Map the key codes to what you want in `PEDAL_MAPPING` in `scripts/pedal-to-osc.py`. Each pedal can send a MIDI CC, several at once, or a Surge parameter.

Surge itself needs no changes.
