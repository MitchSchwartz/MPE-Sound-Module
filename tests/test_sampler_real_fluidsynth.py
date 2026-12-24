"""The font commands against the real FluidSynth.

The other font-swap tests use a stand-in, and the stand-in once accepted a command
the engine refuses (`load <font> 0 0`): every font change in Sampler A restarted the
engine, and the tests were green. Skipped where FluidSynth or a font isn't
installed, except in the CI step that installs both (MPE_REQUIRE_FLUIDSYNTH=1).
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

from patch_browser import engine_slots, sampler_fonts

FONTS = [
    Path("/usr/share/sounds/sf2/TimGM6mb.sf2"),
    Path("/usr/share/sounds/sf2/FluidR3_GM.sf2"),
]


class RealFluidSynthTests(unittest.TestCase):
    def setUp(self) -> None:
        font = next((f for f in FONTS if f.is_file()), None)
        if shutil.which("fluidsynth") is None or font is None:
            if os.environ.get("MPE_REQUIRE_FLUIDSYNTH") == "1":
                self.fail("this run must install fluidsynth and a SoundFont for this test")
            self.skipTest("fluidsynth or a SoundFont is not installed")
        self.font = font
        self.dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        # Two names for one file: the engine loads by name, so they are two fonts.
        self.a, self.b = self.dir / "a.sf2", self.dir / "b.sf2"
        self.a.symlink_to(font)
        self.b.symlink_to(font)

    def start(self, *args: str) -> engine_slots._Shell:
        """The engine as `start-sampler.sh` runs it (a FIFO on stdin, output in a
        log), without a sound card or MIDI."""
        fifo, log = self.dir / "cmd", self.dir / "log"
        os.mkfifo(fifo)
        fd = os.open(fifo, os.O_RDWR)
        self.addCleanup(os.close, fd)
        output = self.enterContext(open(log, "wb"))
        engine = subprocess.Popen(
            ["fluidsynth", "-a", "file", "-o", "audio.file.name=/dev/null", "-m", "", *args],
            stdin=fd,
            stdout=output,
            stderr=subprocess.STDOUT,
        )
        self.addCleanup(engine.wait)
        self.addCleanup(engine.kill)
        shell = engine_slots._Shell(fd, log)
        self.log = log
        shell.run("fonts", 20)  # the shell answers once the engine is up
        return shell

    def test_a_font_loads_at_offset_zero_and_at_the_bank_offset(self) -> None:
        shell = self.start(str(self.font))
        self.assertGreater(shell.load(self.a, 0), 1)
        self.assertGreater(shell.load(self.b, sampler_fonts.B_BANK_OFFSET), 2)
        self.assertIn("bankofs=0", self.log.read_text())
        self.assertIn(f"bankofs={sampler_fonts.B_BANK_OFFSET}", self.log.read_text())

    def test_a_loaded_font_can_be_unloaded(self) -> None:
        shell = self.start(str(self.font))
        shell.unload(1)
        font_id = shell.load(self.a, 0)
        self.assertEqual(shell.font_ids(), {str(self.font.resolve()): font_id})

    def test_the_start_config_loads(self) -> None:
        plan = sampler_fonts.FontPlan(((self.a, 0), (self.font, sampler_fonts.B_BANK_OFFSET)))
        sampler_fonts.write_plan(plan, self.dir)
        self.start("-f", str(self.dir / sampler_fonts.CONFIG_NAME), str(self.a))
        deadline = time.monotonic() + 10
        wanted = f"bankofs={sampler_fonts.B_BANK_OFFSET}"
        while wanted not in self.log.read_text() and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertIn(wanted, self.log.read_text())


if __name__ == "__main__":
    unittest.main()
