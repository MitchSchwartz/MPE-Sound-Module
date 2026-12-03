"""Engine slots in the top bar: what they say, where they sit, how the sampler
SoundFont is chosen and handed to `start-sampler.sh`."""

from __future__ import annotations

import json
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

import midi_router  # noqa: E402
from patch_browser import engine_slots as es  # noqa: E402
from patch_browser import engine_switch  # noqa: E402
from patch_browser import sampler_fx  # noqa: E402
from patch_browser import midi_routing as routing  # noqa: E402
from patch_browser.geometry import Rect  # noqa: E402
from patch_browser.touch_ui_enums import Screen  # noqa: E402
from tests.sf2_builder import make_sf2  # noqa: E402
from tests.test_fx_touch_ui import _BrowserCase  # noqa: E402

LUMI_KEY = "LUMI Keys BLOCK:LUMI Keys BLOCK MIDI 1"
KEYS_KEY = "Keystation 61:Keystation 61 MIDI 1"
ROW_LUMI = {"key": LUMI_KEY, "name": "LUMI Keys BLOCK MIDI 1", "kind": "mpe", "target": "sampler", "bound": True}
ROW_KEYS = {"key": KEYS_KEY, "name": "Keystation 61 MIDI 1", "kind": "classic", "target": "surge", "bound": True}


REAL_RESTART = es.restart_sampler  # BarCase replaces the module's


def live(*rows, sampler=True):
    return routing.LiveDevices(sampler_enabled=sampler, devices=tuple(rows))


def sf(name="FluidR3_GM.sf2", fallback=False):
    return es.EffectiveSoundfont(Path("/x") / name, fallback)


class Labels(unittest.TestCase):
    def test_soundfont_display_name(self):
        self.assertEqual(es.soundfont_display_name(Path("/a/FluidR3_GM.sf2")), "FluidR3 GM")
        self.assertEqual(es.soundfont_display_name(Path("/a/my-big_piano.sf3")), "my big piano")

    def test_controller_short_name(self):
        self.assertEqual(es.controller_short_name("LUMI Keys BLOCK MIDI 1"), "LUMI")
        self.assertEqual(es.controller_short_name("Keystation 61 MIDI 1"), "Keystation")
        self.assertEqual(es.controller_short_name("Seaboard"), "Seaboard")

    def test_controllers_are_the_ones_routed_to_the_sampler(self):
        self.assertEqual(es.sampler_controllers(live(ROW_LUMI, ROW_KEYS).devices), ["LUMI"])

    def test_a_saved_route_does_not_override_the_routers_published_target(self):
        """Which route beats which is the router's one decision. The slot shows
        what the router published, however the saved routes read."""
        with mock.patch.object(es.midi_routing, "load_routes", return_value={LUMI_KEY: "surge", KEYS_KEY: "sampler"}):
            self.assertEqual(es.sampler_controllers(live(ROW_LUMI, ROW_KEYS).devices), ["LUMI"])

    def test_no_controller_and_many_controllers(self):
        self.assertEqual(es.controllers_text([]), es.NO_CONTROLLER)
        self.assertEqual(es.controllers_text(["A", "B"]), "A, B")
        self.assertEqual(es.controllers_text(["A", "B", "C", "D"]), "A, B +2")

    def test_surge_slot_is_patch_and_category(self):
        slot = es.surge_slot({"name": "Kick", "category": "Argitoth"})
        self.assertEqual((slot.title, slot.subtitle, slot.label), ("Kick", "Argitoth", "SURGE"))
        self.assertEqual(es.surge_slot(None).title, "No patch loaded")

    def test_slots_with_the_sampler(self):
        built = es.build_slots({"name": "Kick", "category": "Argitoth"}, live(ROW_LUMI), sf())
        self.assertEqual([s.engine for s in built], ["surge", "sampler"])
        self.assertEqual((built[1].title, built[1].subtitle), ("FluidR3 GM", "LUMI"))

    def test_only_surge_without_the_sampler(self):
        built = es.build_slots({"name": "Kick", "category": "A"}, live(ROW_LUMI, sampler=False), sf())
        self.assertEqual([s.engine for s in built], ["surge"])

    def test_fallback_is_named(self):
        built = es.build_slots(None, live(), sf(fallback=True))
        self.assertIn("default", built[1].title)


class Widths(unittest.TestCase):
    def test_natural_widths_within_bounds(self):
        self.assertEqual(es.slot_widths(900, [10, 500], reserve=0), [es.SLOT_MIN_W, es.SLOT_MAX_W])

    def test_shrinks_to_leave_the_reserve(self):
        widths = es.slot_widths(400, [200, 200], reserve=150)
        self.assertLessEqual(sum(widths) + es.SLOT_GAP + 150, 400)
        self.assertTrue(all(w >= es.SLOT_MIN_W for w in widths))

    def test_never_below_the_minimum(self):
        self.assertEqual(es.slot_widths(10, [200, 200], reserve=150), [es.SLOT_MIN_W] * 2)


class ChoiceFile(unittest.TestCase):
    def setUp(self):
        self.dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.choice = self.dir / "choice"
        self.font = self.dir / "Piano.sf2"
        self.font.write_text("x")

    def test_round_trip(self):
        es.set_choice(self.font, self.choice)
        self.assertEqual(es.load_choice(self.choice), es.Choice(self.font))
        self.assertEqual(self.choice.read_text(), f"{self.font}\n")

    def test_the_preset_is_a_second_line_and_the_first_stays_the_path(self):
        es.set_choice(self.font, self.choice, preset=es.Preset(8, 24, "Steel Guitar"))
        self.assertEqual(self.choice.read_text(), f"{self.font}\n8 24\n")
        self.assertEqual(es.load_choice(self.choice), es.Choice(self.font, 8, 24))

    def test_a_malformed_second_line_is_no_preset(self):
        for tail in ("\n", "x y\n", "8\n", "8 24 9\n"):
            self.choice.write_text(f"{self.font}\n{tail}")
            self.assertEqual(es.load_choice(self.choice), es.Choice(self.font), tail)

    def test_an_old_one_line_file_loads_and_defaults_to_the_fonts_first_preset(self):
        font = make_sf2(self.dir / "G.sf2", [(0, 40, "Violin"), (0, 0, "Piano"), (128, 0, "Kit")])
        self.choice.write_text(f"{font}\n")
        got = es.effective_soundfont(self.choice)
        self.assertEqual((got.path, got.fallback, got.preset), (font, False, es.Preset(0, 0, "Piano")))

    def test_a_saved_preset_wins_and_one_the_font_lacks_falls_back_to_the_first(self):
        font = make_sf2(self.dir / "G.sf2", [(0, 40, "Violin"), (0, 0, "Piano"), (128, 0, "Kit")])
        es.set_choice(font, self.choice, preset=es.Preset(128, 0, "Kit"))
        self.assertEqual(es.sampler_preset(self.choice).name, "Kit")
        es.set_choice(font, self.choice, preset=es.Preset(3, 3, "Gone"))
        self.assertEqual(es.sampler_preset(self.choice).name, "Piano")

    def test_a_font_that_cannot_be_read_has_no_preset(self):
        es.set_choice(self.font, self.choice)  # "x": not a SoundFont
        self.assertIsNone(es.sampler_preset(self.choice))

    def test_no_file_is_no_choice_and_the_default_plays(self):
        with mock.patch.dict(os.environ, {"MPE_SAMPLER_SF2": ""}):
            result = es.effective_soundfont(self.choice)
        self.assertEqual((result.path, result.fallback), (Path(es.DEFAULT_SF2), False))

    def test_a_readable_choice_wins_over_the_env_default(self):
        es.set_choice(self.font, self.choice)
        with mock.patch.dict(os.environ, {"MPE_SAMPLER_SF2": "/env/other.sf2"}):
            self.assertEqual(es.effective_soundfont(self.choice), es.EffectiveSoundfont(self.font, False, None))

    def test_a_missing_file_falls_back_to_the_env_default_and_says_so(self):
        es.set_choice(self.dir / "gone.sf2", self.choice)
        with mock.patch.dict(os.environ, {"MPE_SAMPLER_SF2": "/env/other.sf2"}):
            self.assertEqual(
                es.effective_soundfont(self.choice), es.EffectiveSoundfont(Path("/env/other.sf2"), True)
            )

    def test_a_directory_is_not_a_soundfont(self):
        es.set_choice(self.dir, self.choice)
        self.assertTrue(es.effective_soundfont(self.choice).fallback)

    def test_empty_file_is_no_choice(self):
        self.choice.write_text("\n")
        self.assertIsNone(es.load_choice(self.choice))

    def test_the_router_takes_its_default_font_from_here_and_the_script_spells_it_too(self):
        self.assertIs(midi_router.DEFAULT_SAMPLER_SF2, es.DEFAULT_SF2)
        self.assertIn(es.DEFAULT_SF2, (REPO / "scripts" / "start-sampler.sh").read_text())

    def test_the_choice_file_is_per_device_state(self):
        name = es.CHOICE_FILE.name
        self.assertIn(name, (REPO / "config/platform/external-state-paths.list").read_text().split())
        self.assertIn(name, (REPO / "scripts/library-snapshot-settings.sh").read_text())


class Listing(unittest.TestCase):
    def test_finds_sf2_and_sf3_in_every_dir_and_nothing_else(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (root / "sys").mkdir()
        (root / "lib" / "deep").mkdir(parents=True)
        (root / "sys" / "B.sf2").write_text("x")
        (root / "sys" / "notes.txt").write_text("x")
        (root / "lib" / "deep" / "a.SF3").write_text("x")
        found = es.list_soundfonts([root / "sys", root / "lib", root / "absent"])
        self.assertEqual([p.name for p in found], ["a.SF3", "B.sf2"])

    def test_a_file_reachable_twice_is_listed_once(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (root / "a").mkdir()
        (root / "a" / "X.sf2").write_text("x")
        (root / "link.sf2").symlink_to(root / "a" / "X.sf2")
        self.assertEqual(len(es.list_soundfonts([root])), 1)

    def test_dirs_are_the_system_dirs_and_the_library_soundfonts(self):
        lib = Path(self.enterContext(tempfile.TemporaryDirectory()))
        with mock.patch.object(es, "resolve_personal_repo", return_value=lib):
            self.assertEqual(es.soundfont_dirs(), [*es.SYSTEM_SF_DIRS, lib / "assets" / "soundfonts"])
        with mock.patch.object(es, "resolve_personal_repo", return_value=None):
            self.assertEqual(es.soundfont_dirs(), list(es.SYSTEM_SF_DIRS))
        self.assertIn(Path("/usr/share/sounds/sf3"), es.SYSTEM_SF_DIRS)

    def test_restart_uses_the_ui_sudo_systemctl_pattern(self):
        off = Path(self.enterContext(tempfile.TemporaryDirectory())) / "off"
        self.enterContext(mock.patch.object(engine_switch, "OFF_FILE", off))
        with mock.patch.object(es.threading, "Thread") as thread:
            self.assertTrue(es.restart_sampler())
        run = thread.call_args.kwargs["target"]
        with mock.patch.object(es.subprocess, "run") as sub:
            run()
        self.assertEqual(sub.call_args.args[0], ["sudo", "-n", "systemctl", "restart", "mpe-sampler.service"])


class BarCase(_BrowserCase):
    def setUp(self):
        super().setUp()
        self.routes = self.root / "routing.json"
        self.live = self.root / "midi-devices.state"
        self.choice = self.root / "choice"
        self.font = self.root / "Piano.sf2"
        self.font.write_text("x")
        for p in (
            mock.patch.object(routing, "ROUTING_FILE", self.routes),
            mock.patch.object(routing, "LIVE_DEVICES_FILE", self.live),
            mock.patch.object(es, "CHOICE_FILE", self.choice),
            mock.patch.object(engine_switch, "OFF_FILE", self.root / "engines-off"),
            mock.patch.object(sampler_fx, "fx_route_path", return_value=self.root / "sampler-fx-route.json"),
            mock.patch.object(sampler_fx, "fx_levels_path", return_value=self.root / "sampler-fx-levels.json"),
            mock.patch.object(sampler_fx, "voice_path", return_value=self.root / "sampler-voice.json"),
            mock.patch.object(es, "restart_sampler", return_value=True),
        ):
            p.start()
            self.addCleanup(p.stop)

    def publish(self, *rows, sampler=True, provisioned=None):
        """`sampler` is whether the router says the sampler is RUNNING;
        `provisioned` (default: same) is whether the unit has one at all."""
        self.live.write_text(json.dumps({
            "sampler_enabled": sampler,
            "sampler_provisioned": sampler if provisioned is None else provisioned,
            "devices": list(rows)}))

    def browser(self):
        b = self._make_browser(fx_enabled=False)
        b.loaded_patch_info = {"name": "Kick", "category": "Argitoth", "path": "/p/Kick.fxp"}
        b._refresh_engine_slots(force=True)
        return b


class SlotLayout(BarCase):
    def test_no_sampler_means_the_old_bar_with_no_slots_or_targets(self):
        self.publish(ROW_LUMI, sampler=False)
        b = self.browser()
        self.assertEqual(b.engine_slot_rects, {})
        self.assertFalse(b._engine_slot_tap((b.status_title_x + 5, b.status_rect.y + 10)))
        b._draw_status_bar()

    def test_no_live_file_at_all_is_also_the_old_bar(self):
        self.assertEqual(self.browser().engine_slot_rects, {})

    def test_two_slots_side_by_side_inside_the_bar(self):
        self.publish(ROW_LUMI)
        b = self.browser()
        surge, sampler = b.engine_slot_rects["surge"], b.engine_slot_rects["sampler"]
        self.assertLess(surge.right, sampler.x)
        self.assertGreaterEqual(surge.x, b.status_rect.x)
        self.assertLessEqual(sampler.right, b.status_rect.right)
        self.assertLessEqual(surge.bottom, b.status_rect.bottom)

    def test_the_looper_hud_and_the_other_widgets_keep_their_room(self):
        self.publish(ROW_LUMI)
        b = self.browser()
        sampler = b.engine_slot_rects["sampler"]
        self.assertGreaterEqual(b.looper_hud_rect.x, sampler.right)
        self.assertGreaterEqual(b.looper_hud_rect.w, 132)
        self.assertLessEqual(b.looper_hud_rect.right, b.audio_profile_badge_rect.x)
        self.assertTrue(b.system_settings_btn.w > 0 and b.peak_meter_rect.w > 0 and b.cpu_meter_rect.w > 0)
        b._draw_status_bar()

    def test_a_long_font_name_does_not_push_past_the_reserve(self):
        self.publish(ROW_LUMI)
        b = self.browser()
        b.loaded_patch_info = {"name": "A very long patch name indeed", "category": "Some long category"}
        self.choice.write_text(str(self.root / ("Long_" * 12 + ".sf2")) + "\n")
        (self.root / ("Long_" * 12 + ".sf2")).write_text("x")
        b._refresh_engine_slots(force=True)
        self.assertGreaterEqual(b.looper_hud_rect.w, 132)
        self.assertLessEqual(b.looper_hud_rect.x, b.looper_hud_rect.right)

    def test_the_slot_appears_when_the_daemon_publishes_the_sampler(self):
        b = self.browser()
        self.assertEqual(b.engine_slot_rects, {})
        self.publish(ROW_LUMI)
        b._engine_slot_checked_at = -1e9
        b._draw_status_bar()
        self.assertIn("sampler", b.engine_slot_rects)

    def test_slot_text_follows_routes_and_font(self):
        self.publish(ROW_LUMI, ROW_KEYS)
        es.set_choice(self.font, self.choice)
        b = self.browser()
        texts = {s.engine: (s.title, s.subtitle) for s in b._engine_slot_list}
        self.assertEqual(texts["surge"], ("Kick", "Argitoth"))
        self.assertEqual(texts["sampler"], ("Piano", "LUMI"))

    def test_the_active_slot_defaults_to_surge_and_a_patch_load_returns_to_it(self):
        self.publish(ROW_LUMI)
        b = self.browser()
        self.assertEqual(b.active_engine, "surge")
        b._set_active_engine("sampler")
        b.surge_session.loaded_patch_info = {"name": "Other", "category": "X", "path": "/p/Other.fxp"}
        b._refresh_engine_slots(force=True)
        self.assertEqual(b.active_engine, "surge")

    def test_a_steady_state_does_not_reread_or_relayout(self):
        self.publish(ROW_LUMI)
        b = self.browser()
        b._engine_slot_checked_at = -1e9
        with mock.patch.object(routing, "read_live_devices") as read, mock.patch.object(b, "_layout") as lay:
            b._refresh_engine_slots()
        read.assert_not_called()
        lay.assert_not_called()


class SlotTaps(BarCase):
    def center(self, rect: Rect):
        return rect.x + rect.w // 2, rect.y + rect.h // 2

    def test_tapping_surge_keeps_the_normal_browser(self):
        self.publish(ROW_LUMI)
        b = self.browser()
        b.active_engine = "sampler"
        b._handle_browser_tap(self.center(b.engine_slot_rects["surge"]))
        self.assertEqual(b.screen_state, Screen.BROWSER)
        self.assertEqual(b.active_engine, "surge")

    def test_tapping_sampler_switches_the_tab_and_opens_no_modal(self):
        """The slots are tabs over one navigator (phase A); the picker is gone from the tap."""
        self.publish(ROW_LUMI)
        b = self.browser()
        b._handle_browser_tap(self.center(b.engine_slot_rects["sampler"]))
        self.assertEqual(b.screen_state, Screen.BROWSER)
        self.assertEqual(b.active_engine, "sampler")

    def test_choosing_saves_restarts_and_activates_the_sampler(self):
        self.publish(ROW_LUMI)
        b = self.browser()
        with mock.patch.object(es, "list_soundfonts", return_value=[self.font]):
            b._open_soundfont_modal()
        b._draw_soundfont_modal()
        pos = self.center(b._soundfont_row_rects[1][1])
        with mock.patch.object(es, "restart_sampler", return_value=True) as restart:
            b._handle_soundfont_modal_pointer_down(pos)
            b._handle_soundfont_modal_pointer_up(pos)
        restart.assert_called_once()
        self.assertEqual(es.load_choice(), es.Choice(self.font))
        self.assertEqual(b.active_engine, "sampler")
        self.assertEqual(b.screen_state, Screen.BROWSER)
        self.assertEqual(b._engine_slot_list[1].title, "Piano")

    def test_choosing_what_already_plays_does_not_restart(self):
        self.publish(ROW_LUMI)
        es.set_choice(self.font, self.choice)
        b = self.browser()
        with mock.patch.object(es, "restart_sampler") as restart:
            b._select_soundfont(self.font)
        restart.assert_not_called()

    def test_a_failed_save_is_told_and_nothing_restarts(self):
        self.publish(ROW_LUMI)
        b = self.browser()
        with mock.patch.object(es, "set_choice", side_effect=OSError), \
                mock.patch.object(es, "restart_sampler") as restart, mock.patch.object(b, "_toast") as toast:
            b._select_soundfont(self.font)
        restart.assert_not_called()
        toast.assert_called_once()

    def test_empty_picker_and_done_and_back(self):
        self.publish(ROW_LUMI)
        b = self.browser()
        with mock.patch.object(es, "list_soundfonts", return_value=[]):
            b._open_soundfont_modal()
        b._draw_soundfont_modal()
        pos = self.center(b._soundfont_done_rect)
        b._handle_soundfont_modal_pointer_down(pos)
        b._handle_soundfont_modal_pointer_up(pos)
        self.assertEqual(b.screen_state, Screen.BROWSER)

    def test_many_fonts_page_and_stay_on_screen(self):
        self.publish(ROW_LUMI)
        b = self.browser()
        files = [self.root / f"F{i:02d}.sf2" for i in range(40)]
        with mock.patch.object(es, "list_soundfonts", return_value=files):
            b._open_soundfont_modal()
        b._draw_soundfont_modal()
        self.assertTrue(b._soundfont_next_rect is not None)
        for _p, rect in b._soundfont_row_rects:
            self.assertGreaterEqual(rect.y, 0)
            self.assertLessEqual(rect.bottom, b.height)
        first = b._soundfont_row_rects[0][0]
        pos = self.center(b._soundfont_next_rect)
        b._handle_soundfont_modal_pointer_down(pos)
        b._handle_soundfont_modal_pointer_up(pos)
        b._draw_soundfont_modal()
        self.assertNotEqual(b._soundfont_row_rects[0][0], first)


class SamplerOff(BarCase):
    def center(self, rect: Rect):
        return rect.x + rect.w // 2, rect.y + rect.h // 2

    def open_picker(self, b, files=None):
        with mock.patch.object(es, "list_soundfonts", return_value=files if files is not None else [self.font]):
            b._open_soundfont_modal()
        b._draw_soundfont_modal()

    def tap(self, b, rect):
        pos = self.center(rect)
        b._handle_soundfont_modal_pointer_down(pos)
        b._handle_soundfont_modal_pointer_up(pos)

    def test_the_slot_label_is_off_when_off(self):
        built = es.build_slots(None, live(ROW_LUMI), sf(), sampler_off=True)
        self.assertEqual(built[1].title, "Off")
        self.assertEqual(built[1].subtitle, "LUMI")

    def test_off_is_the_first_row_even_with_no_soundfonts(self):
        self.publish(ROW_LUMI)
        b = self.browser()
        self.open_picker(b, files=[])
        self.assertEqual([p for p, _r in b._soundfont_row_rects], [None])
        self.assertEqual(b._soundfont_modal_hit_at(self.center(b._soundfont_row_rects[0][1])), "sf_off")

    def test_off_is_above_the_soundfonts(self):
        self.publish(ROW_LUMI)
        b = self.browser()
        self.open_picker(b)
        self.assertEqual([p for p, _r in b._soundfont_row_rects], [None, self.font])

    def test_tapping_off_stops_the_unit_and_relabels_the_slot(self):
        self.publish(ROW_LUMI)
        b = self.browser()
        self.open_picker(b)
        with mock.patch.object(es, "stop_sampler", return_value=True) as stop, \
                mock.patch.object(es, "restart_sampler") as restart:
            self.tap(b, b._soundfont_row_rects[0][1])
        stop.assert_called_once()
        restart.assert_not_called()
        self.assertTrue(b.sampler_off)
        self.assertEqual(b._engine_slot_list[1].title, "Off")
        self.assertEqual(b.screen_state, Screen.BROWSER)
        self.assertFalse(self.choice.exists(), "Off must not persist anything")

    def owner_off_as_the_router_publishes_it(self):
        """What the daemon writes once the owner has switched the sampler off:
        not running, still provisioned. The old tests fed `running` together
        with `off`, a pair the real router never publishes."""
        engine_switch.set_off("sampler", True)
        self.publish(ROW_LUMI, sampler=False, provisioned=True)
        return self.browser()

    def test_an_owner_off_sampler_keeps_a_reachable_slot_that_reads_off(self):
        b = self.owner_off_as_the_router_publishes_it()
        self.assertIn("sampler", b.engine_slot_rects)
        self.assertEqual(b._engine_slot_list[1].title, "Off")
        pos = self.center(b.engine_slot_rects["sampler"])
        self.assertTrue(b._engine_slot_tap(pos))
        self.assertEqual(b.screen_state, Screen.BROWSER)
        self.assertEqual(b.active_engine, "sampler")

    def test_the_way_back_on_from_the_off_slot_is_picking_a_font(self):
        b = self.owner_off_as_the_router_publishes_it()
        self.open_picker(b)
        with mock.patch.object(es, "restart_sampler", return_value=True) as restart:
            self.tap(b, b._soundfont_row_rects[1][1])
        restart.assert_called_once()
        self.assertFalse(b.sampler_off)

    def test_a_unit_that_has_no_sampler_still_has_no_slot(self):
        engine_switch.set_off("sampler", True)
        self.publish(ROW_LUMI, sampler=False, provisioned=False)
        self.assertEqual(self.browser().engine_slot_rects, {})

    def test_tapping_off_when_already_off_does_not_stop_again(self):
        self.publish(ROW_LUMI)
        b = self.browser()
        b.sampler_off = True
        with mock.patch.object(es, "stop_sampler") as stop:
            b._select_sampler_off()
        stop.assert_not_called()

    def test_picking_a_soundfont_starts_it_again(self):
        self.publish(ROW_LUMI)
        b = self.browser()
        b.sampler_off = True
        b._refresh_engine_slots(force=True)
        self.open_picker(b)
        with mock.patch.object(es, "restart_sampler", return_value=True) as restart:
            self.tap(b, b._soundfont_row_rects[1][1])
        restart.assert_called_once()
        self.assertFalse(b.sampler_off)
        self.assertEqual(b._engine_slot_list[1].title, "Piano")

    def test_the_same_soundfont_while_off_still_starts_it(self):
        self.publish(ROW_LUMI)
        es.set_choice(self.font, self.choice)
        b = self.browser()
        b.sampler_off = True
        with mock.patch.object(es, "restart_sampler", return_value=True) as restart:
            b._select_soundfont(self.font)
        restart.assert_called_once()

    def test_a_failed_stop_is_told_and_the_slot_stays(self):
        self.publish(ROW_LUMI)
        b = self.browser()
        with mock.patch.object(es, "stop_sampler", return_value=False), mock.patch.object(b, "_toast") as toast:
            b._select_sampler_off()
        self.assertFalse(b.sampler_off)
        toast.assert_called_once()

    def test_stop_runs_systemctl_stop_on_the_sampler_unit_and_remembers_it(self):
        with mock.patch.object(es.threading, "Thread") as thread:
            self.assertTrue(es.stop_sampler())
        self.assertTrue(engine_switch.is_off("sampler"))
        with mock.patch.object(es.subprocess, "run") as sub:
            thread.call_args.kwargs["target"]()
        self.assertEqual(sub.call_args.args[0], ["sudo", "-n", "systemctl", "stop", "mpe-sampler.service"])

    def test_off_is_saved_so_a_reboot_keeps_it_off(self):
        with mock.patch.object(es.threading, "Thread"):
            es.stop_sampler()
        self.assertEqual((self.root / "engines-off").read_text(), "sampler=off\n")

    def test_a_new_ui_process_shows_off_from_the_saved_file(self):
        self.publish(ROW_LUMI)
        engine_switch.set_off("sampler", True)
        b = self.browser()
        self.assertTrue(b.sampler_off)
        self.assertEqual(b._engine_slot_list[1].title, "Off")

    def test_picking_a_soundfont_clears_the_saved_off(self):
        engine_switch.set_off("sampler", True)
        with mock.patch.object(es.threading, "Thread") as thread:
            self.assertTrue(REAL_RESTART())
        self.assertFalse(engine_switch.is_off("sampler"))
        with mock.patch.object(es.subprocess, "run") as sub:
            thread.call_args.kwargs["target"]()
        self.assertEqual(sub.call_args.args[0][:4], ["sudo", "-n", "systemctl", "restart"])

    def test_the_unit_is_gated_by_the_saved_switch(self):
        unit = (REPO / "config" / "mpe-sampler.service").read_text()
        self.assertIn("ExecCondition=@MPE_MODULE_REPO@/scripts/engine-gate.sh sampler", unit)
        self.assertIn("Restart=on-failure", unit)

    def run_worker(self, returncode=None, raises=None):
        while es.take_failure():
            pass
        with mock.patch.object(es.threading, "Thread") as thread:
            es.stop_sampler()
        while es.take_failure():  # the unwritable test /run/mpe is its own report
            pass
        fake = mock.Mock(return_value=mock.Mock(returncode=returncode), side_effect=raises)
        with mock.patch.object(es.subprocess, "run", fake):
            thread.call_args.kwargs["target"]()

    def test_a_refused_or_failed_systemctl_is_reported_to_the_ui(self):
        self.run_worker(returncode=1)
        self.assertIn("exited 1", es.take_failure())
        self.assertIsNone(es.take_failure())

    def test_a_missing_sudo_is_reported_to_the_ui(self):
        self.run_worker(raises=OSError("no sudo"))
        self.assertIn("OSError", es.take_failure())

    def test_a_clean_switch_reports_nothing(self):
        self.run_worker(returncode=0)
        self.assertIsNone(es.take_failure())

    def test_a_saved_but_unpublished_switch_is_reported(self):
        while es.take_failure():
            pass
        with mock.patch.object(engine_switch, "publish", return_value=False), \
                mock.patch.object(es.threading, "Thread"):
            self.assertTrue(es.stop_sampler())
        self.assertIn("not updated", es.take_failure())

    def test_the_ui_toasts_a_reported_failure(self):
        self.publish(ROW_LUMI)
        b = self.browser()
        es._failures.append("sampler: systemctl exited 1")
        with mock.patch.object(b, "_toast") as toast:
            b._refresh_engine_slots(force=True)
        self.assertIn("exited 1", toast.call_args.args[0])

    def test_a_failed_save_stops_nothing(self):
        with mock.patch.object(engine_switch, "set_off", side_effect=OSError), \
                mock.patch.object(es.threading, "Thread") as thread:
            self.assertFalse(es.stop_sampler())
        thread.assert_not_called()


class StartSamplerChoice(unittest.TestCase):
    SCRIPT = REPO / "scripts" / "start-sampler.sh"

    def setUp(self):
        self.dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        fake = self.dir / "fluidsynth"
        fake.write_text(f'#!/bin/sh\nprintf "%s\\n" "$@" > "{self.dir}/argv"\n')
        fake.chmod(0o755)
        self.env_sf = self.dir / "env.sf2"
        self.env_sf.write_text("x")
        self.chosen = self.dir / "chosen.sf2"
        self.chosen.write_text("x")
        self.choice = self.dir / "choice"

    def run_script(self):
        env = {"PATH": f"{self.dir}{os.pathsep}{os.environ['PATH']}", "MPE_ENV_FILE": "",
               "MPE_SAMPLER_WIRE": "0", "HOME": str(self.dir), "MPE_SAMPLER": "1",
               "MPE_SAMPLER_SF2": str(self.env_sf), "MPE_SAMPLER_SF2_CHOICE": str(self.choice)}
        p = subprocess.run(["bash", str(self.SCRIPT)], env=env, capture_output=True, text=True, timeout=30)
        self.assertEqual(p.returncode, 0, p.stderr)
        argv = (self.dir / "argv").read_text().split()
        return argv[-1], p.stdout + p.stderr

    def test_no_choice_file_plays_the_env_soundfont(self):
        self.assertEqual(self.run_script()[0], str(self.env_sf))

    def test_a_readable_choice_beats_the_env_soundfont(self):
        self.choice.write_text(f"{self.chosen}\n")
        self.assertEqual(self.run_script()[0], str(self.chosen))

    def test_a_choice_without_a_trailing_newline_works(self):
        self.choice.write_text(str(self.chosen))
        self.assertEqual(self.run_script()[0], str(self.chosen))

    def test_a_missing_choice_falls_back_and_says_so(self):
        self.choice.write_text(f"{self.dir}/gone.sf2\n")
        played, out = self.run_script()
        self.assertEqual(played, str(self.env_sf))
        self.assertIn("falling back", out)

    def test_an_empty_choice_file_falls_back(self):
        self.choice.write_text("")
        self.assertEqual(self.run_script()[0], str(self.env_sf))

    def test_the_presets_second_line_does_not_change_the_font_played(self):
        self.choice.write_text(f"{self.chosen}\n8 24\n")
        self.assertEqual(self.run_script()[0], str(self.chosen))

    def test_the_ui_writes_what_the_script_reads(self):
        es.set_choice(self.chosen, self.choice)
        self.assertEqual(self.run_script()[0], str(self.chosen))




if __name__ == "__main__":
    unittest.main()
