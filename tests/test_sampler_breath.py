"""Sampler "Expr." presets: pressure drives CC 2 (breath), as exact message
sequences. A breath preset takes its level from CC 2, not velocity; the router
turns pressure into it, and everything else stays as it was."""

from __future__ import annotations

import json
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
from midi_device import KIND_CLASSIC  # noqa: E402
from patch_browser import engine_slots as es  # noqa: E402
from patch_browser.json_store import atomic_write_json  # noqa: E402
from tests.test_sampler import CLASSIC, MPE, PADS  # noqa: E402
from tests.test_sampler_slot_fx import A, B, SlotFxCase  # noqa: E402

FLOOR, FIXED = 40, 90   # fixed here, apart from the shipped values, so a re-measure does not move these tests


def cc2(channel, value):
    return [0xB0 | channel, 2, value]


def pressure_value(p):
    return FLOOR + p * (127 - FLOOR) // 127


class ShippedValues(unittest.TestCase):
    def test_the_measured_constants(self):
        """The values the 2026-12-06 render chose. Changing BREATH_FIXED makes
        every Expr. calibration row stale, so a change here is deliberate."""
        self.assertEqual((mr.BREATH_FLOOR, mr.BREATH_FIXED), (32, 84))
        self.assertLess(mr.BREATH_FLOOR, mr.BREATH_FIXED)


class Constants(unittest.TestCase):
    def setUp(self):
        for name, value in (("BREATH_FLOOR", FLOOR), ("BREATH_FIXED", FIXED)):
            patcher = mock.patch.object(mr, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)


def rig(classification, *, channel=0, breath=True):
    """One binding on Sampler A, with breath on or off."""
    cfg = mr.SamplerConfig(enabled=True, sources=("drum pad",), channel=channel, channel_b=1)
    b = mr.bind_source(PADS, classification, sampler=cfg, target=mr.TARGET_SAMPLER_A)
    if breath:
        cfg.swell_for(mr.TARGET_SAMPLER_A).set_breath(True)
    return cfg, b


def send(b, *messages):
    out = []
    for m in messages:
        out.append(b.apply(list(m), 0.0))
    return out


class BreathFromPressureOnMpe(Constants):
    def test_the_first_note_primes_cc2_at_the_floor_before_the_note_on(self):
        _, b = rig(MPE)
        self.assertEqual(b.apply([0x92, 60, 90], 0.0), [cc2(0, FLOOR), [0x90, 60, 90]])

    def test_channel_pressure_becomes_cc2_and_no_pressure_message_goes_out(self):
        _, b = rig(MPE)
        b.apply([0x92, 60, 90], 0.0)
        self.assertEqual(b.apply([0xD2, 127], 0.0), [cc2(0, 127)])
        self.assertEqual(b.apply([0xD2, 0], 0.0), [cc2(0, FLOOR)])

    def test_pressure_is_linear_between_the_floor_and_full(self):
        _, b = rig(MPE)
        b.apply([0x92, 60, 90], 0.0)
        self.assertEqual(b.apply([0xD2, 50], 0.0), [cc2(0, pressure_value(50))])

    def test_key_pressure_does_the_same_and_is_consumed(self):
        _, b = rig(MPE)
        b.apply([0x92, 60, 90], 0.0)
        self.assertEqual(b.apply([0xA2, 60, 127], 0.0), [cc2(0, 127)])

    def test_an_unchanged_value_is_not_sent_again(self):
        _, b = rig(MPE)
        b.apply([0x92, 60, 90], 0.0)
        b.apply([0xD2, 70], 0.0)
        self.assertEqual(b.apply([0xD2, 70], 0.0), [])

    def test_pressure_with_nothing_held_sends_nothing_and_is_consumed(self):
        _, b = rig(MPE)
        self.assertEqual(b.apply([0xD2, 100], 0.0), [])

    def test_the_last_release_sends_nothing_so_the_tail_decays_from_where_it_was(self):
        _, b = rig(MPE)
        b.apply([0x92, 60, 90], 0.0)
        b.apply([0xD2, 0], 0.0)
        self.assertEqual(b.apply([0x82, 60, 0], 0.0), [[0x80, 60, 0]])

    def test_no_cc11_is_ever_sent_while_breath_is_on(self):
        with mock.patch.object(mr, "PRESSURE_SWELL", True):
            _, b = rig(MPE)
            out = send(b, [0x92, 60, 90], [0xD2, 100], [0xD2, 0], [0x82, 60, 0])
        self.assertNotIn(11, [m[1] for step in out for m in step if (m[0] & 0xF0) == 0xB0])


class FixedLevelOnClassic(Constants):
    def test_a_classic_keyboards_first_note_primes_the_fixed_level(self):
        _, b = rig(CLASSIC)
        self.assertEqual(b.apply([0x90, 60, 90], 0.0), [cc2(0, FIXED), [0x90, 60, 90]])

    def test_velocity_never_sets_the_level_even_with_the_translators_flag_on(self):
        with mock.patch("midi_translate.CLASSIC_VELOCITY_PRESSURE", True):
            _, b = rig(CLASSIC)
            self.assertEqual(b.apply([0x90, 60, 20], 0.0), [cc2(0, FIXED), [0x90, 60, 20]])

    def test_zero_pressure_never_switches_the_mode(self):
        _, b = rig(CLASSIC)
        b.apply([0x90, 60, 90], 0.0)
        self.assertEqual(b.apply([0xD0, 0], 0.0), [])
        self.assertEqual(b.apply([0xA0, 60, 0], 0.0), [])
        b.apply([0x80, 60, 0], 0.0)
        self.assertEqual(b.apply([0x90, 62, 90], 0.0), [[0x90, 62, 90]], "still fixed: CC 2 already at the fixed level")

    def test_the_first_non_zero_pressure_switches_for_good(self):
        _, b = rig(CLASSIC)
        b.apply([0x90, 60, 90], 0.0)
        self.assertEqual(b.apply([0xD0, 40], 0.0), [cc2(0, pressure_value(40))])
        self.assertEqual(b.apply([0x80, 60, 0], 0.0), [[0x80, 60, 0]])
        self.assertEqual(b.apply([0x90, 62, 90], 0.0), [cc2(0, FLOOR), [0x90, 62, 90]],
                         "later notes start at the floor")

    def test_key_pressure_switches_too(self):
        _, b = rig(CLASSIC)
        b.apply([0x90, 60, 90], 0.0)
        self.assertEqual(b.apply([0xA0, 60, 40], 0.0), [cc2(0, pressure_value(40))])

    def test_the_two_devices_modes_are_independent(self):
        cfg = mr.SamplerConfig(enabled=True, sources=("a", "b"), channel=0)
        keys = mr.bind_source("Keys A", CLASSIC, sampler=cfg, target=mr.TARGET_SAMPLER_A)
        seab = mr.bind_source("Seaboard B", MPE, sampler=cfg, target=mr.TARGET_SAMPLER_A)
        cfg.swell.set_breath(True)
        keys.apply([0x90, 60, 90], 0.0)
        self.assertEqual(seab.apply([0x92, 64, 90], 0.0), [[0x90, 64, 90]], "floor is under the keyboard's fixed level")
        self.assertEqual(seab.apply([0xD2, 127], 0.0), [cc2(0, 127)], "the swell rises above the fixed note")
        self.assertEqual(seab.apply([0xD2, 0], 0.0), [cc2(0, FIXED)], "and falls back to it, not below")

    def test_a_classic_device_sending_cc2_is_a_breath_source(self):
        _, b = rig(CLASSIC)
        b.apply([0x90, 60, 90], 0.0)
        self.assertEqual(b.apply([0xB0, 2, 0], 0.0), [])
        self.assertEqual(b.apply([0xB0, 2, 100], 0.0), [cc2(0, pressure_value(100))])


class MaxRule(Constants):
    def test_cc2_follows_the_larger_pressure_and_rederives_on_release(self):
        _, b = rig(MPE)
        b.apply([0x91, 60, 90], 0.0)
        b.apply([0x92, 64, 90], 0.0)
        self.assertEqual(b.apply([0xD1, 100], 0.0), [cc2(0, pressure_value(100))])
        self.assertEqual(b.apply([0xD2, 40], 0.0), [], "the quieter note does not lower the level")
        self.assertEqual(b.apply([0x81, 60, 0], 0.0), [[0x80, 60, 0], cc2(0, pressure_value(40))])
        self.assertEqual(b.apply([0x82, 64, 0], 0.0), [[0x80, 64, 0]], "the last release sends nothing")

    def test_a_note_on_does_not_pass_the_last_notes_pressure_on(self):
        _, b = rig(MPE)
        b.apply([0x91, 60, 90], 0.0)
        b.apply([0xD1, 100], 0.0)
        b.apply([0x81, 60, 0], 0.0)
        self.assertEqual(b.apply([0x91, 62, 90], 0.0), [cc2(0, FLOOR), [0x90, 62, 90]])


class NoRepeatSharingWithCc11(Constants):
    def test_the_first_prime_is_never_swallowed_even_at_127(self):
        with mock.patch.object(mr, "BREATH_FIXED", 127):
            _, b = rig(CLASSIC)
            self.assertEqual(b.apply([0x90, 60, 90], 0.0), [cc2(0, 127), [0x90, 60, 90]])

    def test_forget_levels_makes_the_next_note_prime_again(self):
        with mock.patch.object(mr, "BREATH_FIXED", 127):
            cfg, b = rig(CLASSIC)
            b.apply([0x90, 60, 90], 0.0)
            b.apply([0x80, 60, 0], 0.0)
            self.assertEqual(b.apply([0x90, 60, 90], 0.0), [[0x90, 60, 90]], "unchanged: filtered")
            b.apply([0x80, 60, 0], 0.0)
            cfg.swell.forget_levels()
            self.assertEqual(b.apply([0x90, 60, 90], 0.0), [cc2(0, 127), [0x90, 60, 90]])

    def test_clear_makes_the_next_note_prime_again(self):
        cfg, b = rig(CLASSIC)
        b.apply([0x90, 60, 90], 0.0)
        cfg.swell.clear()
        self.assertEqual(b.apply([0x90, 60, 90], 0.0), [cc2(0, FIXED), [0x90, 60, 90]])

    def test_cc11_values_do_not_stand_in_for_cc2_values(self):
        with mock.patch.object(mr, "PRESSURE_SWELL", True):
            cfg, b = rig(CLASSIC, breath=False)
            b.apply([0x90, 60, 90], 0.0)  # primes CC 11 at the swell floor
            cfg.swell.set_breath(True)
            b.apply([0x80, 60, 0], 0.0)
            out = b.apply([0x90, 60, 90], 0.0)
        self.assertIn(cc2(0, FIXED), out)


class ResetPoints(Constants):
    def test_release_owner_drops_the_mode(self):
        cfg, b = rig(CLASSIC)
        b.apply([0x90, 60, 90], 0.0)
        b.apply([0xD0, 40], 0.0)
        cfg.swell.release_owner(PADS, 0)
        self.assertEqual(b.apply([0x90, 60, 90], 0.0), [cc2(0, FIXED), [0x90, 60, 90]])

    def test_forget_owners_drops_every_mode(self):
        cfg, b = rig(CLASSIC)
        b.apply([0x90, 60, 90], 0.0)
        b.apply([0xD0, 40], 0.0)
        b.apply([0x80, 60, 0], 0.0)
        cfg.swell.forget_owners()
        self.assertEqual(b.apply([0x90, 60, 90], 0.0), [cc2(0, FIXED), [0x90, 60, 90]])

    def test_release_owner_rederives_cc2_for_the_other_device_by_its_own_mode(self):
        cfg = mr.SamplerConfig(enabled=True, sources=("a", "b"), channel=0)
        keys = mr.bind_source("Keys A", CLASSIC, sampler=cfg, target=mr.TARGET_SAMPLER_A)
        seab = mr.bind_source("Seaboard B", MPE, sampler=cfg, target=mr.TARGET_SAMPLER_A)
        cfg.swell.set_breath(True)
        keys.apply([0x90, 60, 90], 0.0)
        seab.apply([0x92, 64, 90], 0.0)
        seab.apply([0xD2, 127], 0.0)
        out = cfg.swell.release_owner("Seaboard B", 0)
        self.assertEqual(out, [[0x80, 64, 0], cc2(0, FIXED)])


class PresetChange(Constants):
    def test_into_a_breath_preset_with_a_note_held_sends_the_current_level(self):
        cfg, b = rig(MPE, breath=False)
        b.apply([0x92, 60, 90], 0.0)
        b.apply([0xD2, 50], 0.0)
        self.assertIs(cfg.swell.set_breath(True), True)
        self.assertEqual(cfg.swell.breath_on_select(0), [[0xD0, 0], cc2(0, pressure_value(50))])

    def test_into_a_breath_preset_with_nothing_held_zeroes_engine_pressure_only(self):
        cfg, _ = rig(MPE, breath=False)
        cfg.swell.set_breath(True)
        self.assertEqual(cfg.swell.breath_on_select(0), [[0xD0, 0]])

    def test_entry_zeroes_the_engines_channel_pressure_so_the_default_modulator_does_not_stick(self):
        cfg, b = rig(MPE, breath=False)
        sw = cfg.swell
        b.apply([0x92, 60, 90], 0.0)
        self.assertEqual(b.apply([0xD2, 100], 0.0), [[0xD0, 100]])  # raw on a normal preset
        sw.set_breath(True)
        self.assertEqual(sw.breath_on_select(0), [[0xD0, 0], cc2(0, pressure_value(100))])
        self.assertEqual(b.apply([0xD2, 0], 0.0), [cc2(0, FLOOR)])  # consumed from here on
        b.apply([0x82, 60, 0], 0.0)
        self.assertEqual(b.apply([0x93, 64, 90], 0.0), [[0x90, 64, 90]],
                         "no pressure message per note (CC 2 already at the floor)")

    def test_entry_sends_no_pressure_when_the_kill_switch_is_off(self):
        cfg, _ = rig(MPE, breath=False)
        with mock.patch.object(mr, "BREATH_ENABLED", False):
            self.assertFalse(cfg.swell.set_breath(True))
            self.assertEqual(cfg.swell.breath_on_select(0), [])

    def test_cc121_with_a_classic_note_held_puts_its_level_back(self):
        _, b = rig(CLASSIC)
        b.apply([0x90, 60, 90], 0.0)
        self.assertEqual(b.apply([0xB0, 121, 0], 0.0), [[0xB0, 121, 0], cc2(0, FIXED)])

    def test_cc121_with_an_mpe_note_held_puts_its_pressure_level_back(self):
        _, b = rig(MPE)
        b.apply([0x92, 60, 90], 0.0)
        b.apply([0xD2, 100], 0.0)
        self.assertEqual(b.apply([0xB0, 121, 0], 0.0), [[0xB0, 121, 0], cc2(0, pressure_value(100))])

    def test_cc121_with_nothing_held_sends_only_itself(self):
        _, b = rig(MPE)
        self.assertEqual(b.apply([0xB0, 121, 0], 0.0), [[0xB0, 121, 0]])

    def test_cc121_off_a_breath_preset_is_untouched(self):
        _, b = rig(CLASSIC, breath=False)
        b.apply([0x90, 60, 90], 0.0)
        self.assertEqual(b.apply([0xB0, 121, 0], 0.0), [[0xB0, 121, 0]])

    def test_a_pedal_left_down_by_an_unplugged_device_does_not_consume_pressure_for_good(self):
        cfg, b = rig(MPE)
        sw = cfg.swell
        b.apply([0xB2, 64, 127], 0.0)
        sw.clear()          # _close_inputs: _sampler_all_notes_off
        sw.forget_owners()  # then the owners
        other = mr.bind_source("Keys", MPE, sampler=cfg, target=mr.TARGET_SAMPLER_A)
        other.port_name = "Keys"
        sw.set_breath(False)
        other.apply([0x92, 60, 90], 0.0)
        self.assertEqual(other.apply([0xD2, 100], 0.0), [[0xD0, 100]])

    def test_set_breath_reports_whether_it_changed(self):
        cfg, _ = rig(MPE, breath=False)
        swell = cfg.swell
        self.assertEqual([swell.set_breath(True), swell.set_breath(True), swell.set_breath(False),
                          swell.set_breath(False)], [True, False, True, False])

    def test_out_of_a_breath_preset_sends_no_cc2_and_pressure_stays_consumed_until_the_last_release(self):
        cfg, b = rig(MPE)
        b.apply([0x92, 60, 90], 0.0)
        cfg.swell.set_breath(False)
        self.assertEqual(b.apply([0xD2, 127], 0.0), [])
        self.assertEqual(b.apply([0xA2, 60, 127], 0.0), [])
        self.assertEqual(b.apply([0x82, 60, 0], 0.0), [[0x80, 60, 0]], "no CC 2 on release either")
        self.assertEqual(b.apply([0xD2, 127], 0.0), [[0xD0, 127]], "after the last release, raw again")

    def test_a_note_held_under_the_pedal_keeps_pressure_consumed_until_pedal_up(self):
        cfg, b = rig(MPE)
        b.apply([0xB2, 64, 127], 0.0)
        b.apply([0x92, 60, 90], 0.0)
        b.apply([0x82, 60, 0], 0.0)
        cfg.swell.set_breath(False)
        self.assertEqual(b.apply([0xD2, 127], 0.0), [], "the note still rings under the pedal")
        b.apply([0xB2, 64, 0], 0.0)
        self.assertEqual(b.apply([0xD2, 127], 0.0), [[0xD0, 127]])

    def test_a_slot_that_was_never_breath_passes_pressure_raw(self):
        _, b = rig(MPE, breath=False)
        b.apply([0x92, 60, 90], 0.0)
        self.assertEqual(b.apply([0xD2, 127], 0.0), [[0xD0, 127]])
        self.assertEqual(b.apply([0xB2, 2, 50], 0.0), [[0xB0, 2, 50]], "a device's own CC 2 passes as today")

    def test_a_clear_ends_the_consuming(self):
        cfg, b = rig(MPE)
        b.apply([0x92, 60, 90], 0.0)
        cfg.swell.set_breath(False)
        cfg.swell.clear()
        self.assertEqual(b.apply([0xD2, 127], 0.0), [[0xD0, 127]])


class Slots(Constants):
    def test_cc2_goes_to_the_breath_slot_only(self):
        cfg = mr.SamplerConfig(enabled=True, sources=("pads",), channel=0, channel_b=1)
        on_a = mr.bind_source(PADS, MPE, sampler=cfg, target=mr.TARGET_SAMPLER_A)
        on_b = mr.bind_source(PADS, MPE, sampler=cfg, target=mr.TARGET_SAMPLER_B)
        cfg.swell_for(mr.TARGET_SAMPLER_B).set_breath(True)
        self.assertEqual(on_b.apply([0x93, 60, 90], 0.0), [cc2(1, FLOOR), [0x91, 60, 90]])
        self.assertEqual(on_b.apply([0xD3, 127], 0.0), [cc2(1, 127)])
        self.assertEqual(on_a.apply([0x93, 60, 90], 0.0), [[0x90, 60, 90]])
        self.assertEqual(on_a.apply([0xD3, 127], 0.0), [[0xD0, 127]])


class EngineControllersTheRouterDidNotSend(Constants):
    """What the engine holds for CC 2 changes behind the repeat filter's back
    when a device's own controllers pass through."""

    def test_reset_all_controllers_from_the_device_re_primes_the_next_note(self):
        _cfg, b = rig(CLASSIC)
        self.assertEqual(b.apply([0x90, 60, 90], 0.0), [[0xB0, 2, mr.BREATH_FIXED], [0x90, 60, 90]])
        b.apply([0x80, 60, 0], 0.0)
        self.assertEqual(b.apply([0xB0, 121, 0], 0.0), [[0xB0, 121, 0]])
        self.assertEqual(b.apply([0x90, 62, 90], 0.0), [[0xB0, 2, mr.BREATH_FIXED], [0x90, 62, 90]])

    def test_own_cc2_on_a_non_breath_preset_re_primes_on_return(self):
        cfg, b = rig(CLASSIC)
        sw = cfg.swell_for(mr.TARGET_SAMPLER_A)
        b.apply([0x90, 60, 90], 0.0)
        b.apply([0x80, 60, 0], 0.0)
        sw.set_breath(False)
        self.assertEqual(b.apply([0xB0, 2, 0], 0.0), [[0xB0, 2, 0]])
        sw.set_breath(True)
        self.assertEqual(b.apply([0x90, 62, 90], 0.0), [[0xB0, 2, mr.BREATH_FIXED], [0x90, 62, 90]])

    def test_a_drained_key_pressed_again_ends_the_drain_at_its_note_off(self):
        cfg, b = rig(MPE)
        sw = cfg.swell_for(mr.TARGET_SAMPLER_A)
        b.apply([0x92, 60, 90], 0.0)
        sw.set_breath(False)
        b.apply([0x82, 60, 0], 0.0)
        b.apply([0x92, 60, 90], 0.0)
        self.assertEqual(b.apply([0xD2, 100], 0.0), [[0xD0, 100]])

    def test_a_vel0_note_off_also_ends_the_drain_for_that_key(self):
        cfg, b = rig(MPE)
        sw = cfg.swell_for(mr.TARGET_SAMPLER_A)
        b.apply([0x92, 60, 90], 0.0)
        sw.set_breath(False)
        b.apply([0x92, 60, 0], 0.0)
        b.apply([0x92, 60, 90], 0.0)
        self.assertEqual(b.apply([0xD2, 100], 0.0), [[0xD0, 100]])


class KillSwitch(Constants):
    def test_with_the_switch_off_the_stream_is_todays(self):
        with mock.patch.object(mr, "BREATH_ENABLED", False):
            cfg, b = rig(MPE)
            self.assertIs(cfg.swell.set_breath(True), False)
            self.assertEqual(b.apply([0x92, 60, 90], 0.0), [[0x90, 60, 90]])
            self.assertEqual(b.apply([0xD2, 127], 0.0), [[0xD0, 127]])
            self.assertEqual(b.apply([0xB2, 2, 50], 0.0), [[0xB0, 2, 50]])

    def test_the_switch_is_read_from_the_environment(self):
        import os
        import subprocess

        code = "import midi_router; print(midi_router.BREATH_ENABLED)"
        for value, expected in (("0", "False"), ("1", "True"), (None, "True")):
            env = {k: v for k, v in os.environ.items() if k != "MPE_SAMPLER_BREATH"}
            env["PYTHONPATH"] = str(REPO / "scripts") + os.pathsep + str(REPO)
            if value is not None:
                env["MPE_SAMPLER_BREATH"] = value
            got = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, check=True)
            self.assertEqual(got.stdout.strip(), expected, value)

    def test_a_binding_for_a_surge_leg_is_untouched(self):
        cfg, _ = rig(MPE)
        surge = mr.bind_source("Seaboard", MPE, sampler=None, target=mr.TARGET_SURGE)
        self.assertIsNone(surge.device_kind)

    def test_a_sampler_leg_knows_its_devices_kind(self):
        _, b = rig(CLASSIC)
        self.assertEqual(b.device_kind, KIND_CLASSIC)
        _, b = rig(MPE)
        self.assertEqual(b.device_kind, MPE.kind)


class GateRig(SlotFxCase):
    """A router with both slots up, and the helpers to write a slot's voice file."""

    def setUp(self):
        for name, value in (("BREATH_FLOOR", FLOOR), ("BREATH_FIXED", FIXED)):
            patcher = mock.patch.object(mr, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        super().setUp()
        self.swell = self.daemon._sampler_cfg.swell_for(A)

    def key(self, bank, program, slot=A):
        font = self.font_a if slot == A else self.font_b
        return f"{es.font_key(font)}@{bank}:{program}"

    def voice(self, bank, program, *, breath=True, cc7=100, slot=A, **extra):
        atomic_write_json(self.files[slot]["voice"],
                          {"cc7": cc7, "tail_tc": 0, "preset": self.key(bank, program, slot), "breath": breath, **extra})
        self.tock()

    def cc2s(self, slot_channel=0):
        return [m for m in self.out.sent if m[0] == 0xB0 | slot_channel and m[1] == 2]

    def hold(self):
        self.swell.track([0x90, 60, 90], 0, "kb", kind=KIND_CLASSIC)


class TheGate(GateRig):
    """The router decides breath only when the voice file describes the slot's
    current preset, whichever side arrives last."""

    def test_voice_file_first_breath_engages_at_the_choice_read_after_the_program_change(self):
        self.hold()
        self.voice(0, 24)
        self.assertFalse(self.swell.breath, "the preset is still 0:0 on the router")
        self.pick(A, 0, 24)
        self.out.sent.clear()
        self.tick()
        self.assertTrue(self.swell.breath)
        self.assertEqual(self.on(0), [*self.preset(0, 24, 0), [0xB0, 7, 100], [0xD0, 0], cc2(0, FIXED)])

    def test_choice_file_first_breath_engages_at_the_voice_read(self):
        self.hold()
        self.pick(A, 0, 24)
        self.tick()
        self.assertFalse(self.swell.breath)
        self.out.sent.clear()
        self.voice(0, 24)
        self.assertTrue(self.swell.breath)
        self.assertEqual(self.cc2s(), [cc2(0, FIXED)])

    def test_a_stale_voice_file_for_another_preset_never_changes_the_mode(self):
        self.hold()
        self.voice(0, 0)  # matches: breath on for the current preset
        self.assertTrue(self.swell.breath)
        self.pick(A, 0, 24)
        self.tick()
        self.assertTrue(self.swell.breath, "the old file describes 0:0; the slot is on 0:24: keep the mode")
        self.voice(0, 24, breath=False)
        self.assertFalse(self.swell.breath)

    def test_a_file_for_another_preset_does_not_engage_breath(self):
        self.hold()
        self.voice(0, 24)  # the slot is on 0:0
        self.assertFalse(self.swell.breath)
        self.assertEqual(self.cc2s(), [])

    def test_the_same_preset_on_the_other_slot_does_not_match(self):
        self.hold()
        atomic_write_json(self.files[A]["voice"], {"cc7": 100, "preset": self.key(0, 0, B), "breath": True})
        self.tock()
        self.assertFalse(self.swell.breath)

    def test_the_program_change_goes_out_before_the_cc2(self):
        self.hold()
        self.voice(0, 24)
        self.pick(A, 0, 24)
        self.out.sent.clear()
        self.tick()
        sent = self.on(0)
        self.assertLess(sent.index([0xC0, 24]), sent.index(cc2(0, FIXED)))

    def test_a_match_with_the_preset_still_waiting_for_its_font_engages_nothing(self):
        """The router has the preset but has not sent its program change (the engine
        lacks the font): CC 2 must not go out ahead of it, nor the mode change."""
        self.write_marker((self.font_a, 0))
        self.daemon._sampler_outage("engine restarted")
        self.tick()
        self.pick(B, 8, 24)
        self.tick()
        swell_b = self.daemon._sampler_cfg.swell_for(B)
        swell_b.track([0x90, 60, 90], 1, "kb", kind=KIND_CLASSIC)
        self.out.sent.clear()
        self.voice(8, 24, slot=B)
        self.assertFalse(swell_b.breath, "the program change has not gone out")
        self.assertEqual([m for m in self.out.sent if m[1] == 2], [])
        self.write_marker((self.font_a, 0), (self.font_b, 4096))
        self.tick()
        self.assertTrue(swell_b.breath, "engages once the program change has gone out")
        self.assertIn([0xC1, 24], self.on(1))

    def test_nothing_held_means_nothing_is_sent_on_engage(self):
        self.voice(0, 0)
        self.assertTrue(self.swell.breath)
        self.assertEqual(self.cc2s(), [])

    def test_leaving_a_breath_preset_sends_no_cc2(self):
        self.hold()
        self.voice(0, 0)
        self.out.sent.clear()
        self.pick(A, 0, 24)
        self.tick()
        self.voice(0, 24, breath=False)
        self.assertFalse(self.swell.breath)
        self.assertEqual(self.cc2s(), [])

    def test_breath_on_a_does_not_touch_b(self):
        self.voice(0, 0)
        self.assertFalse(self.daemon._sampler_cfg.swell_for(B).breath)

    def test_an_engine_reconnect_forgets_the_cc2_sent_so_the_next_note_primes(self):
        cfg = self.daemon._sampler_cfg
        b = mr.bind_source(PADS, CLASSIC, sampler=cfg, target=A)
        self.voice(0, 0)
        b.apply([0x90, 60, 90], 0.0)
        b.apply([0x80, 60, 0], 0.0)
        self.assertEqual(b.apply([0x90, 60, 90], 0.0), [[0x90, 60, 90]], "already primed")
        b.apply([0x80, 60, 0], 0.0)
        self.daemon._sampler_outage("engine restarted")
        self.tick()
        self.tock()
        self.assertEqual(b.apply([0x90, 60, 90], 0.0), [cc2(0, FIXED), [0x90, 60, 90]])

    def test_unplugging_drops_the_devices_mode(self):
        cfg = self.daemon._sampler_cfg
        b = mr.bind_source(PADS, CLASSIC, sampler=cfg, target=A)
        self.voice(0, 0)
        b.apply([0x90, 60, 90], 0.0)
        b.apply([0xD0, 40], 0.0)
        self.daemon._close_inputs()
        self.assertEqual(b.apply([0x90, 60, 90], 0.0), [cc2(0, FIXED), [0x90, 60, 90]])


class Validation(GateRig):
    def write(self, data):
        atomic_write_json(self.files[A]["voice"], data)
        self.tock()

    def test_a_breath_that_is_not_a_bool_leaves_breath_off(self):
        for bad in ("yes", 1, "true", None, [True]):
            self.write({"cc7": 100, "preset": self.key(0, 0), "breath": bad})
            self.assertFalse(self.swell.breath, repr(bad))

    def test_a_preset_that_is_not_a_string_never_matches(self):
        for bad in (5, None, ["x"], True):
            self.write({"cc7": 100, "preset": bad, "breath": True})
            self.assertFalse(self.swell.breath, repr(bad))
            self.assertIsNone(self.daemon._slot_fx[A].voice_preset, "malformed reads as no preset")

    def test_a_file_without_the_fields_leaves_breath_off(self):
        self.write({"cc7": 100, "tail_tc": 0})
        self.assertFalse(self.swell.breath)

    def test_a_valid_file_engages_it(self):
        self.write({"cc7": 100, "preset": self.key(0, 0), "breath": True})
        self.assertTrue(self.swell.breath)

    def test_the_level_is_still_sent_whatever_the_breath_field_says(self):
        self.write({"cc7": 77, "preset": self.key(0, 0), "breath": "yes"})
        self.assertIn([0xB0, 7, 77], self.out.sent)

    def test_a_file_that_names_no_valid_preset_sends_no_level(self):
        """The level goes out only for the preset the router has put on the engine
        (the CC 7 gate): a malformed or absent `preset` never matches."""
        for data in ({"cc7": 77, "preset": 5, "breath": "yes"}, {"cc7": 78}, {"cc7": 79, "preset": None}):
            self.write(data)
            self.assertEqual([m for m in self.out.sent if m[1] == 7], [], data)


class VoiceFileStaysJson(unittest.TestCase):
    def test_the_example_in_the_docs_parses(self):
        json.loads('{"cc7": 100, "tail_tc": 0, "preset": "/abs/font.sf3@17:73", "breath": true}')


if __name__ == "__main__":
    unittest.main()
