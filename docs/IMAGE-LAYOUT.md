# A/B image layout: the shared contract

*Last updated: 2026-12-15 (America/Toronto)*

This is the one reference for the sealed release image. Every side of the A/B update system reads it:

- the release tooling (`scripts/image/seal-appliance.sh`, `scripts/image/make-release.sh`, `scripts/image/sign-release.sh`, `scripts/image/make-flash-image.sh`)
- the boot side (initramfs `boot=mpe`, the slot generator, the overlay root, the `/state` binds)
- the installer (`scripts/update/mpe_update.py install`) and the trial boot (`scripts/update/mpe_trial.py`, `mpe-update-health.sh`, `autoboot_writer.py`)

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
- the boot side's tokens from `cmdline.mpe` (today `panic=10` and `fbcon=map:9`). Each replaces a build-device token with the same key, so a `panic=0` on the build device does not survive.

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

Raspberry Pi OS's first-boot units are masked in the image (`FIRSTBOOT_UNITS` in `mpe_release.py`: `regenerate_ssh_host_keys.service` and the resize units). Host keys are made on `/state` by `mpe-state-hostkeys.service`, and `/state` is grown by `mpe-state-grow.service`. `systemd-machine-id-commit.service` is masked with them: `/etc/machine-id` is a bind from `/state`, so the unit takes it for a transient ID and fails at every boot, although the ID is already persistent. `userconfig.service` (Pi OS's first-boot username prompt) is masked too: an image built offline never meets Imager, which used to switch it off. `make-release.sh` refuses a root where one of them is enabled and not masked.

Never in the squashfs: anything inside a home directory (the directories themselves stay, as mount points), SSH host keys, Tailscale state, NetworkManager profiles, `/var/log/*`, `/var/cache/apt/*`, `/tmp/*`, `/var/tmp/*`. `make-release.sh` refuses a root that still holds host keys, Tailscale state or network profiles: their presence means the root was not sealed.

### The build device's credentials

The build device is set up with Raspberry Pi Imager (trixie Lite: a cloud-init seed). The seed and what cloud-init made from it carry the builder's Wi-Fi passphrase, password hash and SSH keys. A release and a flash image never contain any of it:

- on the boot partition (never in `boot.tar`): `user-data`, `network-config`, `meta-data`, and the older `userconf.txt`, `firstrun.sh`, `wpa_supplicant.conf`, `ssh`, `ssh.txt`, in any letter case
- in the root: cloud-init's state (`/var/lib/cloud/*`), `/etc/netplan/*.yaml`, `/var/log/cloud-init*`, `/etc/wpa_supplicant/wpa_supplicant*.conf`, any `/etc/cloud/cloud.cfg.d/` file with a credential key (`passwd`, `password`, `chpasswd`, `ssh_authorized_keys`, `wifis`, ...)
- runtime state the build device wrote while it ran, which names its network and board and would be shared by every unit: everything in `/var/lib/NetworkManager/` (DHCP leases, the access points it saw), `/var/lib/bluetooth/` (folders named by the board's address), `/var/lib/systemd/rfkill/` and `/var/lib/systemd/backlight/`, plus `/var/lib/systemd/random-seed` and the swap file `/var/swap`. The state template also leaves out the build device's logs (`~/.mpe/state/logs/`).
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
  "built_by": "offline",
  "base_image_sha256": "<64-hex sha256 of the pinned Raspberry Pi OS .img.xz>",
  "package_list_sha256": "<64-hex sha256 of /usr/lib/mpe/packages.txt>",
  "sealed_at": "2026-12-14T15:30:00Z",
  "surge": {"surge_arch": "a76", "surge_mcpu": "cortex-a76", "surge_commit": "253f8d86",
            "surge_version": "...", "surge_sha256": "...", "surge_provenance_sidecar": true}
}
```

`version` is CalVer (`YYYY.MM.DD`, optionally `.N`). `build` is a monotonic integer, the only field compared when deciding what is newer. `scripts/deployed-version.sh` reads `version` and `build` in image mode.

How the root was built:

- `built_by` is `offline` when the seal ran under `MPE_OFFLINE_BUILD=1` (the root was built from the pinned image without booting it), otherwise `device`.
- `base_image_sha256` is the sha256 of the base image's `.img.xz`, given to the seal by the build (`--base-image-sha256` or `MPE_BASE_IMAGE_SHA256`). Required offline, refused on a device build, so a device build records `""`.
- `package_list_sha256` is the sha256 of `/usr/lib/mpe/packages.txt`, which the seal writes after its purge: `mpe_release.py package-list`, one installed package per line, `package<TAB>architecture<TAB>version<TAB>status`, sorted. The fields are explicit because `dpkg-query -W`'s default qualifies a foreign-architecture package (`:arm64` read on an amd64 laptop).

`make-release.sh` and `sign-release.sh` refuse a root (`mpe_release.py identity`) where:

- `built_by` is missing or not `offline`: a root captured from a booted device cannot become a release
- `base_image_sha256` is not the `sha256=` of `config/platform/base-image.<platform>` read with `git show <git_sha>:...` from the repository the tool runs in, never from a file the root carries
- `packages.txt` does not match `package_list_sha256`, or does not match the root's dpkg database (`dpkg-query --admindir`, when the host has dpkg-query)

`config/platform/base-image.pi5` holds `#` comments, one `url=` line (the `https://` URL of the `.img.xz`) and one `sha256=` line (64 lowercase hex, as published beside the image). `mpe_release.py base-pin FILE` checks it and prints the sha.

### The allowlist guard

Before the leak scan, `make-release.sh` checks every directory, file and symlink in the root, over the same set the squashfs will hold (the same exclusions), with `mpe_release.py allowlist`. Each must be:

- in the base image's recorded list (`--base-list`, made by `mpe_release.py base-list --root` on the pinned image before the build: one root-relative path per line)
- listed by a Debian package (`/var/lib/dpkg/info/*.list`, the diverted names in `/var/lib/dpkg/diversions`, a merged-`/usr` alias), or a directory above one of those
- under a path only the build writes: `/opt/mpe`, `/usr/share/mpe`, `/usr/lib/mpe`, `/usr/share/doc/mpe`, `/usr/local/lib/python3*/{dist,site}-packages`, `/home/pi` (`BUILD_OWNED`), or a directory above one
- named exactly in `config/image/allowed-paths.txt`, or generated from `config/`: each `config/*.service` in `/etc/systemd/system/`, each `config/boot-mpe/*.service` in `/usr/lib/systemd/system/`, the `.wants`/`.requires` link of each `[Install]` target, each `config/*.rules` in `/etc/udev/rules.d/`, the `FIRSTBOOT_UNITS` masks, and each bind mount point in `state-binds.list`
- matched by a glob in `config/image/allowed-generated.txt`: files package scripts and Python generate at install time. Each line is `GLOB  # reason`; a line without a reason is refused. `*` and `?` stay within one path component (a leading dot included), and `**` as a whole component matches zero or more components, so `DIR/**` is `DIR` and everything under it.

Anything else stops the release, one line per path: `/var/lib/foo/state (file): not from the base image, a package, the build or the allowlist`. An empty directory counts, so `/var/lib/bluetooth/<address>/` is caught even with nothing in it. The guard checks which paths exist; their contents are the leak scan's.

The base list goes out with the release (`mpe-<version>.base-files.txt`, hashed in the signed manifest), so the laptop runs the same guard. The credential list above stays as a second line.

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
    {"name": "mpe-2026.12.14.SOURCES.md", "size": 0, "sha256": "..."},
    {"name": "mpe-2026.12.14.packages.txt", "size": 0, "sha256": "..."},
    {"name": "mpe-2026.12.14.base-files.txt", "size": 0, "sha256": "..."}
  ]
}
```

`offset` is where the member's bytes start in the `.mpeu`. `chunks` are the sha256 of consecutive `chunk_size` (32 MiB) pieces of the member, the last one shorter.

Release assets, all named `mpe-<version>.*`: the `.mpeu`, `manifest.json` and `.manifest.json.sig` (copies, so a check downloads a few KB), `surge-source.tar.gz` (Surge source at the built commit plus the build script), `SOURCES.md` (the written source notice), `packages.txt` (the installed packages, so a rebuild can be compared) and `base-files.txt` (the base image's path list the allowlist used).

### Building the root offline

A release root is never captured from a booted Pi. `scripts/image/build-image.sh --version V --platform pi5 --surge-bin FILE` builds it as root on an arm64 host, from the image `config/platform/base-image.pi5` pins, without booting it:

1. It downloads the pinned `.img.xz`, checks its sha256, decompresses it and records the base path list.
2. It loop-mounts the root and boot partitions and runs the installs in a chroot under `MPE_OFFLINE_BUILD=1` (`scripts/lib/offline-build.sh`).
3. It runs `mpe_release.py credentials --root` before the seal and refuses any runtime state.
4. It seals in the chroot and removes its own traces: `resolv.conf` back to the base image's, no `policy-rc.d`, no qemu helper.
5. It checks that both initramfs images carry the `mpe` boot script, unmounts, and runs `make-release.sh --no-sign`.

The runtime state the base image itself ships (`NetworkManager.state`, the rfkill files) is listed in the build log and removed before the install. A trap unmounts everything and detaches the loop devices on any exit.

`.github/workflows/image-build.yml` runs it on GitHub's `ubuntu-24.04-arm` runner, with the Surge binary from `surge-build.yml`. It starts on a pushed tag `image-<version>` or by hand (`workflow_dispatch`). It uploads the parts as the artifact `mpe-<version>-parts`, with a build attestation for each file.

### Signing, split between the build and the laptop

The release key never leaves the laptop, so the build signs nothing.

1. The build (CI) runs `make-release.sh --no-sign`. It makes every check above and writes the loose parts, `mpe-<version>.` + `system.squashfs`, `boot.tar`, `manifest.json`, `surge-source.tar.gz`, `SOURCES.md`, `packages.txt` and `base-files.txt`. It writes no signature and no `.mpeu`: the container always holds a signature (`read_container` requires all four members).
2. On the laptop, `sign-release.sh DIR --key KEYID --channel beta|stable [--denylist FILE] [--attest-repo OWNER/REPO]`:
   - checks each part's build attestation with `gh attestation verify` when `--attest-repo` is given, and says plainly that it did not when it is not
   - checks every part against `manifest.json` (`mpe_release.py check-parts`: sizes, sha256, chunk hashes, and the offsets the container will give the payloads)
   - unpacks the squashfs and `boot.tar`, and runs again, on the laptop: the release identity (with the pin from the laptop's own repository, and the manifest naming the same release), the credential check, the allowlist guard with the release's base list, and the leak scan with the private denylist
   - signs `manifest.json` and packs the `.mpeu` with `mpe_release.py pack` in the member order above, then verifies it
3. Publishing stays a manual `gh release create`, printed by `sign-release.sh`: `--channel beta` adds `--prerelease` (a GitHub pre-release, seen only by units with beta updates on), `--channel stable` publishes a normal release. The channel has no default.

The release public keys are `config/image/keys/*.gpg` (binary exports, no email in the user ID). `build-image.sh` and `seal-appliance.sh` copy them to `/usr/share/mpe/keys/`.

`make-release.sh` without `--no-sign` still does all of it in one run, signing with `--key`.

## Installing into the inactive slot

`scripts/update/mpe_update.py install SOURCE` writes a release into the slot that `/proc/cmdline`'s `mpe.slot=` does not name. SOURCE is the `.mpeu` URL (read with HTTP Range requests) or a file on a USB stick; both are read the same way, by offset into the container.

1. The manifest signature is checked with `gpgv` against `/usr/share/mpe/keys/*.gpg`, then `/state/mpe/update/trusted-keys/*.gpg` (the owner's own key). Neither verifying is refused unless `--allow-unsigned`.
2. The inactive boot partition's `mpe-slot.json` is deleted.
3. Each `chunk_size` piece of `system.squashfs`: what the partition holds at that offset is hashed and kept if it matches; otherwise the chunk is read from the source and written only if its hash matches. This is the resume: a restart rewrites only what is missing or wrong.
4. The member is read back from the partition and its sha256 checked.
5. The boot partition is formatted (`MPE-BOOT-A` / `MPE-BOOT-B`) and filled from `boot.tar`, plus `cmdline.txt` for the slot (with `/state/boot/cmdline.extra`) and `mpe-device.txt` (`/state/boot/mpe-device.txt`, else the running slot's copy). `mpe-slot.json` is written last.

A URL install rides out a network outage: a read that fails for a network reason (or a 5xx, 408 or 429) is retried, with pauses growing to 15 s, until the connection has been down for 30 minutes (`--net-wait`). The outage is reported as a `network` event, `waiting` then `back`. Past that, it fails, and the next request resumes. It does not reboot or change `autoboot.txt`. Progress and the result are JSON lines on stdout; exit codes are the `EXIT_*` constants in the script.

## Trial boot, commit and rollback

`scripts/update/mpe_trial.py` runs the update after the slot is written; `scripts/update/autoboot_writer.py` rewrites `autoboot.txt`; `scripts/update/mpe-update-health.sh` is the health check. Three units carry them:

| Unit | When | What |
|---|---|---|
| `mpe-update-install.service` | started by the UI (`sudo -n systemctl start --no-block mpe-update-install.service`), never at boot | `mpe_trial.py start` |
| `mpe-update-rollback-restore.service` | every boot while `pending.json` exists, `Before=` every unit in `config/` | `mpe_trial.py boot` |
| `mpe-update-health.service` | every boot while `pending.json` exists, after `multi-user.target` and `touch-patch-browser` | `mpe-update-health.sh`; `ExecStopPost` rolls back a trial the check left open |

The two boot units have `ConditionPathExists=/state/mpe/update/pending.json`, so on any other boot they are skipped without starting a process.

### Files

All under `/state/mpe/update/`:

- `pending.json`: `{"from_slot", "to_slot", "build", "started"}` while an update is open. The steps add `tryboot_at` (the trial reboot was issued), `trial_seen` (the trial slot reached userspace) and `commit_started` (the commit began).
- `last-result.json`: `{"result": "ok", "build"}`, or `{"result": "rolled_back", "build", "reason", "check"}`, plus `"restored"` once the old slot put the settings back. The UI shows `Rolled back: <reason>`. A result whose `build` is not `pending.json`'s belongs to an earlier update and is ignored.
- `pre-<build>/`: the settings snapshot, `manifest.json` plus copies.
- `trial-<build>.log`: the trial boot's last 500 journal lines, written when the health check fails.
- `test-fail`: if present, the next health check fails at once (and removes the file). `MPE_UPDATE_TEST_FAIL=1` in `/etc/mpe/mpe.env` does the same every time. For the hardware rehearsal.

The UI's request is `/run/mpe/update-request.json`, in one of two forms:

- `{"action": "start", "source": "<URL or file>", "build": <int>, "manifest_sha256": "<64 hex>"}`. A missing `action` means `start`. `start` reads the release's manifest first and exits 15 (`EXIT_MISMATCH`) when its build or sha256 is not the one named, before anything is written. `build` and `manifest_sha256` are optional: leaving one out skips that comparison.
- `{"action": "finish"}`: runs `mpe_trial.py finish` for an interrupted install.

An unsigned release is never accepted through the request, which has no field for it. `--allow-unsigned` comes only from `/state/mpe/update/settings.json` (`"allow_unsigned": true`), which must be owned by root and not writable by group or others, otherwise it counts as off.

Two more files in `/run/mpe`, which belongs to the appliance user. Root never creates the directory: if it is missing the writes are skipped and the step carries on.

- `update-progress.json`, written by `start` and `finish`: `{"schema": 1, "state", "source": "online"|"usb", "version", "build", "chunk", "of", "restart_at", "error", "updated"}`. `state` moves `preparing`, `downloading` (`reading` from USB), `waiting-network`, `verifying`, `writing-boot`, `restarting` (with `restart_at`, epoch seconds), and can end `cancelled` or `failed` (`error` is `{"code", "message"}`, the exit code of the step that failed). Written through a temp file and `os.replace`, at most once a second plus on every state change.
- `update-cancel`: created by the UI during the countdown. `start` and `finish` wait `MPE_UPDATE_RESTART_DELAY_S` seconds (default 10) before the trial reboot, checking for it every 0.25 s. If it appears the file is removed, no trial reboot is issued, `pending.json` stays without `tryboot_at` (so `decide` says `interrupted`) and `finish` resumes without reinstalling. Any such file left over from earlier is removed when `start` begins.

### Sequence

1. **Start** (`mpe_trial.py start`). Refuses on a trial boot. Checks USB (below; the disk holding a USB source file is left out of this first check only, the check before the reboot leaves nothing out). Snapshots the settings to `pre-<build>/`: the home-relative `.patch_browser_*` files of `config/platform/external-state-paths.list` (regular files only, so not the `*_backups` folders; not Surge user data, libraries or looper clips), all of `/etc/mpe`, and all of `/state/boot`. Runs `install` (above). Writes `pending.json`, deletes the previous `last-result.json`, counts down (`update-cancel`, above), then reboots with `systemctl --reboot-argument="0 tryboot" reboot`. If the install fails, the snapshot is deleted and nothing else is written.
2. **Trial boot.** The firmware boots the `[tryboot]` partition once. `mpe-update-rollback-restore` adds `trial_seen`.
3. **Health check.** First the slot identity, once: `mpe.slot` on `/proc/cmdline` is `to_slot`, the `tryboot` property is 1, and `/usr/lib/mpe/release.json`'s `build` is `pending.json`'s. A mismatch rolls back at once. Then the checks are sampled every 2 s until all pass in one round or 180 s run out: the test hook, Surge (the restart bench's `mpe_surge_on_jack_graph` and UDP port 53280 bound), audio (`mpe_meter_assert_live` with `wired=1`, `surge_playback=1`, and `updated` advancing; no note is played), the patch browser (`/run/mpe/browser-ready`, written once by the browser after its first frame and once no last-patch restore is pending, and `NRestarts=0`), `/state` (`state-status` is `mounted` or `mounted-unchecked`, and a file can be written), and the units (`scripts/lib/units-health.sh`, judged against boot time).
4. **Commit** (all pass). `commit_started` is recorded, then `autoboot.txt` is rewritten so `boot_partition` is the new slot's and `[tryboot]` the old one's. Then `last-result.json` `{"result": "ok"}` is written and the snapshot and `pending.json` are deleted. The board keeps running; the next boot is a normal boot of the new slot.
5. **Rollback** (a check still failing at the deadline, or identity). `last-result.json` gets the reason and the failing check, the journal goes to `trial-<build>.log`, and the board reboots plainly (`systemctl reboot`) into the old slot.
6. **Restore**, on the old slot, before any MPE service. The snapshot is copied back (each file through a temp file and a rename, with its mode and owner; a listed settings file that did not exist at snapshot time is deleted; other files in `/etc/mpe` and `/state/boot` are left alone). The result records the reason, then the snapshot and `pending.json` are deleted.

### What each boot does

`mpe_trial.py decide` prints it. "Old slot" means the running slot is not `to_slot`.

| Trial flag | Running | Result for this build | Action |
|---|---|---|---|
| 1 | `to_slot` | none | check, then commit or rollback |
| 1 | `to_slot` | ok | commit (finish a commit cut off after it recorded) |
| 1 | `to_slot` | rolled_back | rollback (the reboot did not happen) |
| 1 | old slot | any | rollback: the trial started the wrong slot |
| 0 | `to_slot` | any | commit: booted as the default, so `autoboot.txt` already names it |
| unreadable | `to_slot` | any | nothing |
| 0 | old slot | rolled_back | restore, with the recorded reason |
| 0 | old slot | ok, or `commit_started` | interrupted (the commit's sector did not land): settings restored once, finish offered |
| 0 | old slot | none, no `tryboot_at` | interrupted: no trial was started, finish offered |
| 0 | old slot | none, `tryboot_at` and `trial_seen` | restore, "power lost during trial" |
| 0 | old slot | none, `tryboot_at` only | restore, "did not finish starting" |

No `pending.json`: nothing. **Interrupted** is what the UI shows as "Install interrupted. Tap to finish" (`mpe_trial.py status`). `mpe_trial.py finish` checks that the inactive slot's `mpe-slot.json` names `to_slot` and `pending.json`'s build, takes a fresh snapshot, and trial-boots again.

### Power cuts

| Cut | Next boot |
|---|---|
| during the slot write | the old slot; no `pending.json` yet; `install` again resumes (only missing chunks are written) |
| after the write, before the reboot | the old slot; interrupted, finish offered |
| during the trial or the health check | a cold boot clears the tryboot flag, so the old slot; restore, "power lost during trial" (or "did not finish starting" if the trial never reached userspace) |
| during the commit's sector write | the old sector or the new one, both bootable. Old: interrupted, finish retries. New: the new slot as the default; commit finishes |
| after the commit | nothing pending |

A watchdog reset or panic during the trial looks the same as a power cut on the next boot: there is no reset cause to tell them apart, so both read "power lost during trial" once the trial reached userspace.

### Rewriting autoboot.txt

`autoboot.txt` is exactly 512 bytes, so it fills the first sector of its one cluster on partition 1. The writer reads the FAT boot sector and the root directory (FAT12/16 fixed root, or the FAT32 root cluster chain) to find that sector, refuses unless the directory says 512 bytes and the sector holds an MPE `autoboot.txt`, then overwrites those 512 bytes with `O_DIRECT|O_SYNC` (`dd conv=notrunc oflag=direct,sync`), `fsync`s and reads them back. The FAT, the directory entry and the cluster chain are never written. It writes only when the partition is not mounted (a mounted vfat would cache the old sector); partition 1 is never mounted on the appliance. The device is partition 1 of the boot disk named in `/run/mpe/boot.env`, checked to carry `PARTNAME=mpe-autoboot` in sysfs, not the by-partlabel link, which names either disk when two MPE disks are attached.

### USB guard

Before the snapshot and again before the trial reboot, `start` and `finish` refuse when a USB disk other than the boot disk carries a FAT filesystem (on the disk or a partition) and USB comes first among `BOOT_ORDER`'s storage modes, or this boot is itself from USB. `BOOT_ORDER` comes from `rpi-eeprom-config` (`MPE_UPDATE_BOOT_ORDER_CMD` overrides the command). If it cannot be read, USB counts as first. A refusal after the install leaves the update interrupted: unplug the disk and finish.
