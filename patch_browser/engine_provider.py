"""What an instrument engine hands the one browser.

The browser reads almost everything through one catalog object (folders, rows,
favourites, instrument metadata: what `PatchScanner` offers) and activates a row
through one call. An `EngineProvider` bundles those for one engine tab, plus the
few engine-specific answers the navigator needs, so the draw and input code
never asks which engine is up:

    catalog          the scanner-shaped object the navigator lists from
    all_category()   the folder the All button opens, or None for the A-Z list
    sectioned(cat)   whether a folder is listed under instrument headers
    row_subtitle(p)  the small line under a row's name ("" for none)
    flat_patch_list  the A-Z list and its letter index ([] when there is none)
    activate(patch)  what tapping a row does
    current_item()   the row already playing when the tab is first opened
    start_scan()     begin scanning in the background
    fx               the effects model the Effect fader and the FX pop-out
                     read (an `FxPolicy`: Surge's own, or the Sampler's)
    mixer_controls() the right panel's faders, in column order
    send_patch_mod() the Patch mod fader: the wheel's value to the engine
    voice_changed()  a stored per-preset setting (Norm, Tail) changed
    volume_changed() the Vol fader's stage trim moved (None = mute)
    status()         a short data string for the engine's state, or None. Data
                     only: nothing draws it (the panel always shows its normal
                     layout; loading feedback is the loader toast's job)

SurgeProvider is an adapter over what the browser already had: the scanner and
the browser's own Surge load. SamplerProvider lists a `SoundfontCatalog` and
selects through the browser's sampler load. A third engine is a new file with
the same shape. Each engine's `NavSession` (nav_session.py) holds where you are.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, Protocol

from patch_browser import engine_slots, engine_switch, sampler_fx
from patch_browser.json_store import atomic_write_json
from patch_browser.patch_sidecar_key import sidecar_kwargs_from_patch
from patch_browser import mixer_controls as mc
from patch_browser.sampler_fx_policy import SamplerFxPolicy
from patch_browser.sampler_items import is_sampler_item
from patch_browser.sampler_stores import SamplerStores
from patch_browser.all_patches_index import build_flat_patch_list
from patch_browser.patch_scanner import favorites_folder_matches
from patch_browser.soundfont_catalog import ALL_LABEL, FAVORITES_LABEL


class EngineProvider(Protocol):
    engine: str
    catalog: Any

    def all_category(self) -> str | None: ...
    def sectioned(self, category: str) -> bool: ...
    def is_favorites_folder(self, category: str) -> bool: ...
    def row_subtitle(self, patch: dict) -> str: ...
    def flat_patch_list(self) -> tuple[list[dict], dict[str, int]]: ...
    def activate(self, patch: dict) -> bool: ...
    def current_item(self) -> dict | None: ...
    def start_scan(self) -> None: ...
    def status(self) -> str | None: ...
    fx: Any
    def mixer_controls(self) -> list: ...
    def send_patch_mod(self, value: float, *, final: bool = True) -> bool: ...
    def voice_changed(self, patch: dict) -> None: ...
    def volume_changed(self, trim_db: float | None) -> None: ...


class SurgeProvider:
    engine = "surge"

    def __init__(self, scanner, activate: Callable[[dict], bool], fx=None, send_patch_mod=None) -> None:
        self.catalog = scanner
        self._activate = activate
        self._fx = fx
        self._send_patch_mod = send_patch_mod

    @property
    def fx(self):
        """The browser's one FxPolicy (the loader shares it)."""
        return self._fx() if callable(self._fx) else self._fx

    def mixer_controls(self) -> list:
        return mc._MIXER_CONTROLS

    def send_patch_mod(self, value: float, *, final: bool = True) -> bool:
        """Over Surge's OSC: the loader builds the message from the policy."""
        return bool(self._send_patch_mod(value, final=final)) if self._send_patch_mod else False

    def voice_changed(self, patch: dict) -> None:
        pass  # Surge's Tail and Norm reach it through the loader

    def volume_changed(self, trim_db: float | None) -> None:
        pass  # Surge's stage gain is set by the loader

    def all_category(self) -> str | None:
        return None  # Surge's All is the A-Z list

    def sectioned(self, category: str) -> bool:
        return favorites_folder_matches(category)  # only the favourites folder

    def is_favorites_folder(self, category: str) -> bool:
        return favorites_folder_matches(category)

    def row_subtitle(self, patch: dict) -> str:
        return ""

    def flat_patch_list(self) -> tuple[list[dict], dict[str, int]]:
        return build_flat_patch_list(self.catalog)

    def activate(self, patch: dict) -> bool:
        return self._activate(patch)

    def current_item(self) -> dict | None:
        return None  # the boot restore seeds Surge's session

    def start_scan(self) -> None:
        self.catalog.scan_patches_background()

    def status(self) -> str | None:
        return None


class SamplerProvider:
    engine = "sampler"

    def __init__(self, catalog, activate: Callable[[dict], bool], stores: SamplerStores | None = None) -> None:
        self.catalog = catalog
        self._activate = activate
        self.stores = stores or SamplerStores.default()
        self.fx = SamplerFxPolicy(self.stores)
        #: The Vol fader's stage trim in dB: 0 while the DAC is the level stage
        #: (the router then sends Norm alone), None at mute.
        self._trim_db: float | None = 0.0
        self._voice_patch: dict | None = None
        self._voice_sent: tuple | None = None

    def mixer_controls(self) -> list:
        return mc.SAMPLER_CONTROLS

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

    def all_category(self) -> str | None:
        return ALL_LABEL

    def sectioned(self, category: str) -> bool:
        return True  # every folder is flat, under instrument headers

    def is_favorites_folder(self, category: str) -> bool:
        return category == FAVORITES_LABEL

    def row_subtitle(self, patch: dict) -> str:
        return self.catalog.row_subtitle(patch)

    def flat_patch_list(self) -> tuple[list[dict], dict[str, int]]:
        return [], {}  # its All is the "All presets" folder, not an A-Z list

    def activate(self, patch: dict) -> bool:
        if is_sampler_item(patch):
            self.fx.on_preset_loaded(patch)  # its setup is published before the engine switches
            self.voice_changed(patch)
        return self._activate(patch)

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

    def start_scan(self) -> None:
        self.catalog.scan_patches_background()

    def status(self) -> str | None:
        return "Sampler is off" if engine_switch.is_off(engine_switch.ENGINE_SAMPLER) else None
