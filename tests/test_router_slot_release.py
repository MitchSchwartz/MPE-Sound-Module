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


class ASwapBetweenTwoPollsStillEndsTheSlotsNotes(Base):
    """The router polls the choice files and the ready marker once a second, the
    marker first. The UI writes the choice and the swap thread unloads the old
    font, loads the new one and rewrites the marker in the background, so a
    small font's whole swap can land between two polls. The router then sees
    the choice and the finished marker in one poll: the new font is already
    listed, so a check on "the new font is not loaded yet" never fires. The
    slot's notes must end anyway, because its font left the engine."""

    def held_with_pedal_on_a(self):
        out = self.two_slots()
        a_leg, b_leg = self.leg(es.SLOT_A), self.leg(es.SLOT_B)
        self.daemon._emit_to_sampler(a_leg, [0xB0, 64, 127])
        self.daemon._emit_to_sampler(a_leg, [0x90, 60, 90])
        self.daemon._emit_to_sampler(b_leg, [0x90, 64, 90])
        self.assertIn([0x90, 60, 90], out.sent)
        out.sent.clear()
        return out

    def test_a_swap_completed_between_polls_ends_as_notes_and_lifts_its_pedal(self):
        out = self.held_with_pedal_on_a()
        other = make_sf2(Path(self._tmp.name) / "c.sf2", FONT_B)
        self.pick(es.SLOT_A, 0, 0, font=other)  # the UI saves the choice
        self.write_marker((other, 0), (self.font_b, 4096))  # unload, load, marker: all done
        self.daemon._clock = lambda: 100.0
        self.tick()  # the one poll that sees any of it
        a = on(out.sent, 0)
        self.assertIn([0xB0, 64, 0], a, f"A's pedal left down across its font swap: {a}")
        self.assertTrue(ends(out.sent, 0, 60), f"A's held note never ended: {a}")
        self.assertLess(a.index([0xB0, 64, 0]), a.index([0xC0, 0]), "the release goes before the new preset")
        self.assertEqual(on(out.sent, 1), [], "B is not touched when only A changes")
        swell = self.daemon._sampler_cfg.swell_for(es.SLOT_A)
        self.assertEqual((swell._held, swell._pedal), (set(), set()),
                         "the router's record agrees with the engine: nothing held on A")

    def test_a_poll_that_sees_only_the_unload_also_ends_them_once(self):
        out = self.held_with_pedal_on_a()
        other = make_sf2(Path(self._tmp.name) / "c.sf2", FONT_B)
        self.pick(es.SLOT_A, 0, 0, font=other)
        self.write_marker((self.font_b, 4096))  # the old font is gone, the new one loading
        self.daemon._clock = lambda: 100.0
        self.tick()
        self.write_marker((other, 0), (self.font_b, 4096))
        self.daemon._clock = lambda: 10 ** 9
        self.tick()
        a = on(out.sent, 0)
        self.assertIn([0xB0, 64, 0], a)
        self.assertTrue(ends(out.sent, 0, 60), a)
        self.assertEqual(a.count([0xB0, 123, 0]), 1, f"the release goes out once: {a}")
        self.assertEqual(on(out.sent, 1), [], "B is not touched when only A changes")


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


class Layered(Base):
    def layered(self, routes):
        self.pick(es.SLOT_A, 0, 0)
        self.pick(es.SLOT_B, 8, 24)
        self.write_marker((self.font_a, 0), (self.font_b, 4096))
        for key, target in routes.items():
            self.route(key, target)
        out = self.start()
        self.settled()
        self.tick()
        return out

    def send(self, port, *msgs):
        idx = next(i for i, legs in enumerate(self.daemon._legs) if legs[0].port_name == port)
        for raw in msgs:
            self.daemon._inputs[idx].callback(list(raw))
        self.daemon._drain_queue()


class ARetiredSamplerLegLiftsItsOwnPedal(Layered):
    """C4: a Sampler leg retired with its pedal down lifts it, keys held or not.
    C5: never a pedal another controller holds on the slot."""

    def test_pedal_down_and_no_keys_held_still_lifts_the_pedal(self):
        out = self.layered({KEYS_KEY: ["surge", "sampler_a"]})
        self.send(KEYS, [0xB0, 64, 127], [0x90, 60, 100], [0x80, 60, 0])
        out.sent.clear()
        self.route(KEYS_KEY, "surge")
        self.tick()
        self.assertIn([0xB0, 64, 0], out.sent, f"A left in sustain: {out.sent}")

    def test_unticking_b_with_the_pedal_down_lifts_bs_pedal_only(self):
        out = self.layered({KEYS_KEY: ["sampler_a", "sampler_b"]})
        self.send(KEYS, [0xB0, 64, 127], [0x90, 60, 100], [0x80, 60, 0])
        out.sent.clear()
        self.route(KEYS_KEY, "sampler_a")
        self.tick()
        self.assertIn([0xB1, 64, 0], out.sent)
        self.assertEqual(on(out.sent, 0), [], "A, still played, is not touched")

    def test_a_controller_leaving_a_does_not_lift_anothers_pedal_there(self):
        out = self.layered({LUMI_KEY: "sampler_a", KEYS_KEY: ["sampler_a", "sampler_b"]})
        self.send(LUMI, [0xB0, 64, 127], [0x90, 50, 100], [0x80, 50, 0])
        self.send(KEYS, [0xB0, 64, 127], [0x90, 60, 100])
        out.sent.clear()
        self.route(KEYS_KEY, "sampler_b")
        self.tick()
        a = on(out.sent, 0)
        self.assertNotIn([0xB0, 64, 0], a, f"LUMI's pedal on A was lifted: {a}")
        self.assertNotIn([0xB0, 123, 0], a)
        self.assertIn([0x80, 60, 0], a, "KEYS' own note ends")

    def test_a_note_held_without_a_pedal_ends_without_lifting_anyones(self):
        out = self.layered({LUMI_KEY: "sampler_a", KEYS_KEY: ["sampler_a", "sampler_b"]})
        self.send(LUMI, [0xB0, 64, 127])
        self.send(KEYS, [0x90, 60, 100])
        out.sent.clear()
        self.route(KEYS_KEY, "sampler_b")
        self.tick()
        self.assertEqual(on(out.sent, 0), [[0x80, 60, 0]])


class ARetiredSamplerLegPutsItsWheelsBack(Layered):
    """C10: a retired leg's pitch bend (and its own CC 1) are reset on its slot,
    to another controller's value when one is moved there."""

    def test_unticking_a_mid_bend_recentres_as_channel(self):
        out = self.layered({KEYS_KEY: ["surge", "sampler_a"]})
        self.send(KEYS, [0xE0, 0x00, 0x7F])
        self.assertIn([0xE0, 0x00, 0x7F], out.sent)
        out.sent.clear()
        self.route(KEYS_KEY, "surge")
        self.tick()
        self.assertIn([0xE0, 0x00, 0x40], out.sent, f"A left bent: {out.sent}")

    def test_a_bend_another_controller_holds_is_what_the_channel_returns_to(self):
        out = self.layered({LUMI_KEY: "sampler_a", KEYS_KEY: ["sampler_a", "sampler_b"]})
        self.send(LUMI, [0xE0, 0x00, 0x30])
        self.send(KEYS, [0xE0, 0x00, 0x7F])
        out.sent.clear()
        self.route(KEYS_KEY, "sampler_b")
        self.tick()
        self.assertIn([0xE0, 0x00, 0x30], on(out.sent, 0))
        self.assertNotIn([0xE0, 0x00, 0x40], on(out.sent, 0))

    def test_an_unbent_leg_sends_no_bend(self):
        out = self.layered({KEYS_KEY: ["surge", "sampler_a"]})
        self.send(KEYS, [0xE0, 0x00, 0x7F], [0xE0, 0x00, 0x40])
        out.sent.clear()
        self.route(KEYS_KEY, "surge")
        self.tick()
        self.assertEqual([m for m in out.sent if m[0] & 0xF0 == 0xE0], [])

    def test_the_devices_own_mod_wheel_goes_back_to_zero(self):
        swell = mr.SamplerSwell()
        swell.track([0xB0, 1, 90], 0, "keys", track_mod=True)
        self.assertEqual(swell.release_owner("keys", 0), [[0xB0, 1, 0]])

    def test_the_slots_patch_mod_is_not_the_devices_to_reset(self):
        swell = mr.SamplerSwell()
        swell.track([0xB0, 1, 90], 0, "keys", track_mod=False)
        self.assertEqual(swell.release_owner("keys", 0), [])


class ARetiredSurgeLegEndsOnlyItsOwn(Layered):
    """C5 on Surge: a device leaving Surge ends its own notes (note by note) and
    its own pedal, never another controller's."""

    def test_an_mpe_device_leaving_surge_does_not_end_anothers_notes(self):
        self.layered({})
        self.send(KEYS, [0x90, 48, 100])
        self.send(LUMI, [0x92, 60, 100])
        self.surge.clear()
        self.route(LUMI_KEY, "sampler_a")
        self.tick()
        self.assertEqual(self.surge, [[0x82, 60, 0]], "only LUMI's own note, no CC 123")

    def test_its_pedal_comes_up_unless_another_device_holds_it_down(self):
        self.layered({})
        pedal = self.daemon._pedal
        self.assertIsNotNone(pedal)
        self.send(LUMI, [0xB0, 64, 127])
        self.send(KEYS, [0xB0, 64, 127])
        self.route(LUMI_KEY, "sampler_a")
        self.tick()
        self.assertIn(0, pedal._pedals, "KEYS still holds the pedal down")
        self.route(KEYS_KEY, "sampler_b")
        self.tick()
        self.assertNotIn(0, pedal._pedals, "KEYS' pedal comes up when it leaves")

    def test_a_note_another_device_let_go_under_the_pedal_is_not_released_early(self):
        self.layered({})
        pedal = self.daemon._pedal
        self.send(KEYS, [0xB0, 64, 127], [0x90, 48, 100], [0x80, 48, 0])
        held = pedal.pedal_held()
        self.assertTrue(held)
        self.send(LUMI, [0x92, 60, 100])
        self.route(LUMI_KEY, "sampler_a")
        self.tick()
        self.assertLessEqual(held, pedal.pedal_held(), "KEYS' pedal-held note rings on")


class OneFontTwoSpellings(Base):
    """C11: font paths are compared resolved everywhere (the router's offset, the
    UI's font_ready and font_running), so a symlink to a loaded font is it."""

    def link_to(self, target, name="linked.sf2"):
        import os
        link = Path(self._tmp.name) / name
        os.symlink(target, link)
        return link

    def test_b_on_a_symlink_to_as_font_plays(self):
        link = self.link_to(self.font_a)
        self.pick(es.SLOT_A, 0, 0)
        self.pick(es.SLOT_B, 0, 24, font=link)
        self.write_marker((self.font_a, 0))  # the engine loads the file once
        self.assertFalse(es.held_differs(self.marker))
        out = self.start()
        self.settled()
        self.tick()
        self.assertIn([0xC1, 24], out.sent, "B's preset waits for a font the engine already has")
        out.sent.clear()
        self.daemon._emit_to_sampler(self.leg(es.SLOT_B), [0x90, 60, 100])
        self.assertIn([0x91, 60, 100], out.sent, "B is silent: its font is loaded under A's spelling")

    def test_a_marker_listing_a_link_is_the_font_it_points_at(self):
        link = self.link_to(self.font_b, "run-link.sf2")
        self.pick(es.SLOT_A, 0, 0)
        self.pick(es.SLOT_B, 8, 24)
        self.write_marker((self.font_a, 0), (link, 4096))
        out = self.start()
        self.settled()
        self.tick()
        self.assertIn([0xB1, 0, 32], out.sent, "B's bank select carries the linked font's offset")

    def test_font_ready_and_font_running_follow_the_file_not_the_spelling(self):
        link = self.link_to(self.font_a)
        self.pick(es.SLOT_A, 0, 0)
        self.write_marker((self.font_a, 0))
        self.assertTrue(es.font_ready(link, 0.0, self.marker))
        self.assertTrue(es.font_running(link, sampler_off=False, slot=es.SLOT_B))
        self.assertTrue(es.font_running(link, sampler_off=False))
        self.assertFalse(es.font_ready(self.font_b, 0.0, self.marker))


class AMoveToALoadedFontUnloadsTheOldOne(unittest.TestCase):
    """C20: a slot moving to a font the engine already holds leaves its old font
    resident unless it is unloaded; the runtime swap does that when no slot
    needs it any more, and never for a plain preset change."""

    def setUp(self):
        import os
        import tempfile
        from unittest import mock
        from tests.test_sampler_slots import FONT_A
        self.dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.fa = make_sf2(self.dir / "a.sf2", FONT_A)
        self.fb = make_sf2(self.dir / "b.sf2", FONT_B)
        self.marker = self.dir / "ready"
        for patcher in (mock.patch.object(es, "CHOICE_FILE", self.dir / "ca"),
                        mock.patch.object(es, "CHOICE_FILE_B", self.dir / "cb"),
                        mock.patch.dict(os.environ, {"MPE_SAMPLER_READY_FILE": str(self.marker)})):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.swap = mock.patch.object(es, "_request_swap", return_value=True).start()
        self.restart = mock.patch.object(es, "restart_sampler", return_value=True).start()
        self.addCleanup(mock.patch.stopall)
        es.set_choice(self.fa, preset=es.Preset(0, 0, "x"))
        es.set_choice(self.fb, preset=es.Preset(0, 0, "x"), slot=es.SLOT_B)

    def test_b_taking_as_font_asks_the_swap_to_unload_bs_old_font(self):
        self.marker.write_text(f"{self.fa}\n{self.fb}\t4096\n")
        self.assertEqual(es.select_preset(self.fa, es.Preset(0, 24, "x"), sampler_off=False, slot=es.SLOT_B),
                         (True, None))
        self.swap.assert_called_once()
        self.restart.assert_not_called()

    def test_a_preset_change_on_a_loaded_font_asks_for_nothing(self):
        self.marker.write_text(f"{self.fa}\n{self.fb}\t4096\n")
        es.select_preset(self.fb, es.Preset(8, 24, "x"), sampler_off=False, slot=es.SLOT_B)
        self.swap.assert_not_called()
        self.restart.assert_not_called()

    def test_with_no_marker_nothing_is_restarted_for_it(self):
        es.select_preset(self.fb, es.Preset(8, 24, "x"), sampler_off=False, slot=es.SLOT_B)
        self.swap.assert_not_called()
        self.restart.assert_not_called()


if __name__ == "__main__":
    unittest.main()
