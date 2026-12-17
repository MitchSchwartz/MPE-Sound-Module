---
title: Troubleshooting
description: Common problems and their fixes.
type: how-to
sidebar:
  order: 3
---

Many problems are a setting or a wire with a known fix: no sound, a noisy encoder, crackle under heavy playing, a screen that stays black.

Until this page is complete, more answers are in [`FAQ.md`](https://github.com/MitchSchwartz/MPE-Sound-Module/blob/main/FAQ.md). For the touch screen, see the black-screen checks in [Touch build](/build/touch-build/#if-the-screen-stays-black); for the encoder build, the checks in [Encoder and OLED build](/build/encoder-build/#check-the-wiring).

## Crackle when you hold many notes

Static or crackle under lots of held keys has two usual causes:

- **Clipping.** Many voices add up and the output goes over full scale. Turn down **Level** on the slot's card or the master volume. If the crackle goes, that was it.
- **The audio running late (an xrun).** The Pi can't keep up with dense playing. This is most common with the Sound Blaster stick.

Check for clipping first, because it's the quicker test. The rest of this section is about xruns.

Watch the **CPU** meter in the top bar while you play: it shows when dense playing is pushing the Pi towards that point.

![The top bar with the CPU meter outlined, near the right end](../../../assets/screens/cpu-meter.png)


Before making the buffer bigger, rule out the parts of the audio chain one at a time. A bigger buffer hides a part that's running late; it doesn't fix it.

1. Turn the output meter off: leave `MPE_PEAK_METER` unset (the default). The meter is part of the audio chain, so the audio waits for it. If the crackle goes, the buffer was never the problem.
2. Run `sudo ./scripts/bench-xruns.sh --strict --seconds 120` while playing dense MPE. Strict mode makes a late part get dropped and named in `journalctl -u mpe-jackd`, instead of crackling without a name.
3. Run `sudo ./scripts/bench-xruns.sh --sweep` while playing. It measures buffers of 128, 256, 512 and 1,024 in one go and puts yours back afterwards. An idle bench proves nothing.

Keep the command and its output as your record, not a summary of it.

If crackle stays with loudness matching off and moderate playing, raise the buffer: set `MPE_JACK_BUFFER=1024` in `/etc/mpe/mpe.env`, then apply it with **⋯** › **Audio…** › **Buffer**, or `set-surge-audio.sh --buffer 1024`, so the audio server really restarts. Latency grows with it: the buffer times `MPE_JACK_PERIODS`, about 32 ms at 512 × 3 and 64 ms at 1,024 × 3.

`MPE_SURGE_BUFFER_SIZE` no longer sets the audio buffer; the audio server's buffer does.

## Known issues

- After you change the buffer, sample rate or output mode, the audio takes about 5 seconds to recover and the right patch reloads (**Patch loaded**).
- Many of Surge's drum patches crackle and have never worked on the module, kicks and snares above all. Some drum patches are fine. Try any drum patch at home before you rely on it live.
- Very large patches, such as **Bowed String** (about 8 MB), may need a second try when calibrating. Run the calibration again with `--patch "Bowed String"`, or with `--force`.
