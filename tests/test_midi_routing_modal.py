"""The MIDI routing menu on the touch screen: rows, taps, the settings entry.

What it writes is `patch_browser.midi_routing`'s saved routes; what it lists is
what the router daemon published. Neither decision is made here.
"""

from __future__ import annotations

import json
import unittest
from unittest import mock

from tests.fake_pygame import install_fake_pygame

install_fake_pygame()

from patch_browser import midi_routing as routing  # noqa: E402
from patch_browser.geometry import Rect  # noqa: E402
from patch_browser.touch_ui_enums import Screen  # noqa: E402
from tests.test_fx_touch_ui import _BrowserCase  # noqa: E402

LUMI_KEY = "LUMI Keys BLOCK:LUMI Keys BLOCK MIDI 1"
KEYS_KEY = "Keystation 61:Keystation 61 MIDI 1"

def _center(rect: Rect) -> tuple[int, int]:
    return rect.x + rect.w // 2, rect.y + rect.h // 2


def _live(*rows, sampler_enabled=True, sampler_provisioned=True):
    return {"sampler_enabled": sampler_enabled, "sampler_provisioned": sampler_provisioned, "devices": list(rows)}


ROW_LUMI = {"key": LUMI_KEY, "name": "LUMI Keys BLOCK MIDI 1", "kind": "mpe",
            "target": "surge", "bound": True}
ROW_KEYS = {"key": KEYS_KEY, "name": "Keystation 61 MIDI 1", "kind": "classic",
            "target": "sampler", "bound": True}


class ModalCase(_BrowserCase):
    def setUp(self):
        super().setUp()
        self.store = self.root / "routing.json"
        self.live = self.root / "midi-devices.state"
        for p in (
            mock.patch.object(routing, "ROUTING_FILE", self.store),
            mock.patch.object(routing, "LIVE_DEVICES_FILE", self.live),
        ):
            p.start()
            self.addCleanup(p.stop)

    def publish(self, *rows, sampler_enabled=True, sampler_provisioned=True):
        self.live.write_text(json.dumps(_live(*rows, sampler_enabled=sampler_enabled,
                                              sampler_provisioned=sampler_provisioned)))

    def open_modal(self):
        browser = self._make_browser(fx_enabled=False)
        browser._open_midi_routing_modal()
        browser._draw_midi_routing_modal()
        return browser

    def tap(self, browser, pos):
        browser._handle_midi_routing_modal_pointer_down(pos)
        browser._handle_midi_routing_modal_pointer_up(pos)

    def segment(self, browser, key, target):
        return next(seg for k, t, seg in browser._midi_routing_segment_rects if (k, t) == (key, target))

    def texts(self, browser):
        seen = []
        real = browser.font_md.render

        def spy(text, *a, **k):
            seen.append(text)
            return real(text, *a, **k)

        with mock.patch.object(browser.font_md, "render", side_effect=spy), \
                mock.patch.object(browser.font_sm, "render", side_effect=lambda t, *a, **k: seen.append(t) or real(t, *a, **k)):
            browser._draw_midi_routing_modal()
        return seen


class ModalRows(ModalCase):
    def test_opens_on_its_own_screen_state(self):
        self.publish(ROW_LUMI)
        browser = self.open_modal()
        self.assertEqual(browser.screen_state, Screen.MIDI_ROUTING_MODAL)

    def test_one_row_per_connected_device_with_name_and_kind(self):
        self.publish(ROW_LUMI, ROW_KEYS)
        browser = self.open_modal()
        texts = self.texts(browser)
        for expected in ("MIDI routing", "LUMI Keys BLOCK MIDI 1", "Keystation 61 MIDI 1"):
            self.assertIn(expected, texts)
        self.assertTrue(any("MPE" in t for t in texts))
        self.assertTrue(any("Classic" in t for t in texts))
        keys = [k for k, _t, _r in browser._midi_routing_segment_rects]
        self.assertEqual(sorted(set(keys)), sorted([LUMI_KEY, KEYS_KEY]))

    def test_each_row_has_a_surge_and_a_sampler_segment(self):
        self.publish(ROW_LUMI, ROW_KEYS)
        browser = self.open_modal()
        pairs = sorted((k, t) for k, t, _r in browser._midi_routing_segment_rects)
        self.assertEqual(pairs, sorted([
            (LUMI_KEY, "surge"), (LUMI_KEY, "sampler_a"),
            (KEYS_KEY, "surge"), (KEYS_KEY, "sampler_a"),
        ]))

    def test_the_current_target_is_what_the_row_shows(self):
        self.publish(ROW_LUMI, ROW_KEYS)
        browser = self.open_modal()
        self.assertEqual(browser._midi_routing_selected, {LUMI_KEY: "surge", KEYS_KEY: "sampler_a"})

    def test_empty_state(self):
        self.publish()
        browser = self.open_modal()
        self.assertIn("No MIDI controllers connected", self.texts(browser))
        self.assertEqual(browser._midi_routing_segment_rects, [])

    def test_no_live_file_at_all_is_the_empty_state_not_a_crash(self):
        browser = self.open_modal()
        self.assertIn("No MIDI controllers connected", self.texts(browser))

    def test_it_fits_the_screen_with_several_devices(self):
        rows = [dict(ROW_LUMI, key=f"Dev {i}:Dev {i} MIDI 1", name=f"Dev {i} MIDI 1") for i in range(4)]
        self.publish(*rows)
        browser = self.open_modal()
        for _k, _t, rect in browser._midi_routing_segment_rects:
            self.assertGreaterEqual(rect.y, 0)
            self.assertLessEqual(rect.bottom, browser.height)


class ModalTaps(ModalCase):
    def test_hit_testing_finds_the_segment(self):
        self.publish(ROW_LUMI, ROW_KEYS)
        browser = self.open_modal()
        pos = _center(self.segment(browser, LUMI_KEY, "sampler_a"))
        self.assertEqual(browser._midi_routing_modal_hit_at(pos), f"route:{LUMI_KEY}:sampler_a")

    def test_a_tap_on_sampler_writes_the_store(self):
        self.publish(ROW_LUMI)
        browser = self.open_modal()
        self.tap(browser, _center(self.segment(browser, LUMI_KEY, "sampler_a")))
        self.assertEqual(routing.load_routes(self.store), {LUMI_KEY: ("sampler_a",)})

    def test_a_tap_on_surge_writes_the_store(self):
        self.publish(ROW_KEYS)
        browser = self.open_modal()
        self.tap(browser, _center(self.segment(browser, KEYS_KEY, "surge")))
        self.assertEqual(routing.load_routes(self.store), {KEYS_KEY: ("surge",)})

    def test_the_row_follows_the_tap_without_waiting_for_the_daemon(self):
        self.publish(ROW_LUMI)
        browser = self.open_modal()
        self.tap(browser, _center(self.segment(browser, LUMI_KEY, "sampler_a")))
        browser._draw_midi_routing_modal()
        self.assertEqual(browser._midi_routing_selected[LUMI_KEY], "sampler_a")

    def test_tapping_the_target_a_row_already_has_writes_nothing(self):
        self.publish(ROW_LUMI)
        browser = self.open_modal()
        self.tap(browser, _center(self.segment(browser, LUMI_KEY, "surge")))
        self.assertFalse(self.store.exists())

    def test_a_drag_is_not_a_tap(self):
        self.publish(ROW_LUMI)
        browser = self.open_modal()
        start = _center(self.segment(browser, LUMI_KEY, "sampler_a"))
        browser._handle_midi_routing_modal_pointer_down(start)
        browser._handle_midi_routing_modal_pointer_up((start[0] + 80, start[1] + 80))
        self.assertFalse(self.store.exists())

    def test_a_tap_outside_every_control_writes_nothing(self):
        self.publish(ROW_LUMI)
        browser = self.open_modal()
        self.tap(browser, (1, 1))
        self.assertFalse(self.store.exists())

    def test_done_closes_back_to_settings(self):
        self.publish(ROW_LUMI)
        browser = self.open_modal()
        self.tap(browser, _center(browser._midi_routing_done_rect))
        self.assertEqual(browser.screen_state, Screen.SETTINGS)

    def test_backdrop_dismiss_is_registered(self):
        self.assertIn(Screen.MIDI_ROUTING_MODAL, type(self._make_browser(fx_enabled=False))._BACKDROP_DISMISS_SCREENS)

    def test_a_failed_write_is_told_not_swallowed(self):
        self.publish(ROW_LUMI)
        browser = self.open_modal()
        with mock.patch.object(routing, "set_route", side_effect=OSError("read-only")):
            self.tap(browser, _center(self.segment(browser, LUMI_KEY, "sampler_a")))
        self.assertIn("routing", browser.toast_message.lower())
        self.assertEqual(browser._midi_routing_selected[LUMI_KEY], "surge")


class ModalSamplerOff(ModalCase):
    def test_rows_are_shown_with_one_short_reason(self):
        self.publish(ROW_LUMI, sampler_enabled=False)
        browser = self.open_modal()
        texts = self.texts(browser)
        self.assertIn("LUMI Keys BLOCK MIDI 1", texts)
        self.assertIn(routing.SAMPLER_OFF_NOTE, texts)
        self.assertLessEqual(len(routing.SAMPLER_OFF_NOTE), 60)

    def test_a_unit_without_a_sampler_says_so_instead_of_blaming_a_switch(self):
        self.publish(ROW_LUMI, sampler_enabled=False, sampler_provisioned=False)
        texts = self.texts(self.open_modal())
        self.assertIn(routing.SAMPLER_ABSENT_NOTE, texts)
        self.assertNotIn(routing.SAMPLER_OFF_NOTE, texts)

    def test_the_sampler_segment_is_not_tappable(self):
        self.publish(ROW_LUMI, sampler_enabled=False)
        browser = self.open_modal()
        self.assertEqual([t for k, t, _r in browser._midi_routing_segment_rects], ["surge"])
        self.assertIsNone(browser._midi_routing_modal_hit_at((browser.width - 5, 5)))
        self.tap(browser, (browser.width // 2, browser.height // 2))
        self.assertFalse(self.store.exists())

    def test_no_note_when_the_sampler_is_on(self):
        self.publish(ROW_LUMI)
        browser = self.open_modal()
        self.assertNotIn(routing.SAMPLER_OFF_NOTE, self.texts(browser))


class SettingsEntry(ModalCase):
    def test_the_row_is_in_system_settings_and_hit_testable(self):
        browser = self._make_browser(fx_enabled=False)
        browser._open_settings_panel()
        browser._settings_slide = 1.0
        browser._sync_settings_scroll_viewport()
        self.assertGreater(browser.midi_routing_row_rect.h, 0)
        screen_rect = browser._panel_local_to_screen(browser.midi_routing_row_rect, scrolled=True)
        self.assertEqual(browser._settings_hit_at(_center(screen_rect)), "midi_routing")

    def test_executing_the_hit_opens_the_modal(self):
        self.publish(ROW_LUMI)
        browser = self._make_browser(fx_enabled=False)
        browser._open_settings_panel()
        browser._execute_settings_hit("midi_routing", (0, 0))
        self.assertEqual(browser.screen_state, Screen.MIDI_ROUTING_MODAL)

    def test_the_row_is_absent_in_the_audio_drill(self):
        browser = self._make_browser(fx_enabled=False)
        browser._open_settings_panel()
        browser._settings_view = "audio"
        browser._layout_settings_content()
        self.assertEqual(browser.midi_routing_row_rect.h, 0)

    def test_settings_and_modal_draw_do_not_raise(self):
        self.publish(ROW_LUMI, ROW_KEYS)
        browser = self._make_browser(fx_enabled=False)
        browser.left_nav_collapsed = True
        browser._layout()
        browser._open_settings_panel()
        browser._settings_slide = 1.0
        browser._draw()
        browser._open_midi_routing_modal()
        browser._draw()



if __name__ == "__main__":
    unittest.main()
