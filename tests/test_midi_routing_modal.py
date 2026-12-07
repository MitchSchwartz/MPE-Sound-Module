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

from patch_browser import engine_slots as es  # noqa: E402
from patch_browser import midi_routing as routing  # noqa: E402
from tests.sf2_builder import make_sf2  # noqa: E402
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
        self.assertEqual(browser._midi_routing_selected, {LUMI_KEY: ("surge",), KEYS_KEY: ("sampler_a",)})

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
        self.assertEqual(browser._midi_routing_selected[LUMI_KEY], ("sampler_a",))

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
        self.assertEqual(browser._midi_routing_selected[LUMI_KEY], ("surge",))


class ModalSlots(ModalCase):
    """One segment per slot (Surge, A, B), a Layer switch at the end of each row."""

    def setUp(self):
        super().setUp()
        self.font = make_sf2(self.root / "b.sf2", [(0, 0, "Strings")])

    def fill_b(self):
        es.set_choice(self.font, slot=es.SLOT_B)

    def targets(self, browser, key):
        return sorted(t for k, t, _r in browser._midi_routing_segment_rects if k == key)

    def layer_rect(self, browser, key):
        return next(r for k, r in browser._midi_routing_layer_rects if k == key)

    def touch(self, path, browser, pos):
        """A real down/up through the event handler, not the modal methods."""
        import pygame

        if path == "pygame":
            browser._handle_event(pygame.event.Event(pygame.MOUSEBUTTONDOWN, {"pos": pos, "button": 1}))
            browser._handle_event(pygame.event.Event(pygame.MOUSEBUTTONUP, {"pos": pos, "button": 1}))
            return
        browser._evdev_touch_queue.put(("down", pos))
        browser._drain_evdev_touch_queue()
        browser._evdev_touch_queue.put(("up", pos))
        browser._drain_evdev_touch_queue()

    def test_each_row_has_surge_smp_a_and_smp_b_when_b_has_a_preset(self):
        self.fill_b()
        self.publish(ROW_LUMI)
        browser = self.open_modal()
        self.assertEqual(self.targets(browser, LUMI_KEY), ["sampler_a", "sampler_b", "surge"])
        texts = self.texts(browser)
        for label in ("Surge", "A", "B"):
            self.assertIn(label, texts)

    def test_b_is_disabled_while_empty_with_its_own_note(self):
        self.publish(ROW_LUMI)
        browser = self.open_modal()
        self.assertEqual(self.targets(browser, LUMI_KEY), ["sampler_a", "surge"])
        self.assertIn("B", self.texts(browser), "drawn, but not tappable")
        self.assertIn(routing.SAMPLER_B_EMPTY_NOTE, self.texts(browser))
        a = self.segment(browser, LUMI_KEY, "sampler_a")
        pos = (a.right + 6 + a.w // 2, a.centery)  # where the empty B is drawn
        self.assertIsNone(browser._midi_routing_modal_hit_at(pos))

    def test_with_the_sampler_off_only_surge_is_tappable_and_the_off_note_shows(self):
        self.fill_b()
        self.publish(ROW_LUMI, sampler_enabled=False)
        browser = self.open_modal()
        self.assertEqual(self.targets(browser, LUMI_KEY), ["surge"])
        self.assertIn(routing.SAMPLER_OFF_NOTE, self.texts(browser))

    def test_layer_off_is_the_default_and_a_tap_moves_the_controller(self):
        self.fill_b()
        self.publish(ROW_LUMI)  # on surge
        browser = self.open_modal()
        self.tap(browser, _center(self.segment(browser, LUMI_KEY, "sampler_b")))
        self.assertEqual(routing.load_routes(self.store), {LUMI_KEY: ("sampler_b",)})
        browser._draw_midi_routing_modal()
        self.tap(browser, _center(self.segment(browser, LUMI_KEY, "sampler_a")))
        self.assertEqual(routing.load_routes(self.store), {LUMI_KEY: ("sampler_a",)})
        self.assertEqual(routing.load_multi(self.store), {})

    def test_there_is_no_one_mix_control_any_more(self):
        self.fill_b()
        self.publish(ROW_LUMI)
        browser = self.open_modal()
        texts = self.texts(browser)
        self.assertNotIn("One", texts)
        self.assertNotIn("Mix", texts)
        self.assertFalse(hasattr(browser, "_midi_routing_mode_rects"))
        self.assertIn("Layer", texts)

    def test_the_layer_switch_is_at_the_rows_right_end_and_a_44_px_target(self):
        self.fill_b()
        self.publish(ROW_LUMI)
        browser = self.open_modal()
        layer = self.layer_rect(browser, LUMI_KEY)
        segments = [r for _k, _t, r in browser._midi_routing_segment_rects]
        self.assertGreaterEqual(layer.w, 44)
        self.assertGreaterEqual(layer.h, 44)
        self.assertTrue(all(r.right <= layer.x for r in segments), "after the three slot buttons")
        self.assertLessEqual(layer.right, browser.width)
        self.assertEqual(browser._midi_routing_modal_hit_at(_center(layer)), f"layer:{LUMI_KEY}")

    def test_the_layer_switch_persists_and_keeps_the_route(self):
        self.fill_b()
        self.publish(ROW_LUMI)
        browser = self.open_modal()
        self.tap(browser, _center(self.layer_rect(browser, LUMI_KEY)))
        self.assertEqual(routing.load_multi(self.store), {LUMI_KEY: True})
        self.assertEqual(routing.load_routes(self.store), {LUMI_KEY: ("surge",)}, "the route is kept")
        reopened = self.open_modal()
        self.assertEqual(reopened._midi_routing_multi, {LUMI_KEY: True})
        self.tap(reopened, _center(self.layer_rect(reopened, LUMI_KEY)))
        self.assertEqual(routing.load_multi(self.store), {})

    def test_the_first_tap_on_the_switch_works_on_both_input_paths(self):
        self.fill_b()
        for path in ("pygame", "evdev"):
            with self.subTest(path=path):
                self.store.unlink(missing_ok=True)
                self.publish(ROW_LUMI)
                browser = self.open_modal()
                browser._draw_browser = lambda: None
                self.touch(path, browser, _center(self.layer_rect(browser, LUMI_KEY)))
                self.assertEqual(routing.load_multi(self.store), {LUMI_KEY: True})

    def test_layer_off_with_two_ticked_keeps_the_first_in_slot_order(self):
        self.fill_b()
        self.publish(dict(ROW_LUMI, target="surge", targets=["sampler_a", "sampler_b"]))
        routing.set_route(LUMI_KEY, ["sampler_b", "sampler_a"], self.store, multi=True)
        browser = self.open_modal()
        self.tap(browser, _center(self.layer_rect(browser, LUMI_KEY)))
        self.assertEqual(routing.load_routes(self.store), {LUMI_KEY: ("sampler_a",)})
        self.assertEqual(routing.load_multi(self.store), {})
        browser._draw_midi_routing_modal()
        self.assertEqual(browser._midi_routing_selected[LUMI_KEY], ("sampler_a",))

    def test_layer_off_with_surge_and_a_ticked_keeps_surge(self):
        self.fill_b()
        self.publish(ROW_LUMI)
        routing.set_route(LUMI_KEY, ["surge", "sampler_a"], self.store, multi=True)
        browser = self.open_modal()
        self.tap(browser, _center(self.layer_rect(browser, LUMI_KEY)))
        self.assertEqual(routing.load_routes(self.store), {LUMI_KEY: ("surge",)})

    def test_layer_off_does_not_keep_a_slot_that_cannot_play(self):
        # B is empty: ticked there it is silent, so Surge is the one kept.
        self.publish(dict(ROW_LUMI, target="surge", targets=["surge", "sampler_b"]))
        routing.set_route(LUMI_KEY, ["sampler_b", "surge"], self.store, multi=True)
        browser = self.open_modal()
        self.tap(browser, _center(self.layer_rect(browser, LUMI_KEY)))
        self.assertEqual(routing.load_routes(self.store), {LUMI_KEY: ("surge",)})

    def test_layer_off_skips_a_first_slot_that_cannot_play_for_the_next_that_can(self):
        """A emptied from the Rack is first in slot order but silent: Layer off
        keeps B, the first ticked slot that can play, not A."""
        self.fill_b()
        patcher = mock.patch.object(es, "CHOICE_FILE", self.root / "choice-a")  # A's file: this test's own
        patcher.start()
        self.addCleanup(patcher.stop)
        es._write_choice_text(f"{es.A_EMPTY}\n", es.SLOT_A)
        self.publish(dict(ROW_LUMI, target="sampler_a", targets=["sampler_a", "sampler_b"]))
        routing.set_route(LUMI_KEY, ["sampler_a", "sampler_b"], self.store, multi=True)
        browser = self.open_modal()
        self.assertTrue(browser._midi_routing_a_empty)
        self.tap(browser, _center(self.layer_rect(browser, LUMI_KEY)))
        self.assertEqual(routing.load_routes(self.store), {LUMI_KEY: ("sampler_b",)})

    def test_checkboxes_are_drawn_only_while_layer_is_on(self):
        self.fill_b()
        self.publish(dict(ROW_LUMI, targets=["surge", "sampler_a"]), dict(ROW_KEYS, target="sampler_a"))
        routing.set_route(LUMI_KEY, ["surge", "sampler_a"], self.store, multi=True)
        browser = self.open_modal()
        boxes = []
        real = browser._draw_midi_routing_segment

        def spy(rect, label, **kw):
            boxes.append((label, kw.get("checkbox")))
            return real(rect, label, **kw)

        with mock.patch.object(browser, "_draw_midi_routing_segment", side_effect=spy):
            browser._draw_midi_routing_modal()
        self.assertEqual(boxes[:3], [("Surge", True), ("A", True), ("B", False)])
        self.assertEqual({c for _l, c in boxes[3:]}, {None}, "the Layer-off row has no checkboxes")

    def test_with_layer_on_taps_tick_and_untick(self):
        self.fill_b()
        self.publish(ROW_LUMI)
        routing.set_route(LUMI_KEY, "surge", self.store, multi=True)
        browser = self.open_modal()
        self.tap(browser, _center(self.segment(browser, LUMI_KEY, "sampler_a")))
        self.assertEqual(routing.load_routes(self.store), {LUMI_KEY: ("surge", "sampler_a")})
        browser._draw_midi_routing_modal()
        self.tap(browser, _center(self.segment(browser, LUMI_KEY, "sampler_b")))
        self.assertEqual(routing.load_routes(self.store), {LUMI_KEY: ("surge", "sampler_a", "sampler_b")})
        browser._draw_midi_routing_modal()
        self.tap(browser, _center(self.segment(browser, LUMI_KEY, "surge")))
        self.assertEqual(routing.load_routes(self.store), {LUMI_KEY: ("sampler_a", "sampler_b")})
        self.assertEqual(routing.load_multi(self.store), {LUMI_KEY: True})

    def test_with_layer_on_the_last_slot_can_be_unticked(self):
        self.publish(ROW_LUMI)
        routing.set_route(LUMI_KEY, "surge", self.store, multi=True)
        browser = self.open_modal()
        self.tap(browser, _center(self.segment(browser, LUMI_KEY, "surge")))
        self.assertEqual(routing.load_routes(self.store), {LUMI_KEY: ()})
        self.assertEqual(routing.load_multi(self.store), {LUMI_KEY: True})
        browser._draw_midi_routing_modal()
        self.assertEqual(browser._midi_routing_selected[LUMI_KEY], ())
        self.assertEqual(browser.toast_message, "")

    def test_unticking_surge_may_leave_only_a_slot_that_cannot_play(self):
        # Sampler B is empty: ticked there, it plays nothing. Silence is allowed.
        self.publish(dict(ROW_LUMI, target="surge", targets=["surge", "sampler_b"]))
        routing.set_route(LUMI_KEY, ["surge", "sampler_b"], self.store, multi=True)
        browser = self.open_modal()
        self.tap(browser, _center(self.segment(browser, LUMI_KEY, "surge")))
        self.assertEqual(routing.load_routes(self.store), {LUMI_KEY: ("sampler_b",)})

    def test_unticking_surge_with_the_sampler_off_is_allowed(self):
        self.publish(dict(ROW_LUMI, target="surge", targets=["surge", "sampler_a"]),
                     sampler_enabled=False)
        routing.set_route(LUMI_KEY, ["surge", "sampler_a"], self.store, multi=True)
        browser = self.open_modal()
        self.tap(browser, _center(self.segment(browser, LUMI_KEY, "surge")))
        self.assertEqual(routing.load_routes(self.store), {LUMI_KEY: ("sampler_a",)})

    def test_an_unassigned_row_draws_with_nothing_selected(self):
        self.publish(dict(ROW_LUMI, target=None, targets=[]))
        routing.set_route(LUMI_KEY, (), self.store, multi=True)
        browser = self.open_modal()
        drawn = []
        real = browser._draw_midi_routing_segment

        def spy(rect, label, **kw):
            drawn.append((label, kw.get("selected"), kw.get("checkbox")))
            return real(rect, label, **kw)

        with mock.patch.object(browser, "_draw_midi_routing_segment", side_effect=spy):
            browser._draw_midi_routing_modal()
        self.assertEqual(drawn, [("Surge", False, False), ("A", False, False), ("B", False, False)])

    def test_layer_off_on_an_unassigned_row_keeps_it_unassigned_until_a_tap(self):
        self.publish(dict(ROW_LUMI, target=None, targets=[]))
        routing.set_route(LUMI_KEY, (), self.store, multi=True)
        browser = self.open_modal()
        self.tap(browser, _center(self.layer_rect(browser, LUMI_KEY)))
        self.assertEqual(routing.load_multi(self.store), {})
        self.assertEqual(routing.load_routes(self.store), {LUMI_KEY: ()})
        browser._draw_midi_routing_modal()
        self.assertEqual(browser._midi_routing_selected[LUMI_KEY], ())
        self.tap(browser, _center(self.segment(browser, LUMI_KEY, "sampler_a")))
        self.assertEqual(routing.load_routes(self.store), {LUMI_KEY: ("sampler_a",)})

    def test_layer_on_from_unassigned_is_allowed(self):
        self.publish(dict(ROW_LUMI, target=None, targets=[]))
        routing.set_route(LUMI_KEY, (), self.store)
        browser = self.open_modal()
        self.tap(browser, _center(self.layer_rect(browser, LUMI_KEY)))
        self.assertEqual(routing.load_multi(self.store), {LUMI_KEY: True})
        self.assertEqual(routing.load_routes(self.store), {LUMI_KEY: ()})
        browser._draw_midi_routing_modal()
        self.tap(browser, _center(self.segment(browser, LUMI_KEY, "surge")))
        self.assertEqual(routing.load_routes(self.store), {LUMI_KEY: ("surge",)})

    def test_a_live_row_that_plays_two_slots_shows_both_ticked(self):
        self.fill_b()
        self.publish(dict(ROW_LUMI, target="surge", targets=["surge", "sampler_b"]))
        browser = self.open_modal()
        self.assertEqual(browser._midi_routing_selected[LUMI_KEY], ("surge", "sampler_b"))

    def test_with_layer_off_a_tap_on_a_layered_controller_collapses_it_to_that_slot(self):
        self.fill_b()
        self.publish(dict(ROW_LUMI, target="surge", targets=["surge", "sampler_b"]))
        browser = self.open_modal()
        self.tap(browser, _center(self.segment(browser, LUMI_KEY, "surge")))
        self.assertEqual(routing.load_routes(self.store), {LUMI_KEY: ("surge",)})

    def test_every_control_is_at_least_40_px_with_four_controllers(self):
        self.fill_b()
        rows = [dict(ROW_LUMI, key=f"Dev {i}:Dev {i} MIDI 1", name=f"Dev {i} MIDI 1") for i in range(4)]
        self.publish(*rows)
        browser = self.open_modal()
        rects = [r for _k, _t, r in browser._midi_routing_segment_rects] + [r for _k, r in browser._midi_routing_layer_rects]
        self.assertEqual(len(browser._midi_routing_layer_rects), 4)
        for rect in rects:
            self.assertGreaterEqual(rect.h, 40)
            self.assertGreaterEqual(rect.w, 40)
            self.assertLessEqual(rect.right, browser.width)
            self.assertLessEqual(rect.bottom, browser.height)
        row_rects = [r for _k, _t, r in browser._midi_routing_segment_rects if _t == "surge"]
        self.assertEqual(len({r.y for r in row_rects}), 4)

    def test_a_long_device_name_is_ellipsized_not_overlapping_the_slots(self):
        self.fill_b()
        self.publish(dict(ROW_LUMI, name="An Extremely Long Controller Name " * 3))
        browser = self.open_modal()
        self.assertEqual(len(browser._midi_routing_segment_rects), 3)
        segs = [r for _k, _t, r in browser._midi_routing_segment_rects]
        layer = self.layer_rect(browser, LUMI_KEY)
        self.assertTrue(all(a.right <= b.x for a, b in zip(segs, segs[1:])))
        self.assertLessEqual(segs[-1].right, layer.x)


class ModalOrigin(ModalCase):
    def test_from_settings_done_returns_to_settings(self):
        self.publish(ROW_LUMI)
        browser = self._make_browser(fx_enabled=False)
        browser._open_midi_routing_modal()
        browser._draw_midi_routing_modal()
        self.tap(browser, _center(browser._midi_routing_done_rect))
        self.assertEqual(browser.screen_state, Screen.SETTINGS)

    def test_from_the_browser_done_returns_to_the_browser(self):
        self.publish(ROW_LUMI)
        browser = self._make_browser(fx_enabled=False)
        browser._open_midi_routing_modal(from_browser=True)
        browser._draw_midi_routing_modal()
        self.assertEqual(browser.screen_state, Screen.MIDI_ROUTING_MODAL)
        self.tap(browser, _center(browser._midi_routing_done_rect))
        self.assertEqual(browser.screen_state, Screen.BROWSER)

    def test_backdrop_dismiss_goes_back_to_where_it_came_from(self):
        self.publish(ROW_LUMI)
        browser = self._make_browser(fx_enabled=False)
        browser._open_midi_routing_modal(from_browser=True)
        browser._dismiss_modal_from_backdrop()
        self.assertEqual(browser.screen_state, Screen.BROWSER)

    def test_opened_from_the_browser_it_is_drawn_over_the_browser_not_settings(self):
        self.publish(ROW_LUMI)
        browser = self._make_browser(fx_enabled=False)
        browser.left_nav_collapsed = True  # the fake pygame cannot draw the nav icon
        browser._layout()
        browser._open_midi_routing_modal(from_browser=True)
        with mock.patch.object(browser, "_draw_settings") as settings, \
                mock.patch.object(browser, "_draw_browser", wraps=browser._draw_browser) as drawn:
            browser._draw()
        settings.assert_not_called()
        drawn.assert_called()

    def test_opened_from_settings_it_is_still_drawn_over_settings(self):
        self.publish(ROW_LUMI)
        browser = self._make_browser(fx_enabled=False)
        browser.left_nav_collapsed = True
        browser._layout()
        browser._open_midi_routing_modal()
        with mock.patch.object(browser, "_draw_settings", wraps=browser._draw_settings) as settings:
            browser._draw()
        settings.assert_called()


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
