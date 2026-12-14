# The /state partition

*Last updated: 2026-12-14 (America/Toronto)*

The appliance keeps everything a user or a device would miss after an update on one ext4 filesystem mounted at `/state`. Today (phase 1 of the update plan) the root filesystem is still mutable and fstab bind-mounts the `/state` copies over the original paths. In the A/B image (phase 2) an initramfs does the same binds from the same list.

Design background: [`STORAGE-ROBUSTNESS.md`](STORAGE-ROBUSTNESS.md).

## What lives in /state

The list is [`config/platform/state-binds.list`](../config/platform/state-binds.list). Its header documents the format.

| On /state | Appears at | How |
|---|---|---|
| `home/<user>` | the appliance user's home | directory bind |
| `etc/mpe` | `/etc/mpe` (mpe.env and its backups) | directory bind |
| `etc/NetworkManager/system-connections` | Wi-Fi and wired profiles | directory bind |
| `var/lib/tailscale` | Tailscale node identity | directory bind |
| `var/lib/systemd/timesync` | last known clock | directory bind |
| `var/lib/mpe` | first-boot stamp | directory bind |
| `etc/ssh/ssh_host_*` | SSH host keys | sshd drop-in, no bind |
| `etc/machine-id`, `etc/hostname` | same paths | copied now, bound by the initramfs in phase 2 |
| `boot/mpe-device.txt` | `/boot/firmware/mpe-device.txt` | canonical copy of the per-device boot lines |
| `.mpe-state/seeded/` | | which entries have a verified copy |

The whole home directory moves, code checkouts included, because a directory bind hides everything underneath it. Moving code out of the home directory is phase 2.

machine-id and hostname are only copied in this phase. systemd reads both before it processes fstab, so an fstab bind would arrive too late.

`tests/test_state_partition.py` checks that every path in [`external-state-paths.list`](../config/platform/external-state-paths.list) falls under a bound target.

## Per-device boot lines

`config.txt` ends with one `include mpe-device.txt`, after an `[all]` so no earlier section filter makes it conditional. The lines that differ per device live in `mpe-device.txt` in the same directory, one marked block per feature:

- the USB gadget overlay, written by `scripts/apply-usb-gadget-config.sh` (`--remove` takes it out again)
- the DSI panel overlay, written by `scripts/apply-dsi-config.sh`

When `/state` is mounted, the scripts edit `/state/boot/mpe-device.txt` and copy it into the boot partition. Otherwise they edit the boot partition copy directly.

The first run of either script moves its existing lines out of `config.txt` into the fragment and leaves the rest of `config.txt` byte-identical, apart from the include line. A `.bak.*` copy of `config.txt` is kept alongside.

Some edits stay in `config.txt`, in place, because a later line cannot undo an earlier overlay:

- `apply-dsi-config.sh` comments out `display_auto_detect=1` and other active `dtoverlay=` lines. It no longer touches the gadget's `dwc2` line, which it used to switch off.
- `apply-usb-gadget-config.sh` comments out an active `dtoverlay=dwc2,dr_mode=host` line.

In the A/B image these become part of the image's own `config.txt`.

`scripts/lib/gadget-persist.sh` finds `dr_mode=peripheral` in either file. The fragment only counts when `config.txt` includes it.

## mpe.env ownership

`scripts/configure-pi-paths.sh --local --env-only` rewrites only the keys that script owns (paths, UI mode, audio profile, buffer sizes, DAC level) and carries every other key forward. It installs no units, compiles nothing and restarts nothing. The A/B installer will run it on the first boot of a new slot.

## Setting it up on a unit

Stop the MPE services first. A file that changes during the copy fails the verify, and that entry is left unbound until the next run.

On a spare partition:

```bash
sudo scripts/state/setup-state-partition.sh --device /dev/<partition> --dry-run
sudo scripts/state/setup-state-partition.sh --device /dev/<partition>
sudo reboot
```

With no spare partition, use an image file on the root filesystem. This is for rehearsal only: it is ext4 inside a file on ext4.

```bash
du -shx /home/<user>          # size the image at least twice this
sudo scripts/state/setup-state-partition.sh --image /var/lib/mpe-state.img --size 8G --dry-run
sudo scripts/state/setup-state-partition.sh --image /var/lib/mpe-state.img --size 8G
sudo reboot
```

The script refuses to format anything that already holds data unless you pass `--force-format`. It always refuses the root partition, the disk holding root, and anything mounted elsewhere. An existing `mpe-state` filesystem is reused, never reformatted.

Running it again changes nothing. Entries that appeared since the last run (say, Tailscale installed later) get copied and bound. An entry is never copied twice: after the reboot, `/state` is the live copy.

Check after the reboot:

```bash
findmnt /state
findmnt -R -o TARGET,SOURCE | grep /state
```

## Undo

```bash
sudo scripts/state/setup-state-partition.sh --undo
sudo reboot
```

This removes the `# BEGIN mpe-state` … `# END mpe-state` block from `/etc/fstab` and the sshd drop-in `/etc/ssh/sshd_config.d/mpe-state.conf`. The data on `/state` and the original directories stay where they are.

After the reboot the originals are live again, as they were when the script copied them. Anything changed since then exists only on `/state`. Copy it back by hand if you want it, for example with `rsync -aHAX` from a mounted `/state`.

## If /state fails to mount

The unit still boots to sound:

- Every fstab line has `nofail`, so the boot continues. A missing device is waited for 10 s at most.
- Every bind requires `/state`. When it is missing the binds fail and mount nothing, and the original directories show through.
- The empty `/state` mountpoint is immutable (`chattr +i`), so nothing can write a fake `/state/home/...` onto the bare root.
- No MPE unit names `/state`.
- sshd reads the same host keys from `/etc/ssh` as a fallback.

What you lose: settings changed since the copy. Changes made during such a boot go to the originals and are not merged back when `/state` returns.

To spot it: `findmnt /state` prints nothing, and `systemctl --failed` lists `state.mount` and the bind units.

If the filesystem hits an error while running, `errors=remount-ro` makes it read-only. Setting writes fail, the atomic JSON writers keep the previous file, and sound continues.

## Not yet

- `mpe-state-grow` (grow the partition on first boot) comes with the partitioned image in phase 2.
- The initramfs fallback (a tmpfs `/state` seeded from a template, plus a UI flag) is phase 2.
