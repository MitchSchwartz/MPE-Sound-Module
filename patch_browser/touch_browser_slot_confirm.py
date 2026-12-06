"""The Rack's "Empty Sampler A?" confirmation: the one action a Sampler slot
has, behind a minus icon on its card and its Patch screen (or a long press on
its tab). A small popup: the question, a line on memory, Cancel and Empty.

Taps act on finger-up, over the button the finger went down on. A popup opened
by a tap (the minus fires on lift) has no lift pending, so its first tap on a
button runs; one opened by a long press opens with the finger still down and
ignores that finger's lift, so the lift cannot press whatever is under it.
"""

from __future__ import annotations

from patch_browser.geometry import Rect
from patch_browser.touch_ui_enums import Screen

PANEL_W = 440
PANEL_H = 190
BTN_H = 52
BTN_GAP = 12
PANEL_PAD = 20

CANCEL, EMPTY = "cancel", "empty"


def confirm_title(slot_label: str) -> str:
    """"Empty Sampler A?" from the slot's own label ("SAMPLER A")."""
    return f"Empty {slot_label.title()}?"


class TouchBrowserSlotConfirmMixin:
    """Mixin — expects TouchPatchBrowser host attributes."""

    def _init_slot_confirm(self) -> None:
        self._empty_confirm_engine: str | None = None
        self._empty_confirm_title = ""
        self._empty_confirm_memory = ""
        self._empty_confirm_panel = Rect(0, 0, 0, 0)
        self._empty_confirm_cancel = Rect(0, 0, 0, 0)
        self._empty_confirm_empty = Rect(0, 0, 0, 0)
        self._empty_confirm_ignore_up = False
        self._empty_confirm_down: str | None = None
        #: The right button's label and what it runs; the Rack scene's Delete
        #: uses the same popup with its own (`_open_confirm_popup`).
        self._empty_confirm_ok_label = "Empty"
        self._empty_confirm_action = None
        self._empty_confirm_return = Screen.BROWSER

    def _open_empty_confirm(self, engine: str) -> None:
        slot = next((s for s in self._engine_slot_list if s.engine == engine), None)
        provider = self.providers[engine]
        self._open_confirm_popup(
            confirm_title(slot.label if slot else engine),
            provider.memory_line() if hasattr(provider, "memory_line") else "",
        )
        self._empty_confirm_engine = engine

    def _open_confirm_popup(self, title: str, line: str = "", *, ok_label: str = "Empty", action=None,
                            return_screen: Screen = Screen.BROWSER) -> None:
        """The popup itself: `title`, an optional muted line, Cancel and
        `ok_label` (danger). `action` runs on the right button (None: empty the
        slot in `_empty_confirm_engine`); closing goes to `return_screen`."""
        self._empty_confirm_engine = None
        self._empty_confirm_title = title
        self._empty_confirm_memory = line
        self._empty_confirm_ok_label = ok_label
        self._empty_confirm_action = action
        self._empty_confirm_return = return_screen
        w = min(PANEL_W, self.width - 48)
        panel = Rect((self.width - w) // 2, (self.height - PANEL_H) // 2, w, PANEL_H)
        btn_w = (w - PANEL_PAD * 2 - BTN_GAP) // 2
        y = panel.bottom - PANEL_PAD - BTN_H
        self._empty_confirm_panel = panel
        # Cancel first, at the left, where the thumb lands by default.
        self._empty_confirm_cancel = Rect(panel.x + PANEL_PAD, y, btn_w, BTN_H)
        self._empty_confirm_empty = Rect(panel.x + PANEL_PAD + btn_w + BTN_GAP, y, btn_w, BTN_H)
        self._empty_confirm_ignore_up = False
        self._empty_confirm_down = None
        self.screen_state = Screen.EMPTY_CONFIRM

    def _close_empty_confirm(self) -> None:
        self._engine_slot_press = None  # a long press that opened it is over
        self._empty_confirm_engine = None
        self._empty_confirm_ignore_up = False
        self._empty_confirm_down = None
        self.screen_state = self._empty_confirm_return
        self._empty_confirm_return = Screen.BROWSER
        self._empty_confirm_action = None
        self._empty_confirm_ok_label = "Empty"

    def _empty_confirm_hit(self, pos: tuple[int, int]) -> str | None:
        if self._empty_confirm_cancel.contains(*pos):
            return CANCEL
        if self._empty_confirm_empty.contains(*pos):
            return EMPTY
        return None

    def _empty_confirm_pointer_down(self, pos: tuple[int, int]) -> None:
        if self._empty_confirm_ignore_up:
            return  # the long press's own finger is still down
        self._empty_confirm_down = self._empty_confirm_hit(pos) or (
            "outside" if not self._empty_confirm_panel.contains(*pos) else None
        )

    def _empty_confirm_pointer_up(self, pos: tuple[int, int]) -> None:
        if self._empty_confirm_ignore_up:
            self._empty_confirm_ignore_up = False
            return
        down, self._empty_confirm_down = self._empty_confirm_down, None
        hit = self._empty_confirm_hit(pos)
        if hit is None:
            if down == "outside" and not self._empty_confirm_panel.contains(*pos):
                self._close_empty_confirm()  # a tap on the backdrop is Cancel
            return
        if down != hit:
            return  # the finger went down elsewhere (the other button, the panel) and slid here: no tap
        if hit == CANCEL:
            self._close_empty_confirm()
            return
        engine, action = self._empty_confirm_engine, self._empty_confirm_action
        self._close_empty_confirm()
        if action is not None:
            action()
        elif engine is not None:
            self._show_toggle(self.providers[engine].unload_slot())

    def _draw_empty_confirm(self) -> None:
        self._draw_modal_backdrop(legacy_alpha=160)
        panel = self._empty_confirm_panel
        self._draw_modal_shell(panel, border_radius=14)
        x, y = panel.x + PANEL_PAD, panel.y + PANEL_PAD
        title = self.font_md.render(self._empty_confirm_title, True, self.theme.text)
        self.screen.blit(title, (x, y))
        if self._empty_confirm_memory:
            from patch_browser.ui_text import ellipsize_text

            line = ellipsize_text(self.font_sm, self._empty_confirm_memory, panel.w - PANEL_PAD * 2)
            self.screen.blit(self.font_sm.render(line, True, self.theme.muted), (x, y + title.get_height() + 8))
        self._draw_button(self._empty_confirm_cancel, "Cancel")
        self._draw_button(self._empty_confirm_empty, self._empty_confirm_ok_label, danger=True)
