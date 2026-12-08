"""The Sampler's effects, on the model Surge's are: `FxPolicy`.

An on/off mask per effect, a level per effect relative to one depth, the
Effect fader and the mod wheel as that depth, and a two-way wheel target (Patch
mod: CC 1 reaches the engine, its normal job; Effect: the wheel is the depth).
Each send is depth x level, or 0 for an effect that is off (`sampler_fx.sends`).

Only what differs from Surge is here:

  the effects   Reverb and Chorus (FluidSynth CC 91 / 93), not the FX host's
                seven; ids 0 and 1 are the mask's bits. No dry-bass row.
  the wheel     the Settings default is Surge's own (`fp.MOD_WHEEL_PREF_KEY`, read
                at start and set with it); with no patch file to ask, the loaded preset "uses the wheel":
                Patch mod is always a real choice, so the switch is always shown
  who sends     the router (`midi_router`), as `Cc1Router` does for the FX host
  the store     one entry per preset, keyed by its stable key, in the Sampler's
                own file (`sampler_stores`)

The rest (the route file, stamps, pickup, depth follow, the fader's request, the
per-patch store and its debounced write) is `FxPolicy`'s own code.
"""

from __future__ import annotations

from patch_browser import fx_host_protocol
from patch_browser import fx_policy as fp
from patch_browser import sampler_fx
from patch_browser.sampler_fx import EFFECT_CHORUS, EFFECT_IDS, EFFECT_REVERB
from patch_browser.sampler_stores import SamplerStores

EFFECT_NAMES = {EFFECT_REVERB: "Reverb", EFFECT_CHORUS: fx_host_protocol.EFFECT_NAMES[fx_host_protocol.EFFECT_CHORUS]}


def effects_on(mask: int) -> tuple[int, ...]:
    return tuple(i for i in EFFECT_IDS if mask & (1 << i))


def chain_names(mask: int) -> str:
    on = effects_on(mask)
    return fp.CHAIN_JOIN.join(EFFECT_NAMES[i] for i in on) if on else fp.NO_FX_LABEL


def chain_count(mask: int) -> str:
    n = len(effects_on(mask))
    return f"{n} FX" if n else fp.NO_FX_LABEL


class SamplerFxPolicy(fp.FxPolicy):
    has_bass = False
    #: A preset never set starts with every effect armed (levels are already
    #: full by default) and the depth at 0: silent until the Effect fader or
    #: the wheel raises it (owner, 2026-12-03).
    factory_mask = sum(1 << i for i in EFFECT_IDS)

    def __init__(self, stores: SamplerStores, *, route_path=None, levels_path=None, clock=None) -> None:
        kwargs = {} if clock is None else {"clock": clock}
        super().__init__(
            enabled=True,  # no FX host: the engine's own sends
            route_path=route_path or sampler_fx.fx_route_path(),
            levels_path=levels_path or sampler_fx.fx_levels_path(),
            store=stores.fx,
            **kwargs,
        )
        self.stores = stores

    # --- the effects --------------------------------------------------------

    @property
    def effect_ids(self) -> tuple[int, ...]:
        return EFFECT_IDS

    def effect_label(self, effect_id: int) -> str:
        return EFFECT_NAMES[effect_id]

    def is_on(self, effect_id: int) -> bool:
        return bool(self.mask & (1 << effect_id))

    @property
    def effect_locked(self) -> bool:
        return not effects_on(self.mask)

    @property
    def bass_locked(self) -> bool:
        return True

    def chain_label(self, fits=fp._always_fits) -> str:
        names = chain_names(self.mask)
        return names if fits(names) else chain_count(self.mask)

    def knob_label(self, fits=fp._always_fits) -> str:
        if self.destination != fp.CC1_TO_FX:
            return fp.MOD_KNOB_PREFIX + fp.PATCH_MOD_FADER_LABEL
        return fp.MOD_KNOB_PREFIX + self.chain_label(lambda names: fits(fp.MOD_KNOB_PREFIX + names))

    def switch_label(self, fits=fp._always_fits) -> str:
        if self.destination != fp.CC1_TO_FX:
            return fp.PATCH_MOD_FADER_LABEL
        return self.chain_label(fits)

    # --- a preset loads -------------------------------------------------------

    def _reads_mod_wheel(self, patch_path) -> bool | None:
        """No patch file to ask: the wheel is always a real choice here (Patch
        mod is CC 1 to the engine, or the overall amount), so it is never
        locked. Said outright, not left to a failed file read."""
        return True

    @property
    def preset_key(self) -> str | None:
        return None if self._patch_ref is None else self._patch_ref[2]

    def on_preset_loaded(self, item: dict) -> None:
        """Resolve the preset's own setup (its effects, depth, levels, wheel
        target); one that was never set has every effect armed at full level and
        the depth at 0, so it plays dry until the fader or the wheel raises it."""
        self.on_patch_loaded(None, patch_name=str(item["name"]), stable_key=item.get("stable_key"))
