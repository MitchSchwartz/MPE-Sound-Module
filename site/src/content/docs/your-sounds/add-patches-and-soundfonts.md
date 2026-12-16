---
title: Add patches and SoundFonts
description: Where the patch library comes from, and how to give the samplers SoundFonts to play.
type: how-to
sidebar:
  order: 2
---

The module plays two kinds of sound: Surge patches (`.fxp`) and SoundFonts (`.sf2` and `.sf3`) for the two samplers.

## The patch library

Building Surge XT on the Pi gives you its stock library of 3,192 patches. Nothing else needs downloading.

Your own patches come from your computer. [Edit patches in Surge XT](/your-sounds/edit-patches/) covers saving and sending them.

The browser picks up new patches when it scans the library, and it always scans when the module starts.

## SoundFonts for the samplers

Sampler A and Sampler B play SoundFonts. Both slots list the same fonts.

The folders the samplers search are set in `soundfont_roots` in [`patch_browser/engine_slots.py`](https://github.com/MitchSchwartz/MPE-Sound-Module/blob/main/patch_browser/engine_slots.py). One of them is `assets/soundfonts` in your assets repo, so a font you commit there travels the same way your patches do.

## Big fonts and memory

The Pi has limited memory, and a large SoundFont can fill it. Before a font loads, the module estimates what it needs.

- A font that won't fit beside the other slot's font shows greyed out with **over memory**.
- A font that won't fit even on its own shows **too large**.

Greyed fonts stay in the list but can't be tapped. To make room, empty the other sampler slot from the Rack.

The first time a font loads, a message shows while it loads and reads **Ready** when it's done. Changing to another preset in the same font is instant.
