"""The home screen's two views: the Rack (the slots in use, side by side) and
the Patch screen (the browser as it has always been).

`Screen.BROWSER` stays home. `home_view` says which of the two is drawn, so
every modal and the Settings panel, which close back to `Screen.BROWSER`,
return to whichever view opened them with no change.

Everything is behind `MPE_RACK_HOME`, read once at UI start. On unless it is
`0` (or false, no, off); then the view is always the Patch screen and nothing
here draws or takes a touch: release 1's UI.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field

from patch_browser import engine_switch
from patch_browser.geometry import Rect
from patch_browser.touch_ui_enums import Screen
from patch_browser.ui_theme import INSTRUMENT

RACK_HOME_ENV = "MPE_RACK_HOME"
VIEW_RACK = "rack"
VIEW_PATCH = "patch"

#: The Patch screen's "‹ Rack" button, at the left of the top bar.
RACK_BACK_LABEL = "\u2039 Rack"
RACK_BACK_PAD_X = 8
RACK_BACK_GAP = 8


def rack_home_enabled() -> bool:
    """True unless the operator has set `MPE_RACK_HOME=0`."""
    return os.environ.get(RACK_HOME_ENV, "1").strip().lower() not in ("0", "false", "no", "off")


class RackHomeMixin:
    """Mixin: which view of the home screen is up, and the way between them."""

    def _init_rack_home(self) -> None:
        self.rack_home_on = rack_home_enabled()
        self.home_view = VIEW_RACK if self.rack_home_on else VIEW_PATCH
        self.rack_back_btn = Rect(0, 0, 0, 0)
        self.patch_controller_rect = Rect(0, 0, 0, 0)
        #: The looper songs pane was opened from the Rack's Looper tab, so
        #: closing it from the tab goes back to the Rack.
        self._looper_from_rack = False

    def _patch_view_up(self) -> bool:
        """The Patch screen is on screen with no modal over it. Everything that
        drives the navigator, the carousel, the fader pane or a list row asks
        this, so none of it can act on the Rack, where it is not drawn."""
        return self.screen_state == Screen.BROWSER and self.home_view == VIEW_PATCH

    def _looper_tab_on(self) -> bool:
        """The top bar's looper slot is laid out and drawn: with the Rack on, only
        while the Looper is on (`LooperSwitch.off`); the tab, the tempo readout in
        it and its tap target all go with it. Rack off: release 1's HUD, shown
        or hidden by Settings > Show tempo bar."""
        if not self.rack_home_on:
            return bool(getattr(self, "show_looper_hud", True))
        switch = self.switches.get(engine_switch.ENGINE_LOOPER)
        return switch is None or not switch.off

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
        self._looper_from_rack = False
        self.home_view = VIEW_RACK
        self._leave_unused_slot()
        self._layout()


# --- Card fill (pure, so the colour choice is tested without pygame) ---

#: A card is the page background lifted by this much per channel: a plain
#: fill that, with the gaps between cards, is all that separates them. No
#: borders (the player dislikes them). Raised from 8 to 16 on 2026-12-05: the
#: cards were too faint on the device.
CARD_LIFT = 16


def _lift(rgb: tuple[int, int, int], by: int) -> tuple[int, int, int]:
    r, g, b = rgb
    return (min(255, r + by), min(255, g + by), min(255, b + by))


def card_fill(bg: tuple[int, int, int]) -> tuple[int, int, int]:
    """The Rack card's fill for this theme's page background: a clear step from
    the page, and still dark enough that the text (and the buttons, one more
    step up) stand clear of it in every theme. On the soft look's page it is
    that palette's card: its shadows, not a lift, separate it."""
    if bg == INSTRUMENT.bg:
        return INSTRUMENT.card
    return _lift(bg, CARD_LIFT)


#: The open card's fill: one clear step above a collapsed card's, so the open
#: card is the focus. The strips beside it are dimmed the other way.
EXPANDED_LIFT = 32
STRIP_LIFT = 8


def expanded_fill(bg: tuple[int, int, int]) -> tuple[int, int, int]:
    """The open (expanded) card's fill, further from the page than `card_fill`."""
    if bg == INSTRUMENT.bg:
        return INSTRUMENT.card_open
    return _lift(bg, EXPANDED_LIFT)


def strip_fill(bg: tuple[int, int, int]) -> tuple[int, int, int]:
    """A collapsed strip's fill beside an open card: nearer the page than a
    Rack card's, so it recedes."""
    if bg == INSTRUMENT.bg:
        return INSTRUMENT.card_dim
    return _lift(bg, STRIP_LIFT)


# --- Rack geometry (800x480; pure, so the layout is tested without a browser) ---

RACK_GAP = 8
PLUS_W = 104
CARD_PAD = 8
EXPAND_W = 44
EXPAND_H = 40
MENU_W = 40
MENU_GAP = 4
BOTTOM_BTN_H = 46  # the bottom row: controller button and "Patch ›"
#: How much of the bottom row the controller control takes (its plug, names and caret run longer
#: than "Patch ›"); the rest is Patch.
CONTROLLER_SHARE = 0.64
BOTTOM_GAP = 8
MIN_TARGET = 40
#: A card's header is two rows. The top row (the icons' 40 px plus a 4 px
#: margin) holds the small slot label and font or category at the left and the
#: icons at the right. The name row under it is as tall as a target and runs
#: the card's full inner width, so the name is never cut by the icons.
HEADER_TOP_H = 4 + EXPAND_H
NAME_ROW_H = MIN_TARGET
CARD_HEADER_H = HEADER_TOP_H + NAME_ROW_H


@dataclass(frozen=True)
class RackCard:
    """One slot's card and the targets in it. `fader_rect` is the area from the
    name block down to the bottom row, left empty here. `expand_rect` is the
    card's top right (the name block stops short of it). The bottom row holds
    two buttons side by side: `controller_rect` (the controller names, opens the
    routing sheet) at the left and `patch_rect` ("Patch ›") at the right."""

    engine: str
    rect: Rect
    name_rect: Rect
    controller_rect: Rect
    expand_rect: Rect
    fader_rect: Rect
    patch_rect: Rect
    #: The minus button (empty the slot), left of ⤢, on Sampler cards only. Surge
    #: cannot be removed, so its card has none: a zero-size rect.
    menu_rect: Rect = field(default_factory=lambda: Rect(0, 0, 0, 0))
    #: The top row's text area: "SAMPLER A · font", left of the icons.
    label_rect: Rect = field(default_factory=lambda: Rect(0, 0, 0, 0))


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


def card_parts(engine: str, card: Rect, header_h: int, menu: bool = False) -> RackCard:
    """The targets inside one card, from its top: the header's top row (the small
    text area and the icons), the name row (full width), the faders' area, then
    the bottom row (BOTTOM_BTN_H tall): the controller button and "Patch ›".
    `menu` adds the minus button left of ⤢; the small text then stops short of
    it."""
    row_w = card.w - CARD_PAD * 2
    controller_w = int(row_w * CONTROLLER_SHARE)
    row_y = card.bottom - CARD_PAD - BOTTOM_BTN_H
    controller = Rect(card.x + CARD_PAD, row_y, controller_w, BOTTOM_BTN_H)
    patch = Rect(controller.right + BOTTOM_GAP, row_y, row_w - controller_w - BOTTOM_GAP, BOTTOM_BTN_H)
    expand = Rect(card.right - CARD_PAD - EXPAND_W, card.y + 4, EXPAND_W, EXPAND_H)
    menu_rect = Rect(expand.x - MENU_GAP - MENU_W, card.y + 4, MENU_W, EXPAND_H) if menu else Rect(0, 0, 0, 0)
    stop = menu_rect.x if menu else expand.x
    label = Rect(card.x + CARD_PAD, card.y + 4, stop - MENU_GAP - (card.x + CARD_PAD), EXPAND_H)
    name = Rect(card.x + CARD_PAD, card.y + HEADER_TOP_H, row_w, header_h - HEADER_TOP_H)
    faders = Rect(card.x + CARD_PAD, card.y + header_h, row_w, max(0, row_y - CARD_PAD - (card.y + header_h)))
    return RackCard(engine, card, name, controller, expand, faders, patch, menu_rect, label)


# --- The expanded slot (pure) ---

#: The other slots shrink to strips this wide while one slot is expanded.
STRIP_W = 138
#: The expanded card's header: label and name at the left; "Patch ›", the
#: dots (Sampler slots) and the collapse target at the right.
EXPANDED_HEADER_H = CARD_HEADER_H
PATCH_BTN_W = 96


@dataclass(frozen=True)
class RackStrip:
    """A slot that is not the expanded one: its name, and its Norm fader below.
    A tap anywhere on the strip but the fader expands that slot."""

    engine: str
    rect: Rect
    name_rect: Rect
    fader_rect: Rect


@dataclass(frozen=True)
class RackExpanded:
    """The expanded slot: a header with its targets, and the fader panel
    (today's Patch screen pane) in `panel_rect` under it."""

    engine: str
    rect: Rect
    name_rect: Rect
    patch_rect: Rect
    collapse_rect: Rect
    panel_rect: Rect
    menu_rect: Rect = field(default_factory=lambda: Rect(0, 0, 0, 0))
    label_rect: Rect = field(default_factory=lambda: Rect(0, 0, 0, 0))


def expanded_columns(content: Rect, engines: list[str], expanded: str) -> dict[str, Rect]:
    """Each slot's rect while `expanded` is open: strips STRIP_W wide, the
    expanded one taking the rest. The "+" column is not laid out."""
    count = len(engines)
    wide = content.w - (count - 1) * (STRIP_W + RACK_GAP)
    out: dict[str, Rect] = {}
    x = content.x
    for engine in engines:
        w = wide if engine == expanded else STRIP_W
        out[engine] = Rect(x, content.y, w, content.h)
        x += w + RACK_GAP
    return out


def strip_parts(engine: str, rect: Rect, header_h: int) -> RackStrip:
    name = Rect(rect.x, rect.y, rect.w, header_h)
    faders = Rect(rect.x + CARD_PAD, rect.y + header_h + CARD_PAD, rect.w - CARD_PAD * 2,
                  max(0, rect.h - header_h - CARD_PAD * 2))
    return RackStrip(engine, rect, name, faders)


def expanded_parts(engine: str, rect: Rect, menu: bool = False, collapse_icon: bool = True) -> RackExpanded:
    """The header's targets right to left: collapse, the dots (`menu`), "Patch ›";
    the name block takes what is left. `collapse_icon` False is the lone slot,
    which is always open: it has no collapse target."""
    top = rect.y + 4
    if collapse_icon:
        collapse = Rect(rect.right - CARD_PAD - EXPAND_W, top, EXPAND_W, EXPAND_H)
        x = collapse.x - MENU_GAP
    else:
        collapse = Rect(0, 0, 0, 0)
        x = rect.right - CARD_PAD
    menu_rect = Rect(0, 0, 0, 0)
    if menu:
        menu_rect = Rect(x - MENU_W, top, MENU_W, EXPAND_H)
        x = menu_rect.x - MENU_GAP
    patch = Rect(x - PATCH_BTN_W, top, PATCH_BTN_W, EXPAND_H)
    label = Rect(rect.x + CARD_PAD, top, patch.x - MENU_GAP - (rect.x + CARD_PAD), EXPAND_H)
    name = Rect(rect.x + CARD_PAD, rect.y + HEADER_TOP_H, rect.w - 2 * CARD_PAD, NAME_ROW_H)
    panel = Rect(rect.x, rect.y + EXPANDED_HEADER_H, rect.w, rect.h - EXPANDED_HEADER_H)
    return RackExpanded(engine, rect, name, patch, collapse, panel, menu_rect, label)


# --- Scenes (release 3; pure) ---

#: The Rack bar's Scenes button, at the bar's left edge, as tall as the tabs.
SCENES_W = 200
#: Its text when no scene is loaded (a caret is drawn after it).
SCENES_LABEL = "Scenes"
#: The Scenes screen, over the Rack (800x480): a header, then tiles three across.
SCENES_MARGIN = 16
SCENES_HEADER_Y = 16
SCENES_HEADER_H = 44
SCENES_DONE_W = 68
SCENES_CONTENT_TOP = 70
SCENES_CONTENT_BOTTOM = 472
SCENE_TILE_W = 250
SCENE_TILE_H = 196
SCENE_TILE_GAP = 8
SCENE_COLS = 3
SCENE_ROW_PITCH = SCENE_TILE_H + SCENE_TILE_GAP


def scenes_viewport(width: int, height: int) -> Rect:
    """Where the tiles scroll: y 70 to 472, inside the side margins."""
    bottom = min(SCENES_CONTENT_BOTTOM, height - 8)
    return Rect(SCENES_MARGIN, SCENES_CONTENT_TOP, width - SCENES_MARGIN * 2, bottom - SCENES_CONTENT_TOP)


def scenes_done_rect(width: int) -> Rect:
    """✓ at the top right: closes the list without loading."""
    return Rect(width - SCENES_MARGIN - SCENES_DONE_W, SCENES_HEADER_Y, SCENES_DONE_W, SCENES_HEADER_H)


def scene_tile_rect(index: int, viewport: Rect, scroll: float = 0.0) -> Rect:
    """Tile `index` (actions first, then the scenes), three across, rows
    SCENE_ROW_PITCH apart, moved up by `scroll`."""
    col, row = index % SCENE_COLS, index // SCENE_COLS
    return Rect(
        viewport.x + col * (SCENE_TILE_W + SCENE_TILE_GAP),
        viewport.y + row * SCENE_ROW_PITCH - int(scroll),
        SCENE_TILE_W,
        SCENE_TILE_H,
    )


def scenes_content_height(count: int) -> int:
    rows = (count + SCENE_COLS - 1) // SCENE_COLS
    return max(0, rows * SCENE_ROW_PITCH - SCENE_TILE_GAP)
