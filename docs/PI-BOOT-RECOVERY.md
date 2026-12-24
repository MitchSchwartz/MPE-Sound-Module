# Pi boot recovery (DSI / USB gadget / cmdline)

*Last updated: 2026-07-31 (America/Toronto)*

Use this when the SmartiPi panel stays on the **four raspberries** splash for several minutes, SSH never comes up, or boot loops after USB-host or DSI cmdline changes.

## Fastest path (no SD card edit)

1. **Power off** the Pi completely.
2. **Unplug the USB-C data cable** to the laptop/PC (gadget/peripheral mode). Leave power and normal USB-A devices (Roli, DAC) as they were.
3. Power on and wait ~90s, then try SSH:

   ```bash
   ssh -i ~/.ssh/surge_pi_key <pi-user>@<pi-ip>
   ```

4. If SSH works, temporarily return to analog audio until stable:

   ```bash
   sudo sed -i 's/^MPE_AUDIO_PROFILE=.*/MPE_AUDIO_PROFILE=standalone/' /etc/mpe/mpe.env
   sudo systemctl disable --now usb-audio-gadget.service
   sudo systemctl restart surge-xt-cli touch-patch-browser
   ```

## SD card rollback order (Pi still stuck)

Mount the **boot** partition on another machine (`/boot/firmware` on Pi OS Bookworm).

### Step 1 — cmdline (safest first)

File: **`cmdline.txt`** (same folder as `config.txt`).

- Restore from backup if present: `cmdline.txt.bak.*` (created by `apply-dsi-cmdline.sh`).
- Or manually:
  - Ensure **`console=tty1`** is present (single line, space-separated tokens).
  - Remove **`fbcon=map:9`** (it keeps all text off the panel; older installs have `map:0`), **`logo.nologo`**, extra **`console=serial0,115200`** if you do not need serial.

Reboot and test SSH.

### Step 2 — USB dwc2 peripheral overlay

File: **`config.txt`**.

Remove or comment:

```ini
dtoverlay=dwc2,dr_mode=peripheral
```

Reboot. This returns the USB-C port to **host** mode; USB-host audio profile will not work until you re-add the overlay (see [USB-AUDIO-HOST.md](USB-AUDIO-HOST.md)).

### Step 3 — disable boot splash unit (if userspace hangs)

Only after the kernel boots (SSH works) or from a chroot:

```bash
sudo systemctl disable touch-boot-animation.service
```

## Root causes we have seen

| Symptom | Likely cause |
|---------|----------------|
| Four raspberries, no SSH, USB-C tethered | `dr_mode=peripheral` + host PC connected during **early** boot |
| Kernel text flash then hang | Rare cmdline combos; keep `console=tty1` unless using `--strip-tty1` with serial recovery |
| SSH up, panel black | `touch-boot-animation` or DRM handoff — check `journalctl -u touch-boot-animation` |
| `pygame.error: kmsdrm not available`, touch-patch-browser restart loop | Stale pygame holding `/dev/dri/card*` — `prepare-dsi-display.sh` (ExecStartPre) stops boot splash and kills orphan holders; see below |

### kmsdrm crash loop (touch-patch-browser)

If `journalctl -u touch-patch-browser` shows repeated `kmsdrm not available` and high restart counters (~80+):

1. SSH in and stop the loop: `sudo systemctl stop touch-patch-browser touch-boot-animation`
2. Kill orphans: `pkill -f touch_patch_browser.py; pkill -f touch_boot_splash.py`
3. Pull latest and refresh units: `sudo ./scripts/configure-pi-paths.sh --local --force`
4. Start cleanly: `sudo systemctl start touch-boot-animation && sudo systemctl start touch-patch-browser`

`ExecStartPre=prepare-dsi-display.sh` requests cooperative handoff from `touch-boot-animation`, stops the unit if needed, clears stale pygame processes, and waits for DRM release before the browser opens kmsdrm.

## After recovery — safer re-apply

```bash
cd ~/MPE-Module
git pull
sudo ./scripts/apply-dsi-cmdline.sh          # keeps console=tty1; adds fbcon + quiet flags
sudo ./scripts/apply-dsi-cmdline.sh --strip-tty1   # only if serial console attached
```

For USB-host: add `dtoverlay=dwc2,dr_mode=peripheral`, reboot **with USB-C unplugged**, then plug the cable after `multi-user.target` is up.

## Slow shutdown diagnosis

If poweroff from the touch UI or `systemctl poweroff` takes more than ~30 s:

1. After the Pi comes back, run `./scripts/shutdown-analyze-last.sh` — it prints the **previous boot** stop timeline from journalctl and `/tmp/mpe-shutdown-splash.log`.
2. Look for a large gap between `Stopping` and `Stopped` on one unit (often `surge-xt-cli`). The shutdown splash unit should **not** appear in that list with a premature `Stopped` before power is cut.
3. Refresh units after pulling fixes: `sudo ./scripts/configure-pi-paths.sh --local --force && sudo systemctl daemon-reload`.

**GUI returned after tapping Shut down:** fixed by moving splash to `mpe-shutdown-splash.service` (Plymouth-like ordering) instead of an in-browser pygame hold loop. See [`SHUTDOWN.md`](SHUTDOWN.md).

See [TOUCH_PATCH_BROWSER.md](TOUCH_PATCH_BROWSER.md) §Shutdown timing for unit timeout values.
