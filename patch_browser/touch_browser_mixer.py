"""Touch patch browser — mixer mixin."""

from __future__ import annotations

import time

from patch_browser.geometry import Rect
from patch_browser.lift_rollback import Grab, lift_tracker, touch_time
from patch_browser.mixer import MixerChannel, channel_slot
from patch_browser.mixer_controls import SlotView, mixer_control_by_id, mixer_controls_for_browser
from patch_browser.touch_ui_constants import (
    FADER_HANDLE_H,
    MIXER_DOUBLE_TAP_MS,
    MIXER_DRAG_THRESHOLD_PX,
)


class TouchBrowserMixerMixin:
    """Mixin — expects TouchPatchBrowser host attributes."""

    def _brightness_from_x(self, x: int, rect: Rect) -> int:
        if rect.w <= 0:
            return self.brightness_percent
        ratio = (x - rect.x) / rect.w
        return max(0, min(100, round(ratio * 100)))

    def _mixer_control(self, channel_id: str):
        return mixer_control_by_id(self, channel_id)

    def _channel_target(self, channel: MixerChannel):
        """What a channel's control runs against: the browser for the Patch
        screen's faders (the active tab), a `SlotView` for a Rack fader (its own
        slot, whichever tab is up)."""
        slot = channel_slot(channel)
        return self if slot is None else SlotView(self, slot)

    def _channel_control(self, channel: MixerChannel):
        if channel_slot(channel) is None:
            return self._mixer_control(channel.channel_id)  # the active tab's, as ever
        return mixer_control_by_id(self._channel_target(channel), channel.channel_id)

    def _mixer_control_label(self, control, target=None) -> str:
        """A control's label now: most are fixed, the Effect fader names its chain."""
        label_for = getattr(control, "label_for", None)
        return label_for(self if target is None else target) if label_for is not None else control.spec.label

    def _mixer_channel_label(self, channel: MixerChannel) -> str:
        # Read at draw time, so a label that follows state never goes stale
        # between layouts.
        if channel_slot(channel) is not None and not self._is_pane_channel(channel):
            return channel.label  # a Rack card's fader label is fixed: Level, Mod, FX
        control = self._channel_control(channel)
        return self._mixer_control_label(control, self._channel_target(channel)) if control is not None else channel.label

    def _is_pane_channel(self, channel: MixerChannel) -> bool:
        """A fader of the Patch screen's pane (the open Rack card holds one, bound
        to its slot), not one of a collapsed card or strip."""
        return any(channel is own for own in self.mixer_channels)

    def _mixer_channel_enabled(self, channel: MixerChannel) -> bool:
        """Takes input now: the layout's flag, and the control's own say (Patch
        mod is greyed out for a patch with no mod-wheel routing). Read per
        touch and per frame, so a patch load needs no relayout."""
        control = self._channel_control(channel)
        enabled_for = getattr(control, "enabled", None)
        return channel.enabled and (enabled_for is None or enabled_for(self._channel_target(channel)))

    def _mixer_default_value(self, channel: MixerChannel) -> float:
        control = self._channel_control(channel)
        if control is not None:
            return control.default(self._channel_target(channel))
        return (channel.min_value + channel.max_value) / 2

    def _mixer_value(self, channel: MixerChannel) -> float:
        control = self._channel_control(channel)
        if control is not None:
            return control.read(self._channel_target(channel))
        return self._mixer_levels.get(channel.channel_id, self._mixer_default_value(channel))

    def _value_ratio(self, channel: MixerChannel, value: float) -> float:
        control = self._channel_control(channel)
        to_ratio = getattr(control, "to_ratio", None)
        if to_ratio is not None:
            ratio = to_ratio(self._channel_target(channel), value)
        else:
            span = channel.max_value - channel.min_value
            ratio = 0.0 if span <= 0 else (value - channel.min_value) / span
        return max(0.0, min(1.0, ratio))

    def _value_to_handle_y(self, channel: MixerChannel, value: float) -> int:
        ratio = self._value_ratio(channel, value)
        travel = channel.track_rect.h - FADER_HANDLE_H
        return int(channel.track_rect.y + travel * (1.0 - ratio))

    def _value_to_track_y(self, channel: MixerChannel, value: float) -> float:
        """The screen y `_value_from_track_y` maps back to `value` (the handle's
        centre, unrounded: a grab must not shift the value by a pixel's worth)."""
        travel = max(1, channel.track_rect.h - FADER_HANDLE_H)
        ratio = self._value_ratio(channel, value)
        return channel.track_rect.y + FADER_HANDLE_H // 2 + travel * (1.0 - ratio)

    def _mixer_value_at(self, channel: MixerChannel, effective_y: float) -> float:
        """The value for a grab's effective y. The press position is the value
        held at the press, exactly (not its round trip through the track)."""
        grab = getattr(self, "_mixer_grab", None)
        if grab is not None and grab.is_press(effective_y):
            return grab.value
        return self._value_from_track_y(channel, effective_y)

    def _mixer_limit_y(self, channel: MixerChannel) -> int | None:
        """Screen y where a control's reachable range ends (the handle's centre
        at its highest), or None when the whole travel acts."""
        control = self._channel_control(channel)
        limit_ratio = getattr(control, "limit_ratio", None)
        ratio = limit_ratio(self._channel_target(channel)) if limit_ratio is not None else None
        if ratio is None:
            return None
        travel = channel.track_rect.h - FADER_HANDLE_H
        return int(channel.track_rect.y + travel * (1.0 - max(0.0, min(1.0, ratio))) + FADER_HANDLE_H // 2)

    def _mixer_track_ends(self, channel: MixerChannel) -> tuple[int, int]:
        """The screen y at and past which the value is at its max (first) and
        its min (second): where `_value_from_track_y` clamps. A control whose
        reachable range stops short of the top (`limit_y`) stops there."""
        top = channel.track_rect.y + FADER_HANDLE_H // 2
        limit = self._mixer_limit_y(channel)
        return (top if limit is None else max(top, limit)), top + max(1, channel.track_rect.h - FADER_HANDLE_H)

    def _value_from_track_y(self, channel: MixerChannel, y: float) -> float:
        travel = max(1, channel.track_rect.h - FADER_HANDLE_H)
        local = y - channel.track_rect.y - FADER_HANDLE_H // 2
        ratio = 1.0 - max(0.0, min(1.0, local / travel))
        control = self._channel_control(channel)
        from_ratio = getattr(control, "from_ratio", None)
        if from_ratio is not None:
            return from_ratio(self._channel_target(channel), ratio)
        return channel.min_value + ratio * (channel.max_value - channel.min_value)

    def _set_mixer_value(self, channel: MixerChannel, value: float, *, persist: bool = True) -> None:
        clamped = max(channel.min_value, min(channel.max_value, value))
        control = self._channel_control(channel)
        if control is not None:
            if self._mixer_channel_enabled(channel):
                control.write(self._channel_target(channel), clamped, persist=persist)
            return
        self._mixer_levels[channel.channel_id] = clamped

    def _persist_mixer_drag(self) -> None:
        """Save what the finished drag changed, on the slot the drag started on.

        Every release of a fader comes here (pygame, evdev, the Vol popover),
        so this is where the lift's jitter is undone: a finger that had
        settled gets back the value it held just before the lift, and that is
        the value saved (see `lift_rollback`)."""
        key = self._dragging_mixer_id
        tracker = lift_tracker(self, "_mixer_lift")
        if key is None:
            tracker.clear()
            self._mixer_grab = None
            return
        channel = next((c for c in self._live_mixer_channels() if c.key == key), None)
        if channel is None or not self._mixer_channel_enabled(channel):
            tracker.clear()
        else:
            rollback_y = tracker.release(t=touch_time(self))
            grab = getattr(self, "_mixer_grab", None)
            # Nothing is written for a touch that never left the dead zone.
            if rollback_y is not None and grab is not None and grab.live:
                self._set_mixer_value(channel, self._mixer_value_at(channel, rollback_y), persist=False)
        self._mixer_grab = None
        engine, channel_id = key
        target = self if engine is None else SlotView(self, engine)
        control = mixer_control_by_id(target, channel_id)
        if control is not None:
            control.persist(target)

    def _reset_mixer_channel(self, channel: MixerChannel) -> None:
        control = self._channel_control(channel)
        if control is not None:
            control.reset(self._channel_target(channel))
            return
        default = self._mixer_default_value(channel)
        self._set_mixer_value(channel, default)
        if channel.enabled:
            self._toast(f"{channel.label} reset", 1.2)

    def _live_mixer_channels(self) -> list[MixerChannel]:
        """The faders on screen: the Rack's while the Rack is up, else the
        Patch screen's. Touch lands on these only."""
        if self._vol_popover_up():
            return [self.vol_channel]  # the open Vol popover owns every touch
        if self._rack_view_up():
            # An open card holds the Patch pane's faders (engine None: the active
            # slot's, which is the open one) as well as the strips' Level faders.
            return [*self.mixer_channels, *self.rack_channels] if self.rack_expanded_card is not None else self.rack_channels
        return self.mixer_channels

    def _mixer_channel_at(self, pos: tuple[int, int]) -> MixerChannel | None:
        for channel in self._live_mixer_channels():
            if channel.press_rect.contains(*pos):  # the track, not the text under it
                return channel
        return None

    def _finish_stale_drags(self) -> None:
        """A press arrives: any fader or slider drag still open lost its up
        (a dropped release, a bridge restart). Finish it, so no control stays
        held against the hardware knob."""
        if self._dragging_mixer_id is not None:
            self._persist_mixer_drag()
            self._dragging_mixer_id = None
            self._mixer_drag_origin = None
            self._mixer_drag_moved = False
        if getattr(self, "_fx_level_dragging", None) is not None or getattr(self, "_fx_bass_dragging", False):
            self.fx_model.finish_level()
            self.fx_model.finish_bass()
            self._fx_level_dragging = None
            self._fx_bass_dragging = False
            self._fx_slider_grab = None

    def _handle_mixer_down(self, pos: tuple[int, int]) -> bool:
        if self._rack_view_up() and not self._vol_popover_up():
            self._rack_press_down(pos)  # the bottom row's pressed highlight
        elif self._patch_view_up() and self.patch_controller_rect.contains(*pos):
            self._rack_press_down(pos)  # the routing chip's
        header = self._header_press_id(pos)
        if header is not None:
            self._touch_press.set(header)  # the header item pressed in, until the lift
        if self._rack_view_up() and not self._vol_popover_up() and self._rack_effect_label_pointer_down(pos):
            return False  # a collapsed card's FX label: the release opens the picker
        # The Effect fader's label opens the effect picker on release; it must
        # not start a drag, which would set the depth from below the track (0).
        # (The Rack's cards have their own, above; the Patch
        # screen's hidden one must not take a touch there. The open card's is.)
        if not (self._rack_view_up() and self.rack_expanded_card is None or self._vol_popover_up()) \
                and self._effect_label_pointer_down(pos):
            return False
        self._octave_press = None
        channel = self._mixer_channel_at(pos)
        if channel is None:
            # The Oct stepper's outer edge, beside a fader, is the fader's.
            channel = self._octave_edge_channel(pos, self._live_mixer_channels())
        if channel is None:
            if self._octave_stepper_down(pos):
                # The Oct stepper's press: it steps on the release, if that is a tap.
                self._mixer_press_taken = True
                self._mixer_last_tap_id = None
                return True
            return False
        # From here the press is the fader's, whatever it does (drag, reset or
        # nothing on a greyed-out one), and so is its release: one tap acts once.
        self._mixer_press_taken = True
        self._finish_stale_drags()
        if not self._mixer_channel_enabled(channel):
            # Greyed out: the touch is taken (nothing under it reacts) and
            # does nothing, double-tap reset included.
            self._mixer_last_tap_id = None
            self._mixer_drag_origin = None
            self._mixer_drag_moved = False
            self._dragging_mixer_id = None
            lift_tracker(self, "_mixer_lift").clear()
            return True

        now = time.time()
        if (
            self._mixer_last_tap_id == channel.key
            and not self._mixer_drag_moved
            and (now - self._mixer_last_tap_time) * 1000.0 <= MIXER_DOUBLE_TAP_MS
        ):
            self._reset_mixer_channel(channel)
            self._mixer_last_tap_id = None
            self._mixer_last_tap_time = 0.0
            self._mixer_drag_origin = None
            self._mixer_drag_moved = False
            self._dragging_mixer_id = None
            lift_tracker(self, "_mixer_lift").clear()
            return True

        self._mixer_last_tap_id = channel.key
        self._mixer_last_tap_time = now
        self._mixer_drag_origin = pos
        self._mixer_drag_moved = False
        self._dragging_mixer_id = channel.key
        # Grab, never jump: the press leaves the value alone. The value then
        # follows the finger's displacement from the handle's position here.
        value = self._mixer_value(channel)
        self._mixer_grab = Grab(pos[1], self._value_to_track_y(channel, value), value)
        lift_tracker(self, "_mixer_lift").start(self._mixer_grab.handle, touch_time(self))
        # A finger on it holds it against the hardware knob, moved or not
        # (the release's persist clears this).
        control = self._channel_control(channel)
        hold = getattr(control, "grab", None)
        if hold is not None:
            hold(self._channel_target(channel))
        return True

    def _handle_mixer_motion(self, pos: tuple[int, int]) -> None:
        self._octave_stepper_motion(pos)
        if self._mixer_drag_origin and not self._mixer_drag_moved:
            dx = pos[0] - self._mixer_drag_origin[0]
            dy = pos[1] - self._mixer_drag_origin[1]
            if (dx * dx + dy * dy) ** 0.5 > MIXER_DRAG_THRESHOLD_PX:
                self._mixer_drag_moved = True
                self._mixer_last_tap_id = None
        if not self._dragging_mixer_id:
            return
        for channel in self._live_mixer_channels():
            if channel.key == self._dragging_mixer_id and self._mixer_channel_enabled(channel):
                grab = getattr(self, "_mixer_grab", None)
                if grab is None:
                    break
                effective = grab.track(pos[1], self._mixer_track_ends(channel))
                if grab.live:
                    self._set_mixer_value(channel, self._mixer_value_at(channel, effective), persist=False)
                lift_tracker(self, "_mixer_lift").note(effective, touch_time(self))
                break
