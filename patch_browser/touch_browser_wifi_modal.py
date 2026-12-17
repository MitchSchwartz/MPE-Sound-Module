"""Wi‑Fi scan/connect modals for touch System settings."""

from __future__ import annotations

import queue
import threading
import time

import pygame

from patch_browser.draw_primitives import draw_lock_icon
from patch_browser.geometry import Rect
from patch_browser.scroll_widgets import ContentScrollArea, draw_vertical_scroll_edge_hints
from patch_browser.touch_keyboard import TouchKeyboardLayout, draw_touch_keyboard, wifi_password_char_visible
from patch_browser.touch_ui_constants import (
    LONG_PRESS_S,
    SETTINGS_ROW_GAP,
    SETTINGS_ROW_H,
    TAP_MOVE_THRESHOLD_PX,
)
from patch_browser.touch_ui_enums import Screen
from patch_browser.wifi_manager import (
    WifiNetwork,
    connect_failure_needs_password,
    connect_wifi,
    forget_wifi,
    scan_wifi,
    wifi_settings_row_label,
)


WIFI_VIEW_LIST = "list"
WIFI_VIEW_PASSWORD = "password"
WIFI_VIEW_FORGET = "forget"
WIFI_KEY_FLASH_S = 0.15
# Settings-row status cache: refreshed off the frame loop, only when Settings
# opens and after a connect/forget. No timer.
WIFI_LABEL_PENDING = "Wi‑Fi — checking…"
WIFI_LABEL_UNAVAILABLE = "Wi‑Fi — unavailable"


def _wifi_password_char_visible(ch: str) -> str:
    return wifi_password_char_visible(ch)


class TouchBrowserWifiModalMixin:
    """Mixin — expects TouchPatchBrowser host attributes."""

    def wifi_settings_row_label(self) -> str:
        """Cached Settings-row label. Never runs nmcli, never starts a refresh.

        Refreshes are event-driven: `_refresh_wifi_label` runs when the Settings
        panel opens and after a connect or forget, never on a timer.
        """
        return getattr(self, "_wifi_label_cache", WIFI_LABEL_PENDING)

    def _refresh_wifi_label(self) -> None:
        if getattr(self, "_wifi_label_inflight", False):
            self._wifi_label_rerun = True  # one more read once this one lands
            return
        self._wifi_label_inflight = True
        if not hasattr(self, "_wifi_label_queue"):
            self._wifi_label_queue: queue.SimpleQueue[str] = queue.SimpleQueue()
        result_queue = self._wifi_label_queue

        def _worker() -> None:
            try:
                label = wifi_settings_row_label()
            except Exception:  # noqa: BLE001 - a status read must never kill the UI
                label = WIFI_LABEL_UNAVAILABLE
            result_queue.put(label)

        threading.Thread(target=_worker, daemon=True, name="WifiLabel").start()

    def _poll_wifi_label(self) -> None:
        result_queue = getattr(self, "_wifi_label_queue", None)
        if result_queue is None:
            return
        try:
            label = result_queue.get_nowait()
        except queue.Empty:
            return
        self._wifi_label_inflight = False
        if getattr(self, "_wifi_label_rerun", False):
            self._wifi_label_rerun = False
            self._refresh_wifi_label()
        changed = label != getattr(self, "_wifi_label_cache", None)
        self._wifi_label_cache = label
        if changed and self.screen_state == Screen.SETTINGS:
            self._layout_settings_content()

    def _open_wifi_modal(self) -> None:
        if getattr(self, "_wifi_busy", False):
            return
        self._wifi_view = WIFI_VIEW_LIST
        self._wifi_networks: list[WifiNetwork] = []
        self._wifi_scan_error: str | None = None
        self._wifi_selected_ssid: str | None = None
        self._wifi_selected_bssid: str | None = None
        self._wifi_selected_saved = False
        self._wifi_password = ""
        self._wifi_password_prompt = False
        self._wifi_network_rows: list[tuple[Rect, WifiNetwork]] = []
        self._wifi_scroll = ContentScrollArea(Rect(0, 0, 1, 1))
        self._wifi_scroll.reset()
        self._wifi_result_queue: queue.SimpleQueue[
            tuple[list[WifiNetwork], str | None]
        ] = queue.SimpleQueue()
        self._wifi_connect_queue: queue.SimpleQueue[tuple[bool, str]] = queue.SimpleQueue()
        self._wifi_forget_queue: queue.SimpleQueue[tuple[bool, str]] = queue.SimpleQueue()
        self._wifi_long_press_pending: dict | None = None
        self._wifi_long_press_suppress_tap = False
        self._wifi_forget_ssid: str | None = None
        self.screen_state = Screen.WIFI_MODAL
        self._wifi_busy_started = time.monotonic()
        self._start_wifi_scan()

    def _close_wifi_modal(self) -> None:
        self.screen_state = Screen.SETTINGS
        self._wifi_view = WIFI_VIEW_LIST
        self._wifi_selected_ssid = None
        self._wifi_selected_bssid = None
        self._wifi_selected_saved = False
        self._wifi_password = ""
        self._wifi_password_prompt = False
        self._wifi_forget_ssid = None
        self._cancel_wifi_long_press()

    def _cancel_wifi_long_press(self) -> None:
        self._wifi_long_press_pending = None

    def _start_wifi_scan(self) -> None:
        self._wifi_busy = True
        self._wifi_busy_hint = "Scanning Wi‑Fi…"

        def _worker() -> None:
            try:
                networks, error = scan_wifi()
            except Exception:  # noqa: BLE001
                networks, error = [], "Scan failed"
            self._wifi_result_queue.put((networks, error))

        threading.Thread(target=_worker, daemon=True, name="WifiScan").start()

    def _poll_wifi_work(self) -> None:
        self._poll_wifi_label()
        if getattr(self, "_wifi_forgetting", False):
            try:
                ok, message = self._wifi_forget_queue.get_nowait()
            except queue.Empty:
                if time.monotonic() - getattr(self, "_wifi_forget_started", 0.0) > 30.0:
                    self._finish_wifi_forget(False, "Forget timed out")
                return
            self._finish_wifi_forget(ok, message)
            return

        if getattr(self, "_wifi_connecting", False):
            try:
                ok, message = self._wifi_connect_queue.get_nowait()
            except queue.Empty:
                if time.monotonic() - self._wifi_connect_started > 50.0:
                    self._finish_wifi_connect(False, "Connect timed out")
                return
            self._finish_wifi_connect(ok, message)
            return

        if not getattr(self, "_wifi_busy", False):
            return
        try:
            networks, error = self._wifi_result_queue.get_nowait()
        except queue.Empty:
            if time.monotonic() - getattr(self, "_wifi_busy_started", time.monotonic()) > 30.0:
                self._wifi_busy = False
                self._wifi_scan_error = "Scan timed out"
                self._layout_settings_content()
            return
        self._wifi_busy = False
        self._wifi_networks = networks
        self._wifi_scan_error = error
        self._layout_settings_content()

    def _finish_wifi_connect(self, ok: bool, message: str) -> None:
        self._wifi_connecting = False
        self._wifi_busy = False
        self._refresh_wifi_label()
        if ok:
            self._toast(message, 3.0)
            self._close_wifi_modal()
            self._layout_settings_content()
            self._layout()
        else:
            self._toast(f"Wi‑Fi: {message}", 4.0)
            if (
                connect_failure_needs_password(message)
                and getattr(self, "_wifi_selected_ssid", None)
            ):
                self._wifi_password_prompt = True
                self._wifi_password = ""
                self._wifi_view = WIFI_VIEW_PASSWORD
                self._layout_settings_content()

    def _open_wifi_forget_confirm(self, ssid: str) -> None:
        self._wifi_forget_ssid = ssid
        self._wifi_view = WIFI_VIEW_FORGET
        self._touch_press.clear()

    def _begin_wifi_forget(self, ssid: str) -> None:
        self._wifi_forgetting = True
        self._wifi_forget_started = time.monotonic()
        self._wifi_busy = True
        self._wifi_busy_hint = f"Forgetting {ssid}…"

        def _worker() -> None:
            try:
                ok, message = forget_wifi(ssid)
            except Exception:  # noqa: BLE001
                ok, message = False, "Could not forget network"
            self._wifi_forget_queue.put((ok, message))

        threading.Thread(target=_worker, daemon=True, name="WifiForget").start()

    def _finish_wifi_forget(self, ok: bool, message: str) -> None:
        self._wifi_forgetting = False
        self._wifi_busy = False
        self._wifi_view = WIFI_VIEW_LIST
        self._wifi_forget_ssid = None
        self._refresh_wifi_label()
        if ok:
            self._toast(message, 3.0)
            self._wifi_busy_started = time.monotonic()
            self._start_wifi_scan()
        else:
            self._toast(f"Wi‑Fi: {message}", 4.0)
        self._layout_settings_content()

    def _tick_wifi_long_press(self) -> None:
        if getattr(self, "_wifi_view", WIFI_VIEW_LIST) != WIFI_VIEW_LIST:
            return
        if getattr(self, "_wifi_busy", False):
            self._cancel_wifi_long_press()
            return
        pending = getattr(self, "_wifi_long_press_pending", None)
        if pending is None:
            return
        scroll_vp = getattr(self, "_wifi_scroll", None)
        if scroll_vp is not None and scroll_vp.scroll_gesture_active:
            self._cancel_wifi_long_press()
            return
        index = pending.get("index")
        if index is None or index < 0 or index >= len(self._wifi_networks):
            self._cancel_wifi_long_press()
            return
        network = self._wifi_networks[index]
        if not network.saved:
            self._cancel_wifi_long_press()
            return
        if time.time() - pending["started"] >= LONG_PRESS_S:
            self._wifi_long_press_suppress_tap = True
            self._open_wifi_forget_confirm(network.ssid)
            self._cancel_wifi_long_press()

    def _wifi_row_long_press_progress(self, index: int) -> float:
        pending = getattr(self, "_wifi_long_press_pending", None)
        if pending is None or pending.get("index") != index:
            return 0.0
        return min(1.0, (time.time() - pending["started"]) / LONG_PRESS_S)

    def _begin_wifi_connect(
        self,
        ssid: str,
        password: str | None,
        *,
        bssid: str | None = None,
    ) -> None:
        self._wifi_connecting = True
        self._wifi_connect_started = time.monotonic()
        self._wifi_busy = True
        self._wifi_busy_hint = f"Connecting to {ssid}…"

        def _worker() -> None:
            try:
                ok, message = connect_wifi(ssid, password, bssid=bssid)
            except Exception:  # noqa: BLE001
                ok, message = False, "Connect failed"
            self._wifi_connect_queue.put((ok, message))

        threading.Thread(target=_worker, daemon=True, name="WifiConnect").start()

    def _select_wifi_network(self, network: WifiNetwork) -> None:
        if network.in_use:
            self._close_wifi_modal()
            return
        self._wifi_selected_ssid = network.ssid
        self._wifi_selected_bssid = network.bssid
        self._wifi_selected_saved = network.saved
        self._wifi_password = ""
        if network.secured and network.saved:
            self._wifi_password_prompt = False
            self._begin_wifi_connect(network.ssid, None, bssid=network.bssid)
            return
        if network.secured:
            self._wifi_password_prompt = True
            self._touch_press.clear()
            self._wifi_view = WIFI_VIEW_PASSWORD
            return
        self._begin_wifi_connect(network.ssid, None, bssid=network.bssid)

    def _submit_wifi_password(self) -> None:
        ssid = self._wifi_selected_ssid
        if not ssid:
            return
        if not self._wifi_password:
            if getattr(self, "_wifi_selected_saved", False):
                self._begin_wifi_connect(ssid, None, bssid=self._wifi_selected_bssid)
                return
            self._toast("Enter the network password", 2.0)
            return
        self._begin_wifi_connect(ssid, self._wifi_password, bssid=self._wifi_selected_bssid)

    def _wifi_append_password(self, text: str) -> None:
        if len(self._wifi_password) >= 63:
            return
        self._wifi_password += text

    def _wifi_backspace_password(self) -> None:
        self._wifi_password = self._wifi_password[:-1]

    def _draw_wifi_password_field(self, inner_x: int, y: int, inner_w: int) -> None:
        field_h = 40
        pygame.draw.rect(self.screen, self.theme.surface_alt, (inner_x, y, inner_w, field_h), border_radius=8)
        pad_x = inner_x + 12
        text_y = y + 8
        password = self._wifi_password
        if not password:
            placeholder = self.font_md.render("Password", True, self.theme.muted)
            self.screen.blit(placeholder, (pad_x, text_y))
            return
        if len(password) == 1:
            visible = _wifi_password_char_visible(password)
            last_surf = self.font_md.render(visible, True, self.theme.accent)
            self.screen.blit(last_surf, (pad_x, text_y))
            return
        masked = "•" * (len(password) - 1)
        visible = _wifi_password_char_visible(password[-1])
        masked_surf = self.font_md.render(masked, True, self.theme.text)
        last_surf = self.font_md.render(visible, True, self.theme.accent)
        self.screen.blit(masked_surf, (pad_x, text_y))
        self.screen.blit(last_surf, (pad_x + masked_surf.get_width(), text_y))

    def _draw_wifi_modal(self) -> None:
        view = getattr(self, "_wifi_view", WIFI_VIEW_LIST)
        if view == WIFI_VIEW_PASSWORD:
            self._draw_wifi_password_modal()
        elif view == WIFI_VIEW_FORGET:
            self._draw_wifi_forget_modal()
        else:
            self._draw_wifi_list_modal()

    def _draw_wifi_busy_overlay(self) -> None:
        if not getattr(self, "_wifi_busy", False) and not getattr(self, "_wifi_connecting", False):
            return
        self._draw_modal_backdrop(legacy_alpha=120)
        hint = getattr(self, "_wifi_busy_hint", "Working…")
        surf = self.font_md.render(hint, True, self.theme.text)
        self.screen.blit(surf, ((self.width - surf.get_width()) // 2, self.height // 2 - 12))

    def _wifi_pressed(self, suffix: str) -> bool:
        return self._pressed(f"wifi:{suffix}")

    def _wifi_active_key(self) -> str | None:
        active = self._touch_press.active_id
        if active and active.startswith("wifi:"):
            return active.split(":", 1)[1]
        if time.monotonic() < getattr(self, "_wifi_key_flash_until", 0.0):
            return getattr(self, "_wifi_key_flash_key", None)
        return None

    def _draw_wifi_list_modal(self) -> None:
        self._draw_modal_backdrop(legacy_alpha=150)
        panel_w = min(560, self.width - 32)
        panel_h = min(420, self.height - 24)
        panel = Rect((self.width - panel_w) // 2, (self.height - panel_h) // 2, panel_w, panel_h)
        self._draw_modal_shell(panel, border_radius=16)

        inner_x = panel.x + 20
        inner_w = panel.w - 40
        y = panel.y + 18
        self.screen.blit(self.font_md.render("Wi‑Fi networks", True, self.theme.text), (inner_x, y))

        refresh_rect = Rect(panel.right - 20 - 96, panel.y + 14, 96, 36)
        self._wifi_refresh_rect = refresh_rect
        self._draw_button(refresh_rect, "Refresh", small=True, pressed=self._wifi_pressed("refresh"))

        list_top = y + self.font_md.get_height() + 4
        hint = self.font_sm.render("Hold saved (*) to forget", True, self.theme.muted)
        self.screen.blit(hint, (inner_x, list_top))
        list_top += hint.get_height() + 8
        footer_h = SETTINGS_ROW_H + 16
        list_h = panel.bottom - footer_h - list_top
        scroll_vp = Rect(inner_x, list_top, inner_w, max(80, list_h))
        self._wifi_scroll.viewport = scroll_vp
        self._wifi_scroll.content_height = self._layout_wifi_network_rows(inner_x, list_top, inner_w)

        clip = self.screen.get_clip()
        self.screen.set_clip(scroll_vp.pygame_rect)
        scroll = int(self._wifi_scroll.scroll_pixels)
        if self._wifi_scan_error:
            msg = self.font_sm.render(self._wifi_scan_error, True, self.theme.danger)
            self.screen.blit(msg, (inner_x, list_top + 8 - scroll))
        elif not self._wifi_networks and not getattr(self, "_wifi_busy", False):
            msg = self.font_sm.render("No networks found — try Refresh", True, self.theme.muted)
            self.screen.blit(msg, (inner_x, list_top + 8 - scroll))
        else:
            for index, (rect, network) in enumerate(self._wifi_network_rows):
                screen_rect = Rect(rect.x, rect.y - scroll, rect.w, rect.h)
                if screen_rect.bottom < scroll_vp.y or screen_rect.y > scroll_vp.bottom:
                    continue
                progress = self._wifi_row_long_press_progress(index)
                self._draw_wifi_network_row(
                    screen_rect,
                    network,
                    pressed=self._wifi_pressed(f"net:{index}"),
                    long_press_progress=progress,
                )
        self.screen.set_clip(clip)

        draw_vertical_scroll_edge_hints(
            self.screen,
            scroll_vp,
            self._wifi_scroll,
            self.theme,
        )

        cancel_rect = Rect(inner_x, panel.bottom - footer_h + 4, inner_w, SETTINGS_ROW_H)
        self._wifi_cancel_rect = cancel_rect
        self._draw_button(cancel_rect, "Cancel", pressed=self._wifi_pressed("cancel"))

    def _layout_wifi_network_rows(self, inner_x: int, list_top: int, inner_w: int) -> int:
        self._wifi_network_rows = []
        y = list_top
        for network in getattr(self, "_wifi_networks", []):
            rect = Rect(inner_x, y, inner_w, SETTINGS_ROW_H)
            self._wifi_network_rows.append((rect, network))
            y += SETTINGS_ROW_H + SETTINGS_ROW_GAP
        return max(0, y - list_top)

    def _draw_wifi_network_row(
        self,
        rect: Rect,
        network: WifiNetwork,
        *,
        pressed: bool = False,
        long_press_progress: float = 0.0,
    ) -> None:
        if pressed:
            bg = self.theme.accent
            text_color = self.theme.bg
        elif network.in_use:
            bg = self.theme.surface_alt
            text_color = self.theme.accent
        else:
            bg = self.theme.surface_alt
            text_color = self.theme.text
        pygame.draw.rect(self.screen, bg, rect.pygame_rect, border_radius=10)
        if network.in_use and not pressed:
            pygame.draw.rect(self.screen, self.theme.accent, rect.pygame_rect, width=2, border_radius=10)
        label = network.ssid
        if network.saved:
            label += "  *"
        text = self.font_md.render(label, True, text_color)
        text_x = rect.x + 14
        text_y = rect.y + (rect.h - text.get_height()) // 2
        self.screen.blit(text, (text_x, text_y))
        if network.secured:
            lock_x = text_x + text.get_width() + 6
            lock_rect = Rect(lock_x, rect.y + (rect.h - 16) // 2, 14, 16)
            draw_lock_icon(self.screen, lock_rect, self.theme.muted)
        suffix_surf = self.font_sm.render(f"{network.signal}%", True, self.theme.muted)
        self.screen.blit(
            suffix_surf,
            (rect.right - suffix_surf.get_width() - 14, rect.y + (rect.h - suffix_surf.get_height()) // 2),
        )
        if long_press_progress > 0:
            bar_h = 3
            bar_w = max(4, int(rect.w * long_press_progress))
            pygame.draw.rect(
                self.screen,
                self.theme.accent,
                (rect.x, rect.bottom - bar_h - 2, bar_w, bar_h),
                border_radius=2,
            )

    def _draw_wifi_forget_modal(self) -> None:
        self._draw_modal_backdrop(legacy_alpha=150)
        panel_w = min(420, self.width - 48)
        panel_h = 180
        panel = Rect((self.width - panel_w) // 2, (self.height - panel_h) // 2, panel_w, panel_h)
        self._draw_modal_shell(panel, border_radius=16)

        inner_x = panel.x + 24
        inner_w = panel.w - 48
        ssid = getattr(self, "_wifi_forget_ssid", None) or "Network"
        y = panel.y + 20
        self.screen.blit(self.font_md.render("Forget network?", True, self.theme.text), (inner_x, y))
        y += self.font_md.get_height() + 8
        body = self.font_sm.render(f"Remove saved profile for {ssid}", True, self.theme.muted)
        self.screen.blit(body, (inner_x, y))

        btn_h = 48
        btn_gap = 12
        btn_w = (inner_w - btn_gap) // 2
        btn_y = panel.bottom - 20 - btn_h
        self._wifi_forget_cancel_rect = Rect(inner_x, btn_y, btn_w, btn_h)
        self._wifi_forget_confirm_rect = Rect(inner_x + btn_w + btn_gap, btn_y, btn_w, btn_h)
        self._draw_button(
            self._wifi_forget_cancel_rect,
            "Cancel",
            pressed=self._wifi_pressed("forget:cancel"),
        )
        self._draw_button(
            self._wifi_forget_confirm_rect,
            "Forget",
            danger=True,
            pressed=self._wifi_pressed("forget:confirm"),
        )

    def _draw_wifi_password_modal(self) -> None:
        self._draw_modal_backdrop(legacy_alpha=150)
        panel_w = min(560, self.width - 24)
        panel_h = min(self.height - 16, 464)  # six rows of 40 px keys
        panel = Rect((self.width - panel_w) // 2, (self.height - panel_h) // 2, panel_w, panel_h)
        self._draw_modal_shell(panel, border_radius=16)

        inner_x = panel.x + 16
        inner_w = panel.w - 32
        ssid = self._wifi_selected_ssid or "Network"
        y = panel.y + 14
        self.screen.blit(self.font_md.render(ssid, True, self.theme.text), (inner_x, y))
        if getattr(self, "_wifi_password_prompt", False):
            y += self.font_md.get_height() + 2
            hint = self.font_sm.render("Enter the network password", True, self.theme.muted)
            self.screen.blit(hint, (inner_x, y))
        y += self.font_md.get_height() + 8

        self._draw_wifi_password_field(inner_x, y, inner_w)
        y += 48

        btn_h = 44
        btn_gap = 10
        btn_w = (inner_w - btn_gap) // 2
        btn_y = panel.bottom - 16 - btn_h
        self._wifi_password_back_rect = Rect(inner_x, btn_y, btn_w, btn_h)
        self._wifi_password_connect_rect = Rect(inner_x + btn_w + btn_gap, btn_y, btn_w, btn_h)
        pressed_key = self._wifi_active_key()
        self._draw_button(
            self._wifi_password_back_rect,
            "Back",
            pressed=pressed_key == "back",
        )
        self._draw_button(
            self._wifi_password_connect_rect,
            "Connect",
            accent=True,
            pressed=pressed_key == "connect",
        )

        keyboard_panel = Rect(inner_x, y, inner_w, btn_y - y - 8)
        self._wifi_keyboard = TouchKeyboardLayout(keyboard_panel)
        draw_touch_keyboard(
            self._wifi_keyboard,
            draw_button=self._draw_button,
            pressed_key=pressed_key,
        )

    def _wifi_list_hit_at(self, pos: tuple[int, int]) -> str | None:
        refresh = getattr(self, "_wifi_refresh_rect", None)
        if refresh is not None and refresh.contains(*pos):
            return "refresh"
        cancel = getattr(self, "_wifi_cancel_rect", None)
        if cancel is not None and cancel.contains(*pos):
            return "cancel"
        scroll_vp = getattr(self, "_wifi_scroll", None)
        if scroll_vp is None or not scroll_vp.viewport.contains(*pos):
            return None
        scroll = int(scroll_vp.scroll_pixels)
        for index, (rect, _network) in enumerate(getattr(self, "_wifi_network_rows", [])):
            screen_rect = Rect(rect.x, rect.y - scroll, rect.w, rect.h)
            if screen_rect.contains(*pos):
                return f"net:{index}"
        return None

    def _wifi_forget_hit_at(self, pos: tuple[int, int]) -> str | None:
        cancel = getattr(self, "_wifi_forget_cancel_rect", None)
        if cancel is not None and cancel.contains(*pos):
            return "forget:cancel"
        confirm = getattr(self, "_wifi_forget_confirm_rect", None)
        if confirm is not None and confirm.contains(*pos):
            return "forget:confirm"
        return None

    def _wifi_password_hit_at(self, pos: tuple[int, int]) -> str | None:
        back = getattr(self, "_wifi_password_back_rect", None)
        if back is not None and back.contains(*pos):
            return "back"
        connect = getattr(self, "_wifi_password_connect_rect", None)
        if connect is not None and connect.contains(*pos):
            return "connect"
        keyboard = getattr(self, "_wifi_keyboard", None)
        if keyboard is not None:
            key = keyboard.hit(pos)
            if key is not None:
                return f"key:{key}"
        return None

    def _handle_wifi_modal_pointer_down(self, pos: tuple[int, int]) -> None:
        self._clear_modal_pointer()
        view = getattr(self, "_wifi_view", WIFI_VIEW_LIST)
        if view == WIFI_VIEW_FORGET:
            hit = self._wifi_forget_hit_at(pos)
            if hit == "forget:cancel":
                self._modal_press_hit(pos, "wifi:forget:cancel")
            elif hit == "forget:confirm":
                self._modal_press_hit(pos, "wifi:forget:confirm")
            return
        if view == WIFI_VIEW_PASSWORD:
            hit = self._wifi_password_hit_at(pos)
            if hit == "back":
                self._modal_press_hit(pos, "wifi:back")
            elif hit == "connect":
                self._modal_press_hit(pos, "wifi:connect")
            elif hit is not None and hit.startswith("key:"):
                self._modal_press_hit(pos, f"wifi:{hit.split(':', 1)[1]}")
            return

        hit = self._wifi_list_hit_at(pos)
        if hit is not None:
            if hit.startswith("net:"):
                try:
                    index = int(hit.split(":", 1)[1])
                except ValueError:
                    index = -1
                if (
                    0 <= index < len(self._wifi_networks)
                    and self._wifi_networks[index].saved
                ):
                    self._wifi_long_press_pending = {
                        "started": time.time(),
                        "origin": pos,
                        "index": index,
                    }
            self._modal_press_hit(
                pos,
                f"wifi:{hit}",
                delayed=self._scroll_delays_press(getattr(self, "_wifi_scroll", None), pos),
            )
        scroll_vp = getattr(self, "_wifi_scroll", None)
        if scroll_vp is not None and scroll_vp.viewport.contains(*pos):
            scroll_vp.pointer_down(pos)

    def _handle_wifi_modal_pointer_move(self, pos: tuple[int, int]) -> None:
        view = getattr(self, "_wifi_view", WIFI_VIEW_LIST)
        if view != WIFI_VIEW_LIST:
            return
        pending = getattr(self, "_wifi_long_press_pending", None)
        if pending is not None:
            if self._pointer_move_distance(pending["origin"], pos) > TAP_MOVE_THRESHOLD_PX:
                self._cancel_wifi_long_press()
        scroll_vp = getattr(self, "_wifi_scroll", None)
        if scroll_vp is not None:
            scroll_vp.pointer_move(pos)
            if scroll_vp.scroll_gesture_active:
                self._touch_press.cancel()
                self._cancel_wifi_long_press()

    def _handle_wifi_modal_pointer_up(self, pos: tuple[int, int]) -> None:
        try:
            view = getattr(self, "_wifi_view", WIFI_VIEW_LIST)
            if getattr(self, "_wifi_long_press_suppress_tap", False):
                self._wifi_long_press_suppress_tap = False
                self._cancel_wifi_long_press()
                self._clear_modal_pointer()
                return
            scroll_vp = getattr(self, "_wifi_scroll", None)
            scrolled = scroll_vp.pointer_up(pos) if scroll_vp is not None else False
            if scrolled:
                self._cancel_wifi_long_press()
                self._clear_modal_pointer()
                return
            if self._pointer_move_distance(self._modal_pointer_down_pos, pos) > TAP_MOVE_THRESHOLD_PX:
                self._cancel_wifi_long_press()
                self._clear_modal_pointer()
                return

            hit = self._modal_pending_key
            if hit is None and view == WIFI_VIEW_LIST:
                list_hit = self._wifi_list_hit_at(pos)
                hit = f"wifi:{list_hit}" if list_hit else None
            self._cancel_wifi_long_press()
            self._touch_press.release()
            self._clear_modal_pointer()
            if hit == "wifi:forget:cancel":
                self._wifi_view = WIFI_VIEW_LIST
                self._wifi_forget_ssid = None
                return
            if hit == "wifi:forget:confirm":
                ssid = getattr(self, "_wifi_forget_ssid", None)
                if ssid and not getattr(self, "_wifi_busy", False):
                    self._begin_wifi_forget(ssid)
                return
            if hit == "wifi:cancel":
                self._close_wifi_modal()
                return
            if hit == "wifi:refresh" and not getattr(self, "_wifi_busy", False):
                self._wifi_busy_started = time.monotonic()
                self._start_wifi_scan()
                return
            if hit and hit.startswith("wifi:net:"):
                try:
                    index = int(hit.split(":", 2)[2])
                except ValueError:
                    return
                if 0 <= index < len(self._wifi_networks):
                    self._select_wifi_network(self._wifi_networks[index])
                return
            if hit == "wifi:back":
                self._wifi_key_flash_key = "back"
                self._wifi_key_flash_until = time.monotonic() + WIFI_KEY_FLASH_S
                self._wifi_view = WIFI_VIEW_LIST
                self._wifi_selected_ssid = None
                self._wifi_selected_bssid = None
                self._wifi_password = ""
                self._wifi_password_prompt = False
                return
            if hit == "wifi:connect":
                self._wifi_key_flash_key = "connect"
                self._wifi_key_flash_until = time.monotonic() + WIFI_KEY_FLASH_S
                self._submit_wifi_password()
                return
            if hit and hit.startswith("wifi:") and hit not in (
                "wifi:back",
                "wifi:connect",
                "wifi:cancel",
                "wifi:refresh",
            ) and not hit.startswith("wifi:net:"):
                key = hit.split(":", 1)[1]
                self._wifi_key_flash_key = key
                self._wifi_key_flash_until = time.monotonic() + WIFI_KEY_FLASH_S
                if key == "backspace":
                    self._wifi_backspace_password()
                else:
                    self._wifi_append_password(key)
        finally:
            pass
