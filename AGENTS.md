# MPE-Module — agent orientation

*Last updated: 2026-09-04 (America/Toronto)*

## ⚠️ THIS REPOSITORY IS PUBLIC — read before writing anything

Everything committed here is **world-readable, permanently**. It stays in history after
deletion, and anyone who forked the repo keeps a copy regardless of what you remove later.
Redacting a file does not undo a disclosure; it only changes what new readers land on.

**Never commit, in any file, including comments, examples, tests and commit messages:**

- host addresses or hostnames, and IP addresses of any kind — public, LAN, or tailnet
- usernames, SSH details, credentials, tokens, or keys
- infrastructure or network topology, VPS/provider details, firewall or access design
- business, marketing, financial, client, contract, or tax material

Infrastructure values belong in the **environment at run time** or in the private
workspace — never as a committed constant. If a script needs a host address, read it
from the environment or resolve it by name; do not write the literal into a file here.

**Assume public until verified otherwise** — a private repo is not the default:

```bash
gh repo view --json visibility,name
```

This is not hypothetical. Sensitive material has reached this repo twice — once in
August 2026, and again on 2026-09-04 when an infrastructure address and login were found
committed in the docs, noticed only because a stranger forked the repo. If you are about
to write a value of this kind, stop and put it somewhere else.

---

**Product:** Raspberry Pi MPE sound module (Surge XT headless + patch browser UI).

**Before looper work — the code is the documentation.** No document in this repo
describes what the looper does, and several state the opposite of what it does.
Start at the looper table at the top of [`docs/CODE-MAP.md`](docs/CODE-MAP.md),
which maps which module answers which question, then read that module. Timing
(does an action wait for the boundary?) is `scripts/sooperlooper/looper_timing.py`
and nowhere else; routing (what a control does on which edge) is
`scripts/sooperlooper/binding_table.py` and nowhere else. Both refuse a second
opinion, in the test suite and at import.

[`Documents/DECISIONS.md`](Documents/DECISIONS.md) is history: read it for
*why* something was decided and what was measured, never for what is true now.

**Before adding any polling loop, watchdog tick, or timer:** CPU is the scarcest resource
on this appliance — a `python3` fork is ~400 ms on the Pi, so once every 5 s is **9% of a
core, forever**. Compute cost × cadence and put it in the PR. Rules and measured constants:
[`Documents/DECISIONS.md`](Documents/DECISIONS.md) § *2026-08-18 — CPU is the scarcest resource*.

---

## 🔊 Audio output safety — read before making sound

**Headphones or speakers may be connected, and Mitch may be wearing them.** You cannot tell from the appliance. A loud transient into headphones on someone's head causes permanent hearing damage, and can destroy a driver instantly. This is the one failure on this project that cannot be rolled back.

**The rule:**

1. **Use the quietest level that proves the thing.** Verifying that audio is flowing needs far less level than "sounds good." Default to barely audible and raise only if the test genuinely requires it.
2. **Above 50% output, stop and ask.** Explicitly check in with Mitch before any test that exceeds it, and say what you intend to run. Do not infer consent from an earlier "go ahead" — his headphones may be on now and were not before.
3. **Never raise a level to diagnose silence.** If you expect sound and hear none, the cause is almost always routing, a stopped service, or a wrong device — not gain. Turning it up to find out is exactly how the damage happens. Check `mpe-yolo jack-status`, `osc-check`, and the unit states first.
4. **Restore any level you change**, and say in your summary that you changed it.

**There are five gain stages, and they are not all in series.** A level that is
safe at one is not safe end to end:

| Stage | Control | Reaches |
|---|---|---|
| Surge patch output | Never set: each patch plays at its authored `amp/volume` (`tests/test_stage_gain_guard.py` refuses a sender; Surge reads it as a cube law, 60·log10 v, clamped to 0..1) | everything — it is upstream of the fan-out |
| Stage gain (always on) | `gain <linear>` to `native/mpe-fx-host`, UDP 9958, sent only by `PatchLoader`; the level is `patch_normalization.stage_db`: per-patch normalization + Norm trim (held at the calibration's 0 dBTP ceiling) + device-mode headroom + trim-mode Vol fader. Ramped 25 ms, capped +48 dB, no limiter | the trunk, before the effects. With mpe-fx-host down, patches play as authored and the trim-mode Vol fader does nothing |
| FX insert (effects opt-in, `MPE_FX_HOST`) | `native/mpe-fx-host`, UDP 9958 (`patch_browser/fx_host_protocol.py`) | the trunk: playback and every loop input. The OUT meter reads after it (`mpe-peak-meter` taps the fan-out source), so its level and clip latch include these peaks and the clamp. Enabled effects run in series (Drive → Auto-wah → Phaser → Flanger → Chorus → Rotary → Tremolo; ids are append-only, the rotary 5 and the auto-wah 6), each at the shared depth times its own level (0–1, per patch; all 1 is the old single depth). Mixes toward wet, never on top; a static gain per knob position (no limiter) gives back the mix's loss on keys, then one makeup gain per chain (`FX_MAKEUP_DB`, +1 dB × the loudest enabled effect's depth, set in `fx_dsp.h` only): any effect alone reads the input + makeup within 0.3 dB on keys, any chain −0.6…+1.35 dB around it (the self-test's bounds); other material differs (narrow tones up to +2.5 dB over). Peaks exceed the input (at full, on the worst test signal: chorus +4 dB, tremolo +4.4, rotary and auto-wah +6, phaser +7, flanger +7.4, all seven +17.7); keys at −9 dBFS (device mode) clamp in no mask, worst −0.5 dBFS. Clamped to ±1.0; depth 0 or no effect enabled is the input unchanged. Bass bypass (#173, per patch, default 120 Hz, Off or 80–300 Hz): below an LR4 crossover the lows skip the chain, dry (per channel; `FX_BASS_LOW_MONO` 1 sums them to mono) (the drive too: `FX_BASS_DRIVE_INSIDE`); a per-effect static correction keeps keys at the level above, except chains at a 300 Hz split (−1.0…+2.0 dB) |
| Live monitor | `native/mpe-live-monitor`, driven by `scripts/sooperlooper/live_monitor.py` (UDP 9957) | what you hear yourself at, never what is captured |
| Looper | `MPE_SL_LOOP_GAIN`, `MPE_SL_LOOP_GAIN_LAW`, per-loop `wet` via `loop_mix.py` | loop playback only |
| Hardware mixer | Bound DAC's playback element, owned by `patch_browser/device_volume.py` | everything |

**Surge's output fans out; it is not a chain.** `Surge XT:out_N` goes to
`system:playback_N` (what you hear) *and* to every `mpe-looper:loopM_in_N` (what
gets captured) from the same port. That is why a gain stage can sit on the
monitor branch and leave the capture untouched, and why `MPE_LIVE_MONITOR=1`
inserts `mpe-live-monitor` between Surge and playback rather than upstream of
the split. Two consequences worth holding on to: a take is always captured at
full scale no matter what you were monitoring at, and **both paths must never be
connected at once** — direct *and* through the insert is two copies of your live
playing, the same fault a loop with `dry > 0` produces.

**The Vol fader is the DAC level when the bound card allows it.** Exactly one writable, dB-carrying, playback-only volume element → *device* mode: the fader sets that element, and the stage gain carries a fixed **−9 dB** (`DEVICE_MODE_SURGE_TRIM_DB` in `device_volume.py`, the only place it is set). That is headroom: normalization calibrates single notes to −18 LUFS / −3 dBTP, and live chords with pressure plus the FX host's added peaks reached 0 dBFS at unity (2026-09-13 to 2026-10-11). The DAC's analogue range makes the 9 dB up; the stored DAC level is deliberately *not* raised on upgrade, because a jump in loudness is the dangerous direction — raise the fader. Until 2026-10-19 the −9 dB went to Surge's amp/volume, which read it as about −27 dB; stored DAC levels from before then are cut 18 dB once (`STAGE_LAW_DAC_CUT_DB`), so device mode sounds as it did. Anything else → *trim* mode: the fader trims the stage gain. Measured 2026-09-13: FiiO KA1 `PCM` (−63.5..0 dB) and Sound Blaster `Speaker` (−44..0 dB) are device; Scarlett 4i4 (four `Line` volumes) is trim.

Levels are remembered per USB model in `~/.patch_browser_device_volume.json` (dB). A model never seen starts at **`MPE_DAC_VOLUME_DB`**, never above **−30** (`DEFAULT_DB`). The UI rebinds on every new `jack.state` — after ALSA's own `90-alsa-restore.rules`, which otherwise re-imposes a stale saved level on every plug.

Treat the **dB figure as the real number**. The fader position is ALSA's perceptual mapping (what alsamixer and `amixer -M` show), not raw steps. Read on the Pi via `amixer -c <card> contents`.

**Loops sum.** A per-loop gain that is fine alone is not fine with 16 playing at once. Bring level up *after* the loops are running, never before.

**Measurement harnesses make sound too.** They load patches only through `scripts/load-patch-osc.py` (the UI's volume path, so the device-mode trim holds), play only through `patch_browser/measure_midi.py` (velocity 20 unless `--velocity`, member channels only, at most 15 voices), and edit `/etc/mpe/mpe.env` only through `scripts/lib/measure-env.sh` (writes only on a real change, restored byte for byte by the exit trap). Do not add a second copy of any of the three.

**You cannot infer the output device.** Cards 0 (Pi headphone jack), 2 and 3 (HDMI) also exist. Which one reaches Mitch's ears is not visible from the appliance — assume the worst case.

---

## Pi CLI (`mpe`)

**Use the global `mpe` CLI** (separate [`mpe-cli`](https://github.com/MitchSchwartz/mpe-cli) repo) for laptop → Pi operations. Do not run raw `ssh`, `scp`, or `rsync` when a subcommand exists — Cursor allowlists fixed `mpe` entrypoints instead of open SSH.

Install once: clone `mpe-cli`, run `./install.sh`, edit `~/.config/mpe/mpe.env` (`PI_HOST`, `PI_USER`, `SSH_KEY`). **Do not embed the CLI in this repo.**

| Command | Purpose |
|---------|---------|
| `mpe ping` | Connectivity check |
| `mpe status` | Service active/enabled summary |
| `mpe logs surge\|touch\|watchdog [-n N]` | Recent logs (max 200 lines) |
| `mpe osc-check` | Surge OSC ports + process |
| `mpe diagnose` | Full read-only Pi diagnostics |
| `mpe sysinfo` | Board, kernel/preempt, EEPROM, CPU governor, Surge RT limits, buffer latency |
| `mpe record [file] [fps]` | Touch UI screen capture |
| `mpe pull-videos [-o DIR] [--delete-source]` | Download demo videos |
| `mpe restart surge\|touch\|all` | Restart fixed systemd units |
| `mpe looper sl-clips [local\|pi]` | SooperLooper eval: generate 15 fixture WAVs (default: pi) |
| `mpe looper sl-smoke [local\|pi]` | SooperLooper eval: 15-loop load/trigger smoke (default: pi) |
| `mpe looper sl-restart [local\|pi]` | Restart SooperLooper on JACK + wire record path (default: pi) |

**Agent-safe (read-only):** `ping`, `status`, `logs`, `osc-check`, `diagnose`, `sysinfo`, `pull-videos` (skip `--delete-source` for zero writes), `looper sl-clips local` (fixture generation only).

**Writes / restarts:** `restart *`, `record`, `pull-videos --delete-source`, `looper sl-smoke`, `looper sl-restart` (restarts SooperLooper on Pi).

**Do not allowlist for agents:** `scp`/`rsync`, `deploy-all.sh`, `set-audio-profile.sh`, `set-surge-audio.sh`, `set-midi-sync.sh`, poweroff/reboot.

**Raw `ssh` — allowlisted since 2026-08-14, and that is not the same as encouraged.**
This line previously read "do not allowlist raw `ssh`." It was amended because
`ssh <pi-user>@raspberrypi2.local *` **is** now in the local Claude Code allowlist,
and a rule the tooling contradicts is worse than no rule — it is the next stale
claim. Recording what is actually true instead:

| | |
|---|---|
| **Permission** | Broad. The wildcard matches any remote command, including destructive ones |
| **Policy** | Unchanged and narrow. Prefer an `mpe` subcommand every time one exists. `ssh` is for read-only diagnostics and eval/build tasks that have no subcommand |
| **Still forbidden regardless of the grant** | `deploy-all.sh`, `set-audio-profile.sh`, `set-surge-audio.sh`, `set-midi-sync.sh`, poweroff/reboot, and anything that writes to the appliance outside the SooperLooper eval scope below |
| **Still the right reflex** | Used `ssh` twice for the same fixed task? **Propose an `mpe` subcommand** (see below). `mpe rt`, `mpe looper sl-*` and friends all started this way |

The grant is a convenience for the SooperLooper evaluation. **Narrow it when the
eval closes**, alongside deleting the scoped-exception block below — otherwise an
appliance-wide remote-shell grant outlives the reason it was opened.

**Suggest new subcommands:** When you would SSH twice for the same fixed task, **propose a new `mpe` subcommand** in `mpe-cli` (name + behavior + allowlist strings) — do not improvise remote shell. **Editing `mpe-cli` or `~/.config/mpe/mpe.env` requires Mitch approval.**

### Scoped exception — SooperLooper evaluation (opened 2026-08-14, **expires at verdict**)

Building SooperLooper from an upstream tarball still has no `mpe` subcommand
(eval may be discarded). **`mpe looper sl-clips` / `sl-smoke`** wrap fixed repo
scripts only. Mitch-approved 2026-08-14, raw `ssh` remains permitted **for
build/eval tasks without a subcommand**, under these conditions:

| Rule | Why |
|---|---|
| Source tree lives at `~/src/sooperlooper-<version>` — **never under `~/MPE-Module`** | An untracked build tree inside a git checkout is the sweep hazard that cost us files on 2026-08-14. Thousands of files, outside any working tree |
| **Run in place** (`./src/sooperlooper …`). No `make install` during evaluation | Keeps the whole experiment reversible by deleting one directory |
| **`sudo apt install` remains Mitch-only** (step A1) | Unchanged — appliance package install is still a human gate |
| Capture the rollback **before** A1 | The reference Pi went green on Gate C on 2026-08-13. Record what A1 adds so removal is mechanical, not archaeological |
| No changes to systemd units, audio profile, `mpe.env`, or the repo working tree | The experiment adds a process beside a working Phase 1 stack; it does not modify the appliance |
| Results land on a **doc branch** (`docs/sooperlooper-eval`), not `dev` | A measurement without a verdict attached is a claim waiting to go stale |

**Still not delegated to an agent:** the ear tests. B2 (free-form record feel)
and **B10** (free-form vs grid-synced A/B) are Mitch's judgment and cannot be
faked from a terminal. B11/B12 an agent may execute, but "clean seam, no
audible click" is Mitch's call. Split the handoff by *mechanical vs
judgment*, not by session number.

**When the verdict lands, delete this block.** If SooperLooper is adopted,
packaging becomes a real problem (reproducible in CI and in the release
image) and gets solved properly rather than by extending this exception.

Commands: [`COMMANDS.md`](COMMANDS.md)

---

## Remote build lane

The unattended agent build lane and its host provisioning are **not in this repo** — see
the public-repository banner at the top. Pi soak, deploy, audio-profile changes and
`mpe restart` remain laptop-and-Mitch only regardless of where a build ran.

---

## Git workflow (read first)

**Canonical doc:** [`docs/GIT-WORKFLOW.md`](docs/GIT-WORKFLOW.md)

Hard rules for agents:

1. **Feature work → `dev`.** Do not merge to **`main`** until Mitch confirms Pi soak on `dev` (or explicitly says "merge to main" / "promote").
2. **Never push to `dev` and `main` in the same testing pass.** That bypasses integration testing and confuses what the Pi is running.
3. **Test on the Pi by checking out the branch** (`dev`, `yolo/*`, or PR head) — not by promoting to `main` first.
4. **Stable appliance:** Pi clone on **`main`**. After promotion, switch the Pi back to `main` and run `configure-pi-paths.sh --local --force`.
5. **Appliance env** (`/etc/mpe/mpe.env`) persists across branch switches — audio profile, UI mode, etc. are not wiped by git checkout.

---

## Pi deploy — appliance only, never a dev workspace

**Hard rule (2026-08-17):** The Pi is a **read-only deploy target**. All commits, branches, stashes, and WIP live on the **laptop** (or the remote build host). Do not SSH in to edit, commit, stash, or create branches on the appliance.

| Pi state | Expected |
|----------|----------|
| Branch | **`main` only** — no local feature/`yolo/*` branches |
| Push | **`origin` push URL = `DISABLED`** — pulls only |
| GitHub auth | **None, deliberately** — this repo is public, so the appliance pulls anonymously over HTTPS. Do not add a credential |
| Working tree | **Clean** — no uncommitted changes, no stashes |

**Deploy from the laptop** — never “finish work on the Pi”:

| Action | Command |
|--------|---------|
| Apply `main` on Pi | `scripts/configure-pi-paths.sh [--force]` (uses `PI_HOST` from `config/mpe.env`) |
| Soak a feature branch | Laptop: merge to `dev`, then `ssh … 'cd ~/MPE-Module && git fetch && git checkout dev && git pull && ./scripts/configure-pi-paths.sh --local --force'` — **return Pi to `main` after soak** |

**On the image** the app tree `/opt/mpe/MPE-Module` is read-only (inside the image), so a code change needs a build unless dev mode is on:

| Step | Command (on the unit) |
|------|-----------------------|
| Turn on | `sudo /opt/mpe/MPE-Module/scripts/dev-mode.sh on [--branch X]`, then reboot |
| Deploy | `mpe deploy`, or `sudo /opt/mpe/MPE-Module/scripts/dev-mode.sh deploy [--branch X]` (CI gate first, then fast-forward and restart) |
| Turn off | `sudo /opt/mpe/MPE-Module/scripts/dev-mode.sh off`, then reboot |
| Check | `scripts/dev-mode.sh status` |

Dev mode binds the checkout `/state/dev/MPE-Module` over the app tree at boot. While it is on, the unit does not check for or install updates, and `deploy-all.sh` pulls into the checkout. Without it, `deploy-all.sh` refuses on an image.

Repo path on Pi: `~/MPE-Module` (override via `MPE_MODULE_REPO` in `/etc/mpe/mpe.env`).

**Archived Pi-only work:** `archive/yolo-looper-phase0-pi-snapshot` on origin (73 commits from retired `yolo/looper-phase0`; SooperLooper superseded it).

---

## Key docs

| Topic | Doc |
|-------|-----|
| **Code map (function-level, boot/lifecycle)** | [`docs/CODE-MAP.md`](docs/CODE-MAP.md) |
| **What the looper does** | the code — [`docs/CODE-MAP.md`](docs/CODE-MAP.md) maps it |
| **When an action takes effect** | `scripts/sooperlooper/looper_timing.py` (the only place) |
| **What a control does** | `scripts/sooperlooper/binding_table.py` (the only place) |
| Why decisions were made (history) | [`Documents/DECISIONS.md`](Documents/DECISIONS.md) |
| Git branches + Pi testing | [`docs/GIT-WORKFLOW.md`](docs/GIT-WORKFLOW.md) |
| Paths / env vars | [`docs/PATHS.md`](docs/PATHS.md) |
| USB desk tether (`usb-host`) | [`docs/USB-AUDIO-HOST.md`](docs/USB-AUDIO-HOST.md) |
| USB multichannel stems (design) | [`docs/USB-MULTICHANNEL-STEMS.md`](docs/USB-MULTICHANNEL-STEMS.md) |
| USB session record (`usb-host-session`) | [`docs/USB-SESSION-RECORD.md`](docs/USB-SESSION-RECORD.md) |
| Touch UI demo screen record | [`docs/TOUCH_PATCH_BROWSER.md`](docs/TOUCH_PATCH_BROWSER.md) · `mpe record` (mpe-cli) |
| Touch UI | [`docs/TOUCH_PATCH_BROWSER.md`](docs/TOUCH_PATCH_BROWSER.md) |
| Boot recovery | [`docs/PI-BOOT-RECOVERY.md`](docs/PI-BOOT-RECOVERY.md) |
| **CPU budget / no forks in loops** | [`Documents/DECISIONS.md`](Documents/DECISIONS.md) § *2026-08-18* |

---

## Touch UI

**Settings cards wrap their own text** (Mitch, 2026-12-16, after asking several times). Every label and subtitle in a settings row is wrapped to the card's width inside the shared row helpers; a caller passes plain text and never wraps or truncates it. Why: wrapping done per row was forgotten on each new row (the USB install row was the latest). `tests/test_settings_text_fits.py` draws every settings view and fails if any text runs past its card, so a new row cannot ship unwrapped.

**Settings cards: one fact per detail line, and the update card is one of them** (Mitch, 2026-12-16: "this should be templated. We shouldn't be rederiving it each time"). A card's detail is a list of facts (`settings_detail_lines`): a version, a build, a time, a message each on its own line, never joined with punctuation ("Up to date. Checked yesterday 18:10" wrapped mid-time on the 800x480 screen). The Software cards (Version, Dev mode, the update card, Last update) go through the same row helpers as every other card; `tests/test_settings_text_fits.py` draws the update card in every phase and fails if a fact is split or text leaves its card.

**A press inside any scroll container is delayed, scrolling or not** (Mitch, 2026-12-16: cards still flashed during swipes). The highlight waits `PRESS_DELAY_S` wherever the finger lands in a scroll container, even when its content fits right now (Android `shouldDelayChildPressedState`). Screens ask `_scroll_delays_press`, lists use `ScrollList` / `ScrollableActionList`, and the highlight is always the shared `TouchPressState`, never a screen's own flag. `tests/test_press_delay_scroll_areas.py` swipes every scrollable screen and fails on any that draws a highlight.

**UI behaviour follows platform conventions** (Mitch, 2026-12-16: "this kind of stuff should be standard patterns"). Before building an interaction (press feedback, scrolling, progress, loading, text overflow, confirmations), look up how Material Design and Apple's HIG handle it and follow that, naming the source in a comment beside the constants. Why: three gaps in one day (a card highlighting while scrolling, a progress number with no motion, text running off cards) were each a solved problem on phones that had been rebuilt ad hoc without the standard behaviour.

## Tests

```bash
python3 -m unittest discover -s tests -q
```

Run before opening PRs to `dev`.

The FX DSP self-test (`native/mpe-fx-host`, about 30 s on 16 cores) is skipped
when its sources hash to a run that already passed on this machine
(`~/.cache/mpe-fx-selftest/`). The skip prints its reason; it is not a pass.
`FX_SELFTEST_FORCE=1` runs it, `FX_SELFTEST_JOBS=1` runs it serially, and CI
runs it in its own `fx-selftest` job only when the FX code changes.

### Never ask Mitch to run a test you could have run yourself

If a check does not require his hands or his ears, run it. Do not stage it, describe
it, or ask him to trigger it — run it, read the result, and report the number.

He is needed for exactly three things:

- **playing the instrument** — feel, per-patch behaviour, anything musical (B10, criterion 44);
- **hearing it** — crackle, timbre, whether a change sounds right;
- **decisions** — enabling a unit by default, accepting a tradeoff, scope.

Everything else is yours: unit tests, xrun runs, CPU sampling, DSP load, latency
harnesses, crash-recovery timing, snapshot cost. MIDI input is **not** a reason to
involve him — `scripts/midi-load.py` drives Surge, and a virtual ALSA port connected to
the bench's input drives pads.

### Self-test the instrument before it costs him anything (Rule -1)

> **Doctrine, 2026-08-22 — nine occurrences, one root cause.** Every instrument here returns
> its value and its failure *through the same channel*, so a broken instrument is
> indistinguishable from a working one at the reading site and blindness arrives as a
> **result**. Required in every harness: **no in-band failures** (no `|| x=0`, no `unknown`,
> no continue-on-error — halt the cell); **a positive control** (force a known answer, assert
> the reading matches); **a negative control** (break it deliberately, assert the harness
> halts); **physics assertions** rejecting impossible results in-harness. Run
> **`./scripts/instrument-conformance.sh`** (≤ 15 min, offline) before any Pi measurement or
> shipping claim. **Do not
> weaken an assertion to make a test pass.**

On 2026-08-19 Mitch tapped pads **382 times across two sessions** and both produced zero
samples, because the harness was hooking a code path pads never touch. Four separate
measurements in that work order exited cleanly having recorded nothing (nine instances
project-wide by 2026-08-22):

| instrument | failure | looked like |
|---|---|---|
| `xrun-corr.sh` | writes to `~/xrun-corr.out`, not stdout | 12 runs, exit 0, empty file |
| `set-surge-audio.sh` | fails without `sudo`, then continues | a run labelled 512 executed at 1024 |
| latency tap v1 | hooked `_send`; footswitches use the raw client | 267 presses, `n=0` |
| latency tap v2 | paired only with `/hit`; most gestures emit none | 115 presses, `n=0` |

Same shape every time: **the failure is indistinguishable from the success.** So before
any measurement involves him:

1. **Drive it synthetically first** and confirm it produces non-zero output.
2. **Assert the instrument is the one you think it is** — `grep` the deployed file for
   the fix, print the real `jackd` command line, check the sample count. A deploy step
   that prints nothing has not necessarily succeeded.
3. **Count what you discarded.** A measurement that silently drops its input reports the
   same thing whether it worked or not.

A remote command that returns no output is not evidence that it ran.

### And a working instrument can still be the wrong one

The rule above catches an instrument that returns **nothing**. On 2026-08-21 we hit the
other half: instruments that return **confident, plausible numbers that do not mean what we
assumed.** Both would have passed every check in the previous section.

| instrument | produced | actually meant |
|---|---|---|
| `mpe-xrun-probe` xrun count | non-zero every run, self-tests clean | an **event count with no magnitude**, conflating ALSA underruns with JACK graph overruns (audited 2026-08-21) |
| proposed 10-20 Hz fill poller | a smooth, legible trace | **sub-Nyquist** against period rates of 47/94/188 Hz — a confident trace of nothing |

So two more checks, before an instrument informs any decision:

4. **Audit what it actually counts**, in writing, dated. One-time cost per instrument.
   Ask: *what reading would this produce if it were broken?* If that matches a healthy
   reading, it is not an instrument.
5. **Check its resolution against the signal.** A sampler below the Nyquist rate of the
   thing it measures yields an authoritative-looking trace with the answer removed.
6. **Ask what the shortest useful version of the test is**, and justify anything longer in
   writing. Size windows from the **expected event rate**, not convention — ~30 events takes
   ~1 s at 2776/min but ~4 hours at 0.13/min. When the shortest useful version comes out
   implausibly long, **the metric is wrong for the question**, not a reason to run a soak.

**The rest of the measurement rules**, before opening a Pi window, before handing a
measurement prompt to another agent, and when reading a result:

- **Cheap check before an expensive window.** Pilot every new harness or harness change
  before running it at length.
- **Pre-register every cell:** write the prediction and the falsifier before the run.
- **The harness records actual state, never intended state.** Stamp the real `jackd`
  command line, buffer and patch into every result.
- **One variable per comparison.** Write both configs side by side before calling it one
  variable; a bundle of changes is not an experiment, and say so when it is one.
- **Say what kind of result it is, and respect n.** A result about a distribution's shape needs n >= 10.
- **Any window over 30 minutes needs Mitch's approval first**, with the expected event
  rate, the events the conclusion needs, and why a shorter window can't answer it.
