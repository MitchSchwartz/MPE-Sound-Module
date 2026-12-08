"""The sampler engine: a whole MIDI input device routed to FluidSynth, not Surge.

Four layers, each tested where its decision is made:

1. `midi_router` -- which ports are sampler sources, and what a sampler
   binding does to a message (nothing, bar an optional channel rewrite).
2. The daemon -- where sampler messages go, and everything they must never
   touch (Surge's output, the pedal filter, the voice tracker the governor
   reads).
3. `audio_routing` -- the one JACK edge the sampler adds, and the proof that
   it leaves every trunk/fan-out decision alone.
4. `start-sampler.sh` -- the engine unit's gates.
"""

from __future__ import annotations

import importlib.util
import os
import random
import subprocess
import sys
import tempfile
import time
import types
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "scripts"))
sys.path.insert(0, str(REPO))

import midi_router as mr  # noqa: E402
from midi_device import KIND_CLASSIC, KIND_MPE, Classification  # noqa: E402
from patch_browser import audio_routing as ar  # noqa: E402
from patch_browser import engine_slots as es  # noqa: E402
from patch_browser.pressure_midi import remap_midi_message  # noqa: E402

CLASSIC = Classification(kind=KIND_CLASSIC, reason="test", member_channels=())
MPE = Classification(kind=KIND_MPE, reason="test", member_channels=tuple(range(1, 16)))

PADS = "Drum Pad MIDI 1"
KEYS = "Studio Keys MIDI 1"


def sampler_cfg(sources=("drum pad",), channel=None, enabled=True, drum=False):
    return mr.SamplerConfig(enabled=enabled, sources=tuple(sources), channel=channel, drum=drum)


def sampler_binding(channel=None, name=PADS, drum=False):
    return mr.bind_source(name, CLASSIC, sampler=sampler_cfg(channel=channel, drum=drum))


# --- 1. the routing decision ---------------------------------------------------

class SamplerConfigFromEnv(unittest.TestCase):
    def test_off_by_default(self):
        cfg = mr.SamplerConfig.from_env({})
        self.assertFalse(cfg.enabled)
        self.assertEqual(cfg.sources, ())
        self.assertEqual(cfg.channel, 0, "one fixed channel, channel 1, unless overridden")
        self.assertEqual(cfg.soundfont, "/usr/share/sounds/sf2/FluidR3_GM.sf2")

    def test_sources_are_lowercased_substrings(self):
        cfg = mr.SamplerConfig.from_env(
            {"MPE_SAMPLER": "1", "MPE_SAMPLER_SOURCES": " Drum Pad , APC "})
        self.assertEqual(cfg.sources, ("drum pad", "apc"))

    def test_channel_is_one_based_in_the_env_and_zero_based_inside(self):
        self.assertEqual(mr.SamplerConfig.from_env({"MPE_SAMPLER_CHANNEL": "3"}).channel, 2)
        self.assertEqual(mr.SamplerConfig.from_env({"MPE_SAMPLER_CHANNEL": "1"}).channel, 0)
        self.assertEqual(mr.SamplerConfig.from_env({"MPE_SAMPLER_CHANNEL": "16"}).channel, 15)

    def test_a_blank_channel_is_the_default(self):
        for blank in ("", "  "):
            self.assertEqual(mr.SamplerConfig.from_env({"MPE_SAMPLER_CHANNEL": blank}).channel, 0)

    def test_a_bad_channel_is_the_default_channel_and_says_so(self):
        """Never "no rewrite": an MPE controller's member channel 10 would land
        on the engine's percussion channel."""
        import contextlib
        import io

        for bad in ("0", "17", "-1", "ten"):
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                channel = mr.SamplerConfig.from_env({"MPE_SAMPLER_CHANNEL": bad}).channel
            self.assertEqual(channel, mr.DEFAULT_SAMPLER_CHANNEL, bad)
            self.assertIn("MPE_SAMPLER_CHANNEL", err.getvalue())

    def test_sampler_flag_zero_or_blank_is_off(self):
        for off in ("0", "", " "):
            self.assertFalse(mr.SamplerConfig.from_env({"MPE_SAMPLER": off}).enabled)


class IsSamplerSource(unittest.TestCase):
    def test_substring_match_is_case_insensitive(self):
        self.assertTrue(mr.sampler_targets("DRUM PAD MIDI 1", sampler_cfg(("drum pad",))))

    def test_a_non_match_is_not_a_source(self):
        self.assertFalse(mr.sampler_targets(KEYS, sampler_cfg()))

    def test_off_means_nothing_is_a_source_whatever_the_list_says(self):
        self.assertFalse(mr.sampler_targets(PADS, sampler_cfg(enabled=False)))

    def test_exclusion_beats_the_sampler_match(self):
        self.assertFalse(mr.sampler_targets(PADS, sampler_cfg(), ("drum",)))
        # ... and the built-in exclusions, which no setting can lift.
        self.assertFalse(mr.sampler_targets("Midi Through:Midi Through Port-0 14:0",
                                              sampler_cfg(("midi through",))))


class SelectPorts(unittest.TestCase):
    PORTS = [PADS, KEYS, "Seaboard Block MIDI 1"]
    is_mpe = staticmethod(lambda n: "seaboard" in n.lower())

    def select(self, **kw):
        return mr.select_router_ports(
            self.PORTS, route_classic=kw.pop("route_classic", False),
            is_mpe_port=self.is_mpe, **kw)

    def test_sampler_off_is_the_legacy_selection(self):
        legacy = self.select()
        self.assertEqual(legacy, ["Seaboard Block MIDI 1"])
        self.assertEqual(self.select(sampler=mr.SamplerConfig()), legacy)
        self.assertEqual(self.select(sampler=sampler_cfg(enabled=False)), legacy)

    def test_a_sampler_port_is_selected_with_route_classic_off(self):
        self.assertEqual(self.select(sampler=sampler_cfg()),
                         [PADS, "Seaboard Block MIDI 1"])

    def test_the_other_classic_keyboard_stays_unselected(self):
        self.assertNotIn(KEYS, self.select(sampler=sampler_cfg()))

    def test_exclusion_wins_over_a_sampler_match(self):
        self.assertNotIn(PADS, self.select(sampler=sampler_cfg(), extra_exclusions=("drum",)))


class SamplerBinding(unittest.TestCase):
    def test_a_sampler_source_gets_a_sampler_binding(self):
        b = sampler_binding()
        self.assertEqual(b.target, mr.TARGET_SAMPLER_A)
        self.assertTrue(b.targets_sampler)

    def test_everything_else_still_targets_surge(self):
        for cls in (CLASSIC, MPE):
            b = mr.bind_source(KEYS, cls, sampler=sampler_cfg())
            self.assertEqual(b.target, mr.TARGET_SURGE)
            self.assertFalse(b.targets_sampler)

    def test_output_equals_input_for_every_message_shape(self):
        rng = random.Random(7)
        b = sampler_binding()
        checked = 0
        for status in range(0x80, 0x100):
            if status & 0xF0 in (0xA0, 0xD0):
                continue  # pressure becomes CC 11: see SamplerSwellTests
            for _ in range(8):
                raw = [status] + [rng.randrange(128) for _ in range(2)]
                out = b.apply(list(raw), 0.9)
                kind = status & 0xF0
                if mr.is_preset_selection(raw):
                    # Bank select and program change never reach a slot.
                    self.assertEqual(out, [], raw)
                    checked += 1
                    continue
                is_note_on = kind == 0x90 and raw[2] > 0
                is_all_off = kind == 0xB0 and raw[1] == 123
                self.assertEqual(out.count(raw), 1, raw)  # the bytes are untouched
                if is_note_on:
                    # at most one CC 11 (the floor), and it comes first
                    self.assertEqual(out[-1], raw, raw)
                    self.assertLessEqual(len(out), 2, raw)
                    self.assertTrue(len(out) == 1 or out[0][1] == 11, raw)
                elif not is_all_off:
                    if kind not in (0x80, 0x90):
                        self.assertEqual(out, [raw], raw)
                checked += 1
        self.assertGreater(checked, 700)

    def test_it_is_not_remapped_even_where_surge_would_change_it(self):
        """Pressure floor 1.0 rewrites aftertouch on the Surge path; the sampler
        gets the controller's own pressure, unremapped (FluidSynth makes it
        vibrato), and no expression."""
        raw = [0xD1, 0]
        self.assertNotEqual(remap_midi_message(list(raw), 1.0), raw, "control: Surge path rewrites it")
        b = sampler_binding()
        self.assertEqual(b.apply([0x91, 60, 90], 1.0), [[0x91, 60, 90]], "no floor before the note")
        self.assertEqual(b.apply([0xD1, 127], 1.0), [[0xD1, 127]])
        self.assertEqual(b.apply([0xA1, 60, 50], 1.0), [[0xA1, 60, 50]], "key pressure too")
        self.assertEqual(b.apply(list(raw), 1.0), [raw])

    def test_no_translator_detector_or_promotion(self):
        b = sampler_binding()
        self.assertIsNone(b.translator)
        self.assertIsNone(b.detector)
        for _ in range(200):  # an MPE-looking stream must not promote it
            b.apply([0xE1, 0, 70], 0.0)
            b.apply([0xE2, 0, 70], 0.0)
        self.assertEqual(b.target, mr.TARGET_SAMPLER_A)
        self.assertFalse(b.was_promoted)
        self.assertEqual(b.reset(), [])

    def test_channel_rewrite_on_every_channel_voice_message(self):
        b = sampler_binding(channel=9, drum=True)
        cases = {
            "note on": ([0x93, 36, 100], [0x99, 36, 100]),
            "note off": ([0x83, 36, 0], [0x89, 36, 0]),
            "cc": ([0xB0, 64, 127], [0xB9, 64, 127]),
            "pitch bend": ([0xEF, 1, 2], [0xE9, 1, 2]),
        }
        for name, (raw, expected) in cases.items():
            self.assertEqual(b.apply(list(raw), 0.0), [expected], name)
        # Not on the list: a controller's program change never reaches a slot.
        self.assertEqual(b.apply([0xC1, 5], 0.0), [])

    def test_channel_rewrite_leaves_system_messages_alone(self):
        b = sampler_binding(channel=9)
        for raw in ([0xF8], [0xFE], [0xFA], [0xF0, 1, 2, 0xF7], [0xF2, 1, 2]):
            self.assertEqual(b.apply(list(raw), 0.0), [raw], raw)

    def test_unset_channel_passes_the_controllers_channel_through(self):
        out = sampler_binding().apply([0x95, 40, 90], 0.0)
        self.assertEqual(out, [[0x95, 40, 90]])

    def test_all_notes_off_covers_all_sixteen_channels(self):
        msgs = mr.all_notes_off_messages()
        self.assertEqual(msgs, [[0xB0 | ch, 123, 0] for ch in range(16)])


class FindSamplerPort(unittest.TestCase):
    def test_matches_the_engines_client_name(self):
        ports = ["Midi Through:Midi Through Port-0 14:0", "mpe-sampler:mpe-sampler 128:0"]
        self.assertEqual(mr.find_sampler_port_index(ports), 1)

    def test_absent_is_none(self):
        self.assertIsNone(mr.find_sampler_port_index(["Midi Through:Midi Through Port-0 14:0"]))


# --- 2. the daemon -------------------------------------------------------------

def _load_daemon():
    spec = importlib.util.spec_from_file_location(
        "mpe_pressure_remap_sampler", REPO / "scripts" / "mpe-pressure-remap.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class FakeMidiOut:
    """Stands in for rtmidi.MidiOut: a list of ports, one of them openable."""

    instances: list["FakeMidiOut"] = []
    ports: list[str] = []

    def __init__(self):
        self.sent: list[list[int]] = []
        self.opened: str | None = None
        self.closed = 0
        FakeMidiOut.instances.append(self)

    def get_ports(self):
        return list(FakeMidiOut.ports)

    def open_port(self, index):
        self.opened = FakeMidiOut.ports[index]

    def close_port(self):
        self.opened = None
        self.closed += 1

    def delete(self):
        pass

    def send_message(self, msg):
        self.sent.append(list(msg))


SAMPLER_PORT = "mpe-sampler:mpe-sampler 128:0"


class DaemonCase(unittest.TestCase):
    env: dict[str, str] = {}

    def setUp(self):
        FakeMidiOut.instances = []
        FakeMidiOut.ports = []
        self._tmp = tempfile.TemporaryDirectory()
        tmp = Path(self._tmp.name)
        # The saved routing and the published device list live in the temp
        # dir: a test never reads the real home or writes /run/mpe.
        self.routing_file = tmp / "routing.json"
        self.live_devices_file = tmp / "devices.state"
        self.ready_file = tmp / "sampler-ready"
        env = {"MPE_PEDAL_FADE_S": "3", "MPE_PEDAL_RELEASE_FADE_S": "0",
               "MPE_SAMPLER_READY_FILE": str(self.ready_file),
               "MPE_SAMPLER_CMD_FIFO": str(tmp / "sampler-cmd"),
               # Every slot at Oct 0 unless a test writes this file.
               "MPE_RACK_OCTAVE_FILE": str(tmp / "rack-octave.json")}
        env.update(self.env)
        self.module = _load_daemon()
        fake_rtmidi = types.SimpleNamespace(MidiOut=FakeMidiOut)
        for p in (
            mock.patch("patch_browser.midi_routing.ROUTING_FILE", self.routing_file),
            mock.patch("patch_browser.midi_routing.LIVE_DEVICES_FILE", self.live_devices_file),
            mock.patch("patch_browser.engine_slots.CHOICE_FILE", tmp / "sf-choice"),
            mock.patch("patch_browser.poly_voice_tracker.FADE_REQUEST_FILE", tmp / "req.json"),
            mock.patch("patch_browser.poly_voice_tracker.VOICE_TRACKER_FILE", tmp / "ledger.json"),
            mock.patch("builtins.print"),
            mock.patch.dict(os.environ, env, clear=True),
            mock.patch.dict(sys.modules, {"rtmidi": fake_rtmidi}),
        ):
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(self._tmp.cleanup)
        self.daemon = self.module.PressureRemapDaemon()
        self.surge: list[list[int]] = []
        self.daemon._out = mock.Mock(send_message=lambda m: self.surge.append(list(m)))

    def printed(self) -> list[str]:
        return [" ".join(map(str, c.args)) for c in __import__("builtins").print.call_args_list]


class SamplerOffIsByteIdentical(DaemonCase):
    def test_negative_control_surge_output_matches_the_legacy_path(self):
        b = mr.bind_source("Seaboard Block MIDI 1", MPE)
        rng = random.Random(3)
        legacy = []
        for _ in range(300):
            raw = [rng.choice((0x90, 0x80, 0xB0, 0xD0, 0xE0)) | rng.randrange(16),
                   rng.randrange(1, 128), rng.randrange(128)]
            out = remap_midi_message(list(raw), 0.4)
            if out:
                legacy.append(out)
            self.daemon._floor = 0.4
            self.daemon._emit_message(b, raw)
        # CC64 is owned by the pedal filter; compare on everything else.
        keep = lambda msgs: [m for m in msgs if not (m[0] & 0xF0 == 0xB0 and m[1] == 64)]  # noqa: E731
        self.assertEqual(keep(self.surge), keep(legacy))

    def test_no_sampler_out_is_ever_created_while_off(self):
        self.daemon._maybe_reconnect_inputs(mock.Mock(get_ports=lambda: []))
        self.daemon._close_inputs()
        self.assertEqual(FakeMidiOut.instances, [])
        self.assertFalse(self.daemon._sampler_cfg.enabled)

    def test_port_selection_ignores_a_sources_list_while_off(self):
        with mock.patch.dict(os.environ, {"MPE_SAMPLER_SOURCES": "drum pad"}):
            d = self.module.PressureRemapDaemon()
        self.assertEqual(d._selected_port_names([PADS, "Seaboard Block MIDI 1"]),
                         ["Seaboard Block MIDI 1"])


class SamplerOn(DaemonCase):
    env = {"MPE_SAMPLER": "1", "MPE_SAMPLER_SOURCES": "drum pad"}

    def connect_sampler(self):
        FakeMidiOut.ports = [SAMPLER_PORT]
        self.daemon._maintain_sampler_out()
        return self.daemon._sampler_out

    def sampler_binding(self):
        return mr.bind_source(PADS, CLASSIC, sampler=self.daemon._sampler_cfg)

    def test_sampler_messages_go_to_the_sampler_and_not_to_surge(self):
        out = self.connect_sampler()
        for raw in ([0x99, 36, 100], [0x89, 36, 0], [0xE0, 0, 70]):
            self.daemon._emit_message(
                mr.bind_source(PADS, CLASSIC, sampler=self.daemon._sampler_cfg.with_drum(True)), raw)
        self.assertEqual(out.sent, [[0x90, 36, 100], [0x80, 36, 0], [0xE0, 0, 70]], "all on the one fixed channel")
        self.assertEqual(self.surge, [])

    def test_it_bypasses_send_the_pedal_and_the_voice_tracker(self):
        out = self.connect_sampler()
        with mock.patch.object(self.daemon, "_send") as send, \
                mock.patch.object(self.daemon, "_send_to_surge") as to_surge, \
                mock.patch.object(self.daemon._voice_tracker, "observe_message") as observe, \
                mock.patch.object(self.daemon._pedal, "filter") as pedal:
            for raw in ([0x90, 60, 100], [0xB0, 64, 127], [0x80, 60, 0]):
                self.daemon._handle_incoming(self.sampler_binding(), raw, 0.0)
        for spy in (send, to_surge, observe, pedal):
            spy.assert_not_called()
        self.assertEqual(out.sent, [[0x90, 60, 100], [0xB0, 64, 127], [0x80, 60, 0]])

    def test_the_governor_never_counts_a_sampler_note(self):
        self.connect_sampler()
        for note in range(40, 60):
            self.daemon._handle_incoming(self.sampler_binding(), [0x90, note, 100], 0.0)
        self.assertEqual(self.daemon._voice_tracker.active_count(), 0)

    def test_a_surge_bound_source_is_untouched_by_the_sampler_being_on(self):
        out = self.connect_sampler()
        b = mr.bind_source("Seaboard Block MIDI 1", MPE, sampler=self.daemon._sampler_cfg)
        self.daemon._emit_message(b, [0x91, 60, 100])
        self.assertEqual(self.surge, [[0x91, 60, 100]])
        self.assertEqual(out.sent, [])

    def test_a_missing_sampler_drops_messages_and_never_falls_back_to_surge(self):
        self.assertIsNone(self.daemon._sampler_out)  # never connected
        for _ in range(5):
            self.daemon._emit_message(self.sampler_binding(), [0x90, 60, 100])
        self.assertEqual(self.surge, [])
        warnings = [p for p in self.printed() if "sampler" in p.lower()]
        self.assertEqual(len(warnings), 1, "one warning per outage")

    def test_send_failure_is_survived_and_counts_as_an_outage(self):
        out = self.connect_sampler()
        out.send_message = mock.Mock(side_effect=RuntimeError("gone"))
        self.daemon._emit_message(self.sampler_binding(), [0x90, 60, 100])
        self.daemon._emit_message(self.sampler_binding(), [0x90, 61, 100])
        self.assertEqual(self.surge, [])
        self.assertFalse(self.daemon._sampler_connected)

    def test_reconnect_check_opens_the_sampler_when_it_appears(self):
        self.daemon._maintain_sampler_out()          # startup: absent
        self.assertFalse(self.daemon._sampler_connected)
        FakeMidiOut.ports = [SAMPLER_PORT]
        self.daemon._next_reconnect_check = 0.0
        self.daemon._maybe_reconnect_inputs(mock.Mock(get_ports=lambda: []))
        self.assertTrue(self.daemon._sampler_connected)
        self.assertEqual(self.daemon._sampler_out.opened, SAMPLER_PORT)

    def test_reconnect_check_notices_it_vanish_then_reopens(self):
        out = self.connect_sampler()
        FakeMidiOut.ports = []
        self.daemon._maintain_sampler_out()
        self.assertFalse(self.daemon._sampler_connected)
        self.daemon._emit_message(self.sampler_binding(), [0x90, 60, 100])
        self.assertEqual(out.sent, [])
        FakeMidiOut.ports = ["mpe-sampler:mpe-sampler 131:0"]   # restarted: new client id
        self.daemon._maintain_sampler_out()
        self.assertTrue(self.daemon._sampler_connected)
        self.assertEqual(out.opened, "mpe-sampler:mpe-sampler 131:0")
        self.assertIs(self.daemon._sampler_out, out, "one MidiOut for the life of the process")

    def test_a_restart_that_changes_the_client_id_is_reopened_without_a_gap_check(self):
        out = self.connect_sampler()
        FakeMidiOut.ports = ["mpe-sampler:mpe-sampler 140:0"]
        self.daemon._maintain_sampler_out()
        self.assertEqual(out.opened, "mpe-sampler:mpe-sampler 140:0")

    def test_a_restart_that_keeps_the_client_id_is_reopened(self):
        """A font change restarts FluidSynth; ALSA can give it the same client
        id, so the port name is unchanged and the old subscription is gone
        (12-03: jRhodes silent after a font switch). The ready marker's
        rewrite is what tells the router."""
        self.ready_file.write_text("first\n")
        out = self.connect_sampler()
        self.daemon._maintain_sampler_out()
        opened = out.closed
        os.utime(self.ready_file, (time.time() + 5, time.time() + 5))
        self.daemon._preset_dirty = False
        self.daemon._maintain_sampler_out()
        self.assertGreater(out.closed, opened, "the port is reopened")
        self.assertEqual(out.opened, SAMPLER_PORT)
        self.assertTrue(self.daemon._preset_dirty, "the preset is sent again")
        closed = out.closed
        self.daemon._maintain_sampler_out()
        self.assertEqual(out.closed, closed, "and only once")

    def test_the_steady_state_check_opens_nothing(self):
        out = self.connect_sampler()
        closed = out.closed
        for _ in range(10):
            self.daemon._maintain_sampler_out()
        self.assertEqual(out.closed, closed)
        self.assertEqual(len(FakeMidiOut.instances), 1)

    def test_close_inputs_sends_all_notes_off_on_every_channel(self):
        out = self.connect_sampler()
        self.daemon._close_inputs()
        self.assertEqual(out.sent, mr.sampler_all_notes_off_messages())
        self.assertEqual([m for m in out.sent if m[1] == 123], [[0xB0 | ch, 123, 0] for ch in range(16)])
        self.assertEqual(self.surge, [], "and none of it reaches Surge")

    def test_close_inputs_with_no_sampler_connected_is_quiet(self):
        self.daemon._close_inputs()      # must not raise
        self.assertEqual(self.surge, [])

    def test_no_zone_reset_goes_to_a_sampler_binding(self):
        out = self.connect_sampler()
        probe = mock.Mock(get_ports=lambda: [PADS])
        fake_in = mock.Mock()
        with mock.patch.dict(sys.modules, {"rtmidi": types.SimpleNamespace(
                MidiOut=FakeMidiOut, MidiIn=lambda: fake_in)}):
            self.assertEqual(self.daemon._open_inputs(probe), 1)
        self.assertEqual(self.surge, [])
        self.assertEqual(out.sent, [])
        self.assertTrue(self.daemon._bindings[0].targets_sampler)


class SamplerOnlyStartup(DaemonCase):
    env = {"MPE_SAMPLER": "1", "MPE_SAMPLER_SOURCES": "drum pad"}

    def run_daemon(self, *, route_classic: bool, provisioned: bool) -> mock.Mock:
        """Run the real `run()` up to its first loop turn and return the fake
        `subprocess.run`, which is how the settle wait would be started."""
        self.module.ROUTE_CLASSIC = route_classic
        FakeMidiOut.ports = ["Midi Through Port-0 14:0", SAMPLER_PORT]
        fake = types.SimpleNamespace(
            MidiOut=FakeMidiOut, MidiIn=lambda: mock.Mock(get_ports=lambda: []))
        with mock.patch.dict(sys.modules, {"rtmidi": fake}), \
                mock.patch.object(self.module.subprocess, "run") as sub, \
                mock.patch.object(self.module, "lsusb_has_roli", return_value=False), \
                mock.patch.object(self.module.engine_switch, "provisioned", return_value=provisioned), \
                mock.patch.object(self.module.time, "sleep", side_effect=KeyboardInterrupt):
            self.assertEqual(self.daemon.run(), 0)
        return sub

    def test_the_roli_settle_wait_is_skipped_when_the_unit_has_a_sampler(self):
        sub = self.run_daemon(route_classic=False, provisioned=True)
        sub.assert_not_called()

    def test_the_roli_settle_wait_runs_for_a_roli_only_unit(self):
        sub = self.run_daemon(route_classic=False, provisioned=False)
        self.assertEqual(sub.call_count, 1)
        self.assertIn("wait-for-usb-midi.sh", sub.call_args.args[0][1])

    def test_the_roli_settle_wait_is_skipped_for_classic_routing(self):
        sub = self.run_daemon(route_classic=True, provisioned=False)
        sub.assert_not_called()


# --- 3. the JACK edge ----------------------------------------------------------

TOPO = ar.Topology(loops=2)
S = TOPO.surge_out
PB = ar.playback
SAMP = "mpe-sampler"


def jgraph(*edges, ports=()):
    g = ar.Graph()
    g.ports.update(("system:playback_1", "system:playback_2", S(1), S(2)))
    g.ports.update(ports)
    for a, b in edges:
        g.connect(a, b)
    return g


SAMPLER_PORTS = tuple(f"{SAMP}:{side}" for side in ("left", "right"))
TODAY = [(S(ch), PB(ch)) for ch in ar.CHANNELS]


class SamplerEdge(unittest.TestCase):
    def test_the_port_names_are_fluidsynths_jack_ids(self):
        self.assertEqual(ar.SAMPLER_CLIENT, SAMP)
        self.assertEqual(tuple(ar.sampler_out(ch) for ch in ar.CHANNELS), SAMPLER_PORTS)

    def test_no_sampler_client_no_edge(self):
        g = jgraph(*TODAY)
        self.assertEqual(ar.plan(g, TOPO), [])
        self.assertEqual(ar.plan(ar.Graph(), TOPO), ar.plan(ar.Graph(), TOPO))
        self.assertFalse([e for e in ar.plan(ar.Graph(), TOPO) if e[0].startswith(SAMP)],
                         "an unknown graph does not invent a sampler")

    def test_a_sampler_on_the_graph_is_wired_straight_to_playback(self):
        g = jgraph(*TODAY, ports=SAMPLER_PORTS)
        self.assertEqual(ar.plan(g, TOPO),
                         [(SAMPLER_PORTS[1 - 1], PB(1)), (SAMPLER_PORTS[2 - 1], PB(2))])

    def test_the_sampler_reaches_the_out_meter_when_it_is_on_the_graph(self):
        meter = tuple(ar.meter_in(ch) for ch in ar.CHANNELS)
        self.assertEqual(meter, ("mpe-peak-meter:in_1", "mpe-peak-meter:in_2"))
        g = jgraph(*TODAY, ports=SAMPLER_PORTS + meter)
        self.assertEqual(sorted(ar.plan(g, TOPO)), sorted(
            [(SAMPLER_PORTS[ch - 1], PB(ch)) for ch in ar.CHANNELS]
            + [(SAMPLER_PORTS[ch - 1], meter[ch - 1]) for ch in ar.CHANNELS]))
        wired = jgraph(*TODAY, *[(SAMPLER_PORTS[ch - 1], d) for ch in ar.CHANNELS
                                 for d in (PB(ch), meter[ch - 1])], ports=SAMPLER_PORTS + meter)
        self.assertEqual(ar.plan(wired, TOPO), [], "wired once")

    def test_an_already_wired_sampler_is_not_wired_again(self):
        g = jgraph(*TODAY, *[(SAMPLER_PORTS[ch - 1], PB(ch)) for ch in ar.CHANNELS],
                   ports=SAMPLER_PORTS)
        self.assertEqual(ar.plan(g, TOPO), [])

    def test_a_carrying_live_monitor_does_not_take_the_sampler(self):
        """The sampler is not on the monitor branch or the loop capture."""
        mon = [(S(ch), ar.insert_in(ar.MONITOR_INSERT, ch)) for ch in ar.CHANNELS]
        mon += [(ar.insert_out(ar.MONITOR_INSERT, ch), PB(ch)) for ch in ar.CHANNELS]
        g = jgraph(*mon, ports=SAMPLER_PORTS)
        self.assertEqual(ar.plan(g, TOPO), [(SAMPLER_PORTS[1 - 1], PB(1)), (SAMPLER_PORTS[2 - 1], PB(2))])
        self.assertTrue(ar.monitor_insert_carrying(g, TOPO))

    def test_the_sampler_never_goes_to_a_loop_input(self):
        looper = tuple(TOPO.loop_in(m, ch) for m in range(2) for ch in ar.CHANNELS)
        g = jgraph(*TODAY, ports=SAMPLER_PORTS + looper)
        self.assertFalse([d for s, d in ar.plan(g, TOPO) if s.startswith(SAMP) and "loop" in d])

    def test_the_sampler_does_not_disturb_any_trunk_or_fanout_answer(self):
        fx = [(S(ch), ar.insert_in(ar.TRUNK_INSERT, ch)) for ch in ar.CHANNELS]
        fx_ports = tuple(ar.insert_out(ar.TRUNK_INSERT, ch) for ch in ar.CHANNELS)
        for label, edges, ports in (("today", TODAY, ()), ("fx", fx, fx_ports)):
            bare = jgraph(*edges, ports=ports)
            withs = jgraph(*edges, *[(SAMPLER_PORTS[ch - 1], PB(ch)) for ch in ar.CHANNELS],
                           ports=ports + SAMPLER_PORTS)
            for fn in (ar.trunk_insert_carrying, ar.monitor_insert_carrying,
                       ar.live_path_ok, ar.doubled):
                self.assertEqual(fn(bare, TOPO), fn(withs, TOPO), f"{label} {fn.__name__}")
            for ch in ar.CHANNELS:
                self.assertEqual(ar.fanout_source(bare, TOPO, ch), ar.fanout_source(withs, TOPO, ch))
                self.assertEqual(ar.surge_paths(bare, TOPO, PB(ch), ch),
                                 ar.surge_paths(withs, TOPO, PB(ch), ch),
                                 "the sampler is not a copy of Surge's signal")

    def test_the_cli_plan_carries_the_sampler_edge_for_the_restore_script(self):
        listing = "\n".join(sorted(jgraph(*TODAY, ports=SAMPLER_PORTS).ports)) + "\n"
        proc = subprocess.run([sys.executable, str(REPO / "patch_browser/audio_routing.py"), "plan"],
                              input=listing, capture_output=True, text=True, timeout=30)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("mpe-sampler:left\tsystem:playback_1", proc.stdout)


# --- 4. the engine unit --------------------------------------------------------

class StartSamplerScript(unittest.TestCase):
    SCRIPT = REPO / "scripts" / "start-sampler.sh"

    def setUp(self):
        self.dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        fake = self.dir / "fluidsynth"
        fake.write_text(f'#!/bin/sh\nprintf "%s\\n" "$@" > "{self.dir}/argv"\n')
        fake.chmod(0o755)
        self.sf2 = self.dir / "x.sf2"
        self.sf2.write_text("sf2")

    def run_script(self, **env):
        base = {"PATH": f"{self.dir}{os.pathsep}{os.environ['PATH']}", "MPE_ENV_FILE": "",
                "MPE_SAMPLER_WIRE": "0", "MPE_SAMPLER_READY_WAIT_S": "0", "HOME": str(self.dir)}
        base.update(env)
        return subprocess.run(["bash", str(self.SCRIPT)], env=base, capture_output=True,
                              text=True, timeout=30)

    def test_the_script_does_not_decide_whether_to_run(self):
        """The unit's gate asks engine_switch; the script only starts the engine."""
        self.assertNotIn("MPE_SAMPLER:", self.SCRIPT.read_text().replace("MPE_SAMPLER_", ""))

    def test_a_missing_soundfont_exits_zero_with_a_clear_line(self):
        p = self.run_script(MPE_SAMPLER="1", MPE_SAMPLER_SF2=str(self.dir / "absent.sf2"))
        self.assertEqual(p.returncode, 0, "non-zero would put the unit in a restart loop")
        self.assertIn("soundfont", (p.stdout + p.stderr).lower())
        self.assertFalse((self.dir / "argv").exists())

    def test_on_starts_fluidsynth_with_the_locked_settings(self):
        p = self.run_script(MPE_SAMPLER="1", MPE_SAMPLER_SF2=str(self.sf2),
                            MPE_SURGE_SAMPLE_RATE="48000")
        self.assertEqual(p.returncode, 0, p.stderr)
        argv = (self.dir / "argv").read_text().split()
        for setting in ("synth.reverb.active=1", "synth.chorus.active=1", "synth.polyphony=16",
                        "synth.cpu-cores=1", "synth.gain=0.2", "synth.lock-memory=1",
                        "audio.jack.autoconnect=0", "audio.jack.id=mpe-sampler",
                        "midi.alsa_seq.id=mpe-sampler"):
            self.assertIn(setting, argv)
        self.assertEqual(argv[argv.index("-a") + 1], "jack")
        self.assertEqual(argv[argv.index("-m") + 1], "alsa_seq")
        self.assertEqual(argv[argv.index("-r") + 1], "48000")
        self.assertEqual(argv[-1], str(self.sf2))

    def test_the_gain_is_one_setting_with_fluidsynths_default(self):
        def gain(**env):
            p = self.run_script(MPE_SAMPLER="1", MPE_SAMPLER_SF2=str(self.sf2), **env)
            self.assertEqual(p.returncode, 0, p.stderr)
            return [a for a in (self.dir / "argv").read_text().split() if a.startswith("synth.gain=")]
        self.assertEqual(gain(), ["synth.gain=0.2"])
        self.assertEqual(gain(MPE_SAMPLER_GAIN="0.55"), ["synth.gain=0.55"])
        self.assertEqual(gain(MPE_SAMPLER_GAIN="loud"), ["synth.gain=0.2"], "junk falls back")
        self.assertEqual(gain(MPE_SAMPLER_GAIN="11"), ["synth.gain=0.2"], "past FluidSynth's 10")

    def _with_jack_ports(self):
        """A `jack_lsp` that lists the engine's ports: the font is in memory."""
        stub = self.dir / "jack_lsp"
        stub.write_text("#!/bin/sh\necho mpe-sampler:left\n")
        stub.chmod(0o755)

    def _marker_after(self, **env):
        marker = self.dir / "ready"
        p = self.run_script(MPE_SAMPLER="1", MPE_SAMPLER_SF2=str(self.sf2), MPE_SAMPLER_READY_FILE=str(marker),
                            MPE_SAMPLER_READY_WAIT_S="5", MPE_SAMPLER_SF2_CHOICE=str(self.dir / "none"), **env)
        self.assertEqual(p.returncode, 0, p.stderr)
        deadline = time.monotonic() + 5
        while not marker.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        return marker

    def test_the_ready_marker_is_written_whenever_the_ports_appear_wired_or_not(self):
        """P8: it used to be written only inside the wiring block, so a unit with
        wiring off never got one and the UI ended in "did not finish loading"."""
        self._with_jack_ports()
        marker = self._marker_after()  # MPE_SAMPLER_WIRE=0 from run_script
        self.assertTrue(marker.exists(), "no marker with wiring off")
        self.assertEqual(marker.read_text(), f"{self.sf2}\n")

    def test_the_script_never_waits_longer_than_the_ui_does(self):
        """P8: two deadlines for one fact. The UI's must not be the shorter."""
        import re

        waits = re.findall(r"MPE_SAMPLER_READY_WAIT_S:-(\d+)", self.SCRIPT.read_text())
        self.assertEqual(len(waits), 1)
        self.assertLessEqual(int(waits[0]), es.LOAD_TIMEOUT_S)

    def test_the_wiring_is_the_only_thing_wiring_off_skips(self):
        text = self.SCRIPT.read_text()
        gate = text.index('"${MPE_SAMPLER_WIRE:-1}" != "0"')
        self.assertLess(text.index('> "$READY_FILE.tmp"'), gate)
        self.assertLess(gate, text.index('"$SCRIPT_DIR/restore-direct-monitor-path.sh"'))

    def test_no_tcp_command_server(self):
        """`-s` opens fluidsynth's TCP command server; the engine must not."""
        self.run_script(MPE_SAMPLER="1", MPE_SAMPLER_SF2=str(self.sf2))
        argv = (self.dir / "argv").read_text().split()
        for flag in argv:
            if flag.startswith("-") and not flag.startswith("--") and "=" not in flag:
                self.assertNotIn("s", flag[1:], flag)
        self.assertNotIn("--server", argv)

    def test_the_unit_follows_the_sibling_pattern(self):
        unit = (REPO / "config" / "mpe-sampler.service").read_text()
        self.assertIn("scripts/start-sampler.sh", unit)
        self.assertIn("EnvironmentFile=-/etc/mpe/mpe.env", unit)
        self.assertIn("After=mpe-jackd.service", unit)
        self.assertIn("PartOf=mpe-jackd.service", unit)
        self.assertIn("Restart=on-failure", unit)
        self.assertIn("restore-direct-monitor-path.sh", unit,
                      "a crashed engine must not leave the routing authority's edges stale")

    def test_the_unit_is_in_the_enable_list_since_0db24096(self):
        out = subprocess.run(["bash", "-c", f'source "{REPO}/scripts/lib/engine-switch-check.sh"; '
                              f'mpe_engine_enable_units "{REPO}/config"'], capture_output=True, text=True,
                             timeout=30, env={"PATH": os.environ["PATH"]}).stdout.split()
        self.assertIn("mpe-sampler", out)

    def run_wrapper(self, *, sampler_env: str, owner: str | None, classic: str = "0"):
        """Run the real wrapper with no ROLI on the bus. The router it would
        exec is a stub that says so."""
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        bin_dir = tmp / "bin"
        bin_dir.mkdir()
        (bin_dir / "lsusb").write_text("#!/bin/sh\nexit 0\n")
        (bin_dir / "lsusb").chmod(0o755)
        fake = tmp / "repo" / "scripts"
        fake.mkdir(parents=True)
        (fake / "mpe-pressure-remap.py").write_text("print('ROUTER STARTED')\n")
        owner_file = tmp / "owner"
        if owner is not None:
            owner_file.write_text(owner)
        env = {"PATH": f"{bin_dir}:{os.environ['PATH']}", "HOME": str(tmp), "MPE_MODULE_REPO": str(tmp / "repo"),
               "MPE_ENGINES_OFF_FILE": str(owner_file), "MPE_ROUTE_CLASSIC": classic,
               "MPE_ENGINES_STATE_FILE": str(tmp / "none")}
        if sampler_env:
            env["MPE_SAMPLER"] = sampler_env
        return subprocess.run(["bash", str(REPO / "scripts" / "start-mpe-pressure-remap.sh")], env=env,
                              capture_output=True, text=True, timeout=60)

    def test_the_router_runs_with_only_a_sampler_attached_whatever_the_owner_switch_says(self):
        for owner in (None, "sampler=on\n", "sampler=off\n"):
            p = self.run_wrapper(sampler_env="1", owner=owner)
            self.assertIn("ROUTER STARTED", p.stdout, f"{owner!r}: {p.stdout}{p.stderr}")

    def test_the_router_idles_out_only_when_the_unit_has_no_sampler_at_all(self):
        p = self.run_wrapper(sampler_env="", owner=None)
        self.assertNotIn("ROUTER STARTED", p.stdout)
        self.assertIn("idle exit 0", p.stdout)
        self.assertEqual(p.returncode, 0)


if __name__ == "__main__":
    unittest.main()
