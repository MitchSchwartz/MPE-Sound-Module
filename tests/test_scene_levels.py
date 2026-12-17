"""Each slot's Level fader: Norm is the base, moving Level pins the slot's own
output level, a patch swap clears the pin, and the pin is part of a scene
(`patch_browser.rack_levels`)."""

from __future__ import annotations

import json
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
from patch_browser.patch_loader import STAGE_KEEPALIVE_S  # noqa: E402
from patch_browser.rack_levels import LevelPin, LevelPins  # noqa: E402
from tests.test_rack_scenes_dot import _DotCase  # noqa: E402
from tests.test_sampler_controls import Case as SamplerCase  # noqa: E402
from tests.test_stage_gain import CAL, gain, load, make_loader, write_store  # noqa: E402

LEAD = "/p/Lead.fxp"


class _Stage(unittest.TestCase):
    """Surge's stage with a real loader and normalization store: Lead is
    calibrated at +4 dB with a +9 dB peak ceiling, Pad at -2 dB."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        peaks = {"strike": -9.0, "sustain": -10.0}
        self.store = write_store(self._tmp.name, {
            "Lead": {"gain_db": 4.0, "cal_path": CAL, "true_peak_unity_dbtp": peaks},
            "Pad": {"gain_db": -2.0, "cal_path": CAL, "true_peak_unity_dbtp": peaks},
            "Raw": {"gain_db": -6.0, "cal_path": CAL},  # measured, but no peak: no ceiling
        })
        self.loader, self.line = make_loader(self.store)
        self.pins = LevelPins()
        self.loader.level_pins = self.pins

    def pin(self, db, path=LEAD):
        self.pins.put("surge", LevelPin(db, path))
        self.loader.refresh_stage()

    def sent(self):
        return self.line.stage()[-1]


class SurgeStage(_Stage):
    def test_unpinned_the_stage_follows_norm(self):
        load(self.loader, "Lead")
        self.assertEqual(self.sent(), gain(4.0))
        self.store.set_user_trim_db("Lead", 3.0)
        self.loader.refresh_patch_volume("Lead")
        self.assertEqual(self.sent(), gain(7.0), "Norm moves the sound while Level follows it")
        self.assertIsNone(self.loader.level_pin_db(), "untouched, Level follows Norm")

    def test_a_pin_moves_the_sound_and_then_norm_and_recalibration_do_not(self):
        load(self.loader, "Lead")
        self.pin(1.5)
        self.assertEqual(self.sent(), gain(1.5))
        self.store.set_user_trim_db("Lead", 3.0)
        self.loader.refresh_patch_volume("Lead")
        self.assertEqual(self.sent(), gain(1.5), "a Norm move after the pin leaves the stage alone")
        self.store._data["Lead"]["gain_db"] = -1.0  # re-measured
        self.loader.refresh_patch_volume("Lead")
        self.assertEqual(self.sent(), gain(1.5), "so does a recalibration")
        self.assertEqual(self.loader.norm_total_db, 2.0, "while Norm's own level did move")

    def test_another_patch_clears_the_pin_and_plays_at_its_own_norm(self):
        load(self.loader, "Lead")
        self.pin(1.5)
        load(self.loader, "Pad")
        self.assertIsNone(self.pins.get("surge"))
        self.assertEqual(self.sent(), gain(-2.0))
        load(self.loader, "Lead")
        self.assertEqual(self.sent(), gain(4.0), "the pin does not come back with the old patch")

    def test_the_same_patch_reloaded_keeps_its_pin(self):
        load(self.loader, "Lead")
        self.pin(1.5)
        load(self.loader, "Lead")
        self.assertEqual(self.pins.get("surge"), LevelPin(1.5, LEAD))
        self.assertEqual(self.sent(), gain(1.5))

    def test_a_pinned_boost_never_reaches_a_patch_surge_has_not_confirmed(self):
        load(self.loader, "Lead")
        self.pin(8.0)
        self.assertEqual(self.sent(), gain(8.0))
        self.line.surge_confirms = False  # Surge restarted onto another patch
        self.loader.keep_stage_alive(now=1000.0)
        self.assertEqual(self.sent(), gain(0.0), "the boost comes off, as Norm's does")
        self.line.surge_confirms = True
        self.loader.keep_stage_alive(now=1000.0 + STAGE_KEEPALIVE_S)
        self.assertEqual(self.sent(), gain(8.0))

    def test_a_pin_set_while_a_load_is_unconfirmed_waits_at_the_quiet_cap(self):
        self.line.surge_confirms = False
        load(self.loader, "Lead")
        self.pin(8.0)
        self.assertLessEqual(float(self.sent()[1]), 1.0, "no boost to an unconfirmed patch")

    def test_a_pin_never_passes_the_ceiling_nor_adds_a_boost_norm_would_not(self):
        load(self.loader, "Lead")
        self.pin(20.0)
        self.assertEqual(self.sent(), gain(9.0), "held at the peak ceiling")
        self.assertEqual(self.loader.level_limit_db(), 9.0)
        load(self.loader, "Raw")
        self.pin(12.0, "/p/Raw.fxp")
        self.assertEqual(self.sent(), gain(0.0), "no ceiling measured: at most as authored")
        self.pin(-10.0, "/p/Raw.fxp")
        self.assertEqual(self.sent(), gain(-10.0))


class Store(unittest.TestCase):
    def test_the_pins_survive_a_restart_and_unreadable_files_are_no_pins(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "levels.json"
            pins = LevelPins(path)
            pins.put("surge", LevelPin(-3.25, LEAD))
            pins.put("sampler", LevelPin(2.0, "/f/Big.sf2@0:32"))
            again = LevelPins(path)
            self.assertEqual(again.get("surge"), LevelPin(-3.25, LEAD))
            self.assertEqual(again.get("sampler"), LevelPin(2.0, "/f/Big.sf2@0:32"))
            pins.put("surge", None)
            self.assertIsNone(LevelPins(path).get("surge"))
            path.write_text("{not json")
            self.assertIsNone(LevelPins(path).get("sampler"))

    def test_the_pins_are_not_in_the_normalization_store(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = write_store(tmp, {"Lead": {"gain_db": 4.0, "cal_path": CAL}})
            loader, _line = make_loader(store)
            loader.level_pins = LevelPins()
            load(loader, "Lead")
            loader.level_pins.put("surge", LevelPin(1.0, LEAD))
            loader.refresh_stage()
            self.assertNotIn("level", json.dumps(store._data))


class SceneRecord(unittest.TestCase):
    STATE = dict(sampler_on=True, routes={}, multi={})

    def test_a_scene_keeps_each_slots_pin_and_an_old_scene_follows_norm(self):
        scene = rs.RackScene("s1", "One", rs.SceneState(
            surge=rs.SurgePatch("/p/Lead.fxp", None, "Lead", "X", -4.5),
            a=rs.SlotPreset("/f/Big.sf2", 0, 32, "Deep Bass", 2.0), b=rs.SlotPreset("/f/Other.sf2", 0, 0, "Grand"),
            **self.STATE))
        raw = rs.scene_to_dict(scene)
        self.assertEqual(raw["surge"]["level_db"], -4.5)
        self.assertEqual((raw["sampler"]["a"]["level_db"], raw["sampler"]["b"]["level_db"]), (2.0, None))
        self.assertEqual(rs.scene_from_dict(raw), scene)
        for key in ("level_db",):
            raw["surge"].pop(key)
            raw["sampler"]["a"].pop(key)
        old = rs.scene_from_dict(raw)
        self.assertEqual((old.state.surge.level_db, old.state.a.level_db, old.state.b.level_db), (None, None, None))

    def test_the_compare_takes_pins_within_five_hundredths_of_a_db(self):
        def state(surge_db=None, a_db=None):
            return rs.SceneState(surge=rs.SurgePatch("/p/Lead.fxp", None, "Lead", "X", surge_db),
                                 a=rs.SlotPreset("/f/Big.sf2", 0, 32, "Deep Bass", a_db), **self.STATE)

        scene = rs.RackScene("s1", "One", state(-4.5, 2.0))
        self.assertTrue(rs.matches(scene, state(-4.53, 2.04)))
        self.assertFalse(rs.matches(scene, state(-4.6, 2.0)))
        self.assertFalse(rs.matches(scene, state(-4.5, None)), "pinned is not unpinned")
        unpinned = rs.RackScene("s2", "Two", state())
        self.assertTrue(rs.matches(unpinned, state()))
        self.assertFalse(rs.matches(unpinned, state(None, 0.0)), "a pin at Norm is still a pin")


class SamplerLevel(SamplerCase):
    """The Sampler's Level, on its Patch screen: the slot's CC 7."""

    def cc7(self):
        return json.loads((self.root / "sampler-voice.json").read_text())["cc7"]

    def on(self):
        b = self.on_sampler()
        b.device_volume = mock.Mock(active=False)
        b._apply_volume(1.0, persist=False)
        return b

    def level(self, b):
        return self.channel(b, "level")

    def test_untouched_level_reads_zero_and_norm_moves_the_sound(self):
        b = self.on()
        self.assertEqual(b._fader_value_label(self.level(b), b._mixer_value(self.level(b))), "+0.0")
        before = self.cc7()
        b._set_mixer_value(self.channel(b, "norm"), -6.0, persist=True)
        self.assertLess(self.cc7(), before)
        self.assertEqual(b._fader_value_label(self.level(b), b._mixer_value(self.level(b))), "+0.0")
        self.assertIsNone(b.provider.level_pin())

    def test_a_moved_level_pins_and_then_norm_does_not_move_the_sound(self):
        b = self.on()
        b._set_mixer_value(self.level(b), -6.0, persist=True)
        pinned = self.cc7()
        self.assertLess(pinned, sc_unity(b))
        self.assertTrue(mc.LevelControl().pinned(b))
        b._set_mixer_value(self.channel(b, "norm"), -12.0, persist=True)
        self.assertEqual(self.cc7(), pinned, "CC 7 unchanged after a Norm move")
        self.assertEqual(b._fader_value_label(self.level(b), b._mixer_value(self.level(b))), "+6.0",
                         "shown against the new Norm")

    def test_another_preset_clears_the_pin_and_plays_at_its_norm(self):
        b = self.on()
        unity = self.cc7()
        b._set_mixer_value(self.level(b), -6.0, persist=True)
        with mock.patch.object(es, "restart_sampler", return_value=True):
            b._select_nav_index(self.row(b, "Prog 2"))
        self.assertIsNone(b.provider.level_pin())
        self.assertIsNone(b.level_pins.get("sampler"))
        self.assertEqual(self.cc7(), unity, "Prog 2 at its own Norm")
        self.assertEqual(b._fader_value_label(self.level(b), b._mixer_value(self.level(b))), "+0.0")

    def test_the_same_preset_again_keeps_the_pin(self):
        b = self.on()
        b._set_mixer_value(self.level(b), -6.0, persist=True)
        pinned = self.cc7()
        with mock.patch.object(es, "restart_sampler", return_value=True):
            b._select_nav_index(self.row(b, "Deep Bass"))
        self.assertIsNotNone(b.provider.level_pin())
        self.assertEqual(self.cc7(), pinned)

    def test_double_tap_unpins(self):
        b = self.on()
        b._set_mixer_value(self.level(b), -6.0, persist=True)
        with mock.patch.object(b, "_toast"):
            b._reset_mixer_channel(self.level(b))
        self.assertIsNone(b.provider.level_pin())
        self.assertFalse(mc.LevelControl().pinned(b))


def sc_unity(b):
    """The preset's CC 7 at Norm with Level untouched."""
    from patch_browser import sampler_calibration as sc

    return sc.sampler_level_cc(gain_db=0.0, trim_db=0.0, ceiling_db=None, headroom_db=0.0, vol_db=0.0,
                               engine_gain=1.0)


class SurgeLevelFader(SamplerCase):
    """Surge's Level on its Patch screen, the loader's numbers given."""

    def surge(self):
        b = self.sampler_browser()
        b.surge_session.mark_loaded({"name": "Kick", "category": "Argitoth", "path": "/p/Kick.fxp", "stable_key": None})
        b.loader.norm_total_db = 4.0
        b.loader.level_limit_db.return_value = 9.0
        b._layout()
        return b

    def label(self, b):
        ch = self.channel(b, "level")
        return b._fader_value_label(ch, b._mixer_value(ch))

    def test_untouched_it_reads_zero_whatever_norm_is(self):
        b = self.surge()
        self.assertEqual(self.label(b), "+0.0")
        b.loader.norm_total_db = 7.0
        self.assertEqual(self.label(b), "+0.0")

    def test_a_move_pins_the_total_and_a_later_norm_shows_against_it(self):
        b = self.surge()
        b._set_mixer_value(self.channel(b, "level"), 2.0, persist=True)
        self.assertEqual(b.level_pins.get("surge"), LevelPin(6.0, "/p/Kick.fxp"))
        b.loader.refresh_stage.assert_called()
        b.loader.norm_total_db = 7.0  # Norm raised afterwards
        self.assertEqual(self.label(b), "-1.0", "the pin stays at 6 dB; the number follows Norm")
        self.assertEqual(json.loads(rack_levels.levels_path().read_text())["pins"]["surge"]["level_db"], 6.0)

    def test_the_handle_stops_at_the_ceiling(self):
        b = self.surge()
        ctl = mc.LevelControl()
        self.assertEqual(ctl.from_ratio(b, 1.0), 5.0, "9 dB ceiling, 4 dB Norm")
        self.assertIsNotNone(ctl.limit_ratio(b), "greyed above the stop")


class PatchScreenRow(SamplerCase):
    def test_level_is_where_vol_was_and_the_chip_still_moves_the_master(self):
        b = self.on_sampler()
        self.assertEqual(self.ids(b)[0], "level")
        self.assertNotIn("volume", self.ids(b))
        b._open_vol_popover()
        before = b.level_pins.stamp()
        b._set_mixer_value(b.vol_channel, 0.4, persist=True)
        self.assertAlmostEqual(b.volume_level, 0.4)
        self.assertEqual(b.level_pins.stamp(), before, "the chip is the master, not a slot's Level")


class PinMark(SamplerCase):
    def circles(self, b, channel):
        import pygame

        drawn = []
        with mock.patch.object(pygame.draw, "circle", side_effect=lambda *a, **k: drawn.append(a)):
            b._draw_vertical_fader(channel)
        return drawn

    def test_a_pinned_level_shows_a_mark_and_an_unpinned_one_none(self):
        b = self.on_sampler()
        level = self.channel(b, "level")
        self.assertEqual(self.circles(b, level), [])
        b._set_mixer_value(level, -3.0, persist=True)
        self.assertEqual(len(self.circles(b, level)), 1)


class SceneLevels(_DotCase):
    """A4 and A5: Level is part of the scene."""

    def double_tap_level(self, b, engine):
        from patch_browser.mixer_controls import SlotView, mixer_control_by_id

        view = SlotView(b, engine)
        mixer_control_by_id(view, "level").reset(view)

    def test_a_double_tap_goes_back_to_the_scenes_pin_and_the_dot_clears(self):
        b, scene = self.loaded()
        b.providers["surge"].pin_level(-5.0)
        b._overwrite_scene(b.scene_store.get(scene.id))  # the scene pins Surge at -5
        b.providers["surge"].pin_level(-1.0)
        self.settle(b)
        self.assertTrue(b.scene_modified)
        self.double_tap_level(b, "surge")
        self.assertAlmostEqual(b.providers["surge"].level_pin(), -5.0, places=3)
        self.assertFalse(b.scene_modified, "nothing else differs: the dot goes")
        self.assertEqual(b.toast_message, "Level back to scene")

    def test_a_double_tap_unpins_when_the_scene_follows_norm(self):
        b, _scene = self.loaded()
        b.providers["surge"].pin_level(-3.0)
        self.double_tap_level(b, "surge")
        self.assertIsNone(b.providers["surge"].level_pin())
        self.assertEqual(b.toast_message, "Level back to scene")

    def test_with_no_scene_loaded_a_double_tap_follows_norm(self):
        b = self.browser()
        self.settle(b)
        b.providers["surge"].pin_level(-3.0)
        self.double_tap_level(b, "surge")
        self.assertIsNone(b.providers["surge"].level_pin())
        self.assertEqual(b.toast_message, "Level follows Norm")

    def test_a_slot_playing_another_patch_than_the_scenes_follows_norm(self):
        b, scene = self.loaded()
        b.providers["surge"].pin_level(-5.0)
        b._overwrite_scene(b.scene_store.get(scene.id))
        b._load_surge_patch(self.surge_row(self.kick))
        self.settle(b)
        b.providers["surge"].pin_level(-2.0)
        self.double_tap_level(b, "surge")
        self.assertIsNone(b.providers["surge"].level_pin())

    def drag_level(self, b, engine, *values):
        """A Level drag: the values the handle reports as it moves, then the
        release's save."""
        from patch_browser.mixer_controls import SlotView, mixer_control_by_id

        view = SlotView(b, engine)
        control = mixer_control_by_id(view, "level")
        for value in values:
            control.write(view, value, persist=False)
        control.persist(view)

    def test_a_level_drag_that_cannot_change_the_level_leaves_no_dot(self):
        """The scene follows Norm and the slot has no boost left: dragging up
        clamps at +0.0 every step, the level never moves, so nothing is pinned
        and the scene still matches."""
        b, _scene = self.loaded()
        surge = b.providers["surge"]
        self.assertIsNone(surge.level_pin())
        with mock.patch.object(type(surge), "level_headroom_db", return_value=0.0):
            self.drag_level(b, "surge", 1.5, 3.0, 6.0)
        self.settle(b)
        self.assertIsNone(surge.level_pin(), "a drag that moved nothing pins nothing")
        self.assertFalse(b.scene_modified)

    def test_a_level_drag_that_moves_the_level_still_shows_the_dot(self):
        b, _scene = self.loaded()
        self.drag_level(b, "surge", -1.0, -2.5)
        self.settle(b)
        self.assertAlmostEqual(b.providers["surge"].level_pin() - b.providers["surge"].level_base_db(), -2.5,
                               places=3)
        self.assertTrue(b.scene_modified)

    def test_moving_level_shows_the_dot_and_overwriting_clears_it_and_stores_it(self):
        b, scene = self.loaded()
        self.assertFalse(b.scene_modified)
        b.providers["surge"].pin_level(-5.0)
        self.settle(b)
        self.assertTrue(b.scene_modified, "a Level move marks the scene modified")
        saved = b._overwrite_scene(b.scene_store.get(scene.id))
        self.assertFalse(b.scene_modified)
        self.assertEqual(saved.state.surge.level_db, -5.0)
        self.assertEqual(rs.load_store().get(scene.id).state.surge.level_db, -5.0, "written")
        self.settle(b)
        self.assertFalse(b.scene_modified)

    def test_loading_another_scene_and_back_brings_the_levels_back(self):
        b, scene = self.loaded()
        b.providers["surge"].pin_level(-5.0)
        sampler = b.providers["sampler"]
        sampler.pin_level(-2.0)  # below Norm: an unmeasured preset is never boosted
        mine = b._overwrite_scene(b.scene_store.get(scene.id))
        other = rs.RackScene("s2", "Two", self.scene(surge=rs.SurgePatch(str(self.kick), None, "Kick", "X"),
                                                     a=rs.SlotPreset(str(self.big), 0, 0, "Grand")).state)
        b.scene_store.put(other)
        self.assertTrue(b._apply_scene(other))
        self.settle(b)
        self.assertIsNone(b.providers["surge"].level_pin())
        self.assertIsNone(sampler.level_pin())
        self.assertTrue(b._apply_scene(b.scene_store.get(mine.id)))
        self.settle(b)
        self.assertEqual(b.providers["surge"].level_pin(), -5.0)
        self.assertEqual(sampler.level_pin(), -2.0)
        self.assertFalse(b.scene_modified)

    def test_after_a_restart_the_level_is_still_applied_and_there_is_no_dot(self):
        b, scene = self.loaded()
        b.providers["surge"].pin_level(-5.0)
        b._overwrite_scene(b.scene_store.get(scene.id))
        info = dict(b.surge_session.loaded_patch_info)
        again = self.sampler_browser()  # the UI restarted: every file read afresh, none rewritten
        again.surge_session.mark_loaded(info)  # the boot restore
        self.settle(again)
        self.assertEqual(again.providers["surge"].level_pin(), -5.0)
        self.assertEqual(again.scene_store.current, scene.id)
        self.assertFalse(again.scene_modified)

    def test_a_scene_saved_before_level_loads_with_every_slot_on_norm_and_no_dot(self):
        b = self.browser()
        b.providers["surge"].pin_level(-5.0)
        b.providers["sampler"].pin_level(2.0)
        raw = rs.scene_to_dict(self.scene())
        raw["surge"].pop("level_db")
        for slot in ("a", "b"):
            raw["sampler"][slot].pop("level_db")
        old = rs.scene_from_dict(raw)
        b.scene_store.put(old)
        self.assertTrue(b._apply_scene(old))
        self.settle(b)
        self.assertIsNone(b.providers["surge"].level_pin())
        self.assertIsNone(b.providers["sampler"].level_pin())
        self.assertIsNone(b.providers["sampler_b"].level_pin())
        self.assertFalse(b.scene_modified)


if __name__ == "__main__":
    unittest.main()
