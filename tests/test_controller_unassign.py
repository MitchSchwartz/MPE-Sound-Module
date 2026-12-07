"""An unassigned controller: Layer on, every slot unticked, it plays nothing.

"Unassigned" is an explicit empty route (`[]` under the device's key in the
routing file). It is not "no saved route": a missing key still falls back to
`MPE_SAMPLER_SOURCES`, then Surge. Layers, each where its decision is made:

1. the store: an empty route is written, read back as (), and kept apart from
   a missing key; files written before this change read the same
2. the decision: an empty route plays nothing, the sampler on or off
3. the daemon: binds no leg, releases what the device held, keeps the port
   open, and publishes the row with no targets
4. scenes: an unassigned route survives save and load

The menu side is in test_midi_routing_modal.py.
"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

# The module, not its test classes: a TestCase bound here would run twice.
from tests import test_midi_routing as tmr  # noqa: E402  (installs the fakes and sys.path)
from tests.test_midi_routing import (  # noqa: E402
    KEYS, KEYS_KEY, LUMI, LUMI_KEY, FakeMidiIn, cfg, classify_port, mr, routing,
)
from patch_browser import rack_scenes as rs  # noqa: E402


class _StoreCase(unittest.TestCase):
    def setUp(self):
        self._dir = tempfile.TemporaryDirectory()
        self.addCleanup(self._dir.cleanup)
        self.path = Path(self._dir.name) / "routing.json"


# --- 1. the store ------------------------------------------------------------------

class Store(_StoreCase):
    def test_an_empty_route_is_stored_as_an_empty_list_and_read_back_as_empty(self):
        routing.set_route(LUMI_KEY, (), self.path, multi=True)
        self.assertEqual(json.loads(self.path.read_text())["routes"], {LUMI_KEY: []})
        self.assertEqual(routing.load_routes(self.path), {LUMI_KEY: ()})

    def test_an_unassigned_device_is_distinct_from_a_device_with_no_route(self):
        routing.set_route(LUMI_KEY, (), self.path)
        routes = routing.load_routes(self.path)
        self.assertIn(LUMI_KEY, routes)
        self.assertNotIn(KEYS_KEY, routes)

    def test_set_routes_takes_an_empty_route_too(self):
        routing.set_routes({LUMI_KEY: (), KEYS_KEY: ("surge",)}, {LUMI_KEY: True}, self.path)
        self.assertEqual(routing.load_routes(self.path), {LUMI_KEY: (), KEYS_KEY: ("surge",)})

    def test_files_from_before_read_exactly_as_they_did(self):
        self.path.write_text(json.dumps({
            "routes": {LUMI_KEY: "sampler", KEYS_KEY: ["surge", "sampler_b"], "bad": ["surge", "bogus"],
                       "x": 3, "old": "surge"},
            "multi": {KEYS_KEY: True},
        }))
        self.assertEqual(routing.load_routes(self.path), {
            LUMI_KEY: ("sampler_a",), KEYS_KEY: ("surge", "sampler_b"), "old": ("surge",),
        })
        self.assertEqual(routing.load_multi(self.path), {KEYS_KEY: True})

    def test_a_live_row_with_no_targets_is_kept_and_reads_as_unassigned(self):
        live = self.path.parent / "devices.state"
        routing.write_live_devices(
            [{"key": LUMI_KEY, "name": "LUMI", "kind": "mpe", "target": None, "targets": [], "bound": True}],
            sampler_enabled=True, path=live,
        )
        rows = routing.read_live_devices(live).devices
        self.assertEqual([r["key"] for r in rows], [LUMI_KEY])
        self.assertEqual(routing.row_targets(rows[0]), ())

    def test_a_live_row_that_names_nothing_at_all_is_still_dropped(self):
        live = self.path.parent / "devices.state"
        live.write_text(json.dumps({"sampler_enabled": True, "devices": [{"key": LUMI_KEY, "name": "LUMI"}]}))
        self.assertEqual(routing.read_live_devices(live).devices, ())


# --- 2. the decision -----------------------------------------------------------------

class Decision(unittest.TestCase):
    def test_an_empty_route_plays_nothing(self):
        c = cfg(routes={LUMI_KEY: ()})
        self.assertEqual(mr.route_targets(LUMI, c), ())
        self.assertEqual(mr.sampler_targets(LUMI, c), frozenset())
        self.assertEqual(mr.route_targets(KEYS, c), ("surge",), "another device is untouched")

    def test_an_empty_route_survives_with_routes(self):
        self.assertEqual(dict(cfg(routes={LUMI_KEY: []}).routes), {LUMI_KEY: ()})

    def test_an_empty_route_still_plays_nothing_with_the_sampler_off(self):
        """Off sends every sampler route to Surge; an explicit unassign holds."""
        self.assertEqual(mr.route_targets(LUMI, cfg(routes={LUMI_KEY: ()}, enabled=False)), ())

    def test_an_excluded_port_still_plays_surge(self):
        self.assertEqual(
            mr.route_targets(LUMI, cfg(routes={LUMI_KEY: ()}), extra_exclusions=("lumi",)), ("surge",),
        )

    def test_bind_sources_for_an_unassigned_port_makes_no_leg(self):
        legs = mr.bind_sources(LUMI, classify_port(LUMI), sampler=cfg(routes={LUMI_KEY: ()}))
        self.assertEqual(legs, [])

    def test_the_menu_row_of_an_unassigned_port_has_no_targets(self):
        rows = mr.routable_devices(
            [LUMI], {LUMI: []}, sampler=cfg(routes={LUMI_KEY: ()}), classify=classify_port,
        )
        self.assertEqual((rows[0]["targets"], rows[0]["target"], rows[0]["bound"]), ([], None, True))


# --- 3. the daemon ----------------------------------------------------------------------

class DaemonUnassign(tmr.RoutingDaemon):
    def unassign(self, key):
        self.route(key, ())

    def legs_of(self, port):
        return [b for b in self.daemon._bindings if b.port_name == port]

    def test_an_unassigned_device_binds_nothing_and_its_port_stays_open(self):
        self.tick()
        lumi_in = self.midi_in(LUMI)
        keys_binding = self.binding(KEYS)
        self.unassign(LUMI_KEY)
        self.tick()
        self.assertEqual(self.legs_of(LUMI), [])
        self.assertEqual(lumi_in.closed, 0)
        self.assertEqual(len(FakeMidiIn.instances), 2, "no port was reopened")
        self.assertIs(self.binding(KEYS), keys_binding, "the other device was not touched")
        lumi_in.callback([0x92, 60, 100])
        self.assertTrue(self.daemon._queue.empty(), "its notes go nowhere")

    def test_unassigning_releases_the_notes_held_on_surge(self):
        self.tick()
        self.midi_in(LUMI).callback([0x92, 60, 100])
        self.daemon._drain_queue()
        self.surge.clear()
        self.unassign(LUMI_KEY)
        self.tick()
        self.assertEqual(self.surge, [[0x82, 60, 0]])

    def test_unassigning_releases_the_notes_held_on_the_sampler(self):
        self.route(KEYS_KEY, "sampler")
        self.route(LUMI_KEY, "sampler")
        self.tick()
        keys, lumi = self.binding(KEYS), self.binding(LUMI)
        keys.apply([0x90, 60, 100], 0.0)
        lumi.apply([0x90, 72, 100], 0.0)
        out = self.daemon._sampler_out
        out.sent.clear()
        self.unassign(KEYS_KEY)
        self.tick()
        self.assertEqual([m[1] for m in out.sent if m[0] & 0xF0 == 0x80], [60], out.sent)
        self.assertTrue(keys.retired)
        self.assertFalse(lumi.retired)

    def test_the_menu_is_told_the_device_plays_nothing(self):
        self.tick()
        self.unassign(LUMI_KEY)
        self.tick()
        rows = {r["key"]: r for r in self.live_rows()}
        self.assertEqual(rows[LUMI_KEY]["targets"], [])
        self.assertTrue(rows[LUMI_KEY]["bound"])
        self.assertEqual(routing.row_targets(
            next(r for r in routing.read_live_devices(self.live).devices if r["key"] == LUMI_KEY)), ())

    def test_assigning_again_binds_the_slot_on_the_open_port(self):
        self.tick()
        self.unassign(LUMI_KEY)
        self.tick()
        self.route(LUMI_KEY, "sampler")
        self.tick()
        self.assertEqual([b.target for b in self.legs_of(LUMI)], ["sampler_a"])
        self.assertEqual(len(FakeMidiIn.instances), 2, "no port was reopened")

    def test_an_unassigned_device_present_at_startup_opens_with_no_leg(self):
        self.unassign(LUMI_KEY)
        self.daemon = self.module.PressureRemapDaemon()
        self.daemon._out = mock.Mock(send_message=lambda m: self.surge.append(list(m)))
        self.tick()
        self.assertEqual(self.legs_of(LUMI), [])
        self.assertEqual(len(self.daemon._inputs), 2)
        self.route(LUMI_KEY, "surge")
        self.tick()
        self.assertEqual([b.target for b in self.legs_of(LUMI)], ["surge"])


class DaemonUnassignSamplerOff(tmr.RoutingDaemon):
    # Its own copy of the switch fixture: subclassing OwnerSwitchesSamplerOff
    # would run that class's tests again here.
    def setUp(self):
        super().setUp()
        from patch_browser import engine_switch

        self.sw = engine_switch
        self.switch_file = self.live.parent / "engines-switch"
        self.daemon._sampler_switch = engine_switch.CachedDecision("sampler", self.switch_file)

    flip = tmr.OwnerSwitchesSamplerOff.flip

    def test_the_owner_switching_the_sampler_off_does_not_send_it_to_surge(self):
        self.route(LUMI_KEY, ())
        self.tick()
        self.flip(True)
        self.tick()
        self.assertFalse(self.daemon._sampler_cfg.enabled, "the switch took")
        self.assertEqual([b for b in self.daemon._bindings if b.port_name == LUMI], [])


# --- 4. scenes ----------------------------------------------------------------------------

class Scenes(unittest.TestCase):
    def test_an_unassigned_route_survives_save_and_load(self):
        state = rs.SceneState(routes={LUMI_KEY: (), KEYS_KEY: ("surge",)}, multi={LUMI_KEY: True})
        scene = rs.RackScene("s1", "One", state.saved())
        self.assertEqual(dict(scene.state.routes), {LUMI_KEY: (), KEYS_KEY: ("surge",)})
        back = rs.scene_from_dict(json.loads(json.dumps(rs.scene_to_dict(scene))))
        self.assertEqual(dict(back.state.routes), {LUMI_KEY: (), KEYS_KEY: ("surge",)})
        self.assertIn(LUMI_KEY, rs.named_devices(back))


if __name__ == "__main__":
    unittest.main()
