---
title: Looper (beta)
description: The optional looper on the Pi 5. It works, it's still changing, and it has no full guide yet.
type: how-to
sidebar:
  order: 7
---

The looper records and plays back loops alongside the synth. It runs on the Pi 5 only and is still being polished, so expect it to change.

## Switch it on

The looper needs `MPE_LOOPER_ENABLED=1` in `/etc/mpe/mpe.env`. Then open **⋯** and turn on the **Looper** switch. It stays on through a reboot.

With the looper on, the Looper tab appears in the top bar. On the Rack, tap it to open the songs pane, where you save and load looper songs. Tap the tab again to close it.

## Controls

An Akai APC mini controls recording and playback while the looper is on.

## Tempo

The Looper tab shows the tempo when an external looper pedal sends MIDI clock. See [MIDI clock](/play/midi-clock/).

## Why there's no full guide

The looper is changing too fast for a written guide to stay true, so the code is the only description of what it does. If you want to know exactly what a control does, [`Documents/looper-audit-2026-09-07.md`](https://github.com/MitchSchwartz/MPE-Sound-Module/blob/main/Documents/looper-audit-2026-09-07.md) maps which part of the code answers which question.
