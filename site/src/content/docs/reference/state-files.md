---
title: Files the module keeps
description: Where the module saves your settings, favourites, scenes and calibration, and the files it writes while running.
type: reference
sidebar:
  order: 6
---

Everything you set on the screen is saved in your home folder on the Pi, in small JSON files named `.patch_browser_*`. They're worth backing up; see [Backup and restore](/look-after-it/backup-and-restore/).

Stop the touch screen before editing any of them by hand (`sudo systemctl stop touch-patch-browser`), or it may write over your change.

## Settings and per-patch values

| File | Holds | Moved by |
|---|---|---|
| `/etc/mpe/mpe.env` | The module's settings. See [mpe.env settings](/reference/mpe-env/) | |
| `~/.patch_browser_ui.json` | Theme, accent style, accent colour, saved colours, the CPU meter switch | |
| `~/.patch_browser_brightness.json` | Screen brightness, as a percentage | |
| `~/.patch_browser_volume.json` | The master **Vol** | |
| `~/.patch_browser_hold.json` | **Tail** for each patch | |
| `~/.patch_browser_pressure.json` | **Touch** for each patch: the calibrated floor (`cal_floor`) and your change to it (`user_touch_offset`) | |
| `~/.patch_browser_normalization.json` | Loudness calibration, **Norm** trims and the **Norm.** switches. See [Calibrate loudness](/your-sounds/calibrate-loudness/) | `MPE_NORMALIZATION_FILE` |
| `~/.patch_browser_fx.json` | Each patch's effects, depth and levels | |
| `~/.patch_browser_metadata.json` | Instruments you've set on patches | |
| `~/.patch_browser_rack_octave.json` | Each slot's **Oct** and the patch it was set for | `MPE_RACK_OCTAVE_FILE` |
| `~/.patch_browser_scenes.json` | Your scenes | `MPE_SCENES_FILE` |
| `~/.patch_browser_favorites.json` | Quick Select: the favourites, their folders and order | `MPE_FAVORITES_INDEX_FILE` |

The theme file looks like this:

```json
{
  "theme_mode": "oled_black",
  "accent_style": "monochrome",
  "accent_rgb": [100, 110, 203],
  "custom_accent_colors": [
    { "id": "a1b2c3d4", "name": "#ff0088", "rgb": [255, 0, 136] }
  ],
  "show_cpu_meter": true
}
```

`theme_mode` is `soft`, `standard` (shown as Flat) or `oled_black` (Black). A missing or unknown value gives Soft. An old `accent_style` of `full` loads as `monochrome`.

## Backups the module makes

| Folder | Made by |
|---|---|
| `~/.patch_browser_favorites_backups/` | Quick Select backups, bulk adds and the favourites upgrade |
| `~/.patch_browser_calibration_backups/<timestamp>/` | Each calibration run, before it writes anything |

## If the scenes file is damaged

A scenes file that can't be read is copied aside as `<file>.corrupt-<timestamp>`, and the list starts empty. Only a missing file starts an empty list without a copy.

A scenes file written by a newer version of the software opens read-only. Its scenes list and load, but saving, overwriting, renaming and deleting are refused with **Scenes file is from a newer version**.

## Files in the repo

| File | Holds |
|---|---|
| `data/patch_metadata_baseline.json` | The instrument for each factory patch. Regenerate it with `scripts/build-patch-metadata-baseline.py` on a machine with the full library. Patches it doesn't list are classified on the device |
| `config/patch_normalization.json` | An empty starting calibration file, `{}` |

## Files written while running

These live under `/run` and go at every reboot.

| File | Holds |
|---|---|
| `/run/mpe/midi-clock.json` | The tempo and transport from a looper pedal. See [MIDI clock](/play/midi-clock/) |
| `/run/mpe-touch-browser-ready` | Written once the touch screen has drawn its first full screen |
| `/run/mpe/browser-ready` | Written once per start, after the first full screen and any last-patch restore. An update waits for it before it counts as healthy |
| `/run/mpe/fx-stage-gain` | The last level sent to the effects host, so a restarted host starts at it |
| `/run/mpe/log/surge-cli.log` | Surge's log |
