"""Reusable mixer fader bindings — one control per column (Level / Patch mod / Effect / Oct / Tail / Touch / Norm).

Column order: the faders a Rack card shows come first, in the card's order
(`RACK_FADERS`), then Oct, then the rest in each provider's order
(`panel_order`). The card keeps the ones played often; the ones set less
often are only on the Patch screen and the open card.

Vol is the global master: the top bar's chip owns it on every screen, never a
slot's panel (`mixer_control_by_id` still answers for it).

Fader semantics: docs/TOUCH_PATCH_BROWSER.md §Mixer faders (Tail ≠ Touch ≠ Norm).
"""

from __future__ import annotations

import math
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
from patch_browser.patch_identity import is_surge_patch
from patch_browser import rack_octave
from patch_browser.mixer import OCTAVE_CHANNEL_ID
from patch_browser.rack_levels import LEVEL_MAX_DB, LEVEL_MIN_DB
from patch_browser.touch_ui_constants import DEFAULT_VOLUME, VOLUME_MAX, VOLUME_MIN


def split_ratio(value: float, bottom: float, top: float) -> float:
    """Fader position (0..1) for a value on a split scale: `bottom`..0 fills the
    lower half and 0..`top` the upper half, each linear in the value (dB)."""
    v = float(value)
    if v <= 0.0:
        return 0.5 * max(0.0, 1.0 - v / bottom) if bottom < 0 else 0.5
    if top <= 0.0:
        return 0.5
    return min(1.0, 0.5 + 0.5 * v / top)


def split_value(ratio: float, bottom: float, top: float) -> float:
    """The value at a fader position on the split scale (`split_ratio`'s inverse)."""
    r = max(0.0, min(1.0, float(ratio)))
    if r <= 0.5:
        return bottom * (1.0 - r / 0.5)
    return max(0.0, top) * (r - 0.5) / 0.5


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
    """Surge's own detail patch: its session's, whichever tab is up, so Surge's
    background code never follows the active tab (`nav_session`). Nothing that
    is not a Surge patch comes back, so a SoundFont preset can never reach
    Surge's sidecar files under an `sf:` key."""
    patch = browser.surge_session.detail_patch
    return None if not patch or not is_surge_patch(item=patch) else patch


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


def _scene_saved_slot(browser):
    """The loaded scene's entry for the control's slot, or None (no scene, or
    it does not hold the slot as it plays now). Level and Oct are the only
    faders a scene saves, so only their double-tap asks."""
    saved_slot = getattr(browser, "_scene_saved_slot", None)
    return saved_slot(browser.provider.engine) if saved_slot is not None else None


def _scene_dot_refresh(browser) -> None:
    """Recompute the scene dot now (the slot refresh compares Level and Oct)."""
    refresh = getattr(browser, "_refresh_engine_slots", None)
    if refresh is not None:
        refresh(force=True)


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


class LevelControl:
    """A slot's own output level, on top of its patch's Norm (`rack_levels`).

    Untouched it follows Norm and reads +0.0. Moving it pins it: the slot's
    total gain is stored, so changing Norm or recalibrating afterwards does not
    move it (the number shown, relative to the current Norm, can change while
    the sound does not). Double-tap unpins. Travel is Norm's, +/-30 around it,
    and the handle stops where the slot's boost stops (its peak ceiling, or
    where the Sampler's CC 7 runs out): the provider says how far that is.

    Engine-agnostic: everything goes through the slot's provider (a Rack card's
    `SlotView`, or the active tab's on the Patch screen).
    """

    spec = MixerControlSpec("level", "Level", LEVEL_MIN_DB, LEVEL_MAX_DB)

    def visible(self, browser) -> bool:
        """Where Vol was: shown with a patch on the panel, greyed while the slot
        plays nothing (`enabled`)."""
        return bool(browser.detail_patch) or self.enabled(browser)

    def enabled(self, browser) -> bool:
        return browser.provider.level_base_db() is not None

    def pinned(self, browser) -> bool:
        return browser.provider.level_pin() is not None

    def _top(self, browser) -> float:
        return max(0.0, min(self.spec.max_value, float(browser.provider.level_headroom_db())))

    def to_ratio(self, browser, value: float) -> float:
        return split_ratio(value, self.spec.min_value, self.spec.max_value)

    def from_ratio(self, browser, ratio: float) -> float:
        return min(split_value(ratio, self.spec.min_value, self.spec.max_value), self._top(browser))

    def limit_ratio(self, browser) -> float | None:
        top = self._top(browser)
        if top >= self.spec.max_value - 1e-9:
            return None
        return split_ratio(top, self.spec.min_value, self.spec.max_value)

    def _relative(self, browser) -> float:
        """The pin above (or below) the current Norm, in dB; 0 when unpinned."""
        provider = browser.provider
        pin, base = provider.level_pin(), provider.level_base_db()
        if pin is None or base is None:
            return 0.0
        return float(pin) - float(base)

    def read(self, browser) -> float:
        return max(self.spec.min_value, min(self.spec.max_value, self._relative(browser)))

    def default(self, browser) -> float:
        return 0.0

    def write(self, browser, value: float, *, persist: bool) -> None:
        provider = browser.provider
        base = provider.level_base_db()
        if base is None:
            return
        rel = max(self.spec.min_value, min(self._top(browser), float(value)))
        if abs(rel - self._relative(browser)) < 1e-9:
            # The level would not move (an unpinned slot at +0.0, say, dragged
            # up with no boost left): leave it, pinned or not, so a drag that
            # changes nothing doesn't mark the scene changed.
            return
        provider.pin_level(float(base) + rel, persist=persist)

    def reset(self, browser) -> None:
        """Back to the loaded scene's Level for this slot when the scene holds
        it (its pin, or following Norm), else unpinned (follows Norm)."""
        provider = browser.provider
        if provider.level_base_db() is None:
            return
        saved = _scene_saved_slot(browser)
        provider.pin_level(None if saved is None else saved.level_db)
        _scene_dot_refresh(browser)
        browser._toast("Level follows Norm" if saved is None else "Level back to scene", 1.5)

    def format(self, value: float) -> str:
        return f"{value:+.1f}"

    def format_for(self, browser, value: float) -> str:
        """The pin's real distance from Norm, even past the travel (after a
        recalibration), so the number never lies about the level."""
        rel = self._relative(browser)
        if self.pinned(browser) and not (self.spec.min_value <= rel <= self.spec.max_value):
            return self.format(rel)
        return self.format(value)

    def persist(self, browser) -> None:
        browser.provider.save_levels()


class TailControl:
    spec = MixerControlSpec("tail", "Tail", HOLD_OFFSET_MIN, HOLD_OFFSET_MAX)

    # The three hooks another engine's Tail overrides; the rest is one control.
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
    def _authored(browser) -> tuple[float | None, float | None]:
        """The loader's authored volumes while the detail patch is the one
        loaded; otherwise unknown."""
        patch = _surge_patch(browser)
        loaded = browser.loaded_patch_info
        if loaded and browser.loader.normalization.refs_match(loaded, patch):
            return (getattr(browser.loader, "_authored_volume", None),
                    getattr(browser.loader, "_authored_volume_b", None))
        return None, None

    def _top(self, browser) -> float:
        """The highest trim that still acts: where the patch's peak ceiling
        stops the boost (`norm_fader_top_db`)."""
        patch = _surge_patch(browser)
        if not patch:
            return self.spec.max_value
        authored, authored_b = self._authored(browser)
        top = browser.loader.normalization.get_norm_fader_top_db(
            patch["name"], authored_volume=authored, authored_volume_b=authored_b,
            **sidecar_kwargs_from_patch(patch),
        )
        return float(top) if isinstance(top, (int, float)) else self.spec.max_value

    def to_ratio(self, browser, value: float) -> float:
        """A fixed scale: 0 dB in the middle, each half linear in dB."""
        return split_ratio(value, self.spec.min_value, self.spec.max_value)

    def from_ratio(self, browser, ratio: float) -> float:
        """The handle stops where the boost stops (`_top`)."""
        return min(split_value(ratio, self.spec.min_value, self.spec.max_value), self._top(browser))

    def limit_ratio(self, browser) -> float | None:
        """The fader position above which the scale is out of reach (drawn
        greyed), or None when the whole travel acts."""
        top = self._top(browser)
        if top >= self.spec.max_value - 1e-9:
            return None
        return split_ratio(top, self.spec.min_value, self.spec.max_value)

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

    #: "Mod" under the fader, as on the Rack card (room for the FX label beside it);
    #: the knob switch still says "Patch mod".
    spec = MixerControlSpec("patch_mod", "Mod", 0.0, 127.0)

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

    def grab(self, browser) -> None:
        browser.fx_model.hold_patch_mod()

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

    def grab(self, browser) -> None:
        browser.fx_model.hold_depth()

    def persist(self, browser) -> None:
        browser.fx_model.finish_depth()


class OctaveControl:
    """A slot's Oct (`rack_octave`) as a stepped fader: whole octaves, the
    handle always on a step.

    A drag moves it in whole octaves: the value is the nearest step to where
    the finger has taken the handle (grab, lift rollback and double-tap are
    every fader's). Each step is written at once, file included: the MIDI
    router follows the file, so the next note-on plays at the new Oct. Hidden
    while the slot has no patch, and on the Rack's collapsed cards (set less
    often than Level, Mod and FX). Engine-agnostic: the slot is the provider's.
    """

    spec = MixerControlSpec(OCTAVE_CHANNEL_ID, "Oct", rack_octave.OCTAVE_MIN, rack_octave.OCTAVE_MAX)

    @staticmethod
    def _slot(browser) -> tuple[str | None, str | None]:
        """(engine, patch id) of the slot, or (None, None) with no patch in it."""
        provider = browser.provider
        patch_id = getattr(provider, "level_patch_id", None)
        patch = patch_id() if patch_id is not None else None
        return (provider.engine, patch) if patch is not None else (None, None)

    def visible(self, browser) -> bool:
        return self._slot(browser)[0] is not None

    def steps(self, browser) -> range:
        """The values the handle rests on (each drawn as a notch)."""
        return range(rack_octave.OCTAVE_MIN, rack_octave.OCTAVE_MAX + 1)

    def to_ratio(self, browser, value: float) -> float:
        lo, hi = self.spec.min_value, self.spec.max_value
        return (float(value) - lo) / (hi - lo)

    def from_ratio(self, browser, ratio: float) -> int:
        """The nearest step (halves go up)."""
        lo, hi = self.spec.min_value, self.spec.max_value
        return rack_octave.clamp_octave(int(math.floor(lo + ratio * (hi - lo) + 0.5)))

    def read(self, browser) -> float:
        engine, _patch = self._slot(browser)
        octaves = getattr(browser, "slot_octaves", None)
        return 0 if engine is None or octaves is None else octaves.get(engine)

    def default(self, browser) -> float:
        return 0

    def write(self, browser, value: float, *, persist: bool) -> None:
        """Every step change goes to the file, mid-drag too (`persist` is
        ignored): the router reads nothing else."""
        engine, patch = self._slot(browser)
        octaves = getattr(browser, "slot_octaves", None)
        if engine is None or octaves is None:
            return
        octaves.set(engine, int(math.floor(float(value) + 0.5)), patch)

    def reset(self, browser) -> None:
        """Back to the loaded scene's Oct for this slot when the scene holds
        it, else 0."""
        if not self.visible(browser):
            return
        saved = _scene_saved_slot(browser)
        self.write(browser, 0 if saved is None else saved.octave, persist=True)
        _scene_dot_refresh(browser)
        browser._toast("Oct reset to 0" if saved is None else "Oct back to scene", 1.2)

    def format(self, value: float) -> str:
        return rack_octave.format_octave(int(math.floor(float(value) + 0.5)))

    def persist(self, browser) -> None:
        """The release: the file already holds the value; the scene dot compares Oct."""
        refresh = getattr(browser, "_refresh_engine_slots", None)
        if refresh is not None:
            refresh()


#: The faders a Rack card shows, left to right: the control's id and the
#: card's fixed label. The Patch screen puts these first, in this order, and
#: the rest after (`panel_order`), so the two screens read in one sequence.
RACK_FADERS = (("level", "Level"), ("patch_mod", "Mod"), ("effect", "FX"))
#: Of the faders the Rack hides, these lead, in this order.
HIDDEN_FIRST = (OCTAVE_CHANNEL_ID,)


def panel_order(controls: list) -> list:
    """`controls` in the Patch screen's column order: the Rack's faders first
    (`RACK_FADERS`' order), then `HIDDEN_FIRST`, then the others in their own
    relative order."""
    lead = [channel_id for channel_id, _label in RACK_FADERS] + list(HIDDEN_FIRST)
    rank = {channel_id: i for i, channel_id in enumerate(lead)}
    return sorted(controls, key=lambda c: rank.get(c.spec.channel_id, len(rank)))


#: Surge's right panel, in column order. The provider hands it out
#: (`SurgeProvider.mixer_controls`); every engine's provider hands out its own.
_MIXER_CONTROLS: list[MixerControl] = panel_order([
    LevelControl(),
    PatchModControl(),
    EffectControl(),
    OctaveControl(),
    TailControl(),
    TouchControl(),
    NormControl(),
])

#: The global master Vol (the top bar's chip), on no slot's panel.
MASTER_VOLUME = VolumeControl()


def mixer_controls_for_browser(browser) -> list[MixerControl]:
    """The active tab's panel, in column order whatever order its provider keeps."""
    return panel_order(browser.provider.mixer_controls())


class SlotView:
    """The browser as one slot sees it: `provider`, `fx_model`, `detail_patch`,
    `loaded_patch_info` and `session` are that slot's own, whichever tab is up.
    Everything else is the browser's.

    A control's `browser` argument is its whole world. A Rack fader runs its
    control against this view, so it can never read or write the active tab's
    stores: Norm and the effect depth are saved per preset, and Sampler A and B
    share those files, so a fader resolved through the wrong tab would corrupt
    the other slot's saved values for good.

    Read-only: assigning anything raises, so a control that tried to set a
    browser attribute would fail loudly instead of writing to the view.
    """

    __slots__ = ("_browser", "_engine")

    def __init__(self, browser, engine: str) -> None:
        object.__setattr__(self, "_browser", browser)
        object.__setattr__(self, "_engine", engine)

    @property
    def engine(self) -> str:
        return self._engine

    @property
    def provider(self):
        return self._browser.providers[self._engine]

    @property
    def fx_model(self):
        return self.provider.fx

    @property
    def session(self):
        return self._browser.sessions[self._engine]

    @property
    def detail_patch(self):
        return self.session.detail_patch

    @property
    def loaded_patch_info(self):
        return self.session.loaded_patch_info

    def __getattr__(self, name: str):
        return getattr(self._browser, name)

    def __setattr__(self, name: str, value) -> None:
        raise AttributeError(f"SlotView is read-only (tried to set {name!r})")


def mixer_control_by_id(browser, channel_id: str) -> MixerControl | None:
    """A control of the active tab's list. No browser (a label or spec lookup)
    means Surge's."""
    provider = getattr(browser, "provider", None)
    controls = _MIXER_CONTROLS if provider is None else provider.mixer_controls()
    for control in controls:
        if control.spec.channel_id == channel_id:
            return control
    if channel_id == MASTER_VOLUME.spec.channel_id:
        return MASTER_VOLUME  # the top bar's chip: the master, whichever slot is up
    return None
