"""The router's releases: a font change, a retired leg and the settle window end
only what belongs to the slot or controller that changed (release 1: a change
cuts only the slot that changed, never another slot or controller)."""

from __future__ import annotations

import unittest
from pathlib import Path

from tests.test_sampler_slots import FONT_B, SlotRouter  # noqa: E402
from tests.test_midi_routing import KEYS, KEYS_KEY, LUMI, LUMI_KEY  # noqa: E402
from tests.test_sampler import CLASSIC  # noqa: E402
from tests.sf2_builder import make_sf2  # noqa: E402

import midi_router as mr  # noqa: E402
from patch_browser import engine_slots as es  # noqa: E402
from patch_browser import midi_routing as routing  # noqa: E402


def on(sent, channel):
    return [m for m in sent if m[0] < 0xF0 and m[0] & 0x0F == channel]


def ends(sent, channel, note):
    return [m for m in on(sent, channel)
            if (m[0] & 0xF0 == 0x80 and m[1] == note)
            or (m[0] & 0xF0 == 0x90 and m[1] == note and m[2] == 0)
            or (m[0] & 0xF0 == 0xB0 and m[1] in (120, 123))]


class Base(SlotRouter):
    def two_slots(self):
        self.pick(es.SLOT_A, 0, 0)
        self.pick(es.SLOT_B, 0, 0)
        self.write_marker((self.font_a, 0), (self.font_b, 4096))
        out = self.start()
        self.settled()
        self.tick()
        return out

    def leg(self, slot):
        cfg = self.daemon._sampler_cfg.with_routes({routing.device_key(KEYS): slot})
        return mr.bind_source(KEYS, CLASSIC, sampler=cfg, target=slot)


class AFontChangeEndsOnlyThatSlotsNotes(Base):
    """C3: a slot's note-offs, pedal-up and notes-off are never dropped during its
    own font swap, and the font change ends its held notes on its channel only."""

    def held_then_change(self, slot, *, clear_after_pick):
        out = self.two_slots()
        leg = self.leg(slot)
        channel = 1 if slot == es.SLOT_B else 0
        self.daemon._emit_to_sampler(leg, [0x90, 60, 90])
        self.assertIn([0x90 | channel, 60, 90], out.sent)
        if not clear_after_pick:
            out.sent.clear()
        other = make_sf2(Path(self._tmp.name) / "c.sf2", FONT_B)
        self.pick(slot, 0, 0, font=other)
        self.daemon._clock = lambda: 100.0
        self.tick()  # the router reads the choice; the swap is under way
        if clear_after_pick:
            out.sent.clear()
        self.daemon._emit_to_sampler(leg, [0x80, 60, 0])  # key up while it loads
        if slot == es.SLOT_B:
            self.write_marker((self.font_a, 0), (other, 4096))
        else:
            self.write_marker((other, 0), (self.font_b, 4096))
        self.daemon._clock = lambda: 10 ** 9
        for _ in range(3):
            self.tick()
        return out.sent, channel

    def test_bs_note_off_while_its_font_loads_reaches_the_engine(self):
        sent, channel = self.held_then_change(es.SLOT_B, clear_after_pick=True)
        self.assertIn([0x81, 60, 0], sent, f"B's note-off was dropped: {sent}")

    def test_as_note_off_while_its_font_loads_reaches_the_engine(self):
        sent, channel = self.held_then_change(es.SLOT_A, clear_after_pick=True)
        self.assertIn([0x80, 60, 0], sent, f"A's note-off was dropped: {sent}")

    def test_a_font_change_ends_the_slots_held_notes_on_its_channel(self):
        sent, channel = self.held_then_change(es.SLOT_A, clear_after_pick=False)
        self.assertTrue(ends(sent, 0, 60), f"A's held note never ended: {on(sent, 0)}")
        self.assertIn([0xB0, 64, 0], sent, "pedal up before the notes-off")

    def test_a_font_change_on_b_sends_nothing_to_a(self):
        out = self.two_slots()
        a_leg = self.leg(es.SLOT_A)
        self.daemon._emit_to_sampler(a_leg, [0x90, 60, 90])
        out.sent.clear()
        other = make_sf2(Path(self._tmp.name) / "c.sf2", FONT_B)
        self.pick(es.SLOT_B, 0, 0, font=other)
        self.daemon._clock = lambda: 100.0
        self.tick()
        self.write_marker((self.font_a, 0), (other, 4096))
        self.tick()
        self.assertEqual(on(out.sent, 0), [], "A's held note is not touched")
        self.assertIn([0xB1, 123, 0], out.sent, "B's notes end")

    def test_a_note_on_for_a_loading_slot_is_still_dropped(self):
        out = self.two_slots()
        leg = self.leg(es.SLOT_B)
        other = make_sf2(Path(self._tmp.name) / "c.sf2", FONT_B)
        self.pick(es.SLOT_B, 0, 0, font=other)
        self.daemon._clock = lambda: 100.0
        self.tick()
        out.sent.clear()
        self.daemon._emit_to_sampler(leg, [0x91, 62, 90])
        self.daemon._emit_to_sampler(leg, [0xB1, 64, 127])
        self.assertEqual(out.sent, [], "silent rather than the wrong font")

    def test_what_only_ends_sound(self):
        for raw in ([0x80, 60, 0], [0x91, 60, 0], [0xB0, 64, 0], [0xB3, 120, 0], [0xB0, 123, 0]):
            self.assertTrue(mr.ends_sound(raw), raw)
        for raw in ([0x90, 60, 1], [0xB0, 64, 64], [0xB0, 1, 0], [0xE0, 0, 64], [0xC0, 1], [0x80]):
            self.assertFalse(mr.ends_sound(raw), raw)


class TheSettleWindowDoesNotRepeat(Base):
    """C19: once a slot's swapped font lands, its preset and CC 11 go out once,
    not every poll of the settle window, and its held-note record is kept."""

    def swap_b(self):
        out = self.two_slots()
        other = make_sf2(Path(self._tmp.name) / "c.sf2", FONT_B)
        self.pick(es.SLOT_B, 0, 0, font=other)
        self.daemon._clock = lambda: 100.0
        self.tick()
        self.write_marker((self.font_a, 0), (other, 4096))
        return out

    def test_bs_preset_is_sent_once_after_its_swap_lands(self):
        out = self.swap_b()
        t = [100.5]
        self.daemon._clock = lambda: t[0]
        out.sent.clear()
        for _ in range(10):  # one poll per second, inside and past the window
            self.tick()
            t[0] += 1.0
        self.assertEqual([m for m in out.sent if m[0] == 0xC1], [[0xC1, 0]], out.sent)
        self.assertLessEqual(len([m for m in out.sent if m[:2] == [0xB1, 11]]), 1, out.sent)

    def test_a_note_played_in_the_window_is_still_ended_by_a_retire(self):
        self.route(KEYS_KEY, ["sampler_a", "sampler_b"])
        out = self.swap_b()
        self.daemon._clock = lambda: 100.5
        self.tick()  # the swap lands; B's preset goes out
        idx = next(i for i, legs in enumerate(self.daemon._legs) if legs[0].port_name == KEYS)
        self.daemon._inputs[idx].callback([0x90, 64, 100])
        self.daemon._drain_queue()
        self.assertIn([0x91, 64, 100], out.sent)
        for t in (101.5, 102.5, 103.5):
            self.daemon._clock = lambda t=t: t
            self.tick()
        out.sent.clear()
        self.route(KEYS_KEY, "sampler_a")  # untick B
        self.tick()
        self.assertIn([0x81, 64, 0], out.sent, f"B's note was forgotten in the window: {out.sent}")


if __name__ == "__main__":
    unittest.main()
