"""The Rack: the slots in use, side by side, each a card with its name, its
live faders (Level, Mod, FX) with its Oct stepper beside Level, and a bottom row with its controllers and "Patch ›",
and an optional "+" column on the right.

Geometry is in `rack_home` (pure, tested); this mixin lays the rects out for
the slots the browser has, draws them, and takes their taps. A card's faders
are the Patch screen's own controls run against that card's slot
(`mixer_controls.SlotView`), so they work with any tab up.
"""

from __future__ import annotations

import pygame

from patch_browser.draw_primitives import draw_x
from patch_browser import engine_slots as slots
from patch_browser import soft_skin
from patch_browser.geometry import Rect
from patch_browser.mixer import MixerChannel
from patch_browser.mixer_controls import SlotView
from patch_browser.touch_browser_octave import (
    OCTAVE_COLUMN_W,
    OCTAVE_MIN_GAP,
    OctaveStepper,
    octave_stepper,
    row_columns,
)
from patch_browser.rack_home import (
    CARD_PAD,
    CARD_HEADER_H,
    PLUS_W,
    RACK_GAP,
    RackCard,
    RackExpanded,
    RackStrip,
    card_fill,
    expanded_fill,
    card_parts,
    expanded_columns,
    expanded_parts,
    rack_columns,
    strip_fill,
    strip_parts,
)
from patch_browser.touch_ui_constants import FADER_COLUMN_W, FADER_TRACK_H, FADER_TRACK_W, MIXER_LABEL_H
from patch_browser.ui_text import ellipsize_text
from patch_browser.ui_theme import INSTRUMENT, accent_tones, slot_accent, soft_tone

#: A card's faders, left to right: the control's id, and its fixed label. Vol is
#: the master (top bar's OUT chip), so it is not here; Tail and Touch stay on
#: the Patch screen. FX shows only with MPE_FX_HOST on (the control's own say).
#: What the "+" column says, by the action it runs. A's and B's are short: the
#: Sampler is already on, only a slot is added.
PLUS_LABELS = {slots.ADD_SAMPLER_ON: "Add Sampler", slots.ADD_SAMPLER_A: "Add A", slots.ADD_SAMPLER_B: "Add B"}

#: The radius of the ring around the empty-slot minus.
#: The header's small lines: the label's top inside the top row, and the gap
#: before the font line under it.
CARD_LABEL_TOP = 6
CARD_LABEL_GAP = 2
UNLOAD_X_HALF = 7  # half the X's width: 14 px, the size of the expand icon beside it
#: The controller control's MIDI plug (ring radius) and caret width.
RACK_PLUG_R = 7
RACK_CARET_W = 8

#: Level is the slot's own (`rack_levels`); Norm, the patch's, is in the
#: expanded card's panel.
RACK_FADERS = (("level", "Level"), ("patch_mod", "Mod"), ("effect", "FX"))

#: The soft look's card radius, and the bottom row's chips: as tall as this
#: inside their (taller) touch targets, padded this much round their content.
SOFT_CARD_RADIUS = 14
SOFT_CHIP_H = 30
SOFT_CHIP_PAD = 10


class TouchBrowserRackMixin:
    """Mixin — expects TouchPatchBrowser host attributes."""

    def _init_rack(self) -> None:
        self._rack_slots = slots.RackSlots(())
        self.rack_cards: dict[str, RackCard] = {}
        self.rack_plus_rect = Rect(0, 0, 0, 0)
        #: The slot the Patch screen was on before "+" opened B's font list, so
        #: that backing out of it without a preset leaves the Rack as it was.
        self._rack_return_engine: str | None = None
        #: The slot expanded into today's fader panel (decision 6), or None. The
        #: other slots are `rack_strips`; `rack_cards` is empty while one is open.
        self.rack_expanded: str | None = None
        self.rack_expanded_card: RackExpanded | None = None
        #: One slot in use: it is the open card by itself (the whole space is its
        #: own), so there is nothing to collapse. Not a card the player opened.
        self.rack_single: bool = False
        self.rack_strips: dict[str, RackStrip] = {}
        #: Each card's live faders: the Patch screen's own controls, run
        #: against the card's slot (`SlotView`), never the active tab.
        self.rack_channels: list[MixerChannel] = []
        #: Each card's Oct stepper (`touch_browser_octave`), beside its Level.
        self.rack_steppers: list[OctaveStepper] = []
        self._rack_fader_sig: tuple = ()

    # --- layout ------------------------------------------------------------------

    def _rack_content_rect(self) -> Rect:
        margin = 16
        top = self._content_top()
        from patch_browser.touch_ui_constants import BROWSER_BOTTOM_MARGIN

        return Rect(margin, top, self.width - margin * 2, self.height - BROWSER_BOTTOM_MARGIN - top)

    def _layout_rack(self) -> None:
        """Rects for the slots in use. Called from `_layout` while the Rack is up."""
        by_engine = {s.engine: s for s in self._engine_slot_list}
        engines = [e for e in self._rack_slots.engines if e in by_engine]
        single = len(engines) == 1
        if single and self.active_engine != engines[0]:
            self._set_active_engine(engines[0])  # lays out again, now matching
            return
        if single:
            self.rack_expanded = engines[0]
        elif self.rack_single:
            self.rack_expanded = None  # a second slot came: the lone card was not the player's choice
        self.rack_single = single
        if self.rack_expanded not in engines:
            self.rack_expanded = None
        # A strip has no icons, so its header stays the label, the name and the
        # font line; a card's is two rows (`rack_home.CARD_HEADER_H`).
        strip_h = 8 + self.font_xs.get_height() + self.font_md.get_height() + self.font_xs.get_height() + 8
        self.rack_strips, self.rack_expanded_card = {}, None
        if self.rack_expanded is not None:
            self._layout_rack_expanded(engines, strip_h)
            return
        cards, plus = rack_columns(
            self._rack_content_rect(), len(engines), self._rack_slots.add is not None
        )
        self.rack_plus_rect = plus if plus is not None else Rect(0, 0, 0, 0)
        self.rack_cards = {
            engine: card_parts(engine, rect, CARD_HEADER_H, menu=engine in slots.SAMPLER_ENGINES)
            for engine, rect in zip(engines, cards)
        }
        self._layout_rack_faders()

    def _layout_rack_expanded(self, engines: list[str], strip_h: int) -> None:
        """One slot open: the others are strips with their Level, the "+" column
        is hidden, and the open card holds today's fader pane, laid out by the
        Patch screen's own `_layout_detail_panel` with `main_rect` set to the card."""
        expanded = self.rack_expanded
        content = self._rack_content_rect()
        self.rack_plus_rect = Rect(0, 0, 0, 0)
        if self.rack_single and self._rack_slots.add is not None:
            # The lone slot leaves the "+" column its room, as the cards do.
            self.rack_plus_rect = Rect(content.right - PLUS_W, content.y, PLUS_W, content.h)
            content = Rect(content.x, content.y, content.w - PLUS_W - RACK_GAP, content.h)
        rects = expanded_columns(content, engines, expanded)
        self.rack_cards = {}
        self.rack_strips = {e: strip_parts(e, r, strip_h) for e, r in rects.items() if e != expanded}
        card = expanded_parts(
            expanded, rects[expanded], menu=expanded in slots.SAMPLER_ENGINES, collapse_icon=not self.rack_single
        )
        self.rack_expanded_card = card
        self.main_rect = card.panel_rect
        self._layout_detail_panel()
        # The open card's faders belong to its slot, like the collapsed cards':
        # a drag keys on (slot, id) and runs against a SlotView, so a change of
        # the active engine mid-drag cannot move it onto another slot's stores.
        for channel in self.mixer_channels:
            channel.engine = expanded
        self._layout_rack_faders()

    def _expand_slot(self, engine: str) -> None:
        """Open a slot: it becomes the active one, which is how the panel code
        already knows whose faders to draw."""
        self.rack_expanded = engine
        self._set_active_engine(engine)
        self._layout()

    def _collapse_rack(self) -> None:
        self.rack_expanded = None
        self._layout()

    def _follow_expanded(self, engine: str) -> None:
        """The active slot changed (a patch loaded, or a Patch screen was opened):
        an open card follows it, so the panel is always the open card's slot."""
        if getattr(self, "rack_expanded", None) is not None and engine != self.rack_expanded:
            self.rack_expanded = engine if engine in self._rack_slots.engines else None

    def _rack_fader_defs(self, engine: str, only: tuple[str, ...] | None = None) -> list[tuple[str, str, float, float]]:
        """(id, label, min, max) of each fader this slot shows now: the controls
        that are visible for ITS patch (a slot with nothing loaded has no Level
        fader; FX needs MPE_FX_HOST). `only` limits it
        to those ids (a strip shows Level alone)."""
        view = SlotView(self, engine)
        controls = {c.spec.channel_id: c for c in self.providers[engine].mixer_controls()}
        defs = []
        for channel_id, label in RACK_FADERS:
            if only is not None and channel_id not in only:
                continue
            control = controls.get(channel_id)
            if control is not None and control.visible(view):
                defs.append((channel_id, label, control.spec.min_value, control.spec.max_value))
        return defs

    def _rack_fader_areas(self) -> list[tuple[str, Rect, tuple[str, ...] | None]]:
        """Where the Rack's own faders go: each card's area (all three), each
        strip's (Level)."""
        areas = [(e, c.fader_rect, None) for e, c in self.rack_cards.items()]
        areas += [(e, s.fader_rect, ("level",)) for e, s in self.rack_strips.items()]
        return areas

    def _layout_rack_faders(self) -> None:
        """One MixerChannel per visible fader per card, spread across the card
        under the name block (and a strip's Level under its name)."""
        channels: list[MixerChannel] = []
        steppers: list[OctaveStepper] = []
        sig = []
        for engine, area, only in self._rack_fader_areas():
            defs = self._rack_fader_defs(engine, only)
            # A card's Oct stepper is a column of its row, right after Level (not on a strip).
            octave_at = self._octave_column_index([d[0] for d in defs], engine) if only is None else None
            sig.append((engine, tuple(d[0] for d in defs), octave_at))
            count = len(defs) + (0 if octave_at is None else 1)
            if count == 0 or area.h <= MIXER_LABEL_H + 40:
                continue
            track_h = max(FADER_TRACK_H // 2, area.h - MIXER_LABEL_H)
            widths = [FADER_COLUMN_W] * len(defs)
            if octave_at is not None:
                widths.insert(octave_at, OCTAVE_COLUMN_W)
            xs = row_columns(area.x, area.w, widths, 8 if octave_at is None else OCTAVE_MIN_GAP)
            if octave_at is not None:
                col_x = xs.pop(octave_at)
                steppers.append(octave_stepper(engine, Rect(col_x, area.y, OCTAVE_COLUMN_W, track_h + MIXER_LABEL_H),
                                               Rect(col_x, area.y, OCTAVE_COLUMN_W, track_h)))
            for i, (channel_id, label, lo, hi) in enumerate(defs):
                col_x = xs[i]
                channels.append(
                    MixerChannel(
                        channel_id=channel_id,
                        label=label,
                        min_value=lo,
                        max_value=hi,
                        enabled=True,
                        column_rect=Rect(col_x, area.y, FADER_COLUMN_W, track_h + MIXER_LABEL_H),
                        track_rect=Rect(col_x + (FADER_COLUMN_W - FADER_TRACK_W) // 2, area.y, FADER_TRACK_W, track_h),
                        engine=engine,
                    )
                )
        self.rack_channels = channels
        self.rack_steppers = steppers
        self._rack_fader_sig = tuple(sig)

    def _rack_faders_changed(self) -> bool:
        """A patch load can show or hide a fader (Level, FX) with no relayout."""
        sig = []
        for engine, _area, only in self._rack_fader_areas():
            ids = [d[0] for d in self._rack_fader_defs(engine, only)]
            sig.append((engine, tuple(ids), self._octave_column_index(ids, engine) if only is None else None))
        return self._rack_fader_sig != tuple(sig)

    # --- taps --------------------------------------------------------------------

    def _rack_tap(self, pos: tuple[int, int]) -> bool:
        """A tap on the Rack, under the top bar. True when it landed on a target.
        Anywhere else on a card does nothing."""
        self._touch_press.clear()  # the bottom row's pressed highlight ends with the finger
        press, self._engine_slot_press = self._engine_slot_press, None
        if press is not None and press["fired"]:
            return True  # the finger that opened a card's menu, lifted late: not a tap
        if self.rack_expanded_card is not None:
            return self._rack_expanded_tap(pos)
        if self.rack_plus_rect.w > 0 and self.rack_plus_rect.contains(*pos):
            self._rack_plus_tap()
            return True
        tapped_fx = self._rack_effect_label_tapped(pos)
        if tapped_fx is not None:
            self._open_rack_fx_picker(tapped_fx)
            return True
        for engine, card in self.rack_cards.items():
            if card.menu_rect.w > 0 and card.menu_rect.contains(*pos):
                self._open_slot_menu(engine)
                return True
            if card.expand_rect.contains(*pos):
                self._expand_slot(engine)
                return True
            if card.controller_rect.contains(*pos):
                self._open_midi_routing_modal(from_browser=True)
                return True
            if card.patch_rect.contains(*pos):  # the heading is not a target: "Patch ›" is the way in
                self._open_patch_screen(engine)
                return True
        return False

    def _rack_expanded_tap(self, pos: tuple[int, int]) -> bool:
        """A tap while a slot is open: its header, a strip, or the panel's own
        buttons (the star, Norm., the mod-knob switch, the FX label)."""
        card = self.rack_expanded_card
        if self.rack_plus_rect.w > 0 and self.rack_plus_rect.contains(*pos):
            self._rack_plus_tap()  # only the lone slot has the column beside it
            return True
        if card.collapse_rect.w > 0 and card.collapse_rect.contains(*pos):
            self._collapse_rack()
            return True
        if self.patch_controller_rect.w > 0 and self.patch_controller_rect.contains(*pos):
            self._open_midi_routing_modal(from_browser=True)  # the lone slot's chip
            return True
        if card.menu_rect.w > 0 and card.menu_rect.contains(*pos):
            self._open_slot_menu(card.engine)
            return True
        if card.patch_rect.contains(*pos):
            self._open_patch_screen(card.engine)
            return True
        for engine, strip in self.rack_strips.items():
            if strip.rect.contains(*pos):
                self._expand_slot(engine)
                return True
        if self._normalize_toggle_shown() and self.normalize_btn.contains(*pos):
            self._toggle_normalization()
            return True
        if self.detail_patch and self.favorites_btn.contains(*pos):
            self._toggle_favorites()
            return True
        if self.detail_patch and self._mod_wheel_switch_hit(pos):
            self._toggle_mod_wheel_target()
            return True
        if self._effect_label_tapped(pos):
            self._open_fx_effect_modal()
            return True
        return False

    def _rack_plus_tap(self) -> None:
        """The "+" column: bring the next slot in (decision 3).

        Sampler off: A's own Settings action turns it on, with the loader toast;
        A comes back on its saved font, and B with it if B kept a preset.
        Sampler on: the first empty Sampler slot's Patch screen opens on its font
        list (A before B). The slot is in use once a preset is tapped; going back
        without one leaves the Rack as it was.
        """
        add = self._rack_slots.add
        if add == slots.ADD_SAMPLER_ON:
            self._toggle_engine(slots.ENGINE_SAMPLER)
        elif add in slots.ADD_ENGINE:
            from patch_browser.touch_ui_enums import LeftNavMode

            self._rack_return_engine = self.active_engine
            self._open_patch_screen(slots.ADD_ENGINE[add])
            if self.left_nav_mode != LeftNavMode.FOLDERS:
                self._enter_nav_mode(LeftNavMode.FOLDERS, browse_inner_segments=(), scroll_to_selection=False)

    def _leave_unused_slot(self) -> None:
        """Back on the Rack from a slot's font list opened by "+" with no preset
        tapped: the Patch screen's slot is not in use, so it goes back to the one
        it came from and the Rack stays as it was."""
        if self.active_engine in self._rack_slots.engines:
            return
        back = self._rack_return_engine
        self._rack_return_engine = None
        self._set_active_engine(back if back in self._rack_slots.engines else slots.ENGINE_SURGE)

    def _open_patch_screen(self, engine: str) -> None:
        """That slot's Patch screen: its navigator session and its faders."""
        from patch_browser.rack_home import VIEW_PATCH

        self.home_view = VIEW_PATCH
        self._set_active_engine(engine)
        self._layout()
        if engine in self._rack_slots.engines:
            # Open on the folder the playing patch was selected from, not wherever
            # this tab was last browsed to. An empty slot ("+") keeps its own.
            self._go_to_loaded_folder()

    # --- draw --------------------------------------------------------------------

    def _draw_rack(self) -> None:
        if self._rack_faders_changed():
            self._layout_rack_faders()
        by_engine = {s.engine: s for s in self._engine_slot_list}
        for engine, card in self.rack_cards.items():
            self._draw_rack_card(card, by_engine[engine])
        if self.rack_plus_rect.w > 0:
            self._draw_rack_plus(self.rack_plus_rect)
        for engine, strip in self.rack_strips.items():
            self._draw_rack_strip(strip, by_engine[engine])
        if self.rack_expanded_card is not None:
            self._draw_rack_expanded(self.rack_expanded_card, by_engine[self.rack_expanded_card.engine])

    def _draw_rack_panel(self, rect: Rect, fill_for) -> None:
        """A card's body, `fill_for(page)`: in the soft look a raised card,
        else a flat fill. Neutral for every slot."""
        if self.theme.soft:
            soft_skin.draw_card(self.screen, rect, fill=fill_for(self.theme.bg), radius=SOFT_CARD_RADIUS)
        else:
            pygame.draw.rect(self.screen, fill_for(self.theme.bg), rect.pygame_rect, border_radius=10)

    def _slot_shade_index(self, engine: str) -> int:
        """The slot's place for its card shade: Surge 0, Sampler A 1, B 2,
        whichever are on, so a slot keeps its shade as others come and go."""
        order = (slots.ENGINE_SURGE, slots.ENGINE_SAMPLER, slots.ENGINE_SAMPLER_B)
        return order.index(engine) if engine in order else 0

    def _slot_accent(self, engine: str | None) -> tuple[int, int, int]:
        """A slot's own accent shade in the soft look (`ui_theme.slot_accent`),
        the base accent otherwise. None is the active tab's slot."""
        if not self.theme.soft:
            return self.theme.accent
        return slot_accent(self.theme.accent, self._slot_shade_index(engine or self.active_engine))

    def _channel_accent(self, channel: MixerChannel) -> tuple[int, int, int]:
        """The accent a fader is drawn in: its slot's shade (a Patch screen
        fader's slot is the active tab's); the master Vol keeps the base one."""
        if channel is getattr(self, "vol_channel", None):
            return self.theme.accent
        return self._slot_accent(channel.engine)

    def _draw_rack_strip(self, strip: RackStrip, slot: slots.Slot) -> None:
        self._draw_rack_panel(strip.rect, strip_fill)
        x, inner_w = strip.rect.x + CARD_PAD + 2, max(1, strip.rect.w - CARD_PAD * 2 - 4)
        y = strip.rect.y + 8
        self.screen.blit(self.font_xs.render(slot.label, True, self.theme.muted), (x, y))
        y += self.font_xs.get_height()
        name = ellipsize_text(self.font_md, slot.title, inner_w)
        self.screen.blit(self.font_md.render(name, True, self.theme.muted), (x, y))  # dimmed: not the focus
        for channel in self.rack_channels:
            if channel.engine == strip.engine:
                self._draw_vertical_fader(channel)

    def _draw_rack_expanded(self, card: RackExpanded, slot: slots.Slot) -> None:
        self._draw_rack_panel(card.rect, expanded_fill)
        self._draw_card_header(card.label_rect, card.name_rect, slot)
        self._draw_patch_control(card.patch_rect, card.engine)
        if card.menu_rect.w > 0:
            self._draw_unload_button(card.menu_rect)
        if card.collapse_rect.w > 0:
            self._draw_expand_icon(card.collapse_rect, collapse=True)
        self._draw_main_detail()  # today's fader pane, in the card's panel rect

    def _draw_card_header(self, label_rect: Rect, name_rect: Rect, slot: slots.Slot) -> None:
        """A card's header: the small slot label at the top left (beside the
        icons), the font or category on its own small line under it across the
        card's full inner width (cut with an ellipsis to fit), then the patch
        name across the full width of the row under that (Mitch, 2026-12-06:
        label and font on one shared line did not work)."""
        ctl = slot.controllers
        detail = slot.subtitle[: len(slot.subtitle) - len(ctl)].rstrip(" ·") if ctl else slot.subtitle
        label = self.font_xs.render(ellipsize_text(self.font_xs, slot.label, max(1, label_rect.w - 2)), True, self.theme.muted)
        y = label_rect.y + CARD_LABEL_TOP
        self.screen.blit(label, (label_rect.x + 2, y))
        if detail:
            line = ellipsize_text(self.font_xs, detail, max(1, name_rect.w - 2))
            colour = soft_tone("font_line") if self.theme.soft else self.theme.muted
            self.screen.blit(self.font_xs.render(line, True, colour), (name_rect.x + 2, y + label.get_height() + CARD_LABEL_GAP))
        name = ellipsize_text(self.font_md, slot.title, max(1, name_rect.w - 2))
        surf = self.font_md.render(name, True, self.theme.text)
        self.screen.blit(surf, (name_rect.x + 2, name_rect.centery - surf.get_height() // 2))

    def _draw_expand_icon(self, rect: Rect, *, collapse: bool) -> None:
        """The expand and collapse targets: one diagonal with an arrowhead at
        each end, pointing out to expand and in to collapse. Shapes, not glyphs,
        drawn bare: no filled box (the hit target is `rect`, invisible)."""
        cx, cy, reach, wing = rect.centerx, rect.centery, 8, 6
        color = self._rack_icon_colour()
        pygame.draw.line(self.screen, color, (cx - reach, cy + reach), (cx + reach, cy - reach), 2)
        sign = -1 if collapse else 1
        for tip, direction in (((cx + reach, cy - reach), 1), ((cx - reach, cy + reach), -1)):
            if collapse:
                tip = (tip[0] - direction * (reach - 2), tip[1] + direction * (reach - 2))
            pygame.draw.line(self.screen, color, tip, (tip[0] - sign * direction * wing, tip[1]), 2)
            pygame.draw.line(self.screen, color, tip, (tip[0], tip[1] + sign * direction * wing), 2)

    def _draw_rack_card(self, card: RackCard, slot: slots.Slot) -> None:
        self._draw_rack_panel(card.rect, card_fill)
        ctl = slot.controllers
        self._draw_card_header(card.label_rect, card.name_rect, slot)

        if card.menu_rect.w > 0:
            self._draw_unload_button(card.menu_rect)
        self._draw_expand_icon(card.expand_rect, collapse=False)
        # The bottom row: two bare text controls, no filled box. The controller's
        # (a MIDI plug, the names or "No controller", a caret) and "Patch ›".
        self._draw_controller_control(card.controller_rect, ctl or slots.NO_CONTROLLER, card.engine)
        self._draw_patch_control(card.patch_rect, card.engine)
        for channel in self.rack_channels:
            if channel.engine == card.engine:
                self._draw_vertical_fader(channel)
        self._draw_octave_steppers(self.rack_steppers, card.engine)

    # --- the bottom row's bare controls -------------------------------------------

    def _rack_press_id(self, pos: tuple[int, int]) -> str | None:
        """Which bottom-row control a finger is on: `rack:ctl:<slot>` or
        `rack:patch:<slot>` (the open card's header has the Patch one)."""
        for engine, card in self.rack_cards.items():
            if card.controller_rect.contains(*pos):
                return f"rack:ctl:{engine}"
            if card.patch_rect.contains(*pos):
                return f"rack:patch:{engine}"
        chip = self.patch_controller_rect
        if chip.w > 0 and chip.contains(*pos) and (self._patch_view_up() or self.rack_single):
            return f"rack:ctl:{self.active_engine}"  # the Patch screen's own chip
        open_card = self.rack_expanded_card
        if open_card is not None and open_card.patch_rect.contains(*pos):
            return f"rack:patch:{open_card.engine}"
        return None

    def _rack_press_down(self, pos: tuple[int, int]) -> None:
        """A finger down on the Rack: highlight the control under it until the
        release (`_rack_tap` clears it). The text turns to the accent colour."""
        self._touch_press.set(self._rack_press_id(pos))

    def _draw_patch_controller_chip(self) -> None:
        """The Rack card's controller control, on the Patch screen's card: this
        slot's controllers (or "No controller"); it opens the routing sheet."""
        if self.patch_controller_rect.w <= 0:
            return
        by_slot = {s.engine: s for s in self._engine_slot_list}
        slot = by_slot.get(self.active_engine)
        text = (slot.controllers if slot is not None else "") or slots.NO_CONTROLLER
        self._draw_controller_control(self.patch_controller_rect, text, self.active_engine)

    def _draw_controller_control(self, rect: Rect, text: str, engine: str) -> None:
        """The controller control: a MIDI plug, the controller names (or "No
        controller") and a caret, all bare on the card. Muted at rest, the
        accent colour while pressed. `rect` (the half-row) is the touch target."""
        pressed = self._pressed(f"rack:ctl:{engine}")
        color = self.theme.accent if pressed else self.theme.muted
        x, cy = rect.x + 2, rect.centery
        if self.theme.soft:
            color = self._soft_chip_colour(pressed, engine)
            x = rect.x + SOFT_CHIP_PAD
            content_w = RACK_PLUG_R * 2 + 5 + RACK_CARET_W + 6
            label_w = self.font_sm.size(ellipsize_text(self.font_sm, text, max(1, rect.right - SOFT_CHIP_PAD - x - content_w)))[0]
            chip_w = min(rect.w, content_w + label_w + SOFT_CHIP_PAD * 2)
            self._draw_soft_chip(Rect(rect.x, cy - SOFT_CHIP_H // 2, chip_w, SOFT_CHIP_H), pressed)
            rect = Rect(rect.x, rect.y, chip_w - SOFT_CHIP_PAD + 2, rect.h)  # the text stops inside the chip
        self._draw_midi_plug(x + RACK_PLUG_R, cy, color)
        x += RACK_PLUG_R * 2 + 5
        caret_w = RACK_CARET_W + 6
        label = ellipsize_text(self.font_sm, text, max(1, rect.right - x - caret_w))
        surf = self.font_sm.render(label, True, color)
        self.screen.blit(surf, (x, cy - surf.get_height() // 2))
        cx = x + surf.get_width() + 6 + RACK_CARET_W // 2
        half = RACK_CARET_W // 2
        pygame.draw.polygon(self.screen, color, [(cx - half, cy - 2), (cx + half, cy - 2), (cx, cy + half - 2)])

    def _draw_midi_plug(self, cx: int, cy: int, color: tuple[int, int, int]) -> None:
        """A five-pin MIDI socket as shapes: a ring with its pins on the upper arc."""
        pygame.draw.circle(self.screen, color, (cx, cy), RACK_PLUG_R, 2)
        for dx, dy in ((-4, 1), (-3, -2), (0, -3), (3, -2), (4, 1)):
            pygame.draw.circle(self.screen, color, (cx + dx, cy + dy), 1)

    def _draw_patch_control(self, rect: Rect, engine: str) -> None:
        """"Patch ›" as bare text, kept at the right end of its touch target.
        Muted at rest, the accent colour while pressed."""
        pressed = self._pressed(f"rack:patch:{engine}")
        color = self.theme.accent if pressed else self.theme.muted
        if self.theme.soft:
            color = self._soft_chip_colour(pressed, engine)
            surf = self.font_sm.render("Patch ›", True, color)
            chip_w = min(rect.w, surf.get_width() + SOFT_CHIP_PAD * 2)
            chip = Rect(rect.right - chip_w, rect.centery - SOFT_CHIP_H // 2, chip_w, SOFT_CHIP_H)
            self._draw_soft_chip(chip, pressed)
            self.screen.blit(surf, (chip.centerx - surf.get_width() // 2, rect.centery - surf.get_height() // 2))
            return
        surf = self.font_sm.render("Patch ›", True, color)
        self.screen.blit(surf, (rect.right - surf.get_width() - 4, rect.centery - surf.get_height() // 2))

    def _soft_chip_colour(self, pressed: bool, engine: str) -> tuple[int, int, int]:
        return accent_tones(self._slot_accent(engine)).text if pressed else soft_tone("chip_text")

    def _draw_soft_chip(self, rect: Rect, pressed: bool) -> None:
        """A bottom-row chip: raised at rest, pressed in under a finger."""
        if pressed:
            soft_skin.draw_recessed(self.screen, rect, fill=INSTRUMENT.chip, radius=14, style=soft_skin.WELL_INSET)
        else:
            soft_skin.draw_raised(self.screen, rect, fill=INSTRUMENT.chip, radius=14)

    def _draw_unload_button(self, rect: Rect) -> None:
        """The empty-slot control: a bare X drawn as two strokes (no glyph to
        depend on a font, no ring, no filled box; Mitch, 2026-12-06). The hit
        target is `rect`, invisible."""
        draw_x(self.screen, rect.centerx, rect.centery, self._rack_icon_colour(), half=UNLOAD_X_HALF)

    def _rack_icon_colour(self) -> tuple[int, int, int]:
        return soft_tone("icon") if self.theme.soft else self.theme.text

    def _draw_rack_plus(self, rect: Rect) -> None:
        self._draw_rack_panel(rect, card_fill)
        plus = self.font_md.render("+", True, self.theme.muted)
        self.screen.blit(plus, (rect.x + (rect.w - plus.get_width()) // 2, rect.centery - plus.get_height()))
        text = PLUS_LABELS.get(self._rack_slots.add, "Add Sampler")
        if not any(e in slots.SAMPLER_ENGINES for e in self._rack_slots.engines):
            text = PLUS_LABELS[slots.ADD_SAMPLER_ON]  # neither slot exists: add "the Sampler", not "A"
        label = self.font_xs.render(ellipsize_text(self.font_xs, text, rect.w - 8), True, self.theme.muted)
        self.screen.blit(label, (rect.x + (rect.w - label.get_width()) // 2, rect.centery + 4))
