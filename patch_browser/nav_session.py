"""Where you are in the navigator, kept per engine tab.

Each engine slot (Surge, Sampler) has its own session: the folders it lists,
the folder open, the row selected and loaded, the filter chip, the list mode and
the scroll. Switching tabs swaps the session, so switching back puts you exactly
where you were.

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

from patch_browser.touch_ui_enums import LeftNavMode

ENGINE_SURGE = "surge"
ENGINE_SAMPLER = "sampler"
ENGINES = (ENGINE_SURGE, ENGINE_SAMPLER)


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


def _delegated(name: str) -> property:
    def get(self):
        return getattr(self.session, name)

    def set_(self, value) -> None:
        setattr(self.session, name, value)

    return property(get, set_, doc=f"`{name}` of the active session")


class NavSessionsMixin:
    """Mixin — the host sets `active_engine` before any delegated name is read."""

    def _init_nav_sessions(self) -> None:
        self.active_engine = ENGINE_SURGE
        self.sessions: dict[str, NavSession] = {engine: NavSession() for engine in ENGINES}

    @property
    def session(self) -> NavSession:
        return self.sessions[self.active_engine]

    @property
    def scanner(self):
        """What the navigator lists from: the active tab's catalog."""
        return self.surge_scanner

    @property
    def surge_session(self) -> NavSession:
        """Surge's session, whichever tab is up (see the module docstring)."""
        return self.sessions[ENGINE_SURGE]

    @property
    def surge_scanner(self):
        return self._surge_scanner

    @surge_scanner.setter
    def surge_scanner(self, scanner) -> None:
        self._surge_scanner = scanner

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
