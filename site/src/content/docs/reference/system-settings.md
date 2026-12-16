---
title: System settings
description: Every row in the settings panel.
type: reference
sidebar:
  order: 1
---

The settings panel opens from **⋯** at the top right of the screen. It slides in from the right.

![The settings panel over the Rack: the Sound section with Audio, MIDI routing and Mod wheel, and Power… at the bottom](../../../assets/screens/settings.png)


To close it, tap outside it, swipe right, or tap **×**. Popups opened from it (theme, Wi‑Fi, brightness, audio pickers, power, calibration) also close when you tap the dimmed area around them.

The panel scrolls, and a fade at the top or bottom edge means there are more rows that way. Rows act when you lift your finger, so you can scroll without setting anything off. **Power…** stays fixed at the bottom.

## Sound

| Row | What it does |
|---|---|
| **Audio…** | Opens the audio settings (below). Its line shows the output mode, buffer and sample rate. Tapping the audio badge in the top bar opens the same screen |
| **MIDI routing** | Which slot each controller plays. See [Routing and layering](/play/routing-and-layering/) |
| **Mod wheel** | What the mod wheel drives on a patch you haven't set yourself: the patch, or the effects. See [Effects](/play/effects/) |
| **Sampler** | Switches both sampler slots on or off; they share one engine. Shown only on a unit that has the sampler. On restarts it with the saved font. Tapping a sampler preset while it's off starts it too |
| **Looper** | Switches the looper on or off. See [Looper](/play/looper/) |

The **Sampler** and **Looper** switches stay as you left them through a reboot.

### Audio…

![The Audio… screen: Output mode, Audio device and Buffer, each with its current value](../../../assets/screens/settings-audio.png)


| Row | What it does |
|---|---|
| **Output mode** | **Analog** (the audio stick) or **USB direct** (a computer over USB). See [USB audio and session record](/play/usb-audio/). Switching happens in the background, with a message on screen |
| **Audio device** | Which USB audio device the module plays through |
| **Buffer** | The audio buffer, from 32 to 2,048 samples, with its rough latency. Changing it restarts Surge |
| **Sample rate** | 44.1 or 48 kHz. Saved in `/etc/mpe/mpe.env`; changing it restarts Surge, and the USB link too in USB mode |
| **Dynamic voice limit** | Lowers the number of voices when the Pi runs short of time. See [Dynamic voice limit](/under-the-hood/voice-limit/) |
| **Patch normalization** | Loudness matching for every patch at once. See [Calibrate loudness](/your-sounds/calibrate-loudness/) |
| **Calibrate missing patches**, **Force full re-calibration** | Measure patch loudness. Each asks you to confirm first |

## Display

| Row | What it does |
|---|---|
| **Brightness** | Shows the current percentage. Tap for a large slider with 25, 50, 75 and 100 % presets and **Reset** |
| **Theme** | The look of the screen (below) |

### Theme

The **Theme** popup has three choices, and changes show as you make them. **Done** saves them; **Cancel** throws them away.

| Choice | Options |
|---|---|
| Base theme | **Soft** (matte grey with soft shadows, the default), **Flat** (the plain dark panel) or **Black** (true black, for OLED-style contrast) |
| Accent style | **Monochrome** tints labels, chrome and the heart with the accent colour. **Minimal accent** keeps text white and grey, and uses the accent only on sliders, ticked boxes and main buttons |
| Accent colour | Tap **Choose color…** for the presets (Purple, Blue, Violet, Teal, Amber, Rose), your saved colours, and **+** for your own |

The custom colour picker has red, green and blue sliders and a live preview. **Save** keeps the colour straight away, up to 12 of them; **×** on a saved colour, or **Delete** while editing it, removes it.

Whatever the accent style, the dot that marks the loaded patch and success messages use the accent colour. Warnings and destructive buttons are red, and the CPU meter goes green, yellow, red.

On **Soft**, each Rack slot uses its own shade of the accent: Sampler A the accent itself, Surge and Sampler B a step either side of it. Soft isn't offered with black.

The theme also colours the start-up, shut-down and calibration screens.

## Network

| Row | What it does |
|---|---|
| **Wi‑Fi** | Shows the network you're on. Tap to scan and join one, with the on-screen keyboard for the password, so you can get on a venue's Wi‑Fi without SSH |

## Looper

| Row | What it does |
|---|---|
| **Sync & timing** | Quantize and timing against a looper pedal's clock. See [MIDI clock](/play/midi-clock/) |
| **Show tempo bar** | Shows or hides the tempo in the Looper tab |

## Software

| Row | What it does |
|---|---|
| **Software** | The installed version and updates. See [Updates](/look-after-it/updates/) |

## Advanced

Tap **Advanced** to open or close it.

| Row | What it does |
|---|---|
| **CPU meter** | Shows the CPU meter in the top bar (on by default). It reads Surge's own CPU time about five times a second |
| **Output meter** | Shows the level meter under **OUT** |
| **Restart Surge** | Shown when Surge isn't healthy |
| **Restart everything** | Restarts the whole audio chain and the screen; the result shows when the screen comes back. Always shown, for when the part that reports health is the part that's stuck |

## Power…

Shut down or restart. The shut-down screen stays up until the power goes.
