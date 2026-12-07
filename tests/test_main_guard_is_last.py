"""A test module's ``if __name__ == "__main__":`` block must come last.

``python tests/test_x.py`` calls ``unittest.main()`` when it reaches that
block, so any class defined after it is never collected by a direct run.
Discovery still finds it, which is why nobody notices.
"""

from __future__ import annotations

import ast
import unittest
from pathlib import Path

TESTS = Path(__file__).resolve().parent

#: Files that already had code after the guard when this check was added.
#: Remove a name once its guard is moved; do not add new ones.
KNOWN = frozenset(
    {
        "test_apc_grid.py",
        "test_audio_engine.py",
        "test_audio_settings_pending.py",
        "test_detect_audio_device.py",
        "test_detect_jack_device.py",
        "test_docs_do_not_claim_authority.py",
        "test_engine_provider.py",
        "test_jack_period_ladder.py",
        "test_loop_alignment_analysis.py",
        "test_loop_model.py",
        "test_looper_session.py",
        "test_looper_songs.py",
        "test_looper_timing.py",
        "test_midi_clock.py",
        "test_midi_device.py",
        "test_midi_router.py",
        "test_multiclip_workflow.py",
        "test_patch_tab_bar.py",
        "test_periodic_loop_lint.py",
        "test_rack_add_remove.py",
        "test_restart_bench.py",
        "test_sampler_controls.py",
        "test_sampler_expression.py",
        "test_sampler_font_swap.py",
        "test_scene_row_mapping.py",
        "test_soundfont_catalog.py",
        "test_soundfont_presets.py",
        "test_systemd_units.py",
        "test_touch_calibration.py",
        "test_track_gesture.py",
    }
)


def _is_main_guard(node: ast.stmt) -> bool:
    return (
        isinstance(node, ast.If)
        and isinstance(node.test, ast.Compare)
        and isinstance(node.test.left, ast.Name)
        and node.test.left.id == "__name__"
    )


def code_after_main_guard(source: str) -> bool:
    body = ast.parse(source).body
    return any(_is_main_guard(n) for n in body[:-1])


class MainGuardIsLast(unittest.TestCase):
    def test_no_test_module_defines_code_after_its_main_guard(self) -> None:
        late = sorted(
            p.name
            for p in TESTS.glob("test_*.py")
            if p.name not in KNOWN and code_after_main_guard(p.read_text(encoding="utf-8"))
        )
        self.assertEqual(late, [], "move the __main__ block to the end of these files")

    def test_known_files_still_need_fixing(self) -> None:
        fixed = sorted(n for n in KNOWN if not code_after_main_guard((TESTS / n).read_text(encoding="utf-8")))
        self.assertEqual(fixed, [], "these are fixed now; remove them from KNOWN")

    def test_the_check_sees_a_class_after_the_guard(self) -> None:
        self.assertTrue(code_after_main_guard('if __name__ == "__main__":\n    pass\nclass A: pass\n'))
        self.assertFalse(code_after_main_guard('class A: pass\nif __name__ == "__main__":\n    pass\n'))


if __name__ == "__main__":
    unittest.main()
