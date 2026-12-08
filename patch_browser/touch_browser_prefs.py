"""Touch patch browser — prefs mixin."""

from __future__ import annotations

import queue
import threading
import time

from patch_browser.touch_ui_constants import VOLUME_MAX, VOLUME_MIN
from patch_browser.touch_ui_enums import Screen
from patch_browser.ui_prefs import (
    load_ui_preference,
    load_volume_level,
    read_ui_prefs_file,
    save_custom_accent_colors,
    save_theme_preferences,
    save_ui_preference,
    save_volume_level,
    write_ui_prefs_file,
)
from patch_browser.ui_theme import (
    THEME_VIEW_COLORS,
    THEME_VIEW_MAIN,
    THEME_VIEW_PICKER,
    MAX_CUSTOM_ACCENT_COLORS,
    SavedAccentColor,
    ThemePreferences,
    apply_theme_preferences,
    clamp_rgb,
    default_custom_color_name,
    find_custom_accent_by_rgb,
    find_custom_accent_color,
    load_custom_accent_colors,
    load_theme_preferences,
    new_custom_color_id,
    theme_for_mode,
)


class TouchBrowserPrefsMixin:
    """Volume, brightness, theme, and UI preference helpers."""

    def _load_volume_level(self) -> float:
        return load_volume_level()

    def _save_volume_level(self) -> None:
        save_volume_level(self.volume_level)

    def _load_ui_preference(self, key: str, *, default: bool = True) -> bool:
        return load_ui_preference(key, default=default)

    def _save_ui_preference(self, key: str, value: bool) -> None:
        save_ui_preference(key, value)

    def _read_ui_prefs_file(self) -> dict:
        return read_ui_prefs_file()

    def _write_ui_prefs_file(self, data: dict) -> None:
        write_ui_prefs_file(data)

    def _load_theme_preferences(self) -> ThemePreferences:
        return load_theme_preferences()

    def _apply_theme_preferences(self, prefs: ThemePreferences, *, persist: bool = True) -> None:
        apply_theme_preferences(prefs)
        changed = prefs.theme_mode != getattr(self, "theme_mode", None)
        self.theme_mode = prefs.theme_mode
        self.theme = theme_for_mode(prefs.theme_mode)
        if changed:
            self._drop_theme_caches()
        if persist:
            save_theme_preferences(
                theme_mode=prefs.theme_mode,
                accent_rgb=prefs.accent_rgb,
                accent_style=prefs.accent_style,
            )

    def _theme_draft(self) -> ThemePreferences:
        draft = getattr(self, "_theme_draft_prefs", None)
        if draft is not None:
            return draft
        return self._load_theme_preferences()

    def _theme_view(self) -> str:
        return getattr(self, "_theme_view_state", THEME_VIEW_MAIN)

    def _reload_custom_accent_colors(self) -> list[SavedAccentColor]:
        colors = load_custom_accent_colors()
        self._custom_accent_colors = colors
        return colors

    def _persist_custom_accent_colors(self) -> None:
        colors = getattr(self, "_custom_accent_colors", [])
        save_custom_accent_colors(colors)

    def _open_theme_modal(self) -> None:
        saved = self._load_theme_preferences()
        self._theme_saved_prefs = saved
        self._theme_draft_prefs = saved
        self._theme_view_state = THEME_VIEW_MAIN
        self._reload_custom_accent_colors()
        self._picker_rgb = saved.accent_rgb
        self._picker_editing_id = None
        self._picker_slider_channel = None
        self.screen_state = Screen.THEME

    def _open_theme_color_palette(self) -> None:
        self._theme_view_state = THEME_VIEW_COLORS
        self._reload_custom_accent_colors()
        self._theme_colors_scroll.reset()

    def _open_theme_color_picker(self, *, editing_id: str | None = None) -> None:
        draft = self._theme_draft()
        if editing_id is not None:
            existing = find_custom_accent_color(self._custom_accent_colors, editing_id)
            if existing is not None:
                self._picker_rgb = existing.rgb
                self._picker_editing_id = existing.color_id
            else:
                self._picker_rgb = draft.accent_rgb
                self._picker_editing_id = None
        else:
            self._picker_rgb = draft.accent_rgb
            self._picker_editing_id = None
        self._picker_slider_channel = None
        self._theme_view_state = THEME_VIEW_PICKER

    def _close_theme_color_picker(self) -> None:
        self._picker_slider_channel = None
        self._picker_editing_id = None
        self._theme_view_state = THEME_VIEW_COLORS

    def _close_theme_color_palette(self) -> None:
        self._theme_view_state = THEME_VIEW_MAIN

    def _drop_theme_caches(self) -> None:
        """A new base theme: the soft skin's shapes and the rendered text were
        drawn for the old one. Both caches rebuild on the next frame."""
        from patch_browser import soft_skin

        soft_skin.clear_caches()
        for name in ("font_lg", "font_md", "font_sm", "font_xs"):
            clear = getattr(getattr(self, name, None), "clear", None)
            if callable(clear):
                clear()

    def _apply_theme_draft(self, prefs: ThemePreferences) -> None:
        self._theme_draft_prefs = prefs
        self._apply_theme_preferences(prefs, persist=False)

    def _set_theme_base_mode(self, mode: str) -> None:
        draft = self._theme_draft()
        self._apply_theme_draft(
            ThemePreferences(
                theme_mode=mode,
                accent_rgb=draft.accent_rgb,
                accent_style=draft.accent_style,
            )
        )

    def _set_theme_accent_style(self, accent_style: str) -> None:
        draft = self._theme_draft()
        self._apply_theme_draft(
            ThemePreferences(
                theme_mode=draft.theme_mode,
                accent_rgb=draft.accent_rgb,
                accent_style=accent_style,
            )
        )

    def _set_theme_accent_rgb(self, accent_rgb: tuple[int, int, int]) -> None:
        draft = self._theme_draft()
        rgb = clamp_rgb(accent_rgb)
        self._picker_rgb = rgb
        self._apply_theme_draft(
            ThemePreferences(
                theme_mode=draft.theme_mode,
                accent_rgb=rgb,
                accent_style=draft.accent_style,
            )
        )

    def _set_picker_rgb(self, accent_rgb: tuple[int, int, int]) -> None:
        rgb = clamp_rgb(accent_rgb)
        self._picker_rgb = rgb
        self._set_theme_accent_rgb(rgb)

    def _save_picker_custom_color(self) -> None:
        rgb = clamp_rgb(getattr(self, "_picker_rgb", self._theme_draft().accent_rgb))
        colors = list(getattr(self, "_custom_accent_colors", []))
        editing_id = getattr(self, "_picker_editing_id", None)

        if editing_id is not None:
            updated: list[SavedAccentColor] = []
            found = False
            for color in colors:
                if color.color_id == editing_id:
                    updated.append(
                        SavedAccentColor(
                            color_id=color.color_id,
                            name=default_custom_color_name(rgb),
                            rgb=rgb,
                        )
                    )
                    found = True
                else:
                    updated.append(color)
            if found:
                colors = updated
            else:
                editing_id = None

        if editing_id is None:
            existing = find_custom_accent_by_rgb(colors, rgb)
            if existing is not None:
                self._picker_editing_id = existing.color_id
                self._toast("Color updated", 1.2)
            elif len(colors) >= MAX_CUSTOM_ACCENT_COLORS:
                self._toast("Palette full — delete one first", 2.0)
                return
            else:
                saved = SavedAccentColor(
                    color_id=new_custom_color_id(),
                    name=default_custom_color_name(rgb),
                    rgb=rgb,
                )
                colors.append(saved)
                self._picker_editing_id = saved.color_id
                self._toast("Color saved", 1.2)

        self._custom_accent_colors = colors
        self._persist_custom_accent_colors()
        self._set_theme_accent_rgb(rgb)

    def _delete_custom_accent_color(self, color_id: str) -> None:
        colors = [color for color in getattr(self, "_custom_accent_colors", []) if color.color_id != color_id]
        if len(colors) == len(getattr(self, "_custom_accent_colors", [])):
            return
        self._custom_accent_colors = colors
        self._persist_custom_accent_colors()
        if getattr(self, "_picker_editing_id", None) == color_id:
            self._picker_editing_id = None
        self._toast("Color deleted", 1.2)

    def _delete_picker_custom_color(self) -> None:
        editing_id = getattr(self, "_picker_editing_id", None)
        if editing_id is None:
            return
        self._delete_custom_accent_color(editing_id)
        self._close_theme_color_picker()

    def _commit_theme_modal(self) -> None:
        draft = self._theme_draft()
        self._apply_theme_preferences(draft, persist=True)
        self._theme_saved_prefs = None
        self._theme_draft_prefs = None
        self._theme_view_state = THEME_VIEW_MAIN
        self._picker_slider_channel = None
        self.screen_state = Screen.SETTINGS
        self._toast("Theme saved", 1.5)

    def _cancel_theme_modal(self) -> None:
        saved = getattr(self, "_theme_saved_prefs", None)
        if saved is not None:
            self._apply_theme_preferences(saved, persist=False)
        self._theme_saved_prefs = None
        self._theme_draft_prefs = None
        self._theme_view_state = THEME_VIEW_MAIN
        self._picker_slider_channel = None
        self.screen_state = Screen.SETTINGS

    def _toggle_cpu_meter_visibility(self) -> None:
        self.show_cpu_meter = not self.show_cpu_meter
        self._save_ui_preference("show_cpu_meter", self.show_cpu_meter)
        self._layout()
        if self.show_cpu_meter:
            self._toast("CPU meter on", 1.2)
        else:
            self._toast("CPU meter off", 1.2)

    def _toggle_peak_meter_visibility(self) -> None:
        self.show_peak_meter = not self.show_peak_meter
        self._save_ui_preference("show_peak_meter", self.show_peak_meter)
        self._layout()
        if self.show_peak_meter:
            self._toast("Output meter on", 1.2)
        else:
            self._toast("Output meter off", 1.2)

    def _toggle_looper_hud_visibility(self) -> None:
        self.show_looper_hud = not self.show_looper_hud
        self._save_ui_preference("show_looper_hud", self.show_looper_hud)
        self._layout()
        if self.show_looper_hud:
            self._toast("Looper tempo on", 1.2)
        else:
            self._toast("Looper tempo off", 1.2)

    def _mod_wheel_switch_shown(self) -> bool:
        """The play-screen mod-knob switch is on screen: laid out (FX host on)
        and the loaded patch has something to choose. A patch with no mod-wheel
        routing (`FxPolicy.switch_locked`, the test that greys Patch mod) sends
        the knob to the effect either way, so the switch is not drawn and has
        no hit area. Read per frame and per touch: a patch load needs no
        relayout."""
        rect = getattr(self, "mod_wheel_switch_rect", None)
        policy = getattr(self, "fx_model", None)
        if rect is None or rect.w <= 0 or policy is None:
            return False
        return not policy.switch_locked

    def _mod_wheel_switch_hit(self, pos: tuple[int, int]) -> bool:
        return self._mod_wheel_switch_shown() and self.mod_wheel_switch_rect.contains(*pos)

    def _toggle_mod_wheel_target(self) -> None:
        """Play-screen switch: the loaded patch only; the next load re-resolves."""
        from patch_browser.fx_policy import MOD_WHEEL_EFFECT, MOD_WHEEL_PATCH_FIRST

        policy = self.fx_model
        if policy.switch_locked:
            return
        if policy.target == MOD_WHEEL_EFFECT:
            policy.set_target(MOD_WHEEL_PATCH_FIRST)
        else:
            policy.set_target(MOD_WHEEL_EFFECT)
        self._toast(policy.knob_label(), 1.2)

    def _mod_wheel_policies(self) -> list:
        """The effects models the Settings default applies to: those of the
        engines this unit has (its slots) that are on (Surge's needs its FX
        host, the Sampler's is always)."""
        have = {slot.engine for slot in self._engine_slot_list}
        found = (getattr(p, "fx", None) for engine, p in self.providers.items() if engine in have)
        return [fx for fx in found if fx is not None and fx.enabled]

    def _cycle_mod_wheel_default(self) -> None:
        """Settings: the default every patch load starts from, for every engine."""
        from patch_browser.fx_policy import MOD_WHEEL_EFFECT, MOD_WHEEL_PATCH_FIRST

        policies = self._mod_wheel_policies()
        if not policies:
            return
        new = MOD_WHEEL_PATCH_FIRST if policies[0].global_target == MOD_WHEEL_EFFECT else MOD_WHEEL_EFFECT
        for index, policy in enumerate(policies):
            policy.set_global_default(new, persist=index == 0)  # one write: the same pref
        self._layout_settings_content()

    def _toggle_poly_governor(self) -> None:
        self.poly_governor_enabled = not self.poly_governor_enabled
        self._save_ui_preference("poly_governor_enabled", self.poly_governor_enabled)
        self._layout()
        if self.poly_governor_enabled:
            self._toast("Dynamic voice limit on", 1.8)
        else:
            self._toast("Dynamic voice limit off", 1.8)

    def _refresh_audio_switch_progress(self) -> None:
        """Update overlay hint + toast while buffer/rate/profile switches run."""
        monitor = getattr(self, "engine_monitor", None)
        if monitor is None:
            return
        from patch_browser.audio_engine import (
            audio_switch_progress_message,
            read_jack_state,
            read_reconcile_state,
        )

        hint, toast, toast_sec = audio_switch_progress_message(
            monitor.snapshot(),
            read_reconcile_state(),
            jack=read_jack_state(),
        )
        if hint:
            self._audio_switch_progress_hint = hint
            if getattr(self, "_surge_audio_switching", False):
                self._surge_audio_switch_hint = hint
        if toast:
            now = time.monotonic()
            if now - getattr(self, "_last_audio_switch_toast_at", 0.0) >= 2.0:
                self._toast(toast, toast_sec)
                self._last_audio_switch_toast_at = now

    def _poll_engine_recovery_toast(self) -> None:
        """Surface unplanned recovery with a loader toast; clear when idle."""
        if getattr(self, "_surge_audio_switching", False) or getattr(
            self, "_audio_profile_switching", False
        ):
            return

        from patch_browser.midi_connect_progress import (
            blocks_audio_recovery_toast,
            connecting_toast_base,
            is_disconnecting,
        )

        monitor = getattr(self, "engine_monitor", None)
        snap = monitor.snapshot() if monitor is not None else {}
        state = snap.get("state") or ""

        loader_base: str | None = None
        if is_disconnecting():
            loader_base = None
        elif connecting_toast_base():
            loader_base = connecting_toast_base()
        elif not blocks_audio_recovery_toast() and state in {"recovering", "failed"}:
            from patch_browser.audio_engine import (
                audio_switch_progress_message,
                read_jack_state,
                read_reconcile_state,
                recovery_loader_suppressed,
                toast_loader_base,
            )

            _, toast, _ = audio_switch_progress_message(
                snap,
                read_reconcile_state(),
                jack=read_jack_state(),
            )
            candidate = toast_loader_base(toast)
            if candidate and not recovery_loader_suppressed(snap, toast_base=candidate):
                loader_base = candidate

        if loader_base:
            self._start_loader_toast(loader_base)
        elif getattr(self, "_loader_toast_active", False) and getattr(self, "_engine_load", None) is None:
            self._stop_loader_toast()  # (a loading font owns its toast)

        self._last_engine_recovery_state = state

    def _finish_audio_profile_switch(self, ok: bool, message: str) -> None:
        self._audio_profile_switching = False
        self._audio_profile_switch_target = None
        self._audio_switch_progress_hint = ""
        if ok:
            self._toast(message, 3.0)
            patch = self.surge_session.loaded_patch_info or self._pending_last_patch
            if patch:
                self._last_known_surge_pid = None
                self._surge_was_healthy = False
                self._surge_liveness_initialized = False
                self.surge_monitor.last_check_time = 0.0
                self.surge_monitor._find_surge_process()
                self._queue_patch_reload(patch, delay_s=4.0)
            self._layout_settings_content()
            self._layout()
        else:
            self._profile_switch_reload_active = False
            self._profile_switch_sent_once = False
            self._toast(f"Audio profile: {message}", 4.0)

    def _poll_audio_profile_switch(self) -> None:
        if not self._audio_profile_switching:
            return
        try:
            ok, message = self._audio_profile_result_queue.get_nowait()
        except queue.Empty:
            from patch_browser.audio_profile import PROFILE_SWITCH_TIMEOUT_S

            self._refresh_audio_switch_progress()
            elapsed = time.monotonic() - self._audio_profile_switch_started
            if elapsed > PROFILE_SWITCH_TIMEOUT_S + 5.0:
                self._finish_audio_profile_switch(
                    False,
                    f"Switch timed out ({int(PROFILE_SWITCH_TIMEOUT_S)}s)",
                )
            return
        self._finish_audio_profile_switch(ok, message)

    def _begin_audio_profile_switch(self, profile: str) -> None:
        if getattr(self, "_audio_profile_switching", False) or getattr(
            self, "_surge_audio_switching", False
        ):
            return
        from patch_browser.audio_profile import apply_profile, current_profile, normalize_profile, profile_option_label

        profile = normalize_profile(profile)
        if profile == current_profile():
            return

        patch = self.surge_session.loaded_patch_info
        if patch:
            self.surge_scanner.save_last_patch(patch["category"], patch["path"])
            self._pending_last_patch = dict(patch)
        self._profile_switch_reload_active = True
        self._profile_switch_sent_once = False

        self._audio_profile_switching = True
        self._audio_profile_switch_target = profile
        self._audio_profile_switch_started = time.monotonic()
        self._audio_switch_progress_hint = ""
        self._last_audio_switch_toast_at = 0.0
        label = profile_option_label(profile)
        self._toast(f"Switching to {label}…", 2.0)

        def _worker() -> None:
            ok, message = apply_profile(profile)
            self._audio_profile_result_queue.put((ok, message))

        threading.Thread(
            target=_worker,
            daemon=True,
            name="AudioProfileSwitch",
        ).start()

    def _finish_surge_audio_switch(self, ok: bool, message: str) -> None:
        self._surge_audio_switching = False
        self._surge_audio_switch_hint = ""
        self._audio_switch_progress_hint = ""
        if ok:
            self._toast(message, 3.0)
            patch = self.surge_session.loaded_patch_info or self._pending_last_patch
            if patch:
                self._last_known_surge_pid = None
                self._surge_was_healthy = False
                self._surge_liveness_initialized = False
                self.surge_monitor.last_check_time = 0.0
                self.surge_monitor._find_surge_process()
                self._queue_patch_reload(patch, delay_s=4.0)
            self._layout_settings_content()
            self._layout()
        else:
            self._toast(f"Audio settings: {message}", 4.0)

    def _poll_surge_audio_switch(self) -> None:
        if not self._surge_audio_switching:
            return
        try:
            ok, message = self._surge_audio_result_queue.get_nowait()
        except queue.Empty:
            from patch_browser.surge_audio import AUDIO_SWITCH_TIMEOUT_S

            self._refresh_audio_switch_progress()
            elapsed = time.monotonic() - self._surge_audio_switch_started
            if elapsed > AUDIO_SWITCH_TIMEOUT_S + 5.0:
                self._finish_surge_audio_switch(
                    False,
                    f"Switch timed out ({int(AUDIO_SWITCH_TIMEOUT_S)}s)",
                )
            return
        self._finish_surge_audio_switch(ok, message)

    def _begin_surge_audio_switch(self, hint: str, worker) -> None:
        if getattr(self, "_audio_profile_switching", False) or getattr(
            self, "_surge_audio_switching", False
        ):
            return
        patch = self.surge_session.loaded_patch_info
        if patch:
            self.surge_scanner.save_last_patch(patch["category"], patch["path"])
            self._pending_last_patch = dict(patch)

        self._surge_audio_switching = True
        self._surge_audio_switch_hint = hint
        self._surge_audio_switch_started = time.monotonic()
        self._audio_switch_progress_hint = hint
        self._last_audio_switch_toast_at = 0.0
        self._toast(hint, 2.0)

        def _worker_wrapper() -> None:
            ok, message = worker()
            self._surge_audio_result_queue.put((ok, message))

        threading.Thread(
            target=_worker_wrapper,
            daemon=True,
            name="SurgeAudioSwitch",
        ).start()

    def _begin_audio_output_switch(self, key: str, label: str = "") -> None:
        """An output change restarts the graph exactly as a buffer change does,
        so it reuses that path rather than opening a third door into the same
        failure — set-audio-profile.sh was the second, and it had none of the
        flock/marker/reconcile machinery."""
        from patch_browser.audio_output import apply_output, normalize_selection

        key = normalize_selection(key)
        shown = label or ("Automatic" if key == "auto" else "Silent" if key == "silent" else key)
        self._begin_surge_audio_switch(
            f"Switching output to {shown}…",
            lambda: apply_output(key, label),
        )

    def _finish_midi_sync_switch(self, ok: bool, message: str) -> None:
        self._midi_sync_switching = False
        if ok:
            self._toast(message, 3.0)
            self._layout_settings_content()
            self._layout()
        else:
            self._toast(f"Looper sync: {message}", 4.0)

    def _poll_midi_sync_switch(self) -> None:
        if not self._midi_sync_switching:
            return
        try:
            ok, message = self._midi_sync_result_queue.get_nowait()
        except queue.Empty:
            from patch_browser.midi_sync_settings import APPLY_TIMEOUT_S

            elapsed = time.monotonic() - self._midi_sync_switch_started
            if elapsed > APPLY_TIMEOUT_S + 5.0:
                self._finish_midi_sync_switch(
                    False,
                    f"Switch timed out ({int(APPLY_TIMEOUT_S)}s)",
                )
            return
        self._finish_midi_sync_switch(ok, message)

    def _begin_midi_sync_switch(self, hint: str, worker) -> None:
        if getattr(self, "_midi_sync_switching", False):
            return
        self._midi_sync_switching = True
        self._midi_sync_switch_started = time.monotonic()
        self._toast(hint, 1.5)

        def _worker_wrapper() -> None:
            ok, message = worker()
            self._midi_sync_result_queue.put((ok, message))

        threading.Thread(
            target=_worker_wrapper,
            daemon=True,
            name="MidiSyncSwitch",
        ).start()

    def _send_looper_volume(self, level: float) -> None:
        """Carry the Vol position to the looper's master fader.

        Surge's amp trim moves the live synth only, so on the multichannel USB
        out it moves channels 1/2 and nothing else — every loop stem keeps
        playing at its recorded level and the fader feels dead. The master gain
        the looper already composes into every loop's `wet` is the level that
        moves them, and it lives in the other process.

        This does not write `wet`. It hands a fader position to
        `sooperlooper-apc-bench`, which replays it through the same `handle_cc`
        the hardware master fader uses, so `loop_mix` remains the only composer.
        Failure is silent by design: no looper running means Surge-only volume,
        which is what this did before.
        """
        import sys
        from pathlib import Path as _Path

        sooper = _Path(__file__).resolve().parent.parent / "scripts" / "sooperlooper"
        if str(sooper) not in sys.path:
            sys.path.insert(0, str(sooper))
        try:
            from remote_fader import send_master
        except ImportError:
            return
        send_master(level)

    def _tell_providers_the_volume(self) -> None:
        """An engine with no gain stage of its own follows the Vol fader: the
        trim it stands for in dB, and the fixed headroom device mode holds Surge's
        stage at (`DEVICE_MODE_SURGE_TRIM_DB`; 0 in trim mode). 0 trim while the
        DAC is the level stage."""
        from patch_browser.device_volume import DEVICE_MODE_SURGE_TRIM_DB
        from patch_browser.patch_normalization import volume_fader_trim_to_db

        device = getattr(self, "device_volume", None)
        if device is not None and device.active:
            trim, headroom = 0.0, DEVICE_MODE_SURGE_TRIM_DB
        else:
            trim = volume_fader_trim_to_db(self.volume_level, fader_min=VOLUME_MIN, fader_max=VOLUME_MAX)
            headroom = 0.0
        for provider in getattr(self, "providers", {}).values():
            provider.volume_changed(trim, headroom_db=headroom)

    def _apply_volume(self, level: float, persist: bool = True) -> None:
        self.volume_level = max(VOLUME_MIN, min(VOLUME_MAX, level))
        self._tell_providers_the_volume()
        device = getattr(self, "device_volume", None)
        if device is not None and device.active:
            # The DAC is the level stage (patch_browser/device_volume.py). The
            # stage gain holds a fixed cut (DEVICE_MODE_SURGE_TRIM_DB, headroom for the
            # FX and for chords) so nothing stacks, and the looper master is
            # left alone because the DAC already moves the loops with
            # everything else.
            from patch_browser.device_volume import apply_stage_volume

            if self.loader.osc_enabled:
                apply_stage_volume(self.loader, device_active=True, level=self.volume_level)
            device.set_position(self.volume_level, persist=persist)
            return
        if self.loader.osc_enabled:
            from patch_browser.device_volume import apply_stage_volume

            apply_stage_volume(self.loader, device_active=False, level=self.volume_level)
        self._send_looper_volume(self.volume_level)
        if persist:
            self._save_volume_level()

    def _poll_device_volume(self) -> None:
        """Rebind the Vol fader after any graph (re)start — boot, hotplug, or an
        output switch all rewrite jack.state. A file read per second; amixer runs
        only when the binding actually changed."""
        from patch_browser.audio_engine import read_jack_state
        from patch_browser.device_volume import REBIND_POLL_S

        now = time.monotonic()
        if now < getattr(self, "_device_volume_next_poll", 0.0):
            return
        self._device_volume_next_poll = now + REBIND_POLL_S
        if not self.device_volume.rebind(read_jack_state()):
            return
        position = self.device_volume.position()
        self.volume_level = position if position is not None else self._load_volume_level()
        self._apply_volume(self.volume_level, persist=False)

    def _apply_brightness(self, percent: int) -> None:
        self.brightness_percent = percent
        if not self.backlight.set_percent(percent):
            self._toast("Brightness control unavailable", 2.5)
