"""Slot Oct in the MIDI router: each target's leg shifts note numbers by 12 x
its slot's Oct, a held note ends with the shift it started with, and a note
shifted out of 0..127 is not sent at all.

The live Oct is written here as the UI writes it (the JSON file), so these
tests drive the router alone."""

from __future__ import annotations

import json
import os
from collections import Counter
import unittest
from pathlib import Path
from unittest import mock

from tests import test_midi_routing as tmr  # noqa: E402

KEYS, KEYS_KEY = tmr.KEYS, tmr.KEYS_KEY


def notes(msgs, status, channel=None):
    """(note) of each message with this status (0x90 counts velocity > 0 only)."""
    out = []
    for m in msgs:
        if len(m) < 3 or m[0] & 0xF0 != status or (channel is not None and m[0] & 0x0F != channel):
            continue
        if status == 0x90 and m[2] == 0:
            continue
        out.append(m[1])
    return out


def offs(msgs, channel=None):
    """The note numbers ended: note-off, or note-on at velocity 0."""
    return [m[1] for m in msgs if len(m) >= 3 and (channel is None or m[0] & 0x0F == channel)
            and (m[0] & 0xF0 == 0x80 or (m[0] & 0xF0 == 0x90 and m[2] == 0))]


class SlotOctaveRouting(tmr.RoutingDaemon):
    """One keyboard (classic) on Surge, Sampler A and Sampler B, as `FanOut` sets it up."""

    def setUp(self):
        super().setUp()
        from patch_browser import engine_slots
        from tests.sf2_builder import make_sf2

        tmp = Path(self._tmp.name)
        font = make_sf2(tmp / "b.sf2", [(0, 0, "Strings")])
        patcher = mock.patch.object(engine_slots, "CHOICE_FILE_B", tmp / "sf-choice-b")
        patcher.start()
        self.addCleanup(patcher.stop)
        engine_slots.set_choice(font, slot=engine_slots.SLOT_B)
        self.ready_file.write_text(f"{engine_slots.effective_soundfont().path}\t0\n{font}\t4096\n")
        self.daemon = self.module.PressureRemapDaemon()
        self.daemon._out = mock.Mock(send_message=lambda m: self.surge.append(list(m)))
        self.octave_file = Path(os.environ["MPE_RACK_OCTAVE_FILE"])
        self._oct_bump = 0

    legs = tmr.FanOut.legs
    input_for = tmr.FanOut.input_for
    play = tmr.FanOut.play
    sampler_out = tmr.FanOut.sampler_out
    ready = tmr.FanOut.ready

    def set_octaves(self, **slots):
        """As the UI stores it: engine ids, each with the patch it was set on."""
        data = {"version": 1, "slots": {k: {"octave": v, "patch": f"/p/{k}"} for k, v in slots.items() if v}}
        self.octave_file.write_text(json.dumps(data))
        self._oct_bump += 1
        stamp = 1_900_000_000 + self._oct_bump
        os.utime(self.octave_file, (stamp, stamp))
        self.daemon._next_octave_poll = 0.0  # the next drain looks (the poll is 50 ms)

    def layered(self, targets=("surge", "sampler_a")):
        self.route(KEYS_KEY, list(targets))
        self.ready()

    def test_oct_plus_one_on_surge_shifts_surge_and_not_the_layered_sampler(self):
        """Acceptance 1: C4 reaches Surge as C5; Sampler A, same keyboard, Oct 0, gets C4."""
        self.layered()
        self.set_octaves(surge=1)
        self.play(KEYS, [0x90, 60, 100])
        self.assertEqual(notes(self.surge, 0x90), [72], self.surge)
        self.assertEqual(notes(self.sampler_out().sent, 0x90), [60])

    def test_each_sampler_slot_shifts_by_its_own_oct_on_its_own_channel(self):
        self.layered(("sampler_a", "sampler_b"))
        self.set_octaves(sampler=-1, sampler_b=2)
        self.play(KEYS, [0x90, 60, 100])
        sent = self.sampler_out().sent
        self.assertEqual(notes(sent, 0x90, channel=0), [48])
        self.assertEqual(notes(sent, 0x90, channel=1), [84])

    def test_a_held_note_ends_with_the_shift_it_started_with(self):
        """Acceptance 2: change Oct while held; the note-off carries the note-on's number."""
        self.layered()
        self.set_octaves(surge=1, sampler=-1)
        self.play(KEYS, [0x90, 60, 100])
        self.set_octaves(surge=-2, sampler=3)
        self.play(KEYS, [0x80, 60, 0])
        self.assertEqual(offs(self.surge), [72], self.surge)
        self.assertEqual(offs(self.sampler_out().sent, channel=0), [48])
        self.surge.clear()
        self.sampler_out().sent.clear()
        self.play(KEYS, [0x90, 60, 100])
        self.assertEqual(notes(self.surge, 0x90), [36], "the next note-on takes the new Oct")
        self.assertEqual(notes(self.sampler_out().sent, 0x90), [96])

    def test_a_velocity_zero_note_on_ends_like_a_note_off(self):
        self.layered(("sampler_a",))
        self.set_octaves(sampler=1)
        self.play(KEYS, [0x90, 60, 100])
        self.set_octaves(sampler=0)
        self.play(KEYS, [0x90, 60, 0])
        self.assertEqual(offs(self.sampler_out().sent), [72])

    def test_a_note_shifted_below_zero_is_not_sent_on_or_off(self):
        """Acceptance 3: Oct -3 and a note below 36: nothing at all is sent for it."""
        self.layered(("sampler_a",))
        self.set_octaves(sampler=-3)
        self.play(KEYS, [0x90, 30, 100])
        self.play(KEYS, [0xA0, 30, 50])
        self.set_octaves(sampler=0)  # the release still uses the note-on's shift
        self.play(KEYS, [0x80, 30, 0])
        touched = [m for m in self.sampler_out().sent if len(m) >= 2 and m[0] & 0xF0 in (0x80, 0x90, 0xA0)]
        self.assertEqual(touched, [], "nothing for the out-of-range note")
        self.play(KEYS, [0x90, 36, 100])
        self.assertEqual(notes(self.sampler_out().sent, 0x90), [36], "Oct is 0 again for the next note")

    def test_a_note_shifted_above_127_is_not_sent_to_surge(self):
        self.layered(("surge",))
        self.set_octaves(surge=3)
        self.play(KEYS, [0x90, 100, 100])
        self.play(KEYS, [0x80, 100, 0])
        self.assertEqual([m for m in self.surge if m[0] & 0xF0 in (0x80, 0x90, 0xA0) and m[1] >= 100], [])

    def test_poly_aftertouch_carries_the_held_notes_shifted_number(self):
        """Acceptance 4."""
        self.layered(("sampler_a",))
        self.set_octaves(sampler=2)
        self.play(KEYS, [0x90, 60, 100])
        self.set_octaves(sampler=-1)
        self.play(KEYS, [0xA0, 60, 70])
        self.assertEqual(notes(self.sampler_out().sent, 0xA0), [84])

    def test_nothing_else_changes(self):
        """Bend, pressure and CCs pass as before; the channel mapping is the slot's."""
        self.layered(("sampler_b",))
        self.set_octaves(sampler_b=1)
        for raw in ([0xE0, 0, 80], [0xD0, 40], [0xB0, 74, 33]):
            self.play(KEYS, raw)
        sent = self.sampler_out().sent
        self.assertIn([0xE1, 0, 80], sent)
        self.assertIn([0xB1, 74, 33], sent)

    def test_a_retired_leg_ends_its_note_and_drops_its_record(self):
        """The leg's release ends the shifted note and drops its record: the
        controller's own note-off, arriving later on the rebuilt leg, goes at
        the current Oct (0: exactly as it came in), never at the old number."""
        self.layered(("surge", "sampler_a"))
        self.set_octaves(sampler=1)
        self.play(KEYS, [0x90, 60, 100])
        self.route(KEYS_KEY, ["surge"])
        self.tick()
        self.assertEqual(offs(self.sampler_out().sent, channel=0), [72], "the release ends the shifted note")
        self.route(KEYS_KEY, ["surge", "sampler_a"])
        self.tick()
        self.set_octaves(sampler=0)
        self.sampler_out().sent.clear()
        self.play(KEYS, [0x80, 60, 0])
        self.assertNotIn(72, offs(self.sampler_out().sent, channel=0))

    def stale_record_case(self, end):
        """C4 held at Oct 0, then `end` ends it without its note-off reaching
        the shifter. Then at Oct +1 C3 is held (sounding 60) and C4 is struck:
        no off may go out at 60, or it would cut the held C3."""
        self.layered(("sampler_a",))
        self.play(KEYS, [0x90, 60, 100])
        end()
        self.set_octaves(sampler=1)
        self.play(KEYS, [0x90, 48, 100])
        self.sampler_out().sent.clear()
        self.play(KEYS, [0x90, 60, 100])
        sent = self.sampler_out().sent
        self.assertNotIn(60, offs(sent, channel=0), sent)
        self.assertEqual(notes(sent, 0x90, channel=0), [72])

    def test_closed_inputs_drop_the_records(self):
        def unplug():
            self.daemon._close_inputs()
            self.ready()
        self.stale_record_case(unplug)

    def test_a_route_change_ends_the_legs_records(self):
        def away_and_back():
            self.route(KEYS_KEY, ["surge"])
            self.tick()
            self.route(KEYS_KEY, ["sampler_a"])
            self.tick()
        self.stale_record_case(away_and_back)

    def test_all_notes_off_ends_the_channels_records(self):
        self.stale_record_case(lambda: self.play(KEYS, [0xB0, 123, 0]))

    def test_all_sound_off_ends_the_channels_records(self):
        self.stale_record_case(lambda: self.play(KEYS, [0xB0, 120, 0]))

    def test_a_retrigger_after_a_step_leaves_no_note_hanging(self):
        """The same key struck again while held, with Oct stepped in between:
        every sounding number gets as many offs as ons, on both engines."""
        self.layered(("surge", "sampler_a"))
        self.play(KEYS, [0x90, 60, 100])
        self.set_octaves(surge=1, sampler=1)
        self.play(KEYS, [0x90, 60, 100])
        self.play(KEYS, [0x80, 60, 0])
        self.play(KEYS, [0x80, 60, 0])
        for name, sent in (("surge", self.surge), ("sampler", self.sampler_out().sent)):
            started = Counter(notes(sent, 0x90))
            ended = Counter(offs(sent))
            self.assertEqual(set(started), {60, 72}, (name, sent))
            for note, count in started.items():
                self.assertGreaterEqual(ended[note], count, (name, note, sent))

    def test_the_top_and_bottom_notes_are_sent(self):
        self.layered(("surge", "sampler_a"))
        self.set_octaves(surge=3, sampler=-3)
        self.play(KEYS, [0x90, 91, 100])
        self.play(KEYS, [0x90, 36, 100])
        self.assertIn(127, notes(self.surge, 0x90))
        self.assertIn(0, notes(self.sampler_out().sent, 0x90))

    def test_at_oct_zero_the_stream_is_untouched(self):
        self.layered(("surge", "sampler_a"))
        self.set_octaves()
        self.play(KEYS, [0x90, 0, 1])
        self.play(KEYS, [0x90, 127, 1])
        self.assertEqual(notes(self.sampler_out().sent, 0x90), [0, 127])
        self.assertEqual(notes(self.surge, 0x90), [0, 127])


if __name__ == "__main__":
    unittest.main()
