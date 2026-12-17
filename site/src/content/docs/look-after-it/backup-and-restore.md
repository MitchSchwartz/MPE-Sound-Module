---
title: Backup and restore
description: Keep a copy of your patches and settings, and rebuild a unit from it.
type: how-to
sidebar:
  order: 2
---

Your own patches live in your [assets repo](/your-sounds/set-up-your-assets-repo/), so committing and pushing it is your patch backup. Quick Select is a separate file on the device, with its own snapshot and restore scripts. Your other settings are in the files listed in [Files the module keeps](/reference/state-files/).

The full guide, including disaster recovery, is in [`docs/BACKUP_GUIDE.md`](https://github.com/MitchSchwartz/MPE-Sound-Module/blob/main/docs/BACKUP_GUIDE.md). The checklist for rebuilding a unit is [`docs/RESTORE.md`](https://github.com/MitchSchwartz/MPE-Sound-Module/blob/main/docs/RESTORE.md).

## Quick Select

Quick Select is one file, `~/.patch_browser_favorites.json`. Never edit it while the touch screen is running.

| To | Run on the Pi |
|---|---|
| Take a snapshot before a risky change | `python3 scripts/backup-quick-select.py` (saves into `.patch_browser_favorites_backups/` beside the file) |
| Copy it into your assets repo, in git | `bash scripts/backup-quick-select.sh` |
| Restore a snapshot | `python3 scripts/restore-quick-select.py /path/to/snapshot` |

Restoring keeps a copy of what it replaces unless you add `--no-backup`. It refuses to put an old-format (version 1) snapshot over the current format unless you add `--allow-older-version`.

Folders named `Liked/` in an old file load at the top level.

## Upgrading favourites from copies

Older versions made Quick Select by copying patch files into the favourites folder. Favourites are now pointers to the library, and a device upgraded from the old way should be converted once, before it runs the new screen for long.

Until it's converted, the new screen still works: each favourite plays through its copy, keeping its calibration and sound. But settings you change meanwhile are filed under the copy, so convert first.

Stop the touch screen, then:

```bash
python3 scripts/migrate-favorites-pointers.py dry-run      # shows the plan; writes nothing
python3 scripts/migrate-favorites-pointers.py run          # backs up, moves files, commits, re-keys
python3 scripts/migrate-favorites-pointers.py verify       # compares the before snapshot with now
python3 scripts/migrate-favorites-pointers.py undo STAMP   # puts everything back
```

The script reads the same settings the screen does, plus `MPE_PERSONAL_REPO` for your library checkout.

For each file in the favourites folder, it decides by content:

- Identical to a library patch: becomes a pointer to it.
- Named as a plain re-save of a stock patch: becomes a pointer to the stock patch.
- Named as a tuned version: moved to `Tuned Patches/` as a real patch.
- Anything else: stays where it is, and is favourited as itself.

It moves every per-patch setting (loudness, Tail, Touch, effects, instrument) from the copy to the patch it now points at, fixes the last-played patch if it named a removed copy, and commits the file moves in your library checkout. Every settings file and the favourites file are backed up first, into `.patch_browser_favorites_backups/pointers-STAMP/`. Running it again finds nothing to do.

### When it refuses

- `run` and `undo` refuse while the touch screen is running (the `touch-patch-browser` service, or any `touch_patch_browser.py` process). `MPE_TOUCH_UNIT` and `MPE_TOUCH_SCRIPT` change those names.
- A run that started and didn't finish blocks the next `run` and tells you the `undo STAMP` to use. Undo reverses the git step whether or not the commit happened.
- Undo refuses, before changing anything, if a file was saved where a removed copy used to be, if a moved file was edited since, or if a settings file or the favourites file differs from what the run wrote. Add `--force` to undo anyway; settings made since the run are then lost.
