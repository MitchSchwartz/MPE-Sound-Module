"""scripts/scan-breath-presets.py: the read-only report the breath detector's
constants and acceptance check are taken from (which presets, parse time, the
bank 0 twin of each, CC 2 routed elsewhere)."""

from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tests.sf2_builder import cc_source, make_sf2_with_mods, mod

REPO = Path(__file__).resolve().parents[1]
SCRIPT = REPO / "scripts" / "scan-breath-presets.py"


class Scan(unittest.TestCase):
    def run_scan(self, *paths):
        return subprocess.run([sys.executable, str(SCRIPT), *map(str, paths)], cwd=REPO,
                              capture_output=True, text=True)

    def test_it_reports_breath_presets_twins_other_destinations_and_time(self):
        with tempfile.TemporaryDirectory() as d:
            font = make_sf2_with_mods(Path(d) / "x.sf2", [
                {"bank": 0, "program": 73, "name": "Flute"},
                {"bank": 17, "program": 73, "name": "Flute Expr.", "inst_mods": [mod(cc_source(2), 48)]},
                {"bank": 0, "program": 9, "name": "Panner", "inst_mods": [mod(cc_source(2), 17)]},
            ])
            got = self.run_scan(font)
        self.assertEqual(got.returncode, 0, got.stderr)
        out = got.stdout
        self.assertIn("presets: 3", out)
        self.assertIn("breath presets: 1", out)
        self.assertIn("17:73", out)
        self.assertIn("twin 0:73", out)
        self.assertIn("cc2 elsewhere: 1", out)
        self.assertIn("0:9", out)
        self.assertRegex(out, r"parse: [0-9.]+ ms")

    def test_a_file_that_is_not_a_soundfont_is_said_so(self):
        with tempfile.TemporaryDirectory() as d:
            junk = Path(d) / "junk.sf2"
            junk.write_bytes(b"x")
            got = self.run_scan(junk)
        self.assertEqual(got.returncode, 0)
        self.assertIn("not a SoundFont", got.stdout)


if __name__ == "__main__":
    unittest.main()
