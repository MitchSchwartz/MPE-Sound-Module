"""The navigator keeps one session per engine tab: switching away and back
restores everything, and Surge's background loop never follows the active tab."""

from __future__ import annotations

import unittest
from unittest import mock

from tests.fake_pygame import install_fake_pygame

install_fake_pygame()

from patch_browser.nav_session import ENGINE_SAMPLER, ENGINE_SURGE  # noqa: E402
from patch_browser.patch_loader import PatchLoader  # noqa: E402
from patch_browser.patch_identity import is_surge_patch  # noqa: E402
from patch_browser.touch_ui_enums import LeftNavMode  # noqa: E402
from tests.test_engine_slots import ROW_LUMI, BarCase  # noqa: E402

KICK = {"name": "Kick", "category": "Drums", "path": "/p/Drums/Kick.fxp", "stable_key": "factory:Drums/Kick",
        "inner_segments": ()}
PRESET = {"name": "Grand", "category": "Big Font", "path": "/f/Big Font.sf2", "stable_key": "sf:system/Big Font.sf2@0:0",
          "inner_segments": (), "bank": 0, "program": 0, "engine": "sampler"}


class SessionCase(BarCase):
    def browser(self):
        self.publish(ROW_LUMI)
        b = self._make_browser(fx_enabled=False)
        rows = [dict(KICK, name=f"Kick {i}", path=f"/p/Drums/K{i}.fxp", stable_key=f"factory:Drums/K{i}") for i in range(60)]
        b.surge_scanner.get_patches_in_folder.return_value = rows
        b.categories = ["Bass", "Drums", "Keys"]
        b.browse_folder_index = 1
        b.left_nav_mode = LeftNavMode.PATCHES
        b.detail_patch = dict(KICK)
        b.loaded_patch_info = dict(KICK)
        b.loaded_folder_index = 1
        b._refresh_engine_slots(force=True)  # settle: a changed Surge patch would pull the tab back
        b._layout()
        b._refresh_lists()
        b.nav_list.set_scroll_pixels(300)
        return b


class Sessions(SessionCase):
    def snapshot(self, b):
        return (list(b.categories), b.browse_folder_index, b.browse_inner_segments, b.loaded_folder_index,
                dict(b.detail_patch), dict(b.loaded_patch_info), b.left_nav_mode, b.nav_list.scroll_pixels)

    def test_surge_sampler_surge_restores_everything(self):
        b = self.browser()
        self.assertGreater(b.nav_list.scroll_pixels, 0)
        before = self.snapshot(b)
        b._set_active_engine(ENGINE_SAMPLER)
        self.assertEqual((b.categories, b.detail_patch, b.loaded_patch_info), ([], None, None), "a fresh session")
        self.assertEqual(b.nav_list.scroll_pixels, 0)
        b.categories = ["Favourites", "All presets"]
        b.left_nav_mode = LeftNavMode.FOLDERS
        b.detail_patch = dict(PRESET)
        b._set_active_engine(ENGINE_SURGE)
        self.assertEqual(self.snapshot(b), before)

    def test_the_other_tab_keeps_its_own_state_too(self):
        b = self.browser()
        b._set_active_engine(ENGINE_SAMPLER)
        b.categories = ["Favourites", "All presets"]
        b.detail_patch = dict(PRESET)
        b._set_active_engine(ENGINE_SURGE)
        b._set_active_engine(ENGINE_SAMPLER)
        self.assertEqual((b.categories, b.detail_patch["name"]), (["Favourites", "All presets"], "Grand"))

    def test_the_navigator_names_are_the_active_sessions(self):
        b = self.browser()
        b._set_active_engine(ENGINE_SAMPLER)
        self.assertIs(b.session, b.sessions[ENGINE_SAMPLER])
        self.assertEqual(b.surge_session.categories, ["Bass", "Drums", "Keys"])

    def test_the_slot_bar_reads_surges_patch_on_any_tab(self):
        b = self.browser()
        b._set_active_engine(ENGINE_SAMPLER)
        self.assertEqual(b._engine_slot_list[0].title, "Kick")


class SurgeLoopIgnoresTheTab(SessionCase):
    def restart_while_sampler_is_up(self):
        b = self.browser()
        b.sessions[ENGINE_SAMPLER].loaded_patch_info = dict(PRESET)
        b._set_active_engine(ENGINE_SAMPLER)
        b._profile_switch_reload_active = False
        b._surge_liveness_initialized = True
        b._last_known_surge_pid = 100
        b._surge_was_healthy = True
        b.surge_monitor.check_health.return_value = (True, "")
        b.surge_monitor.surge_pid = 200
        return b

    def test_a_surge_restart_requeues_the_surge_patch(self):
        b = self.restart_while_sampler_is_up()
        b._maybe_requeue_patch_after_surge_change()
        self.assertEqual(b._pending_last_patch["path"], KICK["path"])

    def test_the_reload_goes_to_surge_and_never_carries_a_soundfont(self):
        b = self.restart_while_sampler_is_up()
        b._maybe_requeue_patch_after_surge_change()
        b._pending_load_next = 0.0
        b.loader.osc_enabled = True
        b.surge_monitor.osc_port_in_use.return_value = True
        b.loader.load_patch.return_value = True
        b._retry_pending_load()
        paths = [call.args[0] for call in b.loader.load_patch.call_args_list]
        self.assertEqual(paths, [KICK["path"]])
        self.assertEqual(b.surge_session.loaded_patch_info["name"], "Kick")
        self.assertEqual(b.sessions[ENGINE_SAMPLER].loaded_patch_info["name"], "Grand")
        self.assertEqual(b.active_engine, ENGINE_SAMPLER, "a Surge reload does not change the tab")

    def test_an_audio_switch_reloads_surges_patch(self):
        b = self.restart_while_sampler_is_up()
        with mock.patch.object(b, "_queue_patch_reload") as queue:
            b._finish_surge_audio_switch(True, "ok")
        self.assertEqual(queue.call_args.args[0]["path"], KICK["path"])


class SurgeRefusesSoundfonts(SessionCase):
    def test_only_a_surge_item_is_surges(self):
        self.assertFalse(is_surge_patch(item=PRESET))
        self.assertFalse(is_surge_patch("/x/f.SF3"))
        self.assertFalse(is_surge_patch(None, "sf:system/a.sf2@0:0"))
        self.assertTrue(is_surge_patch(KICK["path"], KICK["stable_key"]))
        self.assertTrue(is_surge_patch(item=KICK), "Surge's rows name no engine")
        self.assertTrue(is_surge_patch(item=dict(KICK, engine="surge")))

    def test_a_third_engines_item_is_refused_without_naming_that_engine(self):
        third = {"name": "A", "category": "T", "path": "/t/a", "stable_key": "third:a", "engine": "third"}
        self.assertFalse(is_surge_patch(item=third))
        self.assertFalse(is_surge_patch("/t/a", "third:a"))
        self.assertFalse(is_surge_patch("/t/a"))
        b = self.browser()
        b.loader.osc_enabled = True
        b._load_patch(third)
        b.loader.load_patch.assert_not_called()

    def test_the_browsers_surge_activate_refuses_a_preset(self):
        b = self.browser()
        b.loader.osc_enabled = True
        b._load_patch(PRESET)
        b.loader.load_patch.assert_not_called()
        self.assertEqual(b.surge_session.loaded_patch_info["name"], "Kick")

    def test_a_queued_soundfont_is_never_sent(self):
        b = self.browser()
        b.loader.osc_enabled = True
        b.surge_monitor.check_health.return_value = (True, "")
        b.surge_monitor.osc_port_in_use.return_value = True
        self.assertFalse(b._try_load_patch_path(PRESET["path"], "Big Font", stable_key=PRESET["stable_key"]))
        b.loader.load_patch.assert_not_called()

    def _loader(self):
        """A real loader with a recording OSC client, set up so that a Surge
        patch load goes all the way to `/patch/load`: the refusal is then the
        only thing between a SoundFont and Surge."""
        from pathlib import Path

        loader = PatchLoader(fx_policy=mock.Mock(enabled=False), fx_store=mock.Mock())
        loader.osc_client = mock.Mock()
        loader.osc_enabled = True
        patches = (
            mock.patch("patch_browser.patch_loader.ensure_reuse_single_patch", side_effect=lambda p: Path(p)),
            mock.patch("patch_browser.patch_loader.time.sleep"),
            mock.patch.object(loader, "_capture_hold_baseline", return_value=True),
            mock.patch.object(loader, "_send_hold_osc", return_value=True),
            mock.patch.object(loader, "_apply_playback_policy"),
            mock.patch.object(loader, "_confirm_patch_loaded", return_value=True),
        )
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        return loader

    def test_the_loader_sends_a_surge_patch_to_surge(self):
        loader = self._loader()
        self.assertTrue(loader.load_patch("/x/a.fxp", apply_normalization=False))
        sent = [c.args[0] for c in loader.osc_client.send_message.call_args_list]
        self.assertIn("/patch/load", sent)

    def test_the_loader_itself_refuses_and_sends_nothing(self):
        loader = self._loader()
        self.assertFalse(loader.load_patch("/x/Big Font.sf2", apply_normalization=False))
        self.assertFalse(loader.load_patch("/x/a.fxp", stable_key="sf:system/a.sf2@0:0", apply_normalization=False))
        loader.osc_client.send_message.assert_not_called()


class RowNowLoadedIsOneCall(unittest.TestCase):
    """Q5: "the engine now plays this row" is `NavSession.mark_loaded`, said the
    same way by every provider."""

    def test_it_records_the_row_the_selection_and_the_folder(self):
        from patch_browser.nav_session import NavSession

        s = NavSession(categories=["A", "Big Font"])
        s.mark_loaded(PRESET)
        self.assertEqual(s.loaded_patch_info["stable_key"], PRESET["stable_key"])
        self.assertEqual((s.loaded_patch_info["bank"], s.loaded_patch_info["program"]), (0, 0))
        self.assertEqual(s.detail_patch, s.loaded_patch_info)
        self.assertEqual(s.loaded_folder_index, 1)
        s.mark_loaded(KICK)
        self.assertNotIn("bank", s.loaded_patch_info)
        self.assertEqual(s.loaded_folder_index, 1, "a folder this session does not list leaves the index alone")

    def test_no_provider_writes_the_loaded_row_by_hand(self):
        import inspect

        from patch_browser import sampler_provider
        from patch_browser.touch_browser_patches import TouchBrowserPatchesMixin

        for source in (inspect.getsource(sampler_provider), inspect.getsource(TouchBrowserPatchesMixin._load_surge_patch)):
            self.assertIn(".mark_loaded(", source)
            self.assertNotIn("loaded_patch_info =", source)
            self.assertNotIn("loaded_folder_index =", source)


if __name__ == "__main__":
    unittest.main()
