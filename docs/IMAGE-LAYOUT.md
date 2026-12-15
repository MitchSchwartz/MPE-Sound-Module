# A/B image layout: the shared contract

*Last updated: 2026-12-15 (America/Toronto)*

This is the one reference for the sealed release image. Every side of the A/B update system reads it:

- the release tooling (`scripts/image/seal-appliance.sh`, `scripts/image/make-release.sh`, `scripts/image/make-flash-image.sh`)
- the boot side (initramfs `boot=mpe`, the slot generator, the overlay root, the `/state` binds)
- the installer (`scripts/update/mpe_update.py install`) and the health check that comes later

If a value here and the code disagree, one of them is a bug. Change this file in the same commit as the code.

Shared values in code: `scripts/image/mpe_release.py` (partition table, `autoboot.txt`, cmdline, slot marker, manifest). Do not copy its constants; import or call it.

The boot side's own required lines live in `config/boot-mpe/cmdline.mpe` and `config/boot-mpe/config.txt.mpe`, installed to `/usr/share/mpe/boot/` by `install-initramfs.sh`. The release tooling reads them from the sealed root, so they have one copy.

## Partitions

GPT, 512-byte sectors, every partition aligned to 4 MiB. Partitions are found by PARTLABEL, never by number or PARTUUID.

| # | PARTLABEL | Filesystem | Size | Type GUID | Contents |
|---|---|---|---|---|---|
| 1 | `mpe-autoboot` | FAT16 | 64 MiB | Microsoft basic data | `autoboot.txt` only |
| 2 | `mpe-boot-a` | FAT32 | 256 MiB | Microsoft basic data | slot A firmware, kernel, DTBs, overlays, initramfs, `config.txt`, `cmdline.txt`, `mpe-device.txt`, `mpe-slot.json` |
| 3 | `mpe-boot-b` | FAT32 | 256 MiB | Microsoft basic data | slot B, same files |
| 4 | `mpe-system-a` | raw squashfs (zstd) | 4 GiB | Linux filesystem | slot A root |
| 5 | `mpe-system-b` | raw squashfs (zstd) | 4 GiB | Linux filesystem | slot B root |
| 6 | `mpe-state` | ext4, label `mpe-state` | 512 MiB in the image, grown on first boot | Linux filesystem | `/state` |

Offsets in the flash image: 4, 68, 324, 580, 4676 and 8772 MiB. Partition 6 ends at 9284 MiB.

Microsoft basic data is `EBD0A0A2-B9E5-4433-87C0-68B6B72699C7`. Linux filesystem is `0FC63DAF-8483-4772-8E79-3D69D8477DE4`.

`mpe-state` is always last, so it can grow into the rest of the card. Growing it (partition and filesystem, plus moving the backup GPT header to the end of a larger card) is the boot side's job on first boot. The release tooling only ships it at 512 MiB.

The smallest supported card is sold as 16 GB. `make-flash-image.sh` refuses a target under 15,000,000,000 bytes, which every 16 GB card exceeds.

A freshly flashed card has slot A populated and slot B empty: partitions 3 and 5 are all zeros, with no filesystem.

## autoboot.txt

Exactly 512 bytes, so a later writer can replace it in place in one sector. Content for "A is the default":

```
[all]
tryboot_a_b=1
boot_partition=2
[tryboot]
boot_partition=3
```

The rest of the 512 bytes is `#` comment lines, each ending in a newline, the last byte included. With B as the default the two numbers swap.

## cmdline.txt

Each boot partition's `cmdline.txt` is one line, generated, never edited by hand:

1. the image's `cmdline.txt.in` (shipped inside `boot.tar`)
2. then `boot=mpe mpe.slot=a mpe.system=PARTLABEL=mpe-system-a mpe.boot=PARTLABEL=mpe-boot-a` (`b` for slot B)
3. then the tokens of `/state/boot/cmdline.extra`, if that file exists, minus any `boot=`, `root=`, `init=` or `mpe.*` token. A later `boot=` would override `boot=mpe` and the initramfs would panic, so the generator drops them (with a warning) instead of passing them on.

`cmdline.txt.in` is the build device's `cmdline.txt` with these tokens removed: `root=`, `rootfstype=`, `init=`, `boot=`, any `mpe.*`, `systemd.run=`, `systemd.run_success_action=`, `systemd.unit=`. Removing `init=` also removes Raspberry Pi OS's first-boot hook (`init=/usr/lib/raspberrypi-sys-mods/firstboot`) and the old resize hook.

Two kinds of tokens are image content and always present in it:

- the appliance hygiene tokens: `irqaffinity=0,1 threadirqs video=HDMI-A-1:d video=HDMI-A-2:d`
- the boot side's tokens from `cmdline.mpe` (today `panic=10`). Each replaces a build-device token with the same key, so a `panic=0` on the build device does not survive.

There is no `root=`. The `boot=mpe` initramfs script finds the root through `mpe.system=`.

Optional, not written by the release tooling: `mpe.state=` names the state partition (default `PARTLABEL=mpe-state`).

## config.txt and mpe-device.txt

The image's `config.txt` ends with `include mpe-device.txt` under `[all]` (`scripts/lib/boot-fragment.sh`). `make-release.sh` adds the include if the build device's copy lacks it.

Just before that final `[all]` + include, `make-release.sh` inserts the lines of `config.txt.mpe` (today `dtparam=watchdog=on` and `auto_initramfs=1`, under their own `[all]`). Placed there, they come after anything in the build device's file that could override them.

`mpe-device.txt` is per-device, so it is not in `boot.tar`. The canonical copy is `/state/boot/mpe-device.txt`. The flash image copies the state template's `boot/mpe-device.txt` (the build device's fragment, the factory default) into `mpe-boot-a`. The installer copies `/state/boot/mpe-device.txt` into each new slot.

## mpe-slot.json

Written to each boot partition last, after every other file. A boot partition without it is not a bootable slot: the installer deletes it first when it starts rewriting a slot.

```json
{"slot": "a", "build": 202612141530, "version": "2026.12.14", "system_sha256": "<sha256 of system.squashfs>"}
```

`build` is an integer. `system_sha256` is the manifest's sha256 for `system.squashfs`, which is the hash of the squashfs bytes at the start of the slot's system partition (the rest of the partition is not hashed).

## Inside the system image (squashfs)

| Path | What |
|---|---|
| `/usr/lib/mpe/release.json` | release identity (below) |
| `/opt/mpe/MPE-Module` | the code, owned by root, no `.git`, Python precompiled, native binaries built |
| `/opt/mpe/surge` | Surge XT binary and resources |
| `/usr/share/mpe/state-template/` | factory defaults for `/state`, laid out like `/state` itself |
| `/usr/share/mpe/mpe.env.image` | the keys `configure-pi-paths.sh --env-only` owns, with the image's values |
| `/usr/share/doc/mpe/licenses/` | GPL payload (`scripts/install-license-payload.sh`) |
| `/state` | empty directory, the mount point |
| `/usr/share/mpe/boot/` | the boot side's `cmdline.mpe` and `config.txt.mpe` (above) |
| `/etc/fstab` | no root and no `/boot/firmware` line: the initramfs mounts the root, `/state` and its binds, and the running slot's boot partition on `/boot/firmware` read-only |

The `mpe-slot` generator mounts nothing. It only writes `/run/mpe/slot`.

Status files the boot side leaves under `/run/mpe/` (full list and meanings: `docs/BOOT-MPE.md`):

- `slot`: the running slot, `a` or `b`
- `state-status`: `mounted`, `mounted-unchecked` or `fallback`
- `state-fallback`: only on the tmpfs fallback, the reason (`missing`, `fsck-failed`, `mount-failed`)
- `boot.env`: the slot, the three devices, the `/state` status and the overlay path

Every bind target from `config/platform/state-binds.list` exists in the image as an empty directory (or, for a `file` entry, an empty file), so the bind has a mount point. Their build-time contents are excluded from the squashfs, dotfiles included. The seal step creates any target the build device lacked, and `make-release.sh` refuses a squashfs where a bind directory is missing or not empty.

Raspberry Pi OS's first-boot units are masked in the image (`FIRSTBOOT_UNITS` in `mpe_release.py`: `regenerate_ssh_host_keys.service` and the resize units). Host keys are made on `/state` by `mpe-state-hostkeys.service`, and `/state` is grown by `mpe-state-grow.service`. `systemd-machine-id-commit.service` is masked with them: `/etc/machine-id` is a bind from `/state`, so the unit takes it for a transient ID and fails at every boot, although the ID is already persistent. `make-release.sh` refuses a root where one of them is enabled and not masked.

Never in the squashfs: anything inside a home directory (the directories themselves stay, as mount points), SSH host keys, Tailscale state, NetworkManager profiles, `/var/log/*`, `/var/cache/apt/*`, `/tmp/*`, `/var/tmp/*`. `make-release.sh` refuses a root that still holds host keys, Tailscale state or network profiles: their presence means the root was not sealed.

### The build device's credentials

The build device is set up with Raspberry Pi Imager (trixie Lite: a cloud-init seed). The seed and what cloud-init made from it carry the builder's Wi-Fi passphrase, password hash and SSH keys. A release and a flash image never contain any of it:

- on the boot partition (never in `boot.tar`): `user-data`, `network-config`, `meta-data`, and the older `userconf.txt`, `firstrun.sh`, `wpa_supplicant.conf`, `ssh`, `ssh.txt`, in any letter case
- in the root: cloud-init's state (`/var/lib/cloud/*`), `/etc/netplan/*.yaml`, `/var/log/cloud-init*`, `/etc/wpa_supplicant/wpa_supplicant*.conf`, any `/etc/cloud/cloud.cfg.d/` file with a credential key (`passwd`, `password`, `chpasswd`, `ssh_authorized_keys`, `wifis`, ...)
- a password: every entry in `/etc/shadow`, `/etc/shadow-`, `/etc/gshadow` and `/etc/gshadow-` has `*` (or another lock-only value) as its password. The accounts stay.

cloud-init is off in the image: `/etc/cloud/cloud-init.disabled` exists. SSH on a flashed unit comes from `ssh.service`, host keys made on `/state`, and the key given to `make-flash-image.sh --authorized-keys`. Key login is the only login.

`seal-appliance.sh` step 13 removes and locks these. `make-release.sh` refuses a root or boot partition that still holds one, and `make-flash-image.sh` refuses a `boot.tar` that does. The one list is `mpe_release.py credentials`.

### release.json

```json
{
  "schema": 1,
  "version": "2026.12.14",
  "build": 202612141530,
  "git_sha": "<40-hex MPE-Module commit>",
  "platform": "pi5",
  "sealed_at": "2026-12-14T15:30:00Z",
  "surge": {"surge_arch": "a76", "surge_mcpu": "cortex-a76", "surge_commit": "253f8d86",
            "surge_version": "...", "surge_sha256": "...", "surge_provenance_sidecar": true}
}
```

`version` is CalVer (`YYYY.MM.DD`, optionally `.N`). `build` is a monotonic integer, the only field compared when deciding what is newer. `scripts/deployed-version.sh` reads `version` and `build` in image mode.

### The state template

`/usr/share/mpe/state-template/` mirrors `/state`: `home/<user>/`, `etc/mpe/mpe.env`, `etc/machine-id` (empty), `etc/hostname`, `etc/ssh/` (empty), `etc/NetworkManager/system-connections/` (empty), `var/lib/tailscale/` (empty), `var/lib/systemd/timesync/`, `var/lib/mpe/`, `boot/mpe-device.txt`. Ownership and modes are the real ones (the home is owned by the appliance user).

The home copy never holds `.ssh`, shell history, caches, user pip packages, `src/`, a Surge source tree, the personal library checkout, or user patches. `~/MPE-Module` and `~/surge` are symlinks to `/opt/mpe/...` for laptop tools that still use those paths.

The flash image seeds partition 6 from it. The boot side seeds a tmpfs `/state` from it when `/state` will not mount.

## Boot side entry point

The boot side ships `scripts/image/install-initramfs.sh` (root, idempotent): it installs the `boot=mpe` initramfs-tools script and hooks and the `mpe-slot` systemd generator, then runs `update-initramfs -u`. `seal-appliance.sh` runs it after the code has moved to `/opt`, and refuses to seal without it unless given `--skip-initramfs`. `make-release.sh` refuses a root without `/usr/share/mpe/boot/cmdline.mpe` and `config.txt.mpe`.

## The release (`.mpeu`)

A plain ustar file. Members, in this order:

1. `system.squashfs`
2. `boot.tar`: the boot partition's files plus `cmdline.txt.in`, without `cmdline.txt` and `mpe-device.txt`
3. `manifest.json`
4. `manifest.json.sig`: `gpg --detach-sign` of `manifest.json` (binary signature)

The two payloads come first, so their offsets do not depend on the manifest. The whole file stays under 2 GiB (GitHub's per-asset limit); `make-release.sh` refuses anything larger.

`manifest.json`:

```json
{
  "format": "mpeu-1",
  "version": "2026.12.14", "build": 202612141530, "git_sha": "...",
  "summary": "one or two sentences shown in the UI",
  "min_bootloader": null,
  "surge": { "...": "release.json's surge block" },
  "chunk_size": 33554432,
  "members": [
    {"name": "system.squashfs", "offset": 512, "size": 0, "sha256": "...", "chunks": ["...", "..."]},
    {"name": "boot.tar", "offset": 0, "size": 0, "sha256": "...", "chunks": ["..."]}
  ],
  "sources": [
    {"name": "mpe-2026.12.14.surge-source.tar.gz", "size": 0, "sha256": "..."},
    {"name": "mpe-2026.12.14.SOURCES.md", "size": 0, "sha256": "..."}
  ]
}
```

`offset` is where the member's bytes start in the `.mpeu`. `chunks` are the sha256 of consecutive `chunk_size` (32 MiB) pieces of the member, the last one shorter.

Release assets, all named `mpe-<version>.*`: the `.mpeu`, `manifest.json` and `.manifest.json.sig` (copies, so a check downloads a few KB), `surge-source.tar.gz` (Surge source at the built commit plus the build script), and `SOURCES.md` (the written source notice).

## Installing into the inactive slot

`scripts/update/mpe_update.py install SOURCE` writes a release into the slot that `/proc/cmdline`'s `mpe.slot=` does not name. SOURCE is the `.mpeu` URL (read with HTTP Range requests) or a file on a USB stick; both are read the same way, by offset into the container.

1. The manifest signature is checked with `gpgv` against `/usr/share/mpe/keys/*.gpg`, then `/state/mpe/update/trusted-keys/*.gpg` (the owner's own key). Neither verifying is refused unless `--allow-unsigned`.
2. The inactive boot partition's `mpe-slot.json` is deleted.
3. Each `chunk_size` piece of `system.squashfs`: what the partition holds at that offset is hashed and kept if it matches; otherwise the chunk is read from the source and written only if its hash matches. This is the resume: a restart rewrites only what is missing or wrong.
4. The member is read back from the partition and its sha256 checked.
5. The boot partition is formatted (`MPE-BOOT-A` / `MPE-BOOT-B`) and filled from `boot.tar`, plus `cmdline.txt` for the slot (with `/state/boot/cmdline.extra`) and `mpe-device.txt` (`/state/boot/mpe-device.txt`, else the running slot's copy). `mpe-slot.json` is written last.

It does not reboot or change `autoboot.txt`. Progress and the result are JSON lines on stdout; exit codes are the `EXIT_*` constants in the script.
