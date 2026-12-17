---
title: Set up your assets repo
description: Copy the library template into a private repo of your own, clone it on the Pi, and point Surge and the samplers at it.
type: how-to
sidebar:
  order: 0
---

Your assets repo is a private git repo that holds your sounds: your own Surge patches, a copy of Surge's patch library, SoundFonts for the samplers, and a few free patch packs. Committing and pushing it is your backup, and it's how patches travel between your computer and the Pi.

You don't need one to play. A Pi built from source already has Surge's patches and the FluidR3 GM SoundFont. Set one up when you want your own patches, more SoundFonts or a backup.

You'll start from the [library template](https://github.com/MitchSchwartz/MPE-Library-Template). It has:

- Surge XT's 3,192 factory and third-party patches, copied from the Surge version the module builds
- the [GeneralUser GS](https://www.schristiancollins.com/generaluser.php) SoundFont, with its levels already measured
- four free patch packs, credited in its [`CREDITS.md`](https://github.com/MitchSchwartz/MPE-Library-Template/blob/main/CREDITS.md). They sit in their own folders under `assets/`, where neither the device nor Surge on your computer looks. To use one, copy its folder into `assets/user-data/Patches/`

It's about 290 MB.

## 1. Make your copy

Don't fork the template or use GitHub's template button. Your copy keeps the template's history and keeps the template as a remote named `upstream`, so you can pull its updates later.

1. On GitHub, [create a new repository](https://github.com/new) called `mpe-assets`. Make it **private**, and leave it empty: no README, licence or `.gitignore`.
2. On your computer, in the folder that holds `MPE-Module`:

   ```bash
   git clone https://github.com/MitchSchwartz/MPE-Library-Template.git mpe-assets
   cd mpe-assets
   git remote rename origin upstream
   git remote add origin git@github.com:YOUR-NAME/mpe-assets.git
   git push -u origin main
   ```

If you use HTTPS with GitHub rather than an SSH key, the `origin` address is `https://github.com/YOUR-NAME/mpe-assets.git`.

The scripts find the repo by itself when it sits beside `MPE-Module` as `mpe-assets`. Anywhere else, set `MPE_PERSONAL_REPO` to its path.

## 2. Give the Pi access

The repo is private, so the Pi needs its own key. From `MPE-Module` on your computer, with [`gh`](https://cli.github.com/) logged in:

```bash
PI_HOST=your-pi.local PI_USER=your-pi-username \
  ./scripts/library-pair-device.sh --repo YOUR-NAME/mpe-assets
```

It makes a key on the Pi (the private half never leaves it), adds it to your repo as a deploy key, checks the Pi can reach the repo, and prints the address to clone from: `git@github-library:YOUR-NAME/mpe-assets.git`. Add `--dry-run` to see what it would do first.

It logs in with your SSH key and never asks for a password, so `ssh your-pi-username@your-pi.local` has to work without one first.

## 3. Clone it on the Pi

On the Pi:

```bash
git clone git@github-library:YOUR-NAME/mpe-assets.git ~/mpe-assets
cd ~/mpe-assets
git remote add upstream https://github.com/MitchSchwartz/MPE-Library-Template.git
git config user.name "Your Name"
git config user.email "you@example.com"
```

The last two lines give git on the Pi a name and email, so any commit made there, by you or by a script, doesn't fail.

## 4. Point Surge at it

Still on the Pi, check first. This changes nothing:

```bash
cd ~/MPE-Module
./scripts/setup-pi-symlinks.sh --local --dry-run
```

Each of the three patch folders should say `link`. If one says `refuse`, the Pi holds a patch your repo doesn't have. The message names the files; copy them into the repo, commit, and run the check again.

Then link them and restart:

```bash
./scripts/setup-pi-symlinks.sh --local --restart
```

Surge's factory, third-party and user patch folders now point into `~/mpe-assets`. The old folders are kept beside them as `*.backup.<number>`. To undo, run `./scripts/setup-pi-symlinks.sh --local --rollback`.

## Check it worked

- On a Sampler tab in the patch list, **GeneralUser GS** shows beside FluidR3 GM.
- Run `./scripts/setup-pi-symlinks.sh --local --dry-run` again. All three folders now say `ok`.

## Add your own SoundFonts

Put `.sf2` or `.sf3` files in `assets/soundfonts/` in your repo, commit and push, then `git pull` on the Pi. The samplers list them after the next scan, which always runs when the module starts. [Add patches and SoundFonts](/your-sounds/add-patches-and-soundfonts/) explains the memory limits.

## Pull updates from the template

When the template changes, run this from `MPE-Module` on your computer:

```bash
./scripts/mpe-library update --repo ../mpe-assets
```

It merges the template into your repo. Where you've changed a file the template also changed, your version wins. Push the result, then run `git pull` in `~/mpe-assets` on the Pi.

## Next: edit and sync

From here, every change follows the same loop:

1. Edit or save a patch in Surge XT on your computer. It lands in `mpe-assets` through a link.
2. Commit and push it from `mpe-assets`.
3. On the Pi, `git pull` in `~/mpe-assets` and restart the screen.

[Edit patches in Surge XT](/your-sounds/edit-patches/) sets up the link on your computer and has the exact commands.
