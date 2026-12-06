"""Small UI fixes: layouts that overlapped, labels, and touch-target sizes."""

from __future__ import annotations

from tests.fake_pygame import install_fake_pygame

install_fake_pygame()

from patch_browser.geometry import Rect  # noqa: E402
from tests.test_rack_home import _RackCase  # noqa: E402


def overlap(a: Rect, b: Rect) -> bool:
    return a.x < b.right and b.x < a.right and a.y < b.bottom and b.y < a.bottom


class LooperSongsPane(_RackCase):
    def laid_out(self, view):
        b = self.make()
        b._browse_left_pane_mode = "looper"
        b._looper_pane_view = view
        b._layout_looper_pane(pane=Rect(0, 70, 550, 400))
        return b

    def test_back_title_and_hint_do_not_overlap_and_back_is_a_40px_target(self):
        for view in ("save_list", "load_list"):
            with self.subTest(view=view):
                b = self.laid_out(view)
                back = b._looper_back_btn
                self.assertGreaterEqual(back.h, 40)
                tx, ty = b._looper_title_pos
                title = Rect(tx, ty, 90, 18)
                hint = Rect(back.x, b._looper_hint_y, 200, 18)
                self.assertFalse(overlap(back, title), "title drawn over Back")
                self.assertFalse(overlap(back, hint), "hint drawn over Back")
                self.assertFalse(overlap(title, hint))
                self.assertGreaterEqual(b._looper_list.rect.y, hint.bottom)


class _TallFont:
    """A font with the heights the 800x480 panel's real fonts have."""

    def __init__(self, height):
        self.h = height

    def get_height(self):
        return self.h

    def get_linesize(self):
        return self.h + 2

    def size(self, text):
        return (len(text) * 9, self.h)

    def render(self, text, *_a, **_k):
        from unittest import mock

        surf = mock.MagicMock()
        surf.get_width.return_value = len(text) * 9
        surf.get_height.return_value = self.h
        surf.get_size.return_value = (len(text) * 9, self.h)
        return surf


class BrightnessModal(_RackCase):
    def test_reset_and_done_are_both_fully_visible_and_at_least_40px(self):
        b = self.make()
        b.font_md, b.font_sm = _TallFont(27), _TallFont(22)
        b._open_brightness_modal()
        b._draw_brightness_modal()
        done = b._brightness_modal_cancel_rect
        rects = [r for r, _p in b._brightness_modal_preset_rects]
        self.assertEqual(len(rects), 5, "four presets and Reset")
        for rect in rects + [done]:
            self.assertGreaterEqual(rect.h, 40)
            self.assertGreaterEqual(rect.y, 0)
            self.assertLessEqual(rect.bottom, b.height)
            self.assertFalse(overlap(rect, done) and rect is not done, "a preset runs under Done")
        slider = b._brightness_modal_slider_rect
        self.assertFalse(overlap(slider, done))


class SlotNames(_RackCase):
    def test_the_slot_menu_title_keeps_the_slot_letter_upper_case(self):
        from patch_browser import engine_slots as es

        b = self.make()
        b._engine_slot_list = [
            es.Slot("sampler", es.SAMPLER_LABELS[es.SLOT_A], "Piano", "Piano"),
            es.Slot("sampler_b", es.SAMPLER_LABELS[es.SLOT_B], "Empty", "Empty"),
        ]
        self.assertEqual(b._slot_menu_title("sampler"), "Sampler A")
        self.assertEqual(b._slot_menu_title("sampler_b"), "Sampler B")


class FilterPaneStaysOnThePatchScreen(_RackCase):
    def test_leaving_the_patch_screen_closes_the_filter_pane_and_the_rack_never_shows_it(self):
        b = self.make()
        b._show_patch_view()
        self.assertTrue(b._browse_carousel_active(), "the carousel is the Patch screen's layout")
        b._open_browse_filter()
        self.assertEqual(b._browse_carousel.stop, "filter")
        pane = b.browse_filter_rect
        self.assertGreater(pane.w, 0, "the pane is open on the Patch screen")
        b._handle_browser_tap((b.rack_back_btn.centerx, b.rack_back_btn.centery))
        self.assertEqual(b.home_view, "rack")
        self.assertEqual(b._browse_carousel.stop, "home")
        b._draw()  # the Rack draws without the pane
        self.assertFalse(b._browse_carousel.stop == "filter")
        # No taps: a tap where the pane was does not reach it.
        b._handle_browser_tap((pane.x + 20, pane.y + 20))
        self.assertNotEqual(b._browse_carousel.stop, "filter")
        # Back on the Patch screen it may be closed.
        b._show_patch_view()
        self.assertEqual(b._browse_carousel.stop, "home")


class KeyboardKeys(_RackCase):
    """Every on-screen keyboard has keys of at least 40 px, and the modal around
    it still fits the 480 px screen with its buttons clear of the keys."""

    def tall(self, b):
        b.font_md, b.font_sm = _TallFont(27), _TallFont(22)

    def check(self, b, kb, buttons):
        keys = [r for r, _l in kb.keys] + [kb.backspace_rect, kb.space_rect]
        self.assertGreater(len(keys), 20)
        for rect in keys:
            self.assertGreaterEqual(rect.h, 40)
            self.assertLessEqual(rect.bottom, b.height)
            for button in buttons:
                self.assertFalse(overlap(rect, button), (rect, button))

    def test_the_looper_song_name_prompt(self):
        b = self.make()
        self.tall(b)
        b._open_looper_name_prompt()
        b._draw_looper_name_modal()
        self.check(b, b._name_entry_keyboard, [b._name_entry_cancel, b._name_entry_ok])
        self.assertLessEqual(b._name_entry_panel.bottom, b.height)

    def test_the_wifi_password_prompt(self):
        b = self.make()
        self.tall(b)
        b._wifi_selected_ssid = "Studio"
        b._wifi_password_prompt = True
        b._draw_wifi_password_modal()
        self.check(b, b._wifi_keyboard, [b._wifi_password_back_rect, b._wifi_password_connect_rect])

    def test_the_quick_select_name_prompt(self):
        from patch_browser.context_menu import ContextTarget

        b = self.make()
        self.tall(b)
        b._context_target = ContextTarget(kind="qa_folder", category="Quick Access", folder_name="Leads")
        b._open_name_prompt("qa_new")
        panel = b._name_prompt_panel
        self.check(b, b._name_prompt_keyboard, [b._name_prompt_cancel, b._name_prompt_ok])
        self.assertGreaterEqual(panel.y, 0)
        self.assertLessEqual(panel.bottom, b.height)
        for rect, _l in b._name_prompt_keyboard.keys:
            self.assertTrue(panel.x <= rect.x and rect.right <= panel.right and rect.y >= b._name_prompt_field.bottom)
