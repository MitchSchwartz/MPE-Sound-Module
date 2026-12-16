---
title: Scenes
description: Save the whole Rack as a scene and recall it with one tap.
type: how-to
sidebar:
  order: 3
---

A scene is a saved Rack. Loading one puts back the patches, the samplers, each slot's level and octave, and the routing, in one tap.

![Scenes: saved Racks, most recently used first](../../../assets/screens/scenes.png)

## What a scene keeps

- The Surge patch.
- Whether the sampler is on, and Sampler A's and B's font and preset.
- Each slot's **Level** and **Oct**.
- Which slots each controller in the scene plays.

A scene doesn't keep the looper, the master **Vol**, the other faders (Norm, Tail, Touch, Mod) or the effects. Effects belong to each patch, so they come back with the patch.

## The Scenes screen

Tap **Scenes** at the left of the top bar. The scenes are tiles, three across, most recently used first; drag to scroll, and tap **✓** at the top right to close.

A tap while the list is still coasting only stops it. It doesn't load anything.

## Save a scene

Tap **+ Save current as scene**, always the first tile.

The scene is named after what plays in it: the first patch and how many more, such as **Kick +2**. Its tile lists every patch.

If that name is taken, a number is added, as in **Kick +2 (2)**. The new scene becomes the loaded one.

Saving always works. If the scene's fonts come within 300 MB of the memory the sampler can use, it saves with a warning: **Saved. Close to the memory limit: it may not load later.**

## Load a scene

Tap the scene. The Rack comes back with it loaded.

Before it changes anything, it checks the scene can load. It won't while another load is still running (**Still loading X**), or if its fonts won't fit in memory (**Not enough memory for X**, or **X is too large for the memory**). In those cases nothing changes.

If some files are missing, the slots that have theirs still load, the others keep what they play, and a message names what's missing.

The routing changes only for the controllers the scene names. Others keep theirs.

If a step fails partway (Surge's load, a sampler change, the routing), the load stops there with **Scene not loaded** and names the step. What was already done stays done, and the scene isn't marked as loaded.

## Know when it has changed

Once you change something a scene keeps, a dot shows next to its name in the top bar.

![The top bar after Surge's Level was moved, with the scene name outlined: a dot after Acid Reese +2](../../../assets/screens/scene-changed.png)


Double-tap **Level** or **Oct** to put that slot back to the scene's value. The dot clears when nothing else differs.

To throw away every change, tap the loaded scene. It asks **Revert to <name>?**; **Revert** reloads the saved version and **Cancel** keeps your changes. Tapping any other scene loads it without asking.

## Overwrite, rename or delete

Long-press a scene's tile:

- **Overwrite with current** saves the Rack as it is now over the scene.
- **Rename** opens the on-screen keyboard. Two scenes can't share a name (**Another scene has that name**). A renamed scene keeps its name when you overwrite it; one still on its automatic name is renamed from its new contents.
- **Delete** asks first (**Delete <name>?** **This can't be undone.**). Deleting the loaded scene sets the button back to **Scenes ▾**.

Overwriting is only on this menu, so a stray tap can't replace a scene. The menu closes back to the Scenes screen.

## Where scenes are kept

Scenes are saved on the device in `~/.patch_browser_scenes.json`. [Files the module keeps](/reference/state-files/) covers what happens if that file is damaged or comes from a newer version.
