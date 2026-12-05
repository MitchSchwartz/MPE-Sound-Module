"""The sampler's effects: FluidSynth's built-in reverb and chorus.

The model is Surge's (`fx_policy`, specialised in `sampler_fx_policy`): the touch
UI owns the state and publishes it to a route file in the run dir, the router
(the one process that talks MIDI to the engine) applies it. No new channel
between them. This module is what both halves share: the two effects' ids, their
CCs, the file locations, and `sends`, the one place a mask, a depth and the
per-effect levels become what FluidSynth is told.

  reverb   CC 91 on the sampler's channel
  chorus   CC 93

A send is depth x level, or 0 for an effect that is off.
"""

from __future__ import annotations

import math
from pathlib import Path

from patch_browser import midi_routing

#: Bit positions in the route's enable mask, and the order the modal lists them.
EFFECT_REVERB = 0
EFFECT_CHORUS = 1
EFFECT_IDS = (EFFECT_REVERB, EFFECT_CHORUS)

CC_REVERB = 91
CC_CHORUS = 93
EFFECT_CCS = {EFFECT_REVERB: CC_REVERB, EFFECT_CHORUS: CC_CHORUS}

#: The two Sampler slots, named as `midi_routing` names them (A is today's
#: sampler: the default everywhere, its file names unchanged).
SLOT_A = midi_routing.TARGET_SAMPLER_A
SLOT_B = midi_routing.TARGET_SAMPLER_B

FX_ROUTE_FILE_NAME = "sampler-fx-route.json"
FX_LEVELS_FILE_NAME = "sampler-fx-levels.json"
VOICE_FILE_NAME = "sampler-voice.json"

#: FluidSynth's own channel volume (CC 7) at power-up (fluid_chan.c,
#: `fluid_channel_init_ctrl`). Its CC 7 law is squared (attenuation =
#: 40 x log10(127 / cc)), so 100 is about -4.2 dB below the 127 ceiling and the
#: level every unset preset has always played at: unity here.
UNITY_CC7 = 100


#: Sampler B's files are A's names with this before the extension.
SLOT_B_SUFFIX = "-b"


def _slot_file(name: str, slot: str) -> Path:
    from patch_browser.mpe_run_dir import run_dir

    if slot == SLOT_B:
        name = f"{Path(name).stem}{SLOT_B_SUFFIX}{Path(name).suffix}"
    return run_dir() / name


def fx_route_path(slot: str = SLOT_A) -> Path:
    """UI -> router: the slot's effect route, in the same shape as Surge's
    fx-route.json (`fx_policy.Route`)."""
    return _slot_file(FX_ROUTE_FILE_NAME, slot)


def fx_levels_path(slot: str = SLOT_A) -> Path:
    """Router -> UI: the depth in force and the last CC 1 sent (`fx_policy.Levels`)."""
    return _slot_file(FX_LEVELS_FILE_NAME, slot)


def voice_path(slot: str = SLOT_A) -> Path:
    """UI -> router: what a preset's level should be, as the CC 7 to send."""
    return _slot_file(VOICE_FILE_NAME, slot)


def volume_cc(trim_db: float | None, norm_db: float) -> int:
    """The CC 7 for the Vol fader's stage trim (0 dB when the DAC is the level
    stage, None at mute) plus the preset's Norm, both in dB. Unity is
    `UNITY_CC7`; the cc is clamped to 0-127, so Norm can add about 4 dB at most."""
    if trim_db is None:
        return 0
    return max(0, min(127, int(round(UNITY_CC7 * 10 ** ((trim_db + norm_db) / 40.0)))))


#: Tail: the per-preset multiplier on the volume envelope's decay and release,
#: as a SoundFont NRPN offset. FluidSynth 2.4 (fluid_synth.c, fluid_synth_cc_LOCAL;
#: fluid_gen.c, fluid_gen_scale_nrpn): CC 99 = 120 selects the SoundFont
#: generators, CC 98 the generator number, the data entry is 14 bit centred at
#: 8192, and for these two generators one step is 2 timecents.
NRPN_SOUNDFONT_MSB = 120
GEN_DECAY_VOL_ENV = 36
GEN_RELEASE_VOL_ENV = 38
TAIL_GENERATORS = (GEN_DECAY_VOL_ENV, GEN_RELEASE_VOL_ENV)
NRPN_CENTRE = 8192
TIMECENTS_PER_STEP = 2


def tail_timecents(mult: float) -> int:
    """The offset for a Tail multiplier (0.25-4x): 1200 timecents per doubling."""
    return int(round(1200.0 * math.log2(max(1e-3, float(mult)))))


def tail_messages(timecents: int, channel: int) -> list[list[int]]:
    """Offset the decay and release generators of `channel` by `timecents`.

    Each generator is one self-contained sequence: RPN null (CC 101/100 = 127)
    first, because FluidSynth forgets the NRPN selection after every data entry
    it applies and a second data entry would otherwise hit generator 0; then the
    LSB, the selection, and last the MSB, which is what applies it."""
    data = max(0, min(16383, NRPN_CENTRE + int(round(timecents / TIMECENTS_PER_STEP))))
    out: list[list[int]] = []
    for gen in TAIL_GENERATORS:
        out += [
            [0xB0 | channel, 101, 127],
            [0xB0 | channel, 100, 127],
            [0xB0 | channel, 38, data & 127],
            [0xB0 | channel, 99, NRPN_SOUNDFONT_MSB],
            [0xB0 | channel, 98, gen],
            [0xB0 | channel, 6, data >> 7],
        ]
    return out


def to_cc(amount: float) -> int:
    return max(0, min(127, int(round(float(amount) * 127))))


def sends(mask: int, depth: float, levels=None) -> tuple[int, int]:
    """(reverb CC, chorus CC) for an enable mask, the overall depth (0-1) and the
    per-effect levels (0-1, by effect id; None is every level 1.0)."""
    out = []
    for effect_id in EFFECT_IDS:
        level = 1.0 if levels is None or effect_id >= len(levels) else float(levels[effect_id])
        out.append(to_cc(depth * level) if mask & (1 << effect_id) else 0)
    return out[0], out[1]
