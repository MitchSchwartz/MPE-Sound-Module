"""What an instrument engine hands the one browser.

The browser reads almost everything through one catalog object (folders, rows,
favourites, instrument metadata: what `PatchScanner` offers) and activates a row
through one call. An `EngineProvider` bundles those for one engine tab, plus the
few engine-specific answers the browser needs, so the draw and input code never
asks which engine is up. Adding an engine is a new provider class with this
shape and one line in `engine_registry.py`; nothing else is edited.

    engine           the engine's name (`engine_switch.ENGINE_*`)
    session          where you are in the navigator on this tab (`NavSession`)
    catalog          the scanner-shaped object the navigator lists from
    all_category()   the folder the All button opens, or None for the A-Z list
    sectioned(cat)   whether a folder is listed under instrument headers
    row_subtitle(p)  the small line under a row's name ("" for none)
    flat_patch_list  the A-Z list and its letter index ([] when there is none)
    activate(patch)  what tapping a row does: an `Activation` (ok, a message to
                     toast, and a `LoadWatch` when the engine must load first)
    current_item()   the row already playing when the tab is first opened
    start_scan()     begin scanning in the background
    fx               the effects model the Effect fader and the FX pop-out read
    mixer_controls() the right panel's faders, in column order
    send_patch_mod() the Patch mod fader: the wheel's value to the engine
    voice_changed()  a stored per-preset setting (Norm, Tail) changed
    volume_changed() the Vol fader's stage trim moved (None = mute)
    refresh(live)    re-read this engine's own persisted state (called when a
                     stamp in `slot_stamp()` or the routing store moved)
    slot_stamp()     a hashable that changes when `slot()` may say something new
    slot(live, hint) the engine's now-playing slot in the top bar, or None when
                     this unit has no such engine
    playing()        (name, category, path) of what it plays when a change of it
                     should bring its tab up (Surge's boot restore and queued
                     reloads); None when only a tap on its own tab changes it
    has_normalize_toggle  whether the Norm on/off button applies (Surge's
                     calibrated normalization)
    settings_toggle() the Settings row that switches the engine on and off, or
                     None when there is none

A provider whose panel has a Level fader (`mixer_controls.LevelControl`)
also answers for its slot's Level pin (`rack_levels`):

    level_patch_id()     the id a pin on the slot's patch carries; None with no patch
    level_base_db()      Norm's level for that patch in dB (what Level follows)
    level_pin()          the pin in dB, None while Level follows Norm
    level_headroom_db()  how far above Norm Level reaches (its top stop)
    pin_level(db)        pin the slot at `db` total (None: follow Norm again)
    set_level_pin(id, db) a scene load: the pin for the patch with that id, as
                         the scene stored it
    save_levels()        write the live pins (the end of a drag)

Optional, asked with getattr: `row_hold(patch)` (a reason a row cannot be
loaded now, shown greyed in its place; None to load it) and `empty_slot()` (a
slot that can be emptied from a long-press on its tab).

SurgeProvider is an adapter over what the browser already had: the scanner and
the browser's own Surge load. The Sampler's is `sampler_provider.SamplerProvider`.
Providers never call back into the browser: what a tap or a toggle needs the UI
to do (toast, show the loader) comes back in the result.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Protocol

from patch_browser import engine_slots, engine_switch, rack_levels
from patch_browser import mixer_controls as mc
from patch_browser.all_patches_index import build_flat_patch_list
from patch_browser.nav_session import NavSession
from patch_browser.patch_scanner import favorites_folder_matches


@dataclass(frozen=True)
class LoadWatch:
    """An engine that needs time to load what was asked: the UI shows the
    loader toast with `label` until `ready()` says so, or `timeout_s` passes."""

    label: str
    ready: Callable[[], bool]
    timeout_s: float
    timeout_message: str = "Did not finish loading"


@dataclass(frozen=True)
class Activation:
    """What a tap on a row did. `message` is for a toast (an error, normally)."""

    ok: bool
    message: str | None = None
    load: LoadWatch | None = None
    #: The top bar and the panel need laying out again (the provider changed its
    #: session; Surge's browser load lays out for itself).
    needs_layout: bool = False

    def __bool__(self) -> bool:
        return self.ok


@dataclass(frozen=True)
class ToggleResult:
    """What switching an engine did, for the UI to show. `load` starts the
    loader toast; `cancel_load` ends one that was running."""

    message: str | None = None
    failed: bool = False
    load: LoadWatch | None = None
    cancel_load: bool = False


@dataclass(frozen=True)
class SettingsToggle:
    """One Settings row: a label, whether it is on, and what a tap does."""

    label: str
    on: Callable[[], bool]
    toggle: Callable[[], ToggleResult]


class LooperSwitch:
    """The Looper's Settings row. The looper has no tab, only the switch, so it
    is declared like a provider's (`settings_toggle`) and listed beside the
    providers in `engine_registry.SWITCHES`."""

    engine = engine_switch.ENGINE_LOOPER

    def __init__(self) -> None:
        #: From the file the unit's gate reads (correct from the first frame).
        self.off = engine_switch.is_off(self.engine)
        self._off_stamp = engine_switch.off_stamp()

    @classmethod
    def build(cls, host: Any) -> "LooperSwitch":
        return cls()

    def refresh(self, live) -> None:
        stamp = engine_switch.off_stamp()
        if stamp != self._off_stamp:
            self._off_stamp = stamp
            self.off = engine_switch.is_off(self.engine)

    def settings_toggle(self) -> SettingsToggle:
        return SettingsToggle("Looper", lambda: not self.off, self._toggle)

    def _toggle(self) -> ToggleResult:
        """Persisted and applied by `engine_slots.set_looper`."""
        turning_on = self.off
        if not engine_slots.set_looper(turning_on):
            return ToggleResult("Could not switch the looper", failed=True)
        self.off = not turning_on
        return ToggleResult("Looper on" if turning_on else "Looper off")


class EngineProvider(Protocol):
    engine: str
    session: NavSession
    catalog: Any
    fx: Any
    #: Whether the Norm on/off button (Surge's calibrated normalization) applies.
    has_normalize_toggle: bool

    @classmethod
    def build(cls, host: Any) -> "EngineProvider": ...

    def all_category(self) -> str | None: ...
    def sectioned(self, category: str) -> bool: ...
    def is_favorites_folder(self, category: str) -> bool: ...
    def row_subtitle(self, patch: dict) -> str: ...
    def flat_patch_list(self) -> tuple[list[dict], dict[str, int]]: ...
    def activate(self, patch: dict) -> Activation: ...
    def current_item(self) -> dict | None: ...
    def start_scan(self) -> None: ...
    def mixer_controls(self) -> list: ...
    def send_patch_mod(self, value: float, *, final: bool = True) -> bool: ...
    def voice_changed(self, patch: dict) -> None: ...
    def volume_changed(self, trim_db: float | None, *, headroom_db: float = 0.0) -> None: ...
    def refresh(self, live) -> None: ...
    def slot_stamp(self) -> Any: ...
    def slot(self, live, hint: str | None) -> "engine_slots.Slot | None": ...
    def playing(self) -> tuple | None: ...
    def settings_toggle(self) -> SettingsToggle | None: ...


class SurgeProvider:
    engine = engine_switch.ENGINE_SURGE
    has_normalize_toggle = True

    def __init__(self, scanner, activate: Callable[[dict], bool], fx=None, send_patch_mod=None,
                 loader=None, level_pins=None) -> None:
        self.catalog = scanner
        self.session = NavSession()
        self._activate = activate
        self._fx = fx
        self._send_patch_mod = send_patch_mod
        #: The browser's loader and live Level pins, asked lazily: the
        #: providers are built before the loader is.
        self._loader = loader
        self._level_pins = level_pins

    @classmethod
    def build(cls, host) -> "SurgeProvider":
        """The browser's own Surge pieces; the scanner joins when the browser
        has built it (`NavSessionsMixin.surge_scanner`)."""
        return cls(
            None,
            lambda patch: host._load_surge_patch(patch),
            fx=lambda: host.fx_policy,
            send_patch_mod=lambda value, final=True: host.loader.send_patch_mod(value, final=final),
            loader=lambda: getattr(host, "loader", None),
            level_pins=lambda: getattr(host, "level_pins", None),
        )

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

    def volume_changed(self, trim_db: float | None, *, headroom_db: float = 0.0) -> None:
        pass  # Surge's stage gain is set by the loader, which owns its headroom

    # --- the Level fader (`rack_levels`) -----------------------------------------
    # The pin is applied by the loader, in Norm's place in the stage, behind
    # the same guards as any boost (`PatchLoader._level_pair`).

    def _get_loader(self):
        return self._loader() if callable(self._loader) else self._loader

    def _pins(self):
        return self._level_pins() if callable(self._level_pins) else self._level_pins

    def level_patch_id(self) -> str | None:
        return rack_levels.surge_patch_id(self._loaded().get("path"))

    def level_base_db(self) -> float | None:
        if self.level_patch_id() is None:
            return None
        value = getattr(self._get_loader(), "norm_total_db", 0.0)
        return float(value) if isinstance(value, (int, float)) else 0.0

    def _level_limit(self) -> float | None:
        limit = getattr(self._get_loader(), "level_limit_db", None)
        value = limit() if callable(limit) else None
        return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None

    def level_pin(self) -> float | None:
        """The pin as it plays: held to the loader's limit, so the number shown
        is the level heard."""
        pins, patch_id = self._pins(), self.level_patch_id()
        pin = pins.get(self.engine) if pins is not None and patch_id is not None else None
        if pin is None or not rack_levels.same_patch(pin.patch, patch_id):
            return None
        limit = self._level_limit()
        return pin.db if limit is None else min(pin.db, limit)

    def level_headroom_db(self) -> float:
        """Up to the loader's limit (the peak ceiling), never past Norm's travel."""
        base, value = self.level_base_db(), self._level_limit()
        if base is None or value is None:
            return rack_levels.LEVEL_MAX_DB
        return max(0.0, min(rack_levels.LEVEL_MAX_DB, value - base))

    def set_level_pin(self, patch_id: str | None, db: float | None, *, persist: bool = False) -> None:
        pins = self._pins()
        if pins is None or patch_id is None:
            return
        pins.pin(self.engine, db, patch_id, persist=persist)
        refresh = getattr(self._get_loader(), "refresh_stage", None)
        if callable(refresh):
            refresh()

    def pin_level(self, db: float | None, *, persist: bool = True) -> None:
        self.set_level_pin(self.level_patch_id(), db, persist=persist)

    def save_levels(self) -> None:
        pins = self._pins()
        if pins is not None:
            pins.save()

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

    def activate(self, patch: dict) -> Activation:
        return Activation(bool(self._activate(patch)))  # the browser's load toasts its own failures

    def current_item(self) -> dict | None:
        return None  # the boot restore seeds Surge's session

    def start_scan(self) -> None:
        self.catalog.scan_patches_background()

    # --- the top bar ---------------------------------------------------------

    def refresh(self, live) -> None:
        pass  # Surge's slot reads its session, which the browser keeps

    def _loaded(self) -> dict:
        return self.session.loaded_patch_info or {}

    def slot_stamp(self):
        loaded = self._loaded()
        # Path and key too: two patches of one name and category in different
        # folders are different patches (the scene dot compares them by file).
        return (loaded.get("name"), loaded.get("category"), loaded.get("path"), loaded.get("stable_key"))

    def slot(self, live, hint: str | None):
        return engine_slots.surge_slot(self.session.loaded_patch_info or None, hint, live)

    def playing(self):
        loaded = self._loaded()
        return (loaded.get("name"), loaded.get("category"), loaded.get("path"))

    def settings_toggle(self) -> SettingsToggle | None:
        return None  # Surge has no owner Off switch
