"""The right panel comes from the active tab's provider. Surge's list is pinned;
the Sampler's is its own, on its own per-preset stores, and a Surge control can
never write a Sampler preset into Surge's sidecar files."""

from __future__ import annotations

import inspect
import json
import os
from pathlib import Path
import unittest
from unittest import mock

from tests.fake_pygame import install_fake_pygame

install_fake_pygame()

from patch_browser import engine_slots as es  # noqa: E402
from patch_browser import mixer_controls as mc  # noqa: E402
from patch_browser import fx_policy as fp  # noqa: E402
from patch_browser import sampler_calibration as sc  # noqa: E402
from patch_browser import sampler_fx  # noqa: E402
from patch_browser.sampler_fx_policy import SamplerFxPolicy  # noqa: E402
from patch_browser.sampler_stores import NORM_MAX_DB, NORM_MIN_DB, SamplerStores  # noqa: E402
from patch_browser.touch_ui_enums import LeftNavMode, Screen  # noqa: E402
from tests.test_engine_provider import ProviderCase  # noqa: E402
from tests.test_engine_slots import ROW_LUMI  # noqa: E402

REPO = Path(__file__).resolve().parents[1]
# The slot's Level where the master Vol was (the master is the top bar's chip).
# The Rack card's faders first, in its order (Level, Mod, FX), then the ones
# the Rack hides, Oct leading them.
SURGE_IDS = ["level", "patch_mod", "effect", "octave", "tail", "touch", "norm"]
SAMPLER_IDS = ["level", "patch_mod", "effect", "octave", "tail", "norm"]


class Case(ProviderCase):
    def on_sampler(self, font="Big", name="Deep Bass"):
        b = self.sampler_browser()
        self.tap_sampler(b)
        self.open_folder(b, font)
        with mock.patch.object(es, "restart_sampler", return_value=True):
            b._select_nav_index(self.row(b, name))
        return b

    def ids(self, b):
        return [c.channel_id for c in b.mixer_channels]

    def channel(self, b, channel_id):
        return next(c for c in b.mixer_channels if c.channel_id == channel_id)


class ListsComeFromTheProvider(Case):
    def test_surges_list_is_pinned(self):
        b = self.sampler_browser()
        self.assertEqual([c.spec.channel_id for c in b.providers["surge"].mixer_controls()], SURGE_IDS)
        self.assertEqual([c.spec.channel_id for c in mc.mixer_controls_for_browser(b)], SURGE_IDS)

    def test_the_samplers_list_has_no_touch(self):
        b = self.on_sampler()
        self.assertEqual([c.spec.channel_id for c in mc.mixer_controls_for_browser(b)], SAMPLER_IDS)
        self.assertEqual(self.ids(b), SAMPLER_IDS)

    def test_the_list_is_asked_of_the_provider_with_no_engine_check(self):
        source = inspect.getsource(mc.mixer_controls_for_browser) + inspect.getsource(mc.mixer_control_by_id)
        self.assertNotIn("sampler", source.lower())
        self.assertNotIn("engine", source.lower())
        b = self.sampler_browser()
        with mock.patch.object(b.providers["surge"], "mixer_controls", return_value=[mc.VolumeControl()]) as asked:
            self.assertEqual(len(mc.mixer_controls_for_browser(b)), 1)
        asked.assert_called_once()

    def test_the_panel_is_surges_again_on_the_surge_tab(self):
        b = self.on_sampler()
        b._set_active_engine("surge")
        self.assertEqual(mc.mixer_controls_for_browser(b), mc._MIXER_CONTROLS)


class RackFadersComeFirst(Case):
    """The Patch screen reads Level, Mod, FX (a Rack card's faders, in its
    order), then the faders the Rack hides, Oct first, for every engine."""

    def rack_first(self, ids):
        rack = [channel_id for channel_id, _label in mc.RACK_FADERS]
        shown = [i for i in ids if i in rack]
        self.assertEqual(shown, [i for i in rack if i in ids], ids)
        self.assertEqual(ids[:len(shown)], shown, "every Rack fader before every hidden one")

    def test_every_providers_panel_starts_with_the_rack_faders_in_the_racks_order(self):
        b = self.on_sampler()
        self.assertEqual(set(b.providers), {"surge", "sampler", "sampler_b"})
        for engine, provider in b.providers.items():
            with self.subTest(engine=engine):
                b._set_active_engine(engine)
                ids = [c.spec.channel_id for c in mc.mixer_controls_for_browser(b)]
                self.rack_first(ids)
                self.assertEqual(ids[:4], ["level", "patch_mod", "effect", "octave"])
        self.assertEqual(self.ids(self.on_sampler()), SAMPLER_IDS, "as laid out on the Patch screen")

    def test_a_provider_listing_a_rack_fader_late_still_shows_it_first(self):
        b = self.sampler_browser()
        late = [mc.TailControl(), mc.OctaveControl(), mc.EffectControl(), mc.NormControl(), mc.LevelControl()]
        with mock.patch.object(b.providers["surge"], "mixer_controls", return_value=late):
            ids = [c.spec.channel_id for c in mc.mixer_controls_for_browser(b)]
        self.assertEqual(ids, ["level", "effect", "octave", "tail", "norm"], "Oct leads the hidden ones, the rest keep their order")


class TheNavigatorMarksTheTappedPreset(Case):
    """Every preset in a font shares the font's path; the marker follows the
    preset's own key (seen on the device 2026-12-03: it stayed on the first)."""

    def test_the_highlight_and_loaded_marker_move_to_the_tapped_preset(self):
        b = self.on_sampler("Big", "Deep Bass")
        first = self.row(b, "Deep Bass")
        self.assertEqual((b.nav_list.highlight_index, b.nav_list.loaded_marker_index), (first, first))
        with mock.patch.object(es, "restart_sampler", return_value=True):
            b._select_nav_index(self.row(b, "Grand"))
        b._refresh_lists()
        grand = self.row(b, "Grand")
        self.assertNotEqual(grand, first)
        self.assertEqual((b.nav_list.highlight_index, b.nav_list.loaded_marker_index), (grand, grand))


class ASurgeControlNeverWritesASamplerPreset(Case):
    """The phase A hazard: `detail_patch` can be a Sampler item."""

    def test_surges_controls_do_nothing_on_a_sampler_item(self):
        b = self.on_sampler()
        b._set_active_engine("surge")
        b.detail_patch = dict(b.sessions["sampler"].detail_patch)  # the item, under the Surge controls
        self.assertTrue(b.detail_patch["stable_key"].startswith("sf:"))
        for control in (mc.NormControl(), mc.TailControl(), mc.TouchControl()):
            self.assertFalse(control.visible(b), control.spec.channel_id)
            control.write(b, 0.3, persist=True)
            control.reset(b)
        b.loader.normalization.set_user_trim_db.assert_not_called()
        b.loader.normalization.clear_user_trim_db.assert_not_called()
        b.loader.hold.set_user_hold_mult.assert_not_called()
        b.loader.hold.clear_user_hold_mult.assert_not_called()
        b.loader.pressure.set_user_touch_offset.assert_not_called()
        b.loader.pressure.clear_user_touch_offset.assert_not_called()

    def test_norm_on_the_sampler_tab_writes_the_samplers_store_only(self):
        b = self.on_sampler()
        b._set_mixer_value(self.channel(b, "norm"), -6.0, persist=True)
        b.loader.normalization.set_user_trim_db.assert_not_called()
        data = json.loads((self.root / "sampler-preset-norm.json").read_text())
        self.assertEqual(list(data), [b.detail_patch["stable_key"]])
        self.assertEqual(data[b.detail_patch["stable_key"]]["trim_db"], -6.0)


class PerPresetStores(Case):
    def test_tail_is_kept_per_preset_not_per_name(self):
        b = self.on_sampler("Big", "Grand")
        b._set_mixer_value(self.channel(b, "tail"), 0.25, persist=True)
        big_read = b._mixer_value(self.channel(b, "tail"))
        self.assertAlmostEqual(big_read, 0.25, places=2)
        b._select_nav_index(self.row(b, "Grand"))
        self.open_folder(b, "Other")
        b._select_nav_index(self.row(b, "Grand"))  # same name, another font
        self.assertEqual(b.detail_patch["category"], "Other")
        self.assertEqual(b._mixer_value(self.channel(b, "tail")), 0.0)
        keys = list(json.loads((self.root / "sampler-preset-hold.json").read_text()))
        self.assertEqual(len(keys), 1)
        self.assertTrue(keys[0].startswith("sf:"))

    def test_norm_reads_back_formats_and_resets(self):
        b = self.on_sampler()
        ch = self.channel(b, "norm")
        self.assertEqual((ch.min_value, ch.max_value), (NORM_MIN_DB, NORM_MAX_DB))
        b._set_mixer_value(ch, -9.0, persist=True)
        self.assertEqual(b._mixer_value(ch), -9.0)
        self.assertEqual(b._mixer_control("norm").format(-9.0), "-9.0")
        b._reset_mixer_channel(ch)
        self.assertEqual(b._mixer_value(ch), 0.0)

    def test_effects_are_kept_per_preset(self):
        b = self.on_sampler("Big", "Grand")
        fx = b.fx_model
        self.assertIsInstance(fx, SamplerFxPolicy)
        fx.toggle_effect(0)  # Reverb off: Chorus alone
        fx.set_depth(0.6, final=True)
        fx.flush_store()
        self.open_folder(b, "Other")
        b._select_nav_index(self.row(b, "Solo Thing"))
        self.assertEqual(
            (fx.mask, fx.level(0), fx.level(1), fx.depth),
            (0b11, 1.0, 1.0, 0.0),
            "a preset never set: every effect armed at full level, depth 0 (dry until raised)",
        )
        self.assertFalse(fx.effect_locked, "the Effect fader and the wheel work at once")
        self.open_folder(b, "Big")
        b._select_nav_index(self.row(b, "Grand"))
        self.assertEqual((fx.mask, round(fx.depth, 2)), (0b10, 0.6))

    def test_surge_keeps_its_factory_effect_default(self):
        from patch_browser import fx_policy as fp

        self.assertEqual(fp.FxPolicy.factory_mask, fp.FACTORY_MASK)
        self.assertEqual(fp.FxPolicy.factory_levels, fp.FACTORY_LEVELS)
        self.assertEqual(fp.resolve_config(global_target=fp.DEFAULT_MOD_WHEEL_TARGET).mask, fp.FACTORY_MASK)


class EffectAndPatchModOnTheSampler(Case):
    def test_the_effect_fader_drives_the_samplers_model_and_publishes_the_route(self):
        b = self.on_sampler()
        fx = b.fx_model
        b._set_mixer_value(self.channel(b, "effect"), 0.5, persist=True)
        self.assertEqual(fx.depth, 0.5)
        route = json.loads((self.root / "sampler-fx-route.json").read_text())
        self.assertEqual((route["mask"], route["depth_request"], route["cc1"]), (0b11, 0.5, "surge"))
        self.assertEqual(b.fx_policy.depth, 0.0, "Surge's own model is untouched")

    def test_patch_mod_publishes_the_wheel_value_for_the_router(self):
        b = self.on_sampler()
        b._set_mixer_value(self.channel(b, "patch_mod"), 80, persist=True)
        route = json.loads((self.root / "sampler-fx-route.json").read_text())
        self.assertEqual(route["patch_mod"], 80)
        b.loader.send_patch_mod.assert_not_called()

    def test_surges_patch_mod_still_goes_over_osc(self):
        b = self.sampler_browser()
        b.detail_patch = {"name": "Kick", "category": "A", "path": "/p/Kick.fxp"}
        b._layout()
        mc.PatchModControl().write(b, 40, persist=True)
        b.loader.send_patch_mod.assert_called_once_with(40, final=True)

    def test_the_wheel_defaults_to_patch_mod(self):
        b = self.on_sampler()
        self.assertEqual(b.fx_model.destination, "surge")
        self.assertEqual(b.fx_model.chain_label(), "Reverb+Chorus", "both armed out of the gate")
        self.assertEqual(b.fx_model.depth, 0.0, "but silent until raised")


class TheEffectModalReadsTheModel(Case):
    """One modal, two models. Surge's is pinned: seven rows and the bass slider."""

    def center(self, rect):
        return rect.x + rect.w // 2, rect.y + rect.h // 2

    def test_surges_modal_is_seven_rows_and_the_bass_slider(self):
        from patch_browser import fx_host_protocol

        b = self.sampler_browser()
        self.assertIs(b.fx_model, b.fx_policy)
        _panel, options, _done = b._fx_effect_modal_layout()
        self.assertEqual([eid for _rect, eid in options], list(fx_host_protocol.CHAIN_ORDER))
        self.assertEqual(len(options), 7)
        self.assertTrue(b.fx_model.has_bass)

    def test_the_samplers_modal_is_reverb_and_chorus_with_no_bass(self):
        b = self.on_sampler()
        _panel, options, _done = b._fx_effect_modal_layout()
        self.assertEqual([eid for _rect, eid in options], [0, 1])
        self.assertEqual([b.fx_model.effect_label(eid) for eid in (0, 1)], ["Reverb", "Chorus"])
        self.assertFalse(b.fx_model.has_bass)

    def test_it_opens_draws_and_toggles_a_sampler_effect(self):
        b = self.on_sampler()
        b._open_fx_effect_modal()
        self.assertEqual(b.screen_state, Screen.FX_EFFECT_MODAL)
        b._draw_fx_effect_modal()  # no bass row to draw
        _panel, options, _done = b._fx_effect_modal_layout()
        b._handle_fx_effect_modal_pointer_down(self.center(options[0][0]))
        b._handle_fx_effect_modal_pointer_up(self.center(options[0][0]))
        self.assertFalse(b.fx_model.is_on(0), "Reverb was armed; the tap turns it off")
        self.assertTrue(b.fx_model.is_on(1))
        self.assertEqual(json.loads((self.root / "sampler-fx-route.json").read_text())["mask"], 0b10)

    def test_a_level_slider_sets_that_effects_level_for_the_preset(self):
        b = self.on_sampler()
        b._open_fx_effect_modal()
        _level, track, _eid = next(t for t in b._fx_effect_level_layout() if t[2] == 1)
        b._apply_fx_level_x(1, track.x + track.w // 2, final=True)
        self.assertAlmostEqual(b.fx_model.levels[1], 0.5, delta=0.05)
        self.assertEqual(b.fx_model.levels[0], 1.0)

    def test_nothing_in_the_sampler_modal_is_a_bass_hit(self):
        b = self.on_sampler()
        b._open_fx_effect_modal()
        bass, _track = b._fx_bass_layout()
        self.assertNotEqual(b._fx_effect_modal_hit_at(self.center(bass)), "bass")

    def test_the_modal_never_lists_effects_itself(self):
        source = inspect.getsource(type(b := self.sampler_browser())._fx_effect_modal_layout)
        self.assertNotIn("CHAIN_ORDER", source)
        self.assertNotIn("CHAIN_ORDER", inspect.getsource(type(b)._draw_fx_effect_modal))


class TheWheelSwitchIsTwoWayOnBothTabs(Case):
    def center(self, rect):
        return rect.x + rect.w // 2, rect.y + rect.h // 2

    def test_the_sampler_has_the_switch_and_it_flips_patch_mod_and_effect(self):
        b = self.on_sampler()
        self.assertGreater(b.mod_wheel_switch_rect.w, 0, "no FX host needed")
        self.assertTrue(b._mod_wheel_switch_hit(self.center(b.mod_wheel_switch_rect)))
        self.assertEqual(b.fx_model.destination, "surge")
        b._toggle_mod_wheel_target()
        self.assertEqual(b.fx_model.destination, "fx")
        b._toggle_mod_wheel_target()
        self.assertEqual(b.fx_model.destination, "surge")
        b._draw_mod_wheel_row()

    def test_there_is_no_three_way_toggle_left(self):
        b = self.on_sampler()
        for name in ("_cycle_sampler_wheel", "_draw_sampler_wheel_switch", "_sampler_wheel_label", "sampler_fx",
                     "_sampler_slot_active"):
            self.assertFalse(hasattr(b, name), name)
        self.assertFalse(hasattr(mc, "SamplerFxControl"))

    def test_the_switch_is_not_shown_on_surge_without_the_fx_host(self):
        b = self.sampler_browser()
        self.assertEqual(b.mod_wheel_switch_rect.w, 0)


def level_cc(trim_db, norm_db, headroom_db=0.0):
    """CC 7 for an unmeasured preset (no calibration file in these tests)."""
    return sc.sampler_level_cc(gain_db=0.0, trim_db=norm_db, ceiling_db=None, headroom_db=headroom_db,
                               vol_db=trim_db, engine_gain=1.0)


class VolAndNormAreOneCc7(Case):
    def cc7(self):
        return json.loads((self.root / "sampler-voice.json").read_text())["cc7"]

    def test_device_mode_sends_norm_and_the_fixed_headroom_not_the_fader(self):
        b = self.on_sampler()
        b.device_volume = mock.Mock(active=True)
        b._apply_volume(0.2, persist=False)  # the DAC moves, not the engine
        self.assertEqual(self.cc7(), level_cc(0.0, 0.0, headroom_db=-9.0))
        self.assertEqual(self.cc7(), 60)
        b._set_mixer_value(self.channel(b, "norm"), -6.0, persist=True)
        self.assertEqual(self.cc7(), level_cc(0.0, -6.0, headroom_db=-9.0))

    def test_trim_mode_sends_the_trim_times_norm(self):
        from patch_browser.patch_normalization import volume_fader_trim_to_db
        from patch_browser.touch_ui_constants import VOLUME_MAX, VOLUME_MIN

        b = self.on_sampler()
        b.device_volume = mock.Mock(active=False)
        b._set_mixer_value(self.channel(b, "norm"), -3.0, persist=True)
        b._apply_volume(0.3, persist=False)
        trim = volume_fader_trim_to_db(b.volume_level, fader_min=VOLUME_MIN, fader_max=VOLUME_MAX)
        self.assertEqual(self.cc7(), level_cc(trim, -3.0))
        self.assertLess(self.cc7(), level_cc(0.0, -3.0))

    def voice(self):
        return json.loads((self.root / "sampler-voice.json").read_text())

    def test_tail_is_published_as_timecents_and_is_per_preset(self):
        b = self.on_sampler()
        self.assertEqual(self.voice()["tail_tc"], 0)
        b._set_mixer_value(self.channel(b, "tail"), mc.HOLD_OFFSET_MAX, persist=True)
        self.assertGreater(self.voice()["tail_tc"], 0)
        with mock.patch.object(es, "restart_sampler", return_value=True):
            b._select_nav_index(self.row(b, "Prog 2"))
        self.assertEqual(self.voice()["tail_tc"], 0)

    def test_the_fader_at_mute_mutes_the_engine(self):
        from patch_browser.touch_ui_constants import VOLUME_MIN

        b = self.on_sampler()
        b.device_volume = mock.Mock(active=False)
        b._apply_volume(VOLUME_MIN, persist=False)
        self.assertEqual(self.cc7(), 0)

    def test_selecting_another_preset_publishes_its_own_norm(self):
        b = self.on_sampler()
        b.device_volume = mock.Mock(active=True)
        b._apply_volume(0.2, persist=False)  # the rebind poll's call: tells the providers the mode
        b._set_mixer_value(self.channel(b, "norm"), -6.0, persist=True)
        with mock.patch.object(es, "restart_sampler", return_value=True):
            b._select_nav_index(self.row(b, "Prog 2"))
        self.assertEqual(self.cc7(), level_cc(0.0, 0.0, headroom_db=-9.0), "Norm is per preset")

    def test_surge_never_hears_about_it(self):
        b = self.sampler_browser()
        self.assertIsNone(b.providers["surge"].volume_changed(-3.0))
        self.assertFalse((self.root / "sampler-voice.json").exists())


class LoadReadiness(Case):
    def setUp(self):
        super().setUp()
        self.marker = self.root / "sampler-ready"
        patcher = mock.patch.object(es, "ready_path", return_value=self.marker)
        patcher.start()
        self.addCleanup(patcher.stop)

    def mark(self, font, mtime=None):
        self.marker.write_text(f"{font}\n")
        if mtime is not None:
            os.utime(self.marker, (mtime, mtime))

    def test_a_new_font_shows_loading_then_ready_when_the_engine_says_so(self):
        b = self.on_sampler()
        self.assertTrue(b._loader_toast_active)
        self.assertEqual(b.toast_message, "Loading Big")
        b._poll_engine_load()
        self.assertTrue(b._loader_toast_active, "no marker yet: still loading")
        self.mark(self.fonts / "Big.sf2")
        b._poll_engine_load()
        self.assertFalse(b._loader_toast_active)
        self.assertEqual(b.toast_message, "Ready")

    def test_a_frame_costs_one_stat_not_a_run_directory_lookup(self):
        """P20: `ready_path()` (run_dir: mkdir and access checks) ran every frame."""
        b = self.on_sampler()
        with mock.patch.object(es, "ready_path", wraps=es.ready_path) as lookup:
            for _ in range(5):
                b._poll_engine_load()
        lookup.assert_not_called()

    def test_the_right_panel_does_not_change_while_loading(self):
        b = self.sampler_browser()
        self.tap_sampler(b)
        self.open_folder(b, "Big")
        with mock.patch.object(es, "restart_sampler", return_value=True):
            b._select_nav_index(self.row(b, "Deep Bass"))
        self.assertTrue(b._loader_toast_active)
        loading = self.ids(b)
        self.assertEqual(loading, SAMPLER_IDS, "the normal panel, not a loading one")
        self.assertEqual(b.screen_state, Screen.BROWSER)
        self.mark(self.fonts / "Big.sf2")
        b._poll_engine_load()
        self.assertEqual(self.ids(b), loading)

    def test_a_marker_from_an_earlier_run_or_another_font_is_not_ready(self):
        b = self.on_sampler()
        self.mark(self.fonts / "Big.sf2", mtime=1.0)  # written before the request
        b._poll_engine_load()
        self.assertTrue(b._loader_toast_active)
        self.mark(self.fonts / "Other.sf2")  # another font
        b._poll_engine_load()
        self.assertTrue(b._loader_toast_active)

    def test_a_preset_in_the_font_that_is_loaded_is_instant_with_no_toast(self):
        b = self.on_sampler()
        self.mark(self.fonts / "Big.sf2")
        b._poll_engine_load()
        b._clear_toast()
        with mock.patch.object(es, "restart_sampler", return_value=True) as restart:
            b._select_nav_index(self.row(b, "Prog 2"))
        restart.assert_not_called()
        self.assertIsNone(b._engine_load)
        self.assertFalse(b._loader_toast_active)
        self.assertNotEqual(b.toast_message, "Loading Big")

    def test_a_font_that_never_reports_ends_the_toast(self):
        b = self.on_sampler()
        watch, _deadline = b._engine_load
        b._engine_load = (watch, 0.0)
        b._poll_engine_load()
        self.assertFalse(b._loader_toast_active)
        self.assertIsNone(b._engine_load)
        self.assertEqual(b.toast_message, "The sampler did not finish loading")

    def test_the_recovery_poll_does_not_kill_a_loading_toast(self):
        b = self.on_sampler()
        b._poll_engine_recovery_toast()
        self.assertTrue(b._loader_toast_active)

    def test_the_start_script_marks_readiness_from_the_jack_ports_and_clears_it_first(self):
        text = (REPO / "scripts" / "start-sampler.sh").read_text()
        self.assertLess(text.index('rm -f "$READY_FILE"'), text.index("mpe_jack_lsp"))
        self.assertLess(text.index("mpe_jack_lsp"), text.index('> "$READY_FILE.tmp"'))
        self.assertIn("fluid_synth_sfload", text)
        self.assertIn("new_fluid_audio_driver", text)


class TappingAPresetWhileOffStartsIt(Case):
    def test_it_starts_the_unit_with_the_loader_toast_and_clears_off(self):
        b = self.sampler_browser()
        self.tap_sampler(b)
        self.open_folder(b, "Big")
        b.providers["sampler"].off = True
        with mock.patch.object(es, "restart_sampler", return_value=True) as restart:
            b._select_nav_index(self.row(b, "Deep Bass"))
        restart.assert_called_once()
        self.assertFalse(b.providers["sampler"].off)
        self.assertEqual(b.toast_message, "Loading Big")

    def test_the_same_font_while_off_still_starts_it(self):
        b = self.on_sampler()
        b.providers["sampler"].off = True
        with mock.patch.object(es, "restart_sampler", return_value=True) as restart:
            b._select_nav_index(self.row(b, "Prog 2"))
        restart.assert_called_once()
        self.assertFalse(b.providers["sampler"].off)


class SelectingAPreset(Case):
    def test_the_preset_already_playing_restarts_nothing(self):
        b = self.on_sampler()
        with mock.patch.object(es, "restart_sampler", return_value=True) as restart:
            b._select_nav_index(self.row(b, "Deep Bass"))
        restart.assert_not_called()

    def test_a_failed_save_is_told_and_nothing_restarts(self):
        b = self.sampler_browser()
        self.tap_sampler(b)
        self.open_folder(b, "Big")
        with mock.patch.object(es, "set_choice", side_effect=OSError), \
                mock.patch.object(es, "restart_sampler") as restart, mock.patch.object(b, "_toast") as toast:
            b._select_nav_index(self.row(b, "Deep Bass"))
        restart.assert_not_called()
        toast.assert_called_with("Could not save the SoundFont choice", 3.0)
        self.assertFalse(b._loader_toast_active)


class LongPressAndAllInTheSampler(Case):
    def test_the_sampler_favourites_folder_gets_the_favourites_menu(self):
        from patch_browser.soundfont_catalog import FAVORITES_LABEL

        b = self.sampler_browser()
        self.tap_sampler(b)
        b._enter_nav_mode(LeftNavMode.FOLDERS)  # the tab opens in a folder, as Surge's does
        favourites = b.categories.index(FAVORITES_LABEL)
        self.assertEqual(b._context_target_for_nav_index(favourites).kind, "qa_folder")
        self.assertEqual(b._context_target_for_nav_index(b.categories.index("Big")).kind, "library_folder")

    def test_a_subfolder_of_sampler_favourites_is_a_favourites_folder_too(self):
        from patch_browser.soundfont_catalog import FAVORITES_LABEL

        b = self.sampler_browser()
        self.tap_sampler(b)
        self.open_folder(b, FAVORITES_LABEL)
        b._browse_nav_entries = [{"kind": "folder", "name": "Gigs"}]
        target = b._context_target_for_nav_index(0)
        self.assertEqual((target.kind, target.folder_name), ("qa_folder", "Gigs"))

    def test_surges_folders_are_unchanged(self):
        b = self.sampler_browser()
        self.assertTrue(b.provider.is_favorites_folder("!Quick Access"))
        self.assertFalse(b.provider.is_favorites_folder("Favourites"))

    def test_the_all_button_is_lit_when_the_a_to_z_list_is_open(self):
        b = self.sampler_browser()
        self.tap_sampler(b)
        self.assertFalse(b._all_is_open())
        b._enter_all_patches()
        self.assertEqual(b.left_nav_mode, LeftNavMode.ALL_PATCHES)
        self.assertTrue(b._all_is_open())
        with mock.patch.object(b, "_draw_nav_all_button") as draw, mock.patch.object(b, "_draw_nav_current_button"), \
                mock.patch.object(b, "_draw_icon_button"):
            b._draw_nav_header()
        self.assertTrue(draw.call_args.kwargs["selected"])
        self.open_folder(b, "Big")
        self.assertFalse(b._all_is_open())

    def test_surges_all_button_is_the_a_to_z_list_as_before(self):
        b = self.sampler_browser()
        self.assertFalse(b._all_is_open())
        b.left_nav_mode = LeftNavMode.ALL_PATCHES
        self.assertTrue(b._all_is_open())


class SetInstrumentOnASiblingPreset(Case):
    """A font's path is shared by all its presets; the held patches are matched
    by `stable_key` (P1), so a sibling's Set instrument never takes over the
    preset that is playing."""

    def test_the_playing_preset_stays_the_detail_and_the_loaded_patch(self):
        from patch_browser.context_menu import ContextTarget

        b = self.on_sampler()
        playing = b.detail_patch["stable_key"]
        sibling = next(e["patch"] for e in b._browse_nav_entries if e["kind"] == "patch" and e["patch"]["name"] == "Prog 2")
        b._context_target = ContextTarget(kind="patch", category=sibling["category"], patch=dict(sibling))
        b._execute_context_action("pick_instrument:bass")
        self.assertEqual(b.detail_patch["stable_key"], playing)
        self.assertEqual(b.loaded_patch_info["stable_key"], playing)

    def test_every_list_shows_the_new_instrument_without_a_rescan(self):
        """P20: the folder and All presets rows are copies; they kept the old
        instrument (and so filtered and sectioned by it) until the next scan."""
        from patch_browser.context_menu import ContextTarget

        b = self.on_sampler()
        row = next(e["patch"] for e in b._browse_nav_entries if e["kind"] == "patch" and e["patch"]["name"] == "Prog 2")
        b._context_target = ContextTarget(kind="patch", category=row["category"], patch=dict(row))
        b._execute_context_action("pick_instrument:bass")
        for folder in ("Big", "All presets"):
            mine = [r for r in b.scanner.get_patches_in_folder(folder, ()) if r["stable_key"] == row["stable_key"]]
            self.assertEqual([r["instrument_primary"] for r in mine], ["bass"], folder)
        shown = [e["patch"]["instrument_primary"] for e in b._browse_nav_entries
                 if e["kind"] == "patch" and e["patch"]["name"] == "Prog 2"]
        self.assertEqual(shown, ["bass"])

    def test_the_playing_preset_itself_does_take_the_new_instrument(self):
        from patch_browser.context_menu import ContextTarget

        b = self.on_sampler()
        here = next(e["patch"] for e in b._browse_nav_entries if e["kind"] == "patch" and e["patch"]["name"] == "Deep Bass")
        b._context_target = ContextTarget(kind="patch", category=here["category"], patch=dict(here))
        b._execute_context_action("pick_instrument:pad")
        self.assertEqual(b.detail_patch["instrument_primary"], "pad")
        self.assertEqual(b.loaded_patch_info["instrument_primary"], "pad")


class TheSamplerHasNoBassRow(Case):
    """P19: `bass_locked` returning False survived: a Bass write would then have
    reached the Sampler's route."""

    def test_a_bass_write_is_inert_on_the_sampler(self):
        b = self.on_sampler()
        fx = b.fx_model
        self.assertFalse(fx.has_bass)
        self.assertTrue(fx.bass_locked)
        before = (fx.bass_hz, fx.config)
        fx.set_bass(120.0, final=True)
        self.assertEqual((fx.bass_hz, fx.config), before)


class TheSamplersWheelIsNeverLocked(Case):
    """P16: it held only because Surge's patch-file reader fails on a missing
    path. The Sampler states it, so tightening that reader cannot grey out
    Patch mod and the wheel switch."""

    def test_a_reader_that_says_the_wheel_is_unused_does_not_lock_the_sampler(self):
        b = self.on_sampler()
        with mock.patch("patch_browser.fx_policy.patch_uses_mod_wheel", return_value=False):
            b.fx_model.on_preset_loaded(b.detail_patch)
        self.assertFalse(b.fx_model.switch_locked)
        self.assertFalse(b.fx_model.patch_mod_locked)

    def test_surge_still_asks_its_patch_file(self):
        from patch_browser.fx_policy import FxPolicy

        with mock.patch("patch_browser.fx_policy.patch_uses_mod_wheel", return_value=False):
            policy = FxPolicy(enabled=False)
            policy.on_patch_loaded("/p/Kick.fxp", patch_name="Kick")
        self.assertTrue(policy.switch_locked)


class NormButtonIsSurgesOnly(Case):
    """P5: the Norm on/off button switches Surge's calibrated normalization. On
    the Sampler tab it wrote Surge's store under an `sf:` key."""

    def test_a_tap_on_the_sampler_tab_never_touches_surges_normalization_store(self):
        b = self.on_sampler()
        r = b.normalize_btn
        self.assertGreater(r.w, 0)
        b._handle_browser_tap((r.x + r.w // 2, r.y + r.h // 2))
        b.loader.normalization.set_enabled.assert_not_called()
        b.loader.refresh_patch_volume.assert_not_called()

    def test_a_touch_through_the_evdev_path_does_not_either(self):
        b = self.on_sampler()
        r = b.normalize_btn
        b._handle_evdev_browser_touch("down", (r.x + r.w // 2, r.y + r.h // 2))
        self.assertFalse(getattr(b, "_pending_norm_toggle", False))

    def test_surges_button_still_works(self):
        b = self.sampler_browser()
        b.detail_patch = {"name": "Kick", "category": "Argitoth", "path": "/p/Kick.fxp", "stable_key": "factory:Kick"}
        b.loader.normalization.is_globally_enabled.return_value = True
        r = b.normalize_btn
        b._handle_browser_tap((r.x + r.w // 2, r.y + r.h // 2))
        b.loader.normalization.set_enabled.assert_called_once()


class AFailedSelectPublishesNothing(Case):
    """P6: the new preset's level and effects were published before the select;
    a failed save left the old preset playing at the new one's level."""

    def voice(self):
        return json.loads((self.root / "sampler-voice.json").read_text())

    def test_a_failed_save_leaves_the_old_presets_level_and_effects(self):
        b = self.on_sampler()
        b.device_volume = mock.Mock(active=True)
        b._set_mixer_value(self.channel(b, "norm"), -6.0, persist=True)
        playing, before = b.fx_model.preset_key, self.voice()
        with mock.patch.object(es, "set_choice", side_effect=OSError("disk full")):
            b._select_nav_index(self.row(b, "Prog 2"))
        self.assertEqual(self.voice(), before)
        self.assertEqual(b.fx_model.preset_key, playing)
        self.assertEqual(b.detail_patch["name"], "Deep Bass")

    def test_a_good_select_takes_the_new_presets_setup(self):
        b = self.on_sampler()
        b.device_volume = mock.Mock(active=True)
        b._set_mixer_value(self.channel(b, "norm"), -6.0, persist=True)
        before = self.voice()
        b._select_nav_index(self.row(b, "Prog 2"))
        self.assertNotEqual(self.voice(), before)
        self.assertEqual(b.fx_model.preset_key, b.detail_patch["stable_key"])


class SurgeBackgroundCodeIgnoresTheTab(Case):
    """P7: Surge's live pressure follows Surge's session, not the active tab."""

    def reload_surge(self, b):
        b.loader.pressure.reset_mock()
        b._pending_last_patch = {"name": "Kick", "category": "Argitoth", "path": "/p/Kick.fxp"}
        b._pending_load_next = 0.0
        with mock.patch.object(b, "_try_load_patch_path", return_value=True), \
                mock.patch.object(b, "_maybe_requeue_patch_after_surge_change"):
            b._retry_pending_load()
        return [c.args[0] for c in b.loader.pressure.write_live_state.call_args_list]

    def test_a_surge_reload_on_the_sampler_tab_syncs_the_surge_patch(self):
        b = self.on_sampler()
        self.assertEqual(self.reload_surge(b), ["Kick"])

    def test_the_same_reload_on_the_surge_tab(self):
        b = self.on_sampler()
        b._set_active_engine("surge")
        self.assertEqual(self.reload_surge(b), ["Kick"])


class StateFiles(unittest.TestCase):
    def test_the_per_preset_files_are_device_state_the_snapshot_knows(self):
        from pathlib import Path
        from patch_browser import sampler_stores as st

        repo = Path(__file__).resolve().parents[1]
        listed = (repo / "config/platform/external-state-paths.list").read_text().split()
        snapshot = (repo / "scripts/library-snapshot-settings.sh").read_text()
        # The device's own names, not the suite's redirect (tests/__init__.py).
        redirect = ("MPE_SAMPLER_PRESET_FX_FILE", "MPE_SAMPLER_PRESET_HOLD_FILE", "MPE_SAMPLER_PRESET_NORM_FILE")
        with mock.patch.dict(os.environ, {k: v for k, v in os.environ.items() if k not in redirect}, clear=True):
            names = [p.name for p in (st.fx_path(), st.hold_path(), st.norm_path())]
        for name in names:
            self.assertTrue(name.startswith(".patch_browser_sampler_preset_"), name)
            self.assertIn(name, listed)
            self.assertIn(name, snapshot)

    def test_none_of_them_is_a_surge_file(self):
        from patch_browser import patch_fx, patch_hold, patch_normalization as pn
        from patch_browser import sampler_stores as st

        surge = {patch_fx.default_fx_path(), patch_hold.default_hold_path(), pn.default_normalization_path()}
        self.assertFalse(surge & {st.fx_path(), st.hold_path(), st.norm_path()})


if __name__ == "__main__":
    unittest.main()


class WhatIsPlayingIsFollowedNotOnlyTapped(Case):
    """Q2 and Q10: the playing preset's setup and the session follow a change
    that did not come from a tap (boot after a late scan, the choice file)."""

    def voice(self):
        return json.loads((self.root / "sampler-voice.json").read_text())

    def test_boot_with_a_scan_that_finishes_late_still_takes_the_playing_presets_setup(self):
        from patch_browser.soundfont_catalog import SoundfontCatalog
        from patch_browser.soundfont_presets import Preset

        es.set_choice(self.big, preset=Preset(0, 32, "Deep Bass"))
        self.publish(ROW_LUMI)
        b = self._make_browser(fx_enabled=False)
        catalog = SoundfontCatalog(
            roots=lambda: [("system", self.fonts)],
            favorites_path=self.root / "sampler-fav.json",
            metadata_path=self.root / "sampler-meta.json",
        )
        b.providers["sampler"].catalog = catalog
        b.providers["surge"].flat_patch_list = lambda: ([], {})  # the test's Surge scanner is a mock
        b._refresh_engine_slots(force=True)  # the first refresh, before the scan is done
        self.assertFalse((self.root / "sampler-voice.json").exists())
        catalog.scan()  # the background scan finishes
        b._apply_scan_results()
        self.assertTrue((self.root / "sampler-voice.json").exists(), "no later stamp change is needed")
        self.assertTrue(b.providers["sampler"].fx.preset_key.startswith("sf:"))

    def test_the_choice_file_changing_moves_the_selection_and_what_norm_edits(self):
        from patch_browser.soundfont_presets import Preset

        b = self.on_sampler()
        self.assertEqual(b.detail_patch["name"], "Deep Bass")
        es.set_choice(self.big, preset=Preset(0, 2, "Prog 2"))  # another writer, not a tap
        b._refresh_engine_slots(force=True)
        self.assertEqual(b.detail_patch["name"], "Prog 2")
        self.assertEqual(b.loaded_patch_info["name"], "Prog 2")
        b.device_volume = mock.Mock(active=True)
        b._apply_volume(0.2, persist=False)
        b._set_mixer_value(self.channel(b, "norm"), -6.0, persist=True)
        store = b.providers["sampler"].stores.norm
        self.assertEqual(self.voice()["cc7"], level_cc(0.0, -6.0, headroom_db=-9.0))
        old = b.providers["sampler"].catalog.item_for(self.big, 0, 32)
        self.assertEqual(store.get_trim_db(old["name"], stable_key=old["stable_key"]), 0.0, "Deep Bass untouched")


class TheWheelDefaultIsOneSettingForBothEngines(Case):
    """Q3: Settings > Mod wheel applies to the Sampler as it does to Surge,
    through the same pref."""

    def setUp(self):
        super().setUp()
        self.prefs = self.root / "ui.json"
        patcher = mock.patch("patch_browser.ui_prefs.UI_STATE_FILE", self.prefs)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_the_default_set_in_settings_reaches_the_samplers_presets(self):
        b = self.on_sampler()  # Surge's FX host is off: the row is the Sampler's alone
        self.assertEqual(b.fx_model.destination, "surge")
        b._cycle_mod_wheel_default()
        self.assertEqual(b.fx_model.global_target, fp.MOD_WHEEL_EFFECT)
        self.assertEqual(b.fx_model.destination, "fx", "a preset with no wheel setting of its own follows it")
        self.assertEqual(json.loads(self.prefs.read_text())[fp.MOD_WHEEL_PREF_KEY], fp.MOD_WHEEL_EFFECT)
        b._cycle_mod_wheel_default()
        self.assertEqual(b.fx_model.destination, "surge")

    def test_a_restart_starts_the_sampler_from_the_saved_default(self):
        self.prefs.write_text(json.dumps({fp.MOD_WHEEL_PREF_KEY: fp.MOD_WHEEL_EFFECT}))
        b = self.sampler_browser()
        self.assertEqual(b.providers["sampler"].fx.global_target, fp.MOD_WHEEL_EFFECT)

    def test_the_settings_row_shows_with_only_the_sampler_on(self):
        b = self.sampler_browser()
        b._layout_settings_content()
        self.assertGreater(b.mod_wheel_row_rect.h, 0)
