"""The Sampler's right panel: Surge's Vol, Patch mod and Effect (on the Sampler's
FX model), and its own Tail and Norm on the Sampler's per-preset stores. No
Touch (the swell comes later).

Each control belongs to one `SamplerProvider` and reads that provider's own
session and stores, never the active tab's: a Surge control can never write a
Sampler preset (`mixer_controls._surge_patch`), and these can never write
Surge's files.
"""

from __future__ import annotations

from patch_browser import mixer_controls as mc
from patch_browser.mixer_controls import MixerControl, MixerControlSpec, split_ratio, split_value
from patch_browser.patch_sidecar_key import sidecar_kwargs_from_patch
from patch_browser.sampler_items import is_sampler_item
from patch_browser.sampler_stores import NORM_MAX_DB, NORM_MIN_DB


def _preset(provider) -> dict | None:
    """The provider's detail patch, when it is a Sampler preset."""
    patch = provider.session.detail_patch
    return patch if is_sampler_item(patch) else None


class SamplerTailControl(mc.TailControl):
    """Surge's Tail fader on a Sampler preset: its multiplier lives in the
    Sampler's own hold store, keyed by the preset."""

    def __init__(self, provider) -> None:
        self.provider = provider

    def _patch(self, browser) -> dict | None:
        return _preset(self.provider)

    def _store(self, browser):
        return self.provider.stores.hold

    def _applied(self, browser, patch: dict) -> None:
        self.provider.voice_changed(patch)


class SamplerNormControl:
    """Norm on a Sampler preset: its trim in dB, same fader, label and double-tap
    reset as Surge's. No calibration sits under it, so the default is 0 dB (the
    engine's own level) and the range is `sampler_stores.NORM_MIN_DB..NORM_MAX_DB`:
    FluidSynth's volume (CC 7) tops out a little above its default."""

    spec = MixerControlSpec("norm", "Norm", NORM_MIN_DB, NORM_MAX_DB)

    def __init__(self, provider) -> None:
        self.provider = provider

    def visible(self, browser) -> bool:
        return bool(_preset(self.provider))

    def to_ratio(self, browser, value: float) -> float:
        """0 dB in the middle, as Surge's Norm; each half linear in dB."""
        return split_ratio(value, self.spec.min_value, self.spec.max_value)

    def from_ratio(self, browser, ratio: float) -> float:
        return split_value(ratio, self.spec.min_value, self.spec.max_value)

    def read(self, browser) -> float:
        patch = _preset(self.provider)
        if not patch:
            return 0.0
        return self.provider.stores.norm.get_trim_db(patch["name"], **sidecar_kwargs_from_patch(patch))

    def default(self, browser) -> float:
        return 0.0

    def write(self, browser, value: float, *, persist: bool) -> None:
        patch = _preset(self.provider)
        if not patch:
            return
        self.provider.stores.norm.set_trim_db(
            patch["name"], max(self.spec.min_value, min(self.spec.max_value, float(value))),
            persist=persist, **sidecar_kwargs_from_patch(patch),
        )
        self.provider.voice_changed(patch)

    def reset(self, browser) -> None:
        patch = _preset(self.provider)
        if not patch:
            return
        self.provider.stores.norm.clear_trim_db(patch["name"], **sidecar_kwargs_from_patch(patch))
        self.provider.voice_changed(patch)
        browser._toast("Norm reset", 1.5)

    def format(self, value: float) -> str:
        return f"{value:+.1f}"

    def persist(self, browser) -> None:
        self.provider.stores.norm.save()


def controls_for(provider) -> list[MixerControl]:
    return [
        mc.VolumeControl(),
        SamplerTailControl(provider),
        SamplerNormControl(provider),
        mc.PatchModControl(),
        mc.EffectControl(),
    ]
