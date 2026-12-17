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
from tests.test_fx_touch_ui import _B, _BrowserCase  # noqa: E402

LUMI_KEY = "LUMI Keys BLOCK:LUMI Keys BLOCK MIDI 1"
KEYS_KEY = "Keystation 61:Keystation 61 MIDI 1"
ROW_LUMI = {"key": LUMI_KEY, "name": "LUMI Keys BLOCK MIDI 1", "kind": "mpe", "target": "sampler", "bound": True}
ROW_KEYS = {"key": KEYS_KEY, "name": "Keystation 61 MIDI 1", "kind": "classic", "target": "surge", "bound": True}


REAL_RESTART = es.restart_sampler  # BarCase replaces the module's


def live(*rows, sampler=True):
    return routing.LiveDevices(sampler_enabled=sampler, devices=tuple(rows))


def sf(name="FluidR3_GM.sf2", fallback=False):
    return es.EffectiveSoundfont(Path("/x") / name, fallback)


def slots_for(info, lv, soundfont, hint=None, off=False):
    """`build_slots` over the two real providers, set as `refresh` would set them."""
    from patch_browser.engine_provider import SurgeProvider
    from patch_browser.sampler_provider import SamplerProvider

    surge = SurgeProvider(mock.Mock(), lambda patch: True)
    surge.session.loaded_patch_info = info
    sampler = SamplerProvider(mock.Mock())
    sampler.provisioned, sampler._sf, sampler.off = bool(lv.sampler_provisioned), soundfont, off
    return es.build_slots([surge, sampler], lv, hint)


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

    def test_a_controller_layered_over_surge_and_sampler_a_is_listed_for_a(self):
        layered = dict(ROW_LUMI, target="surge", targets=["surge", "sampler_a"])
        only_b = dict(ROW_KEYS, target="sampler_b", targets=["sampler_b"])
        self.assertEqual(es.sampler_controllers((layered, only_b)), ["LUMI"])

    def test_a_row_with_only_the_old_sampler_name_still_counts_as_a(self):
        self.assertEqual(es.sampler_controllers((dict(ROW_KEYS, target="sampler"),)), ["Keystation"])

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

    def test_surge_slot_names_its_controllers_after_the_category(self):
        lv = live(ROW_LUMI, ROW_KEYS)
        slot = es.surge_slot({"name": "Kick", "category": "Argitoth"}, None, lv)
        self.assertEqual((slot.subtitle, slot.controllers), ("Argitoth \u00b7 Keystation", "Keystation"))
        none = es.surge_slot({"name": "Kick", "category": "Argitoth"}, None, live(ROW_LUMI))
        self.assertEqual(none.subtitle, "Argitoth \u00b7 No controller")

    def test_a_recovery_hint_replaces_the_line_and_it_is_no_longer_a_controller_line(self):
        slot = es.surge_slot({"name": "Kick", "category": "A"}, "Reconnecting audio", live(ROW_KEYS))
        self.assertEqual((slot.subtitle, slot.controllers), ("Reconnecting audio", ""))

    def test_a_layered_controller_is_on_every_slot_it_plays(self):
        layered = dict(ROW_LUMI, target="surge", targets=["surge", "sampler_b"])
        self.assertEqual(es.sampler_controllers((layered,), es.SLOT_B), ["LUMI"])
        self.assertEqual(es.sampler_controllers((layered,), es.SLOT_A), [])
        self.assertEqual(es.slot_controllers((layered,), routing.TARGET_SURGE), ["LUMI"])

    def test_slots_with_the_sampler(self):
        built = slots_for({"name": "Kick", "category": "Argitoth"}, live(ROW_LUMI), sf())
        self.assertEqual([s.engine for s in built], ["surge", "sampler"])
        self.assertEqual((built[1].title, built[1].subtitle), ("FluidR3 GM", "LUMI"))
        self.assertEqual(built[1].controllers, "LUMI")

    def test_only_surge_without_the_sampler(self):
        built = slots_for({"name": "Kick", "category": "A"}, live(ROW_LUMI, sampler=False), sf())
        self.assertEqual([s.engine for s in built], ["surge"])

    def test_fallback_is_named(self):
        built = slots_for(None, live(), sf(fallback=True))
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
            mock.patch.object(es, "CHOICE_FILE_B", self.root / "choice-b"),
            mock.patch.object(engine_switch, "OFF_FILE", self.root / "engines-off"),
            mock.patch.object(sampler_fx, "fx_route_path", side_effect=lambda slot="sampler_a": self.root / f"sampler-fx-route{_B.get(slot, '')}.json"),
            mock.patch.object(sampler_fx, "fx_levels_path", side_effect=lambda slot="sampler_a": self.root / f"sampler-fx-levels{_B.get(slot, '')}.json"),
            mock.patch.object(sampler_fx, "voice_path", side_effect=lambda slot="sampler_a": self.root / f"sampler-voice{_B.get(slot, '')}.json"),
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
        self.assertEqual(texts["surge"], ("Kick", "Argitoth \u00b7 Keystation"))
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
        """The slots are tabs over one navigator (phase A); there is no modal."""
        self.publish(ROW_LUMI)
        b = self.browser()
        b._handle_browser_tap(self.center(b.engine_slot_rects["sampler"]))
        self.assertEqual(b.screen_state, Screen.BROWSER)
        self.assertEqual(b.active_engine, "sampler")

class ControllerLine(BarCase):
    """The controller line is the hit target that opens the routing sheet, on
    the active tab only; the rest of a tab still switches tabs."""

    def center(self, rect: Rect):
        return rect.x + rect.w // 2, rect.y + rect.h // 2

    def line(self, b, engine):
        return b._slot_controller_rect(engine)

    def test_every_slot_has_a_controller_line_inside_its_tab_below_the_title(self):
        self.publish(ROW_LUMI, ROW_KEYS)
        b = self.browser()
        for engine in ("surge", "sampler"):
            tab, line = b.engine_slot_rects[engine], self.line(b, engine)
            self.assertGreater(line.y, tab.y + 4, engine)
            self.assertLessEqual(line.bottom, tab.bottom)
            self.assertEqual((line.x, line.w), (tab.x, tab.w))

    def test_tapping_the_controller_line_of_the_active_tab_opens_the_sheet_over_the_browser(self):
        self.publish(ROW_LUMI, ROW_KEYS)
        for engine in ("surge", "sampler"):
            b = self.browser()
            b._set_active_engine(engine)
            b._handle_browser_tap(self.center(self.line(b, engine)))
            self.assertEqual(b.screen_state, Screen.MIDI_ROUTING_MODAL, engine)
            self.assertEqual(b.active_engine, engine)
            b._draw_midi_routing_modal()
            b._handle_midi_routing_modal_pointer_down(self.center(b._midi_routing_done_rect))
            b._handle_midi_routing_modal_pointer_up(self.center(b._midi_routing_done_rect))
            self.assertEqual(b.screen_state, Screen.BROWSER, "Done returns to where it opened")

    def test_tapping_the_controller_line_of_another_tab_switches_to_it_and_opens_nothing(self):
        self.publish(ROW_LUMI)
        b = self.browser()
        b._handle_browser_tap(self.center(self.line(b, "sampler")))
        self.assertEqual((b.screen_state, b.active_engine), (Screen.BROWSER, "sampler"))

    def test_tapping_elsewhere_on_the_active_tab_still_just_stays_on_the_tab(self):
        self.publish(ROW_LUMI)
        b = self.browser()
        tab = b.engine_slot_rects["surge"]
        b._handle_browser_tap((tab.x + tab.w // 2, tab.y + 3))
        self.assertEqual((b.screen_state, b.active_engine), (Screen.BROWSER, "surge"))

    def test_a_recovery_hint_means_the_line_is_not_a_button(self):
        self.publish(ROW_LUMI)
        b = self.browser()
        with mock.patch("patch_browser.usb_audio_recovery.status_subtitle", return_value="Reconnecting audio"):
            b._refresh_engine_slots(force=True)
            b._layout()
        b._handle_browser_tap(self.center(self.line(b, "surge")))
        self.assertEqual(b.screen_state, Screen.BROWSER)

    def test_a_patch_name_too_wide_for_its_tab_is_cut_with_an_ellipsis_not_to_its_first_word(self):
        self.publish(ROW_LUMI)
        b = self.browser()
        name = "Bass Ocarina Deluxe Edition Strings Plus Extra"
        b.loaded_patch_info = {"name": name, "category": "Bass", "path": "/p/x.fxp"}
        b._refresh_engine_slots(force=True)
        b._layout()
        seen = []
        real = b.font_md.render
        with mock.patch.object(b.font_md, "render", side_effect=lambda t, *a, **k: seen.append(t) or real(t, *a, **k)):
            b._draw_engine_slots()
        cut = [t for t in seen if t.startswith("Bass")]
        self.assertEqual(len(cut), 1, seen)
        self.assertTrue(cut[0].endswith("\u2026") and len(cut[0]) > len("Bass \u2026"), cut)
        self.assertLessEqual(b.font_md.size(cut[0])[0], b.engine_slot_rects["surge"].w)

    def test_the_line_is_drawn_on_every_tab(self):
        self.publish(ROW_LUMI, ROW_KEYS)
        b = self.browser()
        seen = []
        real = b.font_xs.render
        with mock.patch.object(b.font_xs, "render", side_effect=lambda t, *a, **k: seen.append(t) or real(t, *a, **k)):
            b._draw_engine_slots()
        self.assertTrue(any("Keystation" in t for t in seen), seen)
        self.assertTrue(any("LUMI" in t for t in seen), seen)


class SamplerOff(BarCase):
    def center(self, rect: Rect):
        return rect.x + rect.w // 2, rect.y + rect.h // 2

    def test_the_slot_label_is_off_when_off(self):
        built = slots_for(None, live(ROW_LUMI), sf(), off=True)
        self.assertEqual(built[1].title, "Off")
        self.assertEqual(built[1].subtitle, "LUMI")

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

    def test_the_settings_switch_stops_the_unit_and_relabels_the_slot(self):
        self.publish(ROW_LUMI)
        b = self.browser()
        with mock.patch.object(es, "stop_sampler", return_value=True) as stop, \
                mock.patch.object(es, "restart_sampler") as restart:
            b._toggle_engine("sampler")
        stop.assert_called_once()
        restart.assert_not_called()
        self.assertTrue(b.providers["sampler"].off)
        b._refresh_engine_slots(force=True)
        self.assertEqual(b._engine_slot_list[1].title, "Off")
        self.assertEqual(b.screen_state, Screen.BROWSER)
        self.assertFalse(self.choice.exists(), "Off must not persist anything")

    def test_the_switch_when_off_starts_the_unit_again_with_the_loader_toast(self):
        b = self.owner_off_as_the_router_publishes_it()
        with mock.patch.object(es, "restart_sampler", return_value=True) as restart:
            b._toggle_engine("sampler")
        restart.assert_called_once()
        self.assertFalse(b.providers["sampler"].off)
        self.assertTrue(b._loader_toast_active)
        self.assertTrue(b.toast_message.startswith("Loading "))

    def test_a_failed_stop_is_told_and_nothing_changes(self):
        self.publish(ROW_LUMI)
        b = self.browser()
        with mock.patch.object(es, "stop_sampler", return_value=False), mock.patch.object(b, "_toast") as toast:
            b._toggle_engine("sampler")
        self.assertFalse(b.providers["sampler"].off)
        toast.assert_called_once()

    def test_a_failed_start_is_told_and_it_stays_off(self):
        b = self.owner_off_as_the_router_publishes_it()
        with mock.patch.object(es, "restart_sampler", return_value=False), mock.patch.object(b, "_toast") as toast:
            b._toggle_engine("sampler")
        self.assertTrue(b.providers["sampler"].off)
        toast.assert_called_once()

    def test_the_row_sits_in_settings_beside_the_looper_and_is_hit_testable(self):
        self.publish(ROW_LUMI)
        b = self.browser()
        b._layout_settings_content()
        sampler_rect = b.engine_toggle_rects["sampler"]
        self.assertGreater(sampler_rect.h, 0)
        self.assertLess(sampler_rect.y, b.engine_toggle_rects["looper"].y)
        self.assertLess(b.engine_toggle_rects["looper"].y - (sampler_rect.y + sampler_rect.h), 2 * sampler_rect.h,
                        "next to the Looper switch, nothing between")
        b._open_settings_panel()
        rect = b._panel_local_to_screen(sampler_rect, scrolled=True)
        self.assertEqual(b._settings_hit_at(self.center(rect)), "engine:sampler")
        b._draw_settings_panel() if hasattr(b, "_draw_settings_panel") else None

    def test_a_unit_with_no_sampler_has_no_switch(self):
        self.publish(ROW_LUMI, sampler=False, provisioned=False)
        b = self.browser()
        b._layout_settings_content()
        self.assertEqual(list(b.engine_toggle_rects), ["looper"])

    def test_a_unit_that_has_no_sampler_still_has_no_slot(self):
        engine_switch.set_off("sampler", True)
        self.publish(ROW_LUMI, sampler=False, provisioned=False)
        self.assertEqual(self.browser().engine_slot_rects, {})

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
        self.assertTrue(b.providers["sampler"].off)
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
               "MPE_SAMPLER_WIRE": "0", "MPE_SAMPLER_READY_WAIT_S": "0", "HOME": str(self.dir), "MPE_SAMPLER": "1",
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






class NoWordsForTheDeletedPicker(unittest.TestCase):
    """Q7: the SoundFont pop-up picker and its grouping are gone; the text that
    explains the code does not send the next reader looking for them."""

    def read(self, *parts):
        return (Path(__file__).resolve().parents[1].joinpath(*parts)).read_text()

    def test_the_sampler_modules_and_script_do_not_mention_a_picker(self):
        for parts in (("patch_browser", "engine_slots.py"), ("patch_browser", "soundfont_presets.py"),
                      ("scripts", "start-sampler.sh")):
            with self.subTest(file=parts[-1]):
                self.assertNotIn("picker", self.read(*parts).lower())

    def test_the_docs_do_not_describe_the_grouping_or_pop_up_pickers(self):
        # The touch UI's user docs moved to the docs site (site/src/content/docs).
        pages = sorted((Path(__file__).resolve().parents[1] / "site" / "src" / "content" / "docs").rglob("*.md"))
        self.assertTrue(pages)
        for page in pages:
            with self.subTest(page=page.name):
                text = page.read_text()
                self.assertNotIn("pop-up picker", text)
                self.assertNotIn("Drum kits", text)

    def test_the_start_script_does_not_say_the_sound_stays_dry(self):
        self.assertNotIn("stays dry", self.read("scripts", "start-sampler.sh"))


if __name__ == "__main__":
    unittest.main()
