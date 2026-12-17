# MPE Sound Module

Turn your MPE controller or USB MIDI keyboard into a standalone instrument. A Raspberry Pi running [Surge XT](https://surge-synthesizer.github.io/) and two [FluidSynth](https://www.fluidsynth.org/) SoundFont samplers, a 5-inch touch screen, and no laptop.

Plug a Roli into a Raspberry Pi. Turn it on. Play. That's the whole interaction.

Works with Seaboard, LinnStrument, Osmose, Lumi and plain USB MIDI keyboards · 3,192 Surge XT patches · two SoundFont samplers · Raspberry Pi 5

https://github.com/user-attachments/assets/e5875064-644f-459f-acdb-6f6bf30de0cc

<table>
<tr>
<td valign="top" width="33%">

**Play it**

- [The Rack](https://soundmodule.mitchschwartz.co/play/the-rack/)
- [Patches and Quick Select](https://soundmodule.mitchschwartz.co/play/patches/)
- [Scenes](https://soundmodule.mitchschwartz.co/play/scenes/)
- [Routing and layering](https://soundmodule.mitchschwartz.co/play/routing-and-layering/)
- [Effects](https://soundmodule.mitchschwartz.co/play/effects/)
- [Looper (beta)](https://soundmodule.mitchschwartz.co/play/looper/)

</td>
<td valign="top" width="33%">

**Build one**

- [What you need](#what-you-need)
- [Build from source](https://soundmodule.mitchschwartz.co/build/build-from-source/)
- [First boot](https://soundmodule.mitchschwartz.co/start-here/first-boot/)
- [Touch build](https://soundmodule.mitchschwartz.co/build/touch-build/)
- [Encoder prototype (no longer developed)](https://soundmodule.mitchschwartz.co/build/encoder-build/)

</td>
<td valign="top" width="33%">

**Hack on it**

- [How it's built](https://soundmodule.mitchschwartz.co/under-the-hood/how-its-built/)
- [Code map](https://soundmodule.mitchschwartz.co/contribute/code-map/)
- [Git workflow](https://soundmodule.mitchschwartz.co/contribute/git-workflow/)
- [Dev setup](https://soundmodule.mitchschwartz.co/contribute/dev-setup/)
- [Report a bug](https://github.com/MitchSchwartz/MPE-Sound-Module/issues/new?template=bug_report.md)

</td>
</tr>
</table>

## Why this exists

I wanted to just show up and play my MPE instruments without tech in the way. Latency, tech issues, big bright screens... wrong vibe.

What if my MPE instruments were just... instruments? ...portable 5-D electric pianos.

Think of it as the 'dumb phone' of digital instruments, with optional looping and USB I/O when you want them. If you want a multi-engine DAWless workstation, that's [Zynthian](https://zynthian.org/). This stays narrow on purpose, and doesn't fight you on MPE persistence the way Zynthian's Surge integration currently does.

## A first session

<table>
<tr>
<td width="50%"><img src="docs/images/readme/rack.png" alt="The Rack: Surge and two samplers, each with Level, Mod and FX"></td>
<td>

**1. The Rack**

Turn it on and this is the home screen. Surge and two SoundFont samplers play side by side, each on its own card with its patch, its Level, Mod and FX faders, and the controller that plays it.

</td>
</tr>
<tr>
<td>

**2. Pick a sound**

Tap **Patch ›** to browse the full library, by folder or as an A–Z list, and filter by instrument. Heart a patch to add it to **Quick Select**, your shortlist for gigs.

</td>
<td width="50%"><img src="docs/images/readme/patch.png" alt="A Patch screen: the browser and the slot's faders, Oct with its etched steps"></td>
</tr>
<tr>
<td width="50%"><img src="docs/images/readme/routing.png" alt="MIDI routing: each controller's slot, and Layer"></td>
<td>

**3. Layer a bass**

**MIDI routing** shows every connected controller. Switch **Layer** on to play several slots from one keyboard, and set the bass slot's **Oct** to −1 so it plays an octave under the pad.

</td>
</tr>
<tr>
<td>

**4. Shape it**

Each slot has its own effects: tube drive, auto-wah, phaser, flanger, chorus, rotary and tremolo for Surge, reverb and chorus for the samplers. Each effect has its own level, all under one **FX** fader.

</td>
<td width="50%"><img src="docs/images/readme/effects.png" alt="Effects: each effect on or off with its own level"></td>
</tr>
<tr>
<td width="50%"><img src="docs/images/readme/scenes.png" alt="Scenes: saved Racks, most recently used first"></td>
<td>

**5. Save it**

Save the whole Rack (patches, samplers, octaves and routing) as a scene and recall it in one tap. Scenes are named from what plays in them, like **Bass Ocarina +2**.

</td>
</tr>
</table>

## Also on board

- USB audio out to a laptop or PC ([how](https://soundmodule.mitchschwartz.co/play/usb-audio/))
- Session recording over USB ([how](https://soundmodule.mitchschwartz.co/play/usb-audio/))
- MIDI clock out, for a Boss RC-5 and other gear ([how](https://soundmodule.mitchschwartz.co/play/midi-clock/))
- Every patch loads at a matched volume ([how](https://soundmodule.mitchschwartz.co/your-sounds/calibrate-loudness/))
- A voice limit that adapts under heavy playing ([how](https://soundmodule.mitchschwartz.co/under-the-hood/voice-limit/))
- Classic MIDI keyboards work too, alongside MPE controllers ([how](https://soundmodule.mitchschwartz.co/start-here/connect-a-controller/))
- USB foot pedal for sustain, reverb and chorus ([how](https://soundmodule.mitchschwartz.co/play/foot-pedal/))
- Looper on SooperLooper with APC Mini control (beta, Pi 5, [how](https://soundmodule.mitchschwartz.co/play/looper/))
- Three themes (Soft, Flat and Black) with your own accent colour

The full list, with settings: [docs/README.md](docs/README.md#feature-list).

## Your own sounds

Surge XT is a full synth engine, not a sample player with fixed MIDI CC maps. On the Pi it always runs in **MPE mode**: each note gets its own channel and its own expression, so polyphonic bends, per-finger pressure and timbre sweeps work the way Seaboard-class controllers expect.

| Dimension | Typical controller input | What you can route it to |
| --- | --- | --- |
| **Strike** | How hard you hit the key (note-on velocity) | Level, brightness, attack shape |
| **Press** | Pressing into the key (pressure) | Filter cutoff, resonance, drive, volume |
| **Glide** | Moving sideways (per-note pitch bend) | Vibrato, bends, interval shifts (±48 semitones on the Pi) |
| **Slide** | Moving up and down the key (CC74, MPE "timbre") | Wavetable position, FM index, morph targets |
| **Lift** | How fast you let go (release velocity) | Release time, tail brightness |

The mod matrix is the payoff: almost any parameter can be a destination for any MPE source. You're not stuck with "pressure = louder."

**Design on a computer, play on the instrument.** Edit in the real Surge XT GUI on Mac, Windows or Linux. MPE assignments live in the patch file, so they travel with it when you push it to the Pi, and the browser picks it up straight away. Start from 3,000+ factory and community patches and remap anything that catches your ear. Walkthrough: [Edit patches in Surge XT](https://soundmodule.mitchschwartz.co/your-sounds/edit-patches/).

## Where it stands

- **Synth and touch browser (Pi 5):** solid for hours-long playing sessions
- **Looper:** live on Pi 5; seam and overdub behaviour still being polished, no user guide yet
- **Encoder and OLED build:** the first prototype, no longer developed. It only browses Surge patches ([details](https://soundmodule.mitchschwartz.co/build/encoder-build/))
- **Pi 4:** not supported. It ran the early synth-only versions; the samplers and layering have never been tested on one. Build on a Pi 5

**Bootstrap, not a product.** This repo is a reference design and doc set for technical builders: SSH, git, CMake, wiring, systemd. It assumes an AI is in the loop, walking you through the parts a product would normally paper over. A flashable image is on the way; until then there's no installer.

**Use at your own risk.** This is DIY hardware and software on a single-board computer running a realtime audio stack, and things can go wrong. Full disclaimer: [docs/README.md](docs/README.md#disclaimer).

## What you need

| Part | Notes |
| --- | --- |
| An MPE controller or any USB MIDI keyboard | Roli Seaboard, LinnStrument, Osmose, Lumi and others |
| **Raspberry Pi 5, 4 GB** | The board we develop and test on. 8 GB is fine but unnecessary |
| **Freenove 5″ IPS DSI touch screen** ([B0B455LDKH](https://www.amazon.ca/dp/B0B455LDKH)) | 800×480, connects by ribbon cable, no HDMI |
| microSD card, USB audio or the 3.5 mm out | Headphones or a speaker |

Optional: SmartiPi Touch case, USB footswitch, APC Mini for the looper. Full parts list, power options and what to skip: [What you need](https://soundmodule.mitchschwartz.co/start-here/what-you-need/).

## Get it running

1. Get the parts above and assemble the [touch build](https://soundmodule.mitchschwartz.co/build/touch-build/).
2. Follow **[Build from source](https://soundmodule.mitchschwartz.co/build/build-from-source/)**, from a blank Pi to a working module. Building Surge XT gets you its 3,192 patches; nothing else to download.
3. Plug in your controller and power on. It boots straight to your sound library.

Already have one running? The [`mpe` CLI](https://github.com/MitchSchwartz/mpe-cli) handles status, logs and restarts from your laptop ([how](https://soundmodule.mitchschwartz.co/reference/mpe-cli/)).

## Documentation

Everything else (setup, settings, updates, recovery, design notes) is on the docs site: **[soundmodule.mitchschwartz.co](https://soundmodule.mitchschwartz.co)**. The full feature list and engineering notes are in [docs/README.md](docs/README.md). Troubleshooting starts at **[FAQ.md](FAQ.md)**; a lot of "bugs" are config or wiring gotchas with a known fix.

Still wrong? [Open a bug report](https://github.com/MitchSchwartz/MPE-Sound-Module/issues/new?template=bug_report.md). The template asks for Pi model, UI mode, audio profile and repro steps.

## Credits

This runs on top of **[Surge XT](https://surge-synthesizer.github.io/)**, a free, open-source synth engine by the **Surge Synth Team** (originally released under GPL-3.0 by Claes Johanson/Vember Audio in 2018). The sound engine, MPE handling and patch format are Surge's work; this repo is the headless Pi wrapper around it.

The two samplers run **[FluidSynth](https://www.fluidsynth.org/)** (LGPL-2.1 or later). Their default sounds are the **FluidR3 GM SoundFont** by Frank Wen (MIT), from Debian's `fluid-soundfont-gm` package.

The 3,192 patches are Surge XT's own library, not custom content for this project: **639 factory patches** by the Surge Synth Team and **2,553 third-party patches** from the wider Surge community. Get them by [installing Surge XT](https://surge-synthesizer.github.io/), not by cloning this repo. Optional CC0 and permissive community packs are credited in [docs/README.md](docs/README.md#credits-in-full).

## License

[PolyForm Noncommercial 1.0.0](LICENSE): free for personal use, modification and non-commercial purposes. No resale or commercial use without a separate agreement.

MPE-Module drives Surge as a **separate process** over OSC, MIDI and JACK, which is what lets this repo carry a different license from Surge's GPL-3.0. FluidSynth also runs as a separate process. Components, source pointers and obligations: [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md).
