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
- Freenove 5″ IPS DSI touch panel, 800×480 (FNK0078A)
- Creative Sound Blaster Play! 3 USB audio stick
- Official 27 W power supply

[What you need](/start-here/what-you-need/) has the full list.

## Connect the screen

1. Connect the panel's ribbon cable to the Pi's **CAM/DISP** connector (on a Pi 4, the **DISPLAY** connector). The panel doesn't use HDMI.
2. Plug the audio stick and your controller into the USB ports.
3. Mount it all on the Freenove stand, or in a SmartiPi Touch case.

The panel works without a driver on current Raspberry Pi OS. Reference units also set `dtoverlay=vc4-kms-dsi-7inch` in `/boot/firmware/config.txt`; check yours with `kmsprint | head`.

## Set up the software

Follow [Build from source](/build/build-from-source/) up to step 4, then on the Pi:

```bash
cd ~/MPE-Module
cp config/mpe.env.example config/mpe.env
echo 'MPE_UI_MODE=touch' >> config/mpe.env
./scripts/setup-touch-pi.sh
sudo reboot
```

After the reboot, the touch screen should start full screen.

## Let the screen restart services

The power menu and the audio settings need a few commands without a password. Run `sudo visudo` and add this line, with your username in place of `your-user`:

```text
your-user ALL=(ALL) NOPASSWD: /sbin/poweroff, /sbin/reboot, /bin/systemctl, /home/your-user/MPE-Module/scripts/set-audio-profile.sh, /home/your-user/MPE-Module/scripts/set-surge-audio.sh
```

## Let the screen set its brightness

Without this rule, the brightness slider may say it's unavailable:

```bash
echo 'SUBSYSTEM=="backlight", RUN+="/bin/chmod 666 /sys/class/backlight/%k/brightness"' | \
  sudo tee /etc/udev/rules.d/99-backlight-permissions.rules
sudo udevadm control --reload-rules
sudo udevadm trigger
```

## If the screen stays black

```bash
ls /dev/fb* /dev/dri/*
journalctl -u touch-patch-browser -n 50
```

To try the interface in a window over SSH from a desktop session, run `MPE_TOUCH_WINDOWED=1 ./scripts/start-touch-patch-browser.sh`.

The full setup notes, including the boot splash and screen recording, are in [`docs/TOUCH_PATCH_BROWSER.md`](https://github.com/MitchSchwartz/MPE-Sound-Module/blob/main/docs/TOUCH_PATCH_BROWSER.md).
