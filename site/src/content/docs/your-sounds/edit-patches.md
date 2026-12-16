---
title: Edit patches in Surge XT
description: Design or change patches in the Surge XT app on your computer, then send them to the module.
type: how-to
sidebar:
  order: 1
---

The module has no patch editor of its own. You edit in the normal Surge XT app on a Mac, Windows or Linux computer, with the whole editor, and send the result to the device.

MPE assignments live in the patch file (`.fxp`), so they travel with it. There's nothing to remap on the device.

## What you can route

Surge reads five kinds of expression from an MPE controller. In its mod matrix, any of them can drive almost any parameter.

| Expression | Comes from | Often routed to |
|---|---|---|
| Strike | Note velocity | Level, brightness, attack |
| Pressure | Aftertouch (pressing into the key) | Filter cutoff, resonance, drive, volume |
| Timbre | The Y axis, CC 74 (moving up and down the key) | Wavetable position, FM amount, morph |
| Pitch | Per-note bend | Detune, pitch glides |
| Slide | The X axis (moving sideways) | Pan, detune, tone |

## How patches reach the device

Your own patches live in a git repo of your own (the "assets repo"), cloned next to this one. Surge on your computer saves into it through a link, and a script copies changes to the Pi.

### Set up once

1. Clone this repo and your assets repo into the same folder.
2. In this repo, run `./scripts/setup-windows-symlinks.sh`. It links Surge XT's `Patches` folder to `assets/user-data/Patches` in your assets repo. The script is written for Windows (Git Bash); on another system, make the same link yourself.
3. Open Surge XT's patch browser. Your folders should be there.

If your folders aren't where the script expects, set `MPE_PERSONAL_REPO` and `SURGE_XT_DIR` (see [mpe.env settings](/reference/mpe-env/)).

### Each time you edit

1. Save the patch in Surge XT, in one of your folders.
2. Commit the change in your assets repo.
3. From this repo, run `./scripts/deploy-patches.sh`. It takes about 5 to 10 seconds.
4. Load the patch on the device and play it.

The deploy script reads `PI_HOST`, `PI_USER` and `SSH_KEY` from `config/mpe.env` on your computer.

## Put patches straight into Quick Access

Make a folder named `!Quick Access` in Surge XT's user patches (the `!` sorts it first). Patches you save there show in [Quick Access](/play/patches/) on the device after its next scan.

To use another name, set `MPE_FAVORITES_NAME` on the Pi.

## Start from a factory patch

Copy a factory patch into one of your folders, rename it, and edit the copy.

The full workflow, including syncing changes back from the device, is in [`docs/PATCH-EDITING-WORKFLOW.md`](https://github.com/MitchSchwartz/MPE-Sound-Module/blob/main/docs/PATCH-EDITING-WORKFLOW.md).
