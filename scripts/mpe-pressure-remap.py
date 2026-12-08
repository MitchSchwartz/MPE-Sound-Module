#!/usr/bin/env python3
"""MPE pressure-floor MIDI remapper — controllers → virtual port → Surge."""

from __future__ import annotations

import heapq
from dataclasses import replace
import os
import queue
import signal
import subprocess
import sys
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from patch_browser.fx_policy import Cc1Router  # noqa: E402
from patch_browser.midi_clock import read_clock_state  # noqa: E402
from patch_browser.midi_sync import (  # noqa: E402
    clock_through_enabled,
    is_note_on,
    is_realtime_clock_byte,
    plan_fire_at,
    prepare_incoming,
    resolve_output_offset_ms,
    resolve_quantize_grid_ticks,
    should_schedule,
)
from patch_browser import engine_slots, engine_switch, sampler_fx  # noqa: E402
from patch_browser.json_store import read_json_dict  # noqa: E402
from patch_browser.soundfont_presets import is_drum_kit  # noqa: E402
from patch_browser.midi_routing import (  # noqa: E402
    SAMPLER_TARGETS,
    TARGET_SAMPLER_A,
    TARGET_SAMPLER_B,
    load_routes,
    store_stamp,
    write_live_devices,
)
from patch_browser.patch_pressure import PatchPressureStore  # noqa: E402
from patch_browser.rack_octave import OctaveFile, OctaveShifter  # noqa: E402
from patch_browser.pedal_fade import PedalFade  # noqa: E402
from patch_browser.poly_voice_tracker import (  # noqa: E402
    FADE_REQUEST_FILE,
    SHED_NOTE_OFF_VELOCITY,
    PolyVoiceTracker,
    clear_fade_request,
    fade_actuation_enabled,
    read_fade_request,
)
from patch_browser.pressure_midi import (  # noqa: E402
    REMAP_OUTPUT_PORT_NAME,
    find_remap_output_port_index,
    is_roli_controller_port,
    list_roli_input_port_names,
    remap_midi_message,
)

sys.path.insert(0, str(REPO_ROOT / "scripts"))

from midi_device import (  # noqa: E402
    classify_port,
    override_for,
    parse_extra_exclusions,
    parse_overrides,
)
from midi_router import (  # noqa: E402
    RECONNECT_CLOSE,
    RECONNECT_IDLE,
    SamplerConfig,
    SamplerFxSender,
    SourceBinding,
    all_notes_off_messages,
    bind_source,
    bind_sources,
    ends_sound,
    find_sampler_port_index,
    reconnect_decision,
    route_targets,
    routable_devices,
    CC_SUSTAIN,
    sampler_all_notes_off_messages,
    sampler_expression_reset_messages,
    sampler_preset_messages,
    sampler_slot_notes_off_messages,
    sampler_targets,
    select_router_ports,
    startup_report,
)

RECONNECT_POLL_S = 1.0

# Classic-MIDI routing is off by default: phase 2 lands the mechanism, and
# the phase 5 ear pass is what promotes it. Set MPE_ROUTE_CLASSIC=1 to bind
# non-MPE input ports and translate them. With it off, _open_inputs binds
# exactly the ports it bound before this change.
ROUTE_CLASSIC = os.environ.get("MPE_ROUTE_CLASSIC", "0").strip() not in ("", "0")

# Manual classification, e.g. MPE_MIDI_OVERRIDE="osmose=mpe,keystation=classic".
# First match wins, so a specific rule can precede a broad one.
MIDI_OVERRIDES = parse_overrides(os.environ.get("MPE_MIDI_OVERRIDE"))

# Extra ports to keep away from the router entirely, e.g.
# MPE_ROUTER_EXCLUDE="scarlett" for a DIN jack carrying something the synth
# should not play.
EXTRA_EXCLUSIONS = parse_extra_exclusions(os.environ.get("MPE_ROUTER_EXCLUDE"))
CLOCK_REFRESH_S = 0.05
#: After the SoundFont changes the unit restarts. A small font is back inside one
#: reconnect poll, possibly with the same ALSA name, so nothing here sees it go:
#: the preset, effects and expression are re-asserted each poll for this long.
SAMPLER_RESTART_SETTLE_S = 6.0
# jack.state changes once per graph restart. _drain_queue runs every 2 ms, so an
# unthrottled stat() here would be ~500 syscalls/second to watch a file that
# moves a few times a day. Cheap check before the expensive one, on the busiest
# loop in the router.
OFFSET_REFRESH_S = 1.0
# The governor's shed request is a file on tmpfs. It used to be opened and
# parsed on every 2 ms drain (~500 reads/s of a file that is absent nearly
# always); now one stat() per 20 ms, and a read only when it changed. 20 ms is
# well inside the governor's own 50-150 ms poll, so no shed is delayed by it.
SHED_POLL_S = 0.02
# Each slot's Oct (patch_browser/rack_octave.py) is a file the UI writes on a
# step. One stat() per 50 ms, a read only when it changed: a step takes effect
# on the next note-on within 50 ms, at ~20 syscalls/s.
OCTAVE_POLL_S = 0.05


def lsusb_has_roli() -> bool:
    try:
        out = subprocess.run(
            ["lsusb"],
            capture_output=True,
            text=True,
            timeout=2.0,
            check=False,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError):
        return False
    return "2af4:" in out.stdout.lower()


def _mtime(path: Path) -> float | None:
    """A file's mtime, or None when it is missing (one stat, no read)."""
    try:
        return path.stat().st_mtime
    except OSError:
        return None


class SlotPreset:
    """What the router tracks for one Sampler slot's preset: the choice file's
    stamp, the preset and font in force, whether it must be sent again, and the
    window after a font change in which it is sent again each poll."""

    def __init__(self, slot: str) -> None:
        self.slot = slot
        self.stamp = engine_slots.choice_stamp(slot=slot)
        effective = engine_slots.effective_soundfont(slot=slot)
        self.preset = effective.preset if effective else None
        self.font = effective.path if effective else None
        self.settle_until = 0.0
        self.preset_dirty = True
        self.expression_dirty = True

    @property
    def font(self) -> Path | None:
        return self._font

    @font.setter
    def font(self, value: Path | None) -> None:
        # The resolved spelling is worked out once per font change, never per
        # message: the marker is keyed the same way (C11).
        self._font = value
        self.font_key = None if value is None else engine_slots.font_key(value)


class SlotFx:
    """What the router tracks for one Sampler slot's effects and level: its wheel
    router and effect sender, and the level (CC 7) and tail the UI published for
    its preset, with what the engine was last sent."""

    def __init__(self, slot: str, sender, router) -> None:
        self.slot = slot
        self.sender = sender
        self.router = router
        #: The effects, level and tail must be sent again (an engine that just
        #: appeared holds its own defaults).
        self.dirty = True
        #: The slot was able to take sends at the last check: a slot that
        #: becomes able (its font arrives) is sent everything.
        self.ready = False
        self.voice_ident: tuple | None = None
        self.voice_cc: int | None = None
        self.voice_sent: int | None = None
        self.tail_tc: int | None = None
        self.tail_sent: int | None = None
        #: What the voice file said about the preset it describes, kept because
        #: the stat gate means the file is not read again: the preset it names
        #: (None when absent or malformed) and whether that preset takes its
        #: level from CC 2. Applied only when `voice_preset` is the slot's preset.
        self.voice_preset: str | None = None
        self.breath = False


def _slot_attr(name: str):
    """Sampler A's `SlotPreset` field as a daemon attribute: what the daemon
    called these before there were two slots."""
    return property(
        lambda self: getattr(self._slots[TARGET_SAMPLER_A], name),
        lambda self, value: setattr(self._slots[TARGET_SAMPLER_A], name, value),
    )


class PressureRemapDaemon:
    _preset_dirty = _slot_attr("preset_dirty")
    _settle_until = _slot_attr("settle_until")

    @property
    def _fx_dirty(self) -> bool:
        return self._slot_fx[TARGET_SAMPLER_A].dirty

    @_fx_dirty.setter
    def _fx_dirty(self, value: bool) -> None:
        for fx in self._slot_fx.values():
            fx.dirty = value

    @property
    def _sampler_fx(self):
        """Sampler A's wheel router."""
        return self._slot_fx[TARGET_SAMPLER_A].router

    def __init__(self) -> None:
        self._floor = PatchPressureStore.read_live_floor()
        self._live_mtime = 0.0
        self._out = None
        self._inputs: list = []
        #: One list of legs per open input, parallel to `_inputs`: a port that
        #: plays several targets has a binding per target. `_bindings` is the
        #: same legs flat. An unassigned controller's port stays open with no
        #: legs (its messages go nowhere), so its name is kept here instead.
        self._legs: list[list[SourceBinding]] = []
        self._port_names: list[str] = []
        self._bindings: list[SourceBinding] = []
        self._queue: queue.SimpleQueue = queue.SimpleQueue()
        self._connected_port_names: tuple[str, ...] = ()
        self._next_reconnect_check = 0.0
        self._scheduled: list[tuple[float, int, SourceBinding, list[int]]] = []
        self._schedule_seq = 0
        self._offset_ms = resolve_output_offset_ms()
        self._jack_state_mtime = 0.0
        self._next_offset_refresh = 0.0
        self._grid_ticks = resolve_quantize_grid_ticks()
        self._clock_snap = read_clock_state()
        self._next_clock_refresh = 0.0
        self._pass_clock = clock_through_enabled()
        self._voice_tracker = PolyVoiceTracker()
        self._last_fade_request_id: float | None = None
        self._next_shed_poll = 0.0
        self._shed_request_mtime = 0.0
        # (limit, requested_at, reason) while a request still has work to do.
        self._shed_pending: tuple[int, float, str] | None = None
        # Each slot's Oct, and the shift every held note started with.
        self._octaves = OctaveFile()
        self._octave_shift = OctaveShifter()
        self._next_octave_poll = 0.0
        # None unless MPE_FX_HOST is on: then CC 1 is forwarded exactly as before.
        self._cc1 = Cc1Router.from_env()
        # None when MPE_PEDAL_FADE_S=0: CC 64 then goes to Surge untouched and
        # Surge owns sustain, as before. Otherwise the remapper owns the pedal
        # (patch_browser/pedal_fade.py) and pedal-held notes end on a deadline.
        self._pedal = PedalFade.from_env()
        self._clock = time.monotonic
        # Sampler engine (FluidSynth). While `engine_switch` says it is not
        # running no second MidiOut is opened and every route plays Surge; this
        # daemon runs either way and follows the switch (a stat per check).
        # Env first, then the routes saved from the touch menu on top
        # (patch_browser.midi_routing): saved route > env list > Surge.
        self._routes_stamp = store_stamp()
        # The preset each slot should be playing, from the same choice files the
        # UI writes. Applied over MIDI on connect and when a file's mtime moves.
        self._slots = {slot: SlotPreset(slot) for slot in SAMPLER_TARGETS}
        # The fonts the engine has loaded and each one's bank offset, from the
        # ready marker as of the port's last (re)open, keyed by
        # `engine_slots.font_key` (resolved). None: no marker yet.
        self._marker_fonts: dict[str, int] | None = None
        self._clock = time.monotonic
        self._sampler_switch = engine_switch.CachedDecision(engine_switch.ENGINE_SAMPLER)
        self._sampler_cfg = (
            SamplerConfig.from_env()
            .with_routes(load_routes())
            .with_drum(self._preset_is_drum(TARGET_SAMPLER_A))
            .with_drum_b(self._preset_is_drum(TARGET_SAMPLER_B))
        )
        # What the menu was last told (None = never, or the write failed).
        self._published_devices: tuple | None = None
        self._publish_warned = False
        self._sampler_out = None
        self._sampler_port_name: str | None = None
        # The ready marker's mtime when the port was last opened: a font change
        # restarts the engine, and ALSA can hand it the same client id, so its
        # port name does not change -- but start-sampler.sh rewrites the marker.
        self._sampler_ready_mtime: float | None = None
        #: The engine process the port was opened to (engine_slots.engine_generation).
        self._sampler_engine: str | None = None
        self._sampler_warned = False
        # Each slot's effects: the UI's route (sampler_fx.py), applied by the
        # router that applies Surge's (fx_policy.Cc1Router), sending CC 91 / 93
        # instead of UDP, on the slot's own channel. Re-asserted whenever the
        # engine's port appears or the slot's channel changes (a restarted engine
        # is back on its own defaults). Each slot has its own route, levels and
        # voice files, its own wheel router and its own sender.
        self._slot_fx = {}
        for slot in SAMPLER_TARGETS:
            deliver = self._deliver_to_sampler if slot == TARGET_SAMPLER_A else self._deliver_to_slot_b
            sender = SamplerFxSender(deliver, lambda slot=slot: self._sampler_cfg.channel_for(slot))
            router = Cc1Router(
                sender=sender,
                route_path=sampler_fx.fx_route_path(slot),
                levels_path=sampler_fx.fx_levels_path(slot),
                on_patch_mod=lambda value, slot=slot: self._send_sampler_patch_mod(value, slot),
            )
            self._slot_fx[slot] = SlotFx(slot, sender, router)
        # One wheel router per slot, shared by every controller on that slot.
        self._sampler_cfg = (
            self._sampler_cfg
            .with_wheel(self._slot_fx[TARGET_SAMPLER_A].router)
            .with_wheel_b(self._slot_fx[TARGET_SAMPLER_B].router)
        )
        self._next_voice_check = 0.0

    @property
    def _sampler_connected(self) -> bool:
        return self._sampler_port_name is not None

    def _refresh_floor(self) -> None:
        from patch_browser.patch_pressure import LIVE_STATE_FILE

        try:
            stat = LIVE_STATE_FILE.stat()
        except OSError:
            return
        if stat.st_mtime <= self._live_mtime:
            return
        self._live_mtime = stat.st_mtime
        self._floor = PatchPressureStore.read_live_floor()

    def _refresh_offset(self, now: float) -> None:
        """Track the offset when the graph changes under us.

        MEASURED 2026-09-01: this process started at 18:12:57 and the graph
        restarted at 21:02:00. The offset was computed ONCE in __init__, the
        unit reads /etc/mpe/mpe.env only at exec and has Restart=no, and a
        settings change restarts mpe-jackd, surge-xt-cli and mpe-sooperlooper
        but NOT this unit. So changing the buffer left MIDI compensating for the
        old buffer indefinitely -- until a ROLI hot-plug happened to restart
        this unit via 99-roli-seaboard.rules and silently corrected it, which is
        what made the whole thing feel intermittent rather than broken.

        A stat() is not a fork. This is the same mtime guard _refresh_floor
        uses, and it only recomputes when jack.state actually changes, which is
        once per graph restart -- not per message.
        """
        if now < self._next_offset_refresh:
            return
        self._next_offset_refresh = now + OFFSET_REFRESH_S

        from patch_browser.audio_engine import JACK_STATE_FILE

        try:
            stat = JACK_STATE_FILE.stat()
        except OSError:
            return
        if stat.st_mtime <= self._jack_state_mtime:
            return
        self._jack_state_mtime = stat.st_mtime
        previous = self._offset_ms
        self._offset_ms = resolve_output_offset_ms()
        if abs(self._offset_ms - previous) >= 0.05:
            print(
                f"audio graph changed — MIDI output offset {previous:+.1f} ms "
                f"-> {self._offset_ms:+.1f} ms",
                flush=True,
            )

    def _refresh_clock(self, now: float) -> None:
        if now < self._next_clock_refresh:
            return
        self._next_clock_refresh = now + CLOCK_REFRESH_S
        self._clock_snap = read_clock_state()

    def _make_callback(self, legs: "SourceBinding | list[SourceBinding]"):
        """One callback per port. rtmidi hands the callback no source
        identity, so the legs have to be closed over here -- otherwise
        every device's messages arrive indistinguishable and the router
        cannot pick a transform. A message is queued once per leg."""
        legs = [legs] if isinstance(legs, SourceBinding) else list(legs)

        def _enqueue(message, _data=None) -> None:
            flat = prepare_incoming(message)
            if flat:
                # Each leg gets its own copy: Surge's CC 1 router rewrites the
                # value in place, and a Sampler leg must see what the
                # controller sent.
                for leg in legs:
                    self._queue.put((leg, list(flat)))

        return _enqueue

    def _schedule_message(
        self, fire_at: float, binding: SourceBinding, message: list[int]
    ) -> None:
        self._schedule_seq += 1
        heapq.heappush(self._scheduled, (fire_at, self._schedule_seq, binding, message))

    def _send(self, out_msg: list[int]) -> None:
        if not out_msg:
            return
        if self._pedal is None:
            self._send_to_surge(out_msg)
            return
        for msg in self._pedal.filter(out_msg, self._clock()):
            self._send_to_surge(msg)

    def _send_to_surge(self, out_msg: list[int]) -> None:
        if fade_actuation_enabled() and self._voice_tracker.observe_message(out_msg):
            self._voice_tracker.persist()
        self._out.send_message(out_msg)

    def _process_pedal_deadlines(self, now: float) -> None:
        """Send the note-offs of pedal-held notes whose fade time has come.

        Called from the 2 ms drain loop; with nothing due it is one float
        compare, so no thread and no timer are needed for ~2 ms resolution.
        """
        if self._pedal is None or self._out is None:
            return
        for msg in self._pedal.due(now):
            self._send_to_surge(msg)

    def _release_pedal_held(self) -> None:
        """Release every pedal-held note (input teardown, process exit)."""
        if self._pedal is None or self._out is None:
            return
        for msg in self._pedal.release_all():
            try:
                self._send_to_surge(msg)
            except Exception as exc:  # Surge may already be gone at exit
                print(f"Warning: pedal release failed: {exc!r}", flush=True)

    # --- sampler output ------------------------------------------------------
    #
    # Sampler messages never enter _send: not the pedal filter (the remapper
    # owns sustain for Surge only), not the voice tracker (the governor sheds
    # Surge's polyphony and must not count or release FluidSynth's notes).

    def _sampler_outage(self, why: str) -> None:
        """Mark the sampler unavailable; one warning per outage."""
        self._sampler_port_name = None
        if not self._sampler_warned:
            self._sampler_warned = True
            print(
                f"Warning: sampler unavailable ({why}) — dropping its messages "
                "until it returns",
                flush=True,
            )

    def _maintain_sampler_out(self) -> None:
        """Open, reopen or drop the sampler port to match the ALSA bus.

        Called from the existing reconnect check (RECONNECT_POLL_S) and once at
        startup: no thread, no timer, no subprocess. ALSA accepts a write to a
        port nobody is subscribed to without complaint, so a vanished engine
        is only visible by looking at the port list -- and a restarted one
        (new client id, same name) by its name changing.
        """
        if not self._sampler_cfg.enabled:
            return
        import rtmidi

        if self._sampler_out is None:
            self._sampler_out = rtmidi.MidiOut()
        ports = list(self._sampler_out.get_ports())
        index = find_sampler_port_index(ports)
        if index is None:
            if self._sampler_connected:
                try:
                    self._sampler_out.close_port()
                except Exception:
                    pass
            if self._sampler_connected or not self._sampler_warned:
                self._sampler_outage("port not on the ALSA bus")
            return
        ready_mtime = _mtime(engine_slots.ready_path())
        same_port = self._sampler_port_name == ports[index]
        if same_port and ready_mtime == self._sampler_ready_mtime:
            return
        generation = engine_slots.engine_generation()
        if (same_port and self._sampler_connected and ready_mtime is not None
                and self._sampler_ready_mtime is not None and self._marker_fonts is not None
                and generation is not None and generation == self._sampler_engine):
            # The same engine rewrote its marker: a font was swapped in it (the
            # UI does that through the engine's command channel). "The same
            # engine" is the command channel's identity, made anew at every start:
            # a restart that kept the ALSA client id (and so the port name, and
            # lost our subscription: 12-03) is a different engine and takes the
            # full reopen below. Nothing is reopened or re-sent here; only a slot
            # whose own font moved hears anything.
            fonts = engine_slots.resolved_offsets(engine_slots.marker_offsets())
            if fonts is not None:
                self._sampler_ready_mtime = ready_mtime
                self._marker_swapped(fonts)
                return
        try:
            self._sampler_out.close_port()
        except Exception:
            pass
        try:
            self._sampler_out.open_port(index)
        except Exception as exc:
            self._sampler_outage(f"open failed: {exc!r}")
            return
        self._sampler_port_name = ports[index]
        self._sampler_ready_mtime = ready_mtime
        self._sampler_engine = generation
        self._sampler_warned = False
        self._fx_dirty = True
        self._marker_fonts = engine_slots.resolved_offsets(engine_slots.marker_offsets())
        for slot in self._slots.values():
            slot.preset_dirty = True  # a restarted engine is back on program 0
            slot.expression_dirty = True  # ... and may hold the last swell level
        print(f"Sampler: output → {ports[index]!r}", flush=True)

    def _marker_swapped(self, fonts: dict[str, int]) -> None:
        """The ready marker changed while the engine stayed: follow it per slot.
        A slot whose font is at the same offset as before is left entirely alone
        (no notes-off, no bank select, no program change, no effects resend). A
        slot whose font moved, arrived, or is not in the marker is sent its preset
        again for the settle window, and only that slot.

        A slot whose font left the engine has its notes ended here, pedal up and
        notes off on its channel only. This is keyed to the marker, not to the
        choice file: the swap runs in the background and can finish (choice
        saved, old font unloaded, new one loaded, marker rewritten) between two
        polls, and this runs before the choice is read, so the font the router
        still holds for the slot is the one that was unloaded."""
        before = self._marker_fonts or {}
        self._marker_fonts = fonts
        until = self._clock() + SAMPLER_RESTART_SETTLE_S
        for slot, state in self._slots.items():
            font = state.font_key
            was = before.get(font) if font is not None else None
            now = fonts.get(font) if font is not None else None
            if was == now and (font is None or now is not None):
                continue
            if was is not None and now is None:
                self._slot_notes_off(slot)
            state.preset_dirty = True
            state.expression_dirty = True
            state.settle_until = until
            self._slot_fx[slot].dirty = True
        print("Sampler: fonts changed in the running engine", flush=True)

    def _emit_to_sampler(self, binding: SourceBinding, message: list[int]) -> None:
        if self._slot_offset(binding.target) is None and not ends_sound(message):
            # A slot with no font in the engine (B empty, or its new font still
            # loading): its channel would play the first font, the wrong sound.
            # Silent rather than wrong. A message that can only end sound
            # (note-off, pedal up, notes off) still goes: it cannot play the
            # wrong font, and a note-off dropped during the slot's own font swap
            # left the voice held for good (cycle 1 C3).
            return
        try:
            out_msgs = binding.apply(message, self._floor)
        except (TypeError, ValueError, IndexError) as exc:
            print(f"Warning: skipping bad MIDI message {message!r}: {exc}", flush=True)
            return
        if not self._sampler_connected:
            # Dropped, never redirected: a drum pad must not play Surge.
            if not self._sampler_warned:
                self._sampler_outage("no output port")
            return
        for out_msg in out_msgs:
            try:
                self._sampler_out.send_message(out_msg)
            except Exception as exc:
                self._sampler_outage(f"send failed: {exc!r}")
                return

    def _sampler_all_notes_off(self, *, reset_expression: bool = False) -> None:
        # Held notes are over, so the swell forgets them; the next first note
        # sets the level again. With reset_expression the engine's levels are put
        # back to full as well (a preset or drum change), otherwise the tails keep
        # the level they were played at.
        self._sampler_cfg.swell.clear()
        self._sampler_cfg.swell_b.clear()
        if not self._sampler_connected:
            return
        for msg in sampler_all_notes_off_messages(reset_expression=reset_expression):
            try:
                self._sampler_out.send_message(msg)
            except Exception:
                return

    def _close_sampler_out(self) -> None:
        if self._sampler_out is None:
            return
        for step in ("close_port", "delete"):
            try:
                getattr(self._sampler_out, step)()
            except Exception:
                pass
        self._sampler_out = None
        self._sampler_port_name = None

    def _refresh_octaves(self, now: float) -> None:
        if now < self._next_octave_poll:
            return
        self._next_octave_poll = now + OCTAVE_POLL_S
        if self._octaves.refresh():
            print(f"Slot octaves: {self._octaves.octaves or 'all 0'}", flush=True)

    def _shift_octave(self, binding: SourceBinding, message: list[int]) -> list[list[int]]:
        """The leg's slot Oct, on the way in to the leg: everything the leg
        keeps (held notes, the swell, a translator's voices) is in the shifted
        numbers, so its own releases end the notes that sound. Empty: nothing
        is sent; two: a retriggered note's off at its old number, then the on."""
        target = binding.target
        return self._octave_shift.apply(binding.port_name, target, message, self._octaves.get(target))

    def _emit_message(self, binding: SourceBinding, message: list[int]) -> None:
        if getattr(binding, "retired", False):
            return
        for shifted in self._shift_octave(binding, message):
            self._emit_shifted(binding, shifted)

    def _emit_shifted(self, binding: SourceBinding, message: list[int]) -> None:
        if getattr(binding, "targets_sampler", False):
            self._emit_to_sampler(binding, message)
            return
        if self._out is None:
            return
        try:
            out_msgs = binding.apply(message, self._floor)
        except (TypeError, ValueError, IndexError) as exc:
            print(f"Warning: skipping bad MIDI message {message!r}: {exc}", flush=True)
            return
        for out_msg in out_msgs:
            self._send(out_msg)

    def _poll_shed_request(self, now: float) -> None:
        """Pick up a new shed request from the governor (stat first, read on change)."""
        if now < self._next_shed_poll:
            return
        self._next_shed_poll = now + SHED_POLL_S
        try:
            mtime = FADE_REQUEST_FILE.stat().st_mtime
        except OSError:
            return
        if mtime == self._shed_request_mtime:
            return
        self._shed_request_mtime = mtime
        request = read_fade_request()
        try:
            request_id = float(request["request_id"])
            limit = int(request["limit"])
            requested_at = float(request.get("requested_at", request_id))
        except (KeyError, TypeError, ValueError):
            clear_fade_request()
            return
        if self._last_fade_request_id == request_id:
            return
        self._last_fade_request_id = request_id
        # A newer request supersedes an unfinished one: it carries the
        # governor's current limit.
        self._shed_pending = (limit, requested_at, str(request.get("reason", "")))

    def _process_shed_request(self, now: float) -> None:
        """Release the notes plan_shed picks; the policy is in poly_voice_tracker."""
        if not fade_actuation_enabled() or self._out is None:
            return
        self._poll_shed_request(now)
        if self._shed_pending is None:
            return
        limit, requested_at, reason = self._shed_pending
        sounding = self._voice_tracker.active_count()
        plan = self._voice_tracker.plan_shed(
            limit=limit, requested_at=requested_at, now=now
        )
        for channel, note in plan.release:
            off = [0x80 | channel, note, SHED_NOTE_OFF_VELOCITY]
            self._out.send_message(off)
            self._voice_tracker.observe_message(off, now=now)
            if self._pedal is not None:
                # This was the note's one note-off: the pedal must not send
                # another at its deadline, nor pass the key's own later.
                self._pedal.forget(channel, note)
        if plan.release:
            self._voice_tracker.persist()
        if plan.release or plan.blocked_by_sustain or (plan.done and sounding > limit):
            # Rare (only on a governor step-down below the sounding count), so
            # a journal line per pass is the record that shedding happened, and
            # of every note it could not shed.
            shed = " ".join(f"{ch + 1}:{n}" for ch, n in plan.release)
            print(
                f"governor shed: released={len(plan.release)} [{shed}] "
                f"limit={limit} sounding={sounding} "
                f"blocked_sustain={plan.blocked_by_sustain} "
                f"too_young={plan.too_young} reason={reason}",
                flush=True,
            )
        if plan.done:
            self._shed_pending = None
            clear_fade_request()

    def _handle_incoming(
        self, binding: SourceBinding, raw: list[int], now: float
    ) -> None:
        if not raw:
            return
        if getattr(binding, "targets_sampler", False):
            # Straight through, now: the Surge-side offset, quantize grid,
            # CC 1 router and clock policy are all about Surge.
            self._emit_message(binding, raw)
            return
        status = raw[0]
        if self._pass_clock and is_realtime_clock_byte(status):
            self._emit_message(binding, raw)
            return
        # Before the translator: a classic device's CC 1 arrives on the master
        # channel here and is spread across member channels after. fx_policy
        # decides; a consumed message goes to the FX host, never to Surge. One
        # it lets through may carry a rewritten value (knob pickup, scaled).
        if self._cc1 is not None and self._cc1.consume(raw, binding):
            return

        quantize = self._grid_ticks > 0 and is_note_on(raw)
        if should_schedule(raw, quantize_note_on=quantize):
            fire_at = plan_fire_at(
                now,
                self._clock_snap,
                quantize=quantize,
                grid_ticks=self._grid_ticks,
                offset_ms=self._offset_ms,
            )
            if fire_at <= now:
                self._emit_message(binding, raw)
            else:
                self._schedule_message(fire_at, binding, raw)
            return

        self._emit_message(binding, raw)

    def _drain_scheduled(self, now: float) -> int:
        sent = 0
        while self._scheduled and self._scheduled[0][0] <= now:
            _, _, binding, message = heapq.heappop(self._scheduled)
            self._emit_message(binding, message)
            sent += 1
        return sent

    def _drain_queue(self) -> int:
        if self._out is None:
            return 0
        now = time.monotonic()
        self._refresh_clock(now)
        self._refresh_floor()
        self._refresh_offset(now)
        self._refresh_octaves(now)
        if self._cc1 is not None:
            self._cc1.refresh(now)
        self._refresh_sampler_fx(now)
        sent = self._drain_scheduled(now)
        self._process_pedal_deadlines(now)
        self._process_shed_request(now)
        while True:
            try:
                binding, raw = self._queue.get_nowait()
            except queue.Empty:
                break
            self._handle_incoming(binding, raw, now)
        sent += self._drain_scheduled(time.monotonic())
        return sent

    def _close_inputs(self) -> None:
        # Release anything a translator is holding before the port goes
        # away, or a yanked cable leaves a note sounding with no source
        # left to send its note-off.
        for binding in self._bindings:
            for msg in binding.reset():
                self._send(msg)
        # The pedal goes with its port: with the remapper owning sustain, a
        # pedal left down would otherwise hold every later release.
        self._release_pedal_held()
        # Same reason for the sampler: nothing else would end a held sample.
        self._sampler_all_notes_off()
        # Each device starts again from its kind's default breath mode on replug.
        self._sampler_cfg.swell.forget_owners()
        self._sampler_cfg.swell_b.forget_owners()
        self._bindings = []
        self._legs = []
        self._octave_shift.clear()  # each reset above ended what its leg held
        for midi_in in self._inputs:
            # close_port() does NOT free the ALSA sequencer client — that is
            # owned by the MidiIn object, and rtmidi's callback keeps a
            # reference cycle alive so dropping the list never collects it.
            # Measured on the Pi 2026-08-28: constructing a MidiIn takes the
            # client count 20 -> 21, close_port() leaves it at 21, and delete()
            # returns it to 20.
            #
            # Every port change therefore leaked one client per bound port.
            # They accumulated to 51 here and exhausted ALSA's client table,
            # at which point an UNRELATED service — the looper — could not
            # create a sequencer client at all and died on startup with
            # "error creating ALSA sequencer client object". The failure
            # surfaced nowhere near its cause.
            for step in ("cancel_callback", "close_port", "delete"):
                try:
                    getattr(midi_in, step)()
                except Exception:
                    pass
        self._inputs.clear()
        self._port_names = []
        self._connected_port_names = ()

    def _open_inputs(self, probe) -> int:
        import rtmidi

        ports = list(probe.get_ports())
        opened = 0
        connected: list[str] = []
        self._bindings = []
        self._legs = []
        self._port_names = []
        # One place decides which ports are wanted. This used to compute
        # its own selection, and an exclusion added to the other call site
        # silently did not apply here -- the router kept binding a port the
        # operator had excluded, with nothing in the log to say so.
        wanted = set(self._selected_port_names(ports))
        for index, name in enumerate(ports):
            if name not in wanted:
                continue
            classification = classify_port(
                name, override=override_for(name, MIDI_OVERRIDES)
            )
            midi_in = rtmidi.MidiIn()
            try:
                midi_in.open_port(index)
            except Exception as exc:
                print(f"Warning: could not open MIDI in {name!r}: {exc}", flush=True)
                continue
            legs = self._make_legs(name, classification)
            midi_in.set_callback(self._make_callback(legs))
            self._inputs.append(midi_in)
            self._legs.append(legs)
            self._port_names.append(name)
            self._bindings.extend(legs)
            opened += 1
            connected.append(name)
            labels = [
                "sampler: all output goes to FluidSynth"
                if leg.targets_sampler and len(legs) == 1
                else f"{leg.target}: output goes to that slot"
                if leg.targets_sampler
                else f"{classification.kind}: {classification.reason}"
                for leg in legs
            ] or ["unassigned: plays nothing"]
            print(f"  Listening: {name}  [{'; '.join(labels)}]", flush=True)
            for leg in legs:
                self._reset_surge_zone(leg)
        self._connected_port_names = tuple(sorted(connected))
        return opened

    def _on_promote(self, port: str) -> None:
        print(
            f"  Reclassified: {port} → mpe "
            "(per-note bend on separate channels; it never announced "
            "itself, so it was bound as classic)",
            flush=True,
        )

    def _make_binding(self, name: str, classification, target: str | None = None) -> SourceBinding:
        """One leg: the one for `target`, or for the port's first target."""
        return bind_source(
            name,
            classification,
            sampler=self._sampler_cfg,
            extra_exclusions=EXTRA_EXCLUSIONS,
            on_promote=self._on_promote,
            target=target,
        )

    def _make_legs(self, name: str, classification) -> list[SourceBinding]:
        return bind_sources(
            name,
            classification,
            sampler=self._sampler_cfg,
            extra_exclusions=EXTRA_EXCLUSIONS,
            on_promote=self._on_promote,
        )

    def _reset_surge_zone(self, binding: SourceBinding) -> None:
        # Surge holds bend, pressure and timbre per member channel for the
        # life of the process, and nothing clears them (plan §7.9). A
        # translator can prime a channel it has written before, but it
        # cannot know what an earlier device -- or an earlier run of this
        # one -- left behind, so the zone is written once at bind, and again
        # when a device moves to Surge from the sampler.
        # MEASURED 2026-10-10: the appliance was playing notes a semitone
        # or two off, with no bend anywhere in the stream Surge received,
        # because one earlier use of the wheel had left channels bent.
        # Sending exactly this cleared it.
        if binding.translator is not None:
            for reset_msg in binding.translator.zone_reset():
                self._send(reset_msg)

    # --- routes saved from the touch menu --------------------------------------

    def _refresh_sampler_switch(self) -> bool:
        """Follow the owner's sampler switch: one stat() per check. Switched
        off, sampler routes fall back to Surge and the saved routing choices
        stay; switched on, they return. True when the answer changed."""
        running = self._sampler_switch.running()
        if running == self._sampler_cfg.enabled:
            return False
        self._sampler_cfg = replace(self._sampler_cfg, enabled=running)
        print(f"Sampler switched {'on' if running else 'off'} by owner", flush=True)
        if running:
            # The engine came back, maybe with the same ALSA name and id, and a
            # restarted engine is on program 0 with dry effects: reopen its port
            # and re-assert the preset and the effects whatever its name says.
            self._sampler_port_name = None
            for slot in self._slots.values():
                slot.preset_dirty = True
                slot.expression_dirty = True
            self._fx_dirty = True
        return True

    def _refresh_routes(self) -> bool:
        """Pick up a changed routing file: one stat() per reconnect check, a
        read only when its mtime moved. True when routes were reloaded."""
        stamp = store_stamp()
        if stamp == self._routes_stamp:
            return False
        self._routes_stamp = stamp
        self._sampler_cfg = self._sampler_cfg.with_routes(load_routes())
        print("MIDI routing changed", flush=True)
        return True

    def _deliver_to_sampler(self, messages: list[list[int]]) -> bool:
        """The effect sends' way out. False when there is no engine to tell."""
        if not self._sampler_connected:
            return False
        for msg in messages:
            try:
                self._sampler_out.send_message(msg)
            except Exception as exc:
                self._sampler_outage(f"send failed: {exc!r}")
                return False
        return True

    def _slot_ready(self, slot: str) -> bool:
        """The engine is up and can be told about this slot: it has the slot's
        font. Sampler A's is the engine's positional one until the Rack empties
        it, so only an emptied A (or a marker without its font) is not ready."""
        if not self._sampler_connected:
            return False
        return self._slot_offset(slot) is not None

    def _deliver_to_slot_b(self, messages: list[list[int]]) -> bool:
        """Sampler B's way out: nothing is sent for a slot with no font, or its
        channel would be set up on the wrong sound."""
        return self._slot_ready(TARGET_SAMPLER_B) and self._deliver_to_sampler(messages)

    def _send_sampler_patch_mod(self, value: int, slot: str = TARGET_SAMPLER_A) -> None:
        """The Patch mod fader moved: the wheel's value, as CC 1 to the engine."""
        message = [[0xB0 | self._sampler_cfg.channel_for(slot), 1, int(value)]]
        if slot == TARGET_SAMPLER_B:
            self._deliver_to_slot_b(message)
        else:
            self._deliver_to_sampler(message)

    def _refresh_sampler_fx(self, now: float) -> None:
        """Apply the UI's sampler effects: `Cc1Router` reads the route when its
        file was rewritten (one stat() per tick) and sends what changed. A
        (re)started engine gets everything again, and so does a slot that has
        just become able to take it."""
        for fx in self._slot_fx.values():
            fx.router.refresh(now)
            ready = self._slot_ready(fx.slot)
            if ready and not fx.ready:
                fx.dirty = True
            fx.ready = ready
            if fx.dirty and ready:
                fx.dirty = False
                fx.sender.forget()
                fx.router.reassert()
                fx.voice_sent = None
                fx.tail_sent = None
        self._refresh_sampler_voice(now)

    def _refresh_sampler_voice(self, now: float) -> None:
        """CC 7 = the Vol trim x the preset's Norm, as the UI worked it out, and
        the preset's Tail, for each slot. One stat() per slot per tick; the read
        only when the file was rewritten; a send only when it differs from what
        the engine holds."""
        if now < self._next_voice_check:
            return
        self._next_voice_check = now + 0.05
        for fx in self._slot_fx.values():
            self._refresh_slot_voice(fx)

    def _refresh_slot_voice(self, fx: SlotFx) -> None:
        path = sampler_fx.voice_path(fx.slot)
        try:
            st = path.stat()
            ident = (st.st_ino, st.st_mtime_ns)
        except OSError:
            ident = None
        if ident != fx.voice_ident:
            fx.voice_ident = ident
            data = read_json_dict(path) if ident is not None else {}
            cc, tail = data.get("cc7"), data.get("tail_tc")
            fx.voice_cc = cc if isinstance(cc, int) and not isinstance(cc, bool) and 0 <= cc <= 127 else None
            fx.tail_tc = tail if isinstance(tail, int) and not isinstance(tail, bool) and abs(tail) <= 2400 else None
            preset, breath = data.get("preset"), data.get("breath")
            fx.voice_preset = preset if isinstance(preset, str) else None
            fx.breath = breath if isinstance(breath, bool) else False
            self._sync_slot_voice(fx)
        elif fx.voice_cc is not None and fx.voice_cc != fx.voice_sent:
            self._sync_slot_voice(fx)  # a level still owed (the engine was not ready, or came back)
        if fx.tail_tc is not None and fx.tail_tc != fx.tail_sent:
            channel = self._sampler_cfg.channel_for(fx.slot)
            if self._slot_ready(fx.slot) and self._deliver_to_sampler(sampler_fx.tail_messages(fx.tail_tc, channel)):
                fx.tail_sent = fx.tail_tc

    def _slot_preset_key(self, slot: str) -> str | None:
        """The key the UI's voice file names a preset by: the font's resolved path
        and `@bank:program` (`SamplerProvider._publish_voice`)."""
        state = self._slots[slot]
        if state.preset is None or state.font_key is None:
            return None
        return f"{state.font_key}@{state.preset.bank}:{state.preset.program}"

    def _sync_slot_voice(self, fx: SlotFx) -> None:
        """Apply what the voice file says about a slot's preset, but only while it
        describes the preset the router has put on the engine.

        The voice file is read within 50 ms; the choice file only at its 1 s poll.
        So at first read the two usually disagree, and a slot keeps its previous
        mode until they match, whichever side arrived last. Called from both:
        `_refresh_slot_voice` (the voice side changed) and `_apply_slot_preset`
        (after the preset's bank and program messages went out). The one place
        that compares them: breath mode is decided here (and a preset-gated CC 7
        would be): so is the slot's CC 7, the one level the voice file carries. A
        calibrated level spans about 33 to 127, so a new preset's CC 7 landing
        while the old preset still sounds would lift held notes by up to ~23 dB
        for the second the choice file takes to arrive."""
        slot = fx.slot
        state = self._slots[slot]
        if state.preset_dirty or fx.voice_preset is None or fx.voice_preset != self._slot_preset_key(slot):
            return  # the engine is not on that preset yet (or the file is another preset's)
        if fx.voice_cc is not None and fx.voice_cc != fx.voice_sent:
            channel = self._sampler_cfg.channel_for(slot)
            if self._slot_ready(slot) and self._deliver_to_sampler([[0xB0 | channel, 7, fx.voice_cc]]):
                fx.voice_sent = fx.voice_cc
        swell = self._sampler_cfg.swell_for(slot)
        if swell.set_breath(fx.breath) and fx.breath and self._sampler_connected:
            # Into a breath preset with notes held: they sound the old preset and
            # have no CC 2 modulator, so this is for the notes that follow.
            self._deliver_to_sampler(swell.breath_on_select(self._sampler_cfg.channel_for(slot)))

    def _preset_is_drum(self, slot: str) -> bool:
        preset = self._slots[slot].preset
        return preset is not None and is_drum_kit(preset.bank)

    def _slot_offset(self, slot: str) -> int | None:
        """The bank offset of the font a slot plays, as the engine's ready marker
        lists it; None when the engine does not have that font, so nothing may be
        requested of it (a miss silently plays the first font). Sampler A's font
        is the engine's positional one: with no marker yet it is offset 0, as it
        was before there was a marker to ask. Sampler B has a font only once the
        marker says so."""
        font = self._slots[slot].font
        fonts = self._marker_fonts
        if slot != TARGET_SAMPLER_B and fonts is None and font is not None:
            return 0  # A's font is positional; an emptied A has none to play
        if font is None or fonts is None:
            return None
        # Both sides resolved: B on a symlink to A's font is A's font (C11).
        return fonts.get(self._slots[slot].font_key)

    def _slot_notes_off(self, slot: str, *, reset_expression: bool = False) -> None:
        """End the notes on one slot's channel only: a preset change on one slot
        must not cut the other's. The slot's swell forgets what it held."""
        swell = self._sampler_cfg.swell_for(slot)
        swell.clear()
        if not self._sampler_connected:
            return
        swell.forget_pedals()  # the messages below lift the pedal on the channel
        channel = self._sampler_cfg.channel_for(slot)
        for msg in sampler_slot_notes_off_messages(channel, reset_expression=reset_expression):
            try:
                self._sampler_out.send_message(msg)
            except Exception:
                return

    def _refresh_preset(self) -> None:
        """Follow the choice files: one stat() per file per reconnect check, a
        file is read only when its mtime moved. Whether the preset is a drum kit
        moves that slot's swell; its held notes end first, since their swell state
        is forgotten. A font change is swapped in the engine for that slot only."""
        for slot, state in self._slots.items():
            stamp = engine_slots.choice_stamp(slot=slot)
            if stamp == state.stamp:
                continue
            state.stamp = stamp
            effective = engine_slots.effective_soundfont(slot=slot)
            state.preset = effective.preset if effective else None
            font = effective.path if effective else None
            if font != state.font:
                swapping = (state.font is not None and font is not None
                            and self._marker_fonts is not None
                            and state.font_key in self._marker_fonts
                            and engine_slots.font_key(font) not in self._marker_fonts)
                if swapping:
                    # The slot's font is being swapped in the running engine:
                    # its held notes end now, pedal up and notes off on its
                    # channel only, as the swap starts. The other slot hears
                    # nothing (release 1: a change cuts only the slot that
                    # changed). Without this a note held across the swap rang on
                    # the outgoing font with nothing left to end it (C3). A font
                    # already loaded is a program change (its note-offs flow as
                    # ever), and with no marker a font change is a restart, which
                    # ends every note itself. An old font the marker no longer
                    # lists was unloaded before this poll: `_marker_swapped`
                    # ended the slot's notes then, so they are not ended twice.
                    self._slot_notes_off(slot)
                state.font = font
                if font is None:
                    # Emptied: its notes end and nothing more is sent to it. No
                    # restart is implied, so the other slot is not held back.
                    self._slot_notes_off(slot, reset_expression=True)
                elif state.font_key not in (self._marker_fonts or {}):
                    # Not loaded yet: it is being swapped in (or the unit is
                    # restarting). Only this slot waits; the other is not touched.
                    # A font the marker lists is a program change, applied at once.
                    state.settle_until = self._clock() + SAMPLER_RESTART_SETTLE_S
            state.preset_dirty = True
            drum = self._preset_is_drum(slot)
            if drum == self._sampler_cfg.drum_for(slot):
                continue
            self._sampler_cfg = (
                self._sampler_cfg.with_drum_b(drum) if slot == TARGET_SAMPLER_B
                else self._sampler_cfg.with_drum(drum)
            )
            self._slot_notes_off(slot, reset_expression=True)
            self._sampler_cfg.swell_for(slot).set_drum(drum)

    def _apply_preset(self) -> None:
        """Send bank select and program change when the engine just appeared or
        a choice changed; otherwise nothing."""
        if not self._sampler_connected:
            return
        for state in self._slots.values():
            reassert = self._marker_fonts is None and self._clock() < state.settle_until
            if reassert:
                # No ready marker: nothing says when a restarted engine has its
                # font again, so the preset, expression and effects go out each
                # poll for the window. With a marker they are not repeated: the
                # slot's preset waits for its font to be listed (`_slot_offset`)
                # and goes out once, and the marker's change is what marks it
                # dirty. Repeating it every poll re-sent bank, program and CC 11
                # for six seconds and wiped the slot's held-note record, so a
                # note played meanwhile could not be ended by a retire (C19).
                state.preset_dirty = state.expression_dirty = True
                self._slot_fx[state.slot].dirty = True
            self._apply_slot_preset(state, reassert=reassert)

    def _apply_slot_preset(self, state: SlotPreset, *, reassert: bool = False) -> None:
        if not self._sampler_connected or not state.preset_dirty:
            return
        offset = self._slot_offset(state.slot)
        if offset is None:
            return  # the engine has no such font (yet): ask again next poll
        slot, channel = state.slot, self._sampler_cfg.channel_for(state.slot)
        if state.expression_dirty:
            for msg in sampler_expression_reset_messages(channel):
                try:
                    self._sampler_out.send_message(msg)
                except Exception as exc:
                    self._sampler_outage(f"send failed: {exc!r}")
                    return
            swell = self._sampler_cfg.swell_for(slot)
            if reassert:
                # A repeat in the settle window: the level is forgotten, the
                # notes still held are not (a retire must still end them).
                swell.forget_levels()
            else:
                swell.clear()
            state.expression_dirty = False
        preset = state.preset
        if preset is not None:
            for msg in sampler_preset_messages(preset.bank, preset.program, channel, offset):
                try:
                    self._sampler_out.send_message(msg)
                except Exception as exc:
                    self._sampler_outage(f"send failed: {exc!r}")
                    return
            label = "Sampler" if slot == TARGET_SAMPLER_A else "Sampler B"
            print(f"{label} preset: {preset.bank}:{preset.program} {preset.name}", flush=True)
        state.preset_dirty = False
        # After bank and program: the preset's level (CC 7) and the D6 "into" send follow them.
        self._slot_fx[slot].voice_sent = None  # a program change is where the level must be right: send it again
        self._sync_slot_voice(self._slot_fx[slot])

    def _release_binding(self, binding: SourceBinding) -> None:
        """End whatever a device is holding on its OLD target, before its next
        message can go to the new one -- a note-off routed to the new target
        would never reach the voice that is still sounding."""
        # The release ends the leg's notes: their Oct records with them.
        self._octave_shift.end_leg(binding.port_name, binding.target)
        if binding.targets_sampler:
            # Only this device's notes: another controller on the sampler keeps
            # what it is holding, and so does its swell.
            if self._sampler_connected:
                # Pedal up where this device holds it (and nobody else does),
                # its own note-offs, then its bend and wheel put back: never a
                # channel-wide CC 123 or a pedal another controller holds
                # (`SamplerSwell.release_owner`; C4, C5, C10).
                offs = self._sampler_cfg.swell_for(binding.target).release_owner(
                    binding.port_name, binding.channel
                )
                for msg in offs:
                    try:
                        self._sampler_out.send_message(msg)
                    except Exception:
                        break
            else:
                self._sampler_cfg.swell_for(binding.target).release_owner(
                    binding.port_name, binding.channel
                )
            return
        # Only this device's notes and pedal, never another controller's (C5).
        # Its held notes end one by one (the translator's, or for an MPE device
        # the ones its binding saw go out). Then its pedal comes up on the
        # channels it holds down that no other Surge controller also holds: a
        # pedal-up through the pedal filter frees the notes it was holding, and
        # nothing is released early under another device's pedal. CC 123 on
        # every channel, and releasing every pedal-held note, used to end the
        # other controllers' notes too.
        for msg in binding.reset():
            self._send(msg)
        others: set[int] = set()
        for other in self._bindings:
            if other is not binding and not other.targets_sampler and not other.retired:
                others |= other.surge_pedals
        for channel in sorted(binding.surge_pedals - others):
            self._send([0xB0 | channel, CC_SUSTAIN, 0])
        binding.surge_pedals.clear()

    def _rebind_changed_targets(self) -> None:
        """Move only the devices whose targets changed, and within one, only
        the legs that went away or are new: a leg that stays keeps its binding
        and its held notes, and a leg that went away is released before its
        device's next message can go anywhere else. The ports stay open: only
        the callback's legs are swapped."""
        for index, old_legs in enumerate(self._legs):
            port = self._port_names[index]
            wanted = route_targets(port, self._sampler_cfg, EXTRA_EXCLUSIONS)
            if set(wanted) == {leg.target for leg in old_legs}:
                continue
            kept = {leg.target: leg for leg in old_legs if leg.target in wanted}
            for leg in old_legs:
                if leg.target not in wanted:
                    self._release_binding(leg)
                    leg.retired = True
            classification = classify_port(port, override=override_for(port, MIDI_OVERRIDES))
            new_legs = []
            for target in wanted:
                leg = kept.get(target)
                if leg is None:
                    leg = self._make_binding(port, classification, target)
                    self._reset_surge_zone(leg)
                new_legs.append(leg)
            midi_in = self._inputs[index]
            try:
                midi_in.cancel_callback()
            except Exception:
                pass
            midi_in.set_callback(self._make_callback(new_legs))
            self._legs[index] = new_legs
            self._bindings = [leg for legs in self._legs for leg in legs]
            print(
                f"  Routed: {port}  → {' + '.join(wanted) or 'nothing (unassigned)'}",
                flush=True,
            )

    def _publish_devices(self, ports) -> None:
        """Tell the touch menu what is connected and where it goes. Written
        only when it changed, and never allowed to take the router down."""
        bound: dict[str, list[SourceBinding]] = {}
        for name, legs in zip(self._port_names, self._legs):
            if not legs:
                bound[name] = []  # open, unassigned: published with no targets
        for leg in self._bindings:
            bound.setdefault(leg.port_name, []).append(leg)
        rows = routable_devices(
            list(ports),
            bound,
            sampler=self._sampler_cfg,
            extra_exclusions=EXTRA_EXCLUSIONS,
            classify=lambda name: classify_port(
                name, override=override_for(name, MIDI_OVERRIDES)
            ),
        )
        snapshot = (self._sampler_cfg.enabled, tuple(tuple(r.items()) for r in rows))
        if snapshot == self._published_devices:
            return
        try:
            write_live_devices(
                rows,
                sampler_enabled=self._sampler_cfg.enabled,
                sampler_provisioned=engine_switch.provisioned(engine_switch.ENGINE_SAMPLER),
            )
        except OSError as exc:
            if not self._publish_warned:
                self._publish_warned = True
                print(f"Warning: could not publish MIDI devices: {exc!r}", flush=True)
            return
        self._publish_warned = False
        self._published_devices = snapshot

    def _selected_port_names(self, ports) -> list[str]:
        return select_router_ports(
            list(ports),
            route_classic=ROUTE_CLASSIC,
            is_mpe_port=is_roli_controller_port,
            extra_exclusions=EXTRA_EXCLUSIONS,
            sampler=self._sampler_cfg,
        )

    def _maybe_reconnect_inputs(self, probe) -> None:
        now = time.monotonic()
        if now < self._next_reconnect_check:
            return
        self._next_reconnect_check = now + RECONNECT_POLL_S

        switched = self._refresh_sampler_switch()
        self._maintain_sampler_out()
        self._refresh_preset()
        self._apply_preset()
        routes_changed = self._refresh_routes() or switched
        ports = list(probe.get_ports())
        desired = tuple(sorted(self._selected_port_names(ports)))
        action = reconnect_decision(
            desired, self._connected_port_names, have_inputs=bool(self._inputs)
        )
        if action == RECONNECT_IDLE:
            if routes_changed:
                self._rebind_changed_targets()
            self._publish_devices(ports)
            return
        if action == RECONNECT_CLOSE:
            print("No MIDI inputs on bus — closing stale inputs", flush=True)
            self._close_inputs()
            self._publish_devices(ports)
            return

        print(
            f"MIDI port change {self._connected_port_names!r} → {desired!r} "
            "— reopening inputs",
            flush=True,
        )
        self._close_inputs()
        try:
            opened = self._open_inputs(probe)
        except Exception as exc:
            print(f"Warning: MIDI reopen failed ({exc!r}) — will retry", flush=True)
            return
        if opened == 0:
            print("Warning: ports seen on bus but no MIDI inputs opened", flush=True)
        self._publish_devices(ports)

    def run(self) -> int:
        try:
            import rtmidi
        except ImportError:
            print("Error: python-rtmidi required for mpe-pressure-remap", file=sys.stderr)
            return 1

        # The ROLI-specific settle wait. Skipped when classic routing is on:
        # it blocks 15 s waiting for a device that may legitimately never
        # appear, and the reconnect poll now binds controllers whenever they
        # show up, so nothing is gained by blocking here. Measured on the
        # appliance 2026-08-28: with no ROLI attached this wait ran here AND
        # in the wrapper, delaying a classic-only startup by 32 s.
        if not ROUTE_CLASSIC and not engine_switch.provisioned(engine_switch.ENGINE_SAMPLER):
            wait_script = REPO_ROOT / "scripts" / "wait-for-usb-midi.sh"
            if wait_script.is_file():
                subprocess.run(["bash", str(wait_script)], check=False)

        self._out = rtmidi.MidiOut()
        out_ports = list(self._out.get_ports())
        out_index = find_remap_output_port_index(out_ports)
        if out_index is None:
            print(
                f"Error: {REMAP_OUTPUT_PORT_NAME!r} not found in RtMidi outputs: {out_ports!r}",
                file=sys.stderr,
                flush=True,
            )
            return 1
        self._out.open_port(out_index)
        if self._pedal is not None:
            # Surge never sees CC 64 from here on, so clear any hold a previous
            # run (with the pedal passed through) left latched in it.
            self._send_to_surge([0xB0, 64, 0])
            # systemd stops this unit with SIGTERM. Raise so the finally below
            # runs and pedal-held notes get their note-off before exit.
            signal.signal(signal.SIGTERM, _raise_keyboard_interrupt)
        quantize_label = "off" if self._grid_ticks <= 0 else f"{self._grid_ticks} ticks"
        print(
            f"MPE pressure remap: output → {out_ports[out_index]!r} "
            f"(offset={self._offset_ms:.1f} ms, quantize={quantize_label}, "
            f"clock_through={'on' if self._pass_clock else 'off'}, "
            f"pedal_fade={'off' if self._pedal is None else f'{self._pedal.hold_label()}, release {self._pedal.release_fade_s:g} s'})",
            flush=True,
        )

        self._maintain_sampler_out()
        probe = rtmidi.MidiIn()
        report = startup_report(
            self._open_inputs(probe), roli_on_bus=lsusb_has_roli()
        )
        if report:
            print(f"{report}", flush=True)
        self._publish_devices(probe.get_ports())

        try:
            while True:
                self._drain_queue()
                self._maybe_reconnect_inputs(probe)
                time.sleep(0.002)
        except KeyboardInterrupt:
            return 0
        finally:
            self._close_inputs()
            self._close_sampler_out()


def _raise_keyboard_interrupt(_signum, _frame) -> None:
    raise KeyboardInterrupt


def main() -> int:
    return PressureRemapDaemon().run()


if __name__ == "__main__":
    raise SystemExit(main())
