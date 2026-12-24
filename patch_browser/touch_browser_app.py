#!/usr/bin/env python3
"""Touch patch browser application orchestrator."""

from __future__ import annotations

import os
import queue
import signal
import sys
import threading
import time

try:
    import pygame
except ImportError as exc:
    print("FATAL: pygame is required for the touch patch browser.")
    print("On the Pi: sudo apt install python3-pygame")
    print("Or: pip3 install pygame")
    raise SystemExit(1) from exc

from patch_browser.shutdown_trace import log_shutdown_event
from patch_browser.backlight import BacklightController
from patch_browser.geometry import Rect
from patch_browser.mixer import MixerChannel
from patch_browser.fx_policy import FxPolicy
from patch_browser.patch_loader import PatchLoader, UdpStageSender
from patch_browser.patch_scanner import FAVORITES_NAME, SURGE_PATCH_DIRS, PatchScanner, favorites_display_name
from patch_browser.scroll_widgets import ContentScrollArea, ScrollList
from patch_browser.looper_clock_monitor import LooperClockMonitor
from patch_browser.screen_recorder import DEFAULT_ENV_FILE, ScreenRecorder
from patch_browser.surge_cpu_monitor import SurgeCpuMonitor
from patch_browser.font_cache import CachedFont
from patch_browser.frame_pacing import frame_rate_for
from patch_browser.surge_peak_monitor import SurgePeakMonitor, peak_meter_enabled
from patch_browser.surge_monitor import SurgeMonitor
from patch_browser.touch_evdev import TouchEvdevBridge, evdev_bridge_enabled
from patch_browser.touch_browser_browse import TouchBrowserBrowseMixin
from patch_browser.touch_browser_looper_songs import TouchBrowserLooperSongsMixin
from patch_browser.touch_browser_context import TouchBrowserContextMixin
from patch_browser.touch_browser_draw import TouchBrowserDrawMixin
from patch_browser.touch_browser_evdev import TouchBrowserEvdevMixin
from patch_browser.touch_browser_input import TouchBrowserInputMixin
from patch_browser.touch_browser_layout import TouchBrowserLayoutMixin
from patch_browser.touch_browser_nav import TouchBrowserNavMixin
from patch_browser.touch_browser_hold import TouchBrowserHoldMixin
from patch_browser.touch_browser_instruments import TouchBrowserInstrumentsMixin
from patch_browser.touch_browser_touch import TouchBrowserTouchMixin
from patch_browser.touch_browser_mixer import TouchBrowserMixerMixin
from patch_browser.touch_browser_normalization import TouchBrowserNormalizationMixin
from patch_browser.touch_browser_patches import TouchBrowserPatchesMixin
from patch_browser.touch_browser_prefs import TouchBrowserPrefsMixin
from patch_browser.touch_browser_brightness_modal import TouchBrowserBrightnessModalMixin
from patch_browser.touch_browser_fx_effect_modal import TouchBrowserFxEffectModalMixin
from patch_browser.touch_browser_settings import TouchBrowserSettingsMixin
from patch_browser.touch_browser_terminal import TerminalMixin
from patch_browser.touch_browser_audio_profile_modal import TouchBrowserAudioProfileModalMixin
from patch_browser.touch_browser_audio_output_modal import TouchBrowserAudioOutputModalMixin
from patch_browser.touch_browser_surge_audio_modal import TouchBrowserSurgeAudioModalMixin
from patch_browser.touch_browser_midi_routing_modal import TouchBrowserMidiRoutingModalMixin
from patch_browser.touch_browser_engine_slots import TouchBrowserEngineSlotsMixin
from patch_browser.rack_home import RackHomeMixin
from patch_browser.touch_browser_rack import TouchBrowserRackMixin
from patch_browser.touch_browser_rack_scenes import TouchBrowserRackScenesMixin
from patch_browser.touch_browser_octave import TouchBrowserOctaveMixin
from patch_browser.touch_browser_slot_confirm import TouchBrowserSlotConfirmMixin
from patch_browser.touch_browser_vol_chip import TouchBrowserVolChipMixin
from patch_browser.touch_browser_midi_sync_modal import TouchBrowserMidiSyncModalMixin
from patch_browser.touch_browser_wifi_modal import TouchBrowserWifiModalMixin
from patch_browser.touch_ui_constants import TAP_MOVE_THRESHOLD_PX
from patch_browser.touch_ui_enums import CalibrateMode, LeftNavMode, Screen
from patch_browser.dsi_splash import (
    BOOT_MIN_SECONDS,
    BOOT_SETTLE_SECONDS,
    SplashMode,
    acquire_browser_display,
    boot_animation_elapsed,
    clear_browser_ready_flag,
    draw_splash_frame,
    signal_browser_ready,
    show_on_panel,
    splash_on_panel,
)
from patch_browser.touch_press import TouchPressState
from patch_browser.update_ready import clear_update_ready, signal_update_ready
from patch_browser.nav_session import NavSessionsMixin
from patch_browser.ui_theme import DEFAULT_ACCENT_RGB, THEME_VIEW_COLORS, THEME_VIEW_MAIN, reload_theme_from_prefs, theme_for_mode


class TouchPatchBrowser(
    NavSessionsMixin,
    RackHomeMixin,
    TouchBrowserRackMixin,
    TouchBrowserRackScenesMixin,
    TouchBrowserOctaveMixin,
    TouchBrowserSlotConfirmMixin,
    TouchBrowserVolChipMixin,
    TerminalMixin,
    TouchBrowserEvdevMixin,
    TouchBrowserPrefsMixin,
    TouchBrowserSettingsMixin,
    TouchBrowserBrightnessModalMixin,
    TouchBrowserFxEffectModalMixin,
    TouchBrowserAudioProfileModalMixin,
    TouchBrowserAudioOutputModalMixin,
    TouchBrowserSurgeAudioModalMixin,
    TouchBrowserMidiSyncModalMixin,
    TouchBrowserMidiRoutingModalMixin,
    TouchBrowserEngineSlotsMixin,
    TouchBrowserWifiModalMixin,
    TouchBrowserLayoutMixin,
    TouchBrowserBrowseMixin,
    TouchBrowserLooperSongsMixin,
    TouchBrowserNavMixin,
    TouchBrowserInstrumentsMixin,
    TouchBrowserContextMixin,
    TouchBrowserPatchesMixin,
    TouchBrowserMixerMixin,
    TouchBrowserHoldMixin,
    TouchBrowserTouchMixin,
    TouchBrowserNormalizationMixin,
    TouchBrowserDrawMixin,
    TouchBrowserInputMixin,
):
    """Fullscreen touch patch browser."""

    def __init__(self) -> None:
        clear_browser_ready_flag()
        clear_update_ready()
        self._update_ready_signalled = False
        windowed = os.environ.get("MPE_TOUCH_WINDOWED") == "1"
        if windowed:
            pygame.init()
            pygame.display.set_caption("Pi-Surge-MPE Touch Browser")
            self.screen = pygame.display.set_mode((800, 480))
        else:
            try:
                self.screen = acquire_browser_display(keep_splash=True)
            except RuntimeError as exc:
                print(f"FATAL: cannot acquire DSI display: {exc}", file=sys.stderr)
                if pygame.get_init():
                    pygame.quit()
                raise SystemExit(1) from exc
            except Exception as exc:
                if type(exc).__name__ != "error":
                    raise
                print(f"FATAL: cannot acquire DSI display: {exc}", file=sys.stderr)
                if pygame.get_init():
                    pygame.quit()
                raise SystemExit(1) from exc
            pygame.display.set_caption("Pi-Surge-MPE Touch Browser")
        self._init_nav_sessions()
        self._init_rack_home()
        self._init_rack()
        self._init_rack_scenes()
        self._init_slot_confirm()
        self._init_vol_chip()
        self.width, self.height = self.screen.get_size()
        self._screen_recorder = ScreenRecorder.from_env()
        self._recorder_reload_requested = False
        self._recorder_stop_requested = False
        pygame.mouse.set_visible(False)
        prefs = reload_theme_from_prefs()
        self.theme_mode = prefs.theme_mode
        self.theme = theme_for_mode(self.theme_mode)
        self._theme_saved_prefs = None
        self._theme_draft_prefs = None
        self._theme_view_state = THEME_VIEW_MAIN
        self._custom_accent_colors = []
        self._picker_rgb = DEFAULT_ACCENT_RGB
        self._picker_editing_id = None
        self._picker_slider_channel = None
        self._boot_splash_started = time.monotonic()
        self._boot_splash_done = False
        self._boot_settle_started: float | None = None
        self._keep_boot_splash_moving()
        self.font_lg = self._load_font(34)
        self.font_md = self._load_font(22)
        self.font_sm = self._load_font(18)
        # Jump-strip section tags: three letters in a 40 px strip.
        self.font_xs = self._load_font(15)

        self.backlight = BacklightController()
        self.backlight.restore_saved()

        self.surge_scanner = PatchScanner(SURGE_PATCH_DIRS)
        # One policy object, shared with the loader so every patch load
        # resolves it (fx_policy.py).
        self.fx_policy = FxPolicy()
        self.loader = PatchLoader(fx_policy=self.fx_policy, stage_sender=UdpStageSender())
        self.loader.level_pins = self.level_pins  # Surge's Level pin, applied in the stage
        self.loader.slot_octaves = self.slot_octaves  # a patch swap puts Surge's Oct back to 0
        self.surge_scanner.bind_sidecar_loader(self.loader)
        self.surge_monitor = SurgeMonitor()
        self.cpu_monitor = SurgeCpuMonitor(self.surge_monitor)
        self.cpu_monitor.start()
        self.peak_monitor = SurgePeakMonitor(self.surge_monitor)
        # Opt-in (MPE_PEAK_METER=1): reads /run/mpe/meter.state from mpe-peak-meter.service.
        if peak_meter_enabled():
            self.peak_monitor.start()
        self.looper_monitor = LooperClockMonitor()
        self.looper_monitor.start()
        from patch_browser.engine_state_monitor import EngineStateMonitor

        self.engine_monitor = EngineStateMonitor()
        self.engine_monitor.start()

        self.categories: list[str] = []
        self.all_patches_flat: list[dict] = []
        self.all_patches_letter_index: dict[str, int] = {}
        self.az_rail_rect = Rect(0, 0, 0, 0)
        self.az_rail_letter_rects: list[tuple[str, Rect]] = []
        self.jump_strip_rect = Rect(0, 0, 0, 0)
        self._jump_strip_capture = False
        self._jump_strip_cell: int | None = None
        self.nav_all_btn = Rect(0, 0, 0, 0)
        self.nav_favorites_btn = Rect(0, 0, 0, 0)
        self.nav_current_btn = Rect(0, 0, 0, 0)
        self._all_patches_saved_scroll = 0.0
        self.browse_folder_index = 0
        self.browse_inner_segments: tuple[str, ...] = ()
        self.loaded_folder_index = 0
        self.loaded_inner_segments: tuple[str, ...] = ()
        self._browse_nav_entries: list[dict] = []
        self.detail_patch: dict | None = None
        self.loaded_patch_info: dict | None = None
        self.left_nav_mode = LeftNavMode.PATCHES
        self.left_nav_collapsed = False
        self.screen_state = Screen.BROWSER
        self.nav_folder_title_rect: Rect | None = None
        self._init_browse_carousel_state()
        self._init_looper_songs_state()
        self._init_instrument_filter_state()
        self._init_context_menu_state()

        self.volume_level = self._load_volume_level()
        from patch_browser.device_volume import DeviceVolume

        self.device_volume = DeviceVolume()
        # Draw-loop pacing state (see _frame_rate_for). Start "active" so the first
        # second after boot runs smooth while the UI settles.
        self._last_active_frame_at = time.monotonic()
        self.show_cpu_meter = self._load_ui_preference("show_cpu_meter", default=True)
        self.show_peak_meter = self._load_ui_preference("show_peak_meter", default=True)
        self.show_looper_hud = self._load_ui_preference("show_looper_hud", default=True)
        self.poly_governor_enabled = self._load_ui_preference("poly_governor_enabled", default=True)
        self.brightness_percent = self.backlight.get_percent()
        self.toast_message = ""
        self.toast_until = 0.0
        #: (button label, callback) offered on the toast, or None.
        self.toast_action: tuple[str, object] | None = None
        self._toast_action_down = False
        self._loader_toast_active = False
        self._loader_toast_base = ""
        self.power_action: str | None = None
        self._pending_calibrate_mode: CalibrateMode = CalibrateMode.MISSING_ONLY
        self._slider_dragging = False
        self._dragging_mixer_id: tuple[str | None, str] | None = None
        #: The press now down landed on a fader (see _handle_mixer_down);
        #: its release must not also act as a tap on what lies under it.
        self._mixer_press_taken = False
        self._mixer_levels: dict[str, float] = {}
        #: Where the fader drag took hold (lift_rollback.Grab), None between drags.
        self._mixer_grab = None
        #: Monotonic time the evdev reader stamped on the touch report now being
        #: handled; None for SDL pointer events (handled when they arrive).
        self._touch_report_t: float | None = None
        self._mixer_last_tap_id: tuple[str | None, str] | None = None
        self._mixer_last_tap_time = 0.0
        self._mixer_drag_origin: tuple[int, int] | None = None
        self._mixer_drag_moved = False
        self._pending_norm_toggle = False
        self._pending_favorites_toggle = False
        self._pending_mod_wheel_toggle = False
        self.mixer_channels: list[MixerChannel] = []
        self._scan_dirty = False
        self._pending_last_patch: dict | None = None
        self._pending_load_next = 0.0
        self._pending_load_toast = True
        self._last_known_surge_pid: int | None = None
        self._surge_was_healthy = False
        self._surge_liveness_initialized = False
        self._surge_restart_btn: Rect | None = None
        self._restart_bench_btn: Rect | None = None
        # Which action the shared confirm screen is standing in for.
        self._pending_confirm_kind: str = "calibrate"
        # #113: live shell session, or None. See touch_browser_terminal.py.
        self._terminal = None
        self._terminal_last_input = 0.0
        self._terminal_esc_armed = False
        self._term_font = None
        self._restart_bench_toast_shown = False
        # Update status files, read by mtime from the frame loop (update_status.py).
        self._update_reader = None
        self._pending_update: dict | None = None
        self._pending_key: dict | None = None
        self._settings_slide = 0.0
        self._settings_view = "root"
        self._settings_advanced_open = False
        self._settings_section_headers: list[tuple[Rect, str, bool]] = []
        self._settings_swipe_start: tuple[int, int] | None = None
        self._settings_pointer_down_pos: tuple[int, int] | None = None
        self._settings_pending_hit: str | None = None
        self._modal_pointer_down_pos: tuple[int, int] | None = None
        self._modal_pending_index: int | None = None
        self._modal_pending_key: str | None = None
        self._modal_panel_rect: Rect | None = None
        self._settings_content_scroll = ContentScrollArea(Rect(0, 0, 1, 1))
        self._theme_colors_scroll = ContentScrollArea(Rect(0, 0, 1, 1))
        self._theme_colors_scroll_capture = False
        self._touch_press = TouchPressState()
        self._settings_content_height = 0
        self._running = True
        self._scan_lock = threading.Lock()
        self._audio_profile_switching = False
        self._audio_profile_switch_target: str | None = None
        self._audio_profile_switch_started = 0.0
        self._audio_profile_result_queue: queue.SimpleQueue[tuple[bool, str]] = queue.SimpleQueue()
        self._surge_audio_switching = False
        self._surge_audio_switch_hint = ""
        self._surge_audio_switch_started = 0.0
        self._surge_audio_result_queue: queue.SimpleQueue[tuple[bool, str]] = queue.SimpleQueue()
        self._audio_switch_progress_hint = ""
        self._last_audio_switch_toast_at = 0.0
        self._midi_sync_switching = False
        self._midi_sync_switch_started = 0.0
        self._midi_sync_result_queue: queue.SimpleQueue[tuple[bool, str]] = queue.SimpleQueue()
        self._wifi_busy = False
        self._wifi_connecting = False
        self._wifi_busy_hint = ""
        self._wifi_view = "list"
        self._wifi_networks: list = []
        self._wifi_scan_error: str | None = None
        self._wifi_password = ""
        self._wifi_key_flash_key: str | None = None
        self._wifi_key_flash_until = 0.0
        self._profile_switch_reload_active = False
        self._profile_switch_sent_once = False
        self._evdev_touch_queue: queue.SimpleQueue[tuple[str, tuple[int, int], float]] = queue.SimpleQueue()
        self._evdev_bridge: TouchEvdevBridge | None = None
        self._touch_list_capture = False
        self._az_rail_capture = False
        self._az_rail_scrub_letter: str | None = None
        self._az_rail_active_letter: str | None = None
        self._az_rail_active_until = 0.0

        self._init_engine_slots()
        self._layout()
        self._bootstrap_patches()
        self._start_background_scan()
        self._wait_for_initial_scan()
        self._start_evdev_touch_bridge()

    def _load_font(self, size: int) -> pygame.font.Font:
        """Load a UI font, wrapped so identical glyph runs rasterise once, not per frame.

        The draw loop has no damage tracking, so every string on screen was being
        re-rendered 60x/second. That cost a full core, and jackd's realtime cycle waits
        on the GIL this loop holds (see font_cache module docstring).
        """
        for name in ("dejavusans", "dejavusansmono", "liberationsans", "arial"):
            path = pygame.font.match_font(name)
            if path:
                return CachedFont(pygame.font.Font(path, size))
        return CachedFont(pygame.font.Font(None, size))

    def _frame_rate_for(self, busy: bool) -> int:
        """Frame cap for this frame — see patch_browser.frame_pacing for the reasoning."""
        fps, self._last_active_frame_at = frame_rate_for(
            busy=busy,
            now=time.monotonic(),
            last_active_at=self._last_active_frame_at,
        )
        return fps

    def _clear_font_caches(self) -> None:
        """Drop cached rasters. Not needed for correctness — colour is part of the cache
        key, so a theme change simply misses and re-renders. This is for reclaiming the
        old theme's entries rather than waiting for LRU eviction.
        """
        for attr in ("font_lg", "font_md", "font_sm"):
            font = getattr(self, attr, None)
            if isinstance(font, CachedFont):
                font.clear()
    def _clear_display(self) -> None:
        """Paint background immediately so stale DRM frames never show."""
        self.screen.fill(self.theme.bg)
        pygame.display.flip()

    def _paint_boot_splash_frame(self, *, settle: float = 0.0) -> None:
        draw_splash_frame(
            self.screen,
            mode=SplashMode.BOOT,
            theme=self.theme,
            elapsed=boot_animation_elapsed(),
            settle=settle,
        )

    def _keep_boot_splash_moving(self) -> None:
        """A splash frame during setup, unless the splash unit is still drawing them."""
        if not splash_on_panel():
            self._paint_boot_splash_frame()

    def _boot_splash_elapsed(self) -> float:
        return time.monotonic() - getattr(self, "_boot_splash_started", time.monotonic())

    def _tick_boot_splash_until_ready(self) -> bool:
        """Animate the boot splash until its minimum time is up and the logo has
        filled back in. True when ready for the first UI draw."""
        if self._boot_splash_done:
            return True
        if splash_on_panel():
            self._draw()  # on the hidden screen, so the panel opens on a finished page
            self.screen = show_on_panel(self.screen)
            return True
        elapsed = self._boot_splash_elapsed()
        if self._boot_settle_started is None and elapsed >= BOOT_MIN_SECONDS - BOOT_SETTLE_SECONDS:
            self._boot_settle_started = elapsed
        settle = 0.0
        if self._boot_settle_started is not None:
            settle = (elapsed - self._boot_settle_started) / BOOT_SETTLE_SECONDS
        if settle >= 1.0:
            return True
        self._paint_boot_splash_frame(settle=settle)
        return False

    def _signal_update_ready_once(self) -> None:
        """Tell the update health check this start finished: after the first full
        frame (the caller runs only once the boot splash is done) and once no
        last-patch restore is pending. One write per process, never repeated."""
        if self._update_ready_signalled or self._pending_last_patch is not None:
            return
        self._update_ready_signalled = True
        signal_update_ready()

    def _complete_boot_splash(self) -> None:
        """End boot splash after the first full UI frame is on screen."""
        if self._boot_splash_done:
            return
        self._boot_splash_done = True
        signal_browser_ready()
    def _pointer_move_distance(
        self, start: tuple[int, int] | None, end: tuple[int, int]
    ) -> float:
        if start is None:
            return 0.0
        dx = end[0] - start[0]
        dy = end[1] - start[1]
        return (dx * dx + dy * dy) ** 0.5
    def _clear_settings_pointer(self) -> None:
        self._settings_pointer_down_pos = None
        self._settings_pending_hit = None
        self._touch_press.clear()

    def _clear_modal_pointer(self) -> None:
        self._modal_pointer_down_pos = None
        self._modal_pending_index = None
        self._modal_pending_key = None
        self._touch_press.clear()

    def _modal_press_hit(
        self, pos: tuple[int, int], hit: str | None, *, delayed: bool = False
    ) -> None:
        """`delayed`: the press began inside a scrollable area, so it is drawn only
        after PRESS_DELAY_S with no scroll (see touch_press.py)."""
        self._modal_pointer_down_pos = pos
        self._modal_pending_key = hit
        self._touch_press.set(hit, delayed=delayed)

    @staticmethod
    def _scroll_delays_press(scroll, pos: tuple[int, int]) -> bool:
        """True when a press at `pos` is inside a scroll container.

        Every scroll container delays the highlight, whether or not its content
        overflows right now (Android's ViewGroup.shouldDelayChildPressedState,
        iOS delaysContentTouches): a short list is still swiped, and a card that
        lit up under that swipe is the flash this exists to stop. Every screen
        that holds a ContentScrollArea asks this one question.
        """
        return scroll is not None and scroll.viewport.contains(*pos)

    def _modal_release_hit(self, pos: tuple[int, int]) -> str | None:
        if (
            self._modal_pending_key is None
            or self._pointer_move_distance(self._modal_pointer_down_pos, pos)
            > TAP_MOVE_THRESHOLD_PX
        ):
            self._clear_modal_pointer()
            return None
        hit = self._modal_pending_key
        self._touch_press.release()
        self._clear_modal_pointer()
        return hit

    def _press_feedback_pending(self) -> bool:
        """A delayed highlight is about to appear, or a quick tap's flash is about
        to end: those frames must run at the active rate, like a spinner's."""
        presses = [self._touch_press]
        for owner in (
            getattr(self, "nav_list", None),
            getattr(self, "_looper_list", None),
            getattr(self, "_context_action_sheet", None),
        ):
            press = getattr(owner, "_press", None)
            if press is not None:
                presses.append(press)
        return any(press.needs_frames() for press in presses)

    def _pressed(self, target_id: str) -> bool:
        return self._touch_press.is_pressed(target_id)
    def _toast(self, message: str, seconds: float = 2.0, *, action=None) -> None:
        """Show a message for `seconds`. `action`: (button label, callback), a
        button on the toast (Undo) that runs the callback once when tapped.
        There is one toast: a new one replaces it, and its button with it."""
        self._loader_toast_active = False
        self._loader_toast_base = ""
        self.toast_message = message
        self.toast_until = time.time() + seconds
        self.toast_action = action
        self._toast_action_down = False

    def _clear_toast(self) -> None:
        self.toast_message = ""
        self.toast_until = 0.0
        self.toast_action = None
        self._toast_action_down = False

    def _toast_action_touch(self, kind: str, pos: tuple[int, int]) -> bool:
        """The toast's button, ahead of everything under it. True when taken.

        Press and release both on the button runs the action, once; a press
        that slides off does nothing. Only on the browser screen, the one the
        button is drawn on (`_toast_action_rect`).
        """
        if kind == "down":
            rect = self._toast_action_rect()
            self._toast_action_down = rect is not None and rect.contains(*pos)
            return self._toast_action_down
        if not self._toast_action_down:
            return False
        if kind == "up":
            self._toast_action_down = False
            rect = self._toast_action_rect()
            action = self.toast_action
            if rect is not None and rect.contains(*pos) and action is not None:
                self._clear_toast()
                action[1]()
        return True

    def _start_loader_toast(self, base: str) -> None:
        from patch_browser.audio_engine import toast_loader_base

        normalized = toast_loader_base(base)
        if not normalized:
            return
        self._loader_toast_base = normalized
        self._loader_toast_active = True
        self.toast_action = None
        self._toast_action_down = False
        self.toast_until = time.time() + 86400.0
        self._tick_loader_toast()

    def _stop_loader_toast(self) -> None:
        if not self._loader_toast_active:
            return
        self._loader_toast_active = False
        self._loader_toast_base = ""
        self._clear_toast()

    def _poll_restart_bench_result(self) -> None:
        """Report the outcome of a whole-stack restart (#112) once, on startup.

        The sequence restarts this process as its final step, so the browser
        cannot observe its own restart — the result is read afterwards instead.
        Without this, a failed unit would be recorded in a file nobody reads,
        which is the same as not reporting it.
        """
        if self._restart_bench_toast_shown:
            return
        from patch_browser.restart_bench import read_result

        result = read_result()
        if result is None:
            # No sequence has run since boot. Nothing to say, and nothing to
            # retry — mark done so this costs one read, not one per frame.
            self._restart_bench_toast_shown = True
            return
        if not result.complete:
            # Still running, or it died partway. Leave the flag clear so the
            # outcome is picked up once it lands.
            return
        self._restart_bench_toast_shown = True
        if result.is_fresh(time.time()):
            self._toast(result.summary(), 4.0 if result.result != "ok" else 2.5)

    def _tick_loader_toast(self) -> None:
        if not self._loader_toast_active:
            return
        base = self._loader_toast_base
        if "paused" in base.lower():
            self.toast_message = base
        else:
            # Dots rendered in _draw_toast at fixed width — keep message stable.
            self.toast_message = base

    def _handle_screen_recorder_signals(self) -> None:
        if self._recorder_stop_requested:
            self._recorder_stop_requested = False
            if self._screen_recorder is not None:
                self._screen_recorder.close()
                self._screen_recorder = None
                print("Screen record stopped (SIGUSR2)", file=sys.stderr)
        if self._recorder_reload_requested:
            self._recorder_reload_requested = False
            if self._screen_recorder is not None:
                self._screen_recorder.close()
            self._screen_recorder = ScreenRecorder.from_env_file(DEFAULT_ENV_FILE)
            if self._screen_recorder is None:
                print(f"Screen record: no active config in {DEFAULT_ENV_FILE}", file=sys.stderr)

    def _signal_start_screen_record(self, _signum: int, _frame: object) -> None:
        self._recorder_reload_requested = True

    def _signal_stop_screen_record(self, _signum: int, _frame: object) -> None:
        self._recorder_stop_requested = True

    def _nav_gesture_in_progress(self) -> bool:
        """A finger is on the navigator, or on a rail or strip beside it. The
        Rack has none of them, so a scan result is never held back there."""
        return bool(
            self._patch_view_up()
            and not self.left_nav_collapsed
            and (
                self.nav_list.is_interacting()
                or getattr(self, "_az_rail_capture", False)
                or getattr(self, "_jump_strip_capture", False)
            )
        )

    def _tick_nav_frame(self, dt: float) -> bool:
        """One frame of the navigator: its scroll, and the row long press.
        True while it is busy. Nothing runs on the Rack."""
        if not (self._patch_view_up() and not self.left_nav_collapsed):
            return False
        busy = bool(self.nav_list.tick(dt))
        busy |= bool(self.nav_list.is_interacting())
        self._tick_long_press()
        return busy

    def stop_monitors(self) -> None:
        """Stop every background poller this browser started.

        ``run`` calls it on the way out. Tests that build a browser call it in
        cleanup: each unstopped browser leaves two polling threads behind, and
        a full suite builds hundreds, which is how the process reached ~2000
        threads and ~27 GB of virtual size, enough for ``pty.fork`` to fail
        with ENOMEM on a small CI runner.
        """
        for name in ("cpu_monitor", "peak_monitor", "looper_monitor", "engine_monitor"):
            monitor = getattr(self, name, None)
            if monitor is not None:
                monitor.stop()

    def run(self) -> None:
        signal.signal(signal.SIGUSR1, self._signal_start_screen_record)
        signal.signal(signal.SIGUSR2, self._signal_stop_screen_record)
        clock = pygame.time.Clock()
        # Bind the Vol fader's device before any frame draws: the boot splash's
        # frames publish the Sampler's level, and device mode's headroom is part
        # of it. (The loop's own poll comes a pass later.)
        self._poll_device_volume()
        print("Touch patch browser running.")
        print(f"Display: {self.width}x{self.height}")
        print(f"Quick Select folder: {favorites_display_name()} ({FAVORITES_NAME.lstrip('!')})")

        while self._running:
            if not self._boot_splash_done:
                if not self._tick_boot_splash_until_ready():
                    for event in pygame.event.get():
                        if event.type == pygame.QUIT:
                            self._running = False
                            break
                    clock.tick(30)
                    continue
                self._draw()
                self._complete_boot_splash()
                clock.tick(60)
                continue
            if self._scan_dirty and not self._nav_gesture_in_progress():
                self._scan_dirty = False
                self._apply_scan_results()
            self._retry_pending_load()
            self._signal_update_ready_once()
            touched = self._drain_evdev_touch_queue()
            self._poll_audio_profile_switch()
            self._poll_surge_audio_switch()
            self._poll_device_volume()
            self.loader.keep_stage_alive()
            for provider in self.providers.values():
                provider.fx.poll_levels()
            self._poll_engine_recovery_toast()
            self._poll_engine_load()
            self._poll_restart_bench_result()
            update_dirty = self._poll_update_status()
            terminal_dirty = self._poll_terminal()
            self._tick_loader_toast()
            self._poll_midi_sync_switch()
            self._poll_wifi_work()
            self._poll_looper_song_results()
            self._handle_screen_recorder_signals()
            # A touch report from the evdev bridge is input as much as an SDL
            # event is: without it an evdev drag ran at the idle frame rate.
            busy = bool(terminal_dirty) or touched or bool(update_dirty)
            for event in pygame.event.get():
                if self._ignore_sdl_pointer_event(event):
                    continue
                busy = True
                self._handle_event(event)
            dt = max(clock.get_time() / 1000.0, 1.0 / 120.0)
            self._tick_settings_animation(dt)
            if self._settings_slide > 0.004 and self._settings_slide < 0.996:
                busy = True
            if self.screen_state == Screen.SETTINGS or self._settings_slide > 0.004:
                self._settings_content_scroll.tick_edge_hints(dt)
            if self.screen_state == Screen.SETTINGS:
                busy |= bool(self._settings_content_scroll.tick(dt))
            if (
                self.screen_state == Screen.THEME
                and self._theme_view() == THEME_VIEW_COLORS
            ):
                self._theme_colors_scroll.tick_edge_hints(dt)
                busy |= bool(self._theme_colors_scroll.tick(dt))
            if self.screen_state == Screen.WIFI_MODAL and getattr(self, "_wifi_view", "list") == "list":
                scroll = getattr(self, "_wifi_scroll", None)
                if scroll is not None:
                    scroll.tick_edge_hints(dt)
                    busy |= bool(scroll.tick(dt))
                self._tick_wifi_long_press()
                if getattr(self, "_wifi_long_press_pending", None) is not None:
                    busy = True
            if self.screen_state == Screen.SURGE_BUFFER_MODAL:
                scroll = getattr(self, "_surge_buffer_scroll", None)
                if scroll is not None:
                    scroll.tick_edge_hints(dt)
                    busy |= bool(scroll.tick(dt))
            if self.screen_state == Screen.MIDI_SYNC_MODAL:
                scroll = getattr(self, "_midi_sync_scroll", None)
                if scroll is not None:
                    scroll.tick_edge_hints(dt)
                    busy |= bool(scroll.tick(dt))
            busy |= self._tick_nav_frame(dt)
            busy |= self._press_feedback_pending()
            busy |= self._tick_scenes_screen(dt)
            self._tick_engine_slot_press()
            self._draw()
            clock.tick(self._frame_rate_for(busy))

        if getattr(self, "_terminal", None) is not None:
            # A forgotten shell must not outlive the UI that owns it: it holds a
            # PTY and a child process nothing would reap.
            self._close_terminal()
        if self._evdev_bridge is not None:
            self._evdev_bridge.stop()
        if self._screen_recorder is not None:
            self._screen_recorder.close()
        self.stop_monitors()
        # A change made in the last STORE_WRITE_DELAY_S is still pending.
        for provider in self.providers.values():
            provider.fx.flush_store()
        pygame.quit()


def _exit_on_signal(signum: int, *_args: object) -> None:
    log_shutdown_event("browser_signal_exit", signal=signum)
    sys.exit(0)


def main() -> None:
    signal.signal(signal.SIGTERM, _exit_on_signal)
    signal.signal(signal.SIGINT, _exit_on_signal)
    TouchPatchBrowser().run()


if __name__ == "__main__":
    main()
