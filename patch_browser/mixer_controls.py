"""Reusable mixer fader bindings — one control per column (Vol / Tail / Touch / Norm / Patch mod / Effect).

Fader semantics: docs/TOUCH_PATCH_BROWSER.md §Mixer faders (Tail ≠ Touch ≠ Norm).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from patch_browser.fx_policy import EFFECT_FADER_LABEL, PATCH_MOD_FADER_LABEL
from patch_browser.sampler_fx import FX_CHORUS, FX_LABELS, FX_REVERB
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


def sync_pressure_live(browser, floor: float | None = None) -> None:
    if not browser.detail_patch:
        return
    patch = browser.detail_patch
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

    def visible(self, browser) -> bool:
        return bool(browser.detail_patch)

    def read(self, browser) -> float:
        if not browser.detail_patch:
            return 0.0
        kw = sidecar_kwargs_from_patch(browser.detail_patch)
        mult = browser.loader.hold.get_effective_hold_mult(
            browser.detail_patch["name"], **kw
        )
        return hold_mult_to_offset(mult)

    def default(self, browser) -> float:
        return 0.0

    def write(self, browser, value: float, *, persist: bool) -> None:
        if not browser.detail_patch:
            return
        patch = browser.detail_patch
        kw = sidecar_kwargs_from_patch(patch)
        name = patch["name"]
        store = browser.loader.hold
        clamped = hold_offset_to_mult(value)
        if abs(clamped - DEFAULT_HOLD_MULT) < 0.02:
            store.clear_user_hold_mult(name, persist=persist, **kw)
        else:
            store.set_user_hold_mult(name, clamped, persist=persist, **kw)
        loaded = browser.loaded_patch_info
        if loaded and browser.loader.osc_enabled and PatchHoldStore.refs_match(loaded, patch):
            browser.loader.refresh_hold(name)

    def reset(self, browser) -> None:
        if not browser.detail_patch:
            return
        patch = browser.detail_patch
        kw = sidecar_kwargs_from_patch(patch)
        name = patch["name"]
        store = browser.loader.hold
        store.clear_user_hold_mult(name, **kw)
        loaded = browser.loaded_patch_info
        if loaded and browser.loader.osc_enabled and PatchHoldStore.refs_match(loaded, patch):
            browser.loader.refresh_hold(name)
        browser._toast("Tail reset to 0", 1.5)

    def format(self, value: float) -> str:
        return _format_hold_offset(value)

    def persist(self, browser) -> None:
        browser.loader.hold.save()


class NormControl:
    """Per-patch trim offset from calibrated gain (v2 Norm fader)."""

    spec = MixerControlSpec("norm", "Norm", NORM_GAIN_DB_MIN, NORM_GAIN_DB_MAX)

    def visible(self, browser) -> bool:
        if not browser.detail_patch:
            return False
        store = browser.loader.normalization
        if not store.is_globally_enabled():
            return False
        kw = sidecar_kwargs_from_patch(browser.detail_patch)
        return store.is_enabled(browser.detail_patch["name"], **kw)

    @staticmethod
    def _position(browser) -> float:
        """The fader's position in stage dB, unclamped (`norm_fader_db`). The
        authored volumes are the loader's while the detail patch is the one
        loaded; otherwise unknown, which errs quiet."""
        patch = browser.detail_patch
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
        if not browser.detail_patch:
            return 0.0
        return max(self.spec.min_value, min(self.spec.max_value, self._position(browser)))

    def default(self, browser) -> float:
        if not browser.detail_patch:
            return 0.0
        kw = sidecar_kwargs_from_patch(browser.detail_patch)
        gain = browser.loader.normalization.get_slider_default_gain_db(
            browser.detail_patch["name"], **kw
        )
        return max(self.spec.min_value, min(self.spec.max_value, gain))

    def write(self, browser, value: float, *, persist: bool) -> None:
        if not browser.detail_patch:
            return
        patch = browser.detail_patch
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
        if not browser.detail_patch:
            return
        patch = browser.detail_patch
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
        patch = browser.detail_patch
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


class TouchControl:
    """±50 fader: cal anchor + trim; double-tap restores cal position."""

    spec = MixerControlSpec("touch", "Touch", TOUCH_DISPLAY_MIN, TOUCH_DISPLAY_MAX)

    def visible(self, browser) -> bool:
        return bool(browser.detail_patch)

    def read(self, browser) -> float:
        if not browser.detail_patch:
            return 0.0
        store = browser.loader.pressure
        patch = browser.detail_patch
        kw = sidecar_kwargs_from_patch(patch)
        name = patch["name"]
        baseline = store.get_slider_default_floor(name, **kw)
        offset = store.get_user_touch_offset(name, **kw)
        return touch_fader_value(baseline, offset)

    def default(self, browser) -> float:
        if not browser.detail_patch:
            return 0.0
        store = browser.loader.pressure
        kw = sidecar_kwargs_from_patch(browser.detail_patch)
        return cal_floor_to_touch_anchor(
            store.get_slider_default_floor(browser.detail_patch["name"], **kw)
        )

    def write(self, browser, value: float, *, persist: bool) -> None:
        if not browser.detail_patch:
            return
        patch = browser.detail_patch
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
        if not browser.detail_patch:
            return
        patch = browser.detail_patch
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
        return not browser.fx_policy.patch_mod_locked

    def read(self, browser) -> float:
        if not self.enabled(browser):
            return 0.0
        return float(browser.fx_policy.patch_mod)

    def default(self, browser) -> float:
        return 0.0

    def write(self, browser, value: float, *, persist: bool) -> None:
        if not self.enabled(browser):
            return
        # The loader holds the same FxPolicy as browser.fx_policy.
        browser.loader.send_patch_mod(value, final=persist)

    def reset(self, browser) -> None:
        if not self.enabled(browser):
            return
        self.write(browser, 0.0, persist=True)
        browser._toast("Patch mod reset", 1.2)

    def format(self, value: float) -> str:
        return str(int(round(value)))

    def persist(self, browser) -> None:
        browser.fx_policy.finish_patch_mod()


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
        return bool(browser.detail_patch) and bool(browser.fx_policy.enabled)

    def label_for(self, browser) -> str:
        return browser._effect_fader_label()

    def enabled(self, browser) -> bool:
        return not browser.fx_policy.effect_locked

    def read(self, browser) -> float:
        if not self.enabled(browser):
            return 0.0
        return float(browser.fx_policy.depth)

    def default(self, browser) -> float:
        return 0.0

    def write(self, browser, value: float, *, persist: bool) -> None:
        if not self.enabled(browser):
            return
        browser.fx_policy.set_depth(value, final=persist)

    def reset(self, browser) -> None:
        if not self.enabled(browser):
            return
        browser.fx_policy.set_depth(0.0, final=True)
        browser._toast("Effect off", 1.2)

    def format(self, value: float) -> str:
        return f"{round(max(0.0, min(1.0, value)) * 100)}%"

    def persist(self, browser) -> None:
        browser.fx_policy.finish_depth()


class SamplerFxControl:
    """FluidSynth's reverb or chorus send: one fader per effect, shown in place
    of Surge's controls while the Sampler slot is active. The UI half of
    `patch_browser.sampler_fx` (the router applies it as CC 91 / 93).

    While the mod wheel is assigned to this effect the fader is greyed out as
    Patch mod is for a patch with no wheel routing: it reads 0 and takes no
    input, and the kept amount comes back when the wheel is reassigned.
    """

    def __init__(self, fx: str, label: str) -> None:
        self.fx = fx
        self.spec = MixerControlSpec(f"sampler_{fx}", label, 0.0, 1.0)

    def visible(self, browser) -> bool:
        return True

    def enabled(self, browser) -> bool:
        return not browser.sampler_fx.locked(self.fx)

    def read(self, browser) -> float:
        return browser.sampler_fx.level(self.fx) if self.enabled(browser) else 0.0

    def default(self, browser) -> float:
        return 0.0

    def write(self, browser, value: float, *, persist: bool) -> None:
        if self.enabled(browser):
            browser.sampler_fx.set_level(self.fx, value, final=persist)

    def reset(self, browser) -> None:
        if self.enabled(browser):
            browser.sampler_fx.set_level(self.fx, 0.0, final=True)
            browser._toast(f"{self.spec.label} off", 1.2)

    def format(self, value: float) -> str:
        return f"{round(max(0.0, min(1.0, value)) * 100)}%"

    def persist(self, browser) -> None:
        browser.sampler_fx.finish()


_MIXER_CONTROLS: list[MixerControl] = [
    VolumeControl(),
    TailControl(),
    TouchControl(),
    NormControl(),
    PatchModControl(),
    EffectControl(),
]

class SamplerVolumeControl(VolumeControl):
    """The same fader, offered on the Sampler screen only where it reaches the
    sampler. The sampler goes straight to the playback ports, past the FX host,
    so the fader's trim mode (the host's stage gain) never touches it; only the
    DAC's own level, device mode, does."""

    def visible(self, browser) -> bool:
        device = getattr(browser, "device_volume", None)
        return bool(device is not None and device.active)


#: Shown instead of the Surge list while the Sampler slot is active.
_SAMPLER_CONTROLS: list[MixerControl] = [
    SamplerVolumeControl(),
    SamplerFxControl(FX_REVERB, FX_LABELS[FX_REVERB]),
    SamplerFxControl(FX_CHORUS, FX_LABELS[FX_CHORUS]),
]


def mixer_controls_for_browser(browser) -> list[MixerControl]:
    from patch_browser.engine_slots import sampler_active

    return _SAMPLER_CONTROLS if sampler_active(browser) else _MIXER_CONTROLS


def mixer_control_by_id(browser, channel_id: str) -> MixerControl | None:
    del browser
    for control in (*_MIXER_CONTROLS, *_SAMPLER_CONTROLS):
        if control.spec.channel_id == channel_id:
            return control
    return None
