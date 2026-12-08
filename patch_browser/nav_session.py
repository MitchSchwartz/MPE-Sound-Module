"""Where you are in the navigator, kept per engine tab.

Each engine's provider owns its session (`EngineProvider.session`): the folders
it lists, the folder open, the row selected and loaded, the filter chip, the list
mode and the scroll. Switching tabs swaps the session, so switching back puts
you exactly where you were. Every engine opens the same way (`NavSession.open_on`):
in the folder of the row it is playing, with that row selected.

The draw and input code keeps its attribute names (`self.categories`,
`self.detail_patch`, ...): `NavSessionsMixin` makes them delegating properties
onto the active session. Nothing there asks which engine is active.

Code that only SURGE's background loop runs (re-queueing the patch after a
Surge restart, an audio switch, the boot restore) must not follow the active
tab: a restart while the Sampler tab is up must still reload the Surge patch.
That code reads `self.surge_session` explicitly.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from patch_browser.engine_switch import ENGINE_SAMPLER, ENGINE_SURGE  # noqa: F401  (re-exported: the names live there)
from patch_browser.touch_ui_enums import LeftNavMode, Screen


@dataclass
class NavSession:
    categories: list = field(default_factory=list)
    browse_folder_index: int = 0
    browse_inner_segments: tuple = ()
    loaded_folder_index: int = 0
    loaded_inner_segments: tuple = ()
    _browse_nav_entries: list = field(default_factory=list)
    detail_patch: dict | None = None
    loaded_patch_info: dict | None = None
    left_nav_mode: LeftNavMode = LeftNavMode.PATCHES
    instrument_filter: str | None = None
    all_patches_flat: list = field(default_factory=list)
    all_patches_letter_index: dict = field(default_factory=dict)
    _all_patches_saved_scroll: float = 0.0
    #: The list's scroll position, saved when the tab is left.
    scroll_pixels: float = 0.0

    def mark_loaded(self, item: dict) -> None:
        """Record that the engine now plays this row: what the top bar and the
        panel title show, the row selected, and the folder it is in. Every
        engine says it this one way (a tap, a restore, a change from outside)."""
        self.loaded_patch_info = {key: item.get(key) for key in ("name", "category", "path", "stable_key")} | {
            key: item[key] for key in ("bank", "program", "engine") if key in item
        } | {"inner_segments": list(item.get("inner_segments") or ())}
        self.detail_patch = dict(self.loaded_patch_info)
        try:
            self.loaded_folder_index = self.categories.index(item["category"])
        except ValueError:
            pass
        self.loaded_inner_segments = tuple(item.get("inner_segments") or ())

    def clear_loaded(self) -> None:
        """Nothing is loaded here any more (a slot emptied): no loaded row, no
        selection."""
        self.loaded_patch_info = None
        self.detail_patch = None

    def open_on(self, item: dict) -> None:
        """Open on a row: its folder, with the row selected. How an engine's
        session starts (Surge's boot restore, the Sampler's first visit). Needs
        `categories` to hold the row's folder."""
        self.detail_patch = dict(item)
        try:
            self.loaded_folder_index = self.categories.index(item["category"])
        except ValueError:
            self.loaded_folder_index = 0
        self.loaded_inner_segments = tuple(item.get("inner_segments") or ())
        self.browse_folder_index = self.loaded_folder_index
        self.browse_inner_segments = self.loaded_inner_segments
        self.left_nav_mode = LeftNavMode.PATCHES


def _delegated(name: str) -> property:
    def get(self):
        return getattr(self.session, name)

    def set_(self, value) -> None:
        setattr(self.session, name, value)

    return property(get, set_, doc=f"`{name}` of the active session")


class NavSessionsMixin:
    """Mixin — owns the sessions and the providers, one pair per engine tab."""

    def _init_nav_sessions(self) -> None:
        from patch_browser import engine_registry, rack_levels, rack_octave

        #: Each slot's Level pin, live (`rack_levels`): read once here, before
        #: the providers that apply them are built.
        self.level_pins = rack_levels.LevelPins.default()
        #: Each slot's Oct, live (`rack_octave`): the router reads the same file.
        self.slot_octaves = rack_octave.SlotOctaves.default()
        #: Every registered engine, in tab order; Surge's catalog joins when
        #: `surge_scanner` is set (the scanner is built after this).
        self.providers: dict[str, object] = engine_registry.build_providers(self)
        #: Settings switches of engines with no tab (the Looper).
        self.switches: dict[str, object] = engine_registry.build_switches(self)
        self.sessions: dict[str, NavSession] = {engine: p.session for engine, p in self.providers.items()}
        self.active_engine = next(iter(self.providers))

    @property
    def session(self) -> NavSession:
        return self.sessions[self.active_engine]

    @property
    def provider(self):
        return self.providers[self.active_engine]

    @property
    def fx_model(self):
        """The effects model of the active tab: what the Effect fader, the FX
        pop-out and the mod-wheel switch read. While a Rack card's FX label has
        the effect picker open, that card's slot's (the active slot does not
        move for it)."""
        engine = getattr(self, "_fx_picker_engine", None)
        if engine is not None and getattr(self, "screen_state", None) == Screen.FX_EFFECT_MODAL:
            return self.providers[engine].fx
        return self.provider.fx

    @property
    def scanner(self):
        """What the navigator lists from: the active tab's catalog."""
        return self.provider.catalog

    @property
    def surge_session(self) -> NavSession:
        """Surge's session, whichever tab is up (see the module docstring)."""
        return self.sessions[ENGINE_SURGE]

    @property
    def surge_scanner(self):
        return self.providers[ENGINE_SURGE].catalog

    @surge_scanner.setter
    def surge_scanner(self, scanner) -> None:
        self.providers[ENGINE_SURGE].catalog = scanner

    def _sync_session_catalog(self, engine: str) -> None:
        """Take a catalog's folders into its session (after a scan, or when its
        tab opens), and open an empty session on the row already playing."""
        provider, session = self.providers[engine], self.sessions[engine]
        session.categories = provider.catalog.get_categories()
        loaded = session.loaded_patch_info
        if loaded:
            try:
                session.loaded_folder_index = session.categories.index(loaded["category"])
            except ValueError:
                pass
            session.loaded_inner_segments = tuple(loaded.get("inner_segments") or ())
        if session.detail_patch is None:
            item = provider.current_item()
            if item is not None:
                session.open_on(item)
                session.mark_loaded(item)

    categories = _delegated("categories")
    browse_folder_index = _delegated("browse_folder_index")
    browse_inner_segments = _delegated("browse_inner_segments")
    loaded_folder_index = _delegated("loaded_folder_index")
    loaded_inner_segments = _delegated("loaded_inner_segments")
    _browse_nav_entries = _delegated("_browse_nav_entries")
    detail_patch = _delegated("detail_patch")
    loaded_patch_info = _delegated("loaded_patch_info")
    left_nav_mode = _delegated("left_nav_mode")
    instrument_filter = _delegated("instrument_filter")
    all_patches_flat = _delegated("all_patches_flat")
    all_patches_letter_index = _delegated("all_patches_letter_index")
    _all_patches_saved_scroll = _delegated("_all_patches_saved_scroll")
