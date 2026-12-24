# Booting the A/B image (`boot=mpe`)

*Last updated: 2026-12-14 (America/Toronto)*

Task 2.2 of the update plan. The image has two slots, each a boot partition and a read-only system partition, plus one `/state` partition shared by both. The partition layout is the contract in [`IMAGE-LAYOUT.md`](IMAGE-LAYOUT.md). The `/state` bind list is described in [`STATE-PARTITION.md`](STATE-PARTITION.md).

Nothing on this page has run on hardware yet. Everything below is built and tested in CI against fake trees. The [assumptions](#what-only-hardware-can-confirm) list says what still has to be checked on a Pi.

## What happens at boot

The firmware reads `autoboot.txt` and picks a boot partition (2 for slot a, 3 for slot b, or the `[tryboot]` one on a trial boot). It then loads that partition's kernel and initramfs. The slot's `cmdline.txt` carries:

```
boot=mpe mpe.slot=a mpe.system=PARTLABEL=mpe-system-a mpe.boot=PARTLABEL=mpe-boot-a panic=10 ...
```

`boot=mpe` makes initramfs-tools run [`config/initramfs/scripts/mpe`](../config/initramfs/scripts/mpe) instead of its usual `local` script. That script calls `mpe_boot_main` in [`mpe-functions`](../config/initramfs/scripts/mpe-functions), which does the following, in order:

1. **Reads the command line.** `mpe.slot` must be `a` or `b`. `mpe.system` and `mpe.boot` must be `PARTLABEL=`, `PARTUUID=` or `/dev/` specs, and a label must name this slot's partition. `mpe.state` is optional and defaults to `PARTLABEL=mpe-state`. Anything else stops the boot (see failures below).
2. **Finds the system partition.** It waits up to 30 s for it to appear. If two disks carry the same label (an MPE USB stick next to an MPE SD card), it keeps the one of the kind the firmware booted from, using `/proc/device-tree/chosen/bootloader/boot-mode` (1 SD, 4 USB, 6 NVMe). If that still leaves two, it refuses to guess. `/state` and `/boot/firmware` are then looked for on that same disk only.
3. **Builds the root.** The squashfs is mounted read-only at `/run/mpe-overlay/lower`, and a 256 MiB tmpfs at `/run/mpe-overlay/rw`. An overlay of the two becomes `/`. Writes outside `/state` land in the tmpfs and are gone at the next boot.
4. **Mounts `/state`.** It runs `e2fsck -p` first, with `broken_system_clock` set, because the Pi keeps no time across a power cut. Then it mounts with `noatime,errors=remount-ro,commit=5`.
5. **Sweeps stale temp files** from `/state/home`: `*.tmp`, `*.tmp.<pid>` and `.mpe_clock_*.json`. Nothing is running yet, so every one of them was left by a write that a power cut interrupted.
6. **Applies the bind list** from `/usr/share/mpe/state-binds.list` (a copy of `config/platform/state-binds.list`). The two `early` file binds (`/etc/machine-id`, `/etc/hostname`) go first, then the directory binds in list order. If a source is missing on `/state`, it is seeded from `/usr/share/mpe/state-template`, else from the image's copy at the target, else created empty. `machine-id` is the one exception: it is always created empty, so systemd generates this unit's own ID and writes it through the bind onto `/state`. SSH host keys are not bound: `/state/etc/ssh` is created, and `sshd_config.d/mpe-state.conf` lists `/state/etc/ssh` keys first, as in phase 1.
7. **Mounts `/boot/firmware`** read-only from `mpe.boot=`.
8. **Writes status** to `/run/mpe` (see below). `/init` then moves `/run` into the new root and starts systemd.

After that, systemd takes over:

- The **`mpe-slot` generator** reads `/proc/cmdline` and writes `/run/mpe/slot`.
- **`mpe-state-hostkeys.service`** creates any missing host key in `/state/etc/ssh` before sshd starts.
- **`mpe-state-grow.service`** runs once, on the first boot. It grows partition 6 to the end of the card and resizes the ext4 while it is mounted. It touches nothing else: it moves the GPT backup header to the real end of the card, then runs `sfdisk -N 6` with the same start, so the type, UUID and name stay. It never shrinks the partition. On success it writes `/state/.mpe-state/grown`, and later boots skip the unit.
- The **journal** is in RAM only: `Storage=volatile`, `RuntimeMaxUse=64M`.
- The **hardware watchdog** is armed by systemd (`RuntimeWatchdogSec=15`) when `config.txt` has `dtparam=watchdog=on`.

## Failure behaviour

| What fails | What happens |
|---|---|
| Bad `mpe.*` command line, no system partition after 30 s, two candidates the boot mode cannot separate, squashfs or overlay will not mount | `panic`. With `panic=10` the board reboots after 10 s. On a trial boot the firmware then returns to the committed slot. On the committed slot it reboots again, so there is no recovery shell. |
| No `mpe-state` partition on the boot disk | `/state` becomes a tmpfs seeded from the factory template. `/run/mpe/state-fallback` holds `missing`. The unit boots to sound with factory settings, and nothing is saved. |
| `e2fsck -p` leaves errors uncorrected (exit status has bit 4 set) | Same tmpfs fallback, with the reason `fsck-failed`. The partition is **not** mounted, so its data stays as it was for recovery. |
| e2fsck cannot run at all (exit 8 and up without bit 4, or 126/127) | It mounts anyway, and ext4 replays its journal. `/run/mpe/state-status` holds `mounted-unchecked`. |
| The ext4 mount fails | Tmpfs fallback, with the reason `mount-failed`. |
| One bind fails | That target keeps the image's copy. The boot carries on, and the failure is logged in `/run/mpe/boot.log`. |
| `/boot/firmware` not found or will not mount | Logged; the boot carries on. Nothing the audio stack needs is there. |
| A trial boot falls into emergency or rescue mode | A drop-in on both units runs `/usr/lib/mpe/reboot-if-trial` first. When `/proc/device-tree/chosen/bootloader/tryboot` reads 1, it reboots, and the firmware brings up the committed slot. Add `mpe.noreboot` to the command line to keep the shell during development. On a non-trial boot, or when the property cannot be read, it does nothing. |
| PID 1 hangs | The watchdog resets the board within 15 s. |

The MPE units already start without `/state`: phase 1 made every `WorkingDirectory=` `-`-prefixed.

## Inspecting a running unit

```bash
cat /run/mpe/slot                      # a or b (absent: not a boot=mpe boot, or a bad cmdline)
cat /run/mpe/boot.env                  # slot, the three devices, /state status, overlay path
cat /run/mpe/state-status              # mounted | mounted-unchecked | fallback
cat /run/mpe/state-fallback            # only on fallback: missing | fsck-failed | mount-failed
cat /run/mpe/boot.log                  # what the initramfs did, step by step
cat /run/mpe/state-fsck.log            # e2fsck's output
cat /run/mpe/binds.plan                # the bind operations it planned

findmnt /                              # overlay
findmnt /run/mpe-overlay/lower         # squashfs from mpe-system-<slot>
findmnt /state /boot/firmware
findmnt -o TARGET,SOURCE | grep state  # the binds

/usr/lib/mpe/overlay-audit             # every file written outside /state this boot
/usr/lib/mpe/overlay-audit --check     # exit 1 if there is any (for gates and reports)
/usr/lib/mpe/reboot-if-trial --decide  # what it would do in emergency mode, and why

od -An -tu1 /proc/device-tree/chosen/bootloader/tryboot     # 0 0 0 1 on a trial boot
od -An -tu1 /proc/device-tree/chosen/bootloader/boot-mode   # 0 0 0 1 SD, 0 0 0 4 USB
```

`/run/mpe-overlay` sits outside `/run/mpe` on purpose. Units with `RuntimeDirectory=mpe` chown `/run/mpe` to the appliance user, recursively, and the overlay's upper directory must never be chowned.

## Files

| Repo | Installed as |
|---|---|
| `config/initramfs/hooks/mpe` | `/etc/initramfs-tools/hooks/mpe` |
| `config/initramfs/scripts/mpe` | `/etc/initramfs-tools/scripts/mpe` |
| `config/initramfs/scripts/mpe-functions` | `/etc/initramfs-tools/scripts/mpe-functions` and `/usr/lib/mpe/boot-functions.sh` |
| `config/initramfs/e2fsck.conf` | `/usr/share/mpe/initramfs/e2fsck.conf` (the hook puts it in the initramfs as `/etc/e2fsck.conf`) |
| `config/platform/state-binds.list` | `/usr/share/mpe/state-binds.list` |
| `scripts/state/mpe-slot-generator.sh` | `/usr/lib/systemd/system-generators/mpe-slot` |
| `scripts/state/reboot-if-trial.sh` | `/usr/lib/mpe/reboot-if-trial` |
| `scripts/state/overlay-audit.sh` | `/usr/lib/mpe/overlay-audit` |
| `scripts/state/mpe_state_grow.py` | `/usr/lib/mpe/mpe-state-grow` |
| `config/boot-mpe/*.service` | `/usr/lib/systemd/system/`, enabled for `multi-user.target` |
| `config/boot-mpe/reboot-if-trial.conf` | `emergency.service.d/` and `rescue.service.d/` drop-ins |
| `config/boot-mpe/journald-mpe.conf`, `system-watchdog.conf` | `journald.conf.d/mpe-volatile.conf`, `system.conf.d/mpe-watchdog.conf` |
| `config/boot-mpe/config.txt.mpe`, `cmdline.mpe` | `/usr/share/mpe/boot/`: lines the release tooling must put in each slot's `config.txt` and `cmdline.txt` |

`scripts/state/install-boot-mpe.sh` installs all of them. It also writes the sshd drop-in, and it removes the `/` and `/boot/firmware` lines from `/etc/fstab`, because the initramfs mounts both. The seal step calls it through `scripts/image/install-initramfs.sh`, the entry point named in `IMAGE-LAYOUT.md`, which adds `--update-initramfs`. `install-boot-mpe.sh --root DIR --dry-run` shows what it would do to a tree.

### What the image must provide (for the seal and release tooling)

- Empty mount points in the squashfs: `/state`, `/boot/firmware`, `/proc`, `/sys`, `/dev`, `/run`. They can be created in the overlay instead, but then they show up in the audit as directories.
- `MPE_PI_USER=` in `/usr/share/mpe/mpe.env.image`. Without it, the home bind is skipped.
- `/usr/share/mpe/state-template` laid out like `/state` (`home/<user>/...`, `etc/mpe/...`), with ownership preserved. Missing entries are seeded from the image instead.
- `/etc/machine-id` empty or absent, and no `/etc/ssh/ssh_host_*`.
- Each slot's `cmdline.txt`: the `boot=mpe` tokens plus `panic=10` and `fbcon=map:9`. No `root=`, and no `init=` first-boot or resize hook from Raspberry Pi OS.
- Each slot's `config.txt`: `dtparam=watchdog=on` and `auto_initramfs=1`.

## What only hardware can confirm

- The Pi 5 kernel has squashfs (zstd), overlay, ext4 and vfat, as modules the hook can add or built in.
- `blkid -t PARTLABEL=... -o device` in the initramfs lists every matching partition, on both SD and USB.
- `/proc/device-tree/chosen/bootloader/tryboot` and `boot-mode` exist and read as documented (4-byte big-endian; 1 on a trial boot; 1 for SD, 4 for USB).
- The tryboot flag does not survive a reboot from emergency mode, so the reboot lands in the committed slot.
- `panic=10` reboots out of an initramfs panic on the Pi 5.
- `dtparam=watchdog=on` exposes `/dev/watchdog0` and systemd accepts 15 s.
- The mounts made under the initramfs's `/run` move with `/run` into the new root.
- systemd starts cleanly on an overlay root with no `/` in fstab, and `systemd-remount-fs` does not fail.
- The generator may write `/run/mpe/slot` (generators run with `/run` writable).
- Online `resize2fs` from 512 MiB to the card size completes, and how long it takes.
- How long the stale-file sweep takes over a full home directory.
- Whether Raspberry Pi OS's own `regenerate_ssh_host_keys` or `rpi-resize` units are present and enabled in the image. They must be off.
- `e2fsck` with `broken_system_clock` passes a clean `/state` after a power cut with the clock behind.

## Hardware rehearsal (Pi 5, USB stick, once a flash image exists)

Use the stick, never the owner's SD card. Unplug any other MPE-labelled disk except where a step asks for one. Take `<dev>` from `lsblk` on the laptop, and check it twice before writing.

1. Flash the image (task 2.3) to the stick, boot the Pi 5 from it with the SD card removed, and wait for sound.
2. Check the layout and the root:
   - `cat /run/mpe/slot` gives `a`; `cat /run/mpe/state-status` gives `mounted`
   - `findmnt /` shows overlay; `findmnt /run/mpe-overlay/lower` shows squashfs from `mpe-system-a`
   - `findmnt /state` shows `mpe-state`; `findmnt /boot/firmware` shows `mpe-boot-a`, ro
   - `findmnt /etc/machine-id /etc/hostname /etc/mpe /home/<user>` shows binds from `/state`
3. Check first-boot work:
   - `systemctl status mpe-state-grow` shows success; `lsblk` shows partition 6 filling the stick
   - `sudo sfdisk -d /dev/<dev>` shows partitions 1-5 byte-for-byte as flashed
   - `ls /state/etc/ssh` lists the keys; `ssh-keyscan` from the laptop matches them after a reboot
   - `cat /etc/machine-id` is non-empty and the same after a reboot
4. Check the overlay is volatile: `sudo touch /usr/mpe-volatile-test`, reboot, and the file is gone. Then play for an hour and run `/usr/lib/mpe/overlay-audit`. Record every line; each one is a write that is lost at reboot.
5. Check the watchdog: `journalctl -b | grep -i watchdog` shows a 15 s hardware timeout.
6. Check the fallback: power off, take the stick to the laptop, and change the PARTLABEL of partition 6 (`sudo sfdisk --part-label /dev/<dev> 6 x`). Boot. It must reach sound, and `/run/mpe/state-fallback` must say `missing`. Restore the label afterwards.
7. Check the stale-file sweep: create `~/.x.json.ab12.tmp`, cut the power, boot, and the file is gone.
8. Check the trial reboot (needs slot b populated, task 3.x, or a copy of slot a's files into partition 3 with its `cmdline.txt` edited to slot b):
   - add `systemd.unit=emergency.target` to slot b's `cmdline.txt` only
   - `sudo reboot "0 tryboot"`
   - the board comes up in slot b, reboots by itself, and lands in slot a; `cat /run/mpe/slot` gives `a`
   - repeat with `mpe.noreboot` added: it stays in emergency mode
9. Check the panic path: corrupt slot b's `mpe.system=` (for example `PARTLABEL=mpe-system-x`), trial-boot it, and it returns to slot a within about a minute.
10. Check the two-disk case: boot from SD with the stick plugged in, both flashed. `cat /run/mpe/boot.env` must name `mmcblk0` devices only.
