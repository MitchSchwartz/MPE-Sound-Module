# Updating the unit

How the unit checks for and installs a new release, and how to install your own build. Settings > Software is the screen for all of it.

## Checking

The unit checks GitHub for a newer release about once a day when it is idle, and once after each boot. A small dot appears on the Settings button when one is waiting.

To check now, open Settings > Software and tap **Check for updates**.

- If the unit has no connection, the row says "No connection".
- If the check fails for any other reason, it says "Couldn't check for updates".
- Only a check you tapped reports a failure. The automatic ones stay silent.

An online check only ever offers releases signed by the release key or by a key you trusted (see below). A release with no valid signature is never offered.

The release keys are built into the image at `/usr/share/mpe/keys/` (sources: `config/image/keys/`). Fingerprints:

- Release key: `763D F464 8D28 33DF 38B2  B05E 9B19 0395 BAC1 D568`
- Backup key: `1C57 3F87 D807 3A2D 4372  EEC5 15BA B6DC 1A92 DB2B`

## Installing

Tap **Install** under the new version. A confirmation says how long the unit will be unusable and what happens next. Nothing is downloaded until you tap **Install now**.

What follows:

- The unit downloads the update. It can't be used for playing meanwhile. The confirmation gives the longest it should take, currently up to 25 minutes over Wi-Fi.
- When the update is ready, a countdown of 10 seconds starts. **Cancel** stops it, and the install can be finished later.
- The unit restarts by itself and is back in about 2 minutes.
- It runs the new version as a trial. If the health check fails, it returns to the old version by itself and the screen says "Rolled back".

Your patches and settings are kept.

## Beta channel

By default the unit sees only full releases. To also see pre-releases, turn on **Beta updates** under Advanced in Settings > Software. Beta releases are the ones marked "pre-release" on the project's GitHub releases page. They are signed in the same way as the others.

## Allow unsigned updates

This toggle is off by default, and it sits under Advanced in Settings > Software. Turning it on asks first:

> Updates not signed by a key this unit trusts could break it or contain anything. Only turn this on to install your own builds.

With it on, an update file whose signature does not verify can still be installed. The online check is not affected: it never offers unsigned releases. The setting applies to files you bring yourself, from a USB stick, and to the install that follows.

Turn it off again when you are done. Turning it off needs no confirmation.

The same switch from a shell, as root: `python3 -I scripts/update/mpe_check.py set allow-unsigned on` (or `off`, or `beta on|off`). The setting is kept in `/state/mpe/update/settings.json`, which only root can write.

## Install from a USB stick (coming)

This part is the design for a later release. The unit does not scan USB sticks yet.

Put these on a FAT, exFAT or ext4 stick:

```
MPE-Update/
  mpe-<version>.mpeu          the update file (an offer)
  keys/
    mine.gpg                  optional: your own public key
```

- The unit will offer an `.mpeu` file on the stick in Settings > Software, only if it is newer than the installed build.
- A file signed by the release key or a trusted key is offered normally. An unsigned one is offered only with **Allow unsigned updates** on, and is marked "Unsigned".
- A `.gpg` file in `MPE-Update/keys/` is shown with its fingerprint. Trust it only after you have checked the fingerprint against your own copy.

## Your own key

To install builds you made yourself, sign them with your own key and tell the unit to trust that key. This is safer than leaving unsigned updates on.

On your computer:

1. Make a key if you don't have one: `gpg --quick-generate-key "you@example.com"`.
2. Build the release parts (`scripts/image/build-image.sh`, or the image-build workflow on your fork), then sign and pack them with your key: `sudo ./scripts/image/sign-release.sh DIR --key KEYID`. The signature has to be inside the `.mpeu`, so sign with this script, not by hand.
3. Export the public key onto the stick: `gpg --export KEYID > MPE-Update/keys/mine.gpg`.

On the unit, trust the key (once the USB part above ships) from the **Trust key from USB** row. The key is then copied to `/state/mpe/update/trusted-keys/` under its fingerprint. The unit checks signatures against `/usr/share/mpe/keys/` first, then `trusted-keys`.

To stop trusting a key, delete its file from `/state/mpe/update/trusted-keys/`.

## Your rights under GPLv3 section 6 (installation information)

Some software on the unit is licensed under the GNU General Public License version 3, including Surge XT. If you receive an installed unit or an image from us, you can run your own modified version of that software on it. Nothing is locked.

- The release key is not needed to run your own build. You can trust your own key (above), or turn on **Allow unsigned updates**.
- The update format, the signature check and the install steps are in this repository: `scripts/update/`, and `docs/IMAGE-LAYOUT.md`.
- Every release ships `mpe-<version>.SOURCES.md` beside it. It names the commit of this code, publishes the complete Surge XT source as `mpe-<version>.surge-source.tar.gz` with the script and flags it was built with, and lists every Raspberry Pi OS package with its source package and version.

The notices for every licence are in `THIRD-PARTY-NOTICES.md`.
