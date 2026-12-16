# MPE Sound Module documentation

This is the index for everything that doesn't fit on the front page. A docs site is being built to replace it; until then, start here.

New to the project? Read the [README](../README.md) first, then [BUILD-FROM-ZERO.md](BUILD-FROM-ZERO.md).

## Documentation map

| Doc                                                                  | For                                                   |
| -------------------------------------------------------------------- | ----------------------------------------------------- |
| [docs/POLY-GOVERNOR.md](POLY-GOVERNOR.md)                       | Dynamic voice limit (poly governor) behaviour and env |
| [Documents/DIRECTION.md](../Documents/DIRECTION.md)                     | Phase 2 looper direction and locked decisions         |
| [docs/BUILD-FROM-ZERO.md](BUILD-FROM-ZERO.md)                   | Full walkthrough: blank Pi → working module           |
| [docs/PI5-PLAYER-SETUP-LOG.md](PI5-PLAYER-SETUP-LOG.md)         | Pi 5 player bring-up from an existing Pi 4            |
| [docs/LAPTOP-MPE-CLI.md](LAPTOP-MPE-CLI.md)                     | Laptop `mpe` CLI — multi-Pi configs                   |
| [docs/GIT-WORKFLOW.md](GIT-WORKFLOW.md)                         | Branches, Pi deploy, promotion                        |
| [docs/CODE-MAP.md](CODE-MAP.md)                                 | Boot/lifecycle map for builders                       |
| [REFERENCE_BOM.md](../REFERENCE_BOM.md)                                 | Building the hardware                                 |
| [docs/HARDWARE_WIRING.md](HARDWARE_WIRING.md)                   | Wiring the OLED + encoder                             |
| [docs/PATCH_BROWSER_UI.md](PATCH_BROWSER_UI.md)                 | How the encoder/button navigation actually works      |
| [docs/TOUCH_PATCH_BROWSER.md](TOUCH_PATCH_BROWSER.md)           | Freenove 5″ touch browser setup and interaction       |
| [docs/PATCH_NORMALIZATION.md](PATCH_NORMALIZATION.md)           | Per-patch loudness calibration and Norm toggle        |
| [docs/USB-AUDIO-HOST.md](USB-AUDIO-HOST.md)                     | USB desk-tether audio (route synth to a laptop/PC)    |
| [docs/USB-SESSION-RECORD.md](USB-SESSION-RECORD.md)             | USB session record (full loop mix to PC)              |
| [docs/PATCH-EDITING-WORKFLOW.md](PATCH-EDITING-WORKFLOW.md)     | Editing sounds, pushing to the Pi                     |
| [docs/FOOT_PEDAL.md](FOOT_PEDAL.md)                             | USB footswitch setup + remapping                      |
| [docs/MIDI-CLOCK.md](MIDI-CLOCK.md)                             | MIDI clock out for Boss RC-5 / external sync          |
| [docs/CLASSIC-MIDI-PLAN.md](CLASSIC-MIDI-PLAN.md)               | Classic (non-MPE) keyboard support — design and gates |
| [docs/POWER_BUTTON_SETUP.md](POWER_BUTTON_SETUP.md)             | Shutdown/power-on via the encoder button              |
| [docs/measurements/README.md](measurements/README.md)           | Pi 4/5 validation and measurement index               |
| [COMMANDS.md](../COMMANDS.md)                                           | Backup, deploy, restore, day-to-day ops               |
| [docs/BACKUP_GUIDE.md](BACKUP_GUIDE.md)                         | Full disaster recovery                                |
| [FAQ.md](../FAQ.md)                                                     | Alternatives, troubleshooting, "can I use X instead"  |
| [docs/SURGE_CLI_HEADLESS_SETUP.md](SURGE_CLI_HEADLESS_SETUP.md) | Full technical deep dive                              |
| [docs/WHATS-NEW.md](WHATS-NEW.md)                               | Recent feature updates, in plain English              |
| [CHANGELOG.md](../CHANGELOG.md)                                         | Full engineering log                                  |

## Feature list

### Audio

- **MPE sound module** — compatible with any MPE MIDI controller (Roli Seaboard, LinnStrument, Osmose, etc.)
- **Classic MIDI keyboards work too** — a plain, non-MPE keyboard plugged into a cold-booted appliance plays it, with no setting changed and no restart. A translation layer gives each held note its own MIDI channel and rescales pitch bend between the two conventions, so single-channel gear drives an MPE-only engine correctly. MPE controllers are detected and pass through untouched; both kinds can be attached at once, each classified and bound independently. See **[docs/CLASSIC-MIDI-PLAN.md](CLASSIC-MIDI-PLAN.md)**
  - Expression is bounded by what the controller actually sends: a keyboard with no aftertouch sends no pressure, and velocity-less pads (APC-style grids) arrive at full velocity, so slow-attack patches lose their attack shaping. That is the hardware's ceiling, not the translator's
- **Runs Surge XT** — full synth engine in MPE mode; mod matrix and per-note expression (see **MPE expression** above)
- **Built-in effects chain** — tube drive, auto-wah, phaser, flanger, chorus, rotary and tremolo ([docs/TOUCH_PATCH_BROWSER.md](TOUCH_PATCH_BROWSER.md))
- **3,192 patches** (via Surge build) — 639 factory + 2,553 community; not shipped inside this repo
- **Analog and USB audio out** — 3.5mm jack standalone, or USB to a laptop/PC as a standard audio input ([docs/USB-AUDIO-HOST.md](USB-AUDIO-HOST.md))
- **USB session record** — optional profile that captures the full loop mix (Surge → pedal → return) to a tethered PC ([docs/USB-SESSION-RECORD.md](USB-SESSION-RECORD.md))
- **MIDI clock out** — sync external gear (e.g. Boss RC-5) from the Pi ([docs/MIDI-CLOCK.md](MIDI-CLOCK.md))
- **Selectable sample rate** — 44.1 kHz or 48 kHz on-device; persists and restarts Surge with the new rate
- **Selectable audio buffer** — touch settings or `MPE_JACK_BUFFER` / `MPE_JACK_PERIODS` (defaults 256 × 3); includes a 32-frame period option on Pi 5. JACK is the only audio engine — restarts the graph when changed; failed restarts roll back the setting
- **Per-patch volume normalization** — calibrate once (strike + sustain anchors, peak-safe closed loop); every patch loads at a matched level. The same run sets **Touch** pressure floors for light vs full press on favorites.
- **Reuse Single on load** — patches are rewritten at load so restrikes on the same key reuse the voice instead of stacking new ones (lighter CPU on dense patches)
- **Dynamic voice limit** — background governor (`surge-poly-governor.service`) tracks JACK deadline load and moves Surge's poly limit on a continuous curve under sustained playing, then recovers when headroom returns; Surge softkill handles voice stealing (no MIDI panic). See **[docs/POLY-GOVERNOR.md](POLY-GOVERNOR.md)**.

### Looper (optional, Phase 2, Pi 5)

Grid/free-form looping via **SooperLooper** on the JACK graph, alongside Surge — not the core "browse and play" path, but live on the Pi 5 reference stack:

- **APC MINI** transport/scene control when the looper is enabled
- **Song save/load** from the touch UI
- **Tempo readout** and looper-aware navigation
- Seam/overdub behaviour is under active polish. **The code is the source of truth** — no document here describes what the looper does, and the older specs state the opposite in places. [Documents/looper-audit-2026-09-07.md](../Documents/looper-audit-2026-09-07.md) maps which module answers which question. No standalone user guide yet.

Enable via `MPE_LOOPER_ENABLED=1` in `/etc/mpe/mpe.env` (Pi 5 only in practice).

### Touch UI

- **Two interface options** — fullscreen **Freenove 5″ touch** (recommended) or the rotary encoder + OLED prototype (no longer developed, Surge patches only)
- **Full-library browsing** — folder view or a flat, alphabetical list with an A–Z scrub rail
- **Quick Select** — your personal patch shortlist. Heart a patch on the detail pane to save it; browse saved patches under **Quick Select** like any other category. Add subfolders for gig sets or moods (long-press to create, rename, or organize). Long-press a patch or library folder for shortcuts — add a whole folder at once, move patches between folders, remove from the list. Copies live on the Pi; the originals in the main library stay put.
- **Filter by instrument** — browsing a deep folder or the full A–Z list? Tap the funnel icon next to the **A–Z** button to narrow by type — bass, pad, keys, and so on. Tap **All** to see everything again.
- **The Rack** — the home screen. Surge and two SoundFont samplers (**Sampler A** and **Sampler B**, on FluidSynth) play side by side, each on its own card with its patch, its **Level**, **Oct**, **Mod** and **FX** faders, and the controller that plays it. **Patch ›** on a card opens that slot's browser.
- **Controller routing** — System settings → **MIDI routing** shows every connected controller. Tap a slot to move a controller to it, or switch **Layer** on and tick several slots to play them together from one keyboard.
- **Slot octave** — each slot's **Oct** shifts it by whole octaves (−3 to +3), so one keyboard can layer a bass an octave under a pad. Held notes keep the octave they started with, so nothing sticks when you change it mid-phrase.
- **Scenes** — save the whole Rack (patches, samplers, octaves and routing) and recall it in one tap. Scenes are named from what plays in them (**Bass Ocarina +2**); the tile lists every patch. A dot beside the scene name shows it has changed since it loaded.
- **Per-slot effects** — Surge's chain (tube drive, auto-wah, phaser, flanger, chorus, rotary, tremolo, plus a dry-bass split) and the samplers' reverb and chorus sends, each effect with its own level, under one **FX** depth fader.
- **Per-patch mixer (touch)** — vertical faders on the Patch screen: **Level**, **Tail** (envelope length; **0** = patch-as-loaded), **Touch** (MPE pressure floor), **Norm** and **Mod**. A press never moves a fader: the value follows your finger from where it was, and a double tap resets it. See **[docs/TOUCH_PATCH_BROWSER.md](TOUCH_PATCH_BROWSER.md)** §Mixer faders.
- **Theming** — three base themes (**Soft**, a quiet neumorphic look and the default, **Flat** and **Black**) with custom accent colours
- **CPU meter** — live engine headroom while playing
- **Dynamic voice limit toggle (touch)** — System settings → turn poly limiting on or off (default on). v2 uses jack deadline load when `MPE_POLY_GOVERNOR_METER=jack`. Full behaviour: **[docs/POLY-GOVERNOR.md](POLY-GOVERNOR.md)**.
- **On-screen keyboard** — Wi‑Fi passwords, folder rename, and other text entry on the panel
- **Recovery** — **Restart everything** in System settings unwedges the audio/MIDI stack without a reboot; clearer toasts for MIDI connect/disconnect and missing audio devices

## Platform: Pi 5 and Pi 4

**Active development targets Raspberry Pi 5.** On the reference unit it is spectacularly better: lower JACK buffers, more polyphony headroom, and enough CPU to run the touch UI plus an optional looper stack at the same time. **Build new units on Pi 5.**

**RAM: use the 4 GB model.** That is the board we develop and test against (the current Pi 5 SKU — not the older 2 GB or 8 GB variants unless you know why you want 8 GB). Surge, JACK, the touch browser, and optional SooperLooper all share that RAM; 4 GB is the sweet spot we size for.

|                      | **Pi 5 (4 GB)**                                                                                                                                                                                            | **Pi 4 (4 GB)**                                                                                                                                                                                             |
| -------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **Role today**       | **Primary player platform** — daily use, looper, lower buffers                                                                                                                                             | **Legacy / measurement baseline** — still documented, not recommended for new builds                                                                                                                        |
| **Touch UI + synth** | Playable at 64×2 @ 48 kHz on reference unit (ear-validated; no xrun soak)                                                                                                                                  | Worked for the original stack; **borderline** once you add governor, touch polish, or looper                                                                                                                |
| **Looper**           | Reference stack runs here                                                                                                                                                                                  | Not a supported target for Phase 2 looper work                                                                                                                                                              |
| **Validation**       | Player tuning in progress — [docs/measurements/PI5-SESSION-CLOSEOUT-2026-08-23.md](measurements/PI5-SESSION-CLOSEOUT-2026-08-23.md), [docs/PI5-PLAYER-SETUP-LOG.md](PI5-PLAYER-SETUP-LOG.md) | Latency arc closed for synth-only claims — [docs/measurements/PI4-CLOSEOUT-2026-08-23.md](measurements/PI4-CLOSEOUT-2026-08-23.md), clone-SD baseline [docs/PI4-CLONE-SD.md](PI4-CLONE-SD.md) |

Pi 4 got this project off the ground and remains useful as a measurement control and golden-image baseline. For a new instrument you'd actually play, Pi 5 is the answer; Pi 4 is increasingly tight on CPU and RAM for what `main` does today.

Appliance deploys pin git branch `main` ([config/platform/appliance-git-ref](../config/platform/appliance-git-ref)).

## How it's built

```
[MPE controller  ]--USB MIDI--┐
[classic keyboard]--USB MIDI--┴--> [MIDI router] --> [Surge XT CLI] --JACK client--> [jackd graph server] --USB--> [USB audio dongle] --> speakers/headphones
                                        ↑                    ↑
                              classifies each device,   MPE always enabled, headless,
                              translates classic -> MPE  auto-starts on boot
```

Optional: `[SooperLooper]` on the same JACK graph when looper is enabled.

- **Surge XT CLI, not GUI** — no X11/VNC overhead, auto MIDI connect, MPE hardcoded on, lower latency
- **JACK graph server (only engine)** — Surge is a JACK client; jackd owns the DAC so everything on the graph shares one clock. Measured keeper on Pi 5: 128 frames × 2 periods @ 48 kHz with looper off; 256 × 3 is a safe default for synth-only. Server buffer is `MPE_JACK_BUFFER` / `MPE_JACK_PERIODS`. A jackd that will not start is a hard failure — there is no ALSA fallback. Engine states: `ok`, `recovering`, `failed`.
- **Not Zynthian** — different category. Zynthian is a multi-engine workstation; getting persistent, always-on MPE through its generalized preset architecture is a known unsolved friction point (confirmed on Zynthian's own forum as recently as 2025). This project sidesteps that by being narrow on purpose.

## Playback policy (Pi)

On every patch load, **Reuse Single** is applied automatically (XML rewrite — not an OSC toggle). A static poly **ceiling** is applied via Surge OSC; the **dynamic voice limit** governor can lower and raise that limit under load.

| Control                          | Where                                                                                                    |
| -------------------------------- | -------------------------------------------------------------------------------------------------------- |
| Dynamic voice limit on/off       | Touch UI → System settings → Audio…                                                                      |
| Mode, baseline, rest cap, ramp   | `/etc/mpe/mpe.env` — see **[docs/POLY-GOVERNOR.md](POLY-GOVERNOR.md)** and `config/mpe.env.example` |
| Poly ceiling / floor / emergency | `MPE_POLY_CEILING`, `MPE_POLY_FLOOR`, `MPE_POLY_EMERGENCY`                                               |
| Disable Reuse Single             | `MPE_REUSE_SINGLE=0` in `mpe.env`                                                                        |
| Disable governor entirely        | `MPE_POLY_GOVERNOR=0` or touch settings                                                                  |

Manual OSC smoke test: `python3 scripts/manual/test-poly-governor-osc.py`

## Disclaimer

**Use at your own risk.** I take no responsibility if your device bricks, catches fire, disrespects your coworkers, or causes any other collateral damage. This is DIY hardware and software on a single-board computer running a realtime audio stack — things can go wrong.

The expectation is that you **know what you're doing**, or you're **learning and taking reasonable safety precautions** (proper power, ventilation, sane wiring, backups before you flash anything).

**This project assumes an AI is in the loop.** Docs and tooling are written for builders who will have an assistant walk you through SSH, git, systemd, and wiring — not for a polished installer UX. Developer experience and feature velocity come first; the AI is expected to fill the gaps a product would normally paper over.

## Credits in full

This runs on top of, and ships with, **[Surge XT](https://surge-synthesizer.github.io/)** — a free, open-source synth engine built by the **Surge Synth Team** (originally released under GPL-3.0 by Claes Johanson/Vember Audio in 2018). None of the sound engine, MPE handling, or patch format is this project's work — this repo is the headless Pi wrapper around it.

The **3,192 bundled patches** are Surge XT's own stock library, not custom content for this project — get them by [installing Surge XT](https://surge-synthesizer.github.io/) on any platform, not by cloning this repo:

- **639 factory patches** — created by the Surge Synth Team
- **2,553 third-party patches** — contributed by the wider Surge community

Optional **CC0 / permissive community packs** (drums and more) curated in the private [MPE-Library](https://github.com/MitchSchwartz/MPE-Library) assets repo — Italo Disco Drum Pack (CC0), ironcross32/Surge-XT-Patches (CC0-1.0), Phasor Space Vol. 1 (CC0), Hefxthoth collection (DWTFYWPL). See that repo's README §Third-party patch credits.

Surge XT itself is licensed **GPL-3.0**. Sounds/patches you make or perform with it are yours to use freely, commercially or otherwise — see the [Surge XT license FAQ](https://github.com/surge-synthesizer/surge) for specifics. This repo's own code (Pi setup, wiring, UI, deploy scripts) is licensed separately below.

MPE-Module drives Surge as a **separate process** over OSC, MIDI and JACK — it does not link
Surge as a library or host it in-process. That arms-length boundary is what lets this repo
carry a different license from Surge's GPL-3.0. Full component list, corresponding-source
pointers, and distribution obligations: [THIRD-PARTY-NOTICES.md](../THIRD-PARTY-NOTICES.md).

