"""Per-device boot lines live in mpe-device.txt, included from config.txt.

Phase 1, task 1.2 of the update plan. Each A/B slot gets its own boot partition,
so a line the apply-* scripts edit into config.txt would vanish on update. They
now write marked blocks into the fragment (canonical copy on /state when it is
mounted), and their first run moves the lines they wrote before out of
config.txt, leaving the rest of it byte-identical.

All runs use a fake boot directory (MPE_BOOT_DIR), a fake device-tree model and a
fake `id`; nothing here needs a Pi or root.
"""

from __future__ import annotations

import os
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
GADGET = REPO / "scripts" / "apply-usb-gadget-config.sh"
DSI = REPO / "scripts" / "apply-dsi-config.sh"
LIB = REPO / "scripts" / "lib" / "boot-fragment.sh"

INCLUDE_TRAILER = (
    "# Per-device lines (USB gadget, DSI panel): scripts/lib/boot-fragment.sh\n"
    "[all]\n"
    "include mpe-device.txt\n"
)

STOCK = (
    "# For more options and information see the docs\n"
    "dtparam=audio=on\n"
    "camera_auto_detect=1\n"
    "\n"
    "[pi5]\n"
    "otg_mode=1\n"
    "\n"
    "[all]\n"
    "arm_boost=1\n"
)

OLD_GADGET_BLOCK = (
    "\n"
    "# MPE USB host audio — apply-usb-gadget-config.sh\n"
    "[pi5]\n"
    "dtoverlay=dwc2,dr_mode=peripheral\n"
)

OLD_DSI_BLOCK = (
    "\n"
    "# Freenove 5″ DSI touch — apply-dsi-config.sh\n"
    "dtoverlay=vc4-kms-dsi-7inch\n"
)


class BootFragmentTestCase(unittest.TestCase):

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        base = Path(self._tmp.name)
        self.boot = base / "boot"
        self.boot.mkdir()
        self.state = base / "state"
        self.bin = base / "bin"
        self.bin.mkdir()
        fake_id = self.bin / "id"
        fake_id.write_text('#!/usr/bin/env bash\n[ "$1" = -u ] && { echo 0; exit 0; }\nexec /usr/bin/id "$@"\n')
        fake_id.chmod(fake_id.stat().st_mode | stat.S_IEXEC)
        self.model = base / "model"
        self.model.write_bytes(b"Raspberry Pi 5 Model B Rev 1.0\0")
        self.config = self.boot / "config.txt"
        self.fragment = self.boot / "mpe-device.txt"
        self.canonical = self.state / "boot" / "mpe-device.txt"

    def run_script(self, script: Path, *args: str, state_mounted: bool = False,
                   extra_env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
        env = {
            **os.environ,
            **(extra_env or {}),
            "PATH": f"{self.bin}:{os.environ['PATH']}",
            "MPE_BOOT_DIR": str(self.boot),
            "MPE_STATE_ROOT": str(self.state),
            "MPE_STATE_MOUNTED": "1" if state_mounted else "0",
            "MPE_DT_MODEL_FILE": str(self.model),
        }
        proc = subprocess.run(["bash", str(script), *args], capture_output=True, text=True, env=env)
        self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
        return proc


class MigrationTests(BootFragmentTestCase):

    def test_gadget_lines_move_out_and_config_stays_byte_identical(self) -> None:
        self.config.write_text(STOCK + OLD_GADGET_BLOCK)
        self.run_script(GADGET)
        self.assertEqual(self.config.read_text(), STOCK + INCLUDE_TRAILER)
        self.assertEqual(self.fragment.read_text(), (
            "# BEGIN usb-gadget\n[pi5]\ndtoverlay=dwc2,dr_mode=peripheral\n[all]\n# END usb-gadget\n"))
        backups = list(self.boot.glob("config.txt.bak.usb-gadget.*"))
        self.assertEqual(len(backups), 1)
        self.assertEqual(backups[0].read_text(), STOCK + OLD_GADGET_BLOCK)

    def test_dsi_lines_move_out_and_config_stays_byte_identical(self) -> None:
        self.config.write_text(STOCK + OLD_DSI_BLOCK)
        self.run_script(DSI)
        self.assertEqual(self.config.read_text(), STOCK + INCLUDE_TRAILER)
        self.assertEqual(self.fragment.read_text(), "# BEGIN dsi\ndtoverlay=vc4-kms-dsi-7inch\n# END dsi\n")

    def test_both_scripts_add_the_include_once(self) -> None:
        self.config.write_text(STOCK + OLD_GADGET_BLOCK + OLD_DSI_BLOCK)
        self.run_script(GADGET)
        self.run_script(DSI)
        self.run_script(GADGET)
        self.run_script(DSI)
        text = self.config.read_text()
        self.assertEqual(text.count("include mpe-device.txt"), 1)
        self.assertNotIn("dr_mode=peripheral", text)
        self.assertNotIn("vc4-kms-dsi-7inch", text)
        frag = self.fragment.read_text()
        self.assertEqual(frag.count("# BEGIN usb-gadget"), 1)
        self.assertEqual(frag.count("# BEGIN dsi"), 1)
        # The DSI line sat under the gadget's [pi5] header, so it keeps that filter.
        self.assertIn("# BEGIN dsi\n[pi5]\ndtoverlay=vc4-kms-dsi-7inch\n[all]\n# END dsi\n", frag)

    def test_a_section_header_still_in_use_is_kept(self) -> None:
        """The gadget block's [pi5] also governs a line someone appended later;
        dropping it would move that line out of its section."""
        later = "\n# Power button\ndtoverlay=gpio-shutdown,gpio_pin=22\n"
        self.config.write_text(STOCK + OLD_GADGET_BLOCK + later)
        self.run_script(GADGET)
        self.assertEqual(self.config.read_text(), STOCK + "[pi5]\n" + later + INCLUDE_TRAILER)

    def test_a_second_run_changes_nothing(self) -> None:
        self.config.write_text(STOCK + OLD_GADGET_BLOCK)
        self.run_script(GADGET)
        cfg, frag = self.config.read_bytes(), self.fragment.read_bytes()
        proc = self.run_script(GADGET)
        self.assertIn("no change", proc.stdout)
        self.assertEqual(self.config.read_bytes(), cfg)
        self.assertEqual(self.fragment.read_bytes(), frag)
        self.assertEqual(len(list(self.boot.glob("config.txt.bak.*"))), 1)

    def test_dry_run_writes_nothing(self) -> None:
        self.config.write_text(STOCK + OLD_GADGET_BLOCK)
        proc = self.run_script(GADGET, "--dry-run")
        self.assertIn("would write mpe-device.txt", proc.stdout)
        self.assertEqual(self.config.read_text(), STOCK + OLD_GADGET_BLOCK)
        self.assertFalse(self.fragment.exists())

    def test_dsi_no_longer_disables_the_gadget_line(self) -> None:
        """apply-dsi-config.sh comments out every other active overlay. It used to
        catch the gadget's dwc2 line too, switching the gadget off."""
        self.config.write_text(STOCK + OLD_GADGET_BLOCK + "dtoverlay=vc4-kms-v3d\n")
        self.run_script(DSI)
        text = self.config.read_text()
        self.assertIn("\ndtoverlay=dwc2,dr_mode=peripheral\n", text)
        self.assertIn("# dtoverlay=vc4-kms-v3d  # disabled by apply-dsi-config.sh", text,
                      "positive control: other overlays are still disabled")

    def test_a_host_line_is_commented_in_place(self) -> None:
        self.config.write_text(STOCK + "[all]\ndtoverlay=dwc2,dr_mode=host\n")
        self.run_script(GADGET)
        text = self.config.read_text()
        self.assertIn("#dtoverlay=dwc2,dr_mode=host  # disabled by apply-usb-gadget-config.sh", text)
        self.assertIn("dtoverlay=dwc2,dr_mode=peripheral", self.fragment.read_text())


class StateCopyTests(BootFragmentTestCase):

    def test_with_state_mounted_the_canonical_copy_is_written_and_mirrored(self) -> None:
        self.config.write_text(STOCK)
        self.run_script(GADGET, state_mounted=True)
        self.assertTrue(self.canonical.exists())
        self.assertEqual(self.canonical.read_bytes(), self.fragment.read_bytes())
        self.assertIn("dr_mode=peripheral", self.canonical.read_text())

    def test_the_canonical_copy_wins_over_a_stale_boot_copy(self) -> None:
        """A new slot's boot partition starts without the fragment; the next edit
        starts from /state, so the DSI block survives a gadget change."""
        self.config.write_text(STOCK + INCLUDE_TRAILER)
        self.canonical.parent.mkdir(parents=True)
        self.canonical.write_text("# BEGIN dsi\ndtoverlay=vc4-kms-dsi-7inch\n# END dsi\n")
        self.run_script(GADGET, state_mounted=True)
        for copy in (self.canonical, self.fragment):
            text = copy.read_text()
            self.assertIn("# BEGIN dsi", text, copy)
            self.assertIn("# BEGIN usb-gadget", text, copy)

    def test_a_lagging_boot_copy_is_refreshed_even_without_an_edit(self) -> None:
        self.config.write_text(STOCK + INCLUDE_TRAILER)
        block = "# BEGIN usb-gadget\n[pi5]\ndtoverlay=dwc2,dr_mode=peripheral\n[all]\n# END usb-gadget\n"
        self.canonical.parent.mkdir(parents=True)
        self.canonical.write_text(block)
        self.run_script(GADGET, state_mounted=True)
        self.assertEqual(self.fragment.read_text(), block)

    def test_sync_copies_canonical_into_boot(self) -> None:
        self.canonical.parent.mkdir(parents=True)
        self.canonical.write_text("# BEGIN x\n# END x\n")
        env = {**os.environ, "MPE_BOOT_DIR": str(self.boot), "MPE_STATE_ROOT": str(self.state),
               "MPE_STATE_MOUNTED": "1"}
        proc = subprocess.run(["bash", "-c", f'source "{LIB}"; mpe_boot_fragment_sync'],
                              capture_output=True, text=True, env=env)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(self.fragment.read_text(), "# BEGIN x\n# END x\n")
        again = subprocess.run(["bash", "-c", f'source "{LIB}"; mpe_boot_fragment_sync'],
                               capture_output=True, text=True, env=env)
        self.assertEqual(again.stdout, "", "a second sync had something to do")


@unittest.skipIf(os.geteuid() == 0, "root ignores directory permissions, so the read-only stand-in cannot hold")
class ReadOnlyBootTests(BootFragmentTestCase):
    """On the A/B image /boot/firmware is mounted read-only (docs/BOOT-MPE.md).

    No root here, so a read-only mount is stood in for by a mode-555 directory.
    The fake `mount` flips the mode on remount,rw / remount,ro and logs each call;
    the fake `findmnt` reports ro or rw from the mode and logs that it was asked.
    """

    def setUp(self) -> None:
        super().setUp()
        self.mount_log = self.bin.parent / "mount.log"
        self.findmnt_log = self.bin.parent / "findmnt.log"
        findmnt = self.bin / "fake-findmnt"
        findmnt.write_text(f"""#!/usr/bin/env bash
echo "$*" >>"{self.findmnt_log}"
case "$*" in
  *TARGET*) echo "{self.boot}" ;;
  *OPTIONS*) if [ -w "{self.boot}" ]; then echo rw,relatime; else echo ro,relatime; fi ;;
esac
""")
        mount = self.bin / "fake-mount"
        mount.write_text(f"""#!/usr/bin/env bash
echo "$*" >>"{self.mount_log}"
case "$2" in
  remount,rw) chmod 755 "$3" ;;
  remount,ro) chmod 555 "$3" ;;
esac
""")
        for f in (findmnt, mount):
            f.chmod(0o755)
        self.env = {"MPE_FINDMNT": str(findmnt), "MPE_MOUNT_CMD": str(mount)}
        self.addCleanup(self.boot.chmod, 0o755)

    def mounts(self) -> list[str]:
        return self.mount_log.read_text().splitlines() if self.mount_log.exists() else []

    def test_a_read_only_boot_partition_is_remounted_for_the_write_and_back(self) -> None:
        self.config.write_text(STOCK + OLD_GADGET_BLOCK)
        self.boot.chmod(0o555)
        self.run_script(GADGET, extra_env=self.env)
        self.assertEqual(self.config.read_text(), STOCK + INCLUDE_TRAILER)
        self.assertIn("dr_mode=peripheral", self.fragment.read_text())
        self.assertEqual(len(list(self.boot.glob("config.txt.bak.usb-gadget.*"))), 1)
        log = self.mounts()
        self.assertTrue(log, "the read-only partition was never remounted")
        self.assertEqual(log, [f"-o remount,rw {self.boot}", f"-o remount,ro {self.boot}"] * (len(log) // 2))
        self.assertEqual(stat.S_IMODE(self.boot.stat().st_mode), 0o555, "left read-write")

    def test_it_goes_back_to_read_only_when_the_write_fails(self) -> None:
        self.boot.chmod(0o555)
        proc = subprocess.run(
            ["bash", "-c", f'source "{LIB}"; mpe_boot_rw_run "{self.boot}" false; echo "rc=$?"'],
            capture_output=True, text=True, env={**os.environ, **self.env})
        self.assertIn("rc=1", proc.stdout, proc.stderr)
        self.assertEqual(self.mounts(), [f"-o remount,rw {self.boot}", f"-o remount,ro {self.boot}"])
        self.assertEqual(stat.S_IMODE(self.boot.stat().st_mode), 0o555)

    def test_a_writable_boot_partition_is_written_as_before_without_a_remount(self) -> None:
        self.config.write_text(STOCK + OLD_GADGET_BLOCK)
        mode = stat.S_IMODE(self.boot.stat().st_mode)
        self.run_script(GADGET, extra_env=self.env)
        self.assertEqual(self.config.read_text(), STOCK + INCLUDE_TRAILER)
        self.assertEqual(self.fragment.read_text(), (
            "# BEGIN usb-gadget\n[pi5]\ndtoverlay=dwc2,dr_mode=peripheral\n[all]\n# END usb-gadget\n"))
        self.assertTrue(self.findmnt_log.exists(), "the mount state was never checked")
        self.assertEqual(self.mounts(), [])
        self.assertEqual(stat.S_IMODE(self.boot.stat().st_mode), mode)


if __name__ == "__main__":
    unittest.main()
