"""Release 3 step 3: a whole setup written in one go. `midi_routing.set_routes`
(several devices, one write) and `engine_slots.apply_choices` (both Sampler
choices, then at most one font change)."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests.fake_pygame import install_fake_pygame

install_fake_pygame()

from patch_browser import engine_slots as es  # noqa: E402
from patch_browser import midi_routing as routing  # noqa: E402
from tests.test_sampler_font_swap import SwapCase  # noqa: E402


class SetRoutes(unittest.TestCase):
    def setUp(self):
        self.dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = self.dir / "routing.json"
        routing.set_route("Seaboard", "surge", self.path)
        routing.set_route("Launchkey", ["sampler_a", "sampler_b"], self.path, multi=True)
        routing.set_route("Lumi", "sampler_b", self.path, multi=True)

    def test_two_devices_change_in_one_write(self):
        with mock.patch.object(routing, "atomic_write_json", wraps=routing.atomic_write_json) as write:
            routing.set_routes({"Seaboard": ["sampler_a"], "Launchkey": ["surge"]}, {}, self.path)
        self.assertEqual(write.call_count, 1)
        self.assertEqual(routing.load_routes(self.path)["Seaboard"], ("sampler_a",))
        self.assertEqual(routing.load_routes(self.path)["Launchkey"], ("surge",))
        self.assertNotIn("Launchkey", routing.load_multi(self.path), "its Layer flag follows the scene")

    def test_a_device_not_named_keeps_its_route_and_flag(self):
        routing.set_routes({"Seaboard": ["sampler_b"]}, {"Seaboard": True}, self.path)
        self.assertEqual(routing.load_routes(self.path)["Lumi"], ("sampler_b",))
        self.assertEqual(routing.load_routes(self.path)["Launchkey"], ("sampler_a", "sampler_b"))
        self.assertEqual(routing.load_multi(self.path), {"Launchkey": True, "Lumi": True, "Seaboard": True})

    def test_sampler_a_alone_is_still_written_as_sampler(self):
        routing.set_routes({"Seaboard": ("sampler_a",)}, {}, self.path)
        raw = json.loads(self.path.read_text())
        self.assertEqual(raw["routes"]["Seaboard"], "sampler")

    def test_an_unknown_target_writes_nothing(self):
        before = self.path.read_bytes()
        with self.assertRaises(ValueError):
            routing.set_routes({"Seaboard": ["drums"]}, {}, self.path)
        self.assertEqual(self.path.read_bytes(), before)


class ApplyChoices(SwapCase):
    def setUp(self):
        super().setUp()
        self.choose(es.SLOT_A, self.font_a, 0, 0)
        self.choose(es.SLOT_B, self.font_b, 0, 0)
        self.shell = self.engine((self.font_a, 0), (self.font_b, 4096))
        self.requests = mock.patch.object(es, "_change_fonts", wraps=es._change_fonts)
        self.change = self.requests.start()
        self.addCleanup(self.requests.stop)
        self.addCleanup(es._failures.clear)

    def apply(self, a, b, *, off=False):
        return es.apply_choices(a, b, sampler_off=off)

    def test_both_fonts_loaded_and_only_the_programs_changed_make_no_swap(self):
        got = self.apply(es.Choice(self.font_a, 0, 24), es.Choice(self.font_b, 8, 24))
        self.assertEqual(got, (False, None))
        self.change.assert_not_called()
        self.restarted.assert_not_called()
        self.assertEqual(es.load_choice(slot=es.SLOT_A), es.Choice(self.font_a, 0, 24))
        self.assertEqual(es.load_choice(slot=es.SLOT_B), es.Choice(self.font_b, 8, 24))

    def test_as_font_changed_and_bs_kept_make_one_request(self):
        got = self.apply(es.Choice(self.font_c, 0, 0), es.Choice(self.font_b, 0, 0))
        self.assertEqual(got, (True, None))
        self.assertEqual(self.change.call_count, 1)
        self.settle()
        self.assertEqual(self.shell.verbs(), ["fonts", "unload", "load"])
        self.restarted.assert_not_called()

    def test_b_emptied_removes_its_file_and_swaps_when_no_other_slot_plays_its_font(self):
        got = self.apply(es.Choice(self.font_a, 0, 0), None)
        self.assertEqual(got, (True, None))
        self.assertFalse(es.choice_file(es.SLOT_B).exists())
        self.assertEqual(self.change.call_count, 1)
        self.settle()
        self.assertNotIn(str(self.font_b), es.marker_offsets() or {})

    def test_b_emptied_while_a_plays_the_same_font_makes_no_swap(self):
        self.choose(es.SLOT_B, self.font_a, 0, 24)
        es._write_marker([(str(self.font_a), 0)], self.marker)
        got = self.apply(es.Choice(self.font_a, 0, 0), None)
        self.assertEqual(got, (False, None))
        self.assertFalse(es.choice_file(es.SLOT_B).exists())
        self.change.assert_not_called()

    def test_a_emptied_writes_the_sentinel(self):
        self.apply(None, es.Choice(self.font_b, 0, 0))
        self.assertEqual(es.choice_file(es.SLOT_A).read_text(), f"{es.A_EMPTY}\n")
        self.assertEqual(self.change.call_count, 1, "A's font is no longer wanted: unloaded")
        self.settle()

    def test_with_the_sampler_off_nothing_is_requested(self):
        got = self.apply(es.Choice(self.font_c, 0, 0), None, off=True)
        self.assertEqual(got, (False, None))
        self.change.assert_not_called()
        self.restarted.assert_not_called()
        self.assertEqual(es.load_choice(slot=es.SLOT_A).font, self.font_c, "the choices are still written")

    def test_a_font_that_cannot_cross_to_the_free_offset_falls_back_to_a_restart(self):
        # Only offset 4096 is free (B's font sits at 0, A was empty), and the
        # scene's A font has banks at 4096: swap_fonts refuses, the worker
        # restarts the engine (both Sampler slots cut, Surge untouched).
        es._write_choice_text(f"{es.A_EMPTY}\n", es.SLOT_A)
        es._write_marker([(str(self.font_b), 0)], self.marker)
        got = self.apply(es.Choice(self.high, 0, 0), es.Choice(self.font_b, 0, 0))
        self.assertEqual(got, (True, None))
        self.settle()
        self.restarted.assert_called_once()
        self.assertNotIn("load", self.shell.verbs(), "nothing half made")

    def test_a_slot_that_already_says_the_choice_is_not_rewritten(self):
        # The router follows each file's mtime: a rewrite is a program change
        # sent to a slot that did not change.
        a_stamp = es.choice_stamp(slot=es.SLOT_A)
        self.apply(es.Choice(self.font_a, 0, 0), es.Choice(self.font_b, 0, 24))
        self.assertEqual(es.choice_stamp(slot=es.SLOT_A), a_stamp, "A rewritten although unchanged")
        self.assertEqual(es.load_choice(slot=es.SLOT_B), es.Choice(self.font_b, 0, 24))

    def test_a_slot_already_empty_is_not_written_again(self):
        es._write_choice_text(f"{es.A_EMPTY}\n", es.SLOT_A)
        es.choice_file(es.SLOT_B).unlink()
        a_stamp = es.choice_stamp(slot=es.SLOT_A)
        with mock.patch.object(es, "_write_choice_text") as write:
            self.apply(None, None)
        self.settle()
        write.assert_not_called()
        self.assertEqual(es.choice_stamp(slot=es.SLOT_A), a_stamp)
        self.assertFalse(es.choice_file(es.SLOT_B).exists())


if __name__ == "__main__":
    unittest.main()
