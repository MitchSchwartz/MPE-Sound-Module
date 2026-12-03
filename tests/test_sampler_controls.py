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
from patch_browser import sampler_fx  # noqa: E402
from patch_browser.sampler_fx_policy import SamplerFxPolicy  # noqa: E402
from patch_browser.sampler_stores import NORM_MAX_DB, NORM_MIN_DB, SamplerStores  # noqa: E402
from patch_browser.touch_ui_enums import LeftNavMode, Screen  # noqa: E402
from tests.test_engine_provider import ProviderCase  # noqa: E402

REPO = Path(__file__).resolve().parents[1]
SURGE_IDS = ["volume", "tail", "touch", "norm", "patch_mod", "effect"]
SAMPLER_IDS = ["volume", "tail", "norm", "patch_mod", "effect"]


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
    def test_surges_list_is_unchanged(self):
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
        fx.toggle_effect(0)
        fx.set_depth(0.6, final=True)
        fx.flush_store()
        self.open_folder(b, "Other")
        b._select_nav_index(self.row(b, "Solo Thing"))
        self.assertEqual((fx.mask, fx.depth), (0, 0.0), "a preset never set plays dry")
        self.open_folder(b, "Big")
        b._select_nav_index(self.row(b, "Grand"))
        self.assertEqual((fx.mask, round(fx.depth, 2)), (1, 0.6))


class EffectAndPatchModOnTheSampler(Case):
    def test_the_effect_fader_drives_the_samplers_model_and_publishes_the_route(self):
        b = self.on_sampler()
        fx = b.fx_model
        fx.toggle_effect(0)
        b._set_mixer_value(self.channel(b, "effect"), 0.5, persist=True)
        self.assertEqual(fx.depth, 0.5)
        route = json.loads((self.root / "sampler-fx-route.json").read_text())
        self.assertEqual((route["mask"], route["depth_request"], route["cc1"]), (1, 0.5, "surge"))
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
        self.assertEqual(b.fx_model.chain_label(), "No FX")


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
        self.assertTrue(b.fx_model.is_on(0))
        self.assertFalse(b.fx_model.is_on(1))
        self.assertEqual(json.loads((self.root / "sampler-fx-route.json").read_text())["mask"], 1)

    def test_a_level_slider_sets_that_effects_level_for_the_preset(self):
        b = self.on_sampler()
        b.fx_model.toggle_effect(1)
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


class VolAndNormAreOneCc7(Case):
    def cc7(self):
        return json.loads((self.root / "sampler-voice.json").read_text())["cc7"]

    def test_device_mode_sends_norm_alone(self):
        b = self.on_sampler()
        b.device_volume = mock.Mock(active=True)
        b._apply_volume(0.2, persist=False)  # the DAC moves, not the engine
        self.assertEqual(self.cc7(), sampler_fx.volume_cc(0.0, 0.0))
        b._set_mixer_value(self.channel(b, "norm"), -6.0, persist=True)
        self.assertEqual(self.cc7(), sampler_fx.volume_cc(0.0, -6.0))

    def test_trim_mode_sends_the_trim_times_norm(self):
        from patch_browser.patch_normalization import volume_fader_trim_to_db
        from patch_browser.touch_ui_constants import VOLUME_MAX, VOLUME_MIN

        b = self.on_sampler()
        b.device_volume = mock.Mock(active=False)
        b._set_mixer_value(self.channel(b, "norm"), -3.0, persist=True)
        b._apply_volume(0.3, persist=False)
        trim = volume_fader_trim_to_db(b.volume_level, fader_min=VOLUME_MIN, fader_max=VOLUME_MAX)
        self.assertEqual(self.cc7(), sampler_fx.volume_cc(trim, -3.0))
        self.assertLess(self.cc7(), sampler_fx.volume_cc(0.0, -3.0))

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
        b._set_mixer_value(self.channel(b, "norm"), -6.0, persist=True)
        with mock.patch.object(es, "restart_sampler", return_value=True):
            b._select_nav_index(self.row(b, "Prog 2"))
        self.assertEqual(self.cc7(), sampler_fx.volume_cc(0.0, 0.0), "Norm is per preset")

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
        b._poll_font_load()
        self.assertTrue(b._loader_toast_active, "no marker yet: still loading")
        self.mark(self.fonts / "Big.sf2")
        b._poll_font_load()
        self.assertFalse(b._loader_toast_active)
        self.assertEqual(b.toast_message, "Ready")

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
        b._poll_font_load()
        self.assertEqual(self.ids(b), loading)

    def test_a_marker_from_an_earlier_run_or_another_font_is_not_ready(self):
        b = self.on_sampler()
        self.mark(self.fonts / "Big.sf2", mtime=1.0)  # written before the request
        b._poll_font_load()
        self.assertTrue(b._loader_toast_active)
        self.mark(self.fonts / "Other.sf2")  # another font
        b._poll_font_load()
        self.assertTrue(b._loader_toast_active)

    def test_a_preset_in_the_font_that_is_loaded_is_instant_with_no_toast(self):
        b = self.on_sampler()
        self.mark(self.fonts / "Big.sf2")
        b._poll_font_load()
        b._clear_toast()
        with mock.patch.object(es, "restart_sampler", return_value=True) as restart:
            b._select_nav_index(self.row(b, "Prog 2"))
        restart.assert_not_called()
        self.assertIsNone(b._font_load)
        self.assertFalse(b._loader_toast_active)
        self.assertNotEqual(b.toast_message, "Loading Big")

    def test_a_font_that_never_reports_ends_the_toast(self):
        b = self.on_sampler()
        font, since, _deadline = b._font_load
        b._font_load = (font, since, 0.0)
        b._poll_font_load()
        self.assertFalse(b._loader_toast_active)
        self.assertIsNone(b._font_load)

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
        b.sampler_off = True
        with mock.patch.object(es, "restart_sampler", return_value=True) as restart:
            b._select_nav_index(self.row(b, "Deep Bass"))
        restart.assert_called_once()
        self.assertFalse(b.sampler_off)
        self.assertEqual(b.toast_message, "Loading Big")

    def test_the_same_font_while_off_still_starts_it(self):
        b = self.on_sampler()
        b.sampler_off = True
        with mock.patch.object(es, "restart_sampler", return_value=True) as restart:
            b._select_nav_index(self.row(b, "Prog 2"))
        restart.assert_called_once()
        self.assertFalse(b.sampler_off)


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

    def test_the_all_button_is_lit_when_the_all_presets_folder_is_open(self):
        from patch_browser.soundfont_catalog import ALL_LABEL

        b = self.sampler_browser()
        self.tap_sampler(b)
        self.assertFalse(b._all_is_open())
        b._enter_all_patches()
        self.assertEqual(b._browse_category_name(), ALL_LABEL)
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

    def test_the_playing_preset_itself_does_take_the_new_instrument(self):
        from patch_browser.context_menu import ContextTarget

        b = self.on_sampler()
        here = next(e["patch"] for e in b._browse_nav_entries if e["kind"] == "patch" and e["patch"]["name"] == "Deep Bass")
        b._context_target = ContextTarget(kind="patch", category=here["category"], patch=dict(here))
        b._execute_context_action("pick_instrument:pad")
        self.assertEqual(b.detail_patch["instrument_primary"], "pad")
        self.assertEqual(b.loaded_patch_info["instrument_primary"], "pad")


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
