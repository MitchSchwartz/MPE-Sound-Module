"""The engine's font plan (`patch_browser.sampler_fonts`) and the ready marker
`scripts/start-sampler.sh` writes from it."""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
from pathlib import Path

from tests.fake_pygame import install_fake_pygame

install_fake_pygame()

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from patch_browser import engine_slots as es  # noqa: E402
from patch_browser import sampler_fonts as sf  # noqa: E402
from tests.sf2_builder import make_sf2  # noqa: E402

FONT_A = [(0, 0, "Grand Piano"), (0, 24, "Nylon Guitar"), (128, 0, "Standard Kit")]
FONT_B = [(0, 0, "Strings"), (8, 24, "Steel Guitar"), (128, 0, "Power Kit")]


class FontPlan(unittest.TestCase):
    def setUp(self):
        self.dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.a = make_sf2(self.dir / "a.sf2", FONT_A)
        self.b = make_sf2(self.dir / "b b.sf2", FONT_B)

    def test_b_refusal_names_what_the_plan_would_refuse(self):
        junk = self.dir / "junk.sf2"
        junk.write_bytes(b"not a font")
        high = make_sf2(self.dir / "high.sf2", [(0, 0, "x"), (4096, 0, "y")])
        self.assertIsNone(sf.b_refusal(self.a, self.b))
        self.assertIsNone(sf.b_refusal(self.a, self.a), "A's own file is always fine")
        self.assertIn("readable", sf.b_refusal(self.a, junk))
        self.assertIn("4096", sf.b_refusal(self.a, high))
        self.assertEqual(sf.plan_fonts(self.a, high).fonts, ((self.a, 0),))

    def test_a_alone_is_offset_zero(self):
        self.assertEqual(sf.plan_fonts(self.a, None).fonts, ((self.a, 0),))

    def test_a_different_b_loads_after_a_at_4096(self):
        plan = sf.plan_fonts(self.a, self.b)
        self.assertEqual(plan.fonts, ((self.a, 0), (self.b, 4096)))
        self.assertEqual(plan.extra, ((self.b, 4096),))

    def test_the_same_font_in_both_slots_is_loaded_once_at_zero(self):
        link = self.dir / "link.sf2"
        link.symlink_to(self.a)
        for other in (self.a, link):
            self.assertEqual(sf.plan_fonts(self.a, other).fonts, ((self.a, 0),))

    def test_after_the_slots_swapped_fonts_each_distinct_font_loads_once(self):
        """A and B picked each other's loaded font with no restart; the next
        real restart plans from the choices alone."""
        swapped = sf.plan_fonts(self.b, self.a)
        self.assertEqual(swapped.fonts, ((self.b, 0), (self.a, 4096)))
        both_a = sf.plan_fonts(self.a, self.a)
        self.assertEqual(both_a.fonts, ((self.a, 0),))

    def test_a_font_with_a_bank_at_4096_or_above_is_refused_as_b(self):
        high = make_sf2(self.dir / "high.sf2", [(0, 0, "Low"), (4096, 0, "High")])
        plan = sf.plan_fonts(self.a, high)
        self.assertEqual(plan.fonts, ((self.a, 0),))
        self.assertIn("silent", plan.notes[0])
        edge = make_sf2(self.dir / "edge.sf2", [(4095, 0, "Top")])
        self.assertEqual(sf.plan_fonts(self.a, edge).fonts[1], (edge, 4096))

    def test_a_file_that_is_not_a_soundfont_is_refused_as_b(self):
        junk = self.dir / "junk.sf2"
        junk.write_text("x")
        plan = sf.plan_fonts(self.a, junk)
        self.assertEqual((plan.fonts, len(plan.notes)), (((self.a, 0),), 1))

    def test_the_config_loads_a_symlink_with_no_space_in_its_path(self):
        run = self.dir / "run"
        run.mkdir()
        sf.write_plan(sf.plan_fonts(self.a, self.b), run)
        cfg = (run / sf.CONFIG_NAME).read_text()
        link = Path(cfg.split()[1])
        self.assertEqual(cfg.split()[0::2], ["load", "1"])
        self.assertEqual(cfg.split()[3], "4096")
        self.assertNotIn(" ", str(link))
        self.assertEqual(link.resolve(), self.b.resolve())
        self.assertEqual((run / sf.MARKER_NAME).read_text(), f"{self.a}\n{self.b}\t4096\n")

    def test_the_links_a_running_engines_swaps_made_are_cleared_at_the_next_start(self):
        with tempfile.TemporaryDirectory() as d:
            run = Path(d)
            (run / "sampler-swap-ab12cd34.sf2").symlink_to(self.a)
            sf.write_plan(sf.plan_fonts(self.a, None), run)
            self.assertEqual(list(run.glob("sampler-swap-*")), [])

    def test_a_plan_with_no_extra_font_leaves_no_config_and_clears_the_last_one(self):
        run = self.dir / "run"
        run.mkdir()
        sf.write_plan(sf.plan_fonts(self.a, self.b), run)
        sf.write_plan(sf.plan_fonts(self.a, None), run)
        self.assertFalse((run / sf.CONFIG_NAME).exists())
        self.assertEqual(list(run.glob(f"{sf.LINK_STEM}.*")), [])
        self.assertEqual((run / sf.MARKER_NAME).read_text(), f"{self.a}\n")


class StartSamplerFonts(unittest.TestCase):
    SCRIPT = REPO / "scripts" / "start-sampler.sh"
    READY_RE = "loaded SoundFont has ID"

    def setUp(self):
        self.dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.run = self.dir / "run"
        self.run.mkdir()
        self.fake = self.dir / "fluidsynth"
        self.fake.write_text(
            "#!/bin/sh\n"
            f'printf "%s\\n" "$@" > "{self.dir}/argv"\n'
            'cfg=""; prev=""\n'
            'for a in "$@"; do [ "$prev" = "-f" ] && cfg="$a"; prev="$a"; done\n'
            f'touch "{self.dir}/started"\n'
            '[ -n "$FAKE_DELAY" ] && sleep "$FAKE_DELAY"\n'
            'if [ -n "$cfg" ] && [ -z "$FAKE_NOLOAD" ]; then n=0\n'
            '  while read -r line; do n=$((n+1)); echo "loaded SoundFont has ID $n"; done < "$cfg"\n'
            "fi\n"
        )
        self.fake.chmod(0o755)
        jack = self.dir / "jack_lsp"
        jack.write_text("#!/bin/sh\necho mpe-sampler:left\n")
        jack.chmod(0o755)
        self.a = self.dir / "a.sf2"
        self.a.write_text("sf2")
        self.b = make_sf2(self.dir / "b b.sf2", FONT_B)
        self.choice_b = self.dir / "choice-b"
        self.marker = self.dir / "ready"

    def env(self, **extra):
        env = {"PATH": f"{self.dir}{os.pathsep}{os.environ['PATH']}", "MPE_ENV_FILE": "",
               "MPE_SAMPLER_WIRE": "0", "MPE_SAMPLER_READY_WAIT_S": "6", "HOME": str(self.dir),
               "MPE_SAMPLER": "1", "MPE_SAMPLER_SF2": str(self.a), "MPE_RUN_DIR": str(self.run),
               "MPE_SAMPLER_SF2_CHOICE": str(self.dir / "none"), "MPE_SAMPLER_READY_FILE": str(self.marker),
               "MPE_SAMPLER_B_SF2_CHOICE": str(self.choice_b)}
        env.update(extra)
        return env

    def start(self, **extra):
        p = subprocess.run(["bash", str(self.SCRIPT)], env=self.env(**extra), capture_output=True,
                           text=True, timeout=30)
        self.assertEqual(p.returncode, 0, p.stderr)
        return p

    def wait_marker(self, seconds=8.0):
        import time
        deadline = time.monotonic() + seconds
        while not self.marker.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        return self.marker.read_text() if self.marker.exists() else None

    def argv(self):
        return (self.dir / "argv").read_text().split("\n")[:-1]

    def choose_b(self, font=None):
        es.set_choice(font or self.b, self.choice_b, preset=es.Preset(8, 24, "x"))

    def test_with_no_b_there_is_no_config_file_and_a_is_still_the_positional_font(self):
        self.start()
        argv = self.argv()
        self.assertNotIn("-f", argv)
        self.assertEqual(argv[-1], str(self.a))
        self.assertEqual(self.wait_marker(), f"{self.a}\n")

    def test_a_different_b_font_is_loaded_through_a_config_at_4096_and_a_stays_last(self):
        self.choose_b()
        self.start()
        argv = self.argv()
        cfg = Path(argv[argv.index("-f") + 1])
        self.assertEqual(argv[-1], str(self.a), "A loads before the ports, as before")
        self.assertLess(argv.index("-f"), len(argv) - 1)
        self.assertRegex(cfg.read_text(), r"^load \S+ 1 4096\n$")
        self.assertEqual(self.wait_marker(), f"{self.a}\n{self.b}\t4096\n")

    def test_the_same_font_in_both_slots_is_loaded_once(self):
        es.set_choice(self.a, self.choice_b, preset=es.Preset(0, 0, "x"))  # B on A's file
        self.a.write_bytes(make_sf2(self.dir / "tmp.sf2", FONT_A).read_bytes())
        self.start()
        self.assertNotIn("-f", self.argv())
        self.assertEqual(self.wait_marker(), f"{self.a}\n")

    def test_a_font_with_a_bank_at_4096_is_refused_and_b_is_left_out(self):
        high = make_sf2(self.dir / "high.sf2", [(0, 0, "Low"), (4096, 0, "High")])
        self.choose_b(high)
        p = self.start()
        self.assertNotIn("-f", self.argv())
        self.assertIn("silent", p.stderr + p.stdout)
        self.assertEqual(self.wait_marker(), f"{self.a}\n")

    def test_the_marker_waits_for_the_extra_fonts_load_line_not_just_the_port(self):
        """The ALSA port and JACK ports are up before a -f font has loaded."""
        import time
        self.choose_b()
        env = self.env(FAKE_DELAY="2.5")
        proc = subprocess.Popen(["bash", str(self.SCRIPT)], env=env, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True)
        self.addCleanup(lambda: (proc.communicate(), None))
        deadline = time.monotonic() + 5
        while not (self.dir / "started").exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        time.sleep(1.5)  # ports "up" (jack_lsp answers), the load line not yet printed
        self.assertFalse(self.marker.exists(), "ready before the font finished loading")
        self.assertEqual(self.wait_marker(), f"{self.a}\n{self.b}\t4096\n")

    def test_a_font_that_never_logs_its_load_leaves_a_marker_for_a_alone(self):
        self.choose_b()
        p = self.start(FAKE_NOLOAD="1", MPE_SAMPLER_READY_WAIT_S="2")
        self.assertEqual(self.wait_marker(6), f"{self.a}\n")
        self.assertIn("did not load", p.stdout + p.stderr)

    def test_the_engine_stdout_is_still_visible_to_the_unit(self):
        self.choose_b()
        p = self.start()
        self.assertIn(self.READY_RE, p.stdout + p.stderr)

    def empty_a(self):
        (self.dir / "choice-a").write_text("@empty\n")
        return {"MPE_SAMPLER_SF2_CHOICE": str(self.dir / "choice-a")}

    def test_a_empty_with_b_chosen_makes_b_the_positional_font_at_offset_zero(self):
        self.choose_b()
        p = self.start(**self.empty_a())
        argv = self.argv()
        self.assertNotIn("-f", argv)
        self.assertEqual(argv[-1], str(self.b))
        self.assertNotIn(str(self.a), argv, "the default font is not loaded")
        self.assertEqual(self.wait_marker(), f"{self.b}\n")
        self.assertNotIn("unreadable", p.stdout + p.stderr)
        self.assertEqual(es.marker_offsets(self.marker), {str(self.b): 0})

    def test_a_empty_and_b_empty_still_starts_and_no_slot_claims_the_loaded_font(self):
        env = self.empty_a()
        p = self.start(**env)
        self.assertEqual(self.argv()[-1], str(self.a), "FluidSynth still gets a positional font")
        self.assertNotIn("-f", self.argv())
        self.assertIn("Sampler A and B are empty", p.stdout + p.stderr)
        self.assertNotIn("unreadable", p.stdout + p.stderr)
        self.assertEqual(self.wait_marker(), f"{self.a}\n")
        with mock.patch.object(es, "CHOICE_FILE", self.dir / "choice-a"), \
                mock.patch.object(es, "CHOICE_FILE_B", self.choice_b):
            self.assertIsNone(es.effective_soundfont(slot=es.SLOT_A))
            self.assertIsNone(es.effective_soundfont(slot=es.SLOT_B))

    def test_a_missing_default_font_with_a_and_b_empty_does_not_start(self):
        p = self.start(**self.empty_a(), MPE_SAMPLER_SF2=str(self.dir / "gone.sf2"))
        self.assertFalse((self.dir / "started").exists())
        self.assertIn("not starting", p.stdout + p.stderr)

    def test_an_unreadable_a_choice_still_reports_and_falls_back(self):
        (self.dir / "choice-a").write_text(f"{self.dir}/gone.sf2\n")
        p = self.start(MPE_SAMPLER_SF2_CHOICE=str(self.dir / "choice-a"))
        self.assertIn("unreadable", p.stdout + p.stderr)
        self.assertEqual(self.argv()[-1], str(self.a))

    def test_check_with_a_empty_does_not_call_it_a_font(self):
        p = subprocess.run(["bash", str(self.SCRIPT), "--check"], env=self.env(**self.empty_a()),
                           capture_output=True, text=True, timeout=30)
        self.assertEqual(p.returncode, 0)
        self.assertIn("Sampler A is empty", p.stdout + p.stderr)
        self.assertNotIn("unreadable", p.stdout + p.stderr)

    def test_the_stdin_fifo_arrangement_is_kept(self):
        text = self.SCRIPT.read_text()
        self.assertIn('exec 3<>"$CMD_FIFO"', text)
        self.assertIn("<&3", text)

    def test_the_command_channel_is_a_fixed_owner_only_fifo_that_is_not_unlinked(self):
        import stat
        fifo = self.run / "sampler-cmd"
        fifo.write_text("a stale file from an earlier run")  # must be replaced, not written into
        self.start()
        mode = fifo.stat().st_mode
        self.assertTrue(stat.S_ISFIFO(mode), "the command channel is a FIFO at a fixed path")
        self.assertEqual(stat.S_IMODE(mode), 0o600)
        self.assertNotIn("rm -f \"$STDIN_FIFO\"", self.SCRIPT.read_text())

    def test_each_start_makes_the_channel_again(self):
        fifo = self.run / "sampler-cmd"
        self.start()
        gen = Path(f"{fifo}.gen")
        first = gen.read_text()
        self.start()
        self.assertTrue(fifo.exists())
        self.assertNotEqual(gen.read_text(), first, "each start stamps a new engine generation")
