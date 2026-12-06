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
