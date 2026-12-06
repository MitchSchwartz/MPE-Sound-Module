"""The Quick Select name prompt (new subfolder, rename folder) draws its keyboard."""

from __future__ import annotations

import unittest

from tests.fake_pygame import install_fake_pygame

install_fake_pygame()

from patch_browser.context_menu import ContextTarget  # noqa: E402
from tests.test_rack_home import _RackCase  # noqa: E402
from patch_browser.touch_ui_enums import Screen  # noqa: E402


class NamePromptDraw(_RackCase):
    SWITCH = "0"

    def test_the_prompt_draws_with_its_keyboard_for_both_kinds(self):
        for kind in ("qa_new", "qa_rename"):
            with self.subTest(kind=kind):
                b = self.make()
                b._context_target = ContextTarget(kind="folder", folder_name="Pads")
                b._open_name_prompt(kind)
                self.assertEqual(b.screen_state, Screen.NAME_PROMPT)
                self.assertTrue(b._name_prompt_keyboard.keys)
                b._draw_name_prompt()


if __name__ == "__main__":
    unittest.main()
