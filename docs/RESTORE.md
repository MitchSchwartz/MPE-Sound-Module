# Appliance restore

**Purpose:** rebuild the instrument from a blank SD card. This document is the reason the appliance can be treated as expendable: agent-authored code may run on it, and losing the SD card is accepted as an inconvenience rather than a disaster. That trade only holds while this procedure works — if it does not, the appliance is **not** expendable and the assumption behind it is void.

*Last updated: 2026-08-23 (America/Toronto).*

> **⚠️ PARTLY REHEARSED.** The build-from-assets path ([`PI4-GOLDEN-IMAGE.md`](PI4-GOLDEN-IMAGE.md) Workflow D) was run end to end on a Pi 5 on 2026-12-14 and produced sound after a cold boot (see the Rehearsal log). The rest of this procedure — SD clone, external state, Tailscale, Pi 4 — has **never been executed**. Treat those parts and every time estimate as a draft.

---

## What is versioned, and what is not

| Component | Where it lives | Restored by |
|---|---|---|
| Application + scripts | This repo | `git clone` |
| **systemd units** | [`config/`](../config/) (templates) | `scripts/install-units.sh` |
| **External device state** (calibration, patch-browser JSON, `/etc/mpe/mpe.env`, Surge user defaults) | **MPE-Library** `assets/appliance-state/captures/` + laptop `state/` | [`capture-external-state.sh`](../scripts/provision/capture-external-state.sh) → [`apply-external-state.sh`](../scripts/provision/apply-external-state.sh) — see [`PI4-GOLDEN-IMAGE.md`](PI4-GOLDEN-IMAGE.md) |
| **Laptop mpe-cli** (host/user/SSH key paths) | MPE-Library captures + `~/.config/mpe/` | [`capture-laptop-mpe-config.sh`](../scripts/provision/capture-laptop-mpe-config.sh) |
| Surge XT binary | Private assets `assets/binaries/` | [`deploy-all.sh`](../scripts/deploy-all.sh) — not hours-from-source for golden/clone paths |
| sooperlooper | `~/src/sooperlooper-1.7.9` | Built from source (optional) |
| **Patch library** | `MPE-Library` (private repo) | `git clone` |
| GitHub credentials on Pi | — | **None. Deliberate.** This repo is public; anonymous HTTPS pull needs no credential |

**Backed up 2026-08-23:** schema v2 captures for Pi 4 (`raspberrypi2-2026-08-23`) and Pi 5 (`<pi5-host>-2026-08-23`) in [MPE-Library `assets/appliance-state/captures/2026-08-23/`](https://github.com/MitchSchwartz/MPE-Library/tree/main/assets/appliance-state/captures/2026-08-23). Pi 4 holds `surge-cli-calibration.log` and `.patch_browser_calibration_backups/`; Pi 5 holds current labelling/normalization (authoritative for daily play).

**Still slow without a clone image:** Surge ARM build from source ([`SURGE_ARM_BUILD.md`](SURGE_ARM_BUILD.md)) if you skip private binary deploy. Prefer [`PI4-GOLDEN-IMAGE.md`](PI4-GOLDEN-IMAGE.md) clone or build-from-assets for speed.

---

## Order

### 1. Base OS

Raspberry Pi OS, **Debian trixie, arm64**. Hostname `raspberrypi2`, user `<pi-user>`.

The units hardcode `~` in `ExecStart` and `WorkingDirectory` — `install-units.sh` refuses to run if that home does not exist rather than installing units that point nowhere.

### 2. Repo

```bash
git clone https://github.com/MitchSchwartz/MPE-Sound-Module.git ~/MPE-Module
cd ~/MPE-Module && bash scripts/install-git-hooks.sh
```

Public repo, HTTPS, **anonymous** — no credential needed or wanted.

### 3. Audio stack

Surge XT (see [`SURGE_ARM_BUILD.md`](SURGE_ARM_BUILD.md)) and sooperlooper 1.7.9. Budget hours, not minutes.

**Shortcut: keep the built binary.** Of the 238 MB under `~/surge`, the hours of compilation produce exactly one artifact — `build/surge_xt_products/surge-xt-cli`, **25 MB**. The other 214 MB is `resources/` (wavetables, factory content), which is *data from the source checkout* and costs no build time. So a restore only needs the 25 MB binary plus an upstream source extract, turning hours into minutes.

**Publishing the binary (decided 2026-12-14).** Surge XT is **GPL-3.0-or-later**, and a public release image necessarily contains the compiled binary. That is redistribution, and it is allowed on these terms, which every release carries:

- the complete Surge source at the commit the binary was built from, plus `build-surge.sh` and the binary's provenance, as the release asset `mpe-<version>.surge-source.tar.gz`
- a written source notice, `mpe-<version>.SOURCES.md`, covering Surge and the Raspberry Pi OS packages in the image, several of them GPL
- inside the image, the GPL texts, the build script and the provenance (`/usr/share/doc/mpe/licenses/`, from `install-license-payload.sh`)
- the own-key install path (GPL-3.0 §6 Installation Information), which comes with the installer

`make-release.sh` produces the first two and refuses to build a release without the Surge source at the right commit. Images come only from a clean Workflow D build, sealed with `seal-appliance.sh` ([`PI4-GOLDEN-IMAGE.md`](PI4-GOLDEN-IMAGE.md) Workflow E), never from a live unit: nothing private, no other vendor's binary and no licence file may ride along.

For restore speed alone, a private copy of the binary (laptop, external drive, spare SD card) still works, with its Surge version and build date recorded beside it.

### 4. Config

```bash
sudo mkdir -p /etc/mpe
sudo tee /etc/mpe/mpe.env <<'EOF'
MPE_SURGE_SAMPLE_RATE=48000
EOF
```

**Do not restore `MPE_SURGE_BUFFER_SIZE`.** It is dead config under the JACK graph server — nothing reads it for the period, and the value on the live appliance (512) disagreed with what the server actually ran (256), which is where an old latency write-up's stale headline came from.

The period comes from `MPE_JACK_BUFFER_DEFAULT` in `scripts/lib/audio-engine.sh`, overridable per-appliance with `MPE_JACK_BUFFER` in this file. Set it explicitly if this hardware wants something other than the default — measured good on the Sound Blaster Play! 3 is **256 × 3 @ 48 kHz, zero xruns**.

### 5. systemd units

```bash
sudo ./scripts/install-units.sh --dry-run   # review
sudo ./scripts/install-units.sh
```

Reproduces recorded enable state: 10 enabled, 3 deliberately disabled (`midi-clock-out`, `boot-animation`, `mic-to-uac2-bridge`), 1 static (`foot-pedal`). Installs but does **not** start.

### 6. Patch library

```bash
git clone git@github.com:MitchSchwartz/MPE-Library.git ~/MPE-Library
```

Private repo — needs a **read-only deploy key**, not a PAT. A deploy key's limits are structural (one repo, clone only); a PAT's are merely configured.

**✅ RESOLVED 2026-08-16 — the library is backed up.** Compared by git blob hash against the private remote (`2572c06`, "Quick Select backup 2026-08-08"):

| Measure | Count |
|---|---|
| Paths on the Pi but not the remote | 241 |
| …after Unicode normalisation | 241 |
| **…whose *content* is absent from the remote entirely** | **2** |
| Files differing in content between Pi and remote | **0** |

**239 of the 241 are the same patch data stored under different paths** — the Quick Access set exists upstream, organised differently. Comparing paths gives an alarming number; comparing content gives the truth. Only two are genuinely unique:

- `assets/…/.DS_Store` — noise
- **`assets/user-data/custom-patches.tar.gz`** — 7 KB, dated 2026-07-18, six entries, containing one real custom patch: `Patches/Mitch/Church - Mod.fxp`

**Action:** commit that tarball (or the patch inside it) to `MPE-Library` and this gap closes completely. Until then it is the only creative work on the appliance that exists nowhere else — and it is 7 KB.

The Pi copy being a plain directory rather than a checkout is therefore a tidiness issue, not a data-loss risk.

### 7. External state (calibration + prefs)

**Preferred:** restore from a capture tree (not hand-picking files).

On laptop, after clone SD or build-from-assets + first-boot:

```bash
# Copy from MPE-Library if needed:
# cp -a ../MPE-Library/assets/appliance-state/captures/2026-08-23/<pi5-host>-* state/

./scripts/provision/apply-external-state.sh --state state/<pi5-host>-2026-08-23
# Pi 4 reference capture: state/raspberrypi2-2026-08-23
```

Includes `/etc/mpe/mpe.env`, `~/.patch_browser_*`, `surge-cli-calibration.log`, calibration backups, looper HUD JSON (Pi 4 capture), `platform.json`, boot DSI snippet. See [`external-state-paths.list`](../config/platform/external-state-paths.list).

**Refresh after tuning:**

```bash
MPE_CLI_CONFIG=~/.config/mpe/mpe.env.pi5 ./scripts/provision/capture-external-state.sh
./scripts/provision/archive-state-to-assets.sh   # → MPE-Library, offsite
```

Credential scan runs before archive; laptop trees hold SSH **paths** only, not private keys.

### 8. Bring up and verify

```bash
sudo systemctl start mpe-jackd surge-xt-cli sl-watchdog
```

`mpe-looper.service` was **deleted** on 2026-08-17, so it is not in that list and
no longer exists to start. Its ExecStart had been stripped on 2026-08-12
(8e6759b) and never restored, so the unit only ever logged "skipped, unmet
condition" — starting it looked like it worked and did nothing.

The looper is the sooperlooper stack: `mpe-sooperlooper.service`, enabled at boot
like the sampler's unit, and `mpe-looper-session.service`, which udev starts when
an APC is plugged in. Whether an engine runs is the owner's switch, kept in the
appliance user's home and read by each unit's start gate
(`scripts/engine-gate.sh`). A capture/apply restore brings the switch file back
(it is in `config/platform/external-state-paths.list`); a bare image restore has
none, so each engine takes its default from `engine_switch.DEFAULTS`. Switch the
looper on deliberately if it is off, then confirm the graph:

```bash
mpe looper on                      # records the choice, starts the stack
mpe looper status                  # what the switch says for the sampler and looper
mpe looper sl-watchdog status      # unit running; alarm says off-default, or off-owner once the owner switched it, while the looper is off
```

`mpe looper sl-restart` refuses (exit 3) while the looper is switched off.

From the laptop:

```bash
mpe jack status     # expect buffer/rate correct, xruns: 0
mpe rt status       # audio thread SCHED_FIFO — NOT `mpe sysinfo`, which reads
                    # process-level scheduling and false-negatives under JACK
mpe diagnose
```

Then play it. Automated checks do not cover the thing that matters.

---

## Platform notes (Pi 4 ↔ Pi 5 comparisons)

Both boards ran **kernel 6.18.34** at capture (Pi 4: `rpi-v8`; Pi 5: `rpi-2712`) — kernel is not a confound for cross-platform A/B.

**Firmware (`vcgencmd version`) differed at capture:**

| Board | Firmware date | Notes |
|---|---|---|
| Pi 4 (reference) | 2026-05-21 | Newer |
| Pi 5 (player) | 2026-01-21 | Older — minor residual confound |

**Do not downgrade Pi 4.** Align forward only: on Pi 5 run `sudo apt update && sudo apt full-upgrade` (includes `raspberrypi-bootloader` / EEPROM where applicable), reboot, re-capture `platform.json`. No `rpi-update` on production appliances.

**Dual kernel packages** (`linux-image-rpi-v8` + `linux-image-rpi-2712` on both boards): intentional for build-from-assets ([`PI4-GOLDEN-IMAGE.md`](PI4-GOLDEN-IMAGE.md) Workflow D). Do **not** purge the inactive flavour unless you commit to board-specific golden images only.

---

## Drift check

Run periodically — the appliance changing without the repo changing is how a restore silently produces a different instrument:

```bash
sudo ./scripts/install-units.sh --diff
```

---

## Rehearsal log

**Golden-image path:** [`PI4-CLONE-SD.md`](PI4-CLONE-SD.md) — master `dd` → write SD → boot (no Imager setup). Build-from-assets: [`PI4-GOLDEN-IMAGE.md`](PI4-GOLDEN-IMAGE.md) Workflow D.

| Date | Outcome | Wall-clock | Notes |
|---|---|---|---|
| 2026-12-14 | **Partial pass — Workflow D on Pi 5.** Fresh Pi OS Lite (Imager) on a USB stick booted in the player Pi 5; `build-appliance.sh --platform pi5 --library-repo …` to exit 0, then cold reboot: no failed units, `deployed-version.sh` OK, Surge sounds (peak 0.095 on a test note, 0 xruns), touch UI on DSI, sampler up, Patches linked to the personal library | ~5 min per re-run on a provisioned stick; first pass not timed | Twelve bugs found and fixed on the way (PR #236): git missing on Lite, RT-limit check, evdev PyPI name, remote sourcing of gadget-persist, hygiene without sudo, Surge user-defaults path, quoted `MPE_UI_MODE` grep, `irqaffinity=0,1` never written (JACK refused to start), gadget enabled with no UDC, sampler packages missing, packaged fluidsynth user unit grabbing audio on login, busy-binary deploy. **Not covered:** the SD-clone path, external state (`--state`), Tailscale, Pi 4. |
