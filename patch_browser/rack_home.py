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
from dataclasses import dataclass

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


# --- Rack geometry (800x480; pure, so the layout is tested without a browser) ---

RACK_GAP = 8
PLUS_W = 104
CARD_PAD = 8
EXPAND_W = 44
EXPAND_H = 40
CHIP_H = 40
PATCH_BTN_H = 46
SCENES_W = 150  # release 3's Scenes button; the Rack bar keeps the place, empty
MIN_TARGET = 40


@dataclass(frozen=True)
class RackCard:
    """One slot's card and the targets in it. `fader_rect` is the area under
    the chip, left empty here. `expand_rect` is reserved at the card's top
    right (the name block stops short of it) and takes no tap yet."""

    engine: str
    rect: Rect
    name_rect: Rect
    chip_rect: Rect
    expand_rect: Rect
    fader_rect: Rect
    patch_rect: Rect


def rack_columns(content: Rect, cards: int, plus: bool) -> tuple[list[Rect], Rect | None]:
    """`cards` cards sharing the width, then the "+" column when a slot can be
    added. The master volume is not a column: it opens from the top bar."""
    plus_rect = Rect(content.right - PLUS_W, content.y, PLUS_W, content.h) if plus else None
    right = (plus_rect.x - RACK_GAP) if plus_rect is not None else content.right
    count = max(1, cards)
    each = (right - content.x - RACK_GAP * (count - 1)) // count
    rects = [Rect(content.x + i * (each + RACK_GAP), content.y, each, content.h) for i in range(cards)]
    if rects:  # the pixels the division left over go to the last card
        rects[-1] = Rect(rects[-1].x, rects[-1].y, right - rects[-1].x, content.h)
    return rects, plus_rect


def card_parts(engine: str, card: Rect, header_h: int) -> RackCard:
    """The targets inside one card, from its top: the name block, the chip
    (CHIP_H tall), the faders' area, then "Patch ›" across the bottom."""
    chip = Rect(card.x + CARD_PAD, card.y + header_h, card.w - CARD_PAD * 2, CHIP_H)
    patch = Rect(card.x + CARD_PAD, card.bottom - CARD_PAD - PATCH_BTN_H, card.w - CARD_PAD * 2, PATCH_BTN_H)
    expand = Rect(card.right - CARD_PAD - EXPAND_W, card.y + 6, EXPAND_W, EXPAND_H)
    name = Rect(card.x, card.y, expand.x - card.x, header_h)
    faders = Rect(chip.x, chip.bottom + CARD_PAD, chip.w, max(0, patch.y - CARD_PAD - (chip.bottom + CARD_PAD)))
    return RackCard(engine, card, name, chip, expand, faders, patch)
