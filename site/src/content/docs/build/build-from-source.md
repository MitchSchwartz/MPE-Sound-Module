---
title: Build from source
description: From a blank microSD card to a module that boots and plays, step by step.
type: tutorial
sidebar:
  order: 1
---

This walks you from a blank card to a working module. It takes an afternoon, most of it waiting for Surge XT to compile.

The repo is a reference design you build yourself, not a finished product with an installer. You'll need to be at ease with SSH, git, CMake and systemd, or have an AI assistant open beside you.

You don't need a private assets repo for this. That's an optional place for your own patches, extra SoundFonts and backups, not part of the build. [Set up your assets repo](/your-sounds/set-up-your-assets-repo/) adds one afterwards.

## What you need

- The parts in [What you need](/start-here/what-you-need/), wired as in [Touch build](/build/touch-build/) (or the old [Encoder and OLED prototype](/build/encoder-build/)).
- A computer to flash the card and to SSH in from.
- Your MPE controller (a Roli Seaboard or Lightpad, for example), for the last steps.

These steps have been done start to finish on the reference Pi 5. The Pi 4 notes below are for running Surge on its own: most other features have never been tested on a Pi 4 and probably don't work there (see [What you need](/start-here/what-you-need/#raspberry-pi-4)).

## 1. Flash the operating system

1. Install [Raspberry Pi Imager](https://www.raspberrypi.com/software/) 2.0.10 or newer on your computer. Older versions (1.8.x) write a Trixie card but silently skip the settings in step 3: user, Wi‑Fi and SSH. Check with `rpi-imager --version`. On Ubuntu or Kubuntu, `sudo apt install rpi-imager` works if it gives you 2.0.10 or newer; otherwise download the AppImage.
2. Choose **Raspberry Pi OS Lite (64-bit)**. Current releases are based on Debian Trixie. The module needs no desktop, even for the touch screen.
3. In the Imager's advanced options (the gear icon), set a hostname, a username and password, your Wi‑Fi, and turn on SSH with a key.
4. Write the card, put it in the Pi and boot.

Check you can reach it, with your own username and hostname:

```bash
ssh <your-user>@<hostname>
```

## 2. Get this repo on the Pi

```bash
git clone https://github.com/MitchSchwartz/MPE-Sound-Module.git ~/MPE-Module
cd ~/MPE-Module
```

The scripts expect the repo at `~/MPE-Module`. If you put it elsewhere, or your username differs from the defaults, set `MPE_MODULE_REPO` (see [mpe.env settings](/reference/mpe-env/) and [`docs/PATHS.md`](https://github.com/MitchSchwartz/MPE-Sound-Module/blob/main/docs/PATHS.md)).

## 3. Build Surge XT

Surge XT doesn't publish a ready-made command-line build for the Pi, so you'll compile it once. It takes 30 to 45 minutes.

The build scripts in this repo use the same settings the project's own builds do. On a Pi 5, install the build packages first, then build. The package step also installs FluidSynth and its default SoundFont for the two samplers:

```bash
./scripts/install-pi5-day0-tier1.sh
./scripts/build-surge.sh --arch a76
./scripts/install-surge-from-build.sh --arch a76
```

On a Pi 4, install the packages listed in the manual build below, and use `--arch a72`.

The install step copies the binary to `~/surge/build/surge_xt_products/surge-xt-cli` and writes a provenance file beside it, naming the commit and build flags. The build log is `~/surge-build-a76.log` (or `-a72`). Check the result:

```bash
~/surge/build/surge_xt_products/surge-xt-cli --version
```

The Surge commit the project builds is pinned in [`config/platform/surge-commit`](https://github.com/MitchSchwartz/MPE-Sound-Module/blob/main/config/platform/surge-commit). The manual build, with every package it needs, is in [`docs/SURGE_CLI_HEADLESS_SETUP.md`](https://github.com/MitchSchwartz/MPE-Sound-Module/blob/main/docs/SURGE_CLI_HEADLESS_SETUP.md). A plain build with no CPU flags, following that file as written, also works.

Building Surge also gives you its 3,192 factory and third-party patches, which ship in the Surge source. If you already have Surge XT on a computer, you can copy its `resources/data/patches_*` folders to the Pi instead.

### The tested Surge version

The reference units were last checked with:

| | |
|---|---|
| Version reported | `1.4.main.253f8d86` or `1.4.HEAD.253f8d86` |
| Source commit | `253f8d86` on Surge's `main` branch (2025-12-24) |
| Latest stable release at the time | Surge XT 1.3.4 |
| Pi 4 binary | A plain build, no `-mcpu` (sha256 starts `c3680d6b`) |
| Pi 5 binary | Built with `-mcpu=cortex-a76` by `build-surge.sh --arch a76` (sha256 starts `0ac9456c`) |

That's newer than 1.3.4, a pre-1.4 nightly. Other versions may work but haven't been checked. For a more conservative build, check out `release_xt/1.3.4` before building, then test MPE and patch loading the same way.

### If the build runs out of memory

- Build with fewer jobs, for example `make -j2`.
- Or add temporary swap, and remove it when the build is done (a live instrument shouldn't swap):

```bash
sudo fallocate -l 2G /swapfile
sudo chmod 600 /swapfile
sudo mkswap /swapfile
sudo swapon /swapfile
```

### Other build problems

- If CMake complains about missing libraries, install the packages in [`docs/SURGE_CLI_HEADLESS_SETUP.md`](https://github.com/MitchSchwartz/MPE-Sound-Module/blob/main/docs/SURGE_CLI_HEADLESS_SETUP.md) (or run `install-pi5-day0-tier1.sh` on a Pi 5).
- To start again cleanly, empty `~/surge/build` and build again with fewer jobs.
- To keep a long build running if your SSH session drops, start it inside `tmux` or `screen` (`screen -S surge-build`; detach with Ctrl+A then D, come back with `screen -r surge-build`).

Rough build times: 30 to 45 minutes on a Pi 4, 20 to 30 on a Pi 5, and 40 to 50 on a Pi 4 that's using swap.

### Other ways to get Surge

None of these are tested with the module, and none give you the exact command-line build it runs.

- [Surge XT nightly builds](https://surge-synthesizer.github.io/nightly_XT/), and ARM64 packages on the [Open Build Service](https://build.opensuse.org/package/show/home:kill_it:surge-synth/surge-xt).
- Audio distributions such as [Patchbox OS](https://blokas.io/patchbox-os/), or the KXStudio repositories.
- [Arch Linux ARM's package](https://archlinuxarm.org/packages/aarch64/surge-xt-standalone), which doesn't help on Raspberry Pi OS.

The project's own Pi 5 binary is built in CI; see [The Surge build in CI](/contribute/surge-ci-build/). If you have an x86 Linux machine, you can try your MPE setup and patches in the normal Surge XT app there before spending the time on a Pi build.

## 4. Install the screen's software

```bash
sudo apt update
sudo apt install -y python3-pip python3-pygame python3-rtmidi \
  libsdl2-2.0-0 libsdl2-image-2.0-0 libsdl2-mixer-2.0-0 libsdl2-ttf-2.0-0
sudo apt install -y libegl1 libegl-mesa0 libgles2 libgl1-mesa-dri mesa-vulkan-drivers
pip3 install --break-system-packages -r requirements.txt
```

The second `apt` line is the graphics stack the touch screen draws with. Raspberry Pi OS Lite leaves it out, and without it the screen's software stops with `EGL not initialized`. The encoder build doesn't need it.

pygame and rtmidi come from `apt`, not `pip`, so they match the system's Python. `requirements.txt` holds only what the touch build needs from `pip`; the encoder build has its own list, `requirements-encoder.txt`. On an older release without Trixie's managed-Python rule (PEP 668), `pip3 install -r requirements.txt` is enough.

## 5. Connect the hardware

For the touch build, follow [Touch build](/build/touch-build/). For the encoder and OLED prototype, follow [Encoder and OLED prototype](/build/encoder-build/), and check the OLED shows up at `3c` with `sudo i2cdetect -y 1`.

## 6. Set up the services

On the Pi:

```bash
cp config/mpe.env.example config/mpe.env
echo 'MPE_UI_MODE=touch' >> config/mpe.env    # leave out for the encoder build
./scripts/configure-pi-paths.sh --local --force
```

This writes `/etc/mpe/mpe.env` and installs the services (`surge-xt-cli` and the screen's) with your username and paths.

For the touch build, also run:

```bash
./scripts/setup-touch-pi.sh
```

Check the synth and the screen are running:

```bash
systemctl status surge-xt-cli touch-patch-browser
```

On the encoder build the screen's service is `patch-browser`. Only one of the two should be enabled.

## 7. Plug in your controller and play

Plug the controller into a USB port on the Pi. It connects by itself.

To check MPE is arriving, watch the controller's port while you play:

```bash
aseqdump -p <controller-port>
```

You should see notes on channels 2 to 15 (not only channel 1), pitch bend per note, and CC 74 (Slide).

If you hear nothing, see [Connect a controller](/start-here/connect-a-controller/).

## 8. Reboot and check it comes back

```bash
sudo reboot
```

About 25 seconds later the Rack should be on the touch screen. On the encoder build, the browser shows on the 1.3″ display. [First boot](/start-here/first-boot/) covers what to check next.

## Deploying from your computer

Scripts that push from your computer to the Pi, such as `deploy-patches.sh`, read `config/mpe.env` on your computer. Copy `config/mpe.env.example` there too and set `PI_HOST` and `PI_USER`. `PI_USER` has no default; it must match the username you set in the Imager.

Once the module works, you'll edit patches in Surge XT on your computer and send them over. See [Edit patches in Surge XT](/your-sounds/edit-patches/).

## Provision from a laptop (in testing)

There's a second way to build a module: capture a working one, then rebuild new cards from that capture and your private assets from a laptop. The scripts work and were used for the reference captures, but a full restore rehearsal hasn't been done yet ([`docs/RESTORE.md`](https://github.com/MitchSchwartz/MPE-Sound-Module/blob/main/docs/RESTORE.md)). Until it has, use the steps above, and fall back to them if anything here feels off.

You'll need `config/mpe.env` on the laptop, or one file per board (`~/.config/mpe/mpe.env.pi4` and `.pi5`, see [`docs/LAPTOP-MPE-CLI.md`](https://github.com/MitchSchwartz/MPE-Sound-Module/blob/main/docs/LAPTOP-MPE-CLI.md)), and optionally your assets repo beside this one ([`docs/BACKUP_GUIDE.md`](https://github.com/MitchSchwartz/MPE-Sound-Module/blob/main/docs/BACKUP_GUIDE.md)).

1. Flash Raspberry Pi OS Lite 64-bit with the Imager, with SSH on and your username set.
2. Capture a working module, once:

   ```bash
   MPE_CLI_CONFIG=~/.config/mpe/mpe.env.pi4 ./scripts/provision/capture-external-state.sh
   # Pi 5: MPE_CLI_CONFIG=~/.config/mpe/mpe.env.pi5 ...
   ```

3. Build a fresh module from your assets and that capture:

   ```bash
   ./scripts/image/build-appliance.sh --platform pi4 --state state/<host>-<date>
   ./scripts/image/build-appliance.sh --platform pi5 --state state/<host>-<date>
   ```

4. Add your SSH key, and Wi‑Fi or VPN if you need them, reboot and test.

Surge comes from your private assets (`deploy-all.sh`) or is built on the Pi. A Pi 5 should use `build-surge.sh --arch a76` and `install-surge-from-build.sh --arch a76` at commit `253f8d86`, not the Pi 4 binary. The capture records where the binary came from, in `MANIFEST.md` and `surge-provenance.json`.

For a full-card image, run `capture-golden.sh --platform pi4|pi5|auto` on the reference Pi before copying the card, and `bake-golden.sh --platform pi4|pi5 verify` on the laptop. [`docs/PI4-GOLDEN-IMAGE.md`](https://github.com/MitchSchwartz/MPE-Sound-Module/blob/main/docs/PI4-GOLDEN-IMAGE.md) has the workflows and [`docs/PI4-CLONE-SD.md`](https://github.com/MitchSchwartz/MPE-Sound-Module/blob/main/docs/PI4-CLONE-SD.md) the cloned-card path.

## Still to come

These would make the build easier for people who'd rather not use a terminal. None is ready yet:

- A ready-to-flash card image, already set up.
- A prebuilt `surge-xt-cli` for the Pi as a GitHub release, with an install script, to skip the compile.
- A patch library bundle, so you can get the factory and third-party patches without building Surge.
- Sending patches from a computer without git and SSH.
