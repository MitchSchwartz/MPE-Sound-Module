"""The update's trial boot: scripts/update/mpe_trial.py and autoboot_writer.py.

Temporary directories stand in for /state, /etc/mpe, the home, sysfs and the
device tree; a FAT image made with mkfs.vfat + mcopy stands in for partition 1.
Reboots, the journal and rpi-eeprom-config are commands the tests replace.
Rootless. The FAT tests skip with a reason when mkfs.vfat or mtools is missing
(CI installs them, .github/workflows/test.yml).
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "scripts" / "image"))
sys.path.insert(0, str(REPO / "scripts" / "update"))
import autoboot_writer as ab  # noqa: E402
import mpe_release as rel  # noqa: E402
import mpe_trial as mt  # noqa: E402

CONFIG = REPO / "config"
FAT_TOOLS = ("mkfs.vfat", "mcopy", "mtype")
FAT_MISSING = [t for t in FAT_TOOLS if shutil.which(t) is None]
FAT_SKIP = f"FAT tests need {', '.join(FAT_MISSING)} (CI installs them)"
MTOOLS_ENV = {**os.environ, "MTOOLS_SKIP_CHECK": "1"}
BUILD = 202612150900


def make_fat(path: Path, files: dict[str, bytes], fat: int = 16, kib: int = 65536) -> Path:
    """A FAT image like the flash image's partition 1, holding FILES."""
    subprocess.run(["mkfs.vfat", "-F", str(fat), "-n", "MPEAUTOBOOT", "-C", str(path), str(kib)],
                   check=True, capture_output=True)
    work = path.parent / f"{path.name}.src"
    work.mkdir()
    for name, data in files.items():
        (work / name).write_bytes(data)
        subprocess.run(["mcopy", "-i", str(path), str(work / name), f"::{name}"], check=True,
                       capture_output=True, env=MTOOLS_ENV)
    return path


def mtype(image: Path, name: str) -> bytes:
    return subprocess.run(["mtype", "-i", str(image), f"::{name}"], check=True,
                          capture_output=True, env=MTOOLS_ENV).stdout


# ------------------------------------------------------------ state machine

PENDING = {"from_slot": "a", "to_slot": "b", "build": BUILD, "started": "x", "tryboot_at": 1}
OK = {"result": "ok", "build": BUILD}
RB = {"result": "rolled_back", "build": BUILD, "reason": "Surge did not reach the audio graph",
      "check": "surge"}


class DecideTableTests(unittest.TestCase):
    """pending x trial flag x running slot x result -> action."""

    # (trial, running, result) -> expected action, for an open update whose
    # trial reboot was issued (tryboot_at set, no trial_seen, no commit_started).
    TABLE = {
        (1, "b", None): "check",
        (1, "b", "ok"): "commit",
        (1, "b", "rb"): "rollback",
        (1, "a", None): "rollback",
        (1, "a", "ok"): "rollback",
        (1, "a", "rb"): "rollback",
        (0, "b", None): "commit",
        (0, "b", "ok"): "commit",
        (0, "b", "rb"): "commit",
        (0, "a", None): "restore",
        (0, "a", "ok"): "interrupted",
        (0, "a", "rb"): "restore",
    }
    RESULTS = {None: None, "ok": OK, "rb": RB}

    def test_the_whole_table(self) -> None:
        self.assertEqual(len(self.TABLE), 12)
        for (trial, running, res), want in self.TABLE.items():
            with self.subTest(pending="present", trial=trial, running=running, result=res):
                got, _ = mt.decide(dict(PENDING), trial, running, self.RESULTS[res])
                self.assertEqual(got, want)
            with self.subTest(pending="absent", trial=trial, running=running, result=res):
                got, _ = mt.decide(None, trial, running, self.RESULTS[res])
                self.assertEqual(got, "nothing")

    def test_reasons_on_the_old_slot(self) -> None:
        self.assertEqual(mt.decide(dict(PENDING), 0, "a", RB), ("restore", RB["reason"]))
        self.assertEqual(mt.decide(dict(PENDING), 0, "a", None), ("restore", mt.REASON_NOT_STARTED))
        seen = {**PENDING, "trial_seen": 2}
        self.assertEqual(mt.decide(seen, 0, "a", None), ("restore", mt.REASON_POWER))

    def test_no_trial_reboot_issued_is_an_interrupted_install(self) -> None:
        installed = {k: v for k, v in PENDING.items() if k != "tryboot_at"}
        self.assertEqual(mt.decide(installed, 0, "a", None)[0], "interrupted")

    def test_a_commit_cut_off_on_the_old_sector_is_interrupted_not_restored(self) -> None:
        cut = {**PENDING, "trial_seen": 2, "commit_started": 3}
        self.assertEqual(mt.decide(cut, 0, "a", None)[0], "interrupted")

    def test_an_earlier_updates_result_is_ignored(self) -> None:
        old_ok = {"result": "ok", "build": BUILD - 1}
        self.assertEqual(mt.decide(dict(PENDING), 1, "b", old_ok)[0], "check")
        old_rb = {**RB, "build": BUILD - 1}
        self.assertEqual(mt.decide(dict(PENDING), 0, "a", old_rb),
                         ("restore", mt.REASON_NOT_STARTED))

    def test_an_unreadable_trial_flag_never_commits_on_the_new_slot(self) -> None:
        self.assertEqual(mt.decide(dict(PENDING), None, "b", None)[0], "nothing")
        self.assertEqual(mt.decide(dict(PENDING), None, "a", RB)[0], "restore")

    def test_not_an_ab_boot_does_nothing(self) -> None:
        self.assertEqual(mt.decide(dict(PENDING), 1, None, None)[0], "nothing")


# ----------------------------------------------------------------- autoboot

@unittest.skipIf(FAT_MISSING, FAT_SKIP)
class AutobootWriterTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)

    def image(self, data: bytes, fat: int = 16) -> Path:
        return make_fat(self.tmp / f"p1-{fat}.img", {"autoboot.txt": data}, fat=fat)

    def assertOnlyTheSectorChanged(self, before: bytes, after: bytes, image: Path) -> None:
        with open(image, "rb") as f:
            offset, _ = ab.locate(f.fileno())
        self.assertEqual(len(before), len(after))
        diff = [i for i in range(len(before)) if before[i] != after[i]] if before != after else []
        self.assertTrue(diff, "nothing was written")
        self.assertGreaterEqual(min(diff), offset)
        self.assertLess(max(diff), offset + 512)

    def flip(self, start: tuple[int, int], fat: int) -> None:
        img = self.image(rel.autoboot_txt(*start), fat)
        before = img.read_bytes()
        self.assertTrue(ab.write(img, start[1]))
        after = img.read_bytes()
        got = mtype(img, "autoboot.txt")
        self.assertEqual(len(got), 512)
        self.assertEqual(got, rel.autoboot_txt(start[1], start[0]))
        self.assertEqual(ab.read(img), (start[1], start[0]))
        self.assertOnlyTheSectorChanged(before, after, img)
        if shutil.which("fsck.vfat"):
            p = subprocess.run(["fsck.vfat", "-n", str(img)], capture_output=True, text=True)
            self.assertEqual(p.returncode, 0, p.stdout + p.stderr)

    def test_a_to_b_on_fat16(self) -> None:
        self.flip((2, 3), 16)

    def test_b_to_a_on_fat16(self) -> None:
        self.flip((3, 2), 16)

    def test_a_to_b_on_fat32(self) -> None:
        self.flip((2, 3), 32)

    def test_already_right_writes_nothing(self) -> None:
        img = self.image(rel.autoboot_txt(3, 2))
        before = img.read_bytes()
        self.assertFalse(ab.write(img, 3))
        self.assertEqual(img.read_bytes(), before)

    def test_a_file_that_is_not_512_bytes_is_refused_untouched(self) -> None:
        short = rel.autoboot_txt(2, 3)[:300]
        img = self.image(short)
        before = img.read_bytes()
        with self.assertRaisesRegex(ab.AutobootError, "300 bytes"):
            ab.write(img, 3)
        self.assertEqual(img.read_bytes(), before)

    def test_a_512_byte_file_that_is_not_autoboot_is_refused_untouched(self) -> None:
        img = self.image(b"#" * 511 + b"\n")
        before = img.read_bytes()
        with self.assertRaises(ab.AutobootError):
            ab.write(img, 3)
        self.assertEqual(img.read_bytes(), before)

    def test_a_partition_without_autoboot_is_refused(self) -> None:
        img = make_fat(self.tmp / "other.img", {"config.txt": b"x" * 512})
        with self.assertRaisesRegex(ab.AutobootError, "not in the root directory"):
            ab.write(img, 3)


# --------------------------------------------------------- the device fakes

def _direct_io_dir() -> Path | None:
    """A directory whose filesystem accepts O_DIRECT (tmpfs does not), so the
    writer's O_DIRECT path runs as on a block device."""
    for cand in (Path(__file__).resolve().parent, Path.home() / ".cache"):
        try:
            d = Path(tempfile.mkdtemp(prefix=".odirect-", dir=cand))
        except OSError:
            continue
        probe = d / "probe"
        probe.write_bytes(b"\0" * 4096)
        try:
            os.close(os.open(probe, os.O_RDONLY | getattr(os, "O_DIRECT", 0)))
            if getattr(os, "O_DIRECT", 0):
                return d
        except OSError:
            pass
        shutil.rmtree(d)
    return None


class AutobootWriterDirectIOTests(AutobootWriterTests):
    """The same flips with O_DIRECT really in use. On tmpfs the writer falls back
    to buffered I/O, which hid an unaligned O_DIRECT read that failed on the Pi."""

    def setUp(self) -> None:
        d = _direct_io_dir()
        if d is None:
            self.skipTest("no filesystem here accepts O_DIRECT")
        self.tmp = d
        self.addCleanup(shutil.rmtree, self.tmp)

    def test_the_device_really_uses_o_direct(self) -> None:
        img = self.image(rel.autoboot_txt(2, 3))
        dev = ab._Device(img, write=True)
        try:
            self.assertTrue(dev.direct)
        finally:
            dev.close()


class Device:
    """A fake appliance: /state, /etc/mpe, a home, the device tree, sysfs, /dev."""

    def __init__(self, base: Path, running: str = "a", trial: int = 0,
                 build: int = BUILD) -> None:
        self.base = base
        self.state = base / "state"
        self.home = base / "home" / "player"
        self.etc = base / "etc-mpe"
        self.dt = base / "dt"
        self.sys = base / "sys"
        self.dev = base / "dev"
        self.calls = base / "calls.log"
        self.run_dir = base / "run-mpe"
        self.run_dir.mkdir()
        for d in (self.state / "boot", self.home, self.etc, self.dt, self.sys / "block", self.dev,
                  base / "by-partlabel"):
            d.mkdir(parents=True, exist_ok=True)
        (base / "cmdline").write_text("")
        (base / "mounts").write_text("proc /proc proc rw 0 0\n")
        (base / "boot.env").write_text("MPE_SLOT=a\nMPE_SYSTEM_DEV=/dev/mmcblk0p4\n")
        (self.dt / "boot-mode").write_bytes((1).to_bytes(4, "big"))
        self.set_boot(running, trial, build)
        # settings
        (self.home / ".patch_browser_favorites.json").write_text('{"fav": 1}')
        (self.home / ".patch_browser_ui.json").write_text('{"theme": "dark"}')
        (self.home / ".patch_browser_calibration_backups").mkdir()
        (self.home / ".patch_browser_calibration_backups" / "b.json").write_text("{}")
        (self.home / ".mpe" / "looper-clips").mkdir(parents=True)
        (self.home / ".mpe" / "looper-clips" / "clip.wav").write_bytes(b"RIFF")
        (self.etc / "mpe.env").write_text("MPE_PI_USER=player\nMPE_JACK_BUFFER=128\n")
        (self.state / "boot" / "mpe-device.txt").write_text("# dsi\n")

    def set_boot(self, running: str, trial: int | None, build: int = BUILD) -> None:
        (self.base / "cmdline").write_text(f"boot=mpe mpe.slot={running} quiet\n")
        if trial is None:
            (self.dt / "tryboot").unlink(missing_ok=True)
        else:
            (self.dt / "tryboot").write_bytes(trial.to_bytes(4, "big"))
        (self.base / "release.json").write_text(json.dumps({"build": build}))

    def ctx(self, **kw) -> mt.Ctx:
        log = shutil.which("sh")
        assert log
        rec = lambda tag: ["sh", "-c", f'echo "{tag} $*" >> "{self.calls}"', "x"]  # noqa: E731
        defaults = dict(
            state_dir=self.state, cmdline=self.base / "cmdline", dt_bootloader=self.dt,
            release_json=self.base / "release.json", boot_env=self.base / "boot.env",
            sys_dir=self.sys, dev_root=self.dev, dev_dir=self.base / "by-partlabel",
            mounts=self.base / "mounts", etc_mpe=self.etc, home=self.home,
            tryboot_cmd=rec("tryboot"), reboot_cmd=rec("reboot"),
            journal_cmd=["sh", "-c", 'for i in 1 2 3; do echo "journal line $i"; done'],
            boot_order_cmd=["sh", "-c", "echo BOOT_ORDER=0xf41"])
        defaults.update(self.install_plumbing())
        defaults.update(kw)
        return mt.Ctx(**defaults)

    def install_plumbing(self) -> dict:
        """Where the progress and cancel files go, and no real waiting."""  # noqa
        want = dict(run_dir=self.run_dir, usb_root=self.base / "usb", restart_delay_s=0.0,
                    cancel_poll_s=0.0, sleep=lambda _s: None, mono=time.monotonic)
        return {k: v for k, v in want.items() if k in mt.Ctx.__dataclass_fields__}

    def calls_made(self) -> list[str]:
        return self.calls.read_text().splitlines() if self.calls.exists() else []

    def pending(self) -> dict | None:
        return mt.read_json(self.state / "mpe" / "update" / "pending.json")

    def result(self) -> dict | None:
        return mt.read_json(self.state / "mpe" / "update" / "last-result.json")

    def write_pending(self, **extra) -> None:
        mt.write_json(self.state / "mpe" / "update" / "pending.json",
                      {"from_slot": "a", "to_slot": "b", "build": BUILD, "started": "t", **extra})

    def progress(self) -> dict | None:
        return mt.read_json(self.run_dir / "update-progress.json")

    def add_usb_disk(self, name: str = "sda", fat: bool = True) -> None:
        real = self.sys / "devices" / "platform" / "usb1" / "1-1" / "block" / name
        (real / f"{name}1").mkdir(parents=True)
        (real / f"{name}1" / "partition").write_text("1\n")
        (self.sys / "block" / name).symlink_to(real)
        sector = bytearray(512)
        if fat:
            sector[82:87] = b"FAT32"
            sector[510:512] = b"\x55\xaa"
        (self.dev / f"{name}1").write_bytes(bytes(sector))
        (self.dev / name).write_bytes(bytes(512))


class DeviceTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.d = Device(self.tmp)


# ----------------------------------------------------------------- snapshot

class SnapshotTests(DeviceTestCase):
    def test_restore_puts_the_settings_back_and_nothing_else(self) -> None:
        d = self.d
        ui_mode = os.stat(d.home / ".patch_browser_ui.json").st_mode & 0o777
        snap = mt.take_snapshot(d.ctx(), BUILD)
        self.assertEqual(snap.name, f"pre-{BUILD}")
        os.chmod(d.home / ".patch_browser_ui.json", 0o600)
        # What a new release might do in its trial:
        (d.home / ".patch_browser_favorites.json").write_text('{"fav": 2, "format": 9}')
        (d.home / ".patch_browser_ui.json").unlink()
        (d.home / ".patch_browser_scenes.json").write_text("{}")         # absent before
        (d.etc / "mpe.env").write_text("MPE_PI_USER=player\nMPE_JACK_BUFFER=64\n")
        (d.state / "boot" / "mpe-device.txt").write_text("# changed\n")
        (d.home / ".mpe" / "looper-clips" / "clip.wav").write_bytes(b"NEW CLIP")
        (d.home / ".patch_browser_calibration_backups" / "b.json").write_text("new")

        count = mt.restore_snapshot(snap)

        self.assertEqual((d.home / ".patch_browser_favorites.json").read_text(), '{"fav": 1}')
        self.assertEqual((d.home / ".patch_browser_ui.json").read_text(), '{"theme": "dark"}')
        self.assertEqual(os.stat(d.home / ".patch_browser_ui.json").st_mode & 0o777, ui_mode)
        self.assertFalse((d.home / ".patch_browser_scenes.json").exists())
        self.assertIn("MPE_JACK_BUFFER=128", (d.etc / "mpe.env").read_text())
        self.assertEqual((d.state / "boot" / "mpe-device.txt").read_text(), "# dsi\n")
        # Not settings: recordings and backup folders are never touched.
        self.assertEqual((d.home / ".mpe" / "looper-clips" / "clip.wav").read_bytes(), b"NEW CLIP")
        self.assertEqual((d.home / ".patch_browser_calibration_backups" / "b.json").read_text(),
                         "new")
        self.assertEqual(count, 4)

    def test_mode_is_restored(self) -> None:
        d = self.d
        os.chmod(d.home / ".patch_browser_favorites.json", 0o600)
        snap = mt.take_snapshot(d.ctx(), BUILD)
        os.chmod(d.home / ".patch_browser_favorites.json", 0o666)
        mt.restore_snapshot(snap)
        self.assertEqual(os.stat(d.home / ".patch_browser_favorites.json").st_mode & 0o777, 0o600)

    def test_the_settings_list_is_the_capture_list(self) -> None:
        names = mt.settings_names(mt.SETTINGS_LIST)
        self.assertIn(".patch_browser_favorites.json", names)
        self.assertIn(".patch_browser_last_patch.json", names)
        self.assertNotIn(".mpe/looper-clips", names)
        self.assertNotIn(".local/share/Surge XT", names)

    def test_the_snapshot_lists_every_copy(self) -> None:
        snap = mt.take_snapshot(self.d.ctx(), BUILD)
        manifest = json.loads((snap / "manifest.json").read_text())
        copies = {e["copy"] for e in manifest["entries"] if "copy" in e}
        self.assertEqual(copies, {"home/.patch_browser_favorites.json",
                                  "home/.patch_browser_ui.json", "etc-mpe/mpe.env",
                                  "state-boot/mpe-device.txt"})
        for c in copies:
            self.assertTrue((snap / c).is_file(), c)


# ---------------------------------------------------- rollback-restore (boot)

class BootTests(DeviceTestCase):
    def prepare(self, **pending_extra) -> mt.Ctx:
        ctx = self.d.ctx()
        mt.take_snapshot(ctx, BUILD)
        self.d.write_pending(**pending_extra)
        (self.d.home / ".patch_browser_favorites.json").write_text('{"fav": "trial"}')
        return ctx

    def assertRestored(self, reason: str, check: str = "") -> None:
        self.assertEqual((self.d.home / ".patch_browser_favorites.json").read_text(), '{"fav": 1}')
        self.assertEqual(self.d.result(), {"result": "rolled_back", "build": BUILD,
                                           "reason": reason, "check": check, "restored": True})
        self.assertIsNone(self.d.pending())
        self.assertFalse((self.d.state / "mpe" / "update" / f"pre-{BUILD}").exists())
        self.assertEqual(mt.status(self.d.ctx())["message"], f"Rolled back: {reason}")

    def test_after_a_failed_check_the_reason_and_check_are_kept(self) -> None:
        ctx = self.prepare(tryboot_at=1, trial_seen=2)
        mt.write_json(ctx.result_path, RB)
        mt.boot(ctx)
        self.assertRestored(RB["reason"], "surge")

    def test_a_trial_that_never_reached_userspace_did_not_finish_starting(self) -> None:
        ctx = self.prepare(tryboot_at=1)
        mt.boot(ctx)
        self.assertRestored(mt.REASON_NOT_STARTED)

    def test_a_trial_cut_after_it_started_is_power_lost(self) -> None:
        ctx = self.prepare(tryboot_at=1, trial_seen=2)
        mt.boot(ctx)
        self.assertRestored(mt.REASON_POWER)

    def test_on_the_trial_slot_it_only_records_the_trial(self) -> None:
        ctx = self.prepare(tryboot_at=1)
        self.d.set_boot("b", 1)
        mt.boot(ctx)
        self.assertTrue(self.d.pending()["trial_seen"])
        self.assertEqual((self.d.home / ".patch_browser_favorites.json").read_text(),
                         '{"fav": "trial"}')
        self.assertIsNone(self.d.result())

    def test_an_install_with_no_trial_is_left_for_finish(self) -> None:
        ctx = self.prepare()
        mt.boot(ctx)
        self.assertEqual(self.d.pending()["build"], BUILD)
        self.assertEqual((self.d.home / ".patch_browser_favorites.json").read_text(),
                         '{"fav": "trial"}')
        self.assertEqual(mt.status(ctx), {"state": "interrupted", "build": BUILD,
                                          "message": "Install interrupted. Tap to finish"})

    def test_a_cut_commit_restores_once_then_waits_for_finish(self) -> None:
        ctx = self.prepare(tryboot_at=1, trial_seen=2, commit_started=3)
        mt.boot(ctx)
        self.assertEqual((self.d.home / ".patch_browser_favorites.json").read_text(), '{"fav": 1}')
        p = self.d.pending()
        self.assertNotIn("tryboot_at", p)
        self.assertNotIn("commit_started", p)
        self.assertEqual(mt.status(ctx)["state"], "interrupted")
        # The owner changes a setting; the next boot must not take it back.
        (self.d.home / ".patch_browser_favorites.json").write_text('{"fav": "mine"}')
        mt.boot(ctx)
        self.assertEqual((self.d.home / ".patch_browser_favorites.json").read_text(),
                         '{"fav": "mine"}')

    def test_nothing_open_does_nothing(self) -> None:
        mt.boot(self.d.ctx())
        self.assertIsNone(self.d.result())
        self.assertEqual(mt.status(self.d.ctx()), {"state": "idle"})


# ------------------------------------------------------------ commit/rollback

@unittest.skipIf(FAT_MISSING, FAT_SKIP)
class CommitTests(DeviceTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.img = make_fat(self.d.dev / "mmcblk0p1", {"autoboot.txt": rel.autoboot_txt(2, 3)})
        uevent = self.d.sys / "class" / "block" / "mmcblk0p1" / "uevent"
        uevent.parent.mkdir(parents=True)
        uevent.write_text("MAJOR=179\nMINOR=1\nDEVNAME=mmcblk0p1\nDEVTYPE=partition\n"
                          "PARTN=1\nPARTNAME=mpe-autoboot\n")
        self.ctx = self.d.ctx()
        mt.take_snapshot(self.ctx, BUILD)
        self.d.write_pending(tryboot_at=1, trial_seen=2)
        self.d.set_boot("b", 1)

    def test_commit_boots_the_new_slot_and_closes_the_update(self) -> None:
        self.assertEqual(mt.commit(self.ctx), 0)
        self.assertEqual(ab.read(self.img), (3, 2))
        self.assertEqual(self.d.result(), {"result": "ok", "build": BUILD})
        self.assertIsNone(self.d.pending())
        self.assertFalse((self.d.state / "mpe" / "update" / f"pre-{BUILD}").exists())
        self.assertEqual(self.d.calls_made(), [])  # commit never reboots

    def test_commit_from_b_boots_a(self) -> None:
        mt.write_json(self.ctx.pending_path, {"from_slot": "b", "to_slot": "a", "build": BUILD,
                                              "started": "t", "tryboot_at": 1})
        self.img.unlink()
        shutil.rmtree(self.d.dev / "mmcblk0p1.src")
        make_fat(self.img, {"autoboot.txt": rel.autoboot_txt(3, 2)})
        self.d.set_boot("a", 1)
        mt.commit(self.ctx)
        self.assertEqual(ab.read(self.img), (2, 3))

    def test_the_partition_must_be_labelled_mpe_autoboot(self) -> None:
        (self.d.sys / "class" / "block" / "mmcblk0p1" / "uevent").write_text("PARTNAME=mpe-boot-a\n")
        with self.assertRaisesRegex(mt.TrialError, "not labelled mpe-autoboot"):
            mt.commit(self.ctx)
        self.assertEqual(ab.read(self.img), (2, 3))
        self.assertIsNone(self.d.result())

    def test_a_mounted_partition_is_refused(self) -> None:
        (self.d.base / "mounts").write_text(f"{self.img} /mnt vfat rw 0 0\n")
        with self.assertRaisesRegex(mt.TrialError, "mounted"):
            mt.commit(self.ctx)
        self.assertEqual(ab.read(self.img), (2, 3))

    def test_a_failed_sector_write_leaves_the_update_open(self) -> None:
        with mock.patch.object(ab, "write", side_effect=ab.AutobootError("boom")):
            with self.assertRaises(mt.TrialError):
                mt.commit(self.ctx)
        self.assertTrue(self.d.pending()["commit_started"])
        self.assertIsNone(self.d.result())
        self.assertTrue((self.d.state / "mpe" / "update" / f"pre-{BUILD}").is_dir())

    def test_nothing_to_commit_on_the_old_slot(self) -> None:
        self.d.set_boot("a", 0)
        with self.assertRaises(mt.TrialError):
            mt.commit(self.ctx)
        self.assertEqual(ab.read(self.img), (2, 3))


class RollbackTests(DeviceTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.ctx = self.d.ctx()
        self.d.write_pending(tryboot_at=1, trial_seen=2)
        self.d.set_boot("b", 1)

    def test_rollback_records_saves_the_journal_and_reboots_plainly(self) -> None:
        self.assertEqual(mt.rollback(self.ctx, "audio", "the output meter is not running", False), 0)
        self.assertEqual(self.d.result(), {"result": "rolled_back", "build": BUILD,
                                           "reason": "the output meter is not running",
                                           "check": "audio"})
        log = (self.d.state / "mpe" / "update" / f"trial-{BUILD}.log").read_text()
        self.assertIn("journal line 3", log)
        self.assertEqual(self.d.calls_made(), ["reboot "])
        self.assertIsNotNone(self.d.pending())  # the old slot's restore closes it

    def test_if_unresolved_acts_only_on_an_open_trial(self) -> None:
        mt.rollback(self.ctx, None, None, True)
        self.assertEqual(self.d.result()["reason"], mt.REASON_UNFINISHED)
        self.assertEqual(self.d.result()["check"], "deadline")
        self.assertEqual(len(self.d.calls_made()), 1)
        # A second call (the ExecStopPost after the check's own rollback) does nothing.
        mt.rollback(self.ctx, None, None, True)
        self.assertEqual(len(self.d.calls_made()), 1)

    def test_if_unresolved_after_a_commit_does_nothing(self) -> None:
        mt.remove(self.ctx.pending_path)
        mt.rollback(self.ctx, None, None, True)
        self.assertEqual(self.d.calls_made(), [])
        self.assertIsNone(self.d.result())

    def test_rollback_is_refused_on_the_old_slot(self) -> None:
        self.d.set_boot("a", 0)
        with self.assertRaises(mt.TrialError):
            mt.rollback(self.ctx, "x", "y", False)
        self.assertEqual(self.d.calls_made(), [])


class IdentityTests(DeviceTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.d.write_pending(tryboot_at=1)

    def test_the_trial_of_the_pending_build_passes(self) -> None:
        self.d.set_boot("b", 1, BUILD)
        self.assertEqual(mt.identity(self.d.ctx()), [])

    def test_each_mismatch_is_named(self) -> None:
        for running, trial, build, word in (("a", 1, BUILD, "slot"), ("b", 0, BUILD, "trial flag"),
                                            ("b", 1, BUILD + 1, "build")):
            with self.subTest(word=word):
                self.d.set_boot(running, trial, build)
                problems = mt.identity(self.d.ctx())
                self.assertEqual(len(problems), 1, problems)
                self.assertIn(word, problems[0])


# ---------------------------------------------------------- start and finish

class UsbGuardTests(DeviceTestCase):
    def guard(self, order: str = "0xf41", **kw) -> None:
        mt.usb_guard(self.d.ctx(boot_order_cmd=["sh", "-c", f"echo BOOT_ORDER={order}"], **kw))

    def test_no_usb_disk_passes_whatever_the_order(self) -> None:
        self.guard("0xf14")

    def test_sd_first_with_a_usb_disk_passes(self) -> None:
        self.d.add_usb_disk()
        self.guard("0xf41")

    def test_usb_first_with_a_bootable_usb_disk_is_refused(self) -> None:
        self.d.add_usb_disk()
        with self.assertRaisesRegex(mt.TrialError, "USB boots first.*sda"):
            self.guard("0xf14")

    def test_an_unreadable_boot_order_counts_as_usb_first(self) -> None:
        self.d.add_usb_disk()
        with self.assertRaisesRegex(mt.TrialError, "could not be read"):
            mt.usb_guard(self.d.ctx(boot_order_cmd=["sh", "-c", "exit 1"]))

    def test_a_usb_disk_without_fat_is_not_bootable(self) -> None:
        self.d.add_usb_disk(fat=False)
        self.guard("0xf14")

    def test_booted_from_usb_another_usb_disk_is_refused(self) -> None:
        (self.d.base / "boot.env").write_text("MPE_SYSTEM_DEV=/dev/sda4\n")
        (self.d.dt / "boot-mode").write_bytes((4).to_bytes(4, "big"))
        self.d.add_usb_disk("sda")
        self.guard("0xf41")  # the boot disk itself is not "another" disk
        self.d.add_usb_disk("sdb")
        with self.assertRaisesRegex(mt.TrialError, "sdb"):
            self.guard("0xf41")


class StartTests(DeviceTestCase):
    def start(self, install_rc: int = 0, **ctx_kw) -> int:
        ctx = self.d.ctx(**ctx_kw)
        with mock.patch.object(mt, "release_identity", return_value=(BUILD, SHA), create=True), \
                mock.patch.object(mt.upd, "install", return_value=install_rc) as inst:
            self.install = inst
            return mt.start(ctx, "https://example.invalid/mpe.mpeu")

    def test_start_snapshots_installs_records_and_trial_boots(self) -> None:
        mt.write_json(self.d.state / "mpe" / "update" / "last-result.json",
                      {"result": "ok", "build": 1})
        self.assertEqual(self.start(), 0)
        p = self.d.pending()
        self.assertEqual((p["from_slot"], p["to_slot"], p["build"]), ("a", "b", BUILD))
        self.assertTrue(p["started"] and p["tryboot_at"])
        self.assertTrue((self.d.state / "mpe" / "update" / f"pre-{BUILD}" / "manifest.json").is_file())
        self.assertIsNone(self.d.result())
        self.assertEqual(self.d.calls_made(), ["tryboot "])
        self.assertEqual(self.install.call_args.args[0].source, "https://example.invalid/mpe.mpeu")
        self.assertFalse(self.install.call_args.args[0].allow_unsigned)

    def test_the_trial_reboot_command_is_the_tryboot_one(self) -> None:
        cmd = mt.Ctx().tryboot_cmd
        self.assertEqual(cmd, ["systemctl", "--reboot-argument=0 tryboot", "reboot"])
        self.assertEqual(mt.Ctx().reboot_cmd, ["systemctl", "reboot"])

    def test_a_failed_install_writes_no_pending_and_does_not_reboot(self) -> None:
        self.assertEqual(self.start(install_rc=7), 7)
        self.assertIsNone(self.d.pending())
        self.assertEqual(self.d.calls_made(), [])
        self.assertFalse((self.d.state / "mpe" / "update" / f"pre-{BUILD}").exists())

    def test_a_usb_disk_stops_it_before_anything_is_written(self) -> None:
        self.d.add_usb_disk()
        with self.assertRaises(mt.TrialError):
            self.start(boot_order_cmd=["sh", "-c", "echo BOOT_ORDER=0xf14"])
        self.install.assert_not_called()
        self.assertFalse((self.d.state / "mpe" / "update").exists())

    def test_a_failed_reboot_takes_back_tryboot_at(self) -> None:
        with self.assertRaises(mt.TrialError):
            self.start(tryboot_cmd=["sh", "-c", "exit 3"])
        p = self.d.pending()
        self.assertNotIn("tryboot_at", p)
        self.assertEqual(mt.decide(p, 0, "a", None)[0], "interrupted")

    def test_never_while_a_trial_is_open(self) -> None:
        self.d.set_boot("a", 1)
        self.d.write_pending()
        with self.assertRaisesRegex(mt.TrialError, "trial boot"):
            self.start()
        self.install.assert_not_called()

    def test_a_committed_trial_session_still_installs(self) -> None:
        """The tryboot flag stays 1 for the whole session after the commit closed
        the update (pending.json gone). Refusing on the flag alone turned away
        every install until a restart (2026-12-16, on hardware)."""
        self.d.set_boot("a", 1)
        mt.write_json(self.d.state / "mpe" / "update" / "last-result.json",
                      {"result": "ok", "build": 1})
        self.assertEqual(self.start(), 0)
        self.install.assert_called_once()
        self.assertEqual(self.d.pending()["to_slot"], "b")


SHA = "a" * 64


class StartRequestTests(DeviceTestCase):
    """Request v2: the build and manifest checks, the source stick's own disk."""

    def start(self, source: str = "https://example.invalid/mpe.mpeu", install_rc: int = 0,
              identity=(BUILD, SHA), **kw) -> int:
        ctx_kw = {k: kw.pop(k) for k in list(kw) if k not in ("expect_build", "expect_sha")}
        ctx = self.d.ctx(**ctx_kw)
        with mock.patch.object(mt, "release_identity", return_value=identity, create=True), \
                mock.patch.object(mt.upd, "install", return_value=install_rc) as inst, \
                contextlib.redirect_stdout(io.StringIO()):
            self.install = inst
            return mt.start(ctx, source, 0, **kw)

    def assertNothingWritten(self) -> None:
        self.install.assert_not_called()
        self.assertFalse((self.d.state / "mpe" / "update").exists())
        self.assertEqual(os.listdir(self.d.run_dir), [])
        self.assertEqual(self.d.calls_made(), [])

    def test_a_manifest_sha256_that_differs_exits_15_and_writes_nothing(self) -> None:
        with self.assertRaises(mt.TrialError) as cm:
            self.start(expect_build=BUILD, expect_sha="b" * 64)
        self.assertEqual(cm.exception.code, 15)
        self.assertEqual(mt.EXIT_MISMATCH, 15)
        self.assertNothingWritten()

    def test_a_build_that_differs_exits_15_and_writes_nothing(self) -> None:
        with self.assertRaises(mt.TrialError) as cm:
            self.start(expect_build=BUILD + 1, expect_sha=SHA)
        self.assertEqual(cm.exception.code, 15)
        self.assertNothingWritten()

    def test_a_matching_request_installs(self) -> None:
        self.assertEqual(self.start(expect_build=BUILD, expect_sha=SHA), 0)
        self.install.assert_called_once()
        self.assertEqual(self.d.calls_made(), ["tryboot "])

    def test_a_request_without_build_or_sha_still_installs(self) -> None:
        self.assertEqual(self.start(), 0)

    def usb_source(self, dev: str = "sda1") -> str:
        return str(self.d.base / "usb" / dev / "MPE-Update" / "mpe.mpeu")

    def test_the_source_sticks_own_disk_passes_the_first_guard(self) -> None:
        self.d.add_usb_disk("sda")
        ctx = self.d.ctx(boot_order_cmd=["sh", "-c", "echo BOOT_ORDER=0xf14"])
        with self.assertRaises(mt.TrialError):
            mt.usb_guard(ctx)  # alone, the stick would refuse
        mt.usb_guard(ctx, also_exclude=mt.source_disk(ctx, self.usb_source("sda1")))
        # in start(): the install runs, and only the pre-reboot guard refuses
        with self.assertRaises(mt.TrialError):
            self.start(self.usb_source("sda1"),
                       boot_order_cmd=["sh", "-c", "echo BOOT_ORDER=0xf14"])
        self.install.assert_called_once()

    def test_a_second_fat_disk_still_refuses_the_first_guard(self) -> None:
        self.d.add_usb_disk("sda")
        self.d.add_usb_disk("sdb")
        with self.assertRaisesRegex(mt.TrialError, "sdb"):
            self.start(self.usb_source("sda1"),
                       boot_order_cmd=["sh", "-c", "echo BOOT_ORDER=0xf14"])
        self.install.assert_not_called()
        self.assertFalse((self.d.state / "mpe" / "update").exists())

    def test_the_pre_reboot_guard_does_not_exclude_the_source_disk(self) -> None:
        self.d.add_usb_disk("sda")
        with self.assertRaisesRegex(mt.TrialError, "sda") as cm:
            self.start(self.usb_source("sda1"),
                       boot_order_cmd=["sh", "-c", "echo BOOT_ORDER=0xf14"])
        self.assertEqual(cm.exception.code, mt.EXIT_USB)
        # the install ran (first guard passed); the second guard refused before the reboot
        self.install.assert_called_once()
        self.assertEqual(self.d.calls_made(), [])
        self.assertEqual(self.d.progress()["error"]["code"], mt.EXIT_USB)

    def test_the_source_disk_is_found_from_the_mount_table_too(self) -> None:
        self.d.add_usb_disk("sdc")
        (self.d.base / "mounts").write_text(
            f"/dev/sdc1 {self.d.base}/elsewhere vfat rw 0 0\n")
        src = str(self.d.base / "elsewhere" / "MPE-Update" / "mpe.mpeu")
        self.assertEqual(mt.source_disk(self.d.ctx(), src), "sdc")
        self.assertEqual(mt.source_disk(self.d.ctx(), "https://example.invalid/x"), None)


class AllowUnsignedTests(DeviceTestCase):
    def settings(self, text: str, mode: int = 0o644) -> None:
        path = self.d.state / "mpe" / "update" / "settings.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        os.chmod(path, mode)

    def allow(self) -> bool:
        return mt.install_args(self.d.ctx(), "x.mpeu", 0).allow_unsigned

    def test_no_settings_file_means_signed_only(self) -> None:
        self.assertIs(self.allow(), False)

    def test_settings_json_turns_it_on(self) -> None:
        self.settings('{"schema": 1, "beta": false, "allow_unsigned": true}')
        self.assertIs(self.allow(), True)

    def test_anything_but_true_is_off(self) -> None:
        for text in ('{"allow_unsigned": "true"}', '{"allow_unsigned": 1}', "not json", "[]"):
            with self.subTest(text=text):
                self.settings(text)
                self.assertIs(self.allow(), False)

    def test_a_group_writable_settings_file_is_not_root_owned_state(self) -> None:
        self.settings('{"allow_unsigned": true}', mode=0o664)
        self.assertIs(self.allow(), False)

    def run_main(self, request: dict) -> mock.MagicMock:
        req = self.d.base / "update-request.json"
        req.write_text(json.dumps(request))
        with mock.patch.object(mt, "start", return_value=0) as start, \
                mock.patch.object(mt, "finish", return_value=0) as finish:
            rc = mt.main(["--state-dir", str(self.d.state), "start", "--request", str(req)])
        self.assertEqual(rc, 0)
        self.start_mock, self.finish_mock = start, finish
        return start

    def test_a_request_cannot_turn_it_on(self) -> None:
        self.run_main({"source": "x.mpeu", "allow_unsigned": True})
        self.assertIs(self.allow(), False)
        self.assertNotIn("allow_unsigned", self.start_mock.call_args.kwargs)


class RequestDispatchTests(DeviceTestCase):
    def run_main(self, request: dict) -> int:
        req = self.d.base / "update-request.json"
        req.write_text(json.dumps(request))
        with mock.patch.object(mt, "start", return_value=0) as start, \
                mock.patch.object(mt, "finish", return_value=0) as finish:
            rc = mt.main(["--state-dir", str(self.d.state), "start", "--request", str(req)])
        self.start_mock, self.finish_mock = start, finish
        return rc

    def test_action_finish_runs_finish(self) -> None:
        self.assertEqual(self.run_main({"action": "finish"}), 0)
        self.finish_mock.assert_called_once()
        self.start_mock.assert_not_called()

    def test_action_start_passes_the_build_and_sha(self) -> None:
        self.run_main({"action": "start", "source": "x.mpeu", "build": BUILD,
                       "manifest_sha256": SHA})
        self.start_mock.assert_called_once()
        self.assertEqual(self.start_mock.call_args.args[1], "x.mpeu")
        self.assertEqual(self.start_mock.call_args.kwargs["expect_build"], BUILD)
        self.assertEqual(self.start_mock.call_args.kwargs["expect_sha"], SHA)
        self.finish_mock.assert_not_called()

    def test_a_missing_action_means_start(self) -> None:
        self.run_main({"source": "x.mpeu"})
        self.start_mock.assert_called_once()
        self.finish_mock.assert_not_called()

    def test_an_unknown_action_is_refused(self) -> None:
        self.assertEqual(self.run_main({"action": "reformat"}), mt.EXIT_STATE)
        self.start_mock.assert_not_called()
        self.finish_mock.assert_not_called()

    def test_a_mistyped_build_or_sha_is_refused(self) -> None:
        self.assertEqual(self.run_main({"source": "x", "build": "1"}), mt.EXIT_STATE)
        self.assertEqual(self.run_main({"source": "x", "manifest_sha256": "zz"}), mt.EXIT_STATE)
        self.start_mock.assert_not_called()


class FakeTime:
    """A monotonic clock that only the (stubbed) sleep moves."""

    def __init__(self) -> None:
        self.now, self.naps, self.on_nap = 0.0, [], None

    def mono(self) -> float:
        return self.now

    def sleep(self, s: float) -> None:
        self.naps.append(s)
        self.now += s
        if self.on_nap:
            self.on_nap(len(self.naps))


class ProgressTests(DeviceTestCase):
    def start(self, install_effect=None, source: str = "https://example.invalid/mpe.mpeu",
              **ctx_kw) -> int:
        ctx = self.d.ctx(**ctx_kw)
        out = io.StringIO()
        with mock.patch.object(mt, "release_identity", return_value=(BUILD, SHA), create=True), \
                mock.patch.object(mt.upd, "install", side_effect=install_effect or (lambda a: 0)), \
                contextlib.redirect_stdout(out):
            return mt.start(ctx, source, 0)

    def test_the_file_goes_through_downloading_then_restarting_with_restart_at(self) -> None:
        seen: list[dict] = []

        def install(_args) -> int:
            seen.append(self.d.progress())  # preparing
            mt.upd.emit("start", slot="b", version="2026.12.20", build=BUILD, signature="release-key",
                        chunks=36, direct_io=True)
            seen.append(self.d.progress())
            mt.upd.emit("chunk", index=11, of=36, action="write")
            seen.append(self.d.progress())
            return 0

        waits: list[dict] = []
        ft = FakeTime()
        ft.on_nap = lambda n: waits.append(self.d.progress())
        before = int(time.time())
        self.start(install, restart_delay_s=10.0, cancel_poll_s=0.25, sleep=ft.sleep,
                   mono=ft.mono)
        self.assertEqual(seen[0]["state"], "preparing")
        self.assertEqual(seen[1]["state"], "downloading")
        self.assertEqual((seen[1]["source"], seen[1]["version"], seen[1]["build"]),
                         ("online", "2026.12.20", BUILD))
        self.assertEqual((seen[1]["chunk"], seen[1]["of"]), (0, 36))
        self.assertEqual(seen[1]["schema"], 1)
        self.assertEqual(waits[0]["state"], "restarting")
        self.assertGreaterEqual(waits[0]["restart_at"], before + 9)
        self.assertLessEqual(waits[0]["restart_at"], before + 12)

    def test_the_file_is_still_there_at_the_end_in_restarting(self) -> None:
        self.start()
        self.assertEqual(self.d.progress()["state"], "restarting")
        self.assertIsNotNone(self.d.progress()["restart_at"])

    def test_a_usb_source_reads_instead_of_downloading(self) -> None:
        seen: list[dict] = []

        def install(_args) -> int:
            mt.upd.emit("start", slot="b", version="v", build=BUILD, signature="x", chunks=3,
                        direct_io=False)
            seen.append(self.d.progress())
            return 0

        self.start(install, source=str(self.d.base / "usb" / "sda1" / "x.mpeu"))
        self.assertEqual((seen[0]["state"], seen[0]["source"]), ("reading", "usb"))

    def test_waiting_for_the_network_and_back(self) -> None:
        seen: list[str] = []

        def install(_args) -> int:
            mt.upd.emit("start", slot="b", version="v", build=BUILD, signature="x", chunks=3,
                        direct_io=False)
            mt.upd.emit("network", state="waiting", error="down", give_up_after_s=1800)
            seen.append(self.d.progress()["state"])
            mt.upd.emit("network", state="back", waited_s=3)
            seen.append(self.d.progress()["state"])
            mt.upd.emit("verifying", slot="b")
            seen.append(self.d.progress()["state"])
            mt.upd.emit("verified", slot="b", sha256="x")
            seen.append(self.d.progress()["state"])
            return 0

        self.start(install)
        self.assertEqual(seen, ["waiting-network", "downloading", "verifying", "writing-boot"])

    def test_a_failed_install_writes_failed_with_the_exit_code(self) -> None:
        self.assertEqual(self.start(lambda a: 7), 7)
        p = self.d.progress()
        self.assertEqual(p["state"], "failed")
        self.assertEqual(p["error"]["code"], 7)
        self.assertTrue(p["error"]["message"])

    def test_an_install_error_writes_failed_with_its_code(self) -> None:
        def install(_a):
            raise mt.upd.InstallError(5, "no route to host")

        with self.assertRaises(mt.upd.InstallError):
            self.start(install)
        p = self.d.progress()
        self.assertEqual((p["state"], p["error"]["code"]), ("failed", 5))
        self.assertIn("no route", p["error"]["message"])

    def test_a_failed_trial_reboot_writes_failed_14(self) -> None:
        with self.assertRaises(mt.TrialError):
            self.start(tryboot_cmd=["sh", "-c", "exit 3"])
        self.assertEqual(self.d.progress()["error"]["code"], mt.EXIT_REBOOT)
        self.assertEqual(self.d.progress()["state"], "failed")

    def test_a_missing_run_dir_is_skipped_and_never_created(self) -> None:
        gone = self.d.base / "no-such-run"
        self.assertEqual(self.start(run_dir=gone), 0)
        self.assertFalse(gone.exists())
        self.assertEqual(self.d.calls_made(), ["tryboot "])
        self.assertEqual(self.d.pending()["build"], BUILD)

    def test_a_missing_run_dir_does_not_fail_a_failed_install(self) -> None:
        gone = self.d.base / "no-such-run"
        self.assertEqual(self.start(lambda a: 6, run_dir=gone), 6)
        self.assertFalse(gone.exists())

    def test_the_file_replaces_a_link_instead_of_following_it(self) -> None:
        target = self.d.base / "victim"
        target.write_text("keep")
        (self.d.run_dir / "update-progress.json").symlink_to(target)
        self.start()
        self.assertEqual(target.read_text(), "keep")
        self.assertFalse((self.d.run_dir / "update-progress.json").is_symlink())
        self.assertEqual(self.d.progress()["state"], "restarting")

    def test_the_writer_is_throttled_to_one_a_second_plus_state_changes(self) -> None:
        now = [100.0]
        w = mt.Progress(self.d.ctx(mono=lambda: now[0]), "online")
        w.update(state="downloading", of=10, chunk=0)
        for i in range(1, 6):
            now[0] += 0.1
            w.update(chunk=i)  # same state, inside the second: held back
        self.assertEqual(self.d.progress()["chunk"], 0)
        now[0] += 1.0
        w.update(chunk=7)
        self.assertEqual(self.d.progress()["chunk"], 7)
        now[0] += 0.1
        w.update(state="verifying")  # a state change is written at once
        self.assertEqual(self.d.progress()["state"], "verifying")
        self.assertEqual(self.d.progress()["chunk"], 7)

    def test_no_temp_file_is_left_behind(self) -> None:
        self.start()
        self.assertEqual(sorted(os.listdir(self.d.run_dir)), ["update-progress.json"])


class CountdownTests(DeviceTestCase):
    def start(self, on_nap=None, delay: float = 10.0, **kw) -> int:
        self.ft = FakeTime()
        self.ft.on_nap = on_nap
        ctx = self.d.ctx(restart_delay_s=delay, cancel_poll_s=0.25, sleep=self.ft.sleep,
                         mono=self.ft.mono, **kw)
        with mock.patch.object(mt, "release_identity", return_value=(BUILD, SHA), create=True), \
                mock.patch.object(mt.upd, "install", return_value=0), \
                contextlib.redirect_stdout(io.StringIO()):
            return mt.start(ctx, "https://example.invalid/mpe.mpeu")

    def test_the_default_delay_is_ten_seconds_and_the_env_overrides_it(self) -> None:
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("MPE_UPDATE_RESTART_DELAY_S", None)
            self.assertEqual(mt.Ctx().restart_delay_s, 10.0)
            self.assertEqual(mt.Ctx().cancel_poll_s, 0.25)
        with mock.patch.dict(os.environ, {"MPE_UPDATE_RESTART_DELAY_S": "3"}):
            self.assertEqual(mt.Ctx().restart_delay_s, 3.0)
        with mock.patch.dict(os.environ, {"MPE_UPDATE_RESTART_DELAY_S": "soon"}):
            self.assertEqual(mt.Ctx().restart_delay_s, 10.0)

    def test_the_countdown_polls_every_quarter_second_for_the_delay(self) -> None:
        self.start(delay=2.0)
        self.assertEqual(set(self.ft.naps), {0.25})
        self.assertEqual(len(self.ft.naps), 8)
        self.assertEqual(self.d.calls_made(), ["tryboot "])

    def test_a_cancel_file_means_no_tryboot_and_interrupted(self) -> None:
        cancel = self.d.run_dir / "update-cancel"
        rc = self.start(lambda n: cancel.write_text("") if n == 3 else None)
        self.assertEqual(rc, 0)
        self.assertEqual(self.d.calls_made(), [])
        p = self.d.pending()
        self.assertNotIn("tryboot_at", p)
        self.assertEqual(mt.decide(p, 0, "a", None)[0], "interrupted")
        self.assertEqual(self.d.progress()["state"], "cancelled")
        self.assertFalse(cancel.exists())
        self.assertEqual(len(self.ft.naps), 3)

    def test_a_stale_cancel_file_from_an_earlier_tap_does_not_cancel(self) -> None:
        (self.d.run_dir / "update-cancel").write_text("")
        self.assertEqual(self.start(delay=0.5), 0)
        self.assertEqual(self.d.calls_made(), ["tryboot "])

    def test_finish_counts_down_too_and_can_be_cancelled(self) -> None:
        self.d.write_pending()
        cancel = self.d.run_dir / "update-cancel"
        ft = FakeTime()
        ft.on_nap = lambda n: cancel.write_text("")
        ctx = self.d.ctx(restart_delay_s=10.0, cancel_poll_s=0.25, sleep=ft.sleep, mono=ft.mono)
        with mock.patch.object(mt, "check_marker"), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(mt.finish(ctx), 0)
        self.assertEqual(self.d.calls_made(), [])
        self.assertEqual(self.d.progress()["state"], "cancelled")
        self.assertEqual(mt.decide(self.d.pending(), 0, "a", None)[0], "interrupted")

    def test_finish_failing_writes_failed(self) -> None:
        self.d.write_pending(tryboot_at=1)
        with self.assertRaises(mt.TrialError):
            mt.finish(self.d.ctx())
        self.assertEqual(self.d.progress()["state"], "failed")
        self.assertEqual(self.d.progress()["error"]["code"], mt.EXIT_STATE)


@unittest.skipIf(FAT_MISSING, FAT_SKIP)
class FinishTests(DeviceTestCase):
    def marker(self, build: int, slot: str = "b") -> None:
        dev = self.d.base / "by-partlabel" / f"mpe-boot-{slot}"
        make_fat(dev, {"mpe-slot.json": json.dumps({"slot": slot, "build": build}).encode()},
                 fat=32, kib=65536)

    def test_finish_checks_the_marker_resnapshots_and_trial_boots(self) -> None:
        self.marker(BUILD)
        self.d.write_pending()
        (self.d.home / ".patch_browser_favorites.json").write_text('{"fav": "now"}')
        self.assertEqual(mt.finish(self.d.ctx()), 0)
        self.assertEqual(self.d.calls_made(), ["tryboot "])
        self.assertTrue(self.d.pending()["tryboot_at"])
        snap = self.d.state / "mpe" / "update" / f"pre-{BUILD}" / "home"
        self.assertEqual((snap / ".patch_browser_favorites.json").read_text(), '{"fav": "now"}')

    def test_a_marker_for_another_build_is_refused(self) -> None:
        self.marker(BUILD - 5)
        self.d.write_pending()
        with self.assertRaises(mt.TrialError) as cm:
            mt.finish(self.d.ctx())
        self.assertEqual(cm.exception.code, mt.EXIT_MARKER)
        self.assertEqual(self.d.calls_made(), [])

    def test_finish_needs_an_interrupted_install(self) -> None:
        self.marker(BUILD)
        self.d.write_pending(tryboot_at=1)  # a trial was issued: not interrupted
        with self.assertRaises(mt.TrialError):
            mt.finish(self.d.ctx())
        self.assertEqual(self.d.calls_made(), [])


# --------------------------------------------------------------- health check

HEALTH = REPO / "scripts" / "update" / "mpe-update-health.sh"


class HealthHarness(unittest.TestCase):
    """Runs bash snippets with the health script sourced and fakes on PATH."""

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.bin = self.tmp / "bin"
        self.run_dir = self.tmp / "run"
        self.upd = self.tmp / "update"
        for d in (self.bin, self.run_dir, self.upd):
            d.mkdir()
        self.udp = self.tmp / "udp"
        self.udp.write_text("  sl  local_address rem_address   st\n"
                            "   0: 00000000:0277 00000000:0000 07\n")
        (self.run_dir / "state-status").write_text("mounted\n")
        self.fake("pgrep", "exit 0")
        self.fake("systemctl", 'case "$*" in *NRestarts*) echo "${FAKE_NRESTARTS:-0}";; esac')
        self.fake("sleep", 'exec /bin/sleep "$@"')

    def fake(self, name: str, body: str) -> None:
        p = self.bin / name
        p.write_text(f"#!/bin/sh\n{body}\n")
        p.chmod(0o755)

    def env(self, **extra: str) -> dict[str, str]:
        return {**os.environ, "PATH": f"{self.bin}:{os.environ['PATH']}",
                "MPE_RUN_DIR": str(self.run_dir), "MPE_UPDATE_DIR": str(self.upd),
                "MPE_PROC_NET_UDP": str(self.udp), "MPE_UPDATE_TEST_FAIL": "0", **extra}

    def bash(self, snippet: str, **extra: str) -> subprocess.CompletedProcess:
        script = f'source "{HEALTH}"\n{snippet}\n'
        return subprocess.run(["bash", "-c", script], capture_output=True, text=True,
                              env=self.env(**extra), timeout=60)

    def meter(self, age: int = 1, wired: int = 1, playback: int = 1, updated: int | None = None,
              ) -> None:
        import time
        upd = int(time.time()) - age if updated is None else updated
        (self.run_dir / "meter.state").write_text(
            f"xruns=0\nwired={wired}\nsurge_playback={playback}\nupdated={upd}\n")

    def osc_open(self) -> None:
        with self.udp.open("a") as f:
            f.write(f"   1: 0100007F:{53280:04X} 00000000:0000 07\n")

    def check(self, name: str, **extra: str) -> tuple[int, str]:
        p = self.bash(f'check_{name}; rc=$?; echo "rc=$rc msg=$CHECK_MSG"', **extra)
        m = re.search(r"rc=(\d+) msg=(.*)", p.stdout)
        self.assertIsNotNone(m, p.stdout + p.stderr)
        return int(m.group(1)), m.group(2)


class HealthCheckTests(HealthHarness):
    def test_surge_needs_the_graph_and_the_osc_port(self) -> None:
        self.meter()
        rc, msg = self.check("surge")
        self.assertEqual(rc, 1)
        self.assertIn("OSC port 53280", msg)
        self.osc_open()
        self.assertEqual(self.check("surge")[0], 0)
        self.meter(wired=0)
        rc, msg = self.check("surge")
        self.assertEqual((rc, msg), (1, "Surge did not reach the audio graph"))

    def test_surge_without_jackd_fails(self) -> None:
        self.meter()
        self.osc_open()
        self.fake("pgrep", "exit 1")
        self.assertEqual(self.check("surge")[0], 1)

    def test_osc_port_in_udp6_counts(self) -> None:
        udp6 = self.tmp / "udp6"
        udp6.write_text("sl local_address\n 0: 00000000000000000000000001000000:D020 0000:0000 07\n")
        self.meter()
        rc, msg = self.check("surge", MPE_PROC_NET_UDP=f"{self.udp} {udp6}")
        self.assertEqual(rc, 0, msg)

    def test_the_osc_port_is_surges(self) -> None:
        sys.path.insert(0, str(REPO))
        from patch_browser.surge_monitor import OSC_PORT
        self.assertIn('OSC_PORT="${MPE_SURGE_OSC_PORT:-%d}"' % OSC_PORT, HEALTH.read_text())
        self.assertIn(f"--osc-in-port={OSC_PORT}", (REPO / "scripts" / "start-surge-cli.sh").read_text())

    def test_audio_needs_updated_to_advance(self) -> None:
        import time
        now = int(time.time())
        self.meter(updated=now - 2)
        p = self.bash(f'''
            check_audio; echo "first=$? $CHECK_MSG"
            check_audio; echo "same=$? $CHECK_MSG"
            printf 'xruns=0\\nwired=1\\nsurge_playback=1\\nupdated={now - 1}\\n' > "$MPE_RUN_DIR/meter.state"
            check_audio; echo "advanced=$?"
        ''')
        self.assertIn("first=1 the output meter is not advancing", p.stdout)
        self.assertIn("same=1 the output meter is not advancing", p.stdout)
        self.assertIn("advanced=0", p.stdout)

    def test_audio_fails_on_each_missing_condition(self) -> None:
        for kw, word in (({"age": 30}, "not running"), ({"wired": 0}, "output meter"),
                         ({"playback": 0}, "audio output")):
            with self.subTest(kw=kw):
                self.meter(**kw)
                rc, msg = self.check("audio")
                self.assertEqual(rc, 1)
                self.assertIn(word, msg)
        (self.run_dir / "meter.state").unlink()
        self.assertEqual(self.check("audio")[0], 1)

    def test_browser_needs_ready_and_no_restarts(self) -> None:
        rc, msg = self.check("browser")
        self.assertEqual((rc, msg), (1, "the patch browser did not finish starting"))
        (self.run_dir / "browser-ready").write_text("1\n")
        self.assertEqual(self.check("browser")[0], 0)
        rc, msg = self.check("browser", FAKE_NRESTARTS="2")
        self.assertEqual(rc, 1)
        self.assertIn("NRestarts=2", msg)

    def test_state_must_be_mounted_and_writable(self) -> None:
        self.assertEqual(self.check("state")[0], 0)
        self.assertEqual(list(self.upd.iterdir()), [])
        (self.run_dir / "state-status").write_text("fallback\n")
        self.assertEqual(self.check("state")[0], 1)
        (self.run_dir / "state-status").write_text("mounted\n")
        rc, msg = self.check("state", MPE_UPDATE_DIR=str(self.tmp / "missing" / "dir"))
        self.assertEqual((rc, msg), (1, "/state is not writable"))

    def test_test_hook_env_and_file(self) -> None:
        self.assertEqual(self.check("test_hook")[0], 0)
        self.assertEqual(self.check("test_hook", MPE_UPDATE_TEST_FAIL="1")[0], 1)
        (self.upd / "test-fail").touch()
        rc, msg = self.check("test_hook")
        self.assertEqual(rc, 1)
        self.assertIn("test-fail", msg)
        self.assertFalse((self.upd / "test-fail").exists())  # used once

    def units_fake(self, states: str) -> None:
        # states: "unit=state ..." ; every unit started now (after boot).
        self.fake("systemctl", f'''
for kv in {states}; do
  u="${{kv%%=*}}"; s="${{kv#*=}}"
  case "$*" in
    "is-active $u") echo "$s"; [ "$s" = active ]; exit $? ;;
    "show $u -p ActiveEnterTimestamp --value") date '+%a %Y-%m-%d %H:%M:%S %Z'; exit 0 ;;
  esac
done
exit 3''')
        (self.tmp / "stat").write_text("cpu 0\nbtime 1000\n")

    def test_units_all_active_pass(self) -> None:
        self.units_fake("fake-a=active fake-b=active")
        rc, _ = self.check("units", MPE_UNITS="fake-a fake-b", MPE_PROC_STAT=str(self.tmp / "stat"))
        self.assertEqual(rc, 0)

    def test_an_inactive_unit_is_named(self) -> None:
        self.units_fake("fake-a=active fake-b=failed")
        rc, msg = self.check("units", MPE_UNITS="fake-a fake-b", MPE_PROC_STAT=str(self.tmp / "stat"))
        self.assertEqual(rc, 1)
        self.assertEqual(msg, "services not running: fake-b")


class HealthLoopTests(HealthHarness):
    LOOP = '''
        CHECKS=(one two)
        check_one() {{ return 0; }}
        check_two() {{ n=$((n+1)); [ "$n" -ge {passes_at} ] || {{ CHECK_MSG="not yet $n"; return 1; }}; }}
        n=0
        start=$SECONDS
        health_loop; rc=$?
        echo "rc=$rc rounds=$n failed=$FAILED_CHECK msg=$FAILED_MSG elapsed=$((SECONDS-start))"
    '''

    def loop(self, passes_at: int, deadline: int, interval: int = 1) -> dict[str, str]:
        p = self.bash(self.LOOP.format(passes_at=passes_at),
                      MPE_UPDATE_HEALTH_DEADLINE_S=str(deadline),
                      MPE_UPDATE_HEALTH_INTERVAL_S=str(interval))
        return dict(kv.split("=", 1) for kv in re.findall(r"\w+=\S*", p.stdout.splitlines()[-1]))

    def test_passes_once_every_check_passes_in_one_round(self) -> None:
        r = self.loop(passes_at=3, deadline=30)
        self.assertEqual((r["rc"], r["rounds"]), ("0", "3"))

    def test_gives_up_at_the_deadline_naming_the_failing_check(self) -> None:
        r = self.loop(passes_at=999, deadline=3)
        self.assertEqual(r["rc"], "1")
        self.assertEqual(r["failed"], "two")
        self.assertTrue(r["msg"].startswith("not"))
        self.assertGreaterEqual(int(r["elapsed"]), 2)
        self.assertLessEqual(int(r["elapsed"]), 4)
        self.assertIn(int(r["rounds"]), (3, 4))

    def test_the_test_hook_fails_at_once(self) -> None:
        p = self.bash('''start=$SECONDS; health_loop; rc=$?
                         echo "rc=$rc failed=$FAILED_CHECK elapsed=$((SECONDS-start))"''',
                      MPE_UPDATE_TEST_FAIL="1", MPE_UPDATE_HEALTH_DEADLINE_S="60")
        self.assertIn("rc=1 failed=test_hook elapsed=0", p.stdout)

    def test_the_shipped_order_runs_the_cheap_checks_first(self) -> None:
        p = self.bash('echo "${CHECKS[*]}"')
        self.assertEqual(p.stdout.split(), ["test_hook", "surge", "audio", "browser", "state",
                                            "units"])


class HealthMainTests(HealthHarness):
    """main() against a fake mpe_trial.py that logs its arguments."""

    def run_main(self, decide: str, identity_rc: int = 0, checks_pass: bool = True,
                 ) -> list[str]:
        log = self.tmp / "trial.log"
        fake = self.tmp / "fake_trial.py"
        fake.write_text(f'''import sys
open({str(log)!r}, "a").write(" ".join(sys.argv[1:]) + "\\n")
if sys.argv[1] == "decide":
    print({decide!r})
if sys.argv[1] == "identity" and {identity_rc}:
    print("running slot a, expected b")
    sys.exit(1)
''')
        ok = "return 0" if checks_pass else 'CHECK_MSG="Surge is down"; return 1'
        snippet = (f'CHECKS=(surge); check_surge() {{ {ok}; }}; main')
        self.bash(snippet, MPE_UPDATE_TRIAL_PY=str(fake), MPE_UPDATE_HEALTH_DEADLINE_S="1",
                  MPE_UPDATE_HEALTH_INTERVAL_S="1")
        return log.read_text().splitlines()

    def test_a_healthy_trial_commits(self) -> None:
        self.assertEqual(self.run_main("check"), ["decide", "identity", "commit"])

    def test_an_unhealthy_trial_rolls_back_naming_the_check(self) -> None:
        self.assertEqual(self.run_main("check", checks_pass=False),
                         ["decide", "identity", "rollback --check surge --reason Surge is down"])

    def test_the_wrong_slot_rolls_back_without_waiting(self) -> None:
        calls = self.run_main("check", identity_rc=1)
        self.assertEqual(calls[-1], "rollback --check identity --reason running slot a, expected b")
        self.assertNotIn("commit", calls)

    def test_other_boots_are_left_alone(self) -> None:
        for decide in ("nothing", "restore", "interrupted"):
            with self.subTest(decide=decide):
                (self.tmp / "trial.log").unlink(missing_ok=True)
                self.assertEqual(self.run_main(decide), ["decide"])

    def test_a_cut_commit_is_finished(self) -> None:
        self.assertEqual(self.run_main("commit"), ["decide", "commit"])


# --------------------------------------------------------------- unit files

def _unit(name: str) -> str:
    return (CONFIG / f"{name}.service").read_text(encoding="utf-8")


class UnitFileTests(unittest.TestCase):
    def test_restore_runs_before_every_other_unit_in_config(self) -> None:
        text = _unit("mpe-update-rollback-restore")
        before = set(" ".join(re.findall(r"^Before=(.*)$", text, re.M)).split())
        for path in CONFIG.glob("*.service"):
            if path.stem == "mpe-update-rollback-restore":
                continue
            if path.stem == "mpe-dev-mode":
                # Runs before sysinit.target, the restore after it: ordering the
                # restore first would be a cycle. Installs are refused in dev mode,
                # so no trial is open while the flag is on.
                continue
            self.assertIn(path.name, before, f"{path.name} may start before the restore")

    def test_the_health_check_waits_for_the_browser_and_boot(self) -> None:
        text = _unit("mpe-update-health")
        after = " ".join(re.findall(r"^After=(.*)$", text, re.M)).split()
        for unit in ("multi-user.target", "touch-patch-browser.service",
                     "mpe-update-rollback-restore.service"):
            self.assertIn(unit, after)
        self.assertIn("Type=oneshot", text)
        timeout = int(re.search(r"^TimeoutStartSec=(\d+)$", text, re.M).group(1))
        deadline = int(re.search(r'DEADLINE_S="\$\{MPE_UPDATE_HEALTH_DEADLINE_S:-(\d+)\}"',
                                 HEALTH.read_text()).group(1))
        self.assertEqual(deadline, 180)
        self.assertGreater(timeout, deadline)
        self.assertIn("rollback --if-unresolved", text)

    def test_boot_halves_are_enabled_and_install_is_on_request_only(self) -> None:
        installer = (REPO / "scripts" / "install-units.sh").read_text()
        enabled = installer.split("ENABLED=(", 1)[1].split("\n)", 1)[0]
        lines = [ln.split("#", 1)[0].strip() for ln in enabled.splitlines()]
        self.assertIn("mpe-update-health", lines)
        self.assertIn("mpe-update-rollback-restore", lines)
        self.assertNotIn("mpe-update-install", lines)
        self.assertNotRegex(_unit("mpe-update-install"), r"(?m)^\[Install\]")
        for name in ("mpe-update-health", "mpe-update-rollback-restore"):
            self.assertIn("WantedBy=multi-user.target", _unit(name))
            self.assertIn("ConditionPathExists=/state/mpe/update/pending.json", _unit(name))

    def test_exec_targets_exist_and_are_executable(self) -> None:
        for name in ("mpe-update-health", "mpe-update-rollback-restore", "mpe-update-install"):
            for rel_path in re.findall(r"@MPE_MODULE_REPO@/(\S+)", _unit(name)):
                if rel_path.startswith("docs/"):
                    continue
                path = REPO / rel_path
                self.assertTrue(path.is_file(), f"{name}: {rel_path}")
                self.assertTrue(os.access(path, os.X_OK), f"{name}: {rel_path} not executable")


# ------------------------------------------------------------ browser ready

class BrowserReadyTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        sys.path.insert(0, str(REPO))
        from tests.fake_pygame import install_fake_pygame
        install_fake_pygame()
        from patch_browser import touch_browser_app
        self.app = touch_browser_app

    def test_written_once_after_the_last_patch_restore(self) -> None:
        ready = self.tmp / "browser-ready"
        host = type("Host", (), {})()
        host._update_ready_signalled = False
        host._pending_last_patch = {"path": "x.fxp"}
        call = self.app.TouchPatchBrowser._signal_update_ready_once
        with mock.patch.dict(os.environ, {"MPE_RUN_DIR": str(self.tmp)}):
            call(host)
            self.assertFalse(ready.exists())  # restore still pending
            host._pending_last_patch = None
            call(host)
            self.assertTrue(ready.exists())
            ready.unlink()
            for _ in range(5):
                call(host)
            self.assertFalse(ready.exists())  # one write per process, never repeated

    def test_the_frame_loop_signals_after_the_restore_retry(self) -> None:
        import inspect
        src = inspect.getsource(self.app.TouchPatchBrowser.run)
        loop = src.split("while self._running:", 1)[1]
        splash = loop.index("_complete_boot_splash()")
        retry = loop.index("self._retry_pending_load()")
        signal = loop.index("self._signal_update_ready_once()")
        self.assertLess(splash, retry)
        self.assertLess(retry, signal)


if __name__ == "__main__":
    unittest.main()
