"""Touch patch browser — evdev mixin."""

from __future__ import annotations

import queue
import time

import pygame

from patch_browser.touch_evdev import TouchEvdevBridge, evdev_bridge_enabled
from patch_browser.touch_ui_enums import LeftNavMode, Screen


class TouchBrowserEvdevMixin:
    """Mixin — expects TouchPatchBrowser host attributes."""

    def _start_evdev_touch_bridge(self) -> None:
        if not evdev_bridge_enabled():
            return

        self._touch_browse_capture = False

        def enqueue(kind: str, pos: tuple[int, int]) -> None:
            # Stamped here, in the reader thread, when the report arrived: the
            # loop drains a frame at a time, and the lift rule needs the
            # report's own time (lift_rollback).
            self._evdev_touch_queue.put((kind, pos, time.monotonic()))

        bridge = TouchEvdevBridge(
            self.width,
            self.height,
            on_down=lambda pos: enqueue("down", pos),
            on_up=lambda pos: enqueue("up", pos),
            on_motion=lambda pos: enqueue("motion", pos),
        )
        if bridge.start():
            self._evdev_bridge = bridge
    def _drain_evdev_touch_queue(self) -> bool:
        """Handle every queued touch report. True when there was one (the
        frame handled input, so the loop stays at the active frame rate)."""
        touched = False
        while True:
            try:
                item = self._evdev_touch_queue.get_nowait()
            except queue.Empty:
                return touched
            touched = True
            kind, pos = item[0], item[1]
            # The report's own time while it is handled (an unstamped item is
            # handled at its drain time).
            self._touch_report_t = item[2] if len(item) > 2 else time.monotonic()
            try:
                if kind == "down":
                    self._finish_stale_drags()  # a press with no up before it (a dropped release)
                if self._vol_popover_intercept(kind, pos):
                    continue
                if self._patch_view_up():
                    self._handle_evdev_browser_touch(kind, pos)
                else:
                    self._inject_evdev_pointer_event(kind, pos)
            finally:
                self._touch_report_t = None
    def _inject_evdev_pointer_event(self, kind: str, pos: tuple[int, int]) -> None:
        if kind == "down":
            event = pygame.event.Event(pygame.MOUSEBUTTONDOWN, {"pos": pos, "button": 1})
        elif kind == "up":
            event = pygame.event.Event(pygame.MOUSEBUTTONUP, {"pos": pos, "button": 1})
        else:
            event = pygame.event.Event(
                pygame.MOUSEMOTION,
                {"pos": pos, "rel": (0, 0), "buttons": (1, 0, 0)},
            )
        self._handle_event(event)
    def _handle_evdev_browser_touch(self, kind: str, pos: tuple[int, int]) -> None:
        if self._toast_action_touch(kind, pos):
            return
        if kind == "down":
            self._note_press_origin(pos)
            self._engine_slot_pointer_down(pos)
            self._touch_list_capture = False
            self._touch_browse_capture = False
            self._az_rail_capture = False
            self._jump_strip_capture = False
            if self._handle_az_rail_touch("down", pos):
                return
            if self._handle_jump_strip_touch("down", pos):
                return
            if self._normalize_toggle_shown() and self.normalize_btn.contains(*pos):
                self._pending_norm_toggle = True
                return
            if self.detail_patch and self.favorites_btn.contains(*pos):
                self._pending_favorites_toggle = True
                return
            if self.detail_patch and self._mod_wheel_switch_hit(pos):
                self._pending_mod_wheel_toggle = True
                return
            if self._handle_browse_pointer_down(pos):
                self._touch_browse_capture = True
                return
            if not self.left_nav_collapsed and self.nav_list.rect.contains(*pos):
                self._context_nav_pointer_down(pos)
                if self.nav_list.pointer_down(pos):
                    self._touch_list_capture = True
            elif self.left_nav_mode != LeftNavMode.ALL_PATCHES:
                self._handle_mixer_down(pos)
        elif kind == "motion":
            self._engine_slot_pointer_move(pos)
            if self._handle_az_rail_touch("motion", pos):
                return
            if self._handle_jump_strip_touch("motion", pos):
                return
            if self._touch_browse_capture or self._browse_gesture_active():
                self._handle_browse_pointer_move(pos)
            elif self._long_press_pending is not None:
                self._context_nav_pointer_move(pos)
                if self._touch_list_capture or self.nav_list.is_dragging():
                    self.nav_list.pointer_move(pos)
            elif self._touch_list_capture or self.nav_list.is_dragging():
                self.nav_list.pointer_move(pos)
            elif self.left_nav_mode != LeftNavMode.ALL_PATCHES:
                self._handle_mixer_motion(pos)
        elif kind == "up":
            self._engine_slot_pointer_up()
            was_mixer = self._dragging_mixer_id is not None or self._mixer_press_taken
            self._mixer_press_taken = False
            self._octave_stepper_up(pos)
            if was_mixer:
                if self._mixer_drag_moved:
                    self._mixer_last_tap_id = None
                self._persist_mixer_drag()
            self._dragging_mixer_id = None
            self._mixer_drag_origin = None
            self._mixer_drag_moved = False

            if getattr(self, "_pending_norm_toggle", False):
                self._pending_norm_toggle = False
                self._toggle_normalization()
                self._touch_list_capture = False
                return
            if getattr(self, "_pending_favorites_toggle", False):
                self._pending_favorites_toggle = False
                self._toggle_favorites()
                self._touch_list_capture = False
                return
            if getattr(self, "_pending_mod_wheel_toggle", False):
                self._pending_mod_wheel_toggle = False
                self._toggle_mod_wheel_target()
                self._touch_list_capture = False
                return

            if self._handle_az_rail_touch("up", pos):
                self._touch_list_capture = False
                self._touch_browse_capture = False
                return
            if self._handle_jump_strip_touch("up", pos):
                self._touch_list_capture = False
                self._touch_browse_capture = False
                return

            if self._touch_browse_capture or self._browse_gesture_active():
                self._handle_browse_pointer_up(pos)
                self._touch_list_capture = False
                self._touch_browse_capture = False
                if self._patch_view_up() and self._try_looper_list_tap_at(pos):
                    return
                return

            if self.screen_state == Screen.CONTEXT_MENU:
                self._handle_context_menu_pointer_up(pos)
                self._touch_list_capture = False
                self._touch_browse_capture = False
                return

            list_gesture = self._touch_list_capture or self.nav_list.is_dragging()
            if not self.left_nav_collapsed and list_gesture:
                self._cancel_long_press()
                idx = self.nav_list.pointer_up(pos)
                if idx is not None and self._patch_view_up():
                    self._select_nav_index(idx)
            elif not was_mixer:
                self._browser_release(pos)
            self._touch_list_capture = False
            self._az_rail_capture = False
