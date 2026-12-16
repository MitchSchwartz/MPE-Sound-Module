---
title: Build from source
description: From a blank microSD card to a module that boots and plays, step by step.
type: tutorial
sidebar:
  order: 1
---

This walks you from a blank card to a working module. It takes an afternoon, most of it waiting for Surge XT to compile.

You'll need to be at ease with SSH and a terminal, or have an AI assistant open beside you. There is no one-click installer yet.

## What you need

- The parts in [What you need](/start-here/what-you-need/).
- A computer to flash the card and to SSH in from.
- Your MPE controller, for the last steps.

## 1. Flash the operating system

1. Install [Raspberry Pi Imager](https://www.raspberrypi.com/software/) on your computer.
2. Choose **Raspberry Pi OS Lite (64-bit)**. The module needs no desktop, even for the touch screen.
3. In the Imager's advanced options, set a hostname, a username and password, your Wi‑Fi, and turn on SSH.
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

The scripts expect the repo at `~/MPE-Module`. If you put it elsewhere, set `MPE_MODULE_REPO` (see [mpe.env settings](/reference/mpe-env/)).

## 3. Build Surge XT

Surge XT doesn't publish a ready-made command-line build for the Pi, so you'll compile it once. It takes 30 to 45 minutes.

The build scripts in this repo use the same settings the project's own builds do. On a Pi 5, install the build packages first, then build:

```bash
./scripts/install-pi5-day0-tier1.sh
./scripts/build-surge.sh --arch a76
./scripts/install-surge-from-build.sh --arch a76
```

On a Pi 4, install the packages listed in the manual build below, and use `--arch a72`. Check the result:

```bash
~/surge/build/surge_xt_products/surge-xt-cli --version
```

The Surge commit the project builds is pinned in [`config/platform/surge-commit`](https://github.com/MitchSchwartz/MPE-Sound-Module/blob/main/config/platform/surge-commit). The manual build, with every package it needs, is in [`docs/SURGE_CLI_HEADLESS_SETUP.md`](https://github.com/MitchSchwartz/MPE-Sound-Module/blob/main/docs/SURGE_CLI_HEADLESS_SETUP.md).

Building Surge also gives you its 3,192 patches.

## 4. Install the screen's software

```bash
sudo apt update
sudo apt install -y python3-pip python3-pygame \
  libsdl2-2.0-0 libsdl2-image-2.0-0 libsdl2-mixer-2.0-0 libsdl2-ttf-2.0-0
pip3 install --break-system-packages -r requirements.txt
```

On current Raspberry Pi OS, install pygame with `apt` rather than `pip`.

## 5. Connect the hardware

For the touch build, follow [Touch build](/build/touch-build/). For the encoder and OLED, follow [Encoder and OLED build](/build/encoder-build/).

## 6. Set up the services

On the Pi:

```bash
cp config/mpe.env.example config/mpe.env
echo 'MPE_UI_MODE=touch' >> config/mpe.env    # leave out for the encoder build
./scripts/configure-pi-paths.sh --local --force
```

This writes `/etc/mpe/mpe.env` and installs the services with your username and paths.

For the touch build, also run:

```bash
./scripts/setup-touch-pi.sh
```

Check the synth and the screen are running:

```bash
systemctl status surge-xt-cli touch-patch-browser
```

On the encoder build the screen's service is `patch-browser`.

## 7. Plug in your controller and play

Plug the controller into a USB port on the Pi. It connects by itself.

If you hear nothing, see [Connect a controller](/start-here/connect-a-controller/).

## 8. Reboot and check it comes back

```bash
sudo reboot
```

About 25 seconds later the Rack should be on the screen. [First boot](/start-here/first-boot/) covers what to check next.

## Deploying from your computer

Scripts that push from your computer to the Pi, such as `deploy-patches.sh`, read `config/mpe.env` on your computer. Copy `config/mpe.env.example` there too and set `PI_HOST` and `PI_USER`. `PI_USER` has no default; it must match the username you set in the Imager.

The original walkthrough, including the laptop provisioning path that's still being tested, is [`docs/BUILD-FROM-ZERO.md`](https://github.com/MitchSchwartz/MPE-Sound-Module/blob/main/docs/BUILD-FROM-ZERO.md).
