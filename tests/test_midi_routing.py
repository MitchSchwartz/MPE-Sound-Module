"""Per-device routing: which input goes to Surge and which to the sampler.

The decision is `midi_router.sampler_targets`, and there is still exactly one.
What changed is its input: a saved routing (`patch_browser.midi_routing`) now
outranks the `MPE_SAMPLER_SOURCES` env list, which outranks the default (Surge).
Exclusions and `MPE_SAMPLER=0` still beat everything.

Layers, each tested where its decision is made:

1. the store: key, atomic write, corrupt-file fallback
2. the decision: precedence and the overrides that beat it
3. the daemon: detects a change by mtime, rebinds only what changed, releases
   notes on the old target, publishes what is connected

The touch modal that writes the store is tested in test_midi_routing_modal.py.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

from tests.fake_pygame import install_fake_pygame

install_fake_pygame()

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "scripts"))
sys.path.insert(0, str(REPO))

import midi_router as mr  # noqa: E402
from midi_device import KIND_CLASSIC, KIND_MPE, Classification, classify_port  # noqa: E402
from patch_browser import midi_routing as routing  # noqa: E402
from patch_browser.pressure_midi import remap_midi_message  # noqa: E402
from tests.test_sampler import SAMPLER_PORT, DaemonCase, FakeMidiOut  # noqa: E402

LUMI = "LUMI Keys BLOCK:LUMI Keys BLOCK MIDI 1 32:0"
LUMI_KEY = "LUMI Keys BLOCK:LUMI Keys BLOCK MIDI 1"
KEYS = "Keystation 61:Keystation 61 MIDI 1 24:0"
KEYS_KEY = "Keystation 61:Keystation 61 MIDI 1"
LOOPER = "mpe-looper:sooperlooper 130:0"
THROUGH = "Midi Through:Midi Through Port-0 14:0"
APC_MK1 = "APC MINI:APC MINI MIDI 1 16:0"

CLASSIC = Classification(kind=KIND_CLASSIC, reason="test", member_channels=())


def cfg(*, routes=None, sources=(), enabled=True):
    base = mr.SamplerConfig(enabled=enabled, sources=tuple(sources))
    return base.with_routes(routes or {})


# --- 1. the store --------------------------------------------------------------

class DeviceKey(unittest.TestCase):
    def test_alsa_client_and_port_numbers_are_stripped(self):
        self.assertEqual(routing.device_key(LUMI), LUMI_KEY)

    def test_the_number_inside_the_name_survives(self):
        self.assertEqual(routing.device_key(KEYS), KEYS_KEY)
        self.assertEqual(routing.device_key("Port 2 MIDI 1 128:3"), "Port 2 MIDI 1")

    def test_a_replug_on_another_client_number_is_the_same_device(self):
        self.assertEqual(
            routing.device_key("LUMI Keys BLOCK:LUMI Keys BLOCK MIDI 1 32:0"),
            routing.device_key("LUMI Keys BLOCK:LUMI Keys BLOCK MIDI 1 44:0"),
        )

    def test_a_name_with_no_numbers_is_unchanged(self):
        self.assertEqual(routing.device_key("Virtual Thing"), "Virtual Thing")


class StoreCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.path = Path(self._tmp.name) / "routing.json"


class StoreIO(StoreCase):
    def test_missing_file_is_no_routes(self):
        self.assertEqual(routing.load_routes(self.path), {})

    def test_set_route_round_trips(self):
        routing.set_route(LUMI_KEY, "sampler", self.path)
        routing.set_route(KEYS_KEY, "surge", self.path)
        self.assertEqual(
            routing.load_routes(self.path),
            {LUMI_KEY: ("sampler_a",), KEYS_KEY: ("surge",)},
        )

    def test_set_route_keeps_the_other_devices(self):
        routing.set_route(LUMI_KEY, "sampler", self.path)
        routing.set_route(KEYS_KEY, "sampler", self.path)
        routing.set_route(LUMI_KEY, "surge", self.path)
        self.assertEqual(
            routing.load_routes(self.path),
            {LUMI_KEY: ("surge",), KEYS_KEY: ("sampler_a",)},
        )

    def test_an_unknown_target_is_refused_not_stored(self):
        with self.assertRaises(ValueError):
            routing.set_route(LUMI_KEY, "fluidsynth", self.path)
        self.assertFalse(self.path.exists())

    def test_a_corrupt_file_reads_as_no_routes(self):
        self.path.write_text("{not json")
        self.assertEqual(routing.load_routes(self.path), {})

    def test_a_wrong_shape_reads_as_no_routes(self):
        for body in ('[]', '{"routes": []}', '{"routes": {"a": 3}}', '"x"'):
            self.path.write_text(body)
            self.assertEqual(routing.load_routes(self.path), {}, body)

    def test_one_bad_entry_does_not_discard_the_good_ones(self):
        self.path.write_text(json.dumps({"routes": {LUMI_KEY: "sampler", "x": "bogus"}}))
        self.assertEqual(routing.load_routes(self.path), {LUMI_KEY: ("sampler_a",)})

    def test_a_failed_write_leaves_the_old_file_and_no_temp_file(self):
        routing.set_route(LUMI_KEY, "sampler", self.path)
        before = self.path.read_text()
        with mock.patch("patch_browser.json_store.os.replace", side_effect=OSError("disk")):
            with self.assertRaises(OSError):
                routing.set_route(KEYS_KEY, "sampler", self.path)
        self.assertEqual(self.path.read_text(), before)
        self.assertEqual([p.name for p in self.path.parent.iterdir()], [self.path.name])

    def test_the_write_goes_through_a_temp_file_and_rename(self):
        with mock.patch("patch_browser.json_store.os.replace", wraps=os.replace) as replace:
            routing.set_route(LUMI_KEY, "sampler", self.path)
        (src, dst), _ = replace.call_args
        self.assertEqual(Path(dst), self.path)
        self.assertNotEqual(Path(src), self.path)

    def test_stamp_is_none_without_a_file_and_changes_with_it(self):
        self.assertIsNone(routing.store_stamp(self.path))
        routing.set_route(LUMI_KEY, "sampler", self.path)
        self.assertIsNotNone(routing.store_stamp(self.path))

    def test_the_persistent_file_is_in_home_not_on_tmpfs(self):
        """It must survive a reboot: the gig depends on routing staying put."""
        self.assertEqual(routing.ROUTING_FILE.parent, Path.home())
        self.assertFalse(str(routing.ROUTING_FILE).startswith("/run"))
        self.assertTrue(str(routing.LIVE_DEVICES_FILE).startswith("/run/mpe"))


class RouteModel(StoreCase):
    """Release 1, step 1: a route names one target or several."""

    def stored(self):
        return json.loads(self.path.read_text())

    def test_the_targets_are_surge_and_two_sampler_slots(self):
        self.assertEqual(routing.TARGETS, ("surge", "sampler_a", "sampler_b"))

    def test_a_single_target_is_still_written_as_a_string(self):
        routing.set_route(LUMI_KEY, "surge", self.path)
        self.assertEqual(self.stored()["routes"][LUMI_KEY], "surge")
        routing.set_route(KEYS_KEY, ["sampler_b"], self.path)
        self.assertEqual(self.stored()["routes"][KEYS_KEY], "sampler_b")

    def test_sampler_a_alone_is_written_as_the_legacy_name_old_code_knows(self):
        routing.set_route(LUMI_KEY, "sampler_a", self.path)
        routing.set_route(KEYS_KEY, ["sampler_a"], self.path)
        self.assertEqual(self.stored()["routes"], {LUMI_KEY: "sampler", KEYS_KEY: "sampler"})
        self.assertEqual(routing.load_routes(self.path),
                         {LUMI_KEY: ("sampler_a",), KEYS_KEY: ("sampler_a",)})
        routing.set_route(LUMI_KEY, "surge", self.path)
        self.assertEqual(self.stored()["routes"][KEYS_KEY], "sampler", "rewriting another row keeps it")

    def test_several_targets_are_written_as_a_list_in_slot_order(self):
        routing.set_route(LUMI_KEY, ["sampler_b", "surge"], self.path)
        self.assertEqual(self.stored()["routes"][LUMI_KEY], ["surge", "sampler_b"])
        self.assertEqual(routing.load_routes(self.path), {LUMI_KEY: ("surge", "sampler_b")})

    def test_the_old_sampler_name_reads_as_sampler_a(self):
        self.path.write_text(json.dumps({"routes": {LUMI_KEY: "sampler", KEYS_KEY: ["surge", "sampler"]}}))
        self.assertEqual(
            routing.load_routes(self.path),
            {LUMI_KEY: ("sampler_a",), KEYS_KEY: ("surge", "sampler_a")},
        )

    def test_a_bad_list_is_skipped_and_the_good_routes_survive(self):
        self.path.write_text(json.dumps({"routes": {
            LUMI_KEY: ["surge", "bogus"], "x": 3, "ok": ["sampler_b", "sampler_a"],
        }}))
        self.assertEqual(routing.load_routes(self.path), {"ok": ("sampler_a", "sampler_b")})

    def test_an_unknown_route_is_refused_not_stored(self):
        for bad in (["surge", "fluidsynth"], "fluidsynth", ""):
            with self.assertRaises(ValueError):
                routing.set_route(LUMI_KEY, bad, self.path)
        self.assertFalse(self.path.exists())

    def test_toggled_ticks_and_unticks_in_slot_order(self):
        self.assertEqual(routing.toggled(("surge",), "sampler_b"), ("surge", "sampler_b"))
        self.assertEqual(routing.toggled(("sampler_b", "surge"), "sampler_b"), ("surge",))
        self.assertEqual(routing.toggled(("sampler_a",), "surge"), ("surge", "sampler_a"))

    def test_unticking_the_last_slot_leaves_the_controller_unassigned(self):
        self.assertEqual(routing.toggled(("surge",), "surge"), ())
        self.assertEqual(routing.toggled(("sampler_b",), "sampler_b"), ())
        self.assertEqual(routing.toggled((), "sampler_a"), ("sampler_a",))

    def test_the_multi_flag_is_per_device_and_survives_a_route_change(self):
        self.assertEqual(routing.load_multi(self.path), {})
        routing.set_route(LUMI_KEY, ["surge", "sampler_a"], self.path, multi=True)
        routing.set_route(KEYS_KEY, "surge", self.path)
        routing.set_route(LUMI_KEY, "sampler_a", self.path)
        self.assertEqual(routing.load_multi(self.path), {LUMI_KEY: True})
        routing.set_route(LUMI_KEY, "sampler_a", self.path, multi=False)
        self.assertEqual(routing.load_multi(self.path), {})

    def test_a_file_with_no_multi_key_reads_as_single_everywhere(self):
        routing.set_route(LUMI_KEY, "surge", self.path)
        self.assertEqual(routing.load_multi(self.path), {})

    def test_live_rows_gain_targets_and_keep_target_as_the_first(self):
        routing.write_live_devices(
            [{"key": "a", "name": "A", "targets": ["sampler_a", "surge"], "target": "sampler_a"}],
            sampler_enabled=True, path=self.path)
        row = routing.read_live_devices(self.path).devices[0]
        self.assertEqual(row["targets"], ["surge", "sampler_a"])
        self.assertEqual(row["target"], "surge")

    def test_an_older_row_with_only_a_target_still_reads(self):
        self.path.write_text(json.dumps({"sampler_enabled": True, "devices": [
            {"key": "a", "target": "sampler"}, {"key": "b", "target": "surge"}, {"key": "c", "target": "x"}]}))
        rows = routing.read_live_devices(self.path).devices
        self.assertEqual([(r["key"], r["target"], r["targets"]) for r in rows],
                         [("a", "sampler_a", ["sampler_a"]), ("b", "surge", ["surge"])])


# --- 2. the decision -----------------------------------------------------------

class Precedence(unittest.TestCase):
    def test_store_beats_env_in_both_directions(self):
        c = cfg(sources=("lumi",), routes={LUMI_KEY: "surge", KEYS_KEY: "sampler"})
        self.assertFalse(mr.sampler_targets(LUMI, c), "store says surge; env says sampler")
        self.assertTrue(mr.sampler_targets(KEYS, c), "store says sampler; env is silent")

    def test_env_applies_where_the_store_is_silent(self):
        c = cfg(sources=("lumi",), routes={KEYS_KEY: "surge"})
        self.assertTrue(mr.sampler_targets(LUMI, c))

    def test_default_is_surge(self):
        self.assertFalse(mr.sampler_targets(LUMI, cfg()))

    def test_exclusion_beats_a_stored_sampler_route(self):
        for port in (THROUGH, APC_MK1, LOOPER):
            c = cfg(routes={routing.device_key(port): "sampler"})
            self.assertFalse(mr.sampler_targets(port, c), port)
        c = cfg(routes={LUMI_KEY: "sampler"})
        self.assertFalse(mr.sampler_targets(LUMI, c, extra_exclusions=("lumi",)))

    def test_sampler_off_forces_surge_whatever_the_store_says(self):
        c = cfg(enabled=False, routes={LUMI_KEY: "sampler"}, sources=("lumi",))
        self.assertFalse(mr.sampler_targets(LUMI, c))
        self.assertEqual(mr.bind_source(LUMI, CLASSIC, sampler=c).target, mr.TARGET_SURGE)

    def test_from_env_never_reads_the_store(self):
        self.assertEqual(dict(mr.SamplerConfig.from_env({"MPE_SAMPLER": "1"}).routes), {})

    def test_the_target_constants_have_one_home(self):
        self.assertIs(mr.TARGET_SAMPLER_A, routing.TARGET_SAMPLER_A)
        self.assertIs(mr.TARGET_SURGE, routing.TARGET_SURGE)

    def test_bind_and_select_follow_the_store(self):
        c = cfg(routes={KEYS_KEY: "sampler"})
        self.assertEqual(mr.bind_source(KEYS, CLASSIC, sampler=c).target, mr.TARGET_SAMPLER_A)
        picked = mr.select_router_ports(
            [LUMI, KEYS], route_classic=False, is_mpe_port=lambda n: "lumi" in n.lower(), sampler=c
        )
        self.assertEqual(picked, [LUMI, KEYS])

    def test_negative_control_no_store_is_todays_behaviour(self):
        env_only = mr.SamplerConfig(enabled=True, sources=("drum pad",))
        with_empty_store = env_only.with_routes({})
        for port in (LUMI, KEYS, "Drum Pad MIDI 1", THROUGH, LOOPER):
            self.assertEqual(
                mr.sampler_targets(port, env_only),
                mr.sampler_targets(port, with_empty_store),
            )
        self.assertTrue(mr.sampler_targets("Drum Pad MIDI 1", with_empty_store))
        self.assertFalse(mr.sampler_targets(KEYS, with_empty_store))


class SamplerTargets(unittest.TestCase):
    """Release 1, step 2: the one decision names the sampler slots a port plays."""

    A, B = mr.TARGET_SAMPLER_A, mr.TARGET_SAMPLER_B

    def test_a_saved_route_names_the_slots(self):
        c = cfg(routes={LUMI_KEY: "sampler_b", KEYS_KEY: ["surge", "sampler_a", "sampler_b"]})
        self.assertEqual(mr.sampler_targets(LUMI, c), frozenset({self.B}))
        self.assertEqual(mr.sampler_targets(KEYS, c), frozenset({self.A, self.B}))

    def test_a_surge_only_route_plays_no_slot(self):
        self.assertEqual(mr.sampler_targets(LUMI, cfg(routes={LUMI_KEY: "surge"})), frozenset())

    def test_the_env_list_means_sampler_a_and_never_b(self):
        c = cfg(sources=("lumi",))
        self.assertEqual(mr.sampler_targets(LUMI, c), frozenset({self.A}))
        self.assertEqual(mr.sampler_targets(KEYS, c), frozenset())

    def test_a_saved_route_beats_the_env_list_for_slots_too(self):
        c = cfg(sources=("lumi",), routes={LUMI_KEY: "sampler_b"})
        self.assertEqual(mr.sampler_targets(LUMI, c), frozenset({self.B}))

    def test_off_and_excluded_ports_play_no_slot(self):
        routes = {LUMI_KEY: ["sampler_a", "sampler_b"], routing.device_key(LOOPER): "sampler_b"}
        self.assertEqual(mr.sampler_targets(LUMI, cfg(enabled=False, routes=routes)), frozenset())
        self.assertEqual(mr.sampler_targets(LOOPER, cfg(routes=routes)), frozenset())
        self.assertEqual(mr.sampler_targets(LUMI, cfg(routes=routes), extra_exclusions=("lumi",)), frozenset())

    def test_route_targets_says_whether_surge_plays_too(self):
        c = cfg(routes={LUMI_KEY: ["surge", "sampler_b"], KEYS_KEY: "sampler_a"})
        self.assertEqual(mr.route_targets(LUMI, c), ("surge", self.B))
        self.assertEqual(mr.route_targets(KEYS, c), (self.A,))
        self.assertEqual(mr.route_targets("Other 1:Other MIDI 1 9:0", c), ("surge",))
        self.assertEqual(mr.route_targets(LUMI, cfg(enabled=False, routes={LUMI_KEY: "sampler_b"})), ("surge",))

    def test_a_binding_for_a_b_only_route_is_a_b_binding_on_bs_channel(self):
        c = mr.SamplerConfig(enabled=True, channel=0, channel_b=4).with_routes({KEYS_KEY: "sampler_b"})
        b = mr.bind_source(KEYS, CLASSIC, sampler=c)
        self.assertEqual((b.target, b.channel, b.targets_sampler), (self.B, 4, True))
        self.assertEqual(b.apply([0x90, 60, 100], 0.0)[-1], [0x94, 60, 100])


class SamplerChannels(unittest.TestCase):
    """A is MPE_SAMPLER_CHANNEL (default 1), B is MPE_SAMPLER_B_CHANNEL (default 2);
    channel 10 is the drum channel and neither slot may use it."""

    def env(self, **kw):
        import contextlib
        import io

        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            c = mr.SamplerConfig.from_env({k: v for k, v in kw.items()})
        return c, err.getvalue()

    def test_defaults_are_channel_1_for_a_and_channel_2_for_b(self):
        c, log = self.env()
        self.assertEqual((c.channel, c.channel_b), (0, 1))
        self.assertEqual((c.channel_for(mr.TARGET_SAMPLER_A), c.channel_for(mr.TARGET_SAMPLER_B)), (0, 1))
        self.assertEqual(log, "")

    def test_each_slot_reads_its_own_variable(self):
        c, log = self.env(MPE_SAMPLER_CHANNEL="3", MPE_SAMPLER_B_CHANNEL="5")
        self.assertEqual((c.channel, c.channel_b, log), (2, 4, ""))

    def test_channel_10_is_refused_for_either_slot_with_a_log_line(self):
        c, log = self.env(MPE_SAMPLER_CHANNEL="10")
        self.assertEqual((c.channel, c.channel_b), (0, 1))
        self.assertIn("MPE_SAMPLER_CHANNEL", log)
        self.assertIn("10", log)
        c, log = self.env(MPE_SAMPLER_B_CHANNEL="10")
        self.assertEqual((c.channel, c.channel_b), (0, 1))
        self.assertIn("MPE_SAMPLER_B_CHANNEL", log)

    def test_the_same_channel_for_both_slots_keeps_a_and_moves_b(self):
        c, log = self.env(MPE_SAMPLER_CHANNEL="5", MPE_SAMPLER_B_CHANNEL="5")
        self.assertEqual((c.channel, c.channel_b), (4, 0))
        self.assertIn("MPE_SAMPLER_B_CHANNEL", log)
        self.assertIn("channel 1", log)

    def test_a_on_bs_default_channel_keeps_a_and_moves_b_to_the_lowest_free(self):
        c, log = self.env(MPE_SAMPLER_CHANNEL="2")
        self.assertEqual((c.channel, c.channel_b), (1, 0))
        self.assertNotEqual(log, "")

    def test_b_moves_past_a_when_a_is_channel_1(self):
        # A on 1 with B explicitly on 1 -> B takes channel 2.
        c, _ = self.env(MPE_SAMPLER_CHANNEL="1", MPE_SAMPLER_B_CHANNEL="1")
        self.assertEqual((c.channel, c.channel_b), (0, 1))

    def test_b_never_lands_on_channel_10(self):
        # Only reachable if channels 1-9 were all taken; the rule skips 10 anyway.
        self.assertEqual(mr.lowest_free_channel(taken=set(range(9))), 10)

    def test_a_bad_b_channel_is_bs_default_and_says_so(self):
        c, log = self.env(MPE_SAMPLER_B_CHANNEL="ten")
        self.assertEqual(c.channel_b, 1)
        self.assertIn("MPE_SAMPLER_B_CHANNEL", log)


class RoutableDevices(unittest.TestCase):
    def rows(self, ports, bound=None, **kw):
        return mr.routable_devices(
            ports,
            bound or {},
            sampler=kw.pop("sampler", cfg()),
            extra_exclusions=(),
            classify=lambda name: classify_port(name),
        )

    def test_a_row_carries_key_name_kind_target_and_bound(self):
        rows = self.rows([LUMI, KEYS], sampler=cfg(routes={KEYS_KEY: "sampler"}))
        self.assertEqual(rows[0], {
            "key": LUMI_KEY, "name": "LUMI Keys BLOCK MIDI 1",
            "kind": KIND_MPE, "target": "surge", "targets": ["surge"], "bound": False,
        })
        self.assertEqual(rows[1]["target"], "sampler_a")
        self.assertEqual(rows[1]["targets"], ["sampler_a"])
        self.assertEqual(rows[1]["kind"], KIND_CLASSIC)

    def test_the_looper_and_other_excluded_ports_are_not_listed(self):
        rows = self.rows([LUMI, LOOPER, THROUGH, APC_MK1])
        self.assertEqual([r["key"] for r in rows], [LUMI_KEY])

    def test_the_looper_stays_bound_by_the_router_and_is_only_hidden_from_the_menu(self):
        """Hiding the looper from the menu must not change what the live router
        binds: its port still reaches Surge as it did before the menu existed."""
        import midi_device
        self.assertFalse(midi_device.is_router_excluded(LOOPER))
        self.assertFalse(midi_device.is_routable_controller(LOOPER))
        self.assertEqual(mr.select_router_ports(
            [LUMI, LOOPER], route_classic=True, is_mpe_port=lambda n: False), [LUMI, LOOPER])

    def test_a_keyboards_editor_port_is_not_listed_but_stays_bound(self):
        """The VI61's settings port is not an instrument: no menu row, and the
        router binds it as before."""
        import midi_device
        vi61 = "VI61:VI61 In 28:0"
        editor = "VI61:VI61 EDITOR In 28:1"
        rows = self.rows([vi61, editor])
        self.assertEqual([r["name"] for r in rows], ["VI61 In"])
        self.assertFalse(midi_device.is_router_excluded(editor))
        self.assertTrue(midi_device.is_routable_controller(vi61))

    def test_two_identical_controllers_are_one_row(self):
        rows = self.rows([LUMI, LUMI.replace("32:0", "33:0")])
        self.assertEqual(len(rows), 1)

    def test_a_bound_row_reports_the_bindings_target_and_kind(self):
        binding = mr.bind_source(KEYS, CLASSIC, sampler=cfg(routes={KEYS_KEY: "sampler"}))
        rows = self.rows([KEYS], bound={KEYS: binding})
        self.assertTrue(rows[0]["bound"])
        self.assertEqual(rows[0]["target"], "sampler_a")
        self.assertEqual(rows[0]["kind"], KIND_CLASSIC, "the controller's kind, not 'sampler'")


# --- 3. the daemon -------------------------------------------------------------

class FakeMidiIn:
    instances: list["FakeMidiIn"] = []

    def __init__(self):
        self.callback = None
        self.set_calls = 0
        self.cancelled = 0
        self.closed = 0
        self.deleted = 0
        self.opened = None
        FakeMidiIn.instances.append(self)

    def open_port(self, index):
        self.opened = index

    def set_callback(self, fn, data=None):
        self.callback = fn
        self.set_calls += 1

    def cancel_callback(self):
        self.cancelled += 1

    def close_port(self):
        self.closed += 1

    def delete(self):
        self.deleted += 1


class RoutingDaemon(DaemonCase):
    env = {"MPE_SAMPLER": "1"}

    def setUp(self):
        FakeMidiIn.instances = []
        super().setUp()
        self.store = self.routing_file
        self.live = self.live_devices_file
        self.module.ROUTE_CLASSIC = True
        FakeMidiOut.ports = [SAMPLER_PORT]
        fake = types.SimpleNamespace(MidiOut=FakeMidiOut, MidiIn=FakeMidiIn)
        p = mock.patch.dict(sys.modules, {"rtmidi": fake})
        p.start()
        self.addCleanup(p.stop)
        self.ports = [LUMI, KEYS]
        self.probe = mock.Mock(get_ports=lambda: list(self.ports))
        self._bump = 0

    # helpers
    def tick(self):
        self.daemon._next_reconnect_check = 0.0
        self.daemon._maybe_reconnect_inputs(self.probe)

    def route(self, key, target):
        routing.set_route(key, target, self.store)
        # Distinct mtime even on a coarse-clock filesystem.
        self._bump += 1
        stamp = 1_700_000_000 + self._bump
        os.utime(self.store, (stamp, stamp))

    def live_rows(self):
        return json.loads(self.live.read_text())["devices"]

    def binding(self, port):
        return next(b for b in self.daemon._bindings if b.port_name == port)

    def midi_in(self, port):
        return self.daemon._inputs[[b.port_name for b in self.daemon._bindings].index(port)]


class OwnerSwitchesSamplerOff(RoutingDaemon):
    """D-4: the owner's switch turns the sampler off without losing routing choices."""

    def setUp(self):
        super().setUp()
        from patch_browser import engine_switch

        self.sw = engine_switch
        self.switch_file = self.live.parent / "engines-switch"
        self.daemon._sampler_switch = engine_switch.CachedDecision("sampler", self.switch_file)

    def flip(self, off):
        self.sw.set_off("sampler", off, self.switch_file)
        self._bump += 1
        stamp = 1_800_000_000 + self._bump
        os.utime(self.switch_file, (stamp, stamp))

    def test_owner_off_sends_sampler_routes_to_surge_and_keeps_the_choice(self):
        self.route(LUMI_KEY, "sampler")
        self.tick()
        self.assertTrue(self.binding(LUMI).targets_sampler)
        self.flip(True)
        self.tick()
        self.assertFalse(self.binding(LUMI).targets_sampler, "falls back to Surge")
        self.assertEqual(routing.load_routes().get(LUMI_KEY), ("sampler_a",), "the choice is kept")

    def test_switching_back_on_returns_the_route(self):
        self.route(LUMI_KEY, "sampler")
        self.flip(True)
        self.tick()
        self.assertFalse(self.binding(LUMI).targets_sampler)
        self.flip(False)
        self.tick()
        self.assertTrue(self.binding(LUMI).targets_sampler)

    def test_a_route_already_in_force_survives_off_and_on(self):
        """The saved route is loaded and live BEFORE the switch moves, then off,
        then on: the routes file never changes, so nothing reloads it. A switch
        that dropped the loaded routes would leave the controller on Surge."""
        self.route(LUMI_KEY, "sampler")
        self.tick()
        self.assertTrue(self.binding(LUMI).targets_sampler)
        self.flip(True)
        self.tick()
        self.assertFalse(self.binding(LUMI).targets_sampler)
        self.flip(False)
        self.tick()
        self.assertTrue(self.binding(LUMI).targets_sampler, "returns without any change to the routes file")

    def test_the_menu_is_told_when_the_sampler_is_off(self):
        self.tick()
        self.flip(True)
        self.tick()
        self.assertFalse(json.loads(self.live.read_text()).get("sampler_enabled", True))

    def test_an_owner_off_sampler_is_still_published_as_present(self):
        """The touch UI keeps the Sampler slot (it reads Off) while the unit has
        a sampler, so the owner can switch it back on."""
        self.tick()
        self.flip(True)
        self.tick()
        published = json.loads(self.live.read_text())
        self.assertFalse(published["sampler_enabled"])
        self.assertTrue(published["sampler_provisioned"])


class StartupAndNegativeControl(RoutingDaemon):
    env = {"MPE_SAMPLER": "1", "MPE_SAMPLER_SOURCES": "keystation"}

    def test_no_store_file_means_env_then_surge_exactly_as_before(self):
        self.tick()
        self.assertFalse(self.binding(LUMI).targets_sampler)
        self.assertTrue(self.binding(KEYS).targets_sampler)

    def test_a_store_present_at_startup_is_applied_on_the_first_bind(self):
        self.route(LUMI_KEY, "sampler")
        self.route(KEYS_KEY, "surge")
        self.daemon = self.module.PressureRemapDaemon()
        self.daemon._out = mock.Mock(send_message=lambda m: self.surge.append(list(m)))
        self.tick()
        self.assertTrue(self.binding(LUMI).targets_sampler)
        self.assertFalse(self.binding(KEYS).targets_sampler)

    def test_a_corrupt_store_falls_back_to_env(self):
        self.store.write_text("{broken")
        self.daemon = self.module.PressureRemapDaemon()
        self.daemon._out = mock.Mock(send_message=lambda m: self.surge.append(list(m)))
        self.tick()
        self.assertTrue(self.binding(KEYS).targets_sampler)
        self.assertFalse(self.binding(LUMI).targets_sampler)

    def test_deleting_the_store_returns_to_env(self):
        self.route(KEYS_KEY, "surge")
        self.daemon = self.module.PressureRemapDaemon()
        self.daemon._out = mock.Mock(send_message=lambda m: self.surge.append(list(m)))
        self.tick()
        self.assertFalse(self.binding(KEYS).targets_sampler)
        self.store.unlink()
        self.tick()
        self.assertTrue(self.binding(KEYS).targets_sampler)


class RebindOnChange(RoutingDaemon):
    def test_only_the_changed_device_is_rebound(self):
        self.tick()
        lumi_in, keys_in = self.midi_in(LUMI), self.midi_in(KEYS)
        keys_binding = self.binding(KEYS)
        lumi_calls = lumi_in.set_calls
        self.route(LUMI_KEY, "sampler")
        self.tick()
        self.assertTrue(self.binding(LUMI).targets_sampler)
        self.assertEqual(lumi_in.set_calls, lumi_calls + 1, "its callback moved to a new binding")
        self.assertEqual(lumi_in.closed, 0, "and its port stayed open")
        self.assertIs(self.binding(KEYS), keys_binding, "the other device was not touched")
        self.assertEqual((keys_in.set_calls, keys_in.cancelled, keys_in.closed), (1, 0, 0))
        self.assertEqual(len(FakeMidiIn.instances), 2, "no port was reopened")

    def test_the_new_binding_is_what_the_devices_messages_now_use(self):
        self.tick()
        self.route(LUMI_KEY, "sampler")
        self.tick()
        self.midi_in(LUMI).callback([0x91, 60, 100])
        binding, raw = self.daemon._queue.get_nowait()
        self.assertTrue(binding.targets_sampler)
        self.assertEqual(raw, [0x91, 60, 100])

    def test_moving_off_surge_releases_the_held_notes_there_first(self):
        self.tick()
        keys = self.binding(KEYS)
        keys.apply([0x90, 60, 100], 0.0)   # a held classic note on Surge
        held = keys.translator.all_notes_off()
        self.assertEqual(len(held), 1)
        keys.apply([0x90, 60, 100], 0.0)
        self.surge.clear()
        out = self.daemon._sampler_out
        out.sent.clear()
        self.route(KEYS_KEY, "sampler")
        self.tick()
        self.assertTrue(any(m[0] & 0xF0 == 0x80 and m[2] == 0 for m in self.surge), self.surge)
        self.assertEqual(out.sent, [], "nothing is sent to the sampler for a Surge release")

    def test_moving_off_the_sampler_ends_only_that_devices_notes(self):
        self.route(KEYS_KEY, "sampler")
        self.route(LUMI_KEY, "sampler")
        self.tick()
        keys, lumi = self.binding(KEYS), self.binding(LUMI)
        keys.apply([0x90, 60, 100], 0.0)
        lumi.apply([0x90, 72, 100], 0.0)
        out = self.daemon._sampler_out
        out.sent.clear()
        self.route(KEYS_KEY, "surge")
        self.tick()
        note_offs = [m for m in out.sent if m[0] & 0xF0 == 0x80]
        self.assertEqual([m[1] for m in note_offs], [60], out.sent)
        self.assertNotIn(mr.sampler_all_notes_off_messages()[0], out.sent)
        self.assertFalse(self.binding(KEYS).targets_sampler)
        out.sent.clear()
        lumi.apply([0x80, 72, 0], 0.0)  # the other device still owns its note
        self.assertEqual(self.daemon._sampler_cfg.swell._held, set())

    def test_a_move_or_an_input_close_never_resets_expression_under_ringing_tails(self):
        self.route(KEYS_KEY, "sampler")
        self.tick()
        keys = self.binding(KEYS)
        self.daemon._emit_to_sampler(keys, [0x90, 60, 100])
        self.daemon._emit_to_sampler(keys, [0xD0, 20])
        out = self.daemon._sampler_out
        out.sent.clear()
        self.route(KEYS_KEY, "surge")
        self.tick()
        full = [m for m in out.sent if m[0] & 0xF0 == 0xB0 and m[1] == 11 and m[2] == 127]
        self.assertEqual(full, [], out.sent)
        self.route(KEYS_KEY, "sampler")
        self.tick()
        self.daemon._emit_to_sampler(self.binding(KEYS), [0x90, 62, 100])
        out.sent.clear()
        self.daemon._close_inputs()
        self.assertEqual([m for m in out.sent if m[1] == 11], [], "closing the inputs ends notes, it does not lift the tails")
        self.assertIn([0xB0, 123, 0], out.sent)

    def test_moving_a_device_with_nothing_held_sends_nothing_to_the_sampler(self):
        self.route(KEYS_KEY, "sampler")
        self.tick()
        out = self.daemon._sampler_out
        out.sent.clear()
        self.route(KEYS_KEY, "surge")
        self.tick()
        self.assertEqual(out.sent, [])

    def test_moving_to_surge_resets_the_zone_as_a_fresh_bind_does(self):
        self.route(KEYS_KEY, "sampler")
        self.tick()
        self.surge.clear()
        self.route(KEYS_KEY, "surge")
        self.tick()
        self.assertEqual(self.surge, self.binding(KEYS).translator.zone_reset())
        self.assertTrue(self.surge)

    def test_an_mpe_device_moving_off_surge_ends_its_voices_there(self):
        """No translator tracks an MPE device's notes, so its binding records
        what it held and the move ends exactly those, never CC 123 on every
        channel (which ended the other controllers' notes too: C5)."""
        self.tick()
        self.midi_in(LUMI).callback([0x92, 60, 100])
        self.daemon._drain_queue()
        self.surge.clear()
        self.route(LUMI_KEY, "sampler")
        self.tick()
        self.assertEqual(self.surge, [[0x82, 60, 0]])

    def test_an_unchanged_store_is_not_even_read(self):
        self.tick()
        self.route(LUMI_KEY, "sampler")
        self.tick()
        with mock.patch.object(self.module, "load_routes", wraps=routing.load_routes) as load:
            self.tick()
            self.tick()
        load.assert_not_called()

    def test_a_rewrite_that_changes_no_target_rebinds_nothing(self):
        self.tick()
        self.route(LUMI_KEY, "surge")        # explicit, but the same as the default
        before = list(self.daemon._bindings)
        calls = [i.set_calls for i in self.daemon._inputs]
        self.tick()
        self.assertTrue(all(a is b for a, b in zip(before, self.daemon._bindings)))
        self.assertEqual([i.set_calls for i in self.daemon._inputs], calls)

    def test_a_change_costs_no_subprocess_and_no_thread(self):
        self.tick()
        self.route(LUMI_KEY, "sampler")
        with mock.patch("subprocess.run") as run, mock.patch("subprocess.Popen") as popen, \
                mock.patch("threading.Thread") as thread:
            self.tick()
        run.assert_not_called()
        popen.assert_not_called()
        thread.assert_not_called()

    def test_the_stat_sits_inside_the_existing_reconnect_throttle(self):
        self.tick()
        self.route(LUMI_KEY, "sampler")
        self.daemon._next_reconnect_check = float("inf")
        self.daemon._maybe_reconnect_inputs(self.probe)
        self.assertFalse(self.binding(LUMI).targets_sampler, "not looked at until the next poll")

    def test_an_excluded_port_never_follows_a_store_route(self):
        self.ports = [LUMI, KEYS, LOOPER]
        self.route(routing.device_key(LOOPER), "sampler")
        self.tick()
        self.assertEqual(sorted(b.port_name for b in self.daemon._bindings), sorted([LUMI, KEYS, LOOPER]))
        self.assertFalse(self.binding(LOOPER).targets_sampler, "the looper is not routable")

    def test_a_route_to_an_unselected_port_binds_it(self):
        """Classic routing off: a keyboard is not bound until it is sent to the sampler."""
        self.module.ROUTE_CLASSIC = False
        self.tick()
        self.assertEqual([b.port_name for b in self.daemon._bindings], [LUMI])
        self.route(KEYS_KEY, "sampler")
        self.tick()
        self.assertTrue(self.binding(KEYS).targets_sampler)


class SamplerOffDaemon(RoutingDaemon):
    env = {"MPE_SAMPLER": "0"}

    def test_a_stored_sampler_route_is_ignored(self):
        self.route(KEYS_KEY, "sampler")
        self.daemon = self.module.PressureRemapDaemon()
        self.daemon._out = mock.Mock(send_message=lambda m: self.surge.append(list(m)))
        self.tick()
        self.assertFalse(self.binding(KEYS).targets_sampler)
        self.assertEqual(FakeMidiOut.instances, [])

    def test_the_live_state_says_the_sampler_is_off(self):
        self.tick()
        self.assertFalse(json.loads(self.live.read_text())["sampler_enabled"])

    def test_a_unit_without_a_sampler_publishes_it_as_absent(self):
        self.tick()
        self.assertFalse(json.loads(self.live.read_text())["sampler_provisioned"])


class LiveState(RoutingDaemon):
    def test_published_once_the_inputs_are_bound(self):
        self.tick()
        self.assertEqual(self.live_rows(), [
            {"key": LUMI_KEY, "name": "LUMI Keys BLOCK MIDI 1",
             "kind": "mpe", "target": "surge", "targets": ["surge"], "bound": True},
            {"key": KEYS_KEY, "name": "Keystation 61 MIDI 1",
             "kind": "classic", "target": "surge", "targets": ["surge"], "bound": True},
        ])
        self.assertTrue(json.loads(self.live.read_text())["sampler_enabled"])

    def test_the_looper_and_through_ports_are_never_published(self):
        self.ports = [LUMI, LOOPER, THROUGH]
        self.tick()
        self.assertEqual([r["key"] for r in self.live_rows()], [LUMI_KEY])

    def test_a_route_change_republishes_the_target(self):
        self.tick()
        self.route(KEYS_KEY, "sampler")
        self.tick()
        targets = {r["key"]: r["target"] for r in self.live_rows()}
        self.assertEqual(targets, {LUMI_KEY: "surge", KEYS_KEY: "sampler_a"})

    def test_an_unplug_republishes_the_list(self):
        self.tick()
        self.ports = [LUMI]
        self.tick()
        self.assertEqual([r["key"] for r in self.live_rows()], [LUMI_KEY])

    def test_an_unbound_controller_is_listed_and_marked_unbound(self):
        self.module.ROUTE_CLASSIC = False
        self.tick()
        rows = {r["key"]: r for r in self.live_rows()}
        self.assertTrue(rows[LUMI_KEY]["bound"])
        self.assertFalse(rows[KEYS_KEY]["bound"])

    def test_an_unchanged_bus_does_not_rewrite_the_file(self):
        self.tick()
        stamp = self.live.stat().st_mtime_ns
        with mock.patch.object(self.module, "write_live_devices") as write:
            self.tick()
            self.tick()
        write.assert_not_called()
        self.assertEqual(self.live.stat().st_mtime_ns, stamp)

    def test_no_inputs_publishes_an_empty_list(self):
        self.ports = []
        self.tick()
        self.assertEqual(self.live_rows(), [])


# --- 4. one input, several legs ------------------------------------------------

class SamplerLegs(unittest.TestCase):
    """Release 1, step 3: a sampler leg carries notes and CCs, never the
    controller's own bank select or program change."""

    def leg(self, slot, channel_a=0, channel_b=1, name=KEYS):
        c = mr.SamplerConfig(enabled=True, channel=channel_a, channel_b=channel_b).with_routes({routing.device_key(name): slot})
        return mr.bind_source(name, CLASSIC, sampler=c)

    def test_program_change_bank_msb_and_bank_lsb_are_dropped_on_both_slots(self):
        for slot in ("sampler_a", "sampler_b"):
            b = self.leg(slot)
            self.assertEqual(b.apply([0xC0, 5], 0.0), [], slot)
            self.assertEqual(b.apply([0xC3, 5], 0.0), [], slot)
            self.assertEqual(b.apply([0xB0, 0, 3], 0.0), [], slot)
            self.assertEqual(b.apply([0xB2, 32, 1], 0.0), [], slot)

    def test_other_controllers_and_notes_still_pass_on_the_slots_channel(self):
        a, b = self.leg("sampler_a"), self.leg("sampler_b")
        self.assertEqual(a.apply([0xB3, 7, 90], 0.0), [[0xB0, 7, 90]])
        self.assertEqual(b.apply([0xB3, 7, 90], 0.0), [[0xB1, 7, 90]])
        self.assertEqual(b.apply([0x90, 60, 100], 0.0)[-1], [0x91, 60, 100])
        self.assertEqual(b.apply([0xE5, 0, 64], 0.0), [[0xE1, 0, 64]])

    def test_the_surge_leg_still_forwards_program_change_as_before(self):
        surge = mr.bind_source(LUMI, Classification(kind=KIND_MPE, reason="t", member_channels=tuple(range(1, 16))),
                               sampler=cfg(routes={LUMI_KEY: ["surge", "sampler_a"]}), target="surge")
        self.assertEqual(surge.target, "surge")
        self.assertEqual(surge.apply([0xC0, 5], 0.4), [remap_midi_message([0xC0, 5], 0.4)])

    def test_bind_sources_makes_one_leg_per_target_in_slot_order(self):
        c = mr.SamplerConfig(enabled=True, channel=0, channel_b=1).with_routes({KEYS_KEY: ["sampler_b", "surge", "sampler_a"]})
        legs = mr.bind_sources(KEYS, CLASSIC, sampler=c)
        self.assertEqual([(l.target, l.channel) for l in legs], [("surge", None), ("sampler_a", 0), ("sampler_b", 1)])
        self.assertIsNotNone(legs[0].translator, "the Surge leg is the ordinary classic path")
        self.assertIsNone(legs[1].translator)

    def test_bind_sources_for_a_single_target_is_the_one_binding_it_always_was(self):
        for routes, target in (({}, "surge"), ({KEYS_KEY: "sampler_a"}, "sampler_a")):
            legs = mr.bind_sources(KEYS, CLASSIC, sampler=cfg(routes=routes))
            self.assertEqual([l.target for l in legs], [target])

    def test_the_surge_leg_of_a_layered_route_is_byte_identical_to_a_surge_only_binding(self):
        import random

        c = mr.SamplerConfig(enabled=True).with_routes({KEYS_KEY: ["surge", "sampler_a", "sampler_b"]})
        layered = mr.bind_sources(KEYS, CLASSIC, sampler=c)[0]
        solo = mr.bind_source(KEYS, CLASSIC, sampler=cfg())
        self.assertEqual((layered.target, solo.target), ("surge", "surge"))
        rng = random.Random(5)
        for _ in range(400):
            raw = [rng.choice((0x90, 0x80, 0xB0, 0xD0, 0xE0, 0xC0)) | rng.randrange(16),
                   rng.randrange(1, 128), rng.randrange(128)]
            self.assertEqual(layered.apply(list(raw), 0.4), solo.apply(list(raw), 0.4), raw)

    def test_the_two_slots_do_not_share_held_notes(self):
        c = mr.SamplerConfig(enabled=True, channel=0, channel_b=1).with_routes({KEYS_KEY: ["sampler_a", "sampler_b"]})
        a, b = mr.bind_sources(KEYS, CLASSIC, sampler=c)
        a.apply([0x90, 60, 100], 0.0)
        b.apply([0x90, 60, 100], 0.0)
        self.assertEqual(c.swell.release_owner(KEYS, 0), [[0x80, 60, 0]])
        self.assertEqual(c.swell_for("sampler_b").release_owner(KEYS, 1), [[0x81, 60, 0]])


class FanOut(RoutingDaemon):
    """One input port driving Surge, Sampler A and Sampler B at once."""

    def setUp(self):
        super().setUp()
        self.ports = [LUMI, KEYS]
        # Sampler B plays only once the engine has its font (the ready marker
        # lists it): otherwise its channel would sound the first font.
        from patch_browser import engine_slots
        from tests.sf2_builder import make_sf2

        tmp = Path(self._tmp.name)
        font = make_sf2(tmp / "b.sf2", [(0, 0, "Strings")])
        patcher = mock.patch.object(engine_slots, "CHOICE_FILE_B", tmp / "sf-choice-b")
        patcher.start()
        self.addCleanup(patcher.stop)
        engine_slots.set_choice(font, slot=engine_slots.SLOT_B)
        self.ready_file.write_text(f"{engine_slots.effective_soundfont().path}\t0\n{font}\t4096\n")
        self.daemon = self.module.PressureRemapDaemon()  # reads Sampler B's choice at start
        self.daemon._out = mock.Mock(send_message=lambda m: self.surge.append(list(m)))

    def legs(self, port):
        return next(legs for legs in self.daemon._legs if legs[0].port_name == port)

    def targets(self, port):
        return [l.target for l in self.legs(port)]

    def input_for(self, port):
        return self.daemon._inputs[next(i for i, legs in enumerate(self.daemon._legs) if legs[0].port_name == port)]

    def play(self, port, raw):
        self.input_for(port).callback(list(raw))
        self.daemon._drain_queue()

    def sampler_out(self):
        return self.daemon._sampler_out

    def ready(self):
        self.tick()
        self.daemon._drain_queue()  # the engine's first effects go out here
        self.sampler_out().sent.clear()
        self.surge.clear()

    def test_a_layered_route_binds_one_leg_per_target(self):
        self.route(KEYS_KEY, ["surge", "sampler_a", "sampler_b"], )
        self.tick()
        self.assertEqual(self.targets(KEYS), ["surge", "sampler_a", "sampler_b"])
        self.assertEqual(self.targets(LUMI), ["surge"])
        self.assertEqual(len(self.daemon._inputs), 2, "one port each, however many legs")
        self.assertEqual([b.port_name for b in self.daemon._bindings].count(KEYS), 3)

    def test_a_layered_note_goes_to_every_leg(self):
        self.route(KEYS_KEY, ["surge", "sampler_a", "sampler_b"])
        self.ready()
        self.play(KEYS, [0x90, 60, 100])
        sent = self.sampler_out().sent
        self.assertIn([0x90, 60, 100], sent)
        self.assertIn([0x91, 60, 100], sent)
        self.assertTrue(any(m[0] & 0xF0 == 0x90 and m[1] == 60 for m in self.surge), self.surge)

    def test_surges_cc1_rewrite_does_not_reach_the_sampler_leg(self):
        class Scaling:
            """Stands in for Cc1Router pickup: rewrites the value in place."""
            def refresh(self, now):
                pass

            def consume(self, raw, source=None):
                raw[2] = 10
                return False

        self.route(KEYS_KEY, ["surge", "sampler_a"])
        self.ready()
        self.daemon._cc1 = Scaling()
        self.play(KEYS, [0xB0, 1, 100])
        wheel = [m for m in self.sampler_out().sent if m[0] & 0xF0 == 0xB0 and m[1] == 1]
        self.assertEqual([m[2] for m in wheel], [100], wheel)

    def test_a_note_queued_for_a_leg_that_is_then_removed_is_dropped(self):
        self.route(KEYS_KEY, ["surge", "sampler_a", "sampler_b"])
        self.ready()
        self.input_for(KEYS).callback([0x90, 60, 100])  # queued, not yet handled
        self.route(KEYS_KEY, ["surge", "sampler_a"])
        self.tick()
        self.daemon._drain_queue()
        self.assertIn([0x90, 60, 100], self.sampler_out().sent, "A, which stayed, plays it")
        self.assertNotIn([0x91, 60, 100], self.sampler_out().sent, "B's leg was released")
        self.assertEqual(self.daemon._sampler_cfg.swell_for("sampler_b")._held, set(), "nothing left hanging on B")

    def test_a_layered_controllers_program_change_reaches_neither_slot(self):
        self.route(KEYS_KEY, ["surge", "sampler_a", "sampler_b"])
        self.ready()
        for raw in ([0xC0, 7], [0xB0, 0, 2], [0xB0, 32, 1]):
            self.play(KEYS, raw)
        self.assertEqual(self.sampler_out().sent, [])

    def test_a_b_only_route_plays_only_on_bs_channel_and_not_surge(self):
        self.route(KEYS_KEY, "sampler_b")
        self.ready()
        self.play(KEYS, [0x90, 62, 90])
        self.assertEqual(self.sampler_out().sent, [[0x91, 62, 90]])
        self.assertEqual(self.surge, [])

    def test_the_menu_is_told_every_target_a_device_plays(self):
        self.route(KEYS_KEY, ["surge", "sampler_b"])
        self.tick()
        row = next(r for r in self.live_rows() if r["key"] == KEYS_KEY)
        self.assertEqual((row["target"], row["targets"]), ("surge", ["surge", "sampler_b"]))

    def test_the_same_targets_in_another_spelling_do_not_rebind(self):
        self.route(KEYS_KEY, ["sampler_a", "surge"])
        self.tick()
        before = list(self.legs(KEYS))
        calls = self.input_for(KEYS).set_calls
        self.route(KEYS_KEY, ["surge", "sampler_a"])
        self.tick()
        self.assertEqual(self.input_for(KEYS).set_calls, calls)
        self.assertTrue(all(a is b for a, b in zip(before, self.legs(KEYS))))

    def test_rebinding_keeps_the_legs_that_stay_and_releases_only_those_that_left(self):
        self.route(KEYS_KEY, ["surge", "sampler_a", "sampler_b"])
        self.ready()
        self.play(KEYS, [0x90, 60, 100])
        surge_leg, a_leg, b_leg = self.legs(KEYS)
        self.sampler_out().sent.clear()
        self.surge.clear()
        calls = self.input_for(KEYS).set_calls
        self.route(KEYS_KEY, ["surge", "sampler_b"])
        self.tick()
        self.assertEqual(self.targets(KEYS), ["surge", "sampler_b"])
        self.assertIs(self.legs(KEYS)[0], surge_leg)
        self.assertIs(self.legs(KEYS)[1], b_leg)
        self.assertEqual(self.input_for(KEYS).set_calls, calls + 1)
        note_offs = [m for m in self.sampler_out().sent if m[0] & 0xF0 == 0x80]
        self.assertEqual(note_offs, [[0x80, 60, 0]], "only Sampler A's note ended, on A's channel")
        self.assertEqual(self.surge, [], "Surge's held note was not touched")
        self.assertEqual(surge_leg.translator.all_notes_off() != [], True, "and is still held")
        self.assertEqual(self.daemon._sampler_cfg.swell_for("sampler_b")._held, {(KEYS, 0, 60)})

    def test_adding_a_target_leaves_the_existing_leg_and_its_notes_alone(self):
        self.route(KEYS_KEY, "sampler_a")
        self.ready()
        self.play(KEYS, [0x90, 60, 100])
        a_leg = self.legs(KEYS)[0]
        self.sampler_out().sent.clear()
        self.route(KEYS_KEY, ["sampler_a", "sampler_b"])
        self.tick()
        self.assertEqual(self.targets(KEYS), ["sampler_a", "sampler_b"])
        self.assertIs(self.legs(KEYS)[0], a_leg)
        self.assertEqual([m for m in self.sampler_out().sent if m[0] & 0xF0 == 0x80], [])

    def test_closing_the_inputs_clears_every_leg(self):
        self.route(KEYS_KEY, ["surge", "sampler_a", "sampler_b"])
        self.tick()
        self.daemon._close_inputs()
        self.assertEqual((self.daemon._legs, self.daemon._bindings), ([], []))


if __name__ == "__main__":
    unittest.main()
