"""tools/docs-capture renders the touch UI headless: one still end to end.

Runs the tool as the docs are regenerated (`capture.py --only rack`), in its
own process: the tool needs real pygame, and the other tests install a fake one
in this process. Skips where real pygame is not installed. The clip half needs
ffmpeg and is checked only where ffmpeg is on the PATH.
"""

from __future__ import annotations

import hashlib
import importlib.machinery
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


if __name__ == "__main__":
    unittest.main()
