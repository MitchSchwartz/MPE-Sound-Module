"""Two Sampler slots: per-slot choice files and presets, and the router's preset per slot."""

from __future__ import annotations

import os
import time
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests.fake_pygame import install_fake_pygame

install_fake_pygame()

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "scripts"))
sys.path.insert(0, str(REPO))

import midi_router as mr  # noqa: E402
from patch_browser import engine_slots as es  # noqa: E402
from tests.sf2_builder import make_sf2  # noqa: E402
from patch_browser import midi_routing as routing  # noqa: E402
from tests.test_midi_routing import KEYS, KEYS_KEY, RoutingDaemon  # noqa: E402
from tests.test_sampler import CLASSIC, SAMPLER_PORT, FakeMidiOut  # noqa: E402

FONT_A = [(0, 0, "Grand Piano"), (0, 24, "Nylon Guitar"), (128, 0, "Standard Kit")]
FONT_B = [(0, 0, "Strings"), (8, 24, "Steel Guitar"), (128, 0, "Power Kit")]


# --- engine_slots: a slot argument, default A ------------------------------------

class SlotChoiceFiles(unittest.TestCase):
    def setUp(self):
        self.dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.font_a = make_sf2(self.dir / "a.sf2", FONT_A)
        self.font_b = make_sf2(self.dir / "b.sf2", FONT_B)
        self.a_file, self.b_file = self.dir / "a-choice", self.dir / "b-choice"
        for name, value in (("CHOICE_FILE", self.a_file), ("CHOICE_FILE_B", self.b_file)):
            patcher = mock.patch.object(es, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_sampler_bs_choice_file_has_its_own_name_and_as_is_unchanged(self):
        self.assertEqual(es.engine_switch.appliance_home() / ".patch_browser_sampler_b_soundfont",
                         self._reload_path("CHOICE_FILE_B", {}))
        self.assertEqual(es.engine_switch.appliance_home() / ".patch_browser_sampler_soundfont",
                         self._reload_path("CHOICE_FILE", {}))

    def test_bs_choice_is_device_state_the_snapshot_knows(self):
        name = ".patch_browser_sampler_b_soundfont"
        self.assertIn(name, (REPO / "config/platform/external-state-paths.list").read_text().split())
        self.assertIn(name, (REPO / "scripts/library-snapshot-settings.sh").read_text())

    def test_the_env_overrides_sampler_bs_path_as_it_does_as(self):
        self.assertEqual(Path("/x/b-choice"),
                         self._reload_path("CHOICE_FILE_B", {"MPE_SAMPLER_B_SF2_CHOICE": "/x/b-choice"}))
        self.assertEqual(Path("/x/a-choice"),
                         self._reload_path("CHOICE_FILE", {"MPE_SAMPLER_SF2_CHOICE": "/x/a-choice"}))

    def _reload_path(self, attr, env):
        base = {k: v for k, v in os.environ.items() if not k.startswith("MPE_SAMPLER_")}
        base.update(env, PYTHONPATH=str(REPO))
        out = subprocess.run([sys.executable, "-c", f"from patch_browser import engine_slots as e; print(e.{attr})"],
                             env=base, capture_output=True, text=True, timeout=30, check=True)
        return Path(out.stdout.strip())

    def test_the_default_slot_is_a(self):
        es.set_choice(self.font_a, preset=es.Preset(0, 24, "x"))
        self.assertEqual(es.load_choice(), es.Choice(self.font_a, 0, 24))
        self.assertFalse(self.b_file.exists())

    def test_b_is_saved_and_read_from_its_own_file(self):
        es.set_choice(self.font_b, preset=es.Preset(8, 24, "x"), slot=es.SLOT_B)
        self.assertEqual(self.b_file.read_text(), f"{self.font_b}\n8 24\n")
        self.assertEqual(es.load_choice(slot=es.SLOT_B), es.Choice(self.font_b, 8, 24))
        self.assertIsNone(es.load_choice())
        self.assertIsNotNone(es.choice_stamp(slot=es.SLOT_B))
        self.assertIsNone(es.choice_stamp())

    def test_b_with_no_choice_is_empty_not_the_default_font(self):
        self.assertIsNone(es.effective_soundfont(slot=es.SLOT_B))
        self.assertIsNone(es.sampler_preset(slot=es.SLOT_B))
        self.assertIsNotNone(es.effective_soundfont())  # A still falls back

    def test_b_with_an_unreadable_font_is_empty(self):
        es.set_choice(self.dir / "gone.sf2", slot=es.SLOT_B)
        self.assertIsNone(es.effective_soundfont(slot=es.SLOT_B))

    def test_b_plays_its_own_saved_preset(self):
        es.set_choice(self.font_b, preset=es.Preset(8, 24, "x"), slot=es.SLOT_B)
        got = es.effective_soundfont(slot=es.SLOT_B)
        self.assertEqual((got.path, got.fallback, got.preset.key), (self.font_b, False, (8, 24)))
        self.assertEqual(es.sampler_preset(slot=es.SLOT_B).key, (8, 24))

    def test_b_does_not_change_what_a_plays(self):
        es.set_choice(self.font_a, preset=es.Preset(0, 24, "x"))
        es.set_choice(self.font_b, preset=es.Preset(8, 24, "x"), slot=es.SLOT_B)
        self.assertEqual(es.effective_soundfont().path, self.font_a)

    def test_a_font_change_on_b_restarts_and_a_preset_change_does_not(self):
        with mock.patch.object(es, "restart_sampler", return_value=True) as restart:
            self.assertEqual(es.select_preset(self.font_b, es.Preset(0, 0, "x"), sampler_off=False,
                                              slot=es.SLOT_B), (True, None))
            restart.assert_called_once()
        with mock.patch.object(es, "restart_sampler", return_value=True) as restart:
            self.assertEqual(es.select_preset(self.font_b, es.Preset(8, 24, "x"), sampler_off=False,
                                              slot=es.SLOT_B), (True, None))
            restart.assert_not_called()
        self.assertEqual(es.load_choice(slot=es.SLOT_B).program, 24)
        self.assertIsNone(es.load_choice())

    def test_font_running_is_per_slot(self):
        es.set_choice(self.font_b, slot=es.SLOT_B)
        self.assertTrue(es.font_running(self.font_b, sampler_off=False, slot=es.SLOT_B))
        self.assertFalse(es.font_running(self.font_b, sampler_off=False))
        self.assertFalse(es.font_running(self.font_b, sampler_off=True, slot=es.SLOT_B))


class LoadedFontIsInstant(unittest.TestCase):
    """A font the engine already holds, at any offset, is never a restart."""

    def setUp(self):
        self.dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.font_a = make_sf2(self.dir / "a.sf2", FONT_A)
        self.font_b = make_sf2(self.dir / "b.sf2", FONT_B)
        for name, value in (("CHOICE_FILE", self.dir / "a-choice"), ("CHOICE_FILE_B", self.dir / "b-choice")):
            patcher = mock.patch.object(es, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.marker = self.dir / "ready"
        patcher = mock.patch.dict(os.environ, {"MPE_SAMPLER_READY_FILE": str(self.marker)})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.marker.write_text(f"{self.font_a}\t0\n{self.font_b}\t4096\n")
        es.set_choice(self.font_a, preset=es.Preset(0, 0, "x"))
        es.set_choice(self.font_b, preset=es.Preset(0, 0, "x"), slot=es.SLOT_B)

    def select(self, font, slot, preset=es.Preset(0, 24, "x"), off=False):
        with mock.patch.object(es, "restart_sampler", return_value=True) as restart:
            result = es.select_preset(font, preset, sampler_off=off, slot=slot)
        return result, restart

    def test_b_picking_a_font_loaded_for_a_saves_and_restarts_nothing(self):
        result, restart = self.select(self.font_a, es.SLOT_B)
        self.assertEqual(result, (True, None))
        restart.assert_not_called()
        self.assertEqual(es.load_choice(slot=es.SLOT_B), es.Choice(self.font_a, 0, 24))

    def test_a_picking_a_font_loaded_for_b_saves_and_restarts_nothing(self):
        result, restart = self.select(self.font_b, es.SLOT_A)
        self.assertEqual(result, (True, None))
        restart.assert_not_called()
        self.assertEqual(es.load_choice(), es.Choice(self.font_b, 0, 24))

    def test_a_font_the_marker_does_not_list_still_restarts(self):
        other = make_sf2(self.dir / "c.sf2", FONT_B)
        result, restart = self.select(other, es.SLOT_B)
        self.assertEqual(result, (True, None))
        restart.assert_called_once()

    def test_a_loaded_font_with_the_sampler_off_still_starts_it(self):
        _result, restart = self.select(self.font_a, es.SLOT_B, off=True)
        restart.assert_called_once()

    def test_no_marker_means_nothing_is_known_to_be_loaded(self):
        self.marker.unlink()
        _result, restart = self.select(self.font_a, es.SLOT_B)
        restart.assert_called_once()

    def test_the_provider_reports_no_load_for_a_loaded_font(self):
        self.assertTrue(es.font_running(self.font_a, sampler_off=False, slot=es.SLOT_B))
        self.assertTrue(es.font_running(self.font_b, sampler_off=False, slot=es.SLOT_A))
        self.assertFalse(es.font_running(self.font_a, sampler_off=True, slot=es.SLOT_B))


class ReadyMarker(unittest.TestCase):
    def setUp(self):
        self.dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.marker = self.dir / "ready"

    def test_the_marker_lists_each_font_with_its_offset(self):
        self.marker.write_text("/f/a.sf2\t0\n/f/b b.sf2\t4096\n")
        self.assertEqual(es.marker_offsets(self.marker), {"/f/a.sf2": 0, "/f/b b.sf2": 4096})

    def test_no_marker_is_none_and_a_line_with_no_offset_is_zero(self):
        self.assertIsNone(es.marker_offsets(self.marker))
        self.marker.write_text("/f/a.sf2\n")
        self.assertEqual(es.marker_offsets(self.marker), {"/f/a.sf2": 0})

    def test_a_marker_that_is_not_text_is_no_marker_not_a_crash(self):
        self.marker.write_bytes(b"/f/a.sf2\t0\n\xff\xfe\x80\n")
        self.assertIsNone(es.marker_offsets(self.marker))
        self.assertFalse(es.font_ready(Path("/f/a.sf2"), 0.0, self.marker))

    def test_a_font_is_ready_when_any_line_names_it(self):
        self.marker.write_text("/f/a.sf2\t0\n/f/b.sf2\t4096\n")
        for font in ("/f/a.sf2", "/f/b.sf2"):
            self.assertTrue(es.font_ready(Path(font), 0.0, self.marker), font)
        self.assertFalse(es.font_ready(Path("/f/c.sf2"), 0.0, self.marker))

    def test_a_marker_older_than_the_request_is_not_ready(self):
        self.marker.write_text("/f/a.sf2\t0\n")
        self.assertFalse(es.font_ready(Path("/f/a.sf2"), self.marker.stat().st_mtime + 10, self.marker))


# --- the router: a preset per slot -------------------------------------------------

class SlotRouter(RoutingDaemon):
    env = {"MPE_SAMPLER": "1"}

    def setUp(self):
        super().setUp()
        tmp = Path(self._tmp.name)
        self.choice_b = tmp / "sf-choice-b"
        patcher = mock.patch.object(es, "CHOICE_FILE_B", self.choice_b)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.font_a = make_sf2(tmp / "a.sf2", FONT_A)
        self.font_b = make_sf2(tmp / "b.sf2", FONT_B)
        self.marker = self.ready_file
        self.remake_command_channel()

    def remake_command_channel(self):
        """What start-sampler.sh does at each engine start: a new FIFO."""
        fifo = Path(os.environ["MPE_SAMPLER_CMD_FIFO"])
        fifo.unlink(missing_ok=True)
        os.mkfifo(fifo, 0o600)
        Path(f"{fifo}.gen").write_text(f"{os.getpid()} {time.time_ns()}\n")

    def pick(self, slot, bank, program, font=None):
        font = font or (self.font_b if slot == es.SLOT_B else self.font_a)
        es.set_choice(font, preset=es.Preset(bank, program, "x"), slot=slot)
        path = es.choice_file(slot)
        self._bump += 1
        os.utime(path, (1_700_100_000 + self._bump, 1_700_100_000 + self._bump))

    def write_marker(self, *lines):
        self.marker.write_text("".join(f"{path}\t{offset}\n" for path, offset in lines))
        self._bump += 1
        os.utime(self.marker, (1_700_200_000 + self._bump, 1_700_200_000 + self._bump))

    def start(self):
        """A fresh router over the files as they are now, with the engine up."""
        self.daemon = self.module.PressureRemapDaemon()
        self.daemon._out = mock.Mock(send_message=lambda m: self.surge.append(list(m)))
        FakeMidiOut.ports = [SAMPLER_PORT]
        self.tick()
        return self.daemon._sampler_out

    def settled(self):
        self.daemon._clock = lambda: 10 ** 9

    def on_channel(self, sent, channel):
        """What a channel was sent, bar CC 123: the router ends every channel's
        notes when it opens its inputs."""
        return [m for m in sent if m[0] & 0x0F == channel and m[0] < 0xF0 and m[1:2] != [123]]

    def preset(self, bank, program, channel, offset=0):
        return mr.sampler_preset_messages(bank, program, channel, bank_offset=offset)


class PresetEncoding(unittest.TestCase):
    def test_the_fonts_bank_offset_is_added_to_the_bank_select(self):
        # bank 4096 + 8 = MSB 32, LSB 8; the drum kit 4096 + 128 = MSB 33, LSB 0
        self.assertEqual(mr.sampler_preset_messages(8, 24, 1, bank_offset=4096),
                         [[0xB1, 0, 32], [0xB1, 32, 8], [0xC1, 24]])
        self.assertEqual(mr.sampler_preset_messages(128, 0, 1, bank_offset=4096)[:2],
                         [[0xB1, 0, 33], [0xB1, 32, 0]])

    def test_no_offset_is_the_encoding_it_always_was(self):
        self.assertEqual(mr.sampler_preset_messages(128, 5, 0), [[0xB0, 0, 1], [0xB0, 32, 0], [0xC0, 5]])

    def test_a_slots_notes_off_covers_its_channel_only(self):
        self.assertEqual(mr.sampler_slot_notes_off_messages(3), [[0xB3, 64, 0], [0xB3, 123, 0]])
        self.assertEqual(mr.sampler_slot_notes_off_messages(3, reset_expression=True),
                         [[0xB3, 64, 0], [0xB3, 123, 0], [0xB3, 11, 127]])


class EachSlotHasItsPreset(SlotRouter):
    def test_b_is_sent_its_preset_on_its_channel_with_the_fonts_offset_from_the_marker(self):
        self.pick(es.SLOT_A, 0, 24)
        self.pick(es.SLOT_B, 8, 24)
        self.write_marker((self.font_a, 0), (self.font_b, 4096))
        out = self.start()
        self.assertEqual([m for m in self.on_channel(out.sent, 1) if m[0] & 0xF0 in (0xB0, 0xC0) and m[1:2] != [11]],
                         self.preset(8, 24, 1, 4096))
        self.assertEqual([m for m in self.on_channel(out.sent, 0) if m[0] & 0xF0 == 0xC0], [[0xC0, 24]])

    def test_a_drum_kit_on_b_goes_to_the_offset_drum_bank(self):
        self.pick(es.SLOT_A, 0, 0)
        self.pick(es.SLOT_B, 128, 0)
        self.write_marker((self.font_a, 0), (self.font_b, 4096))
        out = self.start()
        self.assertIn([0xB1, 0, 33], out.sent)

    def test_the_offset_is_read_from_the_marker_not_recomputed(self):
        self.pick(es.SLOT_A, 0, 24)
        self.pick(es.SLOT_B, 8, 24)
        self.write_marker((self.font_a, 0), (self.font_b, 8192))
        out = self.start()
        self.assertIn([0xB1, 0, 64], out.sent)  # 8192 + 8 -> MSB 64

    def test_one_font_in_both_slots_is_offset_zero_for_both(self):
        self.pick(es.SLOT_A, 0, 0)
        self.pick(es.SLOT_B, 0, 24, font=self.font_a)
        self.write_marker((self.font_a, 0))
        out = self.start()
        self.assertEqual([m for m in self.on_channel(out.sent, 1) if m[0] & 0xF0 == 0xC0], [[0xC1, 24]])
        self.assertIn([0xB1, 0, 0], out.sent)

    def test_a_font_the_marker_does_not_list_is_never_requested_for_b(self):
        self.pick(es.SLOT_A, 0, 24)
        self.pick(es.SLOT_B, 8, 24)
        self.write_marker((self.font_a, 0))
        out = self.start()
        self.assertEqual(self.on_channel(out.sent, 1), [], "a miss would silently play the first font")
        self.assertTrue(self.on_channel(out.sent, 0))

    def test_no_marker_yet_sends_nothing_for_b_and_as_preset_as_it_always_went(self):
        self.pick(es.SLOT_A, 0, 24)
        self.pick(es.SLOT_B, 8, 24)
        out = self.start()
        self.assertEqual(self.on_channel(out.sent, 1), [])
        self.assertEqual([m for m in out.sent if m[0] & 0xF0 == 0xC0], [[0xC0, 24]])

    def test_a_marker_that_lacks_as_font_sends_nothing_for_a(self):
        self.pick(es.SLOT_A, 0, 24)
        self.write_marker(("/elsewhere/other.sf2", 0))
        out = self.start()
        self.assertEqual([m for m in out.sent if m[0] & 0xF0 == 0xC0], [])

    def test_an_empty_b_sends_nothing_on_its_channel(self):
        self.pick(es.SLOT_A, 0, 24)
        self.write_marker((self.font_a, 0))
        out = self.start()
        self.assertEqual(self.on_channel(out.sent, 1), [])

    def test_the_marker_appearing_after_the_port_sends_bs_preset(self):
        self.pick(es.SLOT_A, 0, 24)
        self.pick(es.SLOT_B, 8, 24)
        out = self.start()
        self.assertEqual(self.on_channel(out.sent, 1), [])
        self.write_marker((self.font_a, 0), (self.font_b, 4096))
        self.tick()
        self.assertIn([0xC1, 24], out.sent)


class PresetChangesAreIndependent(SlotRouter):
    def started(self):
        self.pick(es.SLOT_A, 0, 0)
        self.pick(es.SLOT_B, 0, 0)
        self.write_marker((self.font_a, 0), (self.font_b, 4096))
        out = self.start()
        self.settled()
        self.tick()
        out.sent.clear()
        return out

    def test_a_preset_change_on_b_sends_b_only(self):
        out = self.started()
        self.pick(es.SLOT_B, 8, 24)
        self.tick()
        self.assertEqual(out.sent, self.preset(8, 24, 1, 4096))

    def test_a_preset_change_on_a_sends_a_only(self):
        out = self.started()
        self.pick(es.SLOT_A, 0, 24)
        self.tick()
        self.assertEqual(out.sent, self.preset(0, 24, 0))

    def test_unrelated_ticks_send_nothing(self):
        out = self.started()
        for _ in range(3):
            self.tick()
        self.assertEqual(out.sent, [])

    def test_an_unchanged_b_choice_is_not_read(self):
        self.started()
        with mock.patch.object(es, "effective_soundfont") as read:
            self.tick()
        read.assert_not_called()

    def test_a_restarted_engine_gets_both_presets_again(self):
        out = self.started()
        self.daemon._sampler_outage("engine restarted")
        self.tick()
        self.assertEqual([m for m in out.sent if m[0] & 0xF0 == 0xC0], [[0xC0, 0], [0xC1, 0]])

    def swap_b_font(self, out):
        """B's choice moves to a font not yet loaded, then the UI's swap lands
        it in the running engine: the marker is rewritten, the port stays."""
        other = make_sf2(Path(self._tmp.name) / "c.sf2", FONT_B)
        self.pick(es.SLOT_B, 8, 24, font=other)
        self.daemon._clock = lambda: 100.0
        self.tick()
        out.sent.clear()
        self.write_marker((self.font_a, 0), (other, 4096))
        self.daemon._clock = lambda: 101.0
        return other

    def test_a_font_swap_on_b_sends_a_nothing_at_all_while_a_note_is_held(self):
        out = self.started()
        cfg = self.daemon._sampler_cfg.with_routes({routing.device_key(KEYS): "sampler_a"})
        leg = mr.bind_source(KEYS, CLASSIC, sampler=cfg, target=es.SLOT_A)
        self.daemon._emit_to_sampler(leg, [0x90, 60, 90])
        out.sent.clear()
        self.swap_b_font(out)
        for _ in range(3):  # through the settle window, each poll
            self.tick()
        self.assertEqual(self.on_channel(out.sent, 0), [], "A's channel heard something")
        self.assertEqual([m for m in out.sent if m[0] & 0x0F == 0 and m[0] < 0xF0], [])
        self.assertTrue(self.daemon._sampler_cfg.swell._held, "A's held-note tracker was cleared")

    def test_a_font_swap_on_b_sends_b_its_preset_at_the_new_fonts_offset(self):
        out = self.started()
        self.swap_b_font(out)
        self.tick()
        self.assertEqual([m for m in out.sent if m[0] & 0xF0 == 0xC0], [[0xC1, 24]])
        self.assertIn([0xB1, 0, 32], out.sent)

    def test_the_port_is_not_reopened_for_a_swap(self):
        out = self.started()
        sampler_out = self.daemon._sampler_out
        with mock.patch.object(sampler_out, "close_port") as closed, \
                mock.patch.object(sampler_out, "open_port") as opened:
            self.swap_b_font(out)
            self.tick()
        closed.assert_not_called()
        opened.assert_not_called()

    def test_a_marker_rewritten_with_every_offset_unchanged_sends_nothing(self):
        out = self.started()
        self.write_marker((self.font_b, 4096), (self.font_a, 0))
        self.tick()
        self.assertEqual(out.sent, [])

    def test_a_marker_that_loses_bs_font_stops_b_alone(self):
        out = self.started()
        self.write_marker((self.font_a, 0))
        self.tick()
        # B's font left the engine: its notes end (pedal up, notes off) on its
        # channel only, and nothing else goes to either slot.
        self.assertEqual(out.sent, [[0xB1, 64, 0], [0xB1, 123, 0]])
        self.assertIsNone(self.daemon._slot_offset(es.SLOT_B))

    def test_an_empty_marker_rewrite_is_a_swap_not_a_restart(self):
        """Every slot emptied: the engine stays up with a marker that lists no
        font. The router follows it in place and silences both slots."""
        out = self.started()
        sampler_out = self.daemon._sampler_out
        with mock.patch.object(sampler_out, "close_port") as closed, \
                mock.patch.object(sampler_out, "open_port") as opened:
            self.write_marker()
            self.daemon._clock = lambda: 101.0
            self.tick()
        closed.assert_not_called()
        opened.assert_not_called()
        self.assertEqual(self.daemon._marker_fonts, {})
        self.assertIsNone(self.daemon._slot_offset(es.SLOT_B))
        self.assertIsNone(self.daemon._slot_offset(es.SLOT_A))

    def test_a_restart_with_the_same_port_name_still_reasserts_both_slots(self):
        """A restart removes the marker before it writes a new one: the router
        that saw it missing takes the full path, as before."""
        out = self.started()
        self.marker.unlink()
        self.tick()
        out.sent.clear()
        self.write_marker((self.font_a, 0), (self.font_b, 4096))
        self.daemon._clock = lambda: 102.0
        self.tick()
        self.assertEqual([m for m in out.sent if m[0] & 0xF0 == 0xC0], [[0xC0, 0], [0xC1, 0]])

    def test_a_restart_that_keeps_the_port_name_and_never_shows_a_missing_marker_is_reopened(self):
        """12-03: ALSA gave the restarted engine the same client id, so the port
        name is unchanged and our subscription was gone. The marker rewrite alone
        cannot tell that from a swap; the command channel, made anew at each
        engine start, can."""
        out = self.started()
        self.remake_command_channel()          # the engine was restarted ...
        self.write_marker((self.font_a, 0), (self.font_b, 4096))   # ... and wrote its marker
        self.daemon._clock = lambda: 102.0
        closed = out.closed
        self.tick()
        self.assertGreater(out.closed, closed, "the port is reopened")
        self.assertEqual([m for m in out.sent if m[0] & 0xF0 == 0xC0], [[0xC0, 0], [0xC1, 0]])

    def test_a_font_change_on_b_holds_back_no_other_slot(self):
        out = self.started()
        other = make_sf2(Path(self._tmp.name) / "c.sf2", FONT_B)
        self.pick(es.SLOT_B, 8, 24, font=other)
        self.daemon._clock = lambda: 100.0
        self.tick()
        self.assertEqual(self.daemon._slots[es.SLOT_A].settle_until, 0.0)
        self.assertGreater(self.daemon._slots[es.SLOT_B].settle_until, 100.0)

    def test_a_drum_change_on_b_ends_notes_on_bs_channel_only(self):
        out = self.started()
        self.pick(es.SLOT_B, 128, 0)
        self.tick()
        self.assertIn([0xB1, 123, 0], out.sent)
        self.assertIn([0xB1, 11, 127], out.sent)
        self.assertEqual([m for m in out.sent if m[1:2] == [123] and m[0] != 0xB1], [])
        self.assertEqual([m for m in out.sent if m[1:2] == [11] and m[0] != 0xB1], [])

    def test_a_drum_change_on_a_ends_notes_on_as_channel_only(self):
        out = self.started()
        self.pick(es.SLOT_A, 128, 0)
        self.tick()
        self.assertIn([0xB0, 123, 0], out.sent)
        self.assertEqual([m for m in out.sent if m[1:2] == [123] and m[0] != 0xB0], [])

    def test_a_drum_change_on_b_leaves_as_held_notes_alone(self):
        self.started()
        cfg = self.daemon._sampler_cfg.with_routes({routing.device_key(KEYS): "sampler_a"})
        leg = mr.bind_source(KEYS, CLASSIC, sampler=cfg, target=es.SLOT_A)
        self.daemon._emit_to_sampler(leg, [0x90, 60, 90])
        self.assertTrue(cfg.swell._held)
        self.pick(es.SLOT_B, 128, 0)
        self.tick()
        self.assertTrue(self.daemon._sampler_cfg.swell._held, "A's tracker was not cleared")
        self.assertFalse(self.daemon._sampler_cfg.drum)
        self.assertTrue(self.daemon._sampler_cfg.drum_b)

    def test_closing_the_inputs_still_ends_notes_on_all_sixteen_channels(self):
        out = self.started()
        self.daemon._close_inputs()
        self.assertEqual({m[0] & 0x0F for m in out.sent if m[1:2] == [123]}, set(range(16)))


class AnEmptiedAHasNoOffsetBeforeTheMarkerExists(SlotRouter):
    """Sampler A's font is the engine's positional one, offset 0 with no marker
    yet. An emptied A has no font: its notes must not play B's (or the first)."""

    def test_no_marker_and_a_empty_gives_a_no_offset(self):
        self.pick(es.SLOT_A, 0, 0)
        self.write_marker((self.font_a, 0))
        self.start()
        self.settled()
        es._write_choice_text(f"{es.A_EMPTY}\n", es.SLOT_A)
        os.utime(es.choice_file(es.SLOT_A), (1_700_300_000, 1_700_300_000))
        self.marker.unlink()
        self.tick()
        self.assertIsNone(self.daemon._marker_fonts)
        self.assertIsNone(self.daemon._slots[es.SLOT_A].font)
        self.assertIsNone(self.daemon._slot_offset(es.SLOT_A))

    def test_no_marker_and_a_with_a_font_is_still_offset_zero(self):
        self.pick(es.SLOT_A, 0, 0)
        self.start()
        self.marker.unlink(missing_ok=True)
        self.daemon._marker_fonts = None
        self.assertEqual(self.daemon._slot_offset(es.SLOT_A), 0)

    def test_a_note_routed_to_an_emptied_a_is_dropped_before_the_marker_exists(self):
        self.pick(es.SLOT_A, 0, 0)
        out = self.start()
        self.settled()
        es._write_choice_text(f"{es.A_EMPTY}\n", es.SLOT_A)
        os.utime(es.choice_file(es.SLOT_A), (1_700_300_000, 1_700_300_000))
        self.marker.unlink(missing_ok=True)
        self.tick()
        out.sent.clear()
        cfg = self.daemon._sampler_cfg.with_routes({routing.device_key(KEYS): "sampler_a"})
        leg = mr.bind_source(KEYS, CLASSIC, sampler=cfg, target=es.SLOT_A)
        self.daemon._emit_to_sampler(leg, [0x90, 60, 90])
        self.assertEqual([m for m in out.sent if m[0] & 0xF0 == 0x90], [])


class AnInstantSwapUsesTheMarkersOffset(SlotRouter):
    def started(self):
        self.pick(es.SLOT_A, 0, 0)
        self.pick(es.SLOT_B, 0, 0)
        self.write_marker((self.font_a, 0), (self.font_b, 4096))
        out = self.start()
        self.settled()
        self.tick()
        out.sent.clear()
        return out

    def test_a_picking_bs_font_sends_the_offset_the_marker_gives_that_font(self):
        out = self.started()
        self.pick(es.SLOT_A, 8, 24, font=self.font_b)
        self.daemon._clock = lambda: 10 ** 9 + 1
        self.tick()
        self.assertEqual(out.sent, self.preset(8, 24, 0, 4096))

    def test_b_picking_as_font_sends_offset_zero_at_once(self):
        out = self.started()
        self.daemon._clock = lambda: 100.0
        self.pick(es.SLOT_B, 0, 24, font=self.font_a)
        self.tick()
        self.assertEqual(out.sent, self.preset(0, 24, 1, 0))

    def test_the_other_slot_is_not_held_back_or_resent(self):
        out = self.started()
        self.daemon._clock = lambda: 100.0
        self.pick(es.SLOT_B, 0, 24, font=self.font_a)
        self.tick()
        self.assertEqual(self.on_channel(out.sent, 0), [])


class EmptyingB(SlotRouter):
    def test_emptying_b_ends_its_notes_and_stops_sending_without_holding_a_back(self):
        self.pick(es.SLOT_A, 0, 0)
        self.pick(es.SLOT_B, 8, 24)
        self.write_marker((self.font_a, 0), (self.font_b, 4096))
        out = self.start()
        self.settled()
        self.tick()
        out.sent.clear()
        es.choice_file(es.SLOT_B).unlink()
        self.daemon._slots[es.SLOT_B].stamp = -1  # the file's mtime moved (it is gone)
        self.tick()
        self.assertIn([0xB1, 123, 0], out.sent)
        self.assertEqual([m for m in out.sent if m[0] & 0x0F == 0 and m[0] < 0xF0], [], "A is not touched")
        self.assertLess(self.daemon._slots[es.SLOT_A].settle_until, self.daemon._clock(), "A is not held back")
        out.sent.clear()
        self.daemon._emit_to_sampler(
            mr.bind_source(KEYS, CLASSIC, sampler=self.daemon._sampler_cfg.with_routes({routing.device_key(KEYS): "sampler_b"}),
                           target=es.SLOT_B), [0x90, 60, 100])
        self.assertEqual(out.sent, [], "nothing plays on a slot with no font")


class EmptyingA(SlotRouter):
    def leg_a(self):
        return mr.bind_source(KEYS, CLASSIC, sampler=self.daemon._sampler_cfg, target=es.SLOT_A)

    def test_emptying_a_ends_its_notes_and_sends_nothing_to_it_while_b_still_plays(self):
        self.pick(es.SLOT_A, 0, 0)
        self.pick(es.SLOT_B, 8, 24)
        self.write_marker((self.font_a, 0), (self.font_b, 4096))
        out = self.start()
        self.settled()
        self.tick()
        out.sent.clear()
        es._write_choice_text(f"{es.A_EMPTY}\n", es.SLOT_A)  # what the Rack's "Empty this slot" writes
        self.write_marker((self.font_b, 4096))  # ... and the engine's swap rewrites
        self.daemon._slots[es.SLOT_A].stamp = -1
        self.tick()
        self.assertIn([0xB0, 123, 0], out.sent, "A's held notes end")
        out.sent.clear()
        self.daemon._emit_to_sampler(self.leg_a(), [0x90, 60, 100])
        self.assertEqual(out.sent, [], "nothing plays on an emptied A: the first font is no longer A's")
        cfg = self.daemon._sampler_cfg.with_routes({routing.device_key(KEYS): "sampler_b"})
        self.daemon._emit_to_sampler(mr.bind_source(KEYS, CLASSIC, sampler=cfg, target=es.SLOT_B), [0x90, 60, 100])
        self.assertTrue(out.sent, "B keeps playing")

    def test_an_emptied_a_is_not_sent_its_level(self):
        self.pick(es.SLOT_A, 0, 0)
        self.write_marker((self.font_a, 0))
        self.start()
        es._write_choice_text(f"{es.A_EMPTY}\n", es.SLOT_A)
        self.write_marker(("/elsewhere/b.sf2", 4096))
        self.daemon._slots[es.SLOT_A].stamp = -1
        self.tick()
        self.assertFalse(self.daemon._slot_ready(es.SLOT_A))


class BsNotesNeedBsFont(SlotRouter):
    def leg_b(self):
        cfg = self.daemon._sampler_cfg.with_routes({routing.device_key(KEYS): "sampler_b"})
        return mr.bind_source(KEYS, CLASSIC, sampler=cfg, target=es.SLOT_B)

    def test_notes_to_b_are_dropped_while_the_engine_has_no_font_for_it(self):
        self.pick(es.SLOT_B, 8, 24)
        self.write_marker((self.font_a, 0))
        out = self.start()
        out.sent.clear()
        self.daemon._emit_to_sampler(self.leg_b(), [0x90, 60, 100])
        self.assertEqual(out.sent, [], "it would sound the first font")

    def test_notes_to_b_play_once_the_marker_lists_its_font(self):
        self.pick(es.SLOT_A, 0, 0)
        self.pick(es.SLOT_B, 8, 24)
        self.write_marker((self.font_a, 0), (self.font_b, 4096))
        out = self.start()
        out.sent.clear()
        self.daemon._emit_to_sampler(self.leg_b(), [0x90, 60, 100])
        self.assertEqual(out.sent, [[0x91, 60, 100]])


class PedalLiftsBeforeNotesEnd(SlotRouter):
    """A note ended while the pedal is down is held by it: the pedal goes up first."""

    def layered(self):
        self.pick(es.SLOT_A, 0, 0)
        self.pick(es.SLOT_B, 8, 24)
        self.write_marker((self.font_a, 0), (self.font_b, 4096))
        self.route(KEYS_KEY, ["sampler_a", "sampler_b"])
        out = self.start()
        self.settled()
        self.tick()
        keys = next(i for i, legs in enumerate(self.daemon._legs) if legs[0].port_name == KEYS)
        for raw in ([0x90, 60, 100], [0xB0, 64, 127]):
            self.daemon._inputs[keys].callback(list(raw))
        self.daemon._drain_queue()
        out.sent.clear()
        return out

    def assert_pedal_first(self, sent, channel):
        mine = [m for m in sent if m[0] & 0x0F == channel and m[0] < 0xF0]
        self.assertIn([0xB0 | channel, 64, 0], mine, mine)
        ends = [i for i, m in enumerate(mine) if m[1:2] == [123] or m[0] & 0xF0 == 0x80]
        self.assertTrue(ends, mine)
        self.assertLess(mine.index([0xB0 | channel, 64, 0]), ends[0], mine)

    def test_unticking_b_lifts_bs_pedal_before_its_notes_end(self):
        out = self.layered()
        self.route(KEYS_KEY, "sampler_a")
        self.tick()
        self.assert_pedal_first(out.sent, 1)
        self.assertNotIn([0xB0, 64, 0], out.sent, "A's leg stays and keeps its pedal")

    def test_emptying_b_lifts_its_pedal_before_its_notes_end(self):
        out = self.layered()
        es.choice_file(es.SLOT_B).unlink()
        self.daemon._slots[es.SLOT_B].stamp = -1
        self.tick()
        self.assert_pedal_first(out.sent, 1)
