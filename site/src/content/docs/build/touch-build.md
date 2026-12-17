---
title: Touch build
description: Connect the Freenove 5″ touch screen, then set the Pi up to boot into the touch interface.
type: tutorial
sidebar:
  order: 2
---

The touch build is the recommended way to build the module. A 5″ touch screen replaces every button and knob.

## Parts

- Raspberry Pi 5, 4 GB
- Freenove 5″ IPS DSI touch panel, 800×480 (FNK0078A), with Freenove's [setup guide](https://github.com/Freenove/Freenove_Touchscreen_Monitor_for_Raspberry_Pi)
- A USB audio interface or DAC, such as the FiiO KA1 ([tested devices](/start-here/what-you-need/#tested-audio-interfaces))
- Official 27 W power supply

[What you need](/start-here/what-you-need/) has the full list. The controller and audio stick are the same as on the encoder build; there's no encoder or OLED.

## Connect the screen

1. Connect the panel's ribbon cable to the Pi's **CAM/DISP** connector (on a Pi 4, the **DISPLAY** connector). The panel doesn't use HDMI.
2. Plug the audio stick and your controller into the USB ports.
3. Mount it all on the Freenove stand, or in a SmartiPi Touch case.

The panel works without a driver on current Raspberry Pi OS. Reference units also set `dtoverlay=vc4-kms-dsi-7inch` in `/boot/firmware/config.txt`; check yours with `kmsprint | head`.

The layout is drawn for 800×480 landscape, and it sizes itself if your panel reports something else. Portrait panels aren't supported. To see what your panel reports:

```bash
fbset -s 2>/dev/null || cat /sys/class/graphics/fb0/virtual_size
```

## Set up the software

Follow [Build from source](/build/build-from-source/) up to step 4, then on the Pi:

```bash
cd ~/MPE-Module
git pull origin main
cp config/mpe.env.example config/mpe.env
echo 'MPE_UI_MODE=touch' >> config/mpe.env
./scripts/setup-touch-pi.sh
sudo reboot
```

`setup-touch-pi.sh` installs the screen's packages, its udev rule and its services. If you'd rather install the packages yourself:

```bash
sudo apt update
sudo apt install -y python3-pygame python3-rtmidi libsdl2-2.0-0 libsdl2-image-2.0-0 libsdl2-mixer-2.0-0 libsdl2-ttf-2.0-0
cd ~/MPE-Module
pip3 install --break-system-packages -r requirements.txt
```

After the reboot, the touch screen should start full screen. Check:

```bash
systemctl is-enabled touch-patch-browser patch-browser
systemctl status surge-xt-cli touch-patch-browser
journalctl -u touch-patch-browser -n 30
```

The screen draws with pygame straight to the display (SDL's KMS driver), so it needs no desktop.

## Let the screen restart services

The power menu and the audio settings need a few commands without a password. Run `sudo visudo` and add this line, with your username in place of `your-user`:

```text
your-user ALL=(ALL) NOPASSWD: /sbin/poweroff, /sbin/reboot, /bin/systemctl, /home/your-user/MPE-Module/scripts/set-audio-profile.sh, /home/your-user/MPE-Module/scripts/set-surge-audio.sh
```

`set-audio-profile.sh` is what the **Output mode** setting runs. `set-surge-audio.sh` is what **Buffer** and **Sample rate** run.

## Let the screen set its brightness

The brightness slider writes the Linux backlight in `/sys/class/backlight/` and remembers the percentage in `~/.patch_browser_brightness.json`. Without this rule, the slider may say **Brightness control unavailable**:

```bash
echo 'SUBSYSTEM=="backlight", RUN+="/bin/chmod 666 /sys/class/backlight/%k/brightness"' | \
  sudo tee /etc/udev/rules.d/99-backlight-permissions.rules
sudo udevadm control --reload-rules
sudo udevadm trigger
```

To test the backlight by hand:

```bash
ls /sys/class/backlight/
echo 128 | sudo tee /sys/class/backlight/*/brightness
```

On other panels, add `dtoverlay=rpi-backlight` to `config.txt` where it's supported. Some HDMI 5″ kits have no software backlight at all; the slider shows unavailable, and the panel's own control is the only one.

## Stop boot messages showing on the panel

Run this once on the Pi, then reboot:

```bash
sudo ./scripts/apply-dsi-cmdline.sh
```

It adds `console=serial0,115200 fbcon=map:0` to `/boot/firmware/cmdline.txt`, so kernel messages go to the serial port and the text console stays off the panel. It saves a dated backup of the file first.

By default it keeps `console=tty1`. Add `--strip-tty1` to remove that too, but only if you have a serial cable for recovery.

## If the screen stays black

```bash
ls /dev/fb* /dev/dri/*
journalctl -u touch-patch-browser -n 50
```

On Trixie and other recent Raspberry Pi OS releases, your panel may need its maker's overlay in `config.txt` (DSI), or HDMI timings there.

To try the interface in a window over SSH from a desktop session:

```bash
MPE_TOUCH_WINDOWED=1 ./scripts/start-touch-patch-browser.sh   # in a window
./scripts/start-touch-patch-browser.sh                       # full screen on the Pi
```

If touches are missed or drags fight the faders, the screen reads the panel's touch device directly (`/dev/input/event*`) rather than through SDL, which was unreliable on this panel. Set `MPE_TOUCH_EVDEV=0` to use SDL's touch input instead, for debugging.

## Which interface starts

Both interfaces' services are installed by `configure-pi-paths.sh`. `MPE_UI_MODE` in `/etc/mpe/mpe.env` decides which one starts:

| `MPE_UI_MODE` | Enabled | Disabled |
|---|---|---|
| `oled` (the default) | `patch-browser`, `boot-animation` | `touch-patch-browser` |
| `touch` | `touch-patch-browser`, `touch-boot-animation`, `mpe-shutdown-splash` | `patch-browser`, `boot-animation`, `shutdown-animation` |

To switch an existing Pi to touch, set `MPE_UI_MODE=touch` in `config/mpe.env`, then:

```bash
cd ~/MPE-Module
./scripts/configure-pi-paths.sh --local --force
systemctl is-enabled patch-browser touch-patch-browser
```

Only one interface should talk to Surge at a time.

## Start-up and shut-down screens

From power-on, `touch-boot-animation` shows the module's splash until the touch screen takes over, so the console never flashes up in between. The touch screen keeps a spinner up while it scans the patch library. `MPE_BOOT_SPLASH_SECONDS` sets how long the screen's own splash can last (default 3, at least 1.2).

When you confirm **Power…** › **Shut down** or **Restart**, `mpe-shutdown-splash` shows a splash until the power goes. Other services are given a time limit to stop, so one stuck service can't hold shutdown for minutes.

To see what slowed the last shutdown, run this after the next boot:

```bash
./scripts/shutdown-analyze-last.sh
```

It compares the `Stopping` and `Stopped` lines in the previous boot's journal with `/tmp/mpe-shutdown-splash.log`. [`docs/SHUTDOWN.md`](https://github.com/MitchSchwartz/MPE-Sound-Module/blob/main/docs/SHUTDOWN.md) has more.

## Record the screen for a demo

Filming the panel picks up glare, so record the screen itself. On the Pi, once:

```bash
sudo apt install -y ffmpeg
```

Then:

```bash
cd ~/MPE-Module
./scripts/record-screen.sh                       # saves ~/mpe-demo-<date>-<time>.mkv at 30 fps
./scripts/record-screen.sh ~/Videos/take.mkv 24  # your own path, 24 fps
```

Use the screen as usual, and press Ctrl+C to stop. Recording attaches to the running screen, so it doesn't restart. It records only what's drawn, not your finger.

Copy the file to your computer (in zsh, quote the remote part):

```bash
scp 'your-user@<hostname>:~/mpe-demo-*.mkv' ~/Videos/
ffmpeg -i in.mkv -c copy out.mp4    # if you need mp4
```

With the [`mpe` command](/reference/mpe-cli/) on your computer, `mpe record` and `mpe pull-videos` do the same.

## Settings for the touch screen

These go in `/etc/mpe/mpe.env`, the same file as the encoder build. [mpe.env settings](/reference/mpe-env/) lists them all.

| Setting | What it does |
|---|---|
| `MPE_UI_MODE` | `oled` or `touch`: which interface starts at boot |
| `MPE_BOOT_SPLASH_SECONDS` | Longest time the screen's own splash shows (default 3, at least 1.2) |
| `MPE_FAVORITES_NAME` | The Quick Select folder in your Surge patches |
| `MPE_TOUCH_WINDOWED` | `1` runs the screen in a window, for development |
| `MPE_TOUCH_EVDEV` | `0` uses SDL's touch input instead of reading the panel directly |
| `MPE_RACK_HOME` | On unless set to `0`. `0` gives release 1's layout: the Patch screen as home, the Looper icon in the navigator header, no Rack. Read when the screen starts |
