"""tools/docs-capture renders the touch UI headless: one still end to end.

Runs the tool as the docs are regenerated (`capture.py --only rack`), in its
own process: the tool needs real pygame, and the other tests install a fake one
in this process. Skips where real pygame is not installed. The clip half needs
ffmpeg and is checked only where ffmpeg is on the PATH.
"""

from __future__ import annotations

import hashlib
import importlib.machinery
import json
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
CAPTURE = REPO / "tools" / "docs-capture" / "capture.py"
# Looked up on the path, not in sys.modules: other tests leave a fake pygame
# there (tests/fake_pygame.py), which has no spec and is not the real one.
HAS_PYGAME = importlib.machinery.PathFinder.find_spec("pygame") is not None


def png_size(path: Path) -> tuple[int, int]:
    head = path.read_bytes()[:24]
    assert head[:8] == b"\x89PNG\r\n\x1a\n", "not a PNG"
    return struct.unpack(">II", head[16:24])


def run_capture(out: Path, *names: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(CAPTURE), "--only", ",".join(names), "--out", str(out)],
        capture_output=True, text=True, timeout=300,
    )


@unittest.skipUnless(HAS_PYGAME, "real pygame not installed")
class DocsCaptureTests(unittest.TestCase):
    def setUp(self) -> None:
        self.out = Path(tempfile.mkdtemp(prefix="docs-capture-test-"))
        self.addCleanup(shutil.rmtree, self.out, ignore_errors=True)

    def test_renders_the_rack_still_at_screen_size(self) -> None:
        result = run_capture(self.out, "rack")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        still = self.out / "site/src/assets/screens/rack.png"
        self.assertEqual(png_size(still), (800, 480))

    def test_a_still_is_the_same_bytes_every_run(self) -> None:
        first = run_capture(self.out / "a", "scenes")
        second = run_capture(self.out / "b", "scenes")
        self.assertEqual(first.returncode, 0, first.stdout + first.stderr)
        self.assertEqual(second.returncode, 0, second.stdout + second.stderr)
        a, b = (self.out / d / "site/src/assets/screens/scenes.png" for d in ("a", "b"))
        self.assertEqual(a.read_bytes(), b.read_bytes())

    def test_a_marked_up_still_is_the_same_bytes_every_run(self) -> None:
        for run in ("a", "b"):
            result = run_capture(self.out / run, "top-bar")
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        a, b = (self.out / d / "site/src/assets/screens/top-bar.png" for d in ("a", "b"))
        self.assertEqual(a.read_bytes(), b.read_bytes())

    @unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg not installed")
    def test_a_clip_encodes_to_the_same_bytes_every_run(self) -> None:
        digests = []
        for run in ("a", "b"):
            result = run_capture(self.out / run, "load-a-patch")
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            clip = self.out / run / "site/public/walkthroughs/load-a-patch.mp4"
            poster = clip.with_suffix(".png")
            self.assertEqual(png_size(poster), (800, 480))
            digests.append(hashlib.sha256(clip.read_bytes()).hexdigest())
        self.assertEqual(digests[0], digests[1])


PLACE = """
import json, sys
sys.path.insert(0, sys.argv[1])
import pygame, touch
sizes, targets, bounds = json.loads(sys.argv[2])
rects = touch.place_labels([tuple(s) for s in sizes], [pygame.Rect(t) for t in targets], pygame.Rect(bounds))
print(json.dumps([list(r) for r in rects]))
"""


def place_labels(sizes, targets, bounds):
    """touch.place_labels in its own process (this one may hold the fake
    pygame), as [(x, y, w, h)]."""
    result = subprocess.run(
        [sys.executable, "-c", PLACE, str(CAPTURE.parent), json.dumps([sizes, targets, bounds])],
        capture_output=True, text=True, timeout=60,
    )
    if result.returncode != 0:
        raise AssertionError(result.stderr)
    return [tuple(r) for r in json.loads(result.stdout.strip().splitlines()[-1])]


def overlap(a, b) -> bool:
    return a[0] < b[0] + b[2] and b[0] < a[0] + a[2] and a[1] < b[1] + b[3] and b[1] < a[1] + a[3]


@unittest.skipUnless(HAS_PYGAME, "real pygame not installed")
class LabelPlacementTests(unittest.TestCase):
    """touch.place_labels: beside the element, never on one, in one row."""

    def test_a_row_of_elements_gets_one_row_of_labels_clear_of_them(self) -> None:
        targets = [(10, 10, 200, 40), (220, 14, 30, 30), (700, 12, 90, 36)]
        labels = place_labels([(20, 18)] * 3, targets, (0, 0, 800, 480))
        self.assertEqual(len({y for _x, y, _w, _h in labels}), 1)
        for label in labels:
            self.assertFalse(any(overlap(label, t) for t in targets))
        for (x, _y, w, _h), (tx, _ty, tw, _th) in zip(labels, targets):
            self.assertLessEqual(abs((x + w / 2) - (tx + tw / 2)), 1)

    def test_labels_crowded_together_are_spread_apart_and_kept_inside(self) -> None:
        targets = [(760, 10, 10, 30), (772, 10, 10, 30), (784, 10, 10, 30)]
        labels = place_labels([(20, 18)] * 3, targets, (0, 0, 800, 480))
        for i, (x, y, w, h) in enumerate(labels):
            self.assertTrue(0 <= x and x + w <= 800 and 0 <= y and y + h <= 480)
            self.assertFalse(any(overlap(labels[i], o) for o in labels[i + 1:]))

    def test_a_label_with_no_room_below_goes_above(self) -> None:
        (label,) = place_labels([(20, 18)], [(100, 450, 50, 28)], (0, 0, 800, 480))
        self.assertLess(label[1] + label[3], 450)


if __name__ == "__main__":
    unittest.main()
