# Touch Patch Browser (Freenove 5″ / 800×480 landscape)

Fullscreen touch UI on the **Freenove 5″ DSI panel** ([B0B455LDKH](https://www.amazon.ca/dp/B0B455LDKH), 800×480 landscape). Same Surge patch library and OSC loading as the encoder/OLED build — touch replaces every hardware control.

**Target resolution:** 800×480 landscape (typical for 5" DSI and HDMI panels). The UI auto-sizes if your panel reports something else — confirm on the Pi with:

```bash
fbset -s 2>/dev/null || cat /sys/class/graphics/fb0/virtual_size
```

## Local setup (SmartiPi Pi)

Run **on the Pi** after flashing Trixie Lite, cloning the repo, and building Surge ([`BUILD-FROM-ZERO.md`](BUILD-FROM-ZERO.md) step 3 — skip the OLED wiring step):

```bash
cd ~/MPE-Module
git pull origin main
cp config/mpe.env.example config/mpe.env
echo 'MPE_UI_MODE=touch' >> config/mpe.env
./scripts/setup-touch-pi.sh
sudo reboot
```

After reboot, the touch browser should start fullscreen. Verify:

```bash
systemctl is-enabled touch-patch-browser patch-browser
systemctl status surge-xt-cli touch-patch-browser
journalctl -u touch-patch-browser -n 30
```

**One-time sudoers** (power menu + start script stopping other services): add to `sudo visudo`:

```
your-user ALL=(ALL) NOPASSWD: /sbin/poweroff, /sbin/reboot, /bin/systemctl, /home/your-user/MPE-Module/scripts/set-audio-profile.sh, /home/your-user/MPE-Module/scripts/set-surge-audio.sh
```

(`set-audio-profile.sh` is used by the **USB Audio** settings toggle; `set-surge-audio.sh` by **Audio buffer** / **Sample rate** debug rows.)

See [`docs/POWER_BUTTON_SETUP.md`](POWER_BUTTON_SETUP.md) for the encoder Pi pattern.

## Design goals

- **The Rack is home:** the unit boots to the Rack, the slots in use side by side (see **Home screen** below). The Patch screen, the browser with its navigator and detail on one screen, is one tap away from any slot; there is no separate playing mode. `MPE_RACK_HOME=0` makes the Patch screen home, as in release 1
- **One navigator for every engine:** on the Patch screen the top-bar engine slots in use (Surge, Sampler A, Sampler B) are tabs. A tab changes what the left navigator lists and what the main panel shows and controls; it never opens a second navigation system or mixes one engine's controls under another engine's name
- **Non-disruptive:** dark theme, minimal chrome
- **Every feature on-screen:** browse, settings, brightness, power (no encoder)
- **Borrowed patterns:** `PatchScanner`, `PatchLoader`, `SurgeMonitor`, favorites folder, last-patch restore from `patch_browser_ui.py`

Interaction model:

| **Left nav (expanded)** | **Patches** in current folder, or **Folders** after Up | Tap patch → load + detail on main |
| **Up** | Switch left nav to folder list | Does not load anything |
| **All** | Flat A–Z list of every patch (hearts show Quick Access) | Hides patch detail until a row is tapped |
| **Current** | When browsing another folder — jump to loaded patch's folder + patch list | |
| **< collapse** | Nav hides; `>` tab remains to expand | Main detail gets full width |
| **Main (right)** | Selected patch: **Vol**, **Tail**, and **Touch** faders; **Norm** when Norm. on; **Norm.** toggle | No back button — list is always on the left |

## Home screen: the Rack and the Patch screen

`Screen.BROWSER` is home and shows one of two views (`home_view`: `rack` or `patch`). The unit boots to the Rack. Settings, the routing sheet and every other modal close back to the view that opened them. With `MPE_RACK_HOME=0` the view is always the Patch screen and none of the Rack draws or takes a touch.

**Rack top bar** (left to right): the **Scenes** button, the **Looper tab**, the audio badge, **OUT**, CPU, **⋯** (Settings).

- **Scenes** (200 px, at the bar's left edge) reads **Scenes ▾** while no scene is loaded and the loaded scene's name once one is. A dot in the accent colour follows the name while anything the scene saves has changed since it loaded; the name stays (it is ellipsized, the dot never is). A tap opens the Scenes screen (see **Scenes** below).

- **OUT** is a bordered chip holding a speaker icon, the master Vol value and the level meter. A tap drops one master **Vol** fader under the chip; a tap anywhere else closes it. There is no Vol column on the cards.
- **Looper tab** is the looper HUD, with a looper glyph, and takes taps. It shows only while the Looper is switched on (Settings); with the Looper off there is no tab, no HUD and no clock tempo readout. **Show tempo bar** still hides the sweep inside it. On the Rack a tap opens the active slot's Patch screen with the looper songs pane open, and closing the pane (the tab again) returns to the Rack. On the Patch screen a tap toggles the songs pane; a collapsed navigator, or the All list, first returns to the folder list, because the pane lives in the navigator's carousel.

**Slot cards.** One card per slot in use. The header is two rows. The top row holds the small label (**SAMPLER A**) with the font or category on its own small line under it, across the card's full inner width (cut with an ellipsis to fit; the label is never cut), and at its right **×** (empty the slot, drawn as a bare X) and **⤢** (expand). The patch name has the row under it, across the card's full inner width, so the icons never cut it. Both icons are drawn bare with no filled box behind them (the touch target, 40 px or more, is invisible), and live **Level**, **Mod** and **FX** faders that write to that slot's own state whichever tab is active. The **FX** label on a collapsed card is a button the way the Patch screen's is (the small up caret after it marks it): a tap opens the effect list for that card's slot (the Rack stays up), so a change there affects that slot alone; the active slot does not move, and closing the list returns to the Rack. A drag starting on the label does nothing. The bottom row holds two bare text controls, no filled box, side by side: the controller control (a MIDI plug drawn as a shape, the controller names or **No controller**, and a caret drawn as a shape; opens the routing sheet for that slot) and **Patch ›** (opens that slot's Patch screen). Each is in the muted text colour at rest and turns to the accent colour while a finger is on it; each one's touch target is its whole half of the row (40 px or more tall), the controller's a little wider than Patch's. The card's heading takes no tap. A **+** column appears while fewer than three slots are in use: it starts the Sampler when it is off, or opens Sampler B's font list when B is empty (B joins the Rack once a preset is tapped). Expanding a card lays today's full fader panel (every fader, ★, Norm., the Mod knob switch, the FX label) into it, under the same two-row header; the header carries the patch name, so the panel has no big title of its own and its faders start right under the header and shrinks the other slots to strips; tapping a strip expands that slot, **⤡** restores the Rack. **One slot in use:** that slot is the open card by itself, with every control the expanded card has (Level, Patch mod, FX, Oct, Tail, Touch on Surge, Norm, the Mod knob switch, the heart, and the routing chip at the bottom left), filling the space beside the **+** column when one can be added. It has no collapse icon, and it is not a card the player opened: when a second slot comes, the Rack goes back to cards. A card opened from several slots keeps **⤡**.

**Emptying a slot** (the bare circled **×** on a Sampler card, the Rack only: the Patch screen has no such button; a long press on the card's heading, the label line or the name, does nothing, and neither does a tap there. A long press on a Sampler tab on the Patch screen still opens the same confirmation): a popup asks **Empty Sampler A?** with a memory line (**Frees ~N MB**, **Frees the font's memory** while an sf3's size is still being read in the background, since the popup never parses a font on the UI thread, or **Font stays loaded (used by B)**) and **Cancel** and **Empty** (Empty in the warning colour). Only **Empty** empties. Either Sampler slot can be emptied and the other keeps playing. The Sampler's on/off is in Settings only. An emptied A is recorded in its choice file as `@empty`, and an engine start honours it: B's font becomes the engine's first font; with both slots empty the engine starts on the default font, which no slot plays, and logs `Sampler A and B are empty`. Surge has no minus.

### Oct (slot octave)

Each slot (Surge, Sampler A, Sampler B) has an **Oct** fader: whole octaves, **−3** to **+3**, reading `0`, `+1`, `−2` and so on. It sits right after **Effect** on the Patch screen and the open Rack card, with its value under it and **Oct** on the fader names' line. It is a stepped fader: each of the seven steps is etched beside the track on both sides, a dark 2 px groove with a lit lower edge, every step the same depth as on an engraved panel, never across the track (the centre, 0, a little longer), the slot has no accent fill (it names a position, not an amount), the handle always rests on a step, and a drag moves it in whole octaves (it changes when the finger has taken the handle past half a step). Otherwise it is a fader like the others: a press never changes it (grab, never jump), the lift's drift is rolled back, and a double-tap puts it back to the loaded scene's Oct for that slot (0 with no scene, or when the slot plays another patch than the scene's). A collapsed Rack card does not show it: the card keeps Level, Mod and FX, the faders played often, and Oct is set from the open card or the Patch screen. An empty slot shows no Oct.

Each step is written as it happens, mid-drag included: the live file below is updated and the next note-on plays at the new Oct.

Use it to layer one keyboard across two slots at different octaves, for example a patch an octave down under another, without moving your hands.

- **Where the shift happens.** The MIDI router (`scripts/mpe-pressure-remap.py`) shifts note numbers by 12 × Oct on each target's leg, so one controller layered on two slots plays each at its own Oct. Note-on, note-off and polyphonic aftertouch are shifted; bend, pressure, CCs, timbre and the MPE channel assignment are not. A note shifted outside 0–127 is not sent, and neither is its note-off or aftertouch.
- **Held notes.** Every held note keeps the shift it started with: its note-off and aftertouch use that shift even if Oct, the route or the router's binding changes meanwhile, so no note sticks. The next note-on uses the new Oct. A key struck again while still held, after a step, first ends the note sounding at the old number. Two controllers on one slot keep separate records. A note's record goes when the note is ended some other way (the inputs close, its leg is released by a route change, or the controller sends CC 123 or CC 120 on its channel), so a stale record can never send an off that cuts another note.
- **A patch swap** in a slot puts its Oct back to 0 (by browse, by scene load, or any other path); reloading the same patch keeps it.
- **Scenes.** Oct is part of the scene: a change marks the loaded scene modified (the dot), save and overwrite store it (`octave` per slot; absent is 0, so older scenes load at 0 with no dot), and loading a scene applies it.
- **Live state.** `~/.patch_browser_rack_octave.json` (override: `MPE_RACK_OCTAVE_FILE`), `{"version": 1, "slots": {"surge": {"octave": 1, "patch": "/path/Lead.fxp"}}}`. The UI writes it on each step of the fader, a patch swap and a scene load; the router checks it every 50 ms (mtime, inode and size, since each write replaces the file) and reads it only when it changed. A value outside the range is brought back to it when read.

`patch_browser/rack_octave.py`, `patch_browser/mixer_controls.py` (`OctaveControl`), `patch_browser/touch_browser_octave.py` (the etched step marks); tests `tests/test_slot_octave.py`, `tests/test_slot_octave_router.py`.

### Scenes

A scene is a saved Rack: the Surge patch, whether the Sampler is on, Sampler A's and B's font and preset, each slot's **Level** and **Oct**, and the controller routing of every device the scene names. It never saves the looper, master **Vol**, the other faders or the effects (those stay per patch). Each slot's **Level** and **Oct** are saved, so a double-tap on either fader goes back to the loaded scene's value for that slot (**Level back to scene**, **Oct back to scene**) and the dot clears when nothing else differs. With no scene loaded, or when the slot plays another patch than the scene's, the double-tap keeps its plain default: Level follows Norm, Oct goes to 0. Norm, Tail, Touch, Mod and FX are not in a scene and reset as before. Scenes live in `~/.patch_browser_scenes.json` (override: `MPE_SCENES_FILE`), version 1: `scenes` (each with `id`, `name`, `auto_name`, `used` and the saved state), `current` and `next_use`. Only a missing file starts an empty list. A corrupt file is copied aside to `<file>.corrupt-<timestamp>` before the list starts empty. A file from a newer version is loaded read-only: its scenes are listed and load, and every save, overwrite, rename or delete is refused with **Scenes file is from a newer version**.

**The Scenes screen** (the bar's Scenes button) is a grid of 250×196 tiles, three across, scrolled by dragging; **✓** at the top right closes it. A finger that lands while the list still coasts only stops it (no load, no menu), and a press belongs to the tile it went down on even if the tiles shift under it.

- The first tile, always, **+ Save current as scene**, saves the Rack as a new scene, named from its contents: the first patch and how many more play (**Kick +2**; the tile lists them all), made unique with a number in brackets (**Kick +2 (2)**), and makes it the loaded scene.
- The scenes follow, most recently used first. A tap loads one and returns to the Rack.
- Tapping the loaded scene while it has changed (the dot) asks first: **Revert to <name>?** Revert reloads the saved version; Cancel keeps the changes. Any other scene loads without asking.
- To save over a scene, long-press it and pick **Overwrite with current**. There is no tile for it, so a stray tap cannot replace a saved scene.

**Loading** checks first and changes nothing if it refuses: a load still in progress, a font swap or a sampler restart included (**Still loading X**), or fonts that would not fit in memory (**Not enough memory for X**, or **X is too large for the memory**, judged by `font_memory.fit`). The memory check is always judged: the scene's fonts and the fonts the engine holds are estimated with `wait=True`, so an sf3 not parsed yet is parsed then, which can take a moment. Opening the Scenes screen starts those estimates (the listed scenes' fonts and the held ones), so a tap rarely waits. Missing files do not refuse: the slots that have them load, the others keep what they play, and a toast names what is missing. Then it sets Surge (only when the patch differs), writes the Sampler choices that change (a slot whose file already says the scene's preset is not written, so it hears no program change) and swaps the fonts once, starts or stops the Sampler, and rewrites the routes of the devices the scene names; other devices keep theirs.

A step that fails (Surge's load, a choice write, the Sampler's start or stop, the routing write) stops the load there: the later steps do not run, the scene is not made the loaded one, and the toast names the step with **Scene not loaded**. What was already written stays.

**Saving** never refuses. A scene within 300 MB of the memory budget (`font_memory.WARN_MARGIN_BYTES`) saves with **Saved. Close to the memory limit: it may not load later.** With the free memory or a font size not known yet, no warning is given (saving only; loading always judges).

**The dot** is recomputed only when the slot refresh's stamps change (the choice files, the Sampler's off file, Surge's patch, the routing file), so a quiet frame reads no file. Values are compared normalized: a legacy `sampler` route is Sampler A, a missing choice file is the default font, a preset that fell back plays the font's first. Surge's patch is compared by the identity the load used: its path, or its stable key when nothing is at the saved path any more (the patch moved and loaded by key).

**A long press on a scene tile** opens **Overwrite with current**, **Rename** and **Delete**, and the menu closes back to the Scenes screen. Rename uses the looper's name keyboard and refuses a name another scene already has (**Another scene has that name**); a renamed scene keeps its name when overwritten (an auto-named one is renamed from its new contents). Delete asks **Delete <name>?** first, with the line **This can't be undone.**; deleting the loaded scene sets the button back to **Scenes ▾**. The two action tiles have no menu.

`tests/test_rack_scenes.py`, `tests/test_rack_scenes_apply.py`, `tests/test_rack_scenes_ui.py`, `tests/test_rack_scenes_dot.py`, `tests/test_rack_scenes_menu.py`, `tests/test_scene_writes.py`

**Patch screen.** The top bar starts with **‹ Rack** (back to the Rack, closing the filter or looper pane on the way, so **Patch ›** always opens on the navigator), then the slot tabs, then the Looper tab, OUT, CPU and **⋯**. It has no audio badge: the tabs take its width (the Rack keeps the badge, and it opens the Audio settings there). **‹ Rack** is one line, as wide as its text and 40 px or more tall. Each tab is the patch name alone on one line (no slot label, no controller line: the controllers are the chip on the control card), as wide as the name needs; when the tabs together outgrow the bar, the widest give way first and a name that still does not fit ends in an ellipsis, and the names drop to the smaller font before any is cut. With the badge gone, three typical names fit whole with the Looper tab showing; very long names still end in an ellipsis. Release 1's tabs keep their two lines. The tabs are the slots in use plus the slot being browsed; none reads **Off** or **Empty**, because **+** on the Rack is how a slot comes back. The navigator header keeps Back, Current, All, Collapse and Filter; the Looper icon of release 1 is gone and its space stays empty. The patch title and the controls (faders and the row under them) sit on the page itself; the Soft theme draws no card behind them (the Flat theme keeps its plain panel). Release 1's Patch screen (`MPE_RACK_HOME=0`) is the same code. The row under the faders is the same for every slot: the routing chip at the left (Rack on), then the **Patch mod** switch, the **Norm.** toggle and the heart at the right, all on one line in 40 px touch targets. In the Soft theme a toggle is its switch (a recessed track and a raised knob, lit at 45 degrees; the label sits beside it with no face), the heart is its icon, and the routing chip is bare until pressed. The folder name above the list is a plain label, and a list's scroll strip is a recessed slot with a quiet grey thumb that turns the accent colour only while held. The switch hugs its label, so its right end is the fixed place; a long label grows leftwards and stops short of the chip. The Sampler has no **Norm.** toggle (its Norm is a fader), so that place stays empty and nothing else moves.

## Hardware

| Piece | Reference spec |
|-------|----------------|
| **Panel** | **Freenove 5″ IPS DSI touch** — [B0B455LDKH](https://www.amazon.ca/dp/B0B455LDKH) / FNK0078A, **800×480**, 5-point capacitive |
| **Touch controller** | **EDT FT5x06** on reference units — kernel driver `edt_ft5x06`; UI reads evdev directly ([`patch_browser/touch_evdev.py`](../patch_browser/touch_evdev.py)) |
| **Connection** | MIPI DSI ribbon — Pi 5 **CAM/DISP**, Pi 4 **DISPLAY** (no HDMI) |
| **Display overlay** | `dtoverlay=vc4-kms-dsi-7inch` on reference Pi 4/5 units — verify with `kmsprint \| head` |
| **Compute** | **Pi 5 recommended** for player builds; Pi 4 = measurement/clone baseline — [`PI5-SESSION-CLOSEOUT-2026-08-23.md`](measurements/PI5-SESSION-CLOSEOUT-2026-08-23.md) |
| **Pi power** | USB-C PSU **works**. **GPIO 5V/GND recommended** when desk-tethering — frees USB-C for PC connection + `usb-host` audio ([`USB-AUDIO-PASSTHROUGH-SPIKE.md`](USB-AUDIO-PASSTHROUGH-SPIKE.md)) |

- Same USB audio + MPE MIDI stack as the encoder build
- **No encoder or OLED** on the touch build
- Optional **SmartiPi Touch** case; Freenove kit includes a desk stand
- Generic HDMI+USB touch monitors and **7″** panels are **not validated** for this UI

## Software prerequisites

On the touch Pi:

```bash
sudo apt update
sudo apt install -y python3-pygame libsdl2-2.0-0 libsdl2-image-2.0-0 libsdl2-mixer-2.0-0 libsdl2-ttf-2.0-0
cd ~/MPE-Module
pip3 install -r requirements.txt
```

Ensure Surge CLI and patch symlinks are already set up ([`BUILD-FROM-ZERO.md`](BUILD-FROM-ZERO.md)).

### Display / KMS

The touch browser uses **pygame + SDL KMS** (no full desktop required):

```bash
# Test manually (windowed — useful over SSH with desktop)
MPE_TOUCH_WINDOWED=1 ./scripts/start-touch-patch-browser.sh

# Fullscreen on the Pi console
./scripts/start-touch-patch-browser.sh
```

If the screen stays black, check:

```bash
ls /dev/fb* /dev/dri/*
journalctl -u touch-patch-browser -n 50
```

On Trixie (and recent Pi OS releases), your `config.txt` may need the vendor overlay for your specific panel (DSI) or HDMI `config.txt` timings. For sysfs brightness, add `dtoverlay=rpi-backlight` when supported. **HDMI 5" kits** sometimes have no software backlight — the slider will show unavailable; use the panel's physical control if present.

## Screen recording for demos

Camera recording of the panel picks up glare. The touch UI runs on **pygame kmsdrm** (not `/dev/fb0` — that is the Linux text console).

**On the Pi** (one-time: `sudo apt install -y ffmpeg`):

```bash
cd ~/MPE-Module
./scripts/record-screen.sh              # → ~/mpe-demo-<timestamp>.mkv
./scripts/record-screen.sh ~/Videos/x.mkv 24   # custom path + 24fps
```

Use the touch screen normally. **Ctrl+C** stops recording and restarts the browser without the record hook.

Pull the file (quote the remote glob in zsh):

```bash
scp '<pi-user>@raspberrypi.local:~/mpe-demo-*.mkv' ~/Videos/
```

Convert to mp4 if needed: `ffmpeg -i in.mkv -c copy out.mp4`

Implementation: `record-screen.sh` starts ffmpeg on a named pipe; the browser pipes RGB24 frames after each `display.flip()` when `/tmp/mpe-screen-record.env` is present. Does not capture the physical finger — only pixels on screen.

## Brightness

Controlled via Linux backlight sysfs:

```bash
# Quick test
echo 128 | sudo tee /sys/class/backlight/*/brightness
ls /sys/class/backlight/
```

The UI slider writes the same path and persists percent to `~/.patch_browser_brightness.json`.

**Permission fix (recommended once):**

```bash
# Allow the Pi user to set brightness without sudo for every drag
echo 'SUBSYSTEM=="backlight", RUN+="/bin/chmod 666 /sys/class/backlight/%k/brightness"' | \
  sudo tee /etc/udev/rules.d/99-backlight-permissions.rules
sudo udevadm control --reload-rules
sudo udevadm trigger
```

Without this rule, the slider may show “Brightness control unavailable” — power actions still use `sudo` like the encoder build.

## systemd service

Both browser units are installed by `configure-pi-paths.sh`. Which one **boots** is controlled by **`MPE_UI_MODE`** in `/etc/mpe/mpe.env`:

| `MPE_UI_MODE` | Enabled | Disabled |
|---------------|---------|----------|
| `oled` (default) | `patch-browser.service`, `boot-animation.service` | `touch-patch-browser.service` |
| `touch` | `touch-patch-browser.service`, `touch-boot-animation.service`, `mpe-shutdown-splash.service` | `patch-browser.service`, `boot-animation.service`, `shutdown-animation.service` |

On the SmartiPi Pi, set in `config/mpe.env` then reconfigure:

```bash
MPE_UI_MODE=touch
cd ~/MPE-Module
./scripts/configure-pi-paths.sh --local --force
systemctl is-enabled patch-browser touch-patch-browser
```

Only one browser UI should talk to Surge over OSC.

### Boot / restart — branded splash (no console flash)

On the SmartiPi DSI panel, **KMS/DRM keeps the last pygame frame** when `touch-patch-browser` stops or before the new process flips the display.

**Touch boot sequence** (`MPE_UI_MODE=touch`):

1. `touch-boot-animation.service` — starts before `getty@tty1`, claims DRM, loops the branded splash until the browser takes over.
2. `touch-patch-browser.service` **`ExecStartPre=prepare-dsi-display.sh`** — cooperative handoff + stop boot splash, kill stale pygame holders, wait for DRM release (prevents `kmsdrm not available` restart loops).
3. `start-touch-patch-browser.sh` — does **not** stop the splash or clear the framebuffer (that would release DRM and flash the console).
4. `touch_patch_browser.py` — cooperative handoff from the boot splash, paints boot splash immediately on kmsdrm, keeps an **indeterminate spinner** during patch scan, then draws the UI and signals ready (no percentage bar). On acquire failure, exits cleanly without orphaning DRM.

**Kernel console on DSI:** run once on the Pi (requires reboot):

```bash
sudo ./scripts/apply-dsi-cmdline (default keeps `console=tty1`; use `--strip-tty1` only with serial recovery).sh
```

This adds `console=serial0,115200 fbcon=map:0` to `/boot/firmware/cmdline.txt` and removes `console=tty1` when present so boot messages go to serial and fbcon stays off the panel. A timestamped backup is saved beside the original file.

**Calibration handoff:** the browser paints **Starting calibration…**, flips, and `exec`s `calibration_loader.py`. The loader paints on its first frame (`paint_immediate`) before heavy init. On exit it shows **Returning to patch browser…**, re-arms `touch-boot-animation`, then async-restarts the browser.

**Shutdown:** Power menu confirm starts `mpe-shutdown-splash.service`, then `systemctl poweroff` / `systemctl reboot`; the browser exits cleanly — splash is **not** held in-process. See [`SHUTDOWN.md`](SHUTDOWN.md). `mpe-shutdown-splash.service` uses Plymouth-like ordering (`Before=systemd-poweroff.service`, `TimeoutStopSec=infinity`) for UI and non-UI halt/reboot.

**Shutdown timing:** User services (Surge, browser, gadget) use bounded `TimeoutStopSec` so a stuck daemon cannot block poweroff for minutes. The shutdown splash unit is **not** bounded — it stays up until power is cut. After a test shutdown, on the next boot run `./scripts/shutdown-analyze-last.sh` to compare `Stopping`/`Stopped` lines in the previous boot journal and `/tmp/mpe-shutdown-splash.log`.

Implementation: `patch_browser/dsi_splash.py`, `touch_boot_splash.py`, `touch_shutdown_splash.py`, `scripts/prepare-dsi-display.sh`, `scripts/apply-dsi-cmdline.sh`. OLED builds keep `boot-animation.service` / `shutdown-animation.service`.

**Ready flag:** `/run/mpe-touch-browser-ready` is written after the browser's first full UI frame (post boot splash).

**Update ready flag:** `/run/mpe/browser-ready` is written once per start, after the first full frame and once no last-patch restore is pending (`patch_browser/update_ready.py`). The update's health check waits for it (`docs/IMAGE-LAYOUT.md`, "Trial boot, commit and rollback").

## Config

Same `/etc/mpe/mpe.env` as the encoder build:

| Variable | Purpose |
|----------|---------|
| `MPE_UI_MODE` | `oled` or `touch` — which patch browser systemd enables at boot |
| `MPE_BOOT_SPLASH_SECONDS` | Max in-app boot splash duration (default 3; min 1.2) |
| `MPE_FAVORITES_NAME` | Quick-access folder under Surge user patches |
| `MPE_TOUCH_WINDOWED` | Set `1` for windowed dev mode |
| `MPE_RACK_HOME` | On unless set to `0`. `0` gives release 1's UI: the Patch screen as home, the Looper icon in the navigator header, no Rack. Read once at UI start |

## Development on this repo

```bash
python3 -m py_compile touch_patch_browser.py patch_browser/backlight.py
MPE_TOUCH_WINDOWED=1 python3 touch_patch_browser.py
```

Spec: [`Documents/specs/touch-patch-browser-spec.md`](../Documents/specs/touch-patch-browser-spec.md)

## Mixer faders

The patch detail pane uses a **vertical fader strip** (mixing-board style) instead of a thin horizontal slider.

**Order.** The faders a Rack card shows come first, in the card's order: **Level**, **Mod** (the Patch mod fader; the knob switch still says **Patch mod**), **Effect** (**FX** on the card). The ones the Rack hides follow, **Oct** first and then the rest in their own order: **Tail**, **Touch**, **Norm** on Surge, **Tail**, **Norm** on a Sampler tab. The rule is `mixer_controls.panel_order`, from the Rack's own list (`RACK_FADERS`) and `HIDDEN_FIRST`, so it holds for every engine's panel.

**Canon — three different zero semantics** (do not conflate Tail and Touch):

| Fader | Scale | At rest (no user override) | Double-tap reset |
|-------|-------|------------------------------|------------------|
| **Vol** | −∞…0 dB | Last volume | Default level (0 dB) |
| **Level** | ±30 dB around Norm | Follows Norm (+0.0) | The loaded scene's Level for this slot; with no scene, or one that does not hold the slot's patch, follows Norm |
| **Oct** | −3…+3 octaves, stepped | **0** | The loaded scene's Oct for this slot; otherwise **0** |
| **Tail** | −50…+50 | **0** (patch-as-loaded) | **0** |
| **Touch** | −50…+50 | **Cal anchor** (maps `cal_floor` 0→0, max→+50) | **Cal anchor** |
| **Norm** | dB (e.g. −12…+24) | Calibrated gain | Calibrated gain |

Per-fader detail:

- **Vol** — drag the handle up/down (top = 0 dB, bottom = mute). Per-patch trim; persists to `~/.patch_browser_volume.json`. Display is **dB attenuation** (−∞ at bottom, **0** at top) with even dB steps across travel.
- **Tail** — per-patch multiplier on amp envelope **sustain, decay, and release** (both scenes). Under the hood: **0.25×–4.0×** via log mapping; fader shows **−50…+50** with **0** at center (patch-as-loaded). Double-tap resets to **0**. Persists in `~/.patch_browser_hold.json`. The multiplier scales a baseline that is the patch as authored: the amp envelope's values read from the patch file's XML (decay and release normalized from Surge's -8..5 range, as OSC uses them), never Surge's live envelope, which right after a load can still be the outgoing patch's or this one's already stretched. The file is read again when it changes on disk (its mtime and size are kept with the baseline) and for a baseline stored before that, which may have compounded.
- **Touch** — per-patch **MPE pressure floor** (light press vs full press). Fader shows **−50…+50**. **Handle position = cal anchor + user trim** (`touch_fader_value` in `patch_pressure.py`): calibration sets the anchor; drag applies trim (negative = less lift than cal). Stored as `cal_floor` + optional `user_touch_offset` in `~/.patch_browser_pressure.json`. Double-tap clears trim and restores the cal anchor. Live remapping: `mpe-pressure-remap.service`.
- **Norm** — per-patch normalization gain (dB); visible only when **Norm.** is checked. Double-tap resets to calibrated default.
- **Patch mod** — an on-screen mod wheel: sends CC 1 (0…127) to Surge over OSC `/cc`, whatever the switch says. With `MPE_FX_HOST` on, the handle also follows the hardware knob while the knob drives the patch; fader and knob are two inputs to the same value, and the last move wins. Not stored per patch: it is a performance value, kept across patch loads and resent to Surge on each load. Double-tap resets to 0. A patch with no mod-wheel routing (the one that hides the **Mod knob** switch) greys it out: it shows 0, ignores touches and sends Surge nothing, not even the resend; the kept value comes back on the next patch that routes the wheel.
- **Effect** — the FX chain's one depth (0 = bypass); visible only with `MPE_FX_HOST` on. A request to the remapper, which is the only process that talks to the FX host; the handle follows the depth in force, so it moves when the hardware knob does. Its label names the enabled effects in the order they run (**Tube+Chorus**; the drive is **Tube** here to save room, **Tube drive** in the list), or counts them when the names do not fit (**3 FX**), or says **No FX**. Tap the label (the small up caret after it marks it as a button) for the effect list: each row is a checkbox and name (a tap switches that effect on or off) beside a level slider, 0–100 % with the value shown, and the panel stays open until the check button at the top right or a tap outside it. The effects run in series, Tube drive → Auto-wah → Phaser → Flanger → Chorus → Rotary → Tremolo, one row each in that order (seven 44 px rows, the close check button at the top right beside the title); each plays at the fader's depth times its own level, so the fader and the knob move them all and they keep their proportions (all at 100 % is one shared depth, as before). Dragging a level is heard as you drag. An unticked effect's slider is greyed out, takes no touch, and keeps its value for when it is switched back on. Switching one on or off moves no depth and no level. Each patch keeps its enabled effects, its depth and its levels (`~/.patch_browser_fx.json`, written about a second after the last move and before the next patch load). Effect state is entirely per patch: a patch never set, or one stored without a depth, plays the factory default (no effect, depth 0, every level 100 %), never what was used last; an entry stored before levels existed plays every level at 100 %, as it sounded, and one stored before the rotary and the auto-wah keeps its mask, depth and five levels, with those two off and at 100 %, and the picker writes no global default. With no effect ticked the fader is greyed out the way Patch mod is for a no-wheel patch: it shows 0 and ignores touches, and the knob routed to the effect moves nothing (it is still taken from Surge). Neither touches the patch's stored depth, so ticking an effect again brings that depth back; the label still opens the effect list. The test is `fx_policy.effect_inert`. Double-tap resets to 0.
- **Sampler A and Sampler B** are two tabs over one FluidSynth. B reads **Empty** until a preset is chosen on its tab, and emptying it (release 1: a long-press on B's tab offers **Empty this slot**; with `MPE_RACK_HOME` on, the **−** button asks **Empty Sampler B?**) (the sampler restarts only when B's font was loaded just for B). Both tabs list the same fonts and share Quick Select and the per-preset settings (Norm, Tail, effects); each keeps its own place in the navigator, its own preset and its own effect depth. A font the engine already holds, for either slot, is a preset change with no restart; any other font restarts the sampler and cuts both slots briefly (the loader toast shows it).
- **On a Sampler tab** the same controls come from the Sampler's provider, on the same models, with these differences. The strip is Level, Patch mod, Effect, Oct, Tail, Norm (no Touch). The effect list is two rows, Reverb (CC 91) and Chorus (CC 93), each a send of the Effect depth times its own level, with no Dry bass slider. The Mod knob switch is the same two-way switch and is always shown; Patch mod sends CC 1 to FluidSynth (vibrato in most GM fonts). Vol moves the USB DAC in device mode and Norm alone sets the engine's level; with no hardware volume the engine follows Vol as well (MIDI CC 7 = Vol trim x Norm, 100 is unity). Tail multiplies decay and release as SoundFont NRPN offsets. Everything is stored per preset in the Sampler's own files, never Surge's. A font's first load shows the loader toast (**Loading <font>**, then **Ready** when the engine reports the font in memory); a preset in the font already loaded is instant. **Memory guard:** before a font is loaded the browser estimates what it will take (`patch_browser/font_memory.py`: an sf2 is its file size plus 5%; an sf3 is its decoded frames, read from the samples' Ogg pages, times 2 bytes, or 6 times the file when it cannot be read) against what the engine could hold after a restart (free memory, plus what the loaded fonts give back, less a 400 MB reserve). A font that does not fit beside the other slot's font shows its rows greyed with **over memory**; one that does not fit even alone shows **too large**. Greyed rows stay listed and ignore taps; a font the engine already holds is never greyed. One file is one font however its path is spelled (a library root reached through a symlink, or the ready marker's own spelling): the guard compares fonts by their resolved path, so a held font is recognised as held and its memory is counted once.
- **Mod knob** switch (same row as **Norm.**, only with `MPE_FX_HOST` on) — what the hardware mod wheel or knob (CC 1) drives for the loaded patch: off = patch first, on = effect. Its label is only where the knob goes now, named after the fader it moves: **Patch mod**, or the Effect fader's label (the effect names, a count, or **No FX**). The toast on a flip still reads **Mod knob → …**. A patch with no mod-wheel routing sends the knob to the effect whatever the switch says, so the switch is not shown for it at all (no drawing, no hit area; **Norm.** and the heart stay where they are). The knob still drives the effect. Flipping it only changes where the knob goes: the effects keep their depth and Surge keeps its mod-wheel value. The patch keeps the switch's position; a patch never switched follows the **Mod wheel** default in System settings. The rule lives in `patch_browser/fx_policy.py`. The row is as wide as its label plus the switch, with a 10 px gap between them (`MOD_WHEEL_LABEL_GAP`); the touch target is that whole row, 40 px or more tall, on the Patch screen and on the Rack's expanded card alike.
- **Knob pickup** (with `MPE_FX_HOST` on) — scaling pickup, the law the APC column faders use (`patch_browser/fader_pickup.py`). After a patch load, a switch flip or a move of either fader on screen, the knob's first move changes the value in force at once, in the direction turned, by the share of the remaining knob travel it covered; it never jumps to the knob's position, and at either end of travel the value meets the knob (fully down is 0, fully up is full). Switching an effect on or off changes nothing for the knob, because the depth in force has not moved. The faders always show the value in force, not where the knob is.
- Touch **down + drag** on a fader; release does not trigger nav taps underneath.
- **Grab.** Faders and sliders (the brightness, colour-picker and effect-list ones too) grab and never jump: a press leaves the value alone, nothing moves until the finger moves, and then the value follows the finger's displacement from the press point. Nothing is written until the finger has moved more than 4 px from the press, so a tap (even with lift drift) changes nothing, and past the end of a track the grab re-anchors there so a reversal moves the value at once. There is no tap-to-jump; double-tap reset is unchanged.
- **Lift-off.** The panel reports only when the position changes and sends no position at the lift, so a finger rolling off the glass shows as a pixel or two of drift in the last ~50 ms. Drift in the last 80 ms (`LIFT_WINDOW_S`) is undone: if every report in that window stays within 4 px (`LIFT_JITTER_MAX_PX`) of the last report before it (drift into a track end included; a bigger move stands), the value goes back to the one held before the window, and that is the value saved. A silent hold protects everything before it, and any other release keeps its last value (`patch_browser/lift_rollback.py`, constants `LIFT_*` in `touch_ui_constants.py`). Reports are timed when the evdev reader receives them, not when the main loop drains them.
- A button acts only if the press also began on it. A swipe that starts in the navigator list (a scroll, or a catch during momentum) and is lifted over a header button, the top bar or anything else presses nothing; neither does any press that travels more than about 28 px before it lifts. Both input paths (the evdev bridge and SDL pointer events) share `_press_may_tap`.
- A fader takes a press on its track only (the thumb travels inside it), across the column's width. The value and name lines under the track are text: a tap on them moves nothing, on the Patch screen, the Rack's cards, strips and open card, and the Vol popover alike. The Effect fader's name is the effect-list button.
- **Norm.** — label-left / checkbox-right toggle for per-patch loudness normalization (see [`PATCH_NORMALIZATION.md`](PATCH_NORMALIZATION.md)).

Brightness in **System settings** is a read-only row (current **%**); tap opens a modal with a large slider and presets (not mixed into the scrollable settings list).

## Touch input (evdev)

Scroll and tap use a **Linux evdev bridge** (`patch_browser/touch_evdev.py`) that reads the panel's `/dev/input/event*` device directly and forwards `SYN_REPORT` to pygame. SDL's synthetic touch events were unreliable on the SmartiPi stack (missed drags, scroll fighting fader grabs). Drag thresholds on list scroll vs mixer fader are tuned separately.

Set `MPE_TOUCH_EVDEV=0` to fall back to SDL-only input (debugging).

## Per-patch normalization

- **Norm.** — label-left / checkbox-right on the patch detail pane; persists per patch stem in `~/.patch_browser_normalization.json` (calibration data kept when toggling off). Greyed out when global normalization is off.
- **Calibrate missing patches** / **Force full re-calibration** — System settings (⋯) → confirm modal → loader on DSI. See **[PATCH_NORMALIZATION.md](PATCH_NORMALIZATION.md)**.

**Calibration handoff:** launching calibration from the touch browser sets `MPE_CALIB_FROM_BROWSER=1` before `exec` into `calibration_loader.py` (direct Python exec — no bash gap). Teardown must not stop `touch-patch-browser` synchronously (same systemd main process) and schedules an async restart instead. Constant and invariant live in `patch_browser/calibration_constants.py` and `calibration_teardown.py`.

## System settings (⋯)

Right-side **slide-out panel** (tap **⋯**, tap outside the panel, swipe right, or **×** to close). Centered modals (Theme, Wi‑Fi, brightness, audio pickers, power, calibration confirm) also close when you tap the dimmed backdrop outside the panel. The settings body and Wi‑Fi network list show **edge fades** when more rows are off-screen (standard scroll-overflow cue). Scrollable body; **Power…** fixed at the bottom with a divider. Row buttons and toggles activate on **finger up** (same tap-vs-scroll thresholds as the patch list) so you can scroll without triggering rows under your finger. Confirm modals (calibration, power) use the same up-to-activate pattern.

UI preferences persist in `~/.patch_browser_ui.json` (see [UI theme](#ui-theme-system-settings--theme)).

Sections are grouped top-to-bottom:

### Sound

- **Audio…** — drill-in sub-screen (chevron shows live summary: profile · buffer · sample rate).
  - **USB Audio** profile toggle (Analog vs USB host); header badge matches. Background switch with overlay — see **[USB-AUDIO-HOST.md](USB-AUDIO-HOST.md)**.
  - **Buffer** — preset picker (32–2048 samples) + approximate latency; restarts Surge ([#44](https://github.com/MitchSchwartz/MPE-Sound-Module/issues/44)).
  - **Sample rate** — **44.1 kHz / 48 kHz** picker; persists to `/etc/mpe/mpe.env` and restarts Surge (+ USB gadget when **usb-host**) ([#39](https://github.com/MitchSchwartz/MPE-Sound-Module/issues/39)).
  - **Dynamic voice limit** — poly governor toggle. Reads jack deadline load in v2; see **[POLY-GOVERNOR.md](POLY-GOVERNOR.md)**.
  - **Patch normalization** — master toggle for all per-patch Norm controls.
  - **Calibrate missing patches** / **Force full re-calibration** — confirm modal → loader on DSI. See **[PATCH_NORMALIZATION.md](PATCH_NORMALIZATION.md)**.

Tapping the header **Analog/USB** badge opens settings directly on this Audio sub-screen.

- **MIDI routing** — one row per connected controller, with one segment per slot: **Surge**, **A**, **B**. B is greyed (and takes no taps) while Sampler B is empty, and both Sampler segments while the sampler is off, each with a one-line note. At the right end of each row a **Layer** switch (the whole label and switch is the touch target) sets its mode, saved per controller. **Layer off** (the default): the slots are single-select and a tap moves the controller to that slot. **Layer on**: each slot shows a checkbox and a tap ticks or unticks it, so one controller plays several. Unticking the last slot leaves the controller **unassigned**: it plays nothing, to Surge or either Sampler, and its row shows no slot selected (the router releases anything it was holding). Turning Layer off with several ticked keeps the first one that can play, in Surge, A, B order, and drops the rest; turning it off on an unassigned row leaves it unassigned until a slot is tapped. The same sheet opens from the **controller chip** at the bottom left of the Patch screen's controls (the Rack card's controller control, same look: a MIDI plug, this slot's controller names or **No controller**, a caret; it turns to the accent colour while a finger is on it; 40 px or more tall). With the Rack on, a tap on the active top-bar tab does nothing and another tab still switches. Release 1 (`MPE_RACK_HOME=0`) has no chip: its sheet opens from the **controller line** under the active tab (`category · controllers` for Surge, `font · controllers` for a Sampler tab), and tapping elsewhere on a tab still switches tabs. With a scene loaded, every controller the scene names that is not connected is listed after the connected rows, greyed, with its saved route and the note **In this scene · not connected**. Its segments and Layer switch take no touch yet, and a tap on the row toasts **<name> is in this scene but not connected**. They also stand in for the empty text when nothing is connected. **Done** returns to the screen that opened it. A controller layered on several slots plays each at that slot's **Oct** (see **Oct (slot octave)**).
- **Sampler** and **Looper** switches — each engine on or off, kept through a reboot. The Sampler row appears only on a unit that has one, and switches both Sampler slots (A and B share one process). Off stops it; on restarts it onto the saved SoundFont with the loader toast. Tapping a Sampler preset while it is off starts it too.

### Display

- **Brightness** — shows current **%**; tap opens a modal slider + presets (25/50/75/100, Reset).
- **Theme…** — base theme, accent style, accent color. See [UI theme](#ui-theme-system-settings--theme).

### Network

- **Wi‑Fi** — current SSID subtitle; tap to scan/connect via NetworkManager (venue recovery, no SSH).

### Advanced (expand/collapse — full-row tap target)

- **CPU meter** — toggle header bar meter (default on).
- **Restart Surge** — when status is not healthy.

**Header CPU meter** (when enabled): compact bar left of **⋯**. Polls ~5 Hz on a background thread. Uses **`/proc` CPU time for `surge-xt-cli`** (Surge has no documented CPU OSC). Semantic green → yellow → red even in Monochrome accent style.

## UI theme (System → Theme…)

*Last updated: 2026-08-01 (America/Toronto)*

The touch UI uses a **single live theme system** in `patch_browser/ui_theme.py`. Accent, text, and muted colors are module-level knobs updated from saved preferences; `Theme` surface tokens (background tiers, overlays) come from the selected **base theme**.

**Where it applies:** patch browser, **boot splash**, **shutdown splash**, and **calibration loader** all call `reload_theme_from_prefs()` at paint time so load/return screens match the active accent and style.

### Flow

1. **Theme** modal — base theme, accent style, accent preview + **Choose color…**, **Done** / **Cancel**
2. **Accent color** screen — preset swatches, **Saved** custom colors (× to delete), **+** custom picker, **Back**
3. **Custom color** picker — live preview, **Red / Green / Blue** sliders, **Save** (primary), **Delete** (when editing a saved color), **Back**

Changes preview live in the modal; **Done** on the Theme screen writes theme prefs. **Save** on the custom picker writes to the saved palette immediately.

### Base theme

One row, three options:

| Value | Label | Surfaces |
|-------|-------|----------|
| `soft` | Soft | Matte grey (`#1D1E21` page, `#232428` cards). One light falls from the top left, 35° from straight up: every raised shape, tall or wide, is lit along its top and left edges and shadowed along its bottom and right ones, handing over on the two corners where its outline turns across the light; recessed shapes the other way round. Cards are flat with a soft, wide edge; buttons and chips are raised a little, fader caps more firmly; fader slots and value wells are recessed with soft inner edges. Faders fill with the accent from the foot to the cap; values sit in small dark wells. Cards never take the accent: every Rack card is the same neutral grey, the open card one step lighter and the strips beside it one step darker. Each Rack slot's controls (fill, cap line, value text, pressed chips) use its own shade of the accent: Sampler A the accent itself, Surge and Sampler B one hue step either side of it (toward blue and toward pink on the default purple) at the same lightness, keeping as much of its colour strength as the screen can show. An accent with no hue (white, a grey, black) steps lightness instead: Surge darker, Sampler B lighter. The Patch screen uses the shade of the slot it shows, including its tab; the top bar, Settings and popups use the accent itself. |
| `standard` | Flat | The flat dark panel (`#0A0A0C` family), as before Soft |
| `oled_black` | Black | True-black content + tiered elevation (see table below), flat |

Persists as `theme_mode` in `~/.patch_browser_ui.json`. A prefs file with no `theme_mode`, or an unknown one, gets **Soft**; a stored `standard` stays Flat. Soft is not offered on black: its shadows need a mid-grey surface.

Accent style and accent color work on all three. On Soft, **Minimal accent** gives near-white names and grey labels; **Monochrome** tints the text with the accent as on the other bases. Soft's purples (fader fill, cap line, value text, pressed controls) are tones of the chosen accent color.

Soft draws only: geometry and touch targets are the same as Flat. The three shadow strengths (card, button, cap) are named presets in that file. Its shadows are rendered once per shape and size, with no colour in them, and kept in a byte-bounded cache (`patch_browser/soft_skin.py`, 4 MB ceiling); the pieces a fill or accent colours (a small shape with its fill, a big face, a cap's glow, a fader's gradient) are built from those shadows into a second 1 MB cache. Both are dropped when the base theme changes. A steady frame is blits and builds nothing; a new accent (a slider drag) builds only the coloured pieces, never a shadow.

### Accent style

| Value | Label | Behavior |
|-------|-------|----------|
| `monochrome` | Monochrome | Labels, chrome, heart (favorited), and most UI accents use the chosen accent color |
| `minimal` | Minimal accent | Near-white/gray **text** and **muted**; accent color on interactive chrome only (sliders, checkbox fills, primary buttons) |

Legacy pref `accent_style: "full"` loads as `monochrome`.

**Exceptions (always accent-colored):** patch **loaded** dot in the nav list (`theme.accent`); **ok** success text (e.g. calibration done). Regardless of accent style.

**Exceptions (semantic, not accent):** **danger** destructive labels and confirms (red); **CPU meter** bar (green → yellow → red).

### Accent color

- **Presets:** Purple, Blue, Violet, Teal, Amber, Rose (`ACCENT_PRESETS` in code)
- **Saved custom colors:** up to 12 entries in `custom_accent_colors` (each `{ "id", "name", "rgb" }`)
- **Custom picker:** RGB sliders; **Save** adds/updates palette; **×** on a saved swatch deletes

Persists as `accent_rgb` (3 integers) and `custom_accent_colors` in `~/.patch_browser_ui.json`.

Example:

```json
{
  "theme_mode": "oled_black",
  "accent_style": "monochrome",
  "accent_rgb": [127, 27, 228],
  "custom_accent_colors": [
    { "id": "a1b2c3d4", "name": "#ff0088", "rgb": [255, 0, 136] }
  ],
  "show_cpu_meter": true
}
```

### Modal button hierarchy

One **primary** (accent fill) commit button per dialog; dismiss actions stay neutral.

| Role | Visual | Examples |
|------|--------|----------|
| Primary | Accent fill | Done, Save, Start |
| Dismiss | `surface_alt` | Cancel, Back |
| Destructive | Danger fill / label | Confirm shutdown, Delete |
| Secondary | `surface_alt` row | Choose color…, Power menu rows (Shutdown/Restart use danger **text**) |

### OLED dark surface tiers

OLED mode follows the usual **Material / iOS dark** pattern: **tiered surfaces + subtle elevation**, not hard outlines. Overlays use a **~50% black backdrop dim**; panels sit on a brighter surface tier so they read above true-black content.

**Status indicators** (header **USB** / **Analog** badges, CPU label): **text only — no box, border, or outline.** Order left→right among readouts: **USB/Analog** · **CPU** · **⋯**. Patch title stays on the left.

| Token | Role | Before (flat) | After (tiered) |
|-------|------|---------------|----------------|
| `bg` | Canvas / main content | `#000000` | `#000000` (unchanged — OLED power) |
| `surface` | 1dp — status bar, nav | `#000000` | `#060608` |
| `surface_elevated` | 2dp — settings panel, modals | *(same as surface)* | `#0A0A0E` |
| `surface_content` | Patch detail pane | *(same as surface)* | `#000000` |
| `surface_alt` | Row hover / selected | `#121216` | `#0E0E12` |
| Overlay | Backdrop behind panels/modals | mixed 120–200 α | `#000000` @ 50% α |
| Hairline | Optional header separator | none | `#FFFFFF` @ ~9% (header bottom only) |

Implementation: `patch_browser/ui_theme.py` (`OLED_BLACK_THEME`, `apply_theme_preferences`, `reload_theme_from_prefs`); elevated panels get an optional **1px top highlight** (light falloff, not a border). Tests: `tests/test_ui_theme.py`, `tests/test_touch_browser_smoke.py`.

## All patches view (#10)

From the folder list, tap **All** in the left nav header:

- **Flat list** of every scanned patch, sorted A→Z
- **Folder name** shown as a subtitle on each row (not used for navigation)
- **♥ / ♡** — filled heart if the patch is already in Quick Access (`MPE_FAVORITES_NAME`); indicator only (toggle still on patch detail after load)
- **A–Z rail** on the right — tap a letter to jump scroll to that section
- Tap a patch → loads in Surge and shows the detail pane (Vol, Tail, Touch, Norm.)
- **Up** returns to the folder list

Spec: [`Documents/specs/touch-patch-browser-browse-ux-spec.md`](../Documents/specs/touch-patch-browser-browse-ux-spec.md)

Epic (instruments, favorites v2, nested nav): [`Documents/specs/touch-browser-instruments-favorites-spec.md`](../Documents/specs/touch-browser-instruments-favorites-spec.md)

## Browse navigation transitions (#24)

All left-nav mode changes go through `_enter_nav_mode()` in `patch_browser/touch_browser_nav.py`. It owns:

- `left_nav_mode` and optional `browse_folder_index` / `left_nav_collapsed`
- A–Z rail capture cleanup when leaving All patches
- All-patches scroll snapshot / restore
- `_relayout()` when geometry changes (enter/leave All patches); otherwise `_update_nav_list_geometry()` + `_refresh_lists()`

| From | Action | To | Notes |
|------|--------|-----|-------|
| FOLDERS | Tap folder row | PATCHES | List scroll reset to top |
| FOLDERS / PATCHES | Tap **All** | ALL_PATCHES | Nav widens; main detail hidden (`main_rect.w = 0`) |
| ALL_PATCHES | Tap **◀** | FOLDERS | Scroll position saved for next All visit |
| PATCHES | Tap **◀** (at category root) | FOLDERS | Top-level folder list |
| PATCHES | Tap **◀** (inside subfolder) | PATCHES | Back one level (`browse_inner_segments` pop) |
| PATCHES | Tap subfolder row (`Name  >`) | PATCHES | Drill into subfolder; list scroll reset |
| ALL_PATCHES | Tap patch row | PATCHES | Load patch; restore normal two-pane layout |
| ALL_PATCHES | Tap **Current** | PATCHES | Jump to loaded patch's folder |
| PATCHES | Tap **Current** | PATCHES | Jump browse index to loaded folder |

Tests: `tests/test_touch_browser_nav_transitions.py`

## Patch index (Phase 0.5)

`PatchScanner` indexes every `.fxp` by **full path** (no silent same-name collisions). Each patch dict includes:

| Field | Purpose |
|-------|---------|
| `stable_key` | `factory:Bass/Sub/Lead 1` — canonical identity |
| `inner_segments` | Nested folders under top-level category |
| `relative_path` | Path from patch root |

Nested folder API: `get_subfolders()`, `get_patches_in_folder()`, `folder_tree`. Browse state: `browse_folder_index` + `browse_inner_segments` (nav stack within a category).

All-patches row subtitles show `Category/Sub/...` when nested.

Tests: `tests/test_patch_scanner.py`, `tests/test_patch_identity.py`

## Instrument metadata (Phase 1)

Each patch dict also gets `instruments` (list) and `instrument_primary` after scan.

| Source | File |
|--------|------|
| Shipped baseline | `data/patch_metadata_baseline.json` (regenerate with `scripts/build-patch-metadata-baseline.py` on a machine with the full library) |
| User overrides | `~/.patch_browser_metadata.json` (`instrument_user` per `stable_key`) |
| On-device fallback | Heuristic classifier in `patch_browser/patch_metadata.py` when no baseline row exists |

Instrument chips UI lives in the browse carousel's filter pane (below); metadata is attached at scan time now.

Tests: `tests/test_patch_metadata.py`, `tests/test_patch_scanner_metadata.py`

## Browse carousel + filter pane

Superseded the Phase 4 inline chip panel (funnel button, wrapped chips inside
the nav list) — see
`Documents/specs/touch-browser-browse-carousel-spec.md` for the full spec.

While browsing a **folder** or **patch list** (not All patches, not with the
nav collapsed), the browser screen is a three-column horizontal track:
`[ Filter 550px ][ Nav 250px ][ Patch 550px ]`, 1350px total on an 800px
viewport. Two stops:

- **Home** (default) — Nav + Patch pane visible, Filter off-screen left
- **Filter** — Filter pane + Nav visible, Patch pane off-screen right

Swipe from the **left screen edge** (inner 48px strip, `x ∈ [0, 48)`, full
content height) to pan between stops — drag right from Home to reach Filter,
left from Filter back to Home. Release commits to the other stop once the
drag crosses ~56px (or 50% of the track travel, whichever is smaller);
otherwise it snaps back. The filter pane shows one tappable chip per
instrument with patches in the current context (plus **All**), A–Z with
**Other** last (`INSTRUMENT_DISPLAY_ORDER`), each with a patch count; tags with zero matches are hidden. **Tapping a tag updates the
list immediately without leaving the Filter stop or closing the pane** — the
filter is a persistent search modifier, not a one-shot picker.

`instrument_filter` state is independent of the carousel stop: setting it
from the Filter pane while browsing a folder still applies if you later
switch to **All patches** (which has no Patch pane, so the carousel/filter
pane is disabled there — its own A–Z-rail nav fills the width instead; see
`_browse_carousel_active()` in `touch_browser_browse.py`).

The gesture is classified once at pointer-down (edge pan vs. filter-pane tap
vs. everything else falling through to the existing mixer/nav/tap handlers)
and that classification is consumed by move/up without re-checking — no
mid-gesture reclassification.

Tests: `tests/test_gesture_router.py`, `tests/test_browse_carousel.py`,
`tests/test_browse_filter_pane.py`, `tests/test_touch_browser_browse.py`,
`tests/test_touch_browser_browse_track.py`, `tests/test_instrument_filter.py`

## Long-press menus (Phase 5)

Hold a folder or patch row in the left nav for ~600ms (cancel if you scroll first):

| Target | Actions |
|--------|---------|
| Library folder | Add all to Quick Select; Add all to folder… |
| Patch | Add/remove Quick Access; Move to folder…; Set instrument… (a missing favorite: Remove only) |
| Quick Access subfolder | New subfolder; Rename / Delete (top-level user folders only) |
| Sampler B's tab (top bar; with `MPE_RACK_HOME=0` only) | Empty this slot |
| A Sampler card's **×** (Rack on), or a long press on a Sampler tab (Patch screen) | Empty Sampler A/B? confirmation: Cancel, Empty |
| A scene tile on the Scenes screen (Rack on) | Overwrite with current; Rename; Delete (asks first) |

Folder and instrument pickers are sub-menus; instruments are listed A–Z, **Other** last. New/rename folder uses the on-screen keyboard (same layout as Wi‑Fi password entry). Every on-screen keyboard has keys at least 40 px tall.

**Undo after Set instrument.** The toast that confirms it carries an **Undo**
button for 10 s (`TOAST_ACTION_S`). Undo puts back exactly what the patch had,
including no instrument of its own, so it returns to its old section, and the
list goes back to where it was scrolled if it is still the list on screen. One
toast at a time: setting another patch's instrument replaces the toast, and
Undo then undoes that one only. An Undo whose patch has been changed since by
another route is refused rather than overwrite the newer choice. Any toast can
carry a button this way (`_toast(..., action=(label, callback))`); it is drawn
and hit only on the browser screen.

Tests: `tests/test_context_menu.py`, `tests/test_instrument_undo.py`

## Favorites (pointers, #181)

A favorite is a **pointer** to the patch it names, not a copy of the file. The index
holds stable keys plus a folder and an optional order; nothing is copied anywhere when a
patch is hearted, and a favorite plays whatever file the library holds now.

| Piece | Location |
|-------|----------|
| Index | `~/.patch_browser_favorites.json` (override: `MPE_FAVORITES_INDEX_FILE`), version 2: `folders`, `entries` (`folder`, `order`, `added_at`), `imported` |
| Identity | `stable_key` per patch (see Patch index above) |
| Rows | views of the source patch: same `stable_key` and `path`, so load and every per-patch setting (loudness, hold, pressure, FX, instrument) use the source key |

**Heart, move, remove** edit only the index. Move changes `folder`; remove drops the entry;
folders are names in the index (no directories). A favorite whose patch is missing from the
library stays in the index and shows as a greyed row (**Missing - hold to remove**) that does
not load; its only action is Remove. Nothing auto-deletes an entry. Bulk add backs up only the
index file, into `.patch_browser_favorites_backups/` beside it.

**The PC workflow stays.** A patch saved into the favorites folder (`MPE_FAVORITES_NAME`, under
the user patch root) from Surge on a computer is a user patch with a `user:` key, and the next
scan favorites it once (`imported` remembers it, so removing the favorite sticks). That folder
is an ordinary category named without the `!`; the `!` label is the virtual favorites list.
Until the migration below has run (index version 1), the scan does not import, because the
folder still holds the old copies.

**Migrate before the first start on this code.** The new code on a version-1 index keeps working
(each favorite is shown through its copy, so it keeps its calibration and tuned sound, and hearts
resolve to the right entry), but that is a bridge, not a state to live in: settings made in the
window are filed under the copy's key and a favorite hearted from a copy is filed under the copy's
key. The migration folds both into the pointer, so nothing is orphaned, but run it first.

### Migrating an existing device from copies to pointers

`scripts/migrate-favorites-pointers.py` (browser stopped; paths come from the same
environment the browser reads, plus `MPE_PERSONAL_REPO` for the library checkout):

```bash
python3 scripts/migrate-favorites-pointers.py dry-run      # full plan; writes nothing
python3 scripts/migrate-favorites-pointers.py run          # back up, git-move, commit, re-key
python3 scripts/migrate-favorites-pointers.py verify       # before snapshot vs stores now
python3 scripts/migrate-favorites-pointers.py undo STAMP   # restore stores+index, reverse the git moves
```

`run` and `undo` refuse while the touch browser is running (the `touch-patch-browser` unit, or a
process running `touch_patch_browser.py`; `MPE_TOUCH_UNIT` and `MPE_TOUCH_SCRIPT` rename them).
A run that began and did not finish (a crash, a failed commit) blocks the next `run` and names
`undo STAMP`; undo reverses the git step whether or not the commit happened. Undo refuses, before
changing anything, when a file was saved where a removed copy used to be, when a moved file was
edited since, or when a store or the index differs from what the run wrote; the last is overridden
with `undo STAMP --force` (settings made since the run are then lost). `restore-quick-select.py`
refuses a version-1 snapshot over a version-2 index unless `--allow-older-version`.

It classifies each file in the favorites folder by bytes (identical to a library file: pointer;
named as a plain re-save: pointer to the stock patch; named as tuned: moved to `Tuned Patches/`
as a real file; anything else: stays, favorited under its own key), re-keys every store from the
copy key to the target key (the favorite's value wins per field; the value is the first hit the
browser read for the copy, its key or else its legacy stem, and descriptive or captured fields such
as metadata `path` and hold `baseline` stay the target's), rewrites `last_patch` if it names a
removed copy, backs up each store and the
index into `.patch_browser_favorites_backups/pointers-STAMP/` first, and commits the file moves
inside the library checkout. A second `run` finds nothing to do. Tests:
`tests/test_favorites_migrate.py`, `tests/test_favorites_index.py`.

### Sections and the jump strip (2026-10-13)

The Quick Access list is grouped by instrument under non-tappable heading rows,
in one scrolling list (no subfolders). A favorite's group is decided in
`patch_browser/favorites_sections.py` (`favorite_group`) and nowhere else: the
instrument you set on the favorite (long-press, **Set instrument…**), else the
patch's own instrument (a favorite is a pointer, so there is only one), else **Other**. Sections run A–Z by instrument, with **Other** last (it is
the catch-all, not an instrument); inside a section the list keeps its order.
The order is `patch_metadata.INSTRUMENT_DISPLAY_ORDER`, the one instrument
order on screen: the jump strip, the **Set instrument…** menu and the filter
chips use it too, and `tests/test_instrument_order.py` refuses a second one. Rows
under a heading show the name only (centred, same 58 px row), since an
instrument line would repeat the heading. The `.fxp`
`category` attribute is not used: it is mostly an author or pack name.

Any patch list taller than the screen gets a 40 px **jump strip** at its right
edge. In Quick Access it shows a three-letter tag per section: tap or drag to
jump to that heading. In other folders it is a position scrubber with a thumb.
Rows end where the strip starts, so a strip touch never taps a row.

Fling physics for every scroll widget live in `touch_ui_constants.py`
(`SCROLL_*`) and `scroll_widgets.fling_launch_velocity`. Releases at or under
600 px/s coast as before; faster flicks get up to 2.5× (at 2400 px/s). Lift-off
is a sample, so a drag that stops and holds does not launch the list.

Tests: `tests/test_favorites_sections.py`, `tests/test_scroll_fling.py`

### Backup and restore (favorites index)

The index is the whole favorites state. Never edit it with the browser running.

| Action | Command |
|--------|---------|
| **Snapshot on Pi** (before risky changes) | `python3 scripts/backup-quick-select.py` -> `.patch_browser_favorites_backups/` beside the index |
| **Pull to assets repo (git)** | `bash scripts/backup-quick-select.sh` |
| **Restore from snapshot** | `python3 scripts/restore-quick-select.py /path/to/snapshot` (keeps a pre-restore copy unless `--no-backup`) |

Legacy `Liked/` folder names in an index load at the root.

## Known gaps (v0)

- **Post–audio-settings patch reload gap (2026-08-13):** After buffer / sample-rate / profile switch, graph recovery is ~5s and the correct patch reloads (toast: **Patch loaded**), but audio can **cut out again** during the OSC reload window even though state ends correct. Not blocking soak — see `Documents/specs/jack-audio-engine-spec.md` backlog.
- Prefix/text search and folder chips not implemented (All patches + A–Z first)
- Portrait panels are unsupported for this rig (yours is landscape)
- Very large patches (e.g. **Bowed String**, ~8 MB) may need a calibration retry — use `--patch "Bowed String"` or re-run loader with `--force`
