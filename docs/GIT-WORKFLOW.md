# Git workflow — branches, Pi testing, promotion to main

*Last updated: 2026-08-17 (America/Toronto)*

This repo uses a **three-layer** flow: feature work → **`dev`** (integration + Pi soak) → **`main`** (release line on the device when stable).

**Do not push to `dev` and `main` in the same testing pass.** That skips the integration step and makes it unclear what the Pi is actually running.

---

## Branches

| Branch | Role |
|--------|------|
| `yolo/*` or other feature branches | Atomic work — one task or fix per branch |
| **`dev`** | Integration branch — merge feature work here; **test on the Pi from `dev`** |
| **`main`** | Release line — promote from `dev` only after confident soak on the Pi |

`main` is what the Pi should track **when everything is stable and gig-ready**. It is not the place to land work that is still being validated.

---

## Where to develop

Choose based on scope:

| Situation | Start here |
|-----------|------------|
| Focused task (bugfix, one feature, agent YOLO pass) | Feature branch → PR/merge to **`dev`** |
| Small doc-only or trivial fix Mitch is doing inline | Commit directly on **`dev`** is OK |
| Release promotion | Merge **`dev` → `main`** after Pi validation |

Feature branches merge into **`dev`**, not straight into **`main`**, unless it is an emergency hotfix Mitch explicitly routes that way.

---

## Pi testing — switch the clone, do not double-promote

The reference Pi (`~/MPE-Module`) is a normal git clone. **Check out the branch you are testing** instead of merging untested work to `main` on GitHub.

### Test a feature branch

```bash
# on Pi (SSH)
cd ~/MPE-Module
git fetch origin
git checkout yolo/your-branch
git pull origin yolo/your-branch
./scripts/configure-pi-paths.sh --local --force
# restart services if needed — see configure output
```

### Test integration (`dev`)

```bash
cd ~/MPE-Module
git fetch origin
git checkout dev
git pull origin dev
./scripts/configure-pi-paths.sh --local --force
```

### Test on an image unit (dev mode)

An image's app tree is read-only, so the clone above does not exist there. Dev mode runs the app from a checkout on `/state` instead, with no image build:

```bash
# on the unit, once
sudo /opt/mpe/MPE-Module/scripts/dev-mode.sh on --branch dev   # clones, sets the flag
sudo reboot
# after each push
mpe deploy        # or: sudo /opt/mpe/MPE-Module/scripts/dev-mode.sh deploy --branch dev
# when done
sudo /opt/mpe/MPE-Module/scripts/dev-mode.sh off
sudo reboot       # the image's own tree is back
```

`deploy` refuses a commit CI has not passed (exit 4), a checkout with local changes or a branch that cannot fast-forward (exit 3). While dev mode is on the Software view shows "Dev mode" with the branch and commit, and update checks and installs are off. `scripts/dev-mode.sh status` shows the flag, the checkout and whether the bind is active.

### Return to stable (release line)

After soak passes and `dev` has been promoted to `main`:

```bash
cd ~/MPE-Module
git fetch origin
git checkout main
git pull origin main
./scripts/configure-pi-paths.sh --local --force
```

**Which branch is checked out on the Pi is the source of truth for what is deployed.** `git branch --show-current` before debugging.

Appliance settings (`MPE_AUDIO_PROFILE`, `MPE_UI_MODE`, buffer size, etc.) live in **`/etc/mpe/mpe.env`** and survive branch switches and `configure-pi-paths.sh --force` — they are not reset by checking out a different git branch.

---

## Promotion to `main` (human gate)

1. Feature branch merges to **`dev`** (PR or fast-forward).
2. Pi checks out **`dev`**, runs `configure-pi-paths.sh --local --force`, soaks the change (boot, audio, UI, USB profile as relevant).
3. When confident: merge **`dev` → `main`** (PR preferred).
4. Pi checks out **`main`** and pulls — back on the release line.

Until step 3 completes, **`main` should not receive the change**.

---

## Pi is not a git workspace (2026-08-17)

The appliance clone holds **`main` only** — no local branches, stashes, or WIP. Push is disabled (`origin` push URL = `DISABLED`). All development happens on the laptop; the Pi **pulls** what you deploy.

If a branch existed only on the Pi SD card, it was not backed up until pushed to origin. Retired work was archived as `archive/yolo-looper-phase0-pi-snapshot`.

## Agent / automation rules

These apply to Cursor agents, YOLO headless runs, and anyone deploying from a laptop:

| Do | Don't |
|----|-------|
| Open PRs **feature → `dev`** | Commit, stash, or create branches **on the Pi** |
| Deploy to Pi **from the laptop** (checkout + pull + configure) | SSH in to “finish” or save work on the appliance |
| Merge **`dev` → `main`** only after Mitch confirms Pi soak (or explicit "promote to main") | Auto-merge to `main` because tests pass locally |
| Leave Pi on **`main`** with a **clean** working tree | Leave Pi on a **`yolo/*`** branch, dirty tree, or stashes |

From the laptop, remote configure still works — pass the branch explicitly:

```bash
# from PC — test dev on Pi without merging to main
ssh <pi-user>@<pi-host> 'cd ~/MPE-Module && git fetch origin && git checkout dev && git pull origin dev && ./scripts/configure-pi-paths.sh --local --force'
```

Deploy scripts that run `git pull` without a branch name follow **whatever branch is currently checked out** on the Pi. Prefer explicit checkout in agent runbooks.

---

## Quick reference

```text
feature/yolo/*  ──merge──►  dev  ──soak on Pi (checkout dev)──►  main  ──Pi checkout main──►  stable appliance
```

**Stable Pi:** `git branch --show-current` → `main`  
**Integration test:** checkout `dev`  
**Feature test:** checkout `yolo/*` or the PR head branch  

See also: [PATHS.md](PATHS.md) · [PI-BOOT-RECOVERY.md](PI-BOOT-RECOVERY.md)
