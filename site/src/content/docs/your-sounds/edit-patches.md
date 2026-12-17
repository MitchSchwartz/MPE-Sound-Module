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

Surge reads five kinds of expression from an MPE controller, named here as Roli names them. In its mod matrix, any of them can drive almost any parameter.

| Expression | Comes from | Often routed to |
|---|---|---|
| Strike | How hard you hit the key (note-on velocity) | Level, brightness, attack |
| Press | Pressing into the key after the strike (pressure) | Filter cutoff, resonance, drive, volume |
| Glide | Moving sideways along the key (per-note pitch bend, up to ±48 semitones) | Vibrato, bends, detune |
| Slide | Moving up and down the key (CC 74, which MPE calls timbre) | Wavetable position, FM amount, morph |
| Lift | How fast you let go (release velocity) | Release time, tail brightness |

## How patches reach the device

Two repos sit side by side in the same folder:

| Repo | Holds |
|---|---|
| This one (MPE-Module) | The code, the docs and the deploy scripts |
| Your assets repo | Your patches in `assets/user-data/Patches/`, a copy of the factory and third-party patches, and SoundFonts. Keep it private. [Set up your assets repo](/your-sounds/set-up-your-assets-repo/) makes one from the template |

Surge on your computer saves into the assets repo through a link. You commit and push from there, and the Pi pulls. The scripts find the assets repo by itself as `../mpe-assets`, `../MPE-Library` or `../MPE-Personal`; anywhere else, set `MPE_PERSONAL_REPO`.

### Set up once

1. Clone this repo and your assets repo into the same folder. If you don't have an assets repo yet, [make one from the template](/your-sounds/set-up-your-assets-repo/), which also sets up the Pi.
2. Link Surge XT's `Patches` folder on your computer to `assets/user-data/Patches` in your assets repo. Close Surge XT first.

   On Windows, in Git Bash, from this repo:

   ```bash
   ./scripts/setup-windows-symlinks.sh
   ```

   On a Mac or Linux, from this repo. If you already have patches in Surge's `Patches` folder, copy them into `../mpe-assets/assets/user-data/Patches/` first:

   ```bash
   SURGE="$HOME/Documents/Surge XT"
   [ -e "$SURGE/Patches" ] && mv "$SURGE/Patches" "$SURGE/Patches.before-link"
   ln -s "$(cd ../mpe-assets && pwd)/assets/user-data/Patches" "$SURGE/Patches"
   ```

3. Open Surge XT's patch browser. Your folders (such as `Live/`) should be there.

If your folders aren't where the Windows script expects, set them before running it (see [mpe.env settings](/reference/mpe-env/)):

```bash
export MPE_PERSONAL_REPO="../mpe-assets"
export SURGE_XT_DIR="$HOME/Documents/Surge XT"
./scripts/setup-windows-symlinks.sh
```

### Each time you edit

1. Save the patch in Surge XT, in one of your folders. It lands in your assets repo through the link.
2. Commit and push it from your assets repo, not this one:

   ```bash
   cd ../mpe-assets
   git add assets/user-data/Patches/
   git commit -m "Update MyPatch.fxp: added chorus"
   git push
   ```

3. On the Pi, pull it and restart Surge and the screen, so the patch list picks it up:

   ```bash
   cd ~/mpe-assets && git pull
   sudo systemctl restart surge-xt-cli touch-patch-browser
   ```

   On the encoder build the screen's service is `patch-browser`.

4. Load the patch on the device and play it.

### A Pi without its own clone

If you haven't cloned the assets repo on the Pi, copy your patches over SSH instead. It takes about 5 to 10 seconds:

```bash
./scripts/deploy-patches.sh
```

It reads `PI_HOST`, `PI_USER` and `SSH_KEY` from `config/mpe.env` on your computer. Use one way or the other. On a Pi whose patch folder links into its own clone, the script stops without copying anything and tells you to pull, because copied files would block the next `git pull`.

## Put patches straight into Quick Select

Make a folder for Quick Select in Surge XT's user patches. Patches you save there join [Quick Select](/play/patches/) on the device after its next scan.

The folder's name comes from `MPE_FAVORITES_NAME` on the Pi. The default is `Quick Select`. A leading `!` makes the folder sort first in Surge's own browser.

Favourites you make on the device are entries in its Quick Select list, not files in this folder.

## Start from a factory patch

Copy a factory patch into one of your folders, rename it, and edit the copy.

The factory and third-party libraries come with any [Surge XT](https://surge-synthesizer.github.io/) install. Your assets repo can keep a copy too, in `assets/patches/patches_factory` and `assets/patches/third-party/patches_3rdparty`.

## Copy changes back from the Pi

To pull patches that changed on the Pi back into your assets repo:

```bash
cd MPE-Module
./scripts/sync-from-device.sh
cd ../mpe-assets
git add -A && git commit -m "Sync from device $(date +%Y-%m-%d)"
```

Running this weekly is a good backup habit.

## Set up a Pi, or move the repos

When you first set up the Pi, or the clone paths change:

1. Clone this repo and your assets repo on the Pi (both in your home folder by default). [Set up your assets repo](/your-sounds/set-up-your-assets-repo/) covers the key the Pi needs for a private repo.
2. Run `./scripts/configure-pi-paths.sh`. It writes `/etc/mpe/mpe.env` and installs the services.
3. Run `./scripts/setup-pi-symlinks.sh`. It points Surge's patch folders at your assets repo.
4. Restart the services.

[`docs/PATHS.md`](https://github.com/MitchSchwartz/MPE-Sound-Module/blob/main/docs/PATHS.md) has every path and setting.

To redeploy everything at once (the Surge binary, the patch libraries, the settings and the services), run `./scripts/deploy-all.sh` from your computer. It takes 3 to 6 minutes.

## Where things live

On your computer (on Windows in Git Bash, `$HOME` is the folder above `Documents`):

| What | Where |
|---|---|
| This repo | `MPE-Module/` |
| Your assets repo | `../mpe-assets/`, or `MPE_PERSONAL_REPO` |
| Surge XT's user data | `$SURGE_XT_DIR`, by default `$HOME/Documents/Surge XT` |
| Your patches, through the link | `$SURGE_XT_DIR/Patches/` |
| Your patches, in git | `../mpe-assets/assets/user-data/Patches/` |

On the Pi:

| What | Where |
|---|---|
| This repo | `$HOME/MPE-Module`, or `MPE_MODULE_REPO` |
| Your assets repo | `$HOME/mpe-assets`, or `MPE_PERSONAL_REPO` |
| Surge | `$HOME/surge/build/surge_xt_products/surge-xt-cli` |
| Factory and third-party patches | `$HOME/surge/resources/data/patches_*`, often linked to your assets repo |
| Your patches | `$HOME/Documents/Surge XT/Patches/` |
| Surge's log | `/run/mpe/log/surge-cli.log` |

## Quick reference

```bash
# Once, on your computer (Windows; on a Mac or Linux, make the link by hand)
cd MPE-Module && ./scripts/setup-windows-symlinks.sh

# Each edit, on your computer
cd ../mpe-assets && git add assets/user-data/Patches/ && git commit -m "patches" && git push

# Then on the Pi
cd ~/mpe-assets && git pull
sudo systemctl restart surge-xt-cli touch-patch-browser

# A Pi without its own clone: copy over SSH instead
cd ../MPE-Module && ./scripts/deploy-patches.sh

# Setting up the Pi's paths
./scripts/configure-pi-paths.sh
./scripts/setup-pi-symlinks.sh

# Weekly backup
./scripts/sync-from-device.sh
```
