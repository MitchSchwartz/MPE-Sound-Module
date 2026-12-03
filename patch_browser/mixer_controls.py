"""Reusable mixer fader bindings — one control per column (Vol / Tail / Touch / Norm / Patch mod / Effect).

Fader semantics: docs/TOUCH_PATCH_BROWSER.md §Mixer faders (Tail ≠ Touch ≠ Norm).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from patch_browser.fx_policy import EFFECT_FADER_LABEL, PATCH_MOD_FADER_LABEL
from patch_browser.patch_hold import (
    DEFAULT_HOLD_MULT,
    HOLD_OFFSET_MAX,
    HOLD_OFFSET_MIN,
    PatchHoldStore,
    clamp_hold_offset,
    hold_mult_to_offset,
    hold_offset_to_mult,
)
from patch_browser.patch_normalization import NORM_GAIN_DB_MAX, NORM_GAIN_DB_MIN, volume_fader_display_db
from patch_browser.patch_pressure import (
    TOUCH_DISPLAY_CLEAR_EPSILON,
    TOUCH_DISPLAY_MAX,
    TOUCH_DISPLAY_MIN,
    TOUCH_OFFSET_CLEAR_EPSILON,
    cal_floor_to_touch_anchor,
    touch_fader_to_offset,
    touch_fader_value,
)
from patch_browser.patch_sidecar_key import sidecar_kwargs_from_patch
from patch_browser.sampler_items import is_sampler_item
from patch_browser.sampler_stores import NORM_MAX_DB, NORM_MIN_DB
from patch_browser.touch_ui_constants import DEFAULT_VOLUME, VOLUME_MAX, VOLUME_MIN


@dataclass(frozen=True)
class MixerControlSpec:
    channel_id: str
    label: str
    min_value: float
    max_value: float


@runtime_checkable
class MixerControl(Protocol):
    spec: MixerControlSpec

    def visible(self, browser) -> bool: ...

    def read(self, browser) -> float: ...

    def default(self, browser) -> float: ...

    def write(self, browser, value: float, *, persist: bool) -> None: ...

    def reset(self, browser) -> None: ...

    def format(self, value: float) -> str: ...

    def persist(self, browser) -> None: ...


def _surge_patch(browser) -> dict | None:
    """The detail patch, when it is a Surge patch. The Surge-store controls (Tail,
    Norm, Touch) read it through here, so a Sampler preset in `detail_patch` can
    never reach Surge's sidecar files under an `sf:` key."""
    patch = browser.detail_patch
    return None if is_sampler_item(patch) else patch


def _sampler_preset(browser) -> dict | None:
    """The detail patch, when it is a Sampler preset: the Sampler's controls
    read it through here and write only the Sampler's stores."""
    patch = browser.detail_patch
    return patch if is_sampler_item(patch) else None


def sync_pressure_live(browser, floor: float | None = None) -> None:
    patch = _surge_patch(browser)
    if not patch:
        return
    kw = sidecar_kwargs_from_patch(patch)
    store = browser.loader.pressure
    eff = (
        store.get_effective_floor(patch["name"], **kw)
        if floor is None
        else float(floor)
    )
    store.write_live_state(patch["name"], eff, **kw)


def _format_hold_offset(value: float) -> str:
    pts = round(clamp_hold_offset(value) * 100)
    if pts > 0:
        return f"+{pts}"
    return str(pts)


def _format_touch_display(value: float) -> str:
    from patch_browser.patch_pressure import clamp_touch_display

    pts = round(clamp_touch_display(value))
    if pts > 0:
        return f"+{pts}"
    return str(pts)


class VolumeControl:
    spec = MixerControlSpec("volume", "Vol", VOLUME_MIN, VOLUME_MAX)

    def visible(self, browser) -> bool:
        return True

    def read(self, browser) -> float:
        return float(browser.volume_level)

    def default(self, browser) -> float:
        device = getattr(browser, "device_volume", None)
        position = device.default_position() if device is not None else None
        return DEFAULT_VOLUME if position is None else position

    def write(self, browser, value: float, *, persist: bool) -> None:
        browser._apply_volume(max(self.spec.min_value, min(self.spec.max_value, value)))

    def reset(self, browser) -> None:
        browser._apply_volume(self.default(browser))
        browser._toast("Volume reset", 1.2)

    def format(self, value: float) -> str:
        return volume_fader_display_db(
            value, fader_min=VOLUME_MIN, fader_max=VOLUME_MAX
        )

    def format_for(self, browser, value: float) -> str:
        """Device mode shows the DAC's own dB; trim mode shows the stage trim."""
        device = getattr(browser, "device_volume", None)
        if device is not None and device.active:
            return device.format_db()
        return self.format(value)

    def persist(self, browser) -> None:
        pass


class TailControl:
    spec = MixerControlSpec("tail", "Tail", HOLD_OFFSET_MIN, HOLD_OFFSET_MAX)

    # The three hooks the Sampler's Tail overrides; the rest is one control.
    def _patch(self, browser) -> dict | None:
        return _surge_patch(browser)

    def _store(self, browser):
        return browser.loader.hold

    def _applied(self, browser, patch: dict) -> None:
        """The stored multiplier changed: put it on the engine if this patch is playing."""
        loaded = browser.loaded_patch_info
        if loaded and browser.loader.osc_enabled and PatchHoldStore.refs_match(loaded, patch):
            browser.loader.refresh_hold(patch["name"])

    def visible(self, browser) -> bool:
        return bool(self._patch(browser))

    def read(self, browser) -> float:
        patch = self._patch(browser)
        if not patch:
            return 0.0
        mult = self._store(browser).get_effective_hold_mult(patch["name"], **sidecar_kwargs_from_patch(patch))
        return hold_mult_to_offset(mult)

    def default(self, browser) -> float:
        return 0.0

    def write(self, browser, value: float, *, persist: bool) -> None:
        patch = self._patch(browser)
        if not patch:
            return
        kw = sidecar_kwargs_from_patch(patch)
        store = self._store(browser)
        clamped = hold_offset_to_mult(value)
        if abs(clamped - DEFAULT_HOLD_MULT) < 0.02:
            store.clear_user_hold_mult(patch["name"], persist=persist, **kw)
        else:
            store.set_user_hold_mult(patch["name"], clamped, persist=persist, **kw)
        self._applied(browser, patch)

    def reset(self, browser) -> None:
        patch = self._patch(browser)
        if not patch:
            return
        self._store(browser).clear_user_hold_mult(patch["name"], **sidecar_kwargs_from_patch(patch))
        self._applied(browser, patch)
        browser._toast("Tail reset to 0", 1.5)

    def format(self, value: float) -> str:
        return _format_hold_offset(value)

    def persist(self, browser) -> None:
        self._store(browser).save()


class SamplerTailControl(TailControl):
    """The same fader on a Sampler preset: its multiplier lives in the Sampler's
    own hold store, keyed by the preset."""

    def _patch(self, browser) -> dict | None:
        return _sampler_preset(browser)

    def _store(self, browser):
        return browser.provider.stores.hold

    def _applied(self, browser, patch: dict) -> None:
        browser.provider.voice_changed(patch)


class NormControl:
    """Per-patch trim offset from calibrated gain (v2 Norm fader)."""

    spec = MixerControlSpec("norm", "Norm", NORM_GAIN_DB_MIN, NORM_GAIN_DB_MAX)

    def visible(self, browser) -> bool:
        if not _surge_patch(browser):
            return False
        store = browser.loader.normalization
        if not store.is_globally_enabled():
            return False
        kw = sidecar_kwargs_from_patch(_surge_patch(browser))
        return store.is_enabled(_surge_patch(browser)["name"], **kw)

    @staticmethod
    def _position(browser) -> float:
        """The fader's position in stage dB, unclamped (`norm_fader_db`). The
        authored volumes are the loader's while the detail patch is the one
        loaded; otherwise unknown, which errs quiet."""
        patch = _surge_patch(browser)
        store = browser.loader.normalization
        loaded = browser.loaded_patch_info
        authored = authored_b = None
        if loaded and store.refs_match(loaded, patch):
            authored = getattr(browser.loader, "_authored_volume", None)
            authored_b = getattr(browser.loader, "_authored_volume_b", None)
        value = store.get_norm_fader_db(
            patch["name"], authored_volume=authored, authored_volume_b=authored_b,
            **sidecar_kwargs_from_patch(patch),
        )
        return float(value) if isinstance(value, (int, float)) else 0.0

    def read(self, browser) -> float:
        if not _surge_patch(browser):
            return 0.0
        return max(self.spec.min_value, min(self.spec.max_value, self._position(browser)))

    def default(self, browser) -> float:
        if not _surge_patch(browser):
            return 0.0
        kw = sidecar_kwargs_from_patch(_surge_patch(browser))
        gain = browser.loader.normalization.get_slider_default_gain_db(
            _surge_patch(browser)["name"], **kw
        )
        return max(self.spec.min_value, min(self.spec.max_value, gain))

    def write(self, browser, value: float, *, persist: bool) -> None:
        if not _surge_patch(browser):
            return
        patch = _surge_patch(browser)
        kw = sidecar_kwargs_from_patch(patch)
        name = patch["name"]
        store = browser.loader.normalization
        clamped = max(self.spec.min_value, min(self.spec.max_value, float(value)))
        if clamped <= self.spec.min_value and self._position(browser) < self.spec.min_value:
            # A cut kept below the fader's bottom ("min"): the fader at its own
            # bottom is where it already sits, not a request for -30, which is louder.
            return
        if abs(clamped) < 0.05:
            store.clear_user_trim_db(name, persist=persist, **kw)
        else:
            store.set_user_trim_db(name, clamped, persist=persist, **kw)
        loaded = browser.loaded_patch_info
        if (
            loaded
            and browser.loader.osc_enabled
            and store.refs_match(loaded, patch)
        ):
            browser.loader.refresh_patch_volume(name)

    def reset(self, browser) -> None:
        if not _surge_patch(browser):
            return
        patch = _surge_patch(browser)
        kw = sidecar_kwargs_from_patch(patch)
        name = patch["name"]
        store = browser.loader.normalization
        store.clear_user_trim_db(name, **kw)
        loaded = browser.loaded_patch_info
        if (
            loaded
            and browser.loader.osc_enabled
            and store.refs_match(loaded, patch)
        ):
            browser.loader.refresh_patch_volume(name)
        browser._toast("Norm trim reset to calibrated baseline", 1.5)

    def format(self, value: float) -> str:
        return f"{value:+.1f}"

    def format_for(self, browser, value: float) -> str:
        """"max" while the loaded patch's peak ceiling holds the trim, so a fader
        that has stopped acting does not look broken. "min" when the stored trim
        is below the fader's bottom (a cut the stage migration kept exactly,
        `migrate_trim_to_stage`): the fader sits at its bottom and plays quieter
        than that position."""
        patch = _surge_patch(browser)
        loaded = browser.loaded_patch_info
        store = browser.loader.normalization
        if patch and self._position(browser) < self.spec.min_value:
            return "min"
        if (
            patch
            and loaded
            and store.refs_match(loaded, patch)
            and getattr(browser.loader, "norm_at_ceiling", False) is True
        ):
            return "max"
        return self.format(value)

    def persist(self, browser) -> None:
        browser.loader.normalization.save()


class SamplerNormControl:
    """Norm on a Sampler preset: its trim in dB, same fader, label and double-tap
    reset as Surge's. No calibration sits under it, so the default is 0 dB (the
    engine's own level) and the range is `sampler_stores.NORM_MIN_DB..NORM_MAX_DB`:
    FluidSynth's volume (CC 7) tops out a little above its default."""

    spec = MixerControlSpec("norm", "Norm", NORM_MIN_DB, NORM_MAX_DB)

    def visible(self, browser) -> bool:
        return bool(_sampler_preset(browser))

    def read(self, browser) -> float:
        patch = _sampler_preset(browser)
        if not patch:
            return 0.0
        return browser.provider.stores.norm.get_trim_db(patch["name"], **sidecar_kwargs_from_patch(patch))

    def default(self, browser) -> float:
        return 0.0

    def write(self, browser, value: float, *, persist: bool) -> None:
        patch = _sampler_preset(browser)
        if not patch:
            return
        browser.provider.stores.norm.set_trim_db(
            patch["name"], max(self.spec.min_value, min(self.spec.max_value, float(value))),
            persist=persist, **sidecar_kwargs_from_patch(patch),
        )
        browser.provider.voice_changed(patch)

    def reset(self, browser) -> None:
        patch = _sampler_preset(browser)
        if not patch:
            return
        browser.provider.stores.norm.clear_trim_db(patch["name"], **sidecar_kwargs_from_patch(patch))
        browser.provider.voice_changed(patch)
        browser._toast("Norm reset", 1.5)

    def format(self, value: float) -> str:
        return f"{value:+.1f}"

    def persist(self, browser) -> None:
        browser.provider.stores.norm.save()


class TouchControl:
    """±50 fader: cal anchor + trim; double-tap restores cal position."""

    spec = MixerControlSpec("touch", "Touch", TOUCH_DISPLAY_MIN, TOUCH_DISPLAY_MAX)

    def visible(self, browser) -> bool:
        return bool(_surge_patch(browser))

    def read(self, browser) -> float:
        if not _surge_patch(browser):
            return 0.0
        store = browser.loader.pressure
        patch = _surge_patch(browser)
        kw = sidecar_kwargs_from_patch(patch)
        name = patch["name"]
        baseline = store.get_slider_default_floor(name, **kw)
        offset = store.get_user_touch_offset(name, **kw)
        return touch_fader_value(baseline, offset)

    def default(self, browser) -> float:
        if not _surge_patch(browser):
            return 0.0
        store = browser.loader.pressure
        kw = sidecar_kwargs_from_patch(_surge_patch(browser))
        return cal_floor_to_touch_anchor(
            store.get_slider_default_floor(_surge_patch(browser)["name"], **kw)
        )

    def write(self, browser, value: float, *, persist: bool) -> None:
        if not _surge_patch(browser):
            return
        patch = _surge_patch(browser)
        kw = sidecar_kwargs_from_patch(patch)
        name = patch["name"]
        store = browser.loader.pressure
        baseline = store.get_slider_default_floor(name, **kw)
        offset = touch_fader_to_offset(value, baseline)
        if abs(offset) < TOUCH_OFFSET_CLEAR_EPSILON:
            store.clear_user_touch_offset(name, persist=persist, **kw)
        else:
            store.set_user_touch_offset(name, offset, persist=persist, **kw)
        sync_pressure_live(browser)

    def reset(self, browser) -> None:
        if not _surge_patch(browser):
            return
        patch = _surge_patch(browser)
        kw = sidecar_kwargs_from_patch(patch)
        name = patch["name"]
        store = browser.loader.pressure
        store.clear_user_touch_offset(name, **kw)
        cal_floor = store.get_slider_default_floor(name, **kw)
        sync_pressure_live(browser, cal_floor)
        cal_display = cal_floor_to_touch_anchor(cal_floor)
        if store.get_calibrated_floor(name, **kw) is not None:
            browser._toast(f"Touch reset to {_format_touch_display(cal_display)}", 1.2)
        else:
            browser._toast("Touch reset", 1.2)

    def format(self, value: float) -> str:
        return _format_touch_display(value)

    def persist(self, browser) -> None:
        browser.loader.pressure.save()


class PatchModControl:
    """On-screen mod wheel: sends CC 1 to Surge (via OSC), never to the FX.

    Not persisted: it is a performance control, like the hardware wheel. The
    handle follows the knob while CC 1 goes to Surge (`FxPolicy.poll_levels`).

    A patch with no mod-wheel routing (`FxPolicy.patch_mod_locked`) greys it
    out: it reads 0 and takes no input. The kept value is only hidden.
    """

    spec = MixerControlSpec("patch_mod", PATCH_MOD_FADER_LABEL, 0.0, 127.0)

    def visible(self, browser) -> bool:
        return bool(browser.detail_patch)

    def enabled(self, browser) -> bool:
        return not browser.fx_model.patch_mod_locked

    def read(self, browser) -> float:
        if not self.enabled(browser):
            return 0.0
        return float(browser.fx_model.patch_mod)

    def default(self, browser) -> float:
        return 0.0

    def write(self, browser, value: float, *, persist: bool) -> None:
        if not self.enabled(browser):
            return
        browser.provider.send_patch_mod(value, final=persist)

    def reset(self, browser) -> None:
        if not self.enabled(browser):
            return
        self.write(browser, 0.0, persist=True)
        browser._toast("Patch mod reset", 1.2)

    def format(self, value: float) -> str:
        return str(int(round(value)))

    def persist(self, browser) -> None:
        browser.fx_model.finish_patch_mod()


class EffectControl:
    """FX host depth (0 = bypass). Shown only when MPE_FX_HOST is on.

    A request to the remapper, which owns depth; the handle follows the depth
    in force, so it moves when the hardware knob does. Its label names the
    enabled effects (or counts them, or says "No FX"; `fx_policy.chain_label`),
    and a tap on the label opens the effect picker.

    With no effect ticked (`FxPolicy.effect_locked`) it is greyed out as Patch
    mod is: it reads 0 and takes no input. Display only: the patch's stored
    depth is kept, and comes back when an effect is ticked. The label still
    opens the picker, which is how an effect gets ticked.
    """

    spec = MixerControlSpec("effect", EFFECT_FADER_LABEL, 0.0, 1.0)

    def visible(self, browser) -> bool:
        return bool(browser.detail_patch) and bool(browser.fx_model.enabled)

    def label_for(self, browser) -> str:
        return browser._effect_fader_label()

    def enabled(self, browser) -> bool:
        return not browser.fx_model.effect_locked

    def read(self, browser) -> float:
        if not self.enabled(browser):
            return 0.0
        return float(browser.fx_model.depth)

    def default(self, browser) -> float:
        return 0.0

    def write(self, browser, value: float, *, persist: bool) -> None:
        if not self.enabled(browser):
            return
        browser.fx_model.set_depth(value, final=persist)

    def reset(self, browser) -> None:
        if not self.enabled(browser):
            return
        browser.fx_model.set_depth(0.0, final=True)
        browser._toast("Effect off", 1.2)

    def format(self, value: float) -> str:
        return f"{round(max(0.0, min(1.0, value)) * 100)}%"

    def persist(self, browser) -> None:
        browser.fx_model.finish_depth()


#: Surge's right panel, in column order. The provider hands it out
#: (`SurgeProvider.mixer_controls`); the Sampler's is `SAMPLER_CONTROLS`.
_MIXER_CONTROLS: list[MixerControl] = [
    VolumeControl(),
    TailControl(),
    TouchControl(),
    NormControl(),
    PatchModControl(),
    EffectControl(),
]

#: The Sampler's: Surge's Vol, Patch mod and Effect (on the Sampler's FX model),
#: Tail and Norm on the Sampler's stores. No Touch (the swell comes later).
SAMPLER_CONTROLS: list[MixerControl] = [
    VolumeControl(),
    SamplerTailControl(),
    SamplerNormControl(),
    PatchModControl(),
    EffectControl(),
]


def mixer_controls_for_browser(browser) -> list[MixerControl]:
    return browser.provider.mixer_controls()


def mixer_control_by_id(browser, channel_id: str) -> MixerControl | None:
    """A control of the active tab's list. No browser (a label or spec lookup)
    means Surge's."""
    provider = getattr(browser, "provider", None)
    controls = _MIXER_CONTROLS if provider is None else provider.mixer_controls()
    for control in controls:
        if control.spec.channel_id == channel_id:
            return control
    return None
