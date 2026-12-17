"""No card or row flashes pressed while a finger swipes, on any scrollable screen.

A press inside a scroll container is drawn only after PRESS_DELAY_S with no
scroll (Android's prepressed state, iOS delaysContentTouches; touch_press.py).
Android applies that to every scroll container, whether or not its content
overflows right now, so a short list gets it too. The owner still saw cards flash
(2026-12-16), so this drives one swipe through every scrollable area that holds
pressable cards or rows and fails for any that shows a highlight before the scroll
takes over. The clock is injected, never slept.

A swipe: finger down on a pressable item, a few small moves that pass the
scroll threshold inside PRESS_DELAY_S, then a longer drag and the lift. At each
step the area must show no highlight, and none afterwards either.
"""

from __future__ import annotations

import unittest
from unittest import mock

from tests.fake_pygame import install_fake_pygame

install_fake_pygame()

from patch_browser import touch_browser_input as tbi  # noqa: E402
from patch_browser.geometry import Rect  # noqa: E402
from patch_browser.rack_home import VIEW_PATCH, scene_tile_rect  # noqa: E402
from patch_browser.touch_ui_constants import PRESS_DELAY_S, SCROLL_DRAG_THRESHOLD_PX  # noqa: E402
from patch_browser.touch_ui_enums import Screen  # noqa: E402
from tests.test_rack_scenes_apply import SceneCase  # noqa: E402
from tests.test_settings_text_fits import _Sweep  # noqa: E402

T0 = 100.0
# Moves of a swipe that starts at once: each frame (16 ms) the finger goes 4 px
# further, so the scroll threshold (10 px) is passed at 48 ms, inside the delay.
SWIPE = ((0.016, -4), (0.032, -8), (0.048, -12), (0.064, -30))
OBSERVE = (0.0, 0.016, 0.032, 0.048, 0.064, PRESS_DELAY_S + 0.01, 0.25, 0.6)


class _Clock:
    def __init__(self) -> None:
        self.t = T0

    def __call__(self) -> float:
        return self.t


def _event(kind, pos):
    pygame = tbi.pygame  # the one the browser module holds (a suite run may have swapped fakes)
    if kind == "down":
        return pygame.event.Event(pygame.MOUSEBUTTONDOWN, {"pos": pos, "button": 1})
    if kind == "up":
        return pygame.event.Event(pygame.MOUSEBUTTONUP, {"pos": pos, "button": 1})
    return pygame.event.Event(pygame.MOUSEMOTION, {"pos": pos, "rel": (0, 0), "buttons": (1, 0, 0)})


def _centre(rect: Rect) -> tuple[int, int]:
    return rect.x + rect.w // 2, rect.y + rect.h // 2


class _SwipeCase:
    """Mixin: swipes a pressable item and reports what the area would draw pressed."""

    def presses(self, b):
        """Every press state the browser has, to inject the clock into."""
        yield b._touch_press
        for owner in (b.nav_list, b._looper_list, b._context_action_sheet):
            yield owner._press

    def shown(self, b) -> list[str]:
        """Highlights an area would draw right now (the shared states)."""
        return [str(p.pressed_id) for p in self.presses(b) if p.pressed_id is not None]

    def scan(self, rect: Rect, b, step: int = 6):
        """The first point in *rect* where a finger down starts a press (any area)."""
        for y in range(rect.y + 2, rect.bottom - 2, step):
            for x in range(rect.x + 2, rect.right - 2, step):
                b._handle_event(_event("down", (x, y)))
                started = [p for p in self.presses(b) if p.active_id is not None]
                # Lift as a drag, never a tap: probing must not press anything.
                b._handle_event(_event("move", (x, y + 40)))
                b._handle_event(_event("up", (x, y + 40)))
                self.reset(b)
                if started:
                    return x, y
        return None

    def reset(self, b):
        """Nothing held, nothing coasting, between probes."""
        for press in self.presses(b):
            press.cancel()
        for scroll in (b._settings_content_scroll, b._theme_colors_scroll, b._context_action_sheet.scroll):
            scroll.stop_momentum()
        b.nav_list.stop_momentum()

    def swipe(self, b, pos, shown=None):
        """Drive the swipe; return [(seconds, what was shown)] for every observation."""
        clock = self.clock
        shown = shown or (lambda: self.shown(b))
        seen = []

        def observe(t):
            clock.t = T0 + t
            seen.append((t, shown()))

        clock.t = T0
        b._handle_event(_event("down", pos))
        observe(0.0)
        for t, dy in SWIPE:
            clock.t = T0 + t
            b._handle_event(_event("move", (pos[0], pos[1] + dy)))
            observe(t)
        for t in OBSERVE[5:]:
            observe(t)
        clock.t = T0 + 0.6
        b._handle_event(_event("up", (pos[0], pos[1] - 30)))
        observe(0.62)
        observe(0.9)
        return seen

    def assert_never_shown(self, name, seen):
        flashed = [(t, s) for t, s in seen if s]
        self.assertEqual(flashed, [], f"{name}: highlight drawn during a swipe: {flashed}")

    def arm(self, b):
        self.clock = _Clock()
        for press in self.presses(b):
            press.clock = self.clock


class SettingsAreas(_Sweep, _SwipeCase):
    """The settings panel and its sub-views, each with and without overflow."""

    def swipe_settings(self, b, name):
        self.arm(b)
        viewport = b._settings_scroll_viewport_screen()
        pos = self.scan(viewport, b)
        self.assertIsNotNone(pos, f"{name}: no pressable card found")
        self.assert_never_shown(name, self.swipe(b, pos))

    def test_root_that_scrolls(self):
        b = self.browser()
        self.open_view(b, "root")
        self.assertGreater(b._settings_content_scroll._max_scroll_pixels(), 0)
        self.swipe_settings(b, "settings root")

    def test_software_with_every_card(self):
        from tests.test_update_ui import _status

        self.put("status.json", _status())
        b = self.browser()
        self.open_view(b, "software")
        self.swipe_settings(b, "software")

    def test_a_settings_view_whose_content_fits(self):
        from tests.test_update_ui import _status

        self.put("status.json", _status())
        b = self.browser()
        self.open_view(b, "software")
        b._settings_content_scroll.content_height = 0  # everything fits: nothing to scroll
        self.assertEqual(b._settings_content_scroll._max_scroll_pixels(), 0)
        self.swipe_settings(b, "software that fits")

    def test_audio(self):
        b = self.browser()
        self.open_view(b, "audio")
        self.swipe_settings(b, "audio")


class ListAreas(SceneCase, _SwipeCase):
    def test_patch_list_that_scrolls(self):
        b = self.browser()
        b.screen_state = Screen.BROWSER
        b.home_view = VIEW_PATCH
        b._layout()
        b.nav_list.set_items([f"Patch {i}" for i in range(60)])
        self.arm(b)
        self.assertGreater(b.nav_list._max_scroll_pixels(), 0)
        pos = (b.nav_list.rect.x + 20, b.nav_list.rect.y + b.nav_list.row_height // 2)
        self.assert_never_shown("patch list", self.swipe(b, pos))

    def test_patch_list_that_fits(self):
        b = self.browser()
        b.screen_state = Screen.BROWSER
        b.home_view = VIEW_PATCH
        b._layout()
        b.nav_list.set_items(["Patch 1", "Patch 2"])
        self.arm(b)
        self.assertEqual(b.nav_list._max_scroll_pixels(), 0)
        pos = (b.nav_list.rect.x + 20, b.nav_list.rect.y + b.nav_list.row_height // 2)
        self.assert_never_shown("short patch list", self.swipe(b, pos))

    def test_looper_list(self):
        b = self.browser()
        for items in ([f"Song {i}" for i in range(40)], ["Song 1", "Song 2"]):
            b._looper_list.rect = Rect(20, 100, 240, 300)
            b._looper_list.set_items(items)
            self.arm(b)
            pos = (b._looper_list.rect.x + 20, b._looper_list.rect.y + 20)
            b._looper_list_down_pos = None
            seen = self.swipe_list(b, b._looper_list, pos)
            self.assert_never_shown(f"looper list of {len(items)}", seen)

    def swipe_list(self, b, lst, pos):
        """A bare ScrollList: the browser routes looper taps by screen, so drive it directly."""
        clock = self.clock
        seen = []
        clock.t = T0
        lst.pointer_down(pos)
        seen.append((0.0, [str(lst._press.pressed_id)] if lst._press.pressed_id is not None else []))
        for t, dy in SWIPE:
            clock.t = T0 + t
            lst.pointer_move((pos[0], pos[1] + dy))
            seen.append((t, [str(lst._press.pressed_id)] if lst._press.pressed_id is not None else []))
        for t in OBSERVE[5:]:
            clock.t = T0 + t
            seen.append((t, [str(lst._press.pressed_id)] if lst._press.pressed_id is not None else []))
        lst.pointer_up((pos[0], pos[1] - 30))
        return seen

    def test_scenes_screen(self):
        b = self.browser(3)
        for n in range(2):
            b.scene_store.put(self.scene())
        b._open_scenes_screen()
        b._draw_scenes_screen()
        self.arm(b)
        pos = _centre(scene_tile_rect(0, b._scenes_viewport(), b._scenes_scroll.scroll_pixels))
        drawn = []
        real = b._draw_scene_tile

        def record(rect, kind, scene, pressed, *a, **k):
            drawn.append(bool(pressed))
            return real(rect, kind, scene, pressed, *a, **k)

        def shown():
            drawn.clear()
            b._draw_scenes_screen()
            return ["a scene tile drawn pressed"] if any(drawn) else []

        with mock.patch.object(b, "_draw_scene_tile", side_effect=record):
            self.assert_never_shown("scenes", self.swipe(b, pos, shown=shown))

    def test_context_menu_sheet(self):
        from patch_browser.touch_browser_context import ContextTarget

        b = self.browser(3)
        b._open_context_menu(ContextTarget(kind="scene", category="s1", folder_name="One"), return_screen=Screen.SCENES)
        self.arm(b)
        sheet = b._context_action_sheet
        pos = self.scan(sheet.scroll_viewport, b)
        self.assertIsNotNone(pos)
        self.assert_never_shown("context sheet", self.swipe(b, pos))


class ModalAreas(_Sweep, _SwipeCase):
    def test_wifi_list(self):
        from patch_browser.wifi_manager import WifiNetwork

        b = self.browser()
        with mock.patch.object(type(b), "_start_wifi_scan"):
            b._open_wifi_modal()
        for count in (2, 30):
            b._wifi_busy = False
            b._wifi_networks = [WifiNetwork(ssid=f"Net {i}", signal=60, secured=True, in_use=False, saved=False)
                                for i in range(count)]
            b._draw_wifi_modal()
            self.arm(b)
            pos = self.scan(b._wifi_scroll.viewport, b)
            self.assertIsNotNone(pos, f"wifi {count}")
            self.assert_never_shown(f"wifi list of {count}", self.swipe(b, pos))

    def test_theme_colours(self):
        b = self.browser()
        b._open_theme_modal()
        b._open_theme_color_palette()
        b._draw_theme_modal()
        self.arm(b)
        pos = self.scan(b._theme_colors_scroll.viewport, b)
        self.assertIsNotNone(pos)
        self.assert_never_shown("theme colours", self.swipe(b, pos))

    def test_midi_sync_options(self):
        b = self.browser()
        b._open_midi_sync_modal()
        b._draw_midi_sync_modal()
        self.arm(b)
        pos = self.scan(b._midi_sync_scroll_vp, b)
        self.assertIsNotNone(pos)
        self.assert_never_shown("midi sync", self.swipe(b, pos))

    def test_surge_buffer_options(self):
        b = self.browser()
        b._open_surge_buffer_modal()
        b._draw_surge_buffer_modal()
        self.arm(b)
        pos = self.scan(b._surge_buffer_scroll_vp, b)
        self.assertIsNotNone(pos)
        self.assert_never_shown("surge buffer", self.swipe(b, pos))


if __name__ == "__main__":
    unittest.main()
