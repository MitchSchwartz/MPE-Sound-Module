"""A8: a slot's CC 7 goes out only for the preset the router has put on the
engine, straight after that preset's bank select and program change, whichever
file arrives first."""

from __future__ import annotations

import unittest

from tests.fake_pygame import install_fake_pygame

install_fake_pygame()

from patch_browser import engine_slots as es  # noqa: E402
from patch_browser.json_store import atomic_write_json  # noqa: E402
from tests import test_sampler_breath as tb  # noqa: E402

A, B = es.SLOT_A, es.SLOT_B


class CC7Gate(tb.GateRig):
    def level(self, bank, program, cc7, *, slot=A):
        atomic_write_json(self.files[slot]["voice"],
                          {"cc7": cc7, "tail_tc": 0, "preset": self.key(bank, program, slot), "breath": False})
        self.tock()

    def cc7s(self, channel=0):
        return [m for m in self.out.sent if m[0] == 0xB0 | channel and m[1] == 7]

    def settle_x(self):
        """Preset X = 0:0 playing at CC 7 80, a note held, then the sent log cleared."""
        self.level(0, 0, 80)
        self.assertEqual(self.cc7s(), [[0xB0, 7, 80]])
        self.hold()
        self.out.sent.clear()

    def sequence(self, channel=0):
        return [m for m in self.out.sent if m[0] & 0x0F == channel and (m[0] & 0xF0 in (0xB0, 0xC0))
                and m[1:2] not in ([123], [64], [11])]

    def test_a8_voice_file_first_no_cc7_before_the_program_change(self):
        self.settle_x()
        self.level(0, 24, 50)  # the voice file for Y arrives; the router is still on X
        self.assertEqual(self.cc7s(), [], "Y's level must not land on the still-sounding X")
        self.pick(A, 0, 24)
        self.out.sent.clear()
        self.tick()  # the choice file is read: bank, program, then Y's CC 7
        self.assertEqual(self.sequence(), [*self.preset(0, 24, 0), [0xB0, 7, 50]])

    def test_a8_choice_file_first_the_cc7_follows_when_the_voice_file_arrives(self):
        self.settle_x()
        self.pick(A, 0, 24)
        self.tick()  # the router is on Y; the voice file still describes X
        self.assertEqual(self.cc7s(), [])
        self.out.sent.clear()
        self.level(0, 24, 50)
        self.assertEqual(self.sequence(), [[0xB0, 7, 50]])

    def test_a8_both_orders_end_in_the_same_state(self):
        self.settle_x()
        self.level(0, 24, 50)
        self.pick(A, 0, 24)
        self.tick()
        self.assertEqual(self.daemon._slot_fx[A].voice_sent, 50)

    def test_a_voice_file_for_another_preset_never_sends_its_cc7(self):
        self.settle_x()
        self.level(0, 24, 20)  # a stale or early file for a preset the slot is not on
        self.level(0, 25, 21)
        self.assertEqual(self.cc7s(), [])

    def test_the_other_slots_preset_key_does_not_match(self):
        self.settle_x()
        atomic_write_json(self.files[A]["voice"],
                          {"cc7": 33, "tail_tc": 0, "preset": self.key(0, 0, B), "breath": False})
        self.tock()
        self.assertEqual(self.cc7s(), [])

    def test_a_norm_drag_on_the_same_preset_goes_out_at_once(self):
        self.settle_x()
        self.level(0, 0, 70)
        self.assertEqual(self.cc7s(), [[0xB0, 7, 70]])

    def test_a_preset_whose_program_change_has_not_gone_out_gets_no_cc7(self):
        """The engine lacks the font: the router holds the preset, so no level."""
        self.write_marker((self.font_a, 0))
        self.daemon._sampler_outage("engine restarted")
        self.tick()
        self.pick(B, 8, 24)
        self.tick()
        self.out.sent.clear()
        self.level(8, 24, 61, slot=B)
        self.assertEqual([m for m in self.out.sent if m[1] == 7 and m[0] == 0xB1], [])
        self.write_marker((self.font_a, 0), (self.font_b, 4096))
        self.tick()
        self.assertEqual(self.sequence(1), [*self.preset(8, 24, 1, 4096), [0xB1, 7, 61]])

    def test_the_level_is_resent_after_a_preset_change_even_when_unchanged(self):
        """An engine program change is the moment the level must be right: the
        same CC 7 for Y as for X is still sent after Y's program change."""
        self.settle_x()
        self.level(0, 24, 80)
        self.pick(A, 0, 24)
        self.out.sent.clear()
        self.tick()
        self.assertEqual(self.sequence(), [*self.preset(0, 24, 0), [0xB0, 7, 80]])

    def test_an_engine_restart_sends_the_level_again_after_the_preset(self):
        self.settle_x()
        self.daemon._sampler_outage("engine restarted")
        self.tick()
        self.out.sent.clear()
        self.settled()
        self.tick()
        self.tock()
        seq = self.sequence()
        self.assertIn([0xB0, 7, 80], seq)
        self.assertLess(seq.index([0xC0, 0]), seq.index([0xB0, 7, 80]))

    def test_cc7_goes_through_the_one_shared_gate(self):
        """`_sync_slot_voice` is where the preset match is decided and the level sent."""
        import inspect
        src = inspect.getsource(type(self.daemon)._sync_slot_voice)
        self.assertIn("7", src)
        sender = inspect.getsource(type(self.daemon)._refresh_slot_voice)
        self.assertNotIn(", 7,", sender, "no CC 7 send outside the gate")


class OrderingWithBreath(CC7Gate):
    def test_an_expr_preset_gets_its_level_before_its_cc2(self):
        self.settle_x()
        atomic_write_json(self.files[A]["voice"],
                          {"cc7": 50, "tail_tc": 0, "preset": self.key(0, 24), "breath": True})
        self.tock()
        self.pick(A, 0, 24)
        self.out.sent.clear()
        self.tick()
        sent = self.on(0)
        self.assertLess(sent.index([0xC0, 24]), sent.index([0xB0, 7, 50]))
        self.assertLess(sent.index([0xB0, 7, 50]), sent.index(tb.cc2(0, tb.FIXED)))


if __name__ == "__main__":
    unittest.main()
