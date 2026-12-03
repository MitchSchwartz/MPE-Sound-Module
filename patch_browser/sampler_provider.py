"""The Sampler as an engine provider: its catalog, its session, its stores and
controls, its Settings switch, and what a tap on a preset does.

Everything the Sampler needs to select a preset is here, not in the browser:
`activate` saves the choice (restarting the unit only for a font that is not
the one playing), takes the preset's own setup, and answers with an
`Activation` the browser shows: a message for a toast, a `LoadWatch` while the
font loads. Nothing here calls back into the browser.
"""

from __future__ import annotations

import time
from pathlib import Path

from patch_browser import engine_slots, engine_switch, sampler_controls, sampler_fx
from patch_browser.engine_provider import Activation, LoadWatch, SettingsToggle, ToggleResult
from patch_browser.json_store import atomic_write_json
from patch_browser.nav_session import NavSession
from patch_browser.patch_sidecar_key import sidecar_kwargs_from_patch
from patch_browser.sampler_fx_policy import SamplerFxPolicy
from patch_browser.sampler_items import is_sampler_item
from patch_browser.sampler_stores import SamplerStores
from patch_browser.soundfont_catalog import ALL_LABEL, FAVORITES_LABEL, SoundfontCatalog
from patch_browser.soundfont_presets import Preset


class SamplerProvider:
    engine = engine_switch.ENGINE_SAMPLER
    has_normalize_toggle = False  # its Norm is a per-preset trim fader, with no calibration to switch off

    def __init__(self, catalog, stores: SamplerStores | None = None) -> None:
        self.catalog = catalog
        self.session = NavSession()
        self.stores = stores or SamplerStores.default()
        self.fx = SamplerFxPolicy(self.stores)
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
        self._voice_patch: dict | None = None
        self._voice_sent: tuple | None = None

    @classmethod
    def build(cls, host) -> "SamplerProvider":
        return cls(SoundfontCatalog())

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
        self._publish_voice()

    def volume_changed(self, trim_db: float | None) -> None:
        self._trim_db = trim_db
        self._publish_voice()

    def _publish_voice(self) -> None:
        """Written only when what the engine would be sent changed: a Norm drag
        is at most ~130 distinct writes, and a repeat is none."""
        patch = self._voice_patch
        if patch is None:
            return
        kw = sidecar_kwargs_from_patch(patch)
        cc7 = sampler_fx.volume_cc(self._trim_db, self.stores.norm.get_trim_db(patch["name"], **kw))
        tail = sampler_fx.tail_timecents(self.stores.hold.get_effective_hold_mult(patch["name"], **kw))
        state = (cc7, tail)
        if state == self._voice_sent:
            return
        try:
            atomic_write_json(sampler_fx.voice_path(), {"cc7": cc7, "tail_tc": tail})
        except OSError as exc:
            print(f"Warning: could not publish the sampler's level ({exc})")
            return
        self._voice_sent = state

    # --- the navigator ---------------------------------------------------------

    def all_category(self) -> str | None:
        return ALL_LABEL

    def sectioned(self, category: str) -> bool:
        return True  # every folder, Favourites too, is flat under instrument headers

    def is_favorites_folder(self, category: str) -> bool:
        return category == FAVORITES_LABEL

    def row_subtitle(self, patch: dict) -> str:
        return self.catalog.row_subtitle(patch)

    def flat_patch_list(self) -> tuple[list[dict], dict[str, int]]:
        return [], {}  # its All is the "All presets" folder, not an A-Z list

    def start_scan(self) -> None:
        self.catalog.scan_patches_background()

    def current_item(self, sf=None) -> dict | None:
        """The preset the engine is playing, as its row in the font's folder."""
        sf = sf or engine_slots.effective_soundfont()
        if sf.preset is None:
            return None
        return self.catalog.item_for(Path(sf.path), sf.preset.bank, sf.preset.program)

    def follow(self, sf) -> None:
        """The engine's preset changed outside a tap (boot, the choice file):
        take that preset's own setup."""
        item = self.current_item(sf)
        if item is not None and item.get("stable_key") != self.fx.preset_key:
            self.fx.on_preset_loaded(item)
            self.voice_changed(item)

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
        loads_font = not engine_slots.font_running(font, sampler_off=self.off)
        requested_at = time.time()
        applied, error = engine_slots.select_preset(font, preset, sampler_off=self.off)
        if error:
            return Activation(False, error)
        self.fx.on_preset_loaded(patch)
        self.voice_changed(patch)
        self.off = False
        session = self.session
        session.loaded_patch_info = {
            key: patch.get(key)
            for key in ("name", "category", "path", "stable_key", "bank", "program", "engine")
        } | {"inner_segments": list(patch.get("inner_segments") or ())}
        session.detail_patch = dict(session.loaded_patch_info)
        try:
            session.loaded_folder_index = session.categories.index(patch["category"])
        except ValueError:
            pass
        session.loaded_inner_segments = ()
        load = self.load_watch(font, requested_at) if applied and loads_font else None
        return Activation(True, load=load, needs_layout=True)

    # --- the top bar and Settings ------------------------------------------------

    def refresh(self, live) -> None:
        stamp = engine_switch.off_stamp()
        if stamp != self._off_stamp:
            self._off_stamp = stamp
            self.off = engine_switch.is_off(engine_switch.ENGINE_SAMPLER)
        self.provisioned = bool(live.sampler_provisioned)
        self._sf = engine_slots.effective_soundfont()
        if self.provisioned:
            self.follow(self._sf)

    def slot_stamp(self):
        return (engine_slots.choice_stamp(), engine_switch.off_stamp())

    def slot(self, live, hint: str | None):
        if not self.provisioned:
            return None
        return engine_slots.sampler_slot(live, self._sf or engine_slots.effective_soundfont(), self.off)

    def playing(self):
        return None  # only a tap on this tab changes what it plays

    def settings_toggle(self) -> SettingsToggle | None:
        if not self.provisioned:
            return None
        return SettingsToggle("Sampler", lambda: not self.off, self._toggle)

    def _toggle(self) -> ToggleResult:
        """Settings > Sampler. Off stops the unit and keeps it off through a
        reboot (`engine_slots.stop_sampler`). On restarts it onto the saved font,
        with the loader toast; tapping a preset while off does the same."""
        if self.off:
            requested_at = time.time()
            if not engine_slots.restart_sampler():
                return ToggleResult("Could not start the sampler", failed=True)
            self.off = False
            return ToggleResult(load=self.load_watch(engine_slots.effective_soundfont().path, requested_at))
        if not engine_slots.stop_sampler():
            return ToggleResult("Could not stop the sampler", failed=True)
        self.off = True
        return ToggleResult("Sampler off", cancel_load=True)
