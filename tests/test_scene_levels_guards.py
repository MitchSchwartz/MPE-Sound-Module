"""The Level pin's guards: a pin can never play louder than intended, never
crash the UI, and never move or get lost silently (`patch_browser.rack_levels`).

Each case here failed before its guard existed."""

from __future__ import annotations

import contextlib
import json
import math
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests.fake_pygame import install_fake_pygame

install_fake_pygame()

from patch_browser import engine_slots as es  # noqa: E402
from patch_browser import mixer_controls as mc  # noqa: E402
from patch_browser import rack_levels  # noqa: E402
from patch_browser import rack_scenes as rs  # noqa: E402
from patch_browser import sampler_calibration as sc  # noqa: E402
from patch_browser.patch_loader import PatchLoader  # noqa: E402
from patch_browser.rack_levels import LevelPin, LevelPins  # noqa: E402
from tests.test_rack_scenes_dot import _DotCase  # noqa: E402
from tests.test_sampler_controls import Case as SamplerCase  # noqa: E402
from tests.test_scene_levels import LEAD, _Stage  # noqa: E402
from tests.test_stage_gain import CAL, Timeline, gain, load, write_store  # noqa: E402

PEAKS = {"strike": -9.0, "sustain": -10.0}  # a +9 dB ceiling


# --- P0: a wild number from a file ---------------------------------------------------


class WildNumbers(unittest.TestCase):
    def test_a_huge_level_from_a_file_or_a_scene_is_held_to_the_range(self):
        self.assertEqual(rack_levels.finite_db(1e5), rack_levels.PIN_MAX_DB)
        self.assertEqual(rack_levels.finite_db(-1e5), rack_levels.PIN_MIN_DB)
        slot = rs._slot_from({"font": "/f.sf2", "bank": 0, "program": 0, "level_db": 1e5})
        self.assertEqual(slot.level_db, rack_levels.PIN_MAX_DB)
        surge = rs._surge_from({"path": "/p/Lead.fxp", "level_db": -1e300})
        self.assertEqual(surge.level_db, rack_levels.PIN_MIN_DB)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "levels.json"
            path.write_text(json.dumps({"version": 1, "pins": {
                "sampler": {"level_db": 1e5, "patch": "/f/Big.sf2@0:32", "limit_db": 1e9}}}))
            pin = LevelPins(path).get("sampler")
        self.assertEqual((pin.db, pin.limit_db), (rack_levels.PIN_MAX_DB, rack_levels.LEVEL_MAX_DB))

    def test_cc7_takes_any_level_without_raising(self):
        self.assertEqual(sc.cc7_for_level_db(1e5), 127)
        self.assertEqual(sc.cc7_for_level_db(math.inf), 127)
        self.assertEqual(sc.cc7_for_level_db(-1e5), 0)
        self.assertEqual(sc.sampler_level_cc(gain_db=1e5, trim_db=0.0, ceiling_db=None, headroom_db=0.0,
                                             vol_db=0.0, engine_gain=0.2), 127)


class HugeSamplerPin(SamplerCase):
    def cc7(self):
        return json.loads((self.root / "sampler-voice.json").read_text())["cc7"]

    def test_a_huge_scene_pin_neither_raises_nor_boosts(self):
        b = self.on_sampler()
        b.device_volume = mock.Mock(active=False)
        b._apply_volume(1.0, persist=False)
        p = b.provider
        norm = self.cc7()
        p.set_level_pin(p.level_patch_id(), 1e5)  # what a scene or the levels file could carry
        self.assertLessEqual(self.cc7(), norm, "unmeasured: never above Norm's own level")
        label = b._fader_value_label(self.channel(b, "level"), b._mixer_value(self.channel(b, "level")))
        self.assertEqual(label, "+0.0")


# --- P1a: the Sampler's pin with no ceiling, and the engine's gain -------------------


class SamplerNoBoost(SamplerCase):
    def setUp(self):
        super().setUp()
        self.gain = 0.2
        patcher = mock.patch.object(sc, "engine_gain", side_effect=lambda *a, **k: self.gain)
        patcher.start()
        self.addCleanup(patcher.stop)

    def cc7(self):
        return json.loads((self.root / "sampler-voice.json").read_text())["cc7"]

    def on(self):
        b = self.on_sampler()
        b.device_volume = mock.Mock(active=False)
        b._apply_volume(1.0, persist=False)
        return b

    def test_with_normalization_off_a_pin_gives_no_boost_norm_would_not(self):
        b = self.on()
        p = b.provider
        with mock.patch.object(p, "_calibration_of", return_value=(4.0, 4.5, 0.2)):
            p.pin_level(4.0)
            self.assertGreater(self.cc7(), 100, "calibrated: the pin's boost under the ceiling")
        with mock.patch.object(p, "_calibration_of", return_value=(0.0, None, 0.2)):  # normalization off
            p._publish_voice()
            pinned = self.cc7()
            p.pin_level(None)
            self.assertEqual(pinned, self.cc7(), "pinned plays as Norm does: as authored")

    def test_a_raised_engine_gain_lowers_a_pins_cc7_as_it_lowers_norms(self):
        b = self.on()
        p = b.provider

        def calibration(_patch):
            shift = sc.gain_shift_db(self.gain)
            return 0.0 - shift, 9.0 - shift, self.gain  # measured at unity, +9 ceiling

        with mock.patch.object(p, "_calibration_of", side_effect=calibration):
            p.pin_level(-6.0)
            self.assertEqual(self.cc7(), sc.cc7_for_level_db(-6.0))
            self.gain = 0.4  # the engine restarted 6 dB louder
            p._publish_voice()
            self.assertEqual(self.cc7(), sc.cc7_for_level_db(-6.0 - sc.gain_shift_db(0.4)),
                             "the same loudness: CC 7 comes down by the engine's rise")


# --- P1b: an uncalibrated Surge patch's cap does not follow Norm ---------------------


class SurgeUncalibrated(_Stage):
    def test_lowering_norm_does_not_move_a_pin_on_an_uncalibrated_patch(self):
        load(self.loader, "Raw")
        self.store.set_user_trim_db("Raw", 9.0)  # Norm +3 (measured -6, no peak: no ceiling)
        self.loader.refresh_patch_volume("Raw")
        self.pin(3.0, "/p/Raw.fxp")
        self.assertEqual(self.sent(), gain(3.0))
        self.store.set_user_trim_db("Raw", 0.0)
        self.loader.refresh_patch_volume("Raw")
        self.assertEqual(self.sent(), gain(3.0), "Norm lowered afterwards: the pin stays")
        self.assertEqual(self.loader.level_limit_db(), 3.0, "the handle's stop stays where the pin is")

    def test_a_pin_above_what_was_heard_is_held_at_it(self):
        load(self.loader, "Raw")
        self.store.set_user_trim_db("Raw", 9.0)
        self.loader.refresh_patch_volume("Raw")
        self.pin(8.0, "/p/Raw.fxp")
        self.assertEqual(self.sent(), gain(3.0), "no higher than Norm was playing")

    def test_the_fixed_limit_survives_a_restart(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "levels.json"
            self.loader.level_pins = LevelPins(path)
            load(self.loader, "Raw")
            self.store.set_user_trim_db("Raw", 9.0)
            self.loader.refresh_patch_volume("Raw")
            self.loader.level_pins.pin("surge", 3.0, "/p/Raw.fxp")
            self.loader.refresh_stage()
            self.loader.keep_stage_alive(now=1000.0)  # writes the limit fixed on the way
            self.assertEqual(LevelPins(path).get("surge"), LevelPin(3.0, "/p/Raw.fxp", 3.0))


# --- P1c: a raise needs a fresh confirmation ----------------------------------------


class FreshConfirmation(_Stage):
    def quiet_then_surge_elsewhere(self):
        load(self.loader, "Lead")
        self.pin(-10.0)  # at or under the quiet cap: the keepalive asks Surge nothing
        self.line.surge_confirms = False  # Surge restarted onto another patch
        self.loader.keep_stage_alive(now=1000.0)

    def test_a_level_raise_after_quiet_ticks_waits_for_surge(self):
        self.quiet_then_surge_elsewhere()
        self.pin(8.0)
        self.assertEqual(self.sent(), gain(0.0), "no boost on a patch Surge has not confirmed since")

    def test_a_norm_raise_after_quiet_ticks_waits_for_surge_too(self):
        self.loader.level_pins = None
        load(self.loader, "Lead")
        self.store.set_user_trim_db("Lead", -14.0)
        self.loader.refresh_patch_volume("Lead")
        self.line.surge_confirms = False
        self.loader.keep_stage_alive(now=1000.0)
        self.store.set_user_trim_db("Lead", 4.0)
        self.loader.refresh_patch_volume("Lead")
        self.assertEqual(self.sent(), gain(0.0))

    def test_the_raise_lands_at_the_next_frame_once_surge_confirms(self):
        self.quiet_then_surge_elsewhere()
        self.line.surge_confirms = True  # Surge is on the patch after all
        self.pin(8.0)
        self.assertEqual(self.sent(), gain(0.0))
        self.line.events.clear()
        self.loader.keep_stage_alive(now=1000.05)  # the next frame, not a second later
        self.assertEqual(self.line.events, [("/q/patch", None), gain(8.0)])

    def test_a_drag_asks_once_not_every_frame(self):
        self.quiet_then_surge_elsewhere()
        self.pin(6.0)
        self.loader.keep_stage_alive(now=1000.05)  # asked: Surge still elsewhere
        self.line.events.clear()
        for db in (6.5, 7.0, 7.5):
            self.pin(db)
            self.loader.keep_stage_alive(now=1000.1)
        self.assertNotIn(("/q/patch", None), self.line.events, "the next question is the next tick's")


# --- P2 ------------------------------------------------------------------------------


class SamplerWindow(SamplerCase):
    def item(self, b, program):
        return b.provider.catalog.item_for(Path(self.big), 0, program)

    def test_a_level_move_during_a_scenes_follow_window_keeps_the_scenes_pin(self):
        b = self.on_sampler()
        p = b.provider
        incoming = rack_levels.sampler_patch_id(self.big, 0, 2)
        p.set_level_pin(incoming, -4.0)  # the scene pins the preset it is bringing in
        self.assertIsNone(p.level_base_db(), "Level is still until the slot follows it")
        self.assertFalse(mc.LevelControl().enabled(b))
        p.pin_level(-8.0)  # a drag, or a double-tap (None), on the old preset
        p.pin_level(None)
        self.assertEqual(b.level_pins.get("sampler").db, -4.0)
        es.set_choice(self.big, preset=es.Preset(0, 2, "Prog 2"))
        p.follow(es.effective_soundfont(slot=es.SLOT_A))
        self.assertEqual(p.level_pin(), -4.0, "the scene's pin applies once the slot follows")
        self.assertIsNotNone(p.level_base_db())

    def test_a_slot_emptied_outside_a_tap_has_no_level(self):
        b = self.on_sampler()
        p = b.provider
        p.follow(None)  # a scene emptied it: the choice file has no preset
        self.assertIsNone(p.level_base_db())
        self.assertFalse(mc.LevelControl().enabled(b))
        p.pin_level(-3.0)
        self.assertIsNone(b.level_pins.get("sampler"), "no pin for the preset that went")

    def test_level_is_worked_out_once_per_change_not_per_frame(self):
        b = self.on_sampler()
        p = b.provider
        with mock.patch.object(p, "_calibration_of", wraps=p._calibration_of) as cal:
            for _frame in range(10):
                p.level_base_db(), p.level_pin(), p.level_headroom_db()
            self.assertLessEqual(cal.call_count, 1)
        before = p.level_base_db()
        b._set_mixer_value(self.channel(b, "norm"), -6.0, persist=True)
        self.assertAlmostEqual(p.level_base_db(), before - 6.0, msg="a Norm move is seen at once")


class SurgePathForms(SamplerCase):
    def test_a_pin_matches_its_patch_however_the_path_is_written(self):
        b = self.sampler_browser()
        b.surge_session.mark_loaded({"name": "Kick", "category": "X", "path": "/p/Kick.fxp", "stable_key": None})
        b.loader.norm_total_db = 4.0
        b.loader.level_limit_db.return_value = 9.0
        b.level_pins.put("surge", LevelPin(-1.0, "/p/./Kick.fxp"))
        self.assertEqual(b.providers["surge"].level_pin(), -1.0)
        self.assertEqual(b._scene_level("surge", rack_levels.surge_patch_id("/p/Kick.fxp")), -1.0)


# --- The UI and a scene reach the real stage ----------------------------------------


class _RealStage:
    """The browser built around a real PatchLoader whose stage goes to a fake
    sender: Lead is calibrated at +4 dB with a +9 dB ceiling."""

    def _make_loader(self):
        mocked = super()._make_loader()
        self.store = write_store(str(self.root), {
            "Lead": {"gain_db": 4.0, "cal_path": CAL, "true_peak_unity_dbtp": PEAKS},
            "Kick": {"gain_db": -2.0, "cal_path": CAL, "true_peak_unity_dbtp": PEAKS},
        })
        self.line = Timeline()
        loader = PatchLoader(normalization_store=self.store, hold_store=mocked.hold, pressure_store=mocked.pressure,
                             stage_sender=self.line, fx_policy=mock.Mock(), fx_store=mock.Mock())
        loader.osc_client = self.line
        loader.osc_enabled = True
        loader._query_osc_float = mock.Mock(return_value=0.9)
        loader.query_loaded_patch_path = self.line.query_loaded_patch_path
        return loader

    @contextlib.contextmanager
    def surge_io(self, loader):
        """Surge's side of a load, as test_stage_gain.load fakes it."""
        with (
            mock.patch("patch_browser.patch_loader.ensure_reuse_single_patch", side_effect=lambda p: Path(p)),
            mock.patch("patch_browser.patch_loader.time.sleep"),
            mock.patch.object(loader, "_apply_playback_policy"),
            mock.patch.object(loader, "_hold_baseline_stale", return_value=(False, None)),
            mock.patch.object(loader, "_derive_stable_key", return_value=None),
            mock.patch.object(loader, "_send_hold_osc", return_value=True),
            mock.patch.object(loader, "_resend_patch_mod"),
            mock.patch("patch_browser.patch_loader.BROWSE_CONFIRM_TIMEOUT_S", 0.0),
        ):
            yield

    def unity(self, b):
        """Master Vol at unity in trim mode: the stage is the norm part alone."""
        b.device_volume = mock.Mock(active=False)
        b._apply_volume(1.0, persist=False)

    def sent(self):
        return self.line.stage()[-1]


class UiReachesTheStage(_RealStage, SamplerCase):
    def test_a_level_move_on_the_patch_screen_sets_the_stage(self):
        b = self.sampler_browser()
        self.unity(b)
        lead = self.root / "Lead.fxp"
        lead.write_text("fxp")
        with self.surge_io(b.loader):
            self.assertTrue(b._load_surge_patch({"name": "Lead", "category": "X", "path": str(lead),
                                                 "stable_key": None}))
        b._layout()
        self.assertEqual(self.sent(), gain(4.0))
        b._set_mixer_value(self.channel(b, "level"), -6.0, persist=True)
        self.assertEqual(self.sent(), gain(-2.0), "Norm's +4 and the Level move's -6")
        self.store.set_user_trim_db("Lead", 3.0)
        b.loader.refresh_patch_volume("Lead")
        self.assertEqual(self.sent(), gain(-2.0), "and a later Norm move leaves it")


class SceneReachesTheStage(_RealStage, _DotCase):
    def browser(self, slots=3):
        b = self.rack(slots)
        b.loaded_patch_info = None
        b.surge_scanner.get_patch_by_path.return_value = None
        b.surge_scanner.get_patch_by_stable_key.return_value = None
        es._write_marker([(str(self.big), 0)] + ([(str(self.other), 4096)] if slots == 3 else []), self.marker)
        return b

    def test_a_scenes_surge_level_lands_in_the_stage(self):
        b = self.browser()
        self.unity(b)
        scene = self.scene(surge=rs.SurgePatch(str(self.kick), None, "Kick", "X", -7.0))
        b.scene_store.put(scene)
        with self.surge_io(b.loader):
            self.assertTrue(b._apply_scene(scene))
        self.settle(b)
        self.assertEqual(self.sent(), gain(-7.0), "the scene's pin, not Kick's Norm of -2")
        self.assertFalse(b.scene_modified)




class PinSurvivesAMissingCeiling(_Stage):
    """A ceiling gone for a while (normalization off, a stale entry) holds the
    pin down only while it is gone: the pin itself is not rewritten."""

    def test_normalization_off_then_on_brings_the_pin_back(self):
        load(self.loader, "Lead")  # +4, ceiling +9
        self.pin(8.0)
        self.assertEqual(self.sent(), gain(8.0))
        self.store.set_globally_enabled(False)
        self.loader.refresh_patch_volume("Lead")
        self.store.set_globally_enabled(True)
        self.loader.refresh_patch_volume("Lead")
        self.assertEqual(self.sent(), gain(8.0))


class SamplerPinSurvivesAPendingFingerprint(SamplerNoBoost):
    def test_the_pin_plays_as_set_once_calibration_is_known(self):
        b = self.on()
        p = b.provider
        cal = [(4.0, 9.0, 0.2)]
        with mock.patch.object(p, "_calibration_of", side_effect=lambda _p: cal[0]):
            p.pin_level(8.0)
            good = self.cc7()
            cal[0] = (0.0, None, 0.2)  # the font's fingerprint not known yet
            p._publish_voice()
            cal[0] = (4.0, 9.0, 0.2)
            p._publish_voice()
            self.assertEqual(self.cc7(), good)


class FileLimitHeldToNormsTop(unittest.TestCase):
    def test_a_hand_edited_limit_is_no_higher_than_norms_own_top(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "levels.json"
            path.write_text(json.dumps({"version": 1, "pins": {"surge": {
                "level_db": 60, "patch": "/p/Raw.fxp", "limit_db": 60}}}))
            pin = rack_levels.LevelPins(path).get("surge")
        self.assertEqual(pin.limit_db, rack_levels.LEVEL_MAX_DB)


if __name__ == "__main__":
    unittest.main()
