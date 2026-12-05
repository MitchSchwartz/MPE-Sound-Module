"""The home screen's two views: the Rack (the slots in use, side by side) and
the Patch screen (the browser as it has always been).

`Screen.BROWSER` stays home. `home_view` says which of the two is drawn, so
every modal and the Settings panel, which close back to `Screen.BROWSER`,
return to whichever view opened them with no change.

Everything is behind `MPE_RACK_HOME`, read once at UI start. Unset, the view is
always the Patch screen and nothing here draws or takes a touch.
"""

from __future__ import annotations

import os

from patch_browser.geometry import Rect
from patch_browser.touch_ui_enums import Screen

RACK_HOME_ENV = "MPE_RACK_HOME"
VIEW_RACK = "rack"
VIEW_PATCH = "patch"

#: What the Rack's top bar says where the Patch screen names the loaded patch.
RACK_TITLE = "MPE"

#: The Patch screen's "‹ Rack" button, at the left of the top bar.
RACK_BACK_W = 64
RACK_BACK_GAP = 8


def rack_home_enabled() -> bool:
    """True when the operator has switched the Rack home screen on."""
    return os.environ.get(RACK_HOME_ENV, "0").strip().lower() in ("1", "true", "yes", "on")


class RackHomeMixin:
    """Mixin: which view of the home screen is up, and the way between them."""

    def _init_rack_home(self) -> None:
        self.rack_home_on = rack_home_enabled()
        self.home_view = VIEW_RACK if self.rack_home_on else VIEW_PATCH
        self.rack_back_btn = Rect(0, 0, 0, 0)

    def _patch_view_up(self) -> bool:
        """The Patch screen is on screen with no modal over it. Everything that
        drives the navigator, the carousel, the fader pane or a list row asks
        this, so none of it can act on the Rack, where it is not drawn."""
        return self.screen_state == Screen.BROWSER and self.home_view == VIEW_PATCH

    def _rack_view_up(self) -> bool:
        return self.screen_state == Screen.BROWSER and self.home_view == VIEW_RACK

    def _show_patch_view(self) -> None:
        self.home_view = VIEW_PATCH
        self._layout()

    def _show_rack_view(self) -> None:
        """Back to the Rack. The filter or looper pane closes on the way out, so
        the Patch screen always opens on the navigator."""
        if self._browse_carousel_active() and self._browse_carousel.stop == "filter":
            self._close_browse_filter()
        self._browse_left_pane_mode = "filter"
        self.home_view = VIEW_RACK
        self._layout()

