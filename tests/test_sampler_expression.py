"""Sampler: pressure as volume swell, the preset the router applies over MIDI,
and the switches (sampler Off, looper) that survive a reboot."""

from __future__ import annotations

import dataclasses
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests.fake_pygame import install_fake_pygame

install_fake_pygame()

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "scripts"))
sys.path.insert(0, str(REPO))

import midi_router as mr  # noqa: E402
from patch_browser import calibration_teardown as ct  # noqa: E402
from patch_browser import engine_slots as es  # noqa: E402
from patch_browser import engine_switch as sw  # noqa: E402
from tests.sf2_builder import make_sf2  # noqa: E402
from tests.test_engine_slots import BarCase  # noqa: E402
from tests.test_midi_routing import KEYS, KEYS_KEY, RoutingDaemon  # noqa: E402
from tests.test_sampler import MPE, CLASSIC, PADS  # noqa: E402


def binding(channel=None, mpe=False, drum=False):
    cfg = mr.SamplerConfig(enabled=True, sources=("drum pad",), channel=channel, drum=drum)
    return mr.bind_source(PADS, MPE if mpe else CLASSIC, sampler=cfg)


def cc11(channel, value):
    return [0xB0 | channel, 11, value]


class SwellFromPressure(unittest.TestCase):
    def test_channel_pressure_never_reaches_the_engine_as_pressure(self):
        b = binding()
        b.apply([0x90, 60, 90], 0.0)
        for raw in ([0xD0, 0], [0xD0, 127], [0xD0, 50], [0xA0, 60, 80]):
            for out in b.apply(list(raw), 0.0):
                self.assertNotIn(out[0] & 0xF0, (0xA0, 0xD0), raw)

    def test_the_first_note_sets_the_floor_before_it_sounds(self):
        out = binding().apply([0x90, 60, 90], 0.0)
        self.assertEqual(out, [cc11(0, mr.SWELL_FLOOR), [0x90, 60, 90]])

    def test_a_second_note_on_the_same_channel_adds_no_floor(self):
        b = binding()
        b.apply([0x90, 60, 90], 0.0)
        self.assertEqual(b.apply([0x90, 64, 90], 0.0), [[0x90, 64, 90]])

    def test_pressure_is_expression_between_the_floor_and_full(self):
        b = binding()
        b.apply([0x90, 60, 90], 0.0)
        self.assertEqual(b.apply([0xD0, 0], 0.0), [], "already at the floor")
        self.assertEqual(b.apply([0xD0, 127], 0.0), [cc11(0, 127)])
        self.assertEqual(b.apply([0xD0, 0], 0.0), [cc11(0, mr.SWELL_FLOOR)])

    def test_key_pressure_does_the_same(self):
        b = binding()
        b.apply([0x90, 60, 90], 0.0)
        b.apply([0xA0, 60, 127], 0.0)
        self.assertEqual(b.apply([0xA0, 60, 0], 0.0), [cc11(0, mr.SWELL_FLOOR)])

    def test_a_drum_kit_gets_no_swell_at_all_on_any_channel(self):
        for channel in (0, 9):
            b = binding(channel=channel, drum=True)
            self.assertEqual(b.apply([0x90, 36, 90], 0.0), [[0x90 | channel, 36, 90]])
            for raw in ([0xD0, 127], [0xA0, 36, 127]):
                self.assertEqual(b.apply(list(raw), 0.0), [], raw)
            self.assertEqual(b.apply([0x80, 36, 0], 0.0), [[0x80 | channel, 36, 0]])

    def test_channel_10_is_just_a_channel_the_preset_decides(self):
        b = binding(channel=9)
        self.assertEqual(b.apply([0x90, 36, 90], 0.0), [cc11(9, mr.SWELL_FLOOR), [0x99, 36, 90]])

    def test_pressure_with_nothing_held_sends_nothing(self):
        self.assertEqual(binding().apply([0xD0, 90], 0.0), [])

    def test_an_unchanged_value_is_not_resent(self):
        b = binding()
        b.apply([0x90, 60, 90], 0.0)
        b.apply([0xD0, 0], 0.0)
        self.assertEqual(b.apply([0xD0, 0], 0.0), [])

    def test_the_last_release_emits_nothing_so_the_tail_decays_as_played(self):
        b = binding()
        b.apply([0x90, 60, 90], 0.0)
        b.apply([0xD0, 127], 0.0)
        self.assertEqual(b.apply([0x80, 60, 0], 0.0), [[0x80, 60, 0]])

    def test_note_on_with_velocity_zero_is_a_release(self):
        b = binding()
        b.apply([0x90, 60, 90], 0.0)
        b.apply([0xD0, 127], 0.0)
        self.assertEqual(b.apply([0x90, 60, 0], 0.0), [[0x90, 60, 0]])

    def test_the_next_note_after_a_release_sets_the_floor_again(self):
        b = binding()
        b.apply([0x90, 60, 90], 0.0)
        b.apply([0xD0, 127], 0.0)
        b.apply([0x80, 60, 0], 0.0)
        self.assertEqual(b.apply([0x90, 62, 90], 0.0), [cc11(0, mr.SWELL_FLOOR), [0x90, 62, 90]])

    def test_all_notes_off_leaves_the_tails_at_the_level_they_were_played_at(self):
        """CC 11 stays where the swell put it: a reset to full here would make
        every release tail jump up. The next phrase's first note sets the level."""
        b = binding()
        b.apply([0x90, 60, 90], 0.0)
        b.apply([0xD0, 0], 0.0)
        self.assertEqual(b.apply([0xB0, 123, 0], 0.0), [[0xB0, 123, 0]])
        self.assertEqual(b.apply([0x90, 62, 90], 0.0)[0], cc11(0, mr.SWELL_FLOOR), "and the next note re-establishes it")

    def test_the_messages_for_a_closed_input_reset_nothing_unless_asked(self):
        plain = mr.sampler_all_notes_off_messages()
        self.assertTrue(all(m[1] == 123 for m in plain) and len(plain) == 16)
        asked = mr.sampler_all_notes_off_messages(reset_expression=True)
        self.assertEqual(sum(1 for m in asked if m[1] == 11 and m[2] == 127), 16)

    def test_a_release_with_other_notes_still_held_keeps_the_swell(self):
        b = binding()
        b.apply([0x90, 60, 90], 0.0)
        b.apply([0x90, 64, 90], 0.0)
        b.apply([0xD0, 127], 0.0)
        out = b.apply([0x80, 60, 0], 0.0)
        self.assertEqual(out, [[0x80, 60, 0]])


class SwellEdges(unittest.TestCase):
    def test_pressure_after_the_last_release_cannot_lift_a_ringing_tail(self):
        b = binding()
        b.apply([0x90, 60, 90], 0.0)
        b.apply([0xD0, 80], 0.0)
        b.apply([0x80, 60, 0], 0.0)
        for raw in ([0xD0, 0], [0xD0, 127], [0xA0, 60, 127]):
            self.assertEqual(b.apply(list(raw), 0.0), [], f"{raw}: nothing is held, nothing is sent")

    def test_pressure_before_a_note_is_stored_for_nothing_and_sends_nothing(self):
        b = binding()
        b.apply([0x90, 60, 90], 0.0)
        b.apply([0xD0, 100], 0.0)
        b.apply([0x80, 60, 0], 0.0)
        self.assertEqual(b.apply([0xD0, 100], 0.0), [])
        self.assertEqual(b.apply([0x90, 62, 90], 0.0), [cc11(0, mr.SWELL_FLOOR), [0x90, 62, 90]],
                         "a new note starts at the floor, not at the stray pressure")

    def test_releasing_one_device_leaves_the_other_devices_swell_alone(self):
        sw_ = mr.SamplerSwell()
        sw_.track([0x90, 60, 100], 0, "A")
        sw_.track([0x90, 64, 100], 0, "B")
        sw_.pressure([0xD0, 100], 0, "B")
        out = sw_.release_owner("A", 0)
        self.assertEqual(out, [[0x80, 60, 0]], "B still holds a note: its level stands, A's pressure is gone")
        self.assertEqual(sw_.release_owner("B", 0), [[0x80, 64, 0]], "the last release leaves the tail's level alone")
        self.assertEqual(sw_.release_owner("B", 0), [], "nothing held, nothing sent")

    def test_the_first_note_while_a_tail_rings_takes_the_floor_by_design(self):
        """One expression value per channel: the new note's attack and the old
        tail cannot differ, and the attack is the deliberate one. Pinned so the
        trade-off changes on purpose, not by accident."""
        b = binding()
        b.apply([0x90, 60, 90], 0.0)
        b.apply([0xD0, 127], 0.0)
        b.apply([0x80, 60, 0], 0.0)
        self.assertEqual(b.apply([0x90, 62, 90], 0.0)[0], cc11(0, mr.SWELL_FLOOR))

    def test_a_drum_kit_gets_no_swell_from_either_kind_of_pressure_at_any_level(self):
        for channel in (0, 9):
            b = binding(channel=channel, drum=True)
            b.apply([0x90, 36, 90], 0.0)
            for raw in ([0xD0, 0], [0xD0, 60], [0xA0, 36, 0], [0xA0, 36, 60]):
                self.assertEqual(b.apply(list(raw), 0.0), [], f"channel {channel} {raw}")

    def test_the_loudest_of_two_held_notes_sets_the_level_not_their_sum(self):
        b = binding(channel=0, mpe=True)
        b.apply([0x91, 60, 90], 0.0)
        b.apply([0x92, 64, 90], 0.0)
        b.apply([0xD1, 40], 0.0)
        out = b.apply([0xD2, 50], 0.0)
        self.assertEqual(out, [cc11(0, mr.SWELL_FLOOR + 50 * (127 - mr.SWELL_FLOOR) // 127)])
        self.assertEqual(b.apply([0xD1, 127], 0.0), [cc11(0, 127)])

    def test_two_controllers_on_the_sampler_share_one_level(self):
        cfg = mr.SamplerConfig(enabled=True, sources=("pad", "keys"), channel=0)
        a = mr.bind_source("Pads MIDI 1", CLASSIC, sampler=cfg)
        k = mr.bind_source("Keys MIDI 1", CLASSIC, sampler=cfg)
        a.apply([0x90, 60, 90], 0.0)
        self.assertEqual(a.apply([0xD0, 127], 0.0), [cc11(0, 127)])
        self.assertEqual(k.apply([0x90, 60, 90], 0.0), [[0x90, 60, 90]],
                         "a note is already held on the channel: the second controller adds no floor")
        self.assertEqual(k.apply([0xD0, 0], 0.0), [], "A is still at full pressure")
        self.assertEqual(a.apply([0x80, 60, 0], 0.0), [[0x80, 60, 0], cc11(0, mr.SWELL_FLOOR)],
                         "A's release leaves K's note holding, at K's own pressure")
        self.assertEqual(k.apply([0xD0, 127], 0.0), [cc11(0, 127)])

    def test_the_same_note_number_on_two_controllers_is_two_notes(self):
        cfg = mr.SamplerConfig(enabled=True, sources=("pad", "keys"), channel=0)
        a = mr.bind_source("Pads MIDI 1", CLASSIC, sampler=cfg)
        k = mr.bind_source("Keys MIDI 1", CLASSIC, sampler=cfg)
        a.apply([0x90, 60, 90], 0.0)
        k.apply([0x90, 60, 90], 0.0)
        a.apply([0x80, 60, 0], 0.0)
        self.assertEqual(k.apply([0xD0, 127], 0.0), [cc11(0, 127)], "K's note 60 is still held")

    def test_a_config_replaced_by_the_daemon_keeps_the_one_tracker(self):
        cfg = mr.SamplerConfig(enabled=True, channel=0)
        self.assertIs(cfg.with_routes({}).swell, cfg.swell)
        self.assertIs(cfg.with_drum(True).swell, cfg.swell)
        self.assertIs(dataclasses.replace(cfg, enabled=False).swell, cfg.swell)

    def test_the_drum_bank_boundary(self):
        from patch_browser import soundfont_presets as sp

        self.assertEqual([sp.is_drum_kit(b) for b in (0, 127, 128, 129)], [False, False, True, False])


class SwellForMpe(unittest.TestCase):
    """MPE: each held note's pressure arrives on its own member channel."""

    def forced(self):
        b = binding(channel=0, mpe=True)  # everything lands on channel 1
        b.apply([0x91, 60, 90], 0.0)
        b.apply([0x92, 64, 90], 0.0)
        return b

    def test_the_loudest_held_note_wins_so_notes_do_not_fight(self):
        b = self.forced()
        self.assertEqual(b.apply([0xD1, 0], 0.0), [], "floor was set by the first note")
        self.assertEqual(b.apply([0xD2, 127], 0.0), [cc11(0, 127)])
        self.assertEqual(b.apply([0xD2, 0], 0.0), [cc11(0, mr.SWELL_FLOOR)], "the louder note eased off")
        self.assertEqual(b.apply([0xD1, 127], 0.0), [cc11(0, 127)])

    def test_releasing_the_loud_note_lets_the_swell_fall_to_the_rest(self):
        b = self.forced()
        b.apply([0xD1, 0], 0.0)
        b.apply([0xD2, 127], 0.0)
        out = b.apply([0x82, 64, 0], 0.0)
        self.assertEqual(out, [[0x80, 64, 0], cc11(0, mr.SWELL_FLOOR)])

    def test_everything_released_holds_expression(self):
        b = self.forced()
        b.apply([0xD1, 0], 0.0)
        b.apply([0x81, 60, 0], 0.0)
        self.assertEqual(b.apply([0x82, 64, 0], 0.0), [[0x80, 64, 0]], "held, not reset")

    def test_without_a_forced_channel_each_member_channel_swells_alone(self):
        b = binding(channel=None, mpe=True)
        b.apply([0x91, 60, 90], 0.0)
        b.apply([0x92, 64, 90], 0.0)
        self.assertEqual(b.apply([0xD1, 127], 0.0), [cc11(1, 127)])
        self.assertEqual(b.apply([0xD2, 0], 0.0), [], "channel 3 sits at its floor")
        self.assertEqual(b.apply([0xD1, 0], 0.0), [cc11(1, mr.SWELL_FLOOR)])

    def test_a_new_note_on_a_member_channel_starts_without_the_last_pressure(self):
        b = binding(channel=None, mpe=True)
        b.apply([0x91, 60, 90], 0.0)
        b.apply([0xD1, 127], 0.0)
        b.apply([0x81, 60, 0], 0.0)
        self.assertEqual(b.apply([0x91, 62, 90], 0.0), [cc11(1, mr.SWELL_FLOOR), [0x91, 62, 90]])
        self.assertEqual(b.apply([0xA1, 62, 0], 0.0), [], "pressure restarted at zero: floor")


class BindingDrumChange(unittest.TestCase):
    def test_a_preset_change_forgets_held_notes_and_switches_the_swell(self):
        b = binding(channel=0)
        b.apply([0x90, 60, 90], 0.0)
        b.set_sampler_drum(True)
        self.assertEqual(b.apply([0x90, 36, 90], 0.0), [[0x90, 36, 90]])
        b.set_sampler_drum(False)
        self.assertEqual(b.apply([0x90, 60, 90], 0.0), [cc11(0, mr.SWELL_FLOOR), [0x90, 60, 90]])

    def test_a_new_binding_takes_drum_from_the_config(self):
        self.assertEqual(binding(channel=0, drum=True).apply([0xD0, 127], 0.0), [])


class RouterAppliesThePreset(RoutingDaemon):
    env = {"MPE_SAMPLER": "1", "MPE_SAMPLER_SOURCES": "keystation"}
    FONT = [(0, 0, "Grand Piano"), (0, 24, "Nylon Guitar"), (8, 24, "Steel Guitar"), (128, 0, "Standard Kit")]

    def setUp(self):
        super().setUp()
        self.choice = es.CHOICE_FILE
        self.fonts = Path(self._tmp.name)
        self.font = make_sf2(self.fonts / "f.sf2", self.FONT)

    def pick(self, bank, program, font=None):
        es.set_choice(font or self.font, self.choice, preset=es.Preset(bank, program, "x"))
        # A distinct mtime on a coarse-clock filesystem.
        self._bump += 1
        os.utime(self.choice, (1_700_100_000 + self._bump, 1_700_100_000 + self._bump))

    def preset(self, bank, program, channel=0):
        return mr.sampler_preset_messages(bank, program, channel)

    def test_the_default_channel_is_channel_1(self):
        self.tick()
        self.assertEqual(self.binding(KEYS).channel, 0)

    def test_the_channel_never_depends_on_the_font_or_the_preset(self):
        """Guessing the channel from the SoundFont (a font named 'drums' on
        channel 10, say) was rejected: the preset decides the sound, never the
        channel. Whatever the font env names and whatever preset is saved, the
        channel is the env's own."""
        names = ("", "FluidR3_GM.sf2", "/x/Drum Kit.sf2", "/x/drums.sf3", "/x/GM_Percussion.sf2", "/x/piano.sf2")
        for env_channel, wanted in ((None, mr.DEFAULT_SAMPLER_CHANNEL), ("3", 2), ("10", 9), ("bogus", mr.DEFAULT_SAMPLER_CHANNEL)):
            for name in names:
                for bank, program in ((0, 0), (128, 0), (128, 40)):
                    self.pick(bank, program)
                    env = {"MPE_SAMPLER": "1", "MPE_SAMPLER_SF2": name}
                    if env_channel is not None:
                        env["MPE_SAMPLER_CHANNEL"] = env_channel
                    self.assertEqual(mr.SamplerConfig.from_env(env).channel, wanted, (env, bank))

    def test_the_env_channel_still_overrides(self):
        self.assertEqual(mr.SamplerConfig.from_env({"MPE_SAMPLER_CHANNEL": "10"}).channel, 9)

    def test_a_connecting_engine_is_sent_the_saved_preset_once(self):
        self.pick(8, 24)
        self.tick()
        out = self.daemon._sampler_out
        self.assertEqual([m for m in out.sent if m[0] & 0xF0 in (0xC0,)], [[0xC0, 24]])
        self.assertEqual(out.sent[len(mr.sampler_expression_reset_messages(0)):][:3], self.preset(8, 24))

    def test_with_no_saved_preset_the_fonts_first_is_sent(self):
        with mock.patch.dict(os.environ, {"MPE_SAMPLER_SF2": str(self.font)}):
            self.daemon = self.module.PressureRemapDaemon()
            self.daemon._out = mock.Mock(send_message=lambda m: self.surge.append(list(m)))
            self.tick()
        self.assertEqual(self.daemon._sampler_out.sent[1:4], self.preset(0, 0))

    def test_a_restarted_engine_is_sent_it_again(self):
        self.pick(0, 24)
        self.tick()
        out = self.daemon._sampler_out
        out.sent.clear()
        self.daemon._sampler_outage("engine restarted")
        self.tick()
        self.assertEqual([m for m in out.sent if m[0] & 0xF0 == 0xC0], [[0xC0, 24]])

    def test_an_engine_that_returns_after_the_owner_switch_is_sent_it_again(self):
        """Off then on, with the engine reappearing under the SAME ALSA name: the
        name looks unchanged, yet a restarted engine is back on program 0."""
        self.pick(0, 24)
        switch_file = Path(self._tmp.name) / "engines-switch"
        self.daemon._sampler_switch = sw.CachedDecision("sampler", switch_file)

        def flip(off):
            sw.set_off("sampler", off, switch_file)
            self._bump += 1
            os.utime(switch_file, (1_800_100_000 + self._bump, 1_800_100_000 + self._bump))

        self.tick()
        out = self.daemon._sampler_out
        flip(True)
        self.tick()
        out.sent.clear()
        flip(False)
        self.tick()
        self.assertEqual([m for m in out.sent if m[0] & 0xF0 == 0xC0], [[0xC0, 24]])

    def settled(self):
        """The restart-settle window (a font change) is over."""
        self.daemon._clock = lambda: self.daemon._settle_until + 1.0

    def test_a_changed_choice_is_applied_without_any_restart(self):
        self.pick(0, 0)
        self.tick()
        self.settled()
        out = self.daemon._sampler_out
        out.sent.clear()
        self.pick(0, 24)
        self.tick()
        self.assertEqual(out.sent, self.preset(0, 24))

    def test_unrelated_ticks_send_nothing(self):
        self.pick(0, 0)
        self.tick()
        self.settled()
        self.tick()
        out = self.daemon._sampler_out
        out.sent.clear()
        for _ in range(3):
            self.tick()
        self.assertEqual(out.sent, [])

    def test_a_font_change_is_reasserted_while_the_unit_restarts_under_the_same_port_name(self):
        """A small font is back inside one poll with the same ALSA name, so the
        port never looks gone: preset, expression and effects go out again for
        the settle window, then stop."""
        self.pick(0, 0)
        self.tick()
        self.settled()
        self.tick()
        other = make_sf2(self.fonts / "g.sf2", self.FONT)
        out = self.daemon._sampler_out
        self.pick(0, 24, font=other)
        self.daemon._clock = lambda: 100.0
        self.tick()
        out.sent.clear()
        self.daemon._clock = lambda: 101.0  # the engine restarted; same port name
        self.tick()
        self.assertEqual([m for m in out.sent if m[0] & 0xF0 == 0xC0], [[0xC0, 24]])
        self.daemon._clock = lambda: 100.0 + self.module.SAMPLER_RESTART_SETTLE_S + 1
        out.sent.clear()
        self.tick()
        self.tick()
        self.assertEqual(out.sent, [], "the window closes")

    def test_a_preset_change_in_the_same_font_opens_no_window(self):
        self.pick(0, 0)
        self.tick()
        self.settled()
        self.tick()
        before = self.daemon._settle_until
        self.daemon._clock = lambda: before + 1000.0
        self.pick(0, 24)
        self.tick()
        self.assertEqual(self.daemon._settle_until, before)

    def test_an_unchanged_choice_is_not_even_read(self):
        self.pick(0, 0)
        self.tick()
        with mock.patch.object(es, "sampler_preset") as read:
            self.tick()
        read.assert_not_called()

    def test_no_engine_means_nothing_is_sent_and_the_next_connect_sends_it(self):
        from tests.test_sampler import SAMPLER_PORT, FakeMidiOut
        self.pick(0, 24)
        self.tick()
        sent = self.daemon._sampler_out.sent
        FakeMidiOut.ports = []
        self.tick()
        sent.clear()
        self.pick(0, 0)
        self.tick()
        self.assertEqual(sent, [])
        FakeMidiOut.ports = [SAMPLER_PORT]
        self.tick()
        self.assertEqual(sent, mr.sampler_expression_reset_messages(0) + self.preset(0, 0))

    def test_a_drum_kit_turns_the_swell_off_and_a_melodic_preset_turns_it_on(self):
        self.pick(0, 0)
        self.tick()
        self.assertEqual(self.binding(KEYS).apply([0xD0, 127], 0.0), [])
        keys = self.binding(KEYS)
        keys.apply([0x90, 60, 90], 0.0)
        self.assertEqual(keys.apply([0xD0, 127], 0.0), [cc11(0, 127)])
        self.pick(128, 0)
        self.tick()
        self.assertEqual(keys.apply([0xD0, 127], 0.0), [], "pressure dropped on a drum kit")
        self.assertEqual(keys.apply([0x90, 36, 90], 0.0), [[0x90, 36, 90]])
        self.pick(0, 24)
        self.tick()
        self.assertEqual(keys.apply([0x90, 62, 90], 0.0), [cc11(0, mr.SWELL_FLOOR), [0x90, 62, 90]])

    def test_switching_to_a_drum_kit_with_notes_held_ends_them_and_restores_expression(self):
        self.pick(0, 0)
        self.tick()
        keys = self.binding(KEYS)
        self.daemon._emit_to_sampler(keys, [0x90, 60, 90])
        self.daemon._emit_to_sampler(keys, [0xD0, 0])
        out = self.daemon._sampler_out
        out.sent.clear()
        self.pick(128, 0)
        self.tick()
        self.assertIn([0xB0, 123, 0], out.sent, "the held note is ended on the engine")
        self.assertIn(cc11(0, 127), out.sent, "and the swell level does not stay at the floor")

    def test_a_drum_kit_at_router_start_does_not_inherit_a_stale_swell_level(self):
        """The engine may still hold the last CC 11 from before a router restart,
        and a drum kit never sends one to correct it."""
        self.pick(128, 0)
        self.daemon = self.module.PressureRemapDaemon()
        self.daemon._out = mock.Mock(send_message=lambda m: self.surge.append(list(m)))
        self.tick()
        self.assertEqual(self.daemon._sampler_out.sent[0], cc11(0, 127))

    def test_a_reconnecting_engine_is_told_to_forget_its_swell_level(self):
        from tests.test_sampler import SAMPLER_PORT, FakeMidiOut

        self.tick()
        keys = self.binding(KEYS)
        self.daemon._emit_to_sampler(keys, [0x90, 60, 90])
        FakeMidiOut.ports = []
        self.tick()
        FakeMidiOut.ports = [SAMPLER_PORT]
        out_before = len(self.daemon._sampler_out.sent)
        self.tick()
        self.assertIn(cc11(0, 127), self.daemon._sampler_out.sent[out_before:])

    def test_a_drum_kit_chosen_before_start_is_drum_from_the_first_binding(self):
        self.pick(128, 0)
        self.daemon = self.module.PressureRemapDaemon()
        self.daemon._out = mock.Mock(send_message=lambda m: self.surge.append(list(m)))
        self.tick()
        self.assertEqual(self.binding(KEYS).apply([0xD0, 127], 0.0), [])

    def test_surge_bindings_are_untouched(self):
        self.tick()
        before = [b.channel for b in self.daemon._bindings if not b.targets_sampler]
        self.pick(0, 24)
        self.tick()
        self.assertEqual([b.channel for b in self.daemon._bindings if not b.targets_sampler], before)

    def test_the_message_encoding_matches_the_engines_bank_select_style(self):
        # bank = MSB * 128 + LSB, the engine's `mma` style (start-sampler.sh).
        self.assertEqual(mr.sampler_preset_messages(128, 5, 0), [[0xB0, 0, 1], [0xB0, 32, 0], [0xC0, 5]])
        self.assertEqual(mr.sampler_preset_messages(8, 24, 2), [[0xB2, 0, 0], [0xB2, 32, 8], [0xC2, 24]])
        self.assertEqual(len(mr.sampler_preset_messages(0, 0, None)), 48, "all sixteen channels")
        # The flag on the command line itself: the comment above it names the
        # style too, and a comment cannot keep the engine in step with the router.
        code = [ln for ln in (REPO / "scripts" / "start-sampler.sh").read_text().splitlines()
                if not ln.lstrip().startswith("#")]
        self.assertEqual([ln.strip() for ln in code if "synth.midi-bank-select" in ln],
                         [f"-o synth.midi-bank-select={mr.BANK_SELECT_STYLE} \\"])

    def test_there_is_one_place_that_decides_a_drum_kit(self):
        for path in [*(REPO / "scripts").glob("*.py"), *(REPO / "patch_browser").glob("*.py")]:
            text = path.read_text()
            self.assertNotIn("DRUM_CHANNEL", text, path)
            self.assertNotIn("soundfont_channel", text, path)
            if path.name != "soundfont_presets.py":
                self.assertNotRegex(text, r"\bDRUM_BANK\s*=", path)


class EngineSwitchFile(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "off"

    def test_round_trip_and_independence(self):
        sw.set_off("sampler", True, self.path)
        sw.set_off("looper", True, self.path)
        self.assertEqual(sw.off_engines(self.path), {"sampler", "looper"})
        sw.set_off("sampler", False, self.path)
        self.assertEqual(sw.off_engines(self.path), {"looper"})

    def test_nothing_saved_means_the_defaults(self):
        self.assertFalse(sw.is_off("sampler", self.path))
        self.assertTrue(sw.is_off("looper", self.path), "the looper is opt-in")
        self.assertIsNone(sw.off_stamp(self.path))

    def test_unknown_names_and_junk_are_ignored(self):
        self.path.write_text("bogus\nlooper\n\n")
        self.assertEqual(sw.off_engines(self.path), {"looper"})
        with self.assertRaises(ValueError):
            sw.set_off("bogus", True, self.path)

    def test_the_file_is_per_device_state(self):
        name = ".patch_browser_engines_off"  # the production name; the suite points OFF_FILE elsewhere
        self.assertIn(name, (REPO / "config/platform/external-state-paths.list").read_text().split())
        self.assertIn(name, (REPO / "scripts/library-snapshot-settings.sh").read_text())


class GateScript(unittest.TestCase):
    GATE = REPO / "scripts" / "engine-gate.sh"

    def setUp(self):
        self.file = Path(self.enterContext(tempfile.TemporaryDirectory())) / "off"

    def run_gate(self, engine):
        env = {"PATH": os.environ["PATH"], "HOME": str(self.file.parent), "MPE_ENV_FILE": "",
               "MPE_ENGINES_OFF_FILE": str(self.file), "MPE_SAMPLER": "1"}
        return subprocess.run(["bash", str(self.GATE), engine], env=env, capture_output=True,
                              text=True, timeout=30)

    def test_no_owner_choice_runs_the_sampler_and_skips_the_opt_in_looper(self):
        self.assertEqual(self.run_gate("sampler").returncode, 0)
        self.assertEqual(self.run_gate("looper").returncode, 1)

    def test_a_switched_off_engine_is_skipped_with_exit_1_not_a_failure_code(self):
        sw.set_off("sampler", True, self.file)
        p = self.run_gate("sampler")
        self.assertEqual(p.returncode, 1)
        self.assertIn("switched off", p.stdout)

    def test_the_other_engine_still_runs(self):
        sw.set_off("looper", False, self.file)
        sw.set_off("sampler", True, self.file)
        self.assertEqual(self.run_gate("looper").returncode, 0)

    def test_all_the_looper_stack_and_the_sampler_are_gated(self):
        for unit, engine in (("mpe-sampler", "sampler"), ("mpe-sooperlooper", "looper"),
                             ("mpe-looper-session", "looper")):
            text = (REPO / "config" / f"{unit}.service").read_text()
            self.assertIn(f"ExecCondition=@MPE_MODULE_REPO@/scripts/engine-gate.sh {engine}", text, unit)

    def prefilter_units(self, published: str | None) -> list[str]:
        """Run the watchdog's real pre-filter against a stub `systemctl` and
        return the units it asked about."""
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        bin_dir = tmp / "bin"
        bin_dir.mkdir()
        log = tmp / "asked"
        (bin_dir / "systemctl").write_text(f'#!/bin/sh\nshift\necho "$@" > "{log}"\nfor u in "$@"; do echo active; done\n')
        (bin_dir / "systemctl").chmod(0o755)
        state = tmp / "engines.state"
        if published is not None:
            state.write_text(published)
        script = (f'source "{REPO}/scripts/surge-watchdog.sh"; _reconcile_looper_units_if_needed')
        subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=30,
                       env={"PATH": f"{bin_dir}:{os.environ['PATH']}", "HOME": str(tmp), "MPE_ENGINES_STATE_FILE": str(state),
                            "MPE_MODULE_REPO": str(REPO), "MPE_RUN_DIR": str(tmp)})
        return log.read_text().split()

    def test_the_watchdog_prefilter_skips_a_switched_off_looper_without_forking_python(self):
        self.assertEqual(self.prefilter_units("sampler=run\nlooper=off-owner\n"), ["sl-watchdog.service"])

    def test_the_watchdog_prefilter_checks_the_looper_engine_when_it_runs(self):
        both = ["sl-watchdog.service", "mpe-sooperlooper.service"]
        self.assertEqual(self.prefilter_units("sampler=run\nlooper=run\n"), both)

    def test_an_absent_published_answer_is_asked_of_the_authority_once_and_published(self):
        """After a boot where no gate has run, the file is absent. The watchdog
        asks the authority to publish it (the default looper is off, so the
        engine is not checked) instead of forking the reconciler every cycle."""
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        state = tmp / "engines.state"
        env = {"PATH": os.environ["PATH"], "HOME": str(tmp), "MPE_ENGINES_STATE_FILE": str(state),
               "MPE_ENGINES_OFF_FILE": str(tmp / "owner"), "MPE_MODULE_REPO": str(REPO)}
        script = (f'source "{REPO}/scripts/surge-watchdog.sh"; mpe_engine_ensure_published; '
                  'mpe_engine_ensure_published; mpe_engine_off looper && echo off')
        p = subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=30, env=env)
        self.assertEqual(p.stdout.split()[-1], "off", p.stdout + p.stderr)
        self.assertIn("looper=off-default", state.read_text())

    def test_when_publishing_is_impossible_the_watchdog_tries_once_and_fails_open(self):
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        calls = tmp / "calls"
        fake = tmp / "repo" / "patch_browser"
        fake.mkdir(parents=True)
        (tmp / "repo" / "scripts" / "lib").mkdir(parents=True)
        for name in ("engine-switch-check.sh", "audio-engine.sh"):
            (tmp / "repo" / "scripts" / "lib" / name).write_text((REPO / "scripts" / "lib" / name).read_text())
        (fake / "engine_switch.py").write_text(f'open("{calls}", "a").write("x")\nraise SystemExit(2)\n')
        env = {"PATH": os.environ["PATH"], "HOME": str(tmp), "MPE_ENGINES_STATE_FILE": str(tmp / "nope" / "engines.state")}
        script = (f'source "{tmp}/repo/scripts/lib/engine-switch-check.sh"; source "{tmp}/repo/scripts/lib/audio-engine.sh" 2>/dev/null; '
                  'for i in 1 2 3; do mpe_engine_ensure_published 2>/dev/null; done; mpe_engine_off looper || echo open')
        p = subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=30, env=env)
        self.assertEqual(calls.read_text(), "x", "one attempt, however many cycles")
        self.assertIn("open", p.stdout)


class LooperReconcile(unittest.TestCase):
    def test_the_python_reconciler_leaves_a_switched_off_looper_alone(self):
        with mock.patch.object(ct, "maintenance_mode_active", return_value=False), \
                mock.patch.object(sw, "decide", return_value=sw.Decision.OFF_OWNER), \
                mock.patch.object(ct, "systemd_unit_active", return_value=True), \
                mock.patch.object(ct, "_systemctl") as systemctl:
            ct.ensure_looper_units_running()
        systemctl.assert_not_called()


class LooperToggle(BarCase):
    def center(self, rect):
        return rect.x + rect.w // 2, rect.y + rect.h // 2

    def test_off_stops_the_whole_stack_and_is_remembered(self):
        with mock.patch.object(es.threading, "Thread") as thread:
            self.assertTrue(es.set_looper(False))
        self.assertTrue(sw.is_off("looper"))
        with mock.patch.object(es.subprocess, "run") as sub:
            thread.call_args.kwargs["target"]()
        argv = sub.call_args.args[0]
        self.assertEqual(argv[:4], ["sudo", "-n", "systemctl", "stop"])
        self.assertEqual(argv[4:], ["mpe-looper-session.service", "mpe-sooperlooper.service"],
                         "stop in reverse start order; the watchdog always runs and is not stopped")

    def test_on_clears_it_and_starts_the_stack(self):
        sw.set_off("looper", True)
        with mock.patch.object(es.threading, "Thread") as thread:
            self.assertTrue(es.set_looper(True))
        self.assertFalse(sw.is_off("looper"))
        with mock.patch.object(es.subprocess, "run") as sub:
            thread.call_args.kwargs["target"]()
        self.assertEqual(sub.call_args.args[0][:4], ["sudo", "-n", "systemctl", "start"])

    def test_the_settings_row_toggles_it_and_the_ui_reads_the_saved_state_at_start(self):
        b = self.browser()
        self.assertTrue(b.looper_off, "no owner choice: the looper is opt-in")
        b._layout_settings_content()
        self.assertGreater(b.looper_engine_toggle_rect.h, 0)
        with mock.patch.object(es.threading, "Thread"):
            b._toggle_looper_engine()
        self.assertFalse(b.looper_off)
        self.assertFalse(sw.is_off("looper"))
        with mock.patch.object(es.threading, "Thread"):
            b._toggle_looper_engine()
        self.assertTrue(b.looper_off)
        self.assertTrue(sw.is_off("looper"))
        self.assertTrue(self.browser().looper_off, "a new UI process: off from the first frame")
        b._open_settings_panel()
        screen_rect = b._panel_local_to_screen(b.looper_engine_toggle_rect, scrolled=True)
        self.assertEqual(
            b._settings_hit_at((screen_rect.x + screen_rect.w // 2, screen_rect.y + screen_rect.h // 2)),
            "looper_engine",
        )

    def test_a_failed_switch_changes_nothing(self):
        b = self.browser()
        with mock.patch.object(es, "set_looper", return_value=False), mock.patch.object(b, "_toast") as toast:
            b._toggle_looper_engine()
        self.assertTrue(b.looper_off)
        toast.assert_called_once()

    def test_the_router_is_not_touched_by_the_toggle(self):
        text = (REPO / "patch_browser" / "engine_slots.py").read_text()
        self.assertNotIn("mpe-pressure-remap", text)


if __name__ == "__main__":
    unittest.main()


# --- item 4: the sampler's effects ----------------------------------------------

import json  # noqa: E402

from patch_browser import mixer_controls as mc  # noqa: E402
from patch_browser import sampler_fx as fx  # noqa: E402
from tests.test_engine_slots import ROW_LUMI  # noqa: E402
from tests.test_sampler import DaemonCase  # noqa: E402


class FxFileAndStore(unittest.TestCase):
    def setUp(self):
        self.dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.store, self.pub = self.dir / "store.json", self.dir / "pub.json"
        self.clock = mock.Mock(return_value=100.0)
        self.fx = fx.SamplerFx(store_path=self.store, publish_path=self.pub, clock=self.clock)

    def published(self):
        return fx.read_published(self.pub)

    def test_a_missing_or_corrupt_file_is_dry_with_the_wheel_on_the_engine(self):
        self.assertEqual(fx.read_published(self.dir / "none"), fx.Published(0, 0, "passthrough"))
        self.pub.write_text("{nope")
        self.assertEqual(self.published(), fx.Published(0, 0, "passthrough"))
        self.pub.write_text(json.dumps({"reverb": "x", "chorus": 999, "wheel": "bogus"}))
        self.assertEqual(self.published(), fx.Published(0, 127, "passthrough"))

    def test_levels_become_cc_values(self):
        self.assertEqual((fx.to_cc(0), fx.to_cc(1), fx.to_cc(0.5), fx.to_cc(9), fx.to_cc(-1)), (0, 127, 64, 127, 0))

    def test_a_soundfont_with_no_entry_is_dry(self):
        self.fx.follow_font("/sf/a.sf2")
        self.assertEqual((self.fx.reverb, self.fx.chorus), (0.0, 0.0))
        self.assertEqual(self.published(), fx.Published(0, 0, "passthrough"))

    def test_amounts_are_remembered_per_soundfont(self):
        self.fx.follow_font("/sf/a.sf2")
        self.fx.set_level("reverb", 0.5, final=True)
        self.fx.follow_font("/sf/b.sf2")
        self.assertEqual(self.fx.reverb, 0.0)
        self.fx.set_level("chorus", 1.0, final=True)
        self.fx.follow_font("/sf/a.sf2")
        self.assertEqual((self.fx.reverb, self.fx.chorus), (0.5, 0.0))
        self.assertEqual(self.published(), fx.Published(64, 0, "passthrough"))
        again = fx.SamplerFx(store_path=self.store, publish_path=self.pub)
        again.follow_font("/sf/b.sf2")
        self.assertEqual((again.reverb, again.chorus), (0.0, 1.0))

    def test_the_same_font_again_does_not_reload_or_republish(self):
        self.fx.follow_font("/sf/a.sf2")
        self.fx.set_level("reverb", 0.5, final=True)
        self.pub.unlink()
        self.fx.follow_font("/sf/a.sf2")
        self.assertFalse(self.pub.exists())

    def test_a_drag_is_throttled_and_the_release_always_publishes(self):
        self.fx.follow_font("/sf/a.sf2")
        self.fx.set_level("reverb", 0.2)
        self.assertEqual(self.published().reverb, fx.to_cc(0.2))
        self.fx.set_level("reverb", 0.9)  # same instant: held back
        self.assertEqual(self.published().reverb, fx.to_cc(0.2))
        self.fx.finish()
        self.assertEqual(self.published().reverb, fx.to_cc(0.9))
        self.assertEqual(json.loads(self.store.read_text())["fonts"]["/sf/a.sf2"]["reverb"], 0.9)

    def test_wheel_cycles_and_persists_globally(self):
        self.assertEqual([self.fx.cycle_wheel() for _ in range(3)], ["reverb", "chorus", "passthrough"])
        self.fx.cycle_wheel()
        self.assertEqual(self.published().wheel, "reverb")
        self.assertEqual(fx.SamplerFx(store_path=self.store, publish_path=self.pub).wheel, "reverb")

    def test_the_effect_the_wheel_owns_is_locked(self):
        self.fx.cycle_wheel()
        self.assertTrue(self.fx.locked("reverb"))
        self.assertFalse(self.fx.locked("chorus"))

    def test_the_effect_the_wheel_owns_is_not_published_so_it_cannot_be_snapped_back(self):
        self.fx.follow_font("/sf/a.sf2")
        self.fx.set_level("reverb", 0.5, final=True)
        self.fx.cycle_wheel()  # reverb
        self.assertTrue(self.fx.locked("reverb"))
        self.fx.set_level("chorus", 0.3, final=True)  # any other publish
        published = self.published()
        self.assertIsNone(published.reverb, "the wheel owns it: nothing to send")
        self.assertEqual(published.chorus, fx.to_cc(0.3))
        self.fx.cycle_wheel()  # chorus
        self.assertEqual(self.published().reverb, fx.to_cc(0.5), "released: the slider's amount returns")
        self.assertIsNone(self.published().chorus)

    def test_the_state_files_are_per_device_state(self):
        name = fx.STORE_FILE.name
        self.assertIn(name, (REPO / "config/platform/external-state-paths.list").read_text().split())
        self.assertIn(name, (REPO / "scripts/library-snapshot-settings.sh").read_text())


class WheelOnTheBinding(unittest.TestCase):
    def test_cc1_is_untouched_by_default(self):
        self.assertEqual(binding().apply([0xB0, 1, 70], 0.0), [[0xB0, 1, 70]])

    def test_cc1_becomes_the_effect_send_when_assigned(self):
        b = binding()
        b.wheel_cc = fx.CC_REVERB
        self.assertEqual(b.apply([0xB0, 1, 70], 0.0), [[0xB0, 91, 70]])
        b.wheel_cc = fx.CC_CHORUS
        self.assertEqual(b.apply([0xB0, 1, 33], 0.0), [[0xB0, 93, 33]])

    def test_it_goes_to_the_sampler_channel_and_other_ccs_pass(self):
        b = binding(channel=9)
        b.wheel_cc = fx.CC_REVERB
        self.assertEqual(b.apply([0xB3, 1, 70], 0.0), [[0xB9, 91, 70]])
        self.assertEqual(b.apply([0xB3, 64, 127], 0.0), [[0xB9, 64, 127]])

    def test_a_new_binding_takes_the_wheel_from_the_config(self):
        cfg = mr.SamplerConfig(enabled=True, sources=("drum pad",)).with_wheel_cc(93)
        self.assertEqual(mr.bind_source(PADS, CLASSIC, sampler=cfg).wheel_cc, 93)

    def test_fx_messages_go_to_the_channel_or_to_all_sixteen(self):
        self.assertEqual(mr.sampler_fx_messages(10, 20, 0), [[0xB0, 91, 10], [0xB0, 93, 20]])
        self.assertEqual(len(mr.sampler_fx_messages(0, 0, None)), 32)
        self.assertEqual(mr.sampler_fx_messages(None, 20, 0), [[0xB0, 93, 20]])
        self.assertEqual(len(mr.sampler_fx_messages(None, None, None)), 0)


class RouterAppliesSamplerFx(DaemonCase):
    env = {"MPE_SAMPLER": "1", "MPE_SAMPLER_SOURCES": "drum pad", "MPE_SAMPLER_CHANNEL": "10"}

    def setUp(self):
        super().setUp()
        self.fxfile = Path(self._tmp.name) / "sampler-fx.json"
        p = mock.patch.object(fx, "route_path", return_value=self.fxfile)
        p.start()
        self.addCleanup(p.stop)
        self.out = self.connect_sampler()
        self.out.sent.clear()
        self.now = 1000.0

    def connect_sampler(self):
        from tests.test_sampler import SAMPLER_PORT, FakeMidiOut
        FakeMidiOut.ports = [SAMPLER_PORT]
        self.daemon._maintain_sampler_out()
        return self.daemon._sampler_out

    def tick(self):
        self.now += 1.0
        self.daemon._refresh_sampler_fx(self.now)

    def publish(self, **kw):
        self.fxfile.write_text(json.dumps(kw))
        os.utime(self.fxfile, (1_700_000_000 + self.now, 1_700_000_000 + self.now))

    def test_a_fresh_engine_is_told_dry_with_no_file_at_all(self):
        self.tick()
        self.assertEqual(self.out.sent, mr.sampler_fx_messages(0, 0, 9))

    def test_an_effect_the_wheel_owns_gets_no_send_from_a_publish(self):
        self.tick()
        self.out.sent.clear()
        self.publish(reverb=None, chorus=20, wheel="reverb")
        self.tick()
        self.assertEqual(self.out.sent, [[0xB9, 93, 20]], "no CC 91: the wheel's position stands")

    def test_a_restarted_engine_is_told_dry_for_the_wheel_owned_effect_once(self):
        self.publish(reverb=None, chorus=20, wheel="reverb")
        self.tick()
        self.assertEqual(self.out.sent, [[0xB9, 91, 0], [0xB9, 93, 20]], "the engine's own default is not left standing")
        self.out.sent.clear()
        self.publish(reverb=None, chorus=30, wheel="reverb")
        self.tick()
        self.assertEqual(self.out.sent, [[0xB9, 93, 30]], "afterwards the wheel's position stands again")

    def test_a_published_amount_is_sent_on_the_sampler_channel(self):
        self.tick()
        self.out.sent.clear()
        self.publish(reverb=50, chorus=20, wheel="passthrough")
        self.tick()
        self.assertEqual(self.out.sent, [[0xB9, 91, 50], [0xB9, 93, 20]])

    def test_an_unchanged_file_is_not_reread_or_resent(self):
        self.publish(reverb=50, chorus=20)
        self.tick()
        self.out.sent.clear()
        with mock.patch.object(fx, "read_published") as read:
            self.tick()
        read.assert_not_called()
        self.assertEqual(self.out.sent, [])

    def test_the_throttle_holds_a_tick_inside_the_interval(self):
        self.tick()
        self.out.sent.clear()
        self.publish(reverb=9)
        self.daemon._refresh_sampler_fx(self.now + 0.01)
        self.assertEqual(self.out.sent, [])

    def test_a_restarted_engine_gets_the_amounts_again(self):
        self.publish(reverb=50, chorus=20)
        self.tick()
        self.out.sent.clear()
        self.daemon._sampler_outage("engine restarted")
        self.connect_sampler()
        self.tick()
        self.assertEqual(self.out.sent, [[0xB9, 91, 50], [0xB9, 93, 20]])

    def test_the_wheel_target_reaches_the_bindings(self):
        b = self.daemon._make_binding(PADS, CLASSIC)
        self.daemon._bindings = [b]
        self.publish(reverb=0, chorus=0, wheel="chorus")
        self.tick()
        self.assertEqual(b.wheel_cc, 93)
        self.assertEqual(self.daemon._make_binding(PADS, CLASSIC).wheel_cc, 93)
        self.publish(reverb=0, chorus=0, wheel="passthrough")
        self.tick()
        self.assertIsNone(b.wheel_cc)

    def test_nothing_is_sent_without_a_sampler_connected(self):
        self.daemon._sampler_outage("gone")
        self.out.sent.clear()
        self.publish(reverb=50)
        self.tick()
        self.assertEqual(self.out.sent, [])

    def test_the_channel_change_resends_on_the_new_channel(self):
        self.tick()
        self.out.sent.clear()
        self.daemon._fx_dirty = True
        self.daemon._sampler_cfg = dataclasses.replace(self.daemon._sampler_cfg, channel=0)
        self.tick()
        self.assertEqual(self.out.sent, mr.sampler_fx_messages(0, 0, 0))

    def test_start_sampler_turns_reverb_and_chorus_on(self):
        text = (REPO / "scripts" / "start-sampler.sh").read_text()
        self.assertIn("synth.reverb.active=1", text)
        self.assertIn("synth.chorus.active=1", text)


class SamplerEffectsPanel(BarCase):
    def center(self, rect):
        return rect.x + rect.w // 2, rect.y + rect.h // 2

    def ids(self, b):
        return [c.channel_id for c in b.mixer_channels]

    def with_sampler(self):
        self.publish(ROW_LUMI)
        return self.browser()

    def test_surge_slot_active_the_strip_is_exactly_the_old_one(self):
        b = self.with_sampler()
        before = self.ids(b)
        self.assertEqual(b.active_engine, "surge")
        self.assertNotIn("sampler_reverb", before)
        self.assertEqual([c.spec.channel_id for c in mc.mixer_controls_for_browser(b)],
                         [c.spec.channel_id for c in mc._MIXER_CONTROLS])
        b._set_active_engine("sampler")
        b._set_active_engine("surge")
        self.assertEqual(self.ids(b), before)

    def test_sampler_slot_active_shows_volume_only_where_it_reaches_the_sampler(self):
        """The sampler bypasses the FX host, so trim mode's stage gain cannot move
        it: the fader is offered only in device mode (the DAC's own level)."""
        b = self.with_sampler()
        b._set_active_engine("sampler")
        b.device_volume = mock.Mock(active=True)
        b._layout()
        self.assertEqual(self.ids(b), ["volume", "sampler_reverb", "sampler_chorus"])
        b.device_volume = mock.Mock(active=False)
        b._layout()
        self.assertEqual(self.ids(b), ["sampler_reverb", "sampler_chorus"])

    def test_without_a_sampler_the_sampler_strip_can_never_show(self):
        self.publish(ROW_LUMI, sampler=False)
        b = self.browser()
        b.active_engine = "sampler"
        self.assertNotIn("sampler_reverb", [c.spec.channel_id for c in mc.mixer_controls_for_browser(b)])

    def test_a_slider_drag_sets_the_amount_and_publishes_it_for_the_router(self):
        b = self.with_sampler()
        b._set_active_engine("sampler")
        channel = next(c for c in b.mixer_channels if c.channel_id == "sampler_reverb")
        b._set_mixer_value(channel, 0.5, persist=True)
        self.assertEqual(b.sampler_fx.reverb, 0.5)
        self.assertEqual(fx.read_published(self.root / "sampler-fx.json").reverb, 64)

    def test_reverb_and_chorus_move_independently(self):
        b = self.with_sampler()
        b._set_active_engine("sampler")
        by_id = {c.channel_id: c for c in b.mixer_channels}
        b._set_mixer_value(by_id["sampler_reverb"], 0.25, persist=True)
        b._set_mixer_value(by_id["sampler_chorus"], 0.75, persist=True)
        self.assertEqual((b.sampler_fx.reverb, b.sampler_fx.chorus), (0.25, 0.75))

    def test_the_wheel_switch_cycles_and_is_hit_testable(self):
        b = self.with_sampler()
        b._set_active_engine("sampler")
        self.assertGreater(b.mod_wheel_switch_rect.w, 0, "no FX host needed")
        self.assertTrue(b._mod_wheel_switch_hit(self.center(b.mod_wheel_switch_rect)))
        self.assertEqual(b._sampler_wheel_label(), "Wheel: Sampler")
        b._toggle_mod_wheel_target()
        self.assertEqual(b._sampler_wheel_label(), "Wheel: Reverb")
        b._toggle_mod_wheel_target()
        self.assertEqual(b._sampler_wheel_label(), "Wheel: Chorus")
        b._toggle_mod_wheel_target()
        self.assertEqual(b._sampler_wheel_label(), "Wheel: Sampler")
        b._draw_mod_wheel_row()

    def test_a_slider_the_wheel_owns_is_greyed_and_takes_no_input(self):
        b = self.with_sampler()
        b._set_active_engine("sampler")
        b._toggle_mod_wheel_target()  # reverb
        reverb = next(c for c in b.mixer_channels if c.channel_id == "sampler_reverb")
        self.assertFalse(b._mixer_channel_enabled(reverb))
        b._set_mixer_value(reverb, 0.9, persist=True)
        self.assertEqual(b.sampler_fx.reverb, 0.0)
        chorus = next(c for c in b.mixer_channels if c.channel_id == "sampler_chorus")
        self.assertTrue(b._mixer_channel_enabled(chorus))

    def test_the_surge_wheel_switch_is_unchanged_with_the_surge_slot_active(self):
        b = self.with_sampler()
        self.assertFalse(b._sampler_slot_active())
        self.assertEqual(b.mod_wheel_switch_rect.w, 0, "the FX host is off in this fixture")

    def test_the_slot_tap_switches_the_strip(self):
        b = self.with_sampler()
        with mock.patch.object(es, "list_soundfonts", return_value=[]):
            b._select_soundfont(self.font)
        self.assertEqual(b.active_engine, "sampler")
        self.assertIn("sampler_reverb", self.ids(b))
        b._handle_browser_tap(self.center(b.engine_slot_rects["surge"]))
        self.assertNotIn("sampler_reverb", self.ids(b))

    def test_each_soundfont_remembers_its_amounts(self):
        first = self.root / "First.sf2"
        first.write_text("x")
        es.set_choice(first, self.choice)
        b = self.with_sampler()
        b._set_active_engine("sampler")
        b.sampler_fx.set_level("reverb", 0.4, final=True)
        other = self.root / "Other.sf2"
        other.write_text("x")
        es.set_choice(other, self.choice)
        b._refresh_engine_slots(force=True)
        self.assertEqual(b.sampler_fx.reverb, 0.0)
        es.set_choice(first, self.choice)
        b._refresh_engine_slots(force=True)
        self.assertEqual(b.sampler_fx.reverb, 0.4)
