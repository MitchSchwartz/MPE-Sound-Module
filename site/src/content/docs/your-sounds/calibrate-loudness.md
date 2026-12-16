---
title: Calibrate loudness
description: Measure every patch once so they all play at a similar level, and set how much a light touch does.
type: how-to
sidebar:
  order: 3
---

Surge patches are made at very different volumes. Calibrating measures each one once and stores a level for it, so changing patches doesn't make you reach for the volume.

The same run measures how loud each patch is under a light touch. That sets the default for the **Touch** fader.

Only the level is matched. How the patch answers your velocity and pressure stays as it was made, and nothing compresses your playing.

## Run it from the screen

1. Open **⋯** › **Audio…**.
2. Tap **Calibrate missing patches** to measure only the patches that have no level yet. Tap **Force full re-calibration** to measure everything again.
3. The confirmation says which you chose, roughly how long it'll take, and that the screen will hand over to the progress screen. Tap **Start**.

![The confirmation for Calibrate missing patches: how many Quick Select patches it will measure, roughly how long it will take, and Cancel and Start](../../../assets/screens/calibrate-confirm.png)


A progress screen takes over while it runs, with each patch name, how far it has got (`N / M`), the time so far and **Do not touch — Surge is measuring loudness**. Don't play while it measures. Your headphones stay silent during the run; that's expected.

Each patch takes about 20 to 25 seconds, so a shortlist of 16 patches takes about 6 minutes. The whole library of 3,192 patches takes most of a day.

**Cancel** stops the run and keeps every level it has already saved. When it finishes or you cancel, Surge and the screen restart and you're back on the Rack.

The progress line reads `patch N / total · saved N`. **Saved** counts the patches that were measured and written, not the ones tried. If every capture fails, cancel reads **saved 0 calibrations (N attempted; none measured successfully)**.

## Switch loudness matching on or off

- For one patch: tick or untick **Norm.** under its faders.
- For every patch at once: the **Patch normalization** switch in **⋯** › **Audio…**.

Switching it off keeps the measurements, so turning it back on needs no new run. While the master switch is off, each patch's **Norm.** is greyed out; turning it back on restores each patch's own setting.

Ticking **Norm.** on a patch that has never been measured shows **Normalize on (no calibration)**, and the patch plays at its own level plus your trim.

With matching off, a patch plays at the level it was made at.

## Trim one patch

The **Norm** fader shows while **Norm.** is ticked. Drag it to nudge that patch's level, from −30 to +30 dB; 0 is the measured level, and a double-tap goes back to it.

The fader can't take a patch past the level its loudest moment reached during the measurement (0 dBTP). It reads **max** while it's held there, and **min** at the bottom.

## Run it over SSH

On the Pi, use the wrapper, so the touch screen shows the progress screen instead of a bare console:

```bash
./scripts/calibrate-with-loader.sh                          # only patches with no level yet
./scripts/calibrate-with-loader.sh --force                  # everything again
./scripts/calibrate-with-loader.sh --favorites-only --force # only Quick Select
```

The measuring script itself is `scripts/calibrate-patch-normalization.py`. Run without the wrapper, the screen shows the console until the services come back. Its options:

| Option | Does |
|---|---|
| *(none)* | Every patch in the library that has no level yet |
| `--force` | Every patch, measured again |
| `--favorites-only` | Quick Select only, including folders inside it |
| `--folder "Name"` | One folder of your own patches |
| `--patch "Name"` | One patch |
| `--dry-run` | Lists what it would measure; runs nothing |
| `--limit N` | At most N patches |
| `--no-touch-cal` | Skips the light-touch measurement |
| `--output FILE` | Writes somewhere other than the usual file |
| `--verify-only` | Measures again and checks the stored levels, without writing (for example with `--favorites-only`) |
| `--controls PATCH` | Checks the measurement on one patch before you trust a run: a 6 dB cut must read 6 ± 0.3 dB, two captures must agree within 0.3 dB, and muting the level stage must change nothing. Writes nothing |
| `--audit PATCH WAV` | Checks a recording made after the level stage against what's stored: loudness within ±0.5 of the prediction, peak at or under −2.8 dBTP. Add `--audit-headroom-db -9` in device mode |
| `--mock-lufs -20` | Tests the write path with a made-up reading, no Surge or ffmpeg |
| `--progress-json` | Progress as JSON lines, for the progress screen |

Examples:

```bash
python3 scripts/calibrate-patch-normalization.py --dry-run            # what's missing
python3 scripts/calibrate-patch-normalization.py                      # fill the gaps
python3 scripts/calibrate-patch-normalization.py --folder "Quick Select"
python3 scripts/calibrate-patch-normalization.py --mock-lufs -20 --limit 1
```

It needs Surge running (`surge-xt-cli.service`, listening for OSC on port 53280), `ffmpeg`, `python-osc` and `python-rtmidi`.

### Test it on the Pi

1. Check Surge is up: `systemctl is-active surge-xt-cli`.
2. See what's missing: `python3 scripts/calibrate-patch-normalization.py --dry-run`.
3. Calibrate: `./scripts/calibrate-with-loader.sh --force`.
4. If you used `--output`, copy the file into place: `cp config/patch_normalization.json ~/.patch_browser_normalization.json`.
5. Restart the screen and change patches. They should sit closer in level without trimming each one.

At every start, the scan logs `Patch normalization: N of M patches missing calibration`. The scan itself measures nothing.

## How it measures

Each patch is played the same way: a note in the middle of the range, struck, held while the pressure sweeps from light to full, then released. The recording's loudness is measured as integrated LUFS (EBU R128) with ffmpeg's `loudnorm`.

The stored level aims every patch at about −18 LUFS, capped so its loudest moment lands about 3 dB below clipping. A level that would push the peak over −2.8 dBTP isn't saved.

Then it plays a light touch: note 60, velocity 96, pressure held at about 25 of 127. When the run finishes, it compares each patch's light-touch loudness with the middle of the batch and sets the patch's **Touch** default: a patch that's quieter under a light touch gets a higher floor.

- A patch whose recording is quiet but real (say −47 LUFS) is kept and gets a big boost. A recording is thrown out only when its peak is under −45 dBTP, which means Surge made no sound.
- A patch that comes out silent is tried again with a longer note each time: 3, 5, 8, then 12 seconds. Slow pads and long filter sweeps get up to about 27 seconds before they're skipped.
- A recording that reaches −0.1 dBFS is measured again 12 dB down, and the 12 dB added back.
- A level above +30 dB is held at +30 and marked `CLAMPED`; that patch plays a little quieter than measured.

Every patch is measured once, at the volume it was made with, with Surge alone, and the level is worked out from that. The run prints each patch's level before and after (`[level]`), marked `LOUDER` if it rose by more than 0.5 dB.

### Where the sound is captured

By default the run starts its own copy of Surge, routed into a software loopback (`snd-aloop`), so nothing plays out loud. The loopback is loaded only for the run.

If the loopback ever misbehaves, `MPE_CAL_ROUTE=standalone` (or `--no-use-loopback`) captures from the Sound Blaster stick instead (`dsnoop:CARD=S3,DEV=0`; list devices with `arecord -L`). `--audio-device` picks another. The loopback measured 4 to 14 dB hotter than the Sound Blaster on the same patches, which is why it's the default.

## Where the levels are kept

The levels are in `~/.patch_browser_normalization.json` on the Pi, one entry per patch name. `MPE_NORMALIZATION_FILE` moves it, for both the scripts and the screen. The repo ships an empty starting file, `config/patch_normalization.json`.

```json
{
  "_global": { "enabled": true },
  "My Patch": {
    "gain_db": -2.5,
    "enabled": true,
    "cal_path": "fx-stage-v1",
    "calibrated_at": "2026-10-20T17:00:00+00:00"
  }
}
```

- `enabled: false` turns matching off for that patch. Ticking **Norm.** writes only this flag; the measurement stays.
- `_global` holds the master switch.
- An entry without `cal_path: "fx-stage-v1"` was measured by an older version. It counts as missing and will be measured again on the next run, and until then it plays at its old level.
- A patch edited since it was measured keeps a cut but loses a boost, so it can only be quieter, not louder.

Each run copies the files it changes to `~/.patch_browser_calibration_backups/<timestamp>/` first.

## Related settings

- `MPE_VOL_FADER_LAW`: `console` (the default) or `linear`, how the **Vol** fader maps to level.
- The **OUT** meter reads down to −24 dBFS.
