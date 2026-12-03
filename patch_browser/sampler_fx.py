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

from pathlib import Path

#: Bit positions in the route's enable mask, and the order the modal lists them.
EFFECT_REVERB = 0
EFFECT_CHORUS = 1
EFFECT_IDS = (EFFECT_REVERB, EFFECT_CHORUS)

CC_REVERB = 91
CC_CHORUS = 93
EFFECT_CCS = {EFFECT_REVERB: CC_REVERB, EFFECT_CHORUS: CC_CHORUS}

FX_ROUTE_FILE_NAME = "sampler-fx-route.json"
FX_LEVELS_FILE_NAME = "sampler-fx-levels.json"


def fx_route_path() -> Path:
    """UI -> router: the sampler's effect route, in the same shape as Surge's
    fx-route.json (`fx_policy.Route`)."""
    from patch_browser.mpe_run_dir import run_dir

    return run_dir() / FX_ROUTE_FILE_NAME


def fx_levels_path() -> Path:
    """Router -> UI: the depth in force and the last CC 1 sent (`fx_policy.Levels`)."""
    from patch_browser.mpe_run_dir import run_dir

    return run_dir() / FX_LEVELS_FILE_NAME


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
