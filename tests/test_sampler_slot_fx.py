"""Per-slot effects and level: Sampler B has its own route, levels and voice
files, its own mod-wheel router and its own effect sender on its channel."""

from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from unittest import mock

from tests.fake_pygame import install_fake_pygame

install_fake_pygame()

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "scripts"))
sys.path.insert(0, str(REPO))

import midi_router as mr  # noqa: E402
from patch_browser import engine_slots as es  # noqa: E402
from patch_browser import fx_policy as fxp  # noqa: E402
from patch_browser import midi_routing as routing  # noqa: E402
from patch_browser import sampler_fx as fx  # noqa: E402
from patch_browser.json_store import atomic_write_json  # noqa: E402
from tests.test_midi_routing import KEYS  # noqa: E402
from tests.test_sampler import CLASSIC  # noqa: E402
from tests.test_sampler_slots import SlotRouter  # noqa: E402

A, B = es.SLOT_A, es.SLOT_B


class SlotFilePaths(unittest.TestCase):
    def setUp(self):
        run = self.enterContext(__import__("tempfile").TemporaryDirectory())
        self.enterContext(mock.patch.dict(os.environ, {"MPE_RUN_DIR": run}))
        self.run = Path(run)

    def test_a_keeps_its_names_and_b_adds_a_suffix(self):
        self.assertEqual(fx.fx_route_path(), self.run / "sampler-fx-route.json")
        self.assertEqual(fx.fx_levels_path(), self.run / "sampler-fx-levels.json")
        self.assertEqual(fx.voice_path(), self.run / "sampler-voice.json")
        self.assertEqual(fx.fx_route_path(A), fx.fx_route_path())
        self.assertEqual(fx.fx_route_path(B), self.run / "sampler-fx-route-b.json")
        self.assertEqual(fx.fx_levels_path(B), self.run / "sampler-fx-levels-b.json")
        self.assertEqual(fx.voice_path(B), self.run / "sampler-voice-b.json")


class SlotFxCase(SlotRouter):
    """A router with a route, levels and voice file per slot, and the engine up
    with both fonts loaded."""

    env = {"MPE_SAMPLER": "1"}

    def setUp(self):
        import tempfile

        files = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.files = {
            slot: {"route": files / f"route-{n}.json", "levels": files / f"levels-{n}.json",
                   "voice": files / f"voice-{n}.json"}
            for slot, n in ((A, "a"), (B, "b"))
        }
        for name, key in (("fx_route_path", "route"), ("fx_levels_path", "levels"), ("voice_path", "voice")):
            patcher = mock.patch.object(fx, name, side_effect=lambda slot=A, key=key: self.files[slot][key])
            patcher.start()
            self.addCleanup(patcher.stop)
        super().setUp()
        self.pick(A, 0, 0)
        self.pick(B, 0, 0)
        self.write_marker((self.font_a, 0), (self.font_b, 4096))
        self.out = self.start()
        self.settled()
        self.now = 1000.0
        self.tock()
        self.out.sent.clear()

    def tock(self):
        self.now += 1.0
        self.daemon._refresh_sampler_fx(self.now)

    def publish(self, slot, *, mask=0b11, levels=(1.0, 1.0), depth=None, stamp="d1", cc1="surge"):
        route = {"cc1": cc1, "mask": mask, "levels": list(levels) + [1.0] * 5}
        if depth is not None:
            route.update(depth_request=depth, depth_stamp=stamp)
        atomic_write_json(self.files[slot]["route"], route)

    def on(self, channel):
        return [m for m in self.out.sent if m[0] & 0x0F == channel]

    def put_voice(self, slot, data, bank=0, program=0):
        """A voice file for the slot's preset: the router sends its level only
        while that is the preset on the engine."""
        font = self.font_a if slot == A else self.font_b
        atomic_write_json(self.files[slot]["voice"], {"preset": f"{es.font_key(font)}@{bank}:{program}", **data})


class EffectsPerSlot(SlotFxCase):
    def test_bs_route_is_sent_on_bs_channel_and_not_as(self):
        self.publish(B, depth=0.5)
        self.tock()
        self.assertEqual(self.out.sent, [[0xB1, 91, 64], [0xB1, 93, 64]])

    def test_as_route_is_sent_on_as_channel_and_not_bs(self):
        self.publish(A, depth=0.5)
        self.tock()
        self.assertEqual(self.out.sent, [[0xB0, 91, 64], [0xB0, 93, 64]])

    def test_the_two_slots_hold_different_depths(self):
        self.publish(A, depth=1.0, mask=0b01)
        self.publish(B, depth=0.5, mask=0b10)
        self.tock()
        self.assertEqual(self.on(0), [[0xB0, 91, 127], [0xB0, 93, 0]])
        self.assertEqual(self.on(1), [[0xB1, 91, 0], [0xB1, 93, 64]])

    def test_the_depth_in_force_is_published_to_each_slots_own_file(self):
        self.publish(B, depth=0.25)
        self.tock()
        self.assertEqual(fxp.read_levels(self.files[B]["levels"]).depth, 0.25)
        self.assertFalse(self.files[A]["levels"].exists() and fxp.read_levels(self.files[A]["levels"]).depth == 0.25)

    def test_b_has_its_own_wheel_router_on_its_own_files(self):
        router = self.daemon._slot_fx[B].router
        self.assertIsNot(router, self.daemon._sampler_fx)
        self.assertEqual(router._path, self.files[B]["route"])
        self.assertIs(self.daemon._sampler_cfg.wheel_for(B), router)
        self.assertIs(self.daemon._sampler_cfg.wheel_for(A), self.daemon._sampler_fx)

    def test_a_restarted_engine_gets_both_slots_effects_again(self):
        self.publish(A, depth=0.5)
        self.publish(B, depth=0.25)
        self.tock()
        self.out.sent.clear()
        self.daemon._sampler_outage("engine restarted")
        self.tick()
        self.tock()
        self.assertEqual(self.on(0)[-2:], [[0xB0, 91, 64], [0xB0, 93, 64]])
        self.assertEqual(self.on(1)[-2:], [[0xB1, 91, 32], [0xB1, 93, 32]])

    def test_nothing_goes_to_b_while_the_engine_has_no_font_for_it(self):
        self.write_marker((self.font_a, 0))
        self.daemon._sampler_outage("engine restarted")
        self.tick()
        self.out.sent.clear()
        self.publish(B, depth=0.5)
        self.tock()
        self.assertEqual(self.on(1), [])

    def test_b_is_given_everything_when_its_font_arrives(self):
        self.write_marker((self.font_a, 0))
        self.daemon._sampler_outage("engine restarted")
        self.tick()
        self.publish(B, depth=0.5)
        self.put_voice(B, {"cc7": 60})
        self.tock()
        self.out.sent.clear()
        self.write_marker((self.font_a, 0), (self.font_b, 4096))
        self.tick()
        self.tock()
        self.assertIn([0xB1, 91, 64], self.out.sent)
        self.assertIn([0xB1, 7, 60], self.out.sent)


class LevelPerSlot(SlotFxCase):
    def test_bs_level_is_cc7_on_bs_channel_only(self):
        self.put_voice(B, {"cc7": 50})
        self.tock()
        self.assertEqual(self.out.sent, [[0xB1, 7, 50]])
        self.out.sent.clear()
        self.tock()
        self.assertEqual(self.out.sent, [], "unchanged: not sent again")

    def test_as_level_does_not_move_b(self):
        self.put_voice(A, {"cc7": 70})
        self.tock()
        self.assertEqual(self.out.sent, [[0xB0, 7, 70]])

    def test_bs_tail_is_a_soundfont_nrpn_on_bs_channel(self):
        self.put_voice(B, {"cc7": 100, "tail_tc": 1200})
        self.tock()
        nrpn = [m for m in self.out.sent if m[1] != 7]
        self.assertEqual(nrpn[:6], [[0xB1, 101, 127], [0xB1, 100, 127], [0xB1, 38, 88],
                                    [0xB1, 99, 120], [0xB1, 98, 36], [0xB1, 6, 68]])
        self.assertTrue(all(m[0] == 0xB1 for m in self.out.sent))

    def test_a_restarted_engine_is_given_bs_level_and_tail_again(self):
        self.put_voice(B, {"cc7": 70, "tail_tc": -600})
        self.tock()
        self.out.sent.clear()
        self.daemon._sampler_outage("engine restarted")
        self.tick()
        self.tock()
        self.assertIn([0xB1, 7, 70], self.out.sent)
        self.assertEqual([m[2] for m in self.on(1) if m[1] == 98], [36, 38])

    def test_a_new_preset_on_b_publishes_its_level_and_it_is_sent(self):
        self.put_voice(B, {"cc7": 70})
        self.tock()
        self.pick(B, 8, 24)
        self.tick()
        self.out.sent.clear()
        self.put_voice(B, {"cc7": 40}, 8, 24)  # the new preset's Norm
        self.tock()
        self.assertEqual(self.out.sent, [[0xB1, 7, 40]])


class LayeredWheel(SlotFxCase):
    """Decision 7: a layered controller's CC 1 goes to every slot it plays, each
    through that slot's own Patch mod / Effect switch."""

    def legs(self):
        cfg = self.daemon._sampler_cfg.with_routes({routing.device_key(KEYS): ["sampler_a", "sampler_b"]})
        self.daemon._sampler_cfg = cfg
        return mr.bind_sources(KEYS, CLASSIC, sampler=cfg)

    def test_each_leg_has_its_own_slots_wheel(self):
        a, b = self.legs()
        self.assertIs(a.wheel, self.daemon._sampler_fx)
        self.assertIs(b.wheel, self.daemon._slot_fx[B].router)

    def test_the_wheel_goes_through_a_switch_per_slot(self):
        self.publish(A, cc1="fx", levels=(1.0, 0.5))
        self.publish(B, cc1="surge")
        self.tock()
        self.out.sent.clear()
        a, b = self.legs()
        for leg in (a, b):
            self.daemon._handle_incoming(leg, [0xB0, 1, 64], self.now)
        self.assertEqual(self.on(0), [[0xB0, 91, 64], [0xB0, 93, 32]], "A: the wheel is the effect depth")
        self.assertIn([0xB1, 1, 64], self.on(1))
        self.assertNotIn(91, [m[1] for m in self.on(1)], "B: Patch mod, CC 1 reaches the engine")

    def test_the_other_way_round(self):
        self.publish(A, cc1="surge")
        self.publish(B, cc1="fx", levels=(0.5, 1.0))
        self.tock()
        self.out.sent.clear()
        a, b = self.legs()
        for leg in (a, b):
            self.daemon._handle_incoming(leg, [0xB0, 1, 100], self.now)
        self.assertIn([0xB0, 1, 100], self.on(0))
        self.assertEqual([m for m in self.on(1) if m[1] != 1][:2], [[0xB1, 91, 50], [0xB1, 93, 100]])

    def test_the_patch_mod_fader_on_b_sends_cc1_on_bs_channel(self):
        route = {"cc1": "surge", "mask": 0, "patch_mod": 80, "patch_mod_stamp": "p1", "patch_mod_at": 1.0}
        atomic_write_json(self.files[B]["route"], route)
        self.tock()
        self.assertIn([0xB1, 1, 80], self.out.sent)
        self.assertNotIn([0xB0, 1, 80], self.out.sent)
