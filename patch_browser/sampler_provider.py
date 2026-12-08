"""The Sampler as an engine provider: its catalog, its session, its stores and
controls, its Settings switch, and what a tap on a preset does.

Everything the Sampler needs to select a preset is here, not in the browser:
`activate` saves the choice (restarting the unit only for a font that is not
the one playing), takes the preset's own setup, and answers with an
`Activation` the browser shows: a message for a toast, a `LoadWatch` while the
font loads. Nothing here calls back into the browser.
"""

from __future__ import annotations

import math
import time
from pathlib import Path

from patch_browser import (
    engine_slots, engine_switch, font_memory, rack_levels, rack_octave, sampler_calibration, sampler_controls, sampler_fonts,
    sampler_fx,
)
from patch_browser.engine_provider import Activation, LoadWatch, SettingsToggle, ToggleResult
from patch_browser.json_store import atomic_write_json
from patch_browser.nav_session import NavSession
from patch_browser.patch_sidecar_key import sidecar_kwargs_from_patch
from patch_browser.sampler_fx_policy import SamplerFxPolicy
from patch_browser.sampler_items import is_sampler_item, parse_key
from patch_browser.sampler_stores import SamplerStores
from patch_browser.all_patches_index import build_flat_patch_list
from patch_browser.soundfont_catalog import ALL_LABEL, FAVORITES_LABEL, SoundfontCatalog
from patch_browser.soundfont_presets import Preset, is_breath_preset



#: How long a pin a scene set for the preset it is bringing in holds the slot's
#: Level still (greyed) while the slot has not yet followed that preset. The
#: choice file is written before the pin, so the next refresh normally ends it;
#: this only bounds a follow that never comes (the preset missing from the list).
LEVEL_FOLLOW_WINDOW_S = 5.0


def _preset_key(patch: dict) -> str | None:
    """`<font key>@<bank>:<program>`: the key the router builds from the choice
    file, so it can tell a voice file for the slot's preset from a stale one."""
    try:
        return rack_levels.sampler_patch_id(patch["path"], patch["bank"], patch["program"])
    except (KeyError, TypeError):
        return None


def _is_breath(patch: dict) -> bool:
    try:
        return is_breath_preset(Path(patch["path"]), int(patch["bank"]), int(patch["program"]))
    except (KeyError, TypeError, ValueError):
        return False


#: The empty confirmation's memory line while the font's size is not known yet
#: (an sf3 still being parsed in the background).
FREES_UNKNOWN = "Frees the font's memory"

class SamplerProvider:
    """Sampler A. `SamplerBProvider` is this class on B's files; the two share one
    catalog and one set of per-preset stores, and each has its own navigator
    session and effects model."""

    engine = engine_switch.ENGINE_SAMPLER
    #: Which Sampler slot this provider plays (`engine_slots.SLOT_A` / `SLOT_B`).
    slot_id = engine_slots.SLOT_A
    has_normalize_toggle = False  # its Norm is a per-preset trim fader, with no calibration to switch off

    def __init__(self, catalog, stores: SamplerStores | None = None,
                 calibration: sampler_calibration.SamplerCalibration | None = None,
                 level_pins: rack_levels.LevelPins | None = None,
                 octaves: rack_octave.SlotOctaves | None = None) -> None:
        self.catalog = catalog
        #: The live Oct per slot (`rack_octave`), the browser's; in memory only
        #: for a provider built outside the UI.
        self.octaves = octaves if octaves is not None else rack_octave.SlotOctaves()
        #: The live Level pins (`rack_levels`), the browser's; in memory only
        #: for a provider built outside the UI.
        self.level_pins = level_pins if level_pins is not None else rack_levels.LevelPins()
        self.session = NavSession()
        self.stores = stores or SamplerStores.default()
        #: The measured loudness file (`sampler_calibration`); one per Sampler
        #: (B shares A's).
        self.calibration = calibration or sampler_calibration.SamplerCalibration()
        #: The global "Patch normalization" switch; with it off a preset's
        #: measured gain reads 0 (its trim and the headroom still apply).
        self.normalization_enabled = lambda: True
        self._font_paths: dict[str, Path] = {}
        self.stores.norm.calibrated = self._key_is_calibrated
        self.stores.norm.has_row = self.calibration.has_row
        self.fx = SamplerFxPolicy(
            self.stores,
            route_path=sampler_fx.fx_route_path(self.slot_id),
            levels_path=sampler_fx.fx_levels_path(self.slot_id),
        )
        self._controls = sampler_controls.controls_for(self)
        #: The owner's Off switch, from the file the unit's gate reads (correct
        #: from the first frame after boot or a UI restart).
        self.off = engine_switch.is_off(engine_switch.ENGINE_SAMPLER)
        self._off_stamp = engine_switch.off_stamp()
        #: This unit has a sampler at all (the router's published answer).
        self.provisioned = False
        self._sf: engine_slots.EffectiveSoundfont | None = None
        #: The Vol fader's stage trim in dB: 0 while the DAC is the level stage
        #: (the router then sends Norm alone), None at mute.
        self._trim_db: float | None = 0.0
        #: Device mode's fixed cut, which the Sampler carries like Surge's stage
        #: does (`DEVICE_MODE_SURGE_TRIM_DB`); 0 in trim mode.
        self._headroom_db = 0.0
        #: What the last published level was worked out from besides the preset:
        #: the calibration file and font hashes, the engine's gain, the switch.
        self._level_inputs: tuple | None = None
        self._voice_patch: dict | None = None
        self._voice_sent: tuple | None = None
        #: The slot was emptied since its last preset (no Level fader then).
        self._emptied = False
        #: (patch id, since) of a pin a scene set for the preset it is bringing
        #: in, until the slot follows it (`LEVEL_FOLLOW_WINDOW_S`).
        self._level_awaiting: tuple[str, float] | None = None
        #: Level's numbers (base, pin, headroom) and what they were worked out
        #: from: a fader draws every frame, the calibration lookups are not free.
        self._level_epoch = 0
        self._level_memo: tuple[tuple, tuple] | None = None
        #: Whether a font fits in memory beside the other slot's (`row_hold`).
        #: The engine holds fonts only while it runs: with the sampler off the
        #: marker is stale and MemAvailable already has that memory back.
        self.memory = font_memory.MemoryGuard(loaded_fonts=self._held_fonts)
        self._neighbour: tuple | None = None

    @classmethod
    def build(cls, host) -> "SamplerProvider":
        provider = cls(SoundfontCatalog(), level_pins=getattr(host, "level_pins", None),
                       octaves=getattr(host, "slot_octaves", None))
        provider.normalization_enabled = lambda: bool(host.loader.normalization.is_globally_enabled())
        return provider

    # --- the right panel -------------------------------------------------------

    def mixer_controls(self) -> list:
        return self._controls

    def send_patch_mod(self, value: float, *, final: bool = True) -> bool:
        self.fx.set_patch_mod(value, final=final)  # published; the router sends CC 1
        return True

    def voice_changed(self, patch: dict) -> None:
        """Norm or Tail of `patch` was edited (or it was just selected): publish
        what the router sends the engine, Norm and the Vol trim as one CC 7."""
        self._voice_patch = patch
        self._emptied = False
        self._level_awaiting = None  # the slot follows a preset now: a scene's pin for it applies
        self._publish_voice()

    def volume_changed(self, trim_db: float | None, *, headroom_db: float = 0.0) -> None:
        self._trim_db = trim_db
        self._headroom_db = headroom_db
        self._level_epoch += 1
        self._publish_voice()

    # --- the calibrated level ---------------------------------------------------

    def _font_for_key(self, stable_key: str) -> Path | None:
        path = self._font_paths.get(stable_key)
        if path is None:  # a font not found is asked again: the scan may not have reached it
            path = self.catalog.font_for_key(stable_key)
            if path is not None:
                self._font_paths[stable_key] = path
        return path

    def _key_is_calibrated(self, stable_key: str) -> bool:
        """The Norm store's question (D6): does this preset have a valid calibration now?"""
        font = self._font_for_key(stable_key)
        if font is None:
            return False
        parsed = parse_key(stable_key)
        if parsed is None:
            return False
        fixed = sampler_calibration.breath_fixed()
        return self.calibration.is_calibrated(stable_key, font, breath_fixed=fixed)

    def _calibration_of(self, patch: dict) -> tuple[float, float | None, float]:
        """(gain dB at the engine's gain, peak ceiling or None, the engine's gain)
        for the preset; 0.0 and None when unmeasured, or with normalization off."""
        g = sampler_calibration.engine_gain()
        key = patch.get("stable_key")
        if not key or not self.normalization_enabled():
            return 0.0, None, g
        font = Path(patch["path"])
        fixed = sampler_calibration.breath_fixed()
        return (self.calibration.gain_db(key, font, g, breath_fixed=fixed),
                self.calibration.ceiling_db(key, font, g, breath_fixed=fixed), g)

    def norm_fader_top_db(self, patch: dict) -> float:
        """The highest Norm trim that still acts for this preset now."""
        gain, ceiling, _g = self._calibration_of(patch)
        return sampler_calibration.norm_fader_top_db(
            gain_db=gain, ceiling_db=ceiling, headroom_db=self._headroom_db, vol_db=self._trim_db)

    def _current_level_inputs(self) -> tuple:
        return (self.calibration.generation, sampler_calibration.engine_gain(), bool(self.normalization_enabled()))

    def _publish_voice(self) -> None:
        """Written only when what the engine would be sent changed: a Norm drag
        is at most ~130 distinct writes, and a repeat is none."""
        self._level_epoch += 1  # whatever moved the voice may have moved Level's numbers
        patch = self._voice_patch
        if patch is None:
            return
        kw = sidecar_kwargs_from_patch(patch)
        gain, ceiling, g = self._calibration_of(patch)
        self._level_inputs = self._current_level_inputs()
        trim = self.stores.norm.get_trim_db(patch["name"], **kw)  # an old by-ear trim migrates here, once (D6)
        pin = self._pinned_level(gain + trim, ceiling)
        if pin is not None:
            # The Level pin stands in for the preset's calibrated level plus
            # trim, already under its ceiling or limit; CC 7's own top still
            # holds it.
            gain, trim = pin, 0.0
        cc7 = sampler_calibration.sampler_level_cc(
            gain_db=gain, trim_db=trim, ceiling_db=ceiling, headroom_db=self._headroom_db,
            vol_db=self._trim_db, engine_gain=g)
        tail = sampler_fx.tail_timecents(self.stores.hold.get_effective_hold_mult(patch["name"], **kw))
        # Which preset this describes, and whether it takes its level from CC 2.
        # The router applies a voice file only to the preset it names, and the
        # dedupe includes both: selecting an Expr. preset after a normal one at
        # the same level must still rewrite the file.
        preset_key = _preset_key(patch)
        breath = _is_breath(patch)
        state = (cc7, tail, preset_key, breath)
        if state == self._voice_sent:
            return
        try:
            atomic_write_json(sampler_fx.voice_path(self.slot_id),
                              {"cc7": cc7, "tail_tc": tail, "preset": preset_key, "breath": breath})
        except OSError as exc:
            print(f"Warning: could not publish the sampler's level ({exc})")
            return
        self._voice_sent = state

    # --- the Level fader (`rack_levels`) ---------------------------------------

    def level_patch_id(self) -> str | None:
        """The preset the slot plays: the one whose level is published."""
        if self._voice_patch is None or self._emptied:
            return None
        return _preset_key(self._voice_patch)

    @staticmethod
    def _gain_shift_db() -> float:
        """dB the running engine sits above the reference render. A Sampler pin
        is stored at the reference gain, so the same pin is the same loudness
        whatever gain the engine was started with: a raised engine gain lowers
        the CC 7 it is sent, as it lowers Norm's calibrated level."""
        g = sampler_calibration.engine_gain()
        if not (g > 0 and math.isfinite(g)):
            return 0.0
        return sampler_calibration.gain_shift_db(g)

    def _pin_record(self) -> rack_levels.LevelPin | None:
        pin, patch_id = self.level_pins.get(self.engine), self.level_patch_id()
        if pin is None or patch_id is None or not rack_levels.same_patch(pin.patch, patch_id):
            return None
        return pin

    def _pinned_level(self, base_db: float, ceiling_db: float | None) -> float | None:
        """The pin at the engine's gain as it plays, or None while Level follows
        Norm. Under the peak ceiling when there is one; with none (unmeasured,
        normalization off) under the pin's limit, fixed the first time it plays
        so at the louder of Norm's level then and as authored (`rack_levels`)."""
        pin = self._pin_record()
        if pin is None:
            return None
        shift = self._gain_shift_db()
        if ceiling_db is None and pin.limit_db is None:
            pin = self.level_pins.fix_limit(self.engine, pin, max(float(base_db), 0.0) + shift)
        limit = None if pin.limit_db is None else pin.limit_db - shift
        return rack_levels.capped(pin.db - shift, ceiling_db, limit)

    def _awaiting_scene_pin(self) -> bool:
        """A scene's pin waits for the preset it is bringing in: until the slot
        follows it, Level is still, so no move here can overwrite that pin."""
        if self._level_awaiting is None:
            return False
        if time.monotonic() - self._level_awaiting[1] > LEVEL_FOLLOW_WINDOW_S:
            self._level_awaiting = None
            return False
        pin = self.level_pins.get(self.engine)
        if pin is None or not rack_levels.same_patch(pin.patch, self._level_awaiting[0]):
            self._level_awaiting = None  # the pin went (a tap, another scene)
            return False
        return True

    def _level_view(self) -> tuple[float | None, float | None, float]:
        """(Norm's level, the pin as it plays, how far above Norm Level reaches),
        worked out once per change of what they depend on, not per frame."""
        key = (self._level_epoch, self.level_pins.stamp(), self._emptied, self._level_awaiting,
               id(self._voice_patch))
        if self._level_memo is not None and self._level_memo[0] == key:
            return self._level_memo[1]
        patch = self._voice_patch
        if patch is None or self.level_patch_id() is None:
            view = (None, None, rack_levels.LEVEL_MAX_DB)
        else:
            gain, ceiling, _g = self._calibration_of(patch)
            trim = self.stores.norm.get_trim_db(patch["name"], **sidecar_kwargs_from_patch(patch))
            base = gain + trim
            pin = self._pinned_level(base, ceiling)
            # Norm's top stop (the ceiling, or where CC 7 runs out), above Norm;
            # with no ceiling, no higher than the pin's limit either.
            top = sampler_calibration.norm_fader_top_db(
                gain_db=gain, ceiling_db=ceiling, headroom_db=self._headroom_db, vol_db=self._trim_db) - trim
            if ceiling is None:
                record = self._pin_record()
                limit = (record.limit_db - self._gain_shift_db() if record is not None and record.limit_db is not None
                         else max(base, 0.0))
                top = min(top, limit - base)
            view = (base, pin, max(0.0, min(rack_levels.LEVEL_MAX_DB, top)))
        # Keyed after the work: fixing a pin's limit moves the pins' stamp.
        key = key[:1] + (self.level_pins.stamp(),) + key[2:]
        self._level_memo = (key, view)
        return view

    def level_base_db(self) -> float | None:
        if self._awaiting_scene_pin():
            return None
        return self._level_view()[0]

    def level_pin(self) -> float | None:
        return self._level_view()[1]

    def level_headroom_db(self) -> float:
        """Norm's top stop, where CC 7 runs out (`norm_fader_top_db`), above
        Norm, and with no ceiling the pin's limit."""
        return self._level_view()[2]

    def set_level_pin(self, patch_id: str | None, db: float | None, *, persist: bool = False) -> None:
        """Pin (or unpin) the preset with `patch_id` at `db` as stored (at the
        reference gain: what a scene holds). Published only while it is the
        preset the slot plays: a pin for the preset a scene is bringing in
        waits until the slot follows it, and Level stays still until then."""
        if patch_id is None:
            return
        self.level_pins.pin(self.engine, db, patch_id, persist=persist)
        playing = self.level_patch_id()
        self._level_awaiting = (
            None if playing is not None and rack_levels.same_patch(playing, patch_id) else (patch_id, time.monotonic()))
        self._publish_voice()

    def pin_level(self, db: float | None, *, persist: bool = True) -> None:
        """A Level move (`db` at the engine's gain, as Level shows it) or a
        double-tap (None) on the preset the slot plays."""
        if self._awaiting_scene_pin():
            return
        self.set_level_pin(self.level_patch_id(), None if db is None else float(db) + self._gain_shift_db(),
                           persist=persist)

    def save_levels(self) -> None:
        self.level_pins.save()

    def _drop_level_pin_unless(self, patch: dict | None) -> None:
        """A preset swap clears the slot's pin; the same preset keeps it."""
        pin = self.level_pins.get(self.engine)
        if pin is not None and (patch is None or not rack_levels.same_patch(pin.patch, _preset_key(patch))):
            self.level_pins.put(self.engine, None)
        # Oct follows the same rule: another preset (or none) puts it back to 0.
        self.octaves.clear_unless(self.engine, None if patch is None else _preset_key(patch))

    # --- the navigator ---------------------------------------------------------

    def all_category(self) -> str | None:
        return None  # the A-Z list, as Surge's (Mitch, 2026-12-03)

    def sectioned(self, category: str) -> bool:
        return True  # every folder, Favourites too, is flat under instrument headers

    def is_favorites_folder(self, category: str) -> bool:
        return category == FAVORITES_LABEL

    def row_subtitle(self, patch: dict) -> str:
        return self.catalog.row_subtitle(patch)

    def flat_patch_list(self) -> tuple[list[dict], dict[str, int]]:
        """Every preset A-Z, each row from its font's folder (so its subtitle
        names the font), not the "All presets" folder's copies."""
        return build_flat_patch_list(self.catalog, exclude=(ALL_LABEL,))

    def start_scan(self) -> None:
        self.catalog.scan_patches_background()

    def _held_fonts(self):
        return () if self.off else (engine_slots.marker_offsets() or ())

    def _neighbour_font(self) -> Path | None:
        """The font the other Sampler slot keeps; re-read only when its choice
        file changed (a list rebuild asks once per row)."""
        other = engine_slots.SLOT_B if self.slot_id == engine_slots.SLOT_A else engine_slots.SLOT_A
        stamp = engine_slots.choice_stamp(slot=other)
        if self._neighbour is None or self._neighbour[0] != stamp:
            sf = engine_slots.effective_soundfont(slot=other)
            self._neighbour = (stamp, None if sf is None else sf.path)
        return self._neighbour[1]

    def row_hold(self, patch: dict) -> str | None:
        """Why this preset's font cannot be loaded into the slot now, "over
        memory" or "too large" (`font_memory`); None when it can. The row stays
        listed, greyed, and ignores taps."""
        if not is_sampler_item(patch) or not patch.get("path"):
            return None
        return self.memory.hold_reason(Path(patch["path"]), self._neighbour_font())

    def current_item(self, sf=None) -> dict | None:
        """The preset the engine is playing, as its row in the font's folder."""
        sf = sf or engine_slots.effective_soundfont(slot=self.slot_id)
        if sf is None or sf.preset is None:
            return None
        return self.catalog.item_for(Path(sf.path), sf.preset.bank, sf.preset.program)

    def follow(self, sf) -> None:
        """The engine's preset changed outside a tap (boot, the choice file):
        take that preset's own setup, and the selection with it, so Norm and
        Tail edit the preset that plays."""
        if sf is None:
            # Emptied outside a tap (a scene, the choice file): as `empty_slot`
            # leaves it, so Level greys and cannot pin the preset that went.
            if not self._emptied and self._voice_patch is not None:
                self.session.clear_loaded()
                self._emptied = True
                self._level_awaiting = None
            return
        item = self.current_item(sf)
        if item is None:
            return
        if item.get("stable_key") == self.fx.preset_key and (
            self.session.loaded_patch_info is not None or not self.session.categories
        ):
            self._emptied = False  # it plays this preset, whose voice is published
            return  # already this preset's. (Emptied, the slot lost its row but
            # kept the key: a refill with the same preset must take it again.)
        self._drop_level_pin_unless(item)
        self.fx.on_preset_loaded(item)
        self.voice_changed(item)
        if self.session.categories:  # before the first sync the session opens on this row itself
            self.session.mark_loaded(item)

    # --- a tap -----------------------------------------------------------------

    def load_watch(self, font: Path, requested_at: float) -> LoadWatch:
        marker = engine_slots.ready_path()  # once: the UI asks every frame
        return LoadWatch(
            f"Loading {engine_slots.soundfont_display_name(font)}",
            lambda: engine_slots.font_ready(font, requested_at, marker),
            engine_slots.LOAD_TIMEOUT_S,
            "The sampler did not finish loading",
        )

    def activate(self, patch: dict) -> Activation:
        """Select a SoundFont preset. The font restarts the unit only when it is
        not the one playing. The preset's own setup (effects, level) is taken
        only once the selection took: a failed save leaves the old preset
        playing at its own level."""
        if not is_sampler_item(patch):
            return Activation(False, "Not a sampler preset")  # the backstop, as Surge's
        preset = Preset(int(patch["bank"]), int(patch["program"]), str(patch["name"]))
        font = Path(patch["path"])
        loads_font = not engine_slots.font_running(font, sampler_off=self.off, slot=self.slot_id)
        if loads_font and self.slot_id == engine_slots.SLOT_B:
            # The engine would leave B silent for a font it cannot serve as B's:
            # say so now, not after a restart and a 90 s wait.
            sf_a = engine_slots.effective_soundfont(slot=engine_slots.SLOT_A)
            reason = sampler_fonts.b_refusal(None if sf_a is None else Path(sf_a.path), font)
            if reason:
                return Activation(False, f"Sampler B cannot use this font: {reason}")
        requested_at = time.time()
        applied, error = engine_slots.select_preset(font, preset, sampler_off=self.off, slot=self.slot_id)
        if error:
            return Activation(False, error)
        self._drop_level_pin_unless(patch)
        self.fx.on_preset_loaded(patch)
        self.voice_changed(patch)
        self.off = False
        self.session.mark_loaded(patch)
        load = self.load_watch(font, requested_at) if applied and loads_font else None
        return Activation(True, load=load, needs_layout=True)

    # --- the top bar and Settings ------------------------------------------------

    def refresh_level(self) -> None:
        """Republish when something the level is worked out from moved: a font
        hash landed, the calibration or gain file changed, normalization flipped.
        Called every stat interval by the UI, not only when a slot stamp moved."""
        if self._voice_patch is not None and self._current_level_inputs() != self._level_inputs:
            self._publish_voice()
        self.level_pins.flush()  # a Level limit fixed since the last save (`rack_levels`)

    def refresh(self, live) -> None:
        self.refresh_level()
        stamp = engine_switch.off_stamp()
        if stamp != self._off_stamp:
            self._off_stamp = stamp
            self.off = engine_switch.is_off(engine_switch.ENGINE_SAMPLER)
        self.provisioned = bool(live.sampler_provisioned)
        self._sf = engine_slots.effective_soundfont(slot=self.slot_id)
        if self.provisioned:
            self.follow(self._sf)

    def slot_stamp(self):
        return (engine_slots.choice_stamp(slot=self.slot_id), engine_switch.off_stamp())

    def effective_font(self):
        """What the slot plays: the font `refresh` found, or read afresh. None
        for Sampler B while it has nothing."""
        return self._sf or engine_slots.effective_soundfont(slot=self.slot_id)

    def slot(self, live, hint: str | None):
        if not self.provisioned:
            return None
        sf = self.effective_font()
        return engine_slots.sampler_slot(live, sf, self.off, self.slot_id)

    def playing(self):
        return None  # only a tap on this tab changes what it plays

    def settings_toggle(self) -> SettingsToggle | None:
        if not self.provisioned:
            return None
        return SettingsToggle("Sampler", lambda: not self.off, self._toggle)

    def _start_font(self) -> Path:
        """The font a restart is waited on: A's, else B's (A was emptied), else
        the default the engine starts with."""
        for slot in (engine_slots.SLOT_A, engine_slots.SLOT_B):
            sf = engine_slots.effective_soundfont(slot=slot)
            if sf is not None:
                return sf.path
        return engine_slots.default_soundfont()

    def unload_slot(self) -> ToggleResult:
        """"Empty" on the confirmation (or release 1's menu row): forget its preset, so
        the router stops sending to it, and unload its font if no other slot
        plays it. The other slot keeps playing."""
        done, error = engine_slots.empty_slot(self.slot_id)
        if not done:
            return ToggleResult(error, failed=True)
        self.session.clear_loaded()
        self._sf = None
        self._drop_level_pin_unless(None)
        self._emptied = True  # nothing plays here: no Level until a preset comes
        return ToggleResult(f"Sampler {'B' if self.slot_id == engine_slots.SLOT_B else 'A'} emptied")

    def memory_line(self) -> str:
        """What the empty confirmation says about memory, from the same
        estimate the list's memory greying uses (`font_memory`): what emptying
        frees, or that the font stays loaded because the other slot plays it.
        Empty when there is no font."""
        mine = self.effective_font()
        if mine is None:
            return ""
        other_slot = engine_slots.SLOT_B if self.slot_id == engine_slots.SLOT_A else engine_slots.SLOT_A
        other = engine_slots.effective_soundfont(slot=other_slot)
        if other is not None and engine_slots._same_font(other.path, mine.path):
            return f"Font stays loaded (used by {'B' if other_slot == engine_slots.SLOT_B else 'A'})"
        # Never wait: the popup opens on the minus tap, on the UI thread, and an
        # sf3 not parsed yet would be parsed there. Not known yet, the line
        # says so without a number (the parse starts now, for the next time).
        size = font_memory.estimate_bytes(mine.path, wait=False)
        if size is None:
            return FREES_UNKNOWN
        return f"Frees ~{max(1, round(size / (1024 * 1024)))} MB"

    def _toggle(self) -> ToggleResult:
        """Settings > Sampler. Off stops the unit and keeps it off through a
        reboot (`engine_slots.stop_sampler`). On restarts it onto the saved font,
        with the loader toast; tapping a preset while off does the same."""
        if self.off:
            requested_at = time.time()
            if not engine_slots.restart_sampler():
                return ToggleResult("Could not start the sampler", failed=True)
            self.off = False
            return ToggleResult(load=self.load_watch(self._start_font(), requested_at))
        if not engine_slots.stop_sampler():
            return ToggleResult("Could not stop the sampler", failed=True)
        self.off = True
        return ToggleResult("Sampler off", cancel_load=True)


class SamplerBProvider(SamplerProvider):
    """Sampler B: the Sampler on B's files. The catalog and the per-preset stores
    are A's (one library, one set of per-preset settings, favourites shared);
    the navigator session, the effects model and the choice are B's own. The
    Sampler's one on/off switch stays A's Settings row."""

    engine = engine_slots.ENGINE_SAMPLER_B
    slot_id = engine_slots.SLOT_B

    def __init__(self, primary: SamplerProvider) -> None:
        self.primary = primary
        super().__init__(primary.catalog, primary.stores, primary.calibration, level_pins=primary.level_pins,
                         octaves=primary.octaves)
        self.normalization_enabled = lambda: primary.normalization_enabled()

    @classmethod
    def build(cls, host) -> "SamplerBProvider":
        return cls(host.providers[engine_switch.ENGINE_SAMPLER])

    @property
    def catalog(self):
        return self.primary.catalog

    @catalog.setter
    def catalog(self, value) -> None:
        self.primary.catalog = value

    def start_scan(self) -> None:
        """A's scan is the one scan of the shared catalog."""

    def settings_toggle(self) -> SettingsToggle | None:
        return None

    def empty_slot(self) -> ToggleResult:
        """Long-press on B's tab (Rack off), "Empty this slot"."""
        return self.unload_slot()
