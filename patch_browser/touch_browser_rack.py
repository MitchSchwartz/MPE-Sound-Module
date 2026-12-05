"""The Rack: the slots in use, side by side, each a card with its name, its
controllers and its live faders (Norm, Mod, FX), and an optional "+" column on
the right.

Geometry is in `rack_home` (pure, tested); this mixin lays the rects out for
the slots the browser has, draws them, and takes their taps. A card's faders
are the Patch screen's own controls run against that card's slot
(`mixer_controls.SlotView`), so they work with any tab up.
"""

from __future__ import annotations

import pygame

from patch_browser import engine_slots as slots
from patch_browser.geometry import Rect
from patch_browser.mixer import MixerChannel
from patch_browser.mixer_controls import SlotView
from patch_browser.rack_home import (
    CARD_PAD,
    RackCard,
    card_parts,
    rack_columns,
)
from patch_browser.touch_ui_constants import FADER_COLUMN_W, FADER_TRACK_H, FADER_TRACK_W, MIXER_LABEL_H
from patch_browser.ui_text import ellipsize_text

ACTIVE_EDGE = (0xA4, 0x3B, 0xE6)
EDGE_W = 2

#: A card's faders, left to right: the control's id, and its fixed label. Vol is
#: the master (top bar's OUT chip), so it is not here; Tail and Touch stay on
#: the Patch screen. FX shows only with MPE_FX_HOST on (the control's own say).
RACK_FADERS = (("norm", "Norm"), ("patch_mod", "Mod"), ("effect", "FX"))


class TouchBrowserRackMixin:
    """Mixin — expects TouchPatchBrowser host attributes."""

    def _init_rack(self) -> None:
        self._rack_slots = slots.RackSlots(())
        self.rack_cards: dict[str, RackCard] = {}
        self.rack_plus_rect = Rect(0, 0, 0, 0)
        #: Each card's live faders: the Patch screen's own controls, run
        #: against the card's slot (`SlotView`), never the active tab.
        self.rack_channels: list[MixerChannel] = []
        self._rack_fader_sig: tuple = ()

    # --- layout ------------------------------------------------------------------

    def _rack_content_rect(self) -> Rect:
        margin = 16
        top = self.status_rect.bottom + 10
        from patch_browser.touch_ui_constants import BROWSER_BOTTOM_MARGIN

        return Rect(margin, top, self.width - margin * 2, self.height - BROWSER_BOTTOM_MARGIN - top)

    def _layout_rack(self) -> None:
        """Rects for the slots in use. Called from `_layout` while the Rack is up."""
        by_engine = {s.engine: s for s in self._engine_slot_list}
        engines = [e for e in self._rack_slots.engines if e in by_engine]
        cards, plus = rack_columns(
            self._rack_content_rect(), len(engines), self._rack_slots.add is not None
        )
        self.rack_plus_rect = plus if plus is not None else Rect(0, 0, 0, 0)
        header_h = 8 + self.font_xs.get_height() + self.font_md.get_height() + self.font_xs.get_height() + 8
        self.rack_cards = {
            engine: card_parts(engine, rect, header_h) for engine, rect in zip(engines, cards)
        }
        self._layout_rack_faders()

    def _rack_fader_defs(self, engine: str) -> list[tuple[str, str, float, float]]:
        """(id, label, min, max) of each fader this slot shows now: the controls
        that are visible for ITS patch (a Surge patch with Norm switched off has
        no Norm fader; FX needs MPE_FX_HOST)."""
        view = SlotView(self, engine)
        controls = {c.spec.channel_id: c for c in self.providers[engine].mixer_controls()}
        defs = []
        for channel_id, label in RACK_FADERS:
            control = controls.get(channel_id)
            if control is not None and control.visible(view):
                defs.append((channel_id, label, control.spec.min_value, control.spec.max_value))
        return defs

    def _layout_rack_faders(self) -> None:
        """One MixerChannel per visible fader per card, spread across the card
        under the controller chip."""
        channels: list[MixerChannel] = []
        sig = []
        for engine, card in self.rack_cards.items():
            defs = self._rack_fader_defs(engine)
            sig.append((engine, tuple(d[0] for d in defs)))
            area = card.fader_rect
            count = len(defs)
            if count == 0 or area.h <= MIXER_LABEL_H + 40:
                continue
            track_h = max(FADER_TRACK_H // 2, area.h - MIXER_LABEL_H)
            gap = max(8, (area.w - count * FADER_COLUMN_W) // (count + 1))
            for i, (channel_id, label, lo, hi) in enumerate(defs):
                col_x = area.x + gap + i * (FADER_COLUMN_W + gap)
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
        self._rack_fader_sig = tuple(sig)

    def _rack_faders_changed(self) -> bool:
        """A patch load can show or hide a fader (Norm, FX) with no relayout."""
        return self._rack_fader_sig != tuple(
            (e, tuple(d[0] for d in self._rack_fader_defs(e))) for e in self.rack_cards
        )

    # --- taps --------------------------------------------------------------------

    def _rack_tap(self, pos: tuple[int, int]) -> bool:
        """A tap on the Rack, under the top bar. True when it landed on a target.
        Anywhere else on a card does nothing."""
        for engine, card in self.rack_cards.items():
            if card.chip_rect.contains(*pos):
                self._open_midi_routing_modal(from_browser=True)
                return True
            if card.name_rect.contains(*pos) or card.patch_rect.contains(*pos):
                self._open_patch_screen(engine)
                return True
        return False

    def _open_patch_screen(self, engine: str) -> None:
        """That slot's Patch screen: its navigator session and its faders."""
        from patch_browser.rack_home import VIEW_PATCH

        self.home_view = VIEW_PATCH
        self._set_active_engine(engine)
        self._layout()

    # --- draw --------------------------------------------------------------------

    def _draw_rack(self) -> None:
        if self._rack_faders_changed():
            self._layout_rack_faders()
        by_engine = {s.engine: s for s in self._engine_slot_list}
        for engine, card in self.rack_cards.items():
            self._draw_rack_card(card, by_engine[engine])
        if self.rack_plus_rect.w > 0:
            self._draw_rack_plus(self.rack_plus_rect)

    def _draw_rack_card(self, card: RackCard, slot: slots.Slot) -> None:
        active = card.engine == self.active_engine
        rect = card.rect
        pygame.draw.rect(self.screen, self.theme.surface, rect.pygame_rect, border_radius=10)
        if active:
            pygame.draw.rect(
                self.screen,
                ACTIVE_EDGE,
                Rect(rect.x + 1, rect.y + 1, rect.w - 2, rect.h - 2).pygame_rect,
                width=EDGE_W,
                border_radius=9,
            )
        x = rect.x + CARD_PAD + 2
        inner_w = max(1, card.name_rect.w - CARD_PAD * 2)
        y = rect.y + 8
        label = self.font_xs.render(slot.label, True, self.theme.muted)
        self.screen.blit(label, (x, y))
        y += self.font_xs.get_height()
        name = ellipsize_text(self.font_md, slot.title, inner_w)
        self.screen.blit(self.font_md.render(name, True, self.theme.text), (x, y))
        y += self.font_md.get_height()
        ctl = slot.controllers
        detail = slot.subtitle[: len(slot.subtitle) - len(ctl)].rstrip(" ·") if ctl else slot.subtitle
        line = ellipsize_text(self.font_xs, detail, inner_w)
        self.screen.blit(self.font_xs.render(line, True, self.theme.muted), (x, y))

        chip = card.chip_rect
        pygame.draw.rect(self.screen, self.theme.surface_alt, chip.pygame_rect, border_radius=8)
        chip_text = ellipsize_text(self.font_sm, ctl or slots.NO_CONTROLLER, max(1, chip.w - 20))
        surf = self.font_sm.render(chip_text, True, self.theme.text if ctl else self.theme.muted)
        self.screen.blit(surf, (chip.x + 10, chip.y + (chip.h - surf.get_height()) // 2))

        self._draw_button(card.patch_rect, "Patch ›", small=True, muted=True)
        for channel in self.rack_channels:
            if channel.engine == card.engine:
                self._draw_vertical_fader(channel)

    def _draw_rack_plus(self, rect: Rect) -> None:
        pygame.draw.rect(self.screen, self.theme.surface, rect.pygame_rect, border_radius=10)
        plus = self.font_md.render("+", True, self.theme.muted)
        self.screen.blit(plus, (rect.x + (rect.w - plus.get_width()) // 2, rect.centery - plus.get_height()))
        text = "Add Sampler"
        label = self.font_xs.render(ellipsize_text(self.font_xs, text, rect.w - 8), True, self.theme.muted)
        self.screen.blit(label, (rect.x + (rect.w - label.get_width()) // 2, rect.centery + 4))
