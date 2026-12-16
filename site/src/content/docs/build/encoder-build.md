---
title: Encoder and OLED build
description: The original build, with a 1.3″ OLED and one rotary encoder. It works, but browsing is unreliable.
type: tutorial
sidebar:
  order: 3
---

The first version of the module used a small OLED screen and one rotary encoder. It still works, but scrolling misses and doubles steps, so build the [touch version](/build/touch-build/) if you can.

## Parts

| Part | What to get |
|---|---|
| Screen | 1.3″ I2C OLED, 128×64 (Walfront, address `0x3C`) |
| Encoder | KY-040 rotary encoder module |
| Wires | Female-to-female jumpers, 2.54 mm |
| Pi, audio, card, power | As for the touch build: see [What you need](/start-here/what-you-need/) |

## Wire it

| From | To Pi pin | GPIO |
|---|---|---|
| OLED VCC | 17 | 3.3 V |
| OLED GND | 9 | GND |
| OLED SDA | 3 | GPIO 2 |
| OLED SCL | 5 | GPIO 3 |
| Encoder CLK | 11 | GPIO 17 |
| Encoder DT | 13 | GPIO 27 |
| Encoder SW | 15 | GPIO 22 |
| Encoder GND | 14 | GND |
| Encoder **+** | Not connected | |

- Leave the encoder's **+** pin unconnected. The Pi's own pull-ups do its job.
- Give each module its own ground pin: 9 for the OLED, 14 for the encoder.
- Pins 1 and 6 are kept for a case fan on the reference build.

Check the OLED is seen:

```bash
sudo apt install -y i2c-tools
sudo i2cdetect -y 1    # should show 3c
```

## Set up the software

Follow [Build from source](/build/build-from-source/), leaving out the `MPE_UI_MODE=touch` line. The encoder interface is the default.

## Use it

There's no normal click: short presses are ignored on purpose, because the encoder's button is too noisy.

| Do | To |
|---|---|
| Turn the encoder | Scroll folders, or patches in a folder |
| Hold about 1 second, then release | Switch between folders and patches |
| Stop turning for about 1¼ seconds | Load the highlighted patch |
| Hold 8 seconds | Show **RELEASE TO POWER OFF**; release to shut down |

## Power on with the encoder

The encoder's button can also turn the Pi on: hold it 3 seconds while the Pi is off. Set this up once on the Pi:

```bash
cd ~/MPE-Module
./scripts/setup-power-button.sh
```

The script adds the `gpio-shutdown` overlay on GPIO 22 to `/boot/firmware/config.txt`, after backing the file up, and offers to reboot.

The full wiring diagram is in [`docs/HARDWARE_WIRING.md`](https://github.com/MitchSchwartz/MPE-Sound-Module/blob/main/docs/HARDWARE_WIRING.md). The controls are in [`docs/PATCH_BROWSER_UI.md`](https://github.com/MitchSchwartz/MPE-Sound-Module/blob/main/docs/PATCH_BROWSER_UI.md), and the power button in [`docs/POWER_BUTTON_SETUP.md`](https://github.com/MitchSchwartz/MPE-Sound-Module/blob/main/docs/POWER_BUTTON_SETUP.md).
