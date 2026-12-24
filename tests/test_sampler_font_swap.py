"""A font change in the running engine: the UI writes FluidSynth's shell commands to
the engine's command FIFO and rewrites the ready marker. The engine here is a fake
that reads the FIFO the way FluidSynth's shell does and prints what the shell
printed on the device (the shapes are the measured ones), so the order of the
commands, the ids, the marker and the fallbacks are tested end to end."""

from __future__ import annotations

import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from tests.fake_pygame import install_fake_pygame

install_fake_pygame()

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from patch_browser import engine_slots as es  # noqa: E402
from tests.sf2_builder import make_sf2  # noqa: E402

FONT_A = [(0, 0, "Grand Piano"), (0, 24, "Nylon Guitar"), (128, 0, "Standard Kit")]
FONT_B = [(0, 0, "Strings"), (8, 24, "Steel Guitar"), (128, 0, "Power Kit")]
HIGH = [(0, 0, "Low"), (4096, 0, "High")]


class FakeShell(threading.Thread):
    """FluidSynth's shell on a FIFO it holds open itself, as the engine does."""

    def __init__(self, fifo: Path, log: Path, fonts: list[tuple[str, int]]):
        super().__init__(daemon=True)
        self.fifo, self.log = fifo, log
        self.table = {i + 1: path for i, (path, _offset) in enumerate(fonts)}
        self.offsets = {i + 1: offset for i, (_path, offset) in enumerate(fonts)}
        self.next_id = len(fonts) + 1
        self.commands: list[str] = []
        self.load_delay = 0.0
        self.silent_loads = False
        self.stop = False
        self.fd = os.open(fifo, os.O_RDWR)
        self.buffer = b""

    def say(self, text: str) -> None:
        with open(self.log, "a") as handle:
            handle.write(text)

    def run(self):
        os.set_blocking(self.fd, False)
        while not self.stop:
            try:
                chunk = os.read(self.fd, 4096)
            except BlockingIOError:
                time.sleep(0.005)
                continue
            self.buffer += chunk
            while b"\n" in self.buffer:
                line, self.buffer = self.buffer.split(b"\n", 1)
                self.handle(line.decode())

    def handle(self, line: str) -> None:
        self.commands.append(line)
        words = line.split(" ", 1)
        command = words[0]
        if command == "fonts":
            rows = "".join(f" {i}  {path}\n" for i, path in self.table.items())
            self.say(f"> ID  Name\n{rows}")
        elif command == "echo":
            self.say(f"> {words[1]}\n")
        elif command == "unload":
            font_id = int(words[1].split()[0])
            if font_id in self.table:
                del self.table[font_id]
            else:
                self.say(f"> fluidsynth: error: No SoundFont with id = {font_id}\nfailed to unload the SoundFont\n")
        elif command == "load":
            # `load file [reset] [bankofs]`. Fonts here have no space in their path.
            path, _reset, *rest = words[1].split(" ")
            offset = int(rest[0]) if rest else 0
            if rest and offset == 0:
                self.say("> load: only non-zero bank offsets are allowed, omit this parameter if zero was intended\n")
                return
            time.sleep(self.load_delay)
            if self.silent_loads:
                return
            if not Path(path).exists():
                self.say("> fluidsynth: error: Failed to load SoundFont\n")
                return
            self.table[self.next_id] = path
            self.say(f"> loaded SoundFont has ID {self.next_id} and bankofs={offset}\n")
            self.next_id += 1

    def verbs(self) -> list[str]:
        return [c.split()[0] for c in self.commands if not c.startswith("echo")]


class SwapCase(unittest.TestCase):
    def setUp(self):
        self.dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.run_dir = self.dir / "run"
        self.run_dir.mkdir()
        self.marker = self.run_dir / "sampler-ready"
        env = {"MPE_RUN_DIR": str(self.run_dir), "MPE_SAMPLER_READY_FILE": str(self.marker)}
        patcher = mock.patch.dict(os.environ, env)
        patcher.start()
        self.addCleanup(patcher.stop)
        for name, value in (("CHOICE_FILE", self.dir / "a-choice"), ("CHOICE_FILE_B", self.dir / "b-choice")):
            patcher = mock.patch.object(es, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.font_a = make_sf2(self.dir / "a font.sf2", FONT_A)  # a space, as a user's library has
        self.font_b = make_sf2(self.dir / "b.sf2", FONT_B)
        self.font_c = make_sf2(self.dir / "c.sf2", FONT_B)
        self.high = make_sf2(self.dir / "high.sf2", HIGH)
        self.fifo = self.run_dir / "sampler-cmd"
        self.log = self.run_dir / "sampler-engine.log"
        os.mkfifo(self.fifo, 0o600)
        self.log.write_text("")
        self.shell: FakeShell | None = None
        self.restart = mock.patch.object(es, "restart_sampler", return_value=True)
        self.restarted = self.restart.start()
        self.addCleanup(self.restart.stop)
        patcher = mock.patch.object(es, "_POLL_S", 0.005)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self.drain)

    def engine(self, *fonts: tuple[Path, int]) -> FakeShell:
        """The engine is up holding these fonts, with a marker that says so."""
        entries = [(str(path), offset) for path, offset in fonts]
        self.shell = FakeShell(self.fifo, self.log, entries)
        self.shell.start()
        self.addCleanup(self.stop_shell)
        es._write_marker(entries, self.marker)
        return self.shell

    def stop_shell(self):
        if self.shell is not None:
            self.shell.stop = True
            self.shell.join(2)
            os.close(self.shell.fd)

    def choose(self, slot, font, bank=0, program=0):
        es.set_choice(font, preset=es.Preset(bank, program, "x"), slot=slot)

    def settle(self, timeout=5.0):
        deadline = time.monotonic() + timeout
        while es._swap_running and time.monotonic() < deadline:
            time.sleep(0.005)
        self.assertFalse(es._swap_running, "the swap did not finish")

    def drain(self):
        deadline = time.monotonic() + 3
        while es._swap_running and time.monotonic() < deadline:
            time.sleep(0.01)

    def select(self, slot, font, bank=0, program=0):
        return es.select_preset(font, es.Preset(bank, program, "x"), sampler_off=False, slot=slot)

    def marker_text(self):
        return self.marker.read_text()


class AFontChangeCutsOnlyThatSlot(SwapCase):
    def setUp(self):
        super().setUp()
        self.choose(es.SLOT_A, self.font_a)
        self.choose(es.SLOT_B, self.font_b)
        self.shell = self.engine((self.font_a, 0), (self.font_b, 4096))

    def test_bs_font_change_unloads_bs_old_font_then_loads_the_new_one(self):
        self.assertEqual(self.select(es.SLOT_B, self.font_c, 8, 24), (True, None))
        self.settle()
        self.assertEqual(self.shell.verbs(), ["fonts", "unload", "load"])
        unload = next(c for c in self.shell.commands if c.startswith("unload"))
        self.assertEqual(unload, "unload 2 0", "B's font is id 2; the first font is never named")
        self.restarted.assert_not_called()

    def test_as_font_is_never_unloaded_or_reloaded_by_a_swap_on_b(self):
        self.select(es.SLOT_B, self.font_c, 8, 24)
        self.settle()
        self.assertEqual([c for c in self.shell.commands if c.startswith(("unload 1", "load " + str(self.font_a)))], [])
        self.assertIn(str(self.font_a), self.shell.table.values())

    def test_the_load_goes_through_a_symlink_in_the_run_directory_with_the_free_offset(self):
        self.select(es.SLOT_B, self.font_c, 8, 24)
        self.settle()
        load = next(c for c in self.shell.commands if c.startswith("load"))
        path, reset, offset = load[5:].rsplit(" ", 2)
        self.assertEqual((reset, offset), ("0", "4096"), "reset-presets off, the offset B's font just left")
        self.assertEqual(Path(path).parent, self.run_dir)
        self.assertNotIn(" ", path)
        self.assertEqual(Path(path).resolve(), self.font_c.resolve())

    def test_the_marker_is_rewritten_with_the_new_offsets_a_first(self):
        self.select(es.SLOT_B, self.font_c, 8, 24)
        self.settle()
        self.assertEqual(self.marker_text(), f"{self.font_a}\n{self.font_c}\t4096\n")

    def test_the_marker_mtime_moves_forward_even_when_the_rewrite_is_in_the_same_tick(self):
        before = self.marker.stat().st_mtime_ns
        self.select(es.SLOT_B, self.font_c, 8, 24)
        self.settle()
        self.assertGreater(self.marker.stat().st_mtime_ns, before)

    def test_the_marker_never_names_a_font_that_is_not_loaded_yet(self):
        self.shell.load_delay = 0.4
        self.select(es.SLOT_B, self.font_c, 8, 24)
        time.sleep(0.15)  # unloaded, the load in progress
        self.assertEqual(self.marker_text(), f"{self.font_a}\n")
        self.settle()
        self.assertIn(str(self.font_c), self.marker_text())

    def test_the_caller_does_not_wait_for_the_load(self):
        self.shell.load_delay = 0.6
        started = time.monotonic()
        self.select(es.SLOT_B, self.font_c, 8, 24)
        self.assertLess(time.monotonic() - started, 0.3)
        self.settle()

    def test_the_font_ready_watch_the_ui_already_uses_is_satisfied_by_the_new_marker(self):
        requested = time.time() - 1
        self.select(es.SLOT_B, self.font_c, 8, 24)
        self.settle()
        self.assertTrue(es.font_ready(self.font_c, requested))

    def test_a_swap_link_is_removed_when_its_font_is_unloaded(self):
        self.select(es.SLOT_B, self.font_c, 8, 24)
        self.settle()
        self.assertEqual(len(list(self.run_dir.glob("sampler-swap-*"))), 1)
        self.select(es.SLOT_B, self.font_b, 8, 24)
        self.settle()
        links = list(self.run_dir.glob("sampler-swap-*"))
        self.assertEqual([p.resolve() for p in links], [self.font_b.resolve()])

    def test_as_font_change_unloads_as_old_font_and_loads_the_new_one_at_zero(self):
        self.select(es.SLOT_A, self.font_c)
        self.settle()
        self.assertEqual(self.shell.verbs(), ["fonts", "unload", "load"])
        self.assertIn("unload 1 0", self.shell.commands)
        self.assertEqual(self.marker_text(), f"{self.font_c}\n{self.font_b}\t4096\n")
        self.restarted.assert_not_called()

    def test_a_path_with_a_space_in_the_fonts_table_is_found_for_unloading(self):
        self.select(es.SLOT_A, self.font_c)
        self.settle()
        self.assertIn("unload 1 0", self.shell.commands)

    def test_emptying_b_unloads_its_font_and_touches_nothing_else(self):
        self.assertEqual(es.empty_slot(es.SLOT_B), (True, None))
        self.settle()
        self.assertEqual(self.shell.verbs(), ["fonts", "unload"])
        self.assertIn("unload 2 0", self.shell.commands)
        self.assertEqual(self.marker_text(), f"{self.font_a}\n")
        self.restarted.assert_not_called()


class EmptyingA(SwapCase):
    """Sampler A can be emptied like B: only its font goes, B keeps playing."""

    def setUp(self):
        super().setUp()
        self.choose(es.SLOT_A, self.font_a)
        self.choose(es.SLOT_B, self.font_b, 8, 24)
        self.shell = self.engine((self.font_a, 0), (self.font_b, 4096))

    def test_emptying_a_unloads_as_font_and_leaves_bs_font_loaded_at_its_offset(self):
        self.assertEqual(es.empty_slot(es.SLOT_A), (True, None))
        self.settle()
        self.assertEqual(self.shell.verbs(), ["fonts", "unload"])
        self.assertIn("unload 1 0", self.shell.commands)
        self.assertEqual(self.marker_text(), f"{self.font_b}\t4096\n", "B's font stays where B's bank select expects it")
        self.assertIn(str(self.font_b), self.shell.table.values())
        self.restarted.assert_not_called()

    def test_b_keeps_its_font_and_preset_and_a_reads_empty(self):
        es.empty_slot(es.SLOT_A)
        self.settle()
        self.assertIsNone(es.effective_soundfont(slot=es.SLOT_A), "A without a file would play the default font")
        b = es.effective_soundfont(slot=es.SLOT_B)
        self.assertEqual((b.path, b.preset.bank, b.preset.program), (self.font_b, 8, 24))
        self.assertIsNone(es.sampler_preset(slot=es.SLOT_A))

    def test_a_font_a_shares_with_b_stays_loaded_when_a_is_emptied(self):
        self.choose(es.SLOT_B, self.font_a)
        self.assertEqual(es.empty_slot(es.SLOT_A), (True, None))
        self.settle()
        self.assertNotIn("unload", self.shell.verbs())

    def test_a_tap_on_a_preset_fills_the_emptied_a_again_at_the_free_offset(self):
        es.empty_slot(es.SLOT_A)
        self.settle()
        self.assertEqual(self.select(es.SLOT_A, self.font_c, 0, 0), (True, None))
        self.settle()
        self.assertEqual(es.effective_soundfont(slot=es.SLOT_A).path, self.font_c)
        self.assertEqual(self.marker_text(), f"{self.font_c}\n{self.font_b}\t4096\n")


class OneFontInBothSlots(SwapCase):
    def setUp(self):
        super().setUp()
        self.choose(es.SLOT_A, self.font_a)
        self.choose(es.SLOT_B, self.font_a)  # B on A's file: loaded once, at 0
        self.shell = self.engine((self.font_a, 0))

    def test_a_font_both_slots_play_stays_loaded_when_one_changes_and_the_new_one_takes_4096(self):
        self.select(es.SLOT_A, self.font_c)
        self.settle()
        self.assertEqual(self.shell.verbs(), ["load"], "B still plays the first font: nothing is unloaded")
        self.assertEqual(self.marker_text(), f"{self.font_c}\t4096\n{self.font_a}\n")
        self.restarted.assert_not_called()

    def test_a_font_that_cannot_load_at_the_bank_offset_falls_back_to_a_restart_with_nothing_sent(self):
        self.select(es.SLOT_B, self.high, 0, 0)  # 0 is taken, 4096 is refused for it
        self.settle()
        self.restarted.assert_called_once()
        self.assertEqual(self.shell.verbs(), [], "no half-made swap")

    def test_emptying_b_when_it_shares_as_font_unloads_nothing(self):
        self.assertEqual(es.empty_slot(es.SLOT_B), (True, None))
        self.settle()
        self.assertEqual(self.shell.verbs(), [])
        self.restarted.assert_not_called()


class Fallbacks(SwapCase):
    def setUp(self):
        super().setUp()
        self.choose(es.SLOT_A, self.font_a)
        self.choose(es.SLOT_B, self.font_b)

    def test_a_command_channel_with_no_reader_falls_back_to_a_restart(self):
        es._write_marker([(str(self.font_a), 0), (str(self.font_b), 4096)], self.marker)  # engine "up", FIFO unread
        self.assertEqual(self.select(es.SLOT_B, self.font_c, 8, 24), (True, None))
        self.restarted.assert_called_once()
        self.assertFalse(es._swap_running)

    def test_a_missing_command_channel_falls_back_to_a_restart(self):
        es._write_marker([(str(self.font_a), 0)], self.marker)
        self.fifo.unlink()
        self.select(es.SLOT_B, self.font_c, 8, 24)
        self.restarted.assert_called_once()

    def test_no_marker_means_the_engine_is_not_ready_and_it_restarts(self):
        self.select(es.SLOT_B, self.font_c, 8, 24)
        self.restarted.assert_called_once()

    def test_a_load_that_never_reports_falls_back_to_a_restart_and_says_so(self):
        shell = self.engine((self.font_a, 0), (self.font_b, 4096))
        shell.silent_loads = True
        with mock.patch.object(es, "LOAD_TIMEOUT_S", 0.3):
            # the echo after a silent load still arrives, so make the shell drop it too
            shell.handle = lambda line, h=shell.handle: None if line.startswith("echo") and shell.silent_loads \
                and any(c.startswith("load") for c in shell.commands) else h(line)
            self.select(es.SLOT_B, self.font_c, 8, 24)
            self.settle()
        self.restarted.assert_called_once()
        self.assertIn("swap failed", es.take_failure() or "")

    def test_a_load_that_fails_reports_at_once_and_restarts(self):
        shell = self.engine((self.font_a, 0), (self.font_b, 4096))
        with mock.patch.object(es, "_swap_link", return_value=self.dir / "nowhere.sf2"):
            started = time.monotonic()
            self.select(es.SLOT_B, self.font_c, 8, 24)
            self.settle()
        self.assertLess(time.monotonic() - started, 2.0)
        self.restarted.assert_called_once()
        self.assertEqual(shell.verbs()[-1], "load")

    def test_a_request_made_during_a_swap_is_not_lost(self):
        shell = self.engine((self.font_a, 0), (self.font_b, 4096))
        shell.load_delay = 0.3
        self.select(es.SLOT_B, self.font_c, 8, 24)
        time.sleep(0.1)
        self.select(es.SLOT_B, self.font_b, 8, 24)  # changed her mind while c loads
        self.settle()
        self.assertEqual(self.marker_text(), f"{self.font_a}\n{self.font_b}\t4096\n")
        self.restarted.assert_not_called()


class EngineGenerationIgnoresWrites(unittest.TestCase):
    """The router tells a swap (same engine) from a restart by the engine
    generation. Every write to a FIFO moves its change time (a generation that
    used it changed on each swap command, seen on the device 2026-12-05), and a
    filesystem may give a re-made FIFO the same inode (CI's did). The stamp
    start-sampler.sh writes at each start is neither."""

    def start(self, fifo: Path, n: int) -> None:
        fifo.unlink(missing_ok=True)
        os.mkfifo(fifo, 0o600)
        Path(f"{fifo}.gen").write_text(f"4242 {n}\n")  # same pid, new start time

    def test_a_write_is_not_a_new_engine_and_a_new_start_is(self):
        with tempfile.TemporaryDirectory() as tmp:
            fifo = Path(tmp) / "sampler-cmd"
            with mock.patch.dict(os.environ, {"MPE_SAMPLER_CMD_FIFO": str(fifo)}):
                self.start(fifo, 1)
                fd = os.open(fifo, os.O_RDWR)  # the engine's own read-write hold
                try:
                    before = es.engine_generation()
                    self.assertIsNotNone(before)
                    time.sleep(0.01)
                    os.write(fd, b"fonts\n")
                    os.read(fd, 64)
                    self.assertEqual(es.engine_generation(), before)
                finally:
                    os.close(fd)
                self.start(fifo, 2)
                self.assertNotEqual(es.engine_generation(), before)

    def test_no_stamp_is_no_generation(self):
        with tempfile.TemporaryDirectory() as tmp:
            fifo = Path(tmp) / "sampler-cmd"
            os.mkfifo(fifo, 0o600)
            with mock.patch.dict(os.environ, {"MPE_SAMPLER_CMD_FIFO": str(fifo)}):
                self.assertIsNone(es.engine_generation())

if __name__ == "__main__":
    unittest.main()


class AnEngineStartedWithAEmpty(SwapCase):
    """`start-sampler.sh` with A's choice `@empty`: B's font is positional at
    offset 0, or the default font sits at 0 with no slot playing it. The runtime
    swap must still find a free offset for whichever slot is filled next."""

    def test_b_on_the_positional_font_swaps_to_a_new_font_at_offset_zero(self):
        es._write_choice_text(f"{es.A_EMPTY}\n", es.SLOT_A)
        self.choose(es.SLOT_B, self.font_b)
        shell = self.engine((self.font_b, 0))
        self.assertEqual(self.select(es.SLOT_B, self.font_c, 8, 24), (True, None))
        self.settle()
        load = next(c for c in shell.commands if c.startswith("load"))
        self.assertRegex(load, r"^load \S+ 0$")
        self.assertEqual(self.marker_text(), f"{self.font_c}\n")
        self.restarted.assert_not_called()

    def test_a_filled_while_b_holds_offset_zero_loads_at_the_bank_offset(self):
        es._write_choice_text(f"{es.A_EMPTY}\n", es.SLOT_A)
        self.choose(es.SLOT_B, self.font_b)
        shell = self.engine((self.font_b, 0))
        self.assertEqual(self.select(es.SLOT_A, self.font_a), (True, None))
        self.settle()
        self.assertTrue(next(c for c in shell.commands if c.startswith("load")).endswith(" 0 4096"))
        self.assertEqual(self.marker_text(), f"{self.font_a}\t4096\n{self.font_b}\n")
        self.restarted.assert_not_called()

    def test_the_unused_default_font_is_unloaded_and_the_new_font_takes_offset_zero(self):
        es._write_choice_text(f"{es.A_EMPTY}\n", es.SLOT_A)
        shell = self.engine((self.font_c, 0))  # the default font nobody plays
        self.assertEqual(self.select(es.SLOT_B, self.font_b, 8, 24), (True, None))
        self.settle()
        self.assertEqual(shell.verbs(), ["fonts", "unload", "load"])
        self.assertEqual(self.marker_text(), f"{self.font_b}\n")


class AnEngineHoldingNoFontIsAValidSwapState(SwapCase):
    """Emptying the last loaded Sampler slot leaves a running engine with an empty
    ready marker. That is not "no marker": the next pick swaps in at offset 0."""

    def assert_clean_swap_to_a(self):
        self.assertEqual(self.select(es.SLOT_A, self.font_c, 8, 24), (True, None))
        self.settle()
        self.restarted.assert_not_called()
        self.assertEqual(list(es._failures), [])
        load = next(c for c in self.shell.commands if c.startswith("load"))
        self.assertRegex(load, r"^load \S+ 0$")
        self.assertEqual(self.marker_text(), f"{self.font_c}\n")

    def test_emptying_only_a_keeps_an_empty_marker_and_the_next_pick_swaps(self):
        self.choose(es.SLOT_A, self.font_a)
        self.shell = self.engine((self.font_a, 0))
        es.empty_slot(es.SLOT_A)
        self.settle()
        self.assertTrue(self.marker.exists())
        self.assertEqual(self.marker_text(), "")
        self.assertEqual(es.marker_offsets(self.marker), {})
        self.restarted.assert_not_called()
        self.assert_clean_swap_to_a()

    def test_emptying_a_then_b_then_picking_on_a(self):
        self.choose(es.SLOT_A, self.font_a)
        self.choose(es.SLOT_B, self.font_b, 8, 24)
        self.shell = self.engine((self.font_a, 0), (self.font_b, 4096))
        es.empty_slot(es.SLOT_A)
        self.settle()
        es.empty_slot(es.SLOT_B)
        self.settle()
        self.assertEqual(self.marker_text(), "")
        self.assert_clean_swap_to_a()

    def test_emptying_b_then_a_then_picking_on_a(self):
        self.choose(es.SLOT_A, self.font_a)
        self.choose(es.SLOT_B, self.font_b, 8, 24)
        self.shell = self.engine((self.font_a, 0), (self.font_b, 4096))
        es.empty_slot(es.SLOT_B)
        self.settle()
        es.empty_slot(es.SLOT_A)
        self.settle()
        self.assertEqual(self.marker_text(), "")
        self.assert_clean_swap_to_a()

    def test_a_missing_marker_still_restarts(self):
        self.choose(es.SLOT_A, self.font_a)
        self.shell = self.engine((self.font_a, 0))
        self.marker.unlink()
        self.select(es.SLOT_A, self.font_c, 8, 24)
        self.settle()
        self.restarted.assert_called()
