---
title: Encoder and OLED prototype
description: The first prototype, with a 1.3″ OLED and one rotary encoder. It's no longer developed and only browses Surge patches.
type: tutorial
sidebar:
  order: 3
---

:::caution[No longer developed]
This was the prototype, built before the module moved to a touch screen. It browses and loads Surge patches, and nothing else: the samplers, the Rack, scenes, layering and effects are all on the touch screen only. Scrolling also misses and doubles steps.

It gets no new features. The steps stay here for anyone who already has one. For a new build, use the [touch build](/build/touch-build/).
:::

[Watch the encoder and OLED build in use](https://github.com/user-attachments/assets/74652240-74af-48be-9db1-608f54805d25) (video on GitHub).

## Parts

| Part | What to get | Amazon ID |
|---|---|---|
| Screen | 1.3″ I2C OLED, 128×64, blue, address `0x3C`, 4-pin header (Walfront, "OLED Display 1.3 Inch 128X64 IIC I2C SPI OLED Display Module") | [B0B5HRB59Q](https://www.amazon.ca/dp/B0B5HRB59Q) |
| Encoder | KY-040 rotary encoder module with a push button (WMYCONGCONG, pins CLK, DT, SW, +, GND; UPC 705169048923) | [B07FJQH1F7](https://www.amazon.ca/dp/B07FJQH1F7), a 5-pack with jumpers |
| Wires | About 8 female-to-female jumpers, 2.54 mm (the encoder listing includes them) | |
| Breadboard (optional) | For trying the wiring first | |
| Pi | Raspberry Pi 5 (preferred) or Pi 4, 4 GB, Raspberry Pi OS Lite 64-bit | |
| Audio, card, power | As for the touch build: see [What you need](/start-here/what-you-need/). A Pi 4 needs a 3 A supply, a Pi 5 the 5 A one | |
| Cable | USB cable for your controller | |

The screen and encoder cost about $12 to $23 together.

The OLED's controller is usually an SH1106; the software falls back to SSD1306. It runs on 3.3 V or 5 V, and 3.3 V is the one to use when it's wired straight to the Pi. Wire only the four I2C pins (VCC, GND, SCL, SDA) and ignore any SPI pins.

The encoder is a weak recommendation. It's cheap and bouncy, which is why the controls below have no normal click. It runs on 3.3 V to 5 V, but here it takes no power at all (see the wiring).

The sound goes Surge → ALSA → the USB audio stick → its 3.5 mm output.

## Wire it

Power the Pi off before you connect or disconnect anything.

| From | To Pi pin | GPIO |
|---|---|---|
| OLED VCC | 17 | 3.3 V |
| OLED GND | 9 | GND |
| OLED SDA | 3 | GPIO 2 (I2C1 SDA) |
| OLED SCL | 5 | GPIO 3 (I2C1 SCL) |
| Encoder CLK | 11 | GPIO 17 |
| Encoder DT | 13 | GPIO 27 |
| Encoder SW (button) | 15 | GPIO 22 |
| Encoder GND | 14 | GND |
| Encoder **+** | Not connected | |

- Leave the encoder's **+** pin unconnected. The Pi's own pull-ups, switched on by the software, do its job, and pin 17 stays for the OLED alone. [`docs/ENCODER_NO_VCC.md`](https://github.com/MitchSchwartz/MPE-Sound-Module/blob/main/docs/ENCODER_NO_VCC.md) explains why.
- Give each module its own ground pin: 9 for the OLED, 14 for the encoder.
- Pins 1 (3.3 V) and 6 (GND) are kept for a case fan on the reference build. Don't use them, and don't disconnect the fan.

The header, seen from the top with pin 1 at the top left:

```text
              3.3V [ 1] [ 2] 5V       pin 1: fan only
  OLED SDA  GPIO 2 [ 3] [ 4] 5V
  OLED SCL  GPIO 3 [ 5] [ 6] GND      pin 6: fan only
            GPIO 4 [ 7] [ 8] GPIO 14
  OLED GND     GND [ 9] [10] GPIO 15
  ENC CLK  GPIO 17 [11] [12] GPIO 18
  ENC DT   GPIO 27 [13] [14] GND      ENC GND
  ENC SW   GPIO 22 [15] [16] GPIO 23
  OLED VCC    3.3V [17] [18] GPIO 24
                   ...
```

Pins still free for later: GPIO 4 to 16, 18 to 21 and 23 to 26; 5 V on pins 2 and 4; ground on pins 20, 25, 30, 34 and 39. Pin 1 is free again if you take the fan off.

Never short 3.3 V to ground, and never put 5 V on a GPIO pin: the GPIO pins take 3.3 V only. Use an anti-static wrist strap if you have one.

## Check the wiring

Switch I2C on with `sudo raspi-config` (**Interface Options** › **I2C**), then look for the OLED:

```bash
sudo apt install -y i2c-tools
sudo i2cdetect -y 1    # should show 3c
```

The `3c` in the grid is the OLED at address `0x3C`:

```text
     0  1  2  3  4  5  6  7  8  9  a  b  c  d  e  f
20: -- -- -- -- -- -- -- -- -- -- -- -- 3c -- -- --
```

Test the encoder: turn it and press the button, and each move prints a line. Ctrl+C stops it.

```bash
python3 << EOF
from gpiozero import RotaryEncoder, Button
import time

encoder = RotaryEncoder(17, 27, bounce_time=0.002)
button = Button(22, pull_up=True)
print("Rotate encoder and press button. Ctrl+C to exit.")
encoder.when_rotated_clockwise = lambda: print("CW")
encoder.when_rotated_counter_clockwise = lambda: print("CCW")
button.when_pressed = lambda: print("BUTTON")
while True:
    time.sleep(0.1)
EOF
```

Test the screen: it should show a line of text for 5 seconds.

```bash
python3 << EOF
from luma.core.interface.serial import i2c
from luma.oled.device import sh1106
from luma.core.render import canvas
import time

device = sh1106(i2c(port=1, address=0x3C))
with canvas(device) as draw:
    draw.text((10, 20), "Hello, Pi-Surge!", fill="white")
time.sleep(5)
EOF
```

These tests need the screen's libraries:

```bash
sudo apt-get update
sudo apt-get install -y python3-pip python3-pil i2c-tools
pip3 install --break-system-packages luma.oled gpiozero RPi.GPIO pillow
```

### If the OLED isn't found

- Check I2C is on in `sudo raspi-config`.
- Check SDA goes to pin 3 and SCL to pin 5, and that VCC has 3.3 V and GND is connected.
- Try address `0x3D` instead of `0x3C`.
- Some modules need 5 V; check yours.

### If the screen shows garbage

- Try the other driver: `ssd1306` instead of `sh1106`, or the other way round.
- Check the module isn't an SPI-only one.
- Try setting the I2C speed: add `i2c_baudrate=400000` to `/boot/firmware/config.txt`.

### If the encoder doesn't respond

- Check the pins: CLK on GPIO 17, DT on 27, SW on 22.
- Check its ground.
- Try a longer debounce time.
- A bare encoder (not a module) may need pull-up resistors; most modules have them.

### If neither works

Check the 3.3 V supply and the grounds. The Pi 5's 3.3 V rail gives about 500 mA, far more than the OLED and encoder need.

## Set up the software

Follow [Build from source](/build/build-from-source/), leaving out the `MPE_UI_MODE=touch` line. The encoder interface is the default.

In step 4, install the encoder's own list instead of the touch screen's packages:

```bash
sudo apt install -y python3-pip python3-rtmidi
cd ~/MPE-Module
pip3 install --break-system-packages -r requirements-encoder.txt
```

## Use it

There's no normal click: short presses are ignored on purpose, because the encoder's button is too noisy. Every button action is a timed hold.

| Do | To |
|---|---|
| Turn the encoder | Scroll folders, or patches in a folder |
| Press for less than 0.5 seconds | Nothing; it's ignored |
| Hold about 1 second, then release | Switch between folders and patches (any hold from 0.5 to 8 seconds works) |
| Stop turning for about 1¼ seconds | Load the highlighted patch |
| Hold 8 seconds | Show **RELEASE TO POWER OFF**; release to shut down |

In the patch list, each turn restarts a 1.25-second timer (`LOAD_DEBOUNCE_TIME`). The patch loads once you stop turning for that long, so there's no separate select.

There's no separate Enter or Back: one hold switches both ways. The hold times are in the `Config` dataclass in [`patch_browser_ui.py`](https://github.com/MitchSchwartz/MPE-Sound-Module/blob/main/patch_browser_ui.py).

### How well it works

Scrolling is unreliable: missed and doubled steps are common on the reference KY-040. The debouncing removed false presses (ghost scrolls when you touch the button, short taps firing actions), but it didn't make browsing feel tight.

Two upgrades are planned: separate holds for Enter (about 1 second) and Back (about 3 seconds), and a second encoder. The known button issues are in [`ENCODER_BUTTON_REVIEW.md`](https://github.com/MitchSchwartz/MPE-Sound-Module/blob/main/ENCODER_BUTTON_REVIEW.md).

## The Quick Select folder

The browser pins one of your patch folders at the top of the list. It's named by `MPE_FAVORITES_NAME` in `/etc/mpe/mpe.env`, and the default is `Quick Select`.

The browser always shows the folder with a leading `!`, so it sits above the hundreds of factory folders. Put a `!` in the folder name itself if you also want it first in Surge's own browser.

```bash
# /etc/mpe/mpe.env on the Pi
MPE_FAVORITES_NAME="Quick Select"   # the default; the browser shows it as !Quick Select
# MPE_FAVORITES_NAME="!Gig Bag"      # any name; a leading ! is recommended
```

After changing it:

```bash
cd ~/MPE-Module
./scripts/configure-pi-paths.sh --local --force
sudo systemctl restart patch-browser
```

The folder lives at `~/Documents/Surge XT/Patches/<name>/`. Fill it from Surge XT on your computer: see [Edit patches in Surge XT](/your-sounds/edit-patches/). Copying a patch into it with an encoder hold was switched off, because it clashed with the hold that switches modes.

## Power on and off with the encoder

The encoder's button turns the module off and on:

| When the Pi is | Do | And |
|---|---|---|
| Running | Hold 8 seconds until the screen shows **RELEASE TO POWER OFF**, then release | The Pi shuts down cleanly with `sudo poweroff` |
| Off | Hold 3 seconds | The Pi starts, with its boot animation |

Power-off is handled by the patch browser. Power-on is done by the Pi's `gpio-shutdown` overlay, which watches GPIO 22 even while the Pi is off.

```text
Powered on:   0 s ── 0.5 s ───────────── 8 s ──── release
              ignored  switch mode          RELEASE TO POWER OFF → shutdown
                       (aim for ~1 s)

Powered off:  0 s ── 3 s ── release
              waiting  power on → boot
```

The 3 seconds stop the module turning on in a bag. The 8 seconds stop it turning off mid-song, and the message tells you when you've held long enough.

### Set up power-on

Run this once on the Pi:

```bash
cd ~/MPE-Module
./scripts/setup-power-button.sh
```

The script backs up `/boot/firmware/config.txt`, adds the `gpio-shutdown` overlay on GPIO 22, and offers to reboot. The line it adds:

```ini
dtoverlay=gpio-shutdown,gpio_pin=22,active_low=1,gpio_pull=up,debounce=3000
```

- `gpio_pin=22`: the encoder's button (pin 15).
- `active_low=1`: a press connects the pin to ground.
- `gpio_pull=up`: the Pi's internal pull-up, so no resistor is needed.
- `debounce=3000`: the 3-second hold.

If you change the patch browser or the boot animation from your computer, `scripts/deploy-patch-browser.sh` and `scripts/deploy-boot-animation.sh` copy them to the Pi.

### Test it

1. Hold the button 8 seconds. The screen should show **RELEASE TO POWER OFF**.
2. Release. The Pi should shut down.
3. Hold the button 3 seconds or more. The Pi should start, show its boot animation and then the browser.

### If power-off doesn't work

If the message never shows:

- Check the browser is running: `sudo systemctl status patch-browser.service`.
- Watch its log: `sudo journalctl -u patch-browser.service -f`.
- Check the screen works with a mode-switch hold (about 1 second).

If the Pi doesn't shut down after you release, test `sudo poweroff` by hand. Your user needs to run it without a password: add `your-user ALL=(ALL) NOPASSWD: /sbin/poweroff` with `sudo visudo`.

### If power-on doesn't work

- Check the overlay is there: `grep gpio-shutdown /boot/firmware/config.txt`.
- Check the button is on GPIO 22 and connects it to ground.
- Try holding 5 seconds or longer; some Pi models need it.

If the Pi starts but there's no boot animation:

```bash
sudo systemctl status boot-animation.service
sudo journalctl -u boot-animation.service
sudo systemctl is-enabled boot-animation.service
sudo systemctl enable boot-animation.service   # if it isn't enabled
sudo systemctl cat boot-animation.service      # see how it's defined
python3 ~/MPE-Module/boot_animation.py         # run it by hand
```

### Remove it

To remove power-on (the 8-second power-off keeps working):

```bash
sudo sed -i '/gpio-shutdown/d' /boot/firmware/config.txt
sudo reboot
```

To remove the browser, the boot animation and power-on altogether:

```bash
sudo systemctl stop patch-browser.service boot-animation.service
sudo systemctl disable patch-browser.service boot-animation.service
sudo rm /etc/systemd/system/patch-browser.service
sudo rm /etc/systemd/system/boot-animation.service
sudo sed -i '/gpio-shutdown/d' /boot/firmware/config.txt
sudo reboot
```

The Pi's [`gpio-shutdown` overlay source](https://github.com/raspberrypi/linux/blob/rpi-6.1.y/arch/arm/boot/dts/overlays/gpio-shutdown-overlay.dts) and the [`config.txt` documentation](https://www.raspberrypi.com/documentation/computers/config_txt.html) describe the overlay's options.
