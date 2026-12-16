"""Task 4.5 of the update-check plan: the USB offer and the own-key path.

The scan runs over a directory tree standing in for /sys, /dev and a mounted stick,
with fake `mount`, `umount` and `blkid` programs: no loop devices, no root.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import image_release_fixture as fx  # noqa: E402
from test_update_install import build_release  # noqa: E402

REPO = fx.REPO
SCRIPT = REPO / "scripts" / "update" / "mpe_usb_offer.py"
CONFIG = REPO / "config"
sys.path.insert(0, str(REPO / "scripts" / "update"))
sys.path.insert(0, str(REPO / "scripts" / "image"))
import mpe_release  # noqa: E402
import mpe_usb_offer as usb  # noqa: E402

TOOLS = ("gpg", "gpgv")
MISSING = fx.missing_tools(*TOOLS)
INSTALLED_BUILD = fx.BUILD


def _directive(text: str, key: str) -> list[str]:
    return re.findall(rf"^{re.escape(key)}=(.*)$", text, re.M)


class Rig:
    """A fake appliance: /sys, /dev, sticks to mount, run and update dirs, boot.env."""

    def __init__(self, base: Path, keyring: Path | None = None) -> None:
        self.base = base
        self.sys = base / "sys"
        self.dev = base / "dev"
        self.run = base / "run"
        self.update = base / "state" / "update"
        self.keys = base / "keys"
        self.sticks = base / "sticks"
        self.types = base / "types"
        self.log = base / "calls.log"
        for d in (self.sys / "class" / "block", self.dev, self.run, self.update / "trusted-keys",
                  self.keys, self.sticks, self.types):
            d.mkdir(parents=True, exist_ok=True)
        if keyring is not None:
            (self.keys / "release.gpg").write_bytes(keyring.read_bytes())
        self.release_json = base / "release.json"
        self.release_json.write_text(json.dumps({"version": "2026.12.01", "build": INSTALLED_BUILD}))
        self.boot_env = base / "boot.env"
        self.set_boot("mmcblk0p3")
        self.add_disk("mmcblk0", usb_bus=False, parts=("mmcblk0p1", "mmcblk0p3"))
        self.mount = self._script("mount", 'echo "mount $*" >> LOG\n'
                                  f'cp -a "{self.sticks}/$(basename "$5")/." "$6/"\n')
        self.umount = self._script("umount", 'echo "umount $*" >> LOG\n'
                                   'for a; do mp="$a"; done\n'
                                   'find "$mp" -mindepth 1 -delete\n')
        self.blkid = self._script("blkid", 'echo "blkid $*" >> LOG\n'
                                  f't="{self.types}/$(basename "$5")"\n'
                                  '[ -f "$t" ] || exit 2\ncat "$t"\n')

    def _script(self, name: str, body: str) -> Path:
        p = self.base / f"fake-{name}"
        p.write_text("#!/bin/sh\n" + body.replace("LOG", f'"{self.log}"'))
        p.chmod(0o755)
        return p

    def set_boot(self, dev: str) -> None:
        self.boot_env.write_text(f"MPE_SYSTEM_DEV=/dev/{dev}\n")

    def add_disk(self, disk: str, *, usb_bus: bool = True, parts: tuple[str, ...] = (),
                 fstype: str | None = "vfat") -> None:
        bus = "pci0000:00/0000:00:14.0/usb1/1-1/1-1:1.0/host0/target0:0:0/0:0:0:0" if usb_bus \
            else "platform/soc/mmc0/mmc0:0001"
        d = self.sys / "devices" / bus / "block" / disk
        d.mkdir(parents=True)
        self._link(disk, d)
        for p in parts:
            (d / p).mkdir()
            (d / p / "partition").write_text("1\n")
            self._link(p, d / p)
            (self.dev / p).touch()
            if fstype:
                (self.types / p).write_text(fstype + "\n")
        (self.dev / disk).touch()
        if fstype and not parts:
            (self.types / disk).write_text(fstype + "\n")

    def _link(self, name: str, target: Path) -> None:
        (self.sys / "class" / "block" / name).symlink_to(os.path.relpath(
            target, self.sys / "class" / "block"))

    def remove_disk(self, disk: str) -> None:
        for link in list((self.sys / "class" / "block").iterdir()):
            if link.name.startswith(disk):
                link.unlink()

    def put(self, dev: str, rel: str, data: bytes | Path) -> Path:
        dest = self.sticks / dev / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(data, Path):
            shutil.copyfile(data, dest)
        else:
            dest.write_bytes(data)
        return dest

    def settings(self, **kw) -> None:
        (self.update / "settings.json").write_text(json.dumps({"schema": 1, **kw}))

    def args(self, *cmd: str) -> list[str]:
        return [*cmd, "--sys-dir", str(self.sys), "--dev-dir", str(self.dev),
                "--mount-cmd", str(self.mount), "--umount-cmd", str(self.umount),
                "--blkid-cmd", str(self.blkid), "--run-dir", str(self.run),
                "--update-dir", str(self.update), "--keys-dir", str(self.keys),
                "--release-json", str(self.release_json), "--boot-env", str(self.boot_env)]

    def scan(self) -> dict:
        self.assert_rc(usb.main(self.args("scan")), 0)
        return json.loads((self.run / "usb-update.json").read_text())

    def assert_rc(self, got: int, want: int) -> None:
        if got != want:
            raise AssertionError(f"exit {got}, wanted {want}")

    def calls(self) -> list[str]:
        return self.log.read_text().splitlines() if self.log.exists() else []

    def mounted(self) -> list[str]:
        return [c for c in self.calls() if c.startswith("mount ")]


class Fixtures(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        if MISSING:
            raise unittest.SkipTest(f"USB offer tests need {', '.join(MISSING)} (CI installs them)")
        cls._tmp = tempfile.TemporaryDirectory()
        cls.base = Path(cls._tmp.name)
        cls.gnupg = cls.base / "gnupg"
        cls.key = fx.make_gpg_home(cls.gnupg)
        cls.keyring = fx.export_keyring(cls.gnupg, cls.base / "release.gpg")
        cls.own_gnupg = cls.base / "gnupg-own"
        cls.own_key = fx.make_gpg_home(cls.own_gnupg, "Own Builds")
        cls.own_keyring = fx.export_keyring(cls.own_gnupg, cls.base / "own.gpg")
        rel = cls.base / "rel"
        cls.signed, cls.man_signed, _ = build_release(rel / "signed", cls.gnupg, cls.key, 1,
                                                      build=INSTALLED_BUILD + 1)
        cls.unsigned, _, _ = build_release(rel / "unsigned", cls.gnupg, cls.key, 2,
                                           build=INSTALLED_BUILD + 2, sig=b"")
        cls.own_signed, cls.man_own, _ = build_release(rel / "own", cls.own_gnupg, cls.own_key, 3,
                                                       build=INSTALLED_BUILD + 3)
        cls.older, _, _ = build_release(rel / "older", cls.gnupg, cls.key, 4,
                                        build=INSTALLED_BUILD)

    @classmethod
    def tearDownClass(cls) -> None:
        fx.kill_gpg_agent(cls.gnupg)
        fx.kill_gpg_agent(cls.own_gnupg)
        cls._tmp.cleanup()

    def setUp(self) -> None:
        self._case = tempfile.TemporaryDirectory()
        self.addCleanup(self._case.cleanup)
        self.rig = Rig(Path(self._case.name), self.keyring)


class ScanTests(Fixtures):
    def test_a_signed_release_gives_an_offer(self) -> None:
        r = self.rig
        r.add_disk("sda", parts=("sda1",))
        r.put("sda1", "MPE-Update/mpe-2026.12.20.mpeu", self.signed)
        out = r.scan()
        self.assertEqual(out["schema"], 1)
        self.assertEqual(len(out["offers"]), 1)
        o = out["offers"][0]
        self.assertEqual(o["device"], "sda1")
        self.assertEqual(o["path"], str(r.run / "usb" / "sda1" / "MPE-Update" / "mpe-2026.12.20.mpeu"))
        self.assertEqual(o["build"], INSTALLED_BUILD + 1)
        self.assertEqual(o["version"], self.man_signed["version"])
        self.assertEqual(o["signature"], "release-key")
        self.assertEqual(o["payload_bytes"], sum(
            m["size"] for m in self.man_signed["members"]
            if m["name"] in ("system.squashfs", "boot.tar")))
        self.assertRegex(o["manifest_sha256"], r"^[0-9a-f]{64}$")
        self.assertIn("summary", o)
        self.assertEqual(out["keys"], [])

    def test_a_release_at_the_stick_root_is_found_too(self) -> None:
        r = self.rig
        r.add_disk("sda", parts=("sda1",))
        r.put("sda1", "mine.mpeu", self.signed)
        self.assertEqual([o["path"].rsplit("/", 1)[1] for o in r.scan()["offers"]], ["mine.mpeu"])

    def test_an_unsigned_release_is_offered_only_with_allow_unsigned(self) -> None:
        r = self.rig
        r.add_disk("sda", parts=("sda1",))
        r.put("sda1", "MPE-Update/u.mpeu", self.unsigned)
        self.assertEqual(r.scan()["offers"], [])
        r.settings(allow_unsigned=True)
        offers = r.scan()["offers"]
        self.assertEqual([o["signature"] for o in offers], ["unchecked"])

    def test_only_builds_newer_than_installed_are_offered(self) -> None:
        r = self.rig
        r.add_disk("sda", parts=("sda1",))
        r.put("sda1", "MPE-Update/same.mpeu", self.older)
        self.assertEqual(r.scan()["offers"], [])

    def test_the_newest_offer_comes_first(self) -> None:
        r = self.rig
        r.settings(allow_unsigned=True)
        r.add_disk("sda", parts=("sda1",))
        r.put("sda1", "MPE-Update/a.mpeu", self.signed)
        r.put("sda1", "MPE-Update/b.mpeu", self.unsigned)
        self.assertEqual([o["build"] for o in r.scan()["offers"]],
                         [INSTALLED_BUILD + 2, INSTALLED_BUILD + 1])

    def test_garbage_and_truncated_files_give_no_offer_and_no_crash(self) -> None:
        r = self.rig
        r.add_disk("sda", parts=("sda1",))
        r.put("sda1", "MPE-Update/junk.mpeu", b"not a release" * 100)
        r.put("sda1", "MPE-Update/empty.mpeu", b"")
        r.put("sda1", "MPE-Update/cut.mpeu", self.signed.read_bytes()[:3000])
        self.assertEqual(r.scan()["offers"], [])

    def test_at_most_eight_release_files_are_looked_at(self) -> None:
        r = self.rig
        r.add_disk("sda", parts=("sda1",))
        for i in range(12):
            r.put("sda1", f"MPE-Update/r{i:02d}.mpeu", self.signed)
        self.assertEqual(len(r.scan()["offers"]), 8)

    def test_a_tampered_manifest_gives_no_offer(self) -> None:
        r = self.rig
        r.add_disk("sda", parts=("sda1",))
        bad, _, _ = build_release(self.base / "rel" / "tamper", self.gnupg, self.key, 9,
                                  build=INSTALLED_BUILD + 5, tamper=True)
        r.put("sda1", "MPE-Update/t.mpeu", bad)
        self.assertEqual(r.scan()["offers"], [])

    def test_a_symlinked_release_is_ignored(self) -> None:
        r = self.rig
        r.add_disk("sda", parts=("sda1",))
        stick = r.sticks / "sda1" / "MPE-Update"
        stick.mkdir(parents=True)
        (stick / "link.mpeu").symlink_to(self.signed)
        self.assertEqual(r.scan()["offers"], [])


class KeyTests(Fixtures):
    def key_file(self) -> Path:
        return self.own_keyring

    def test_a_key_file_gives_the_fingerprint_gpg_reports(self) -> None:
        r = self.rig
        r.add_disk("sda", parts=("sda1",))
        r.put("sda1", "MPE-Update/keys/mine.gpg", self.key_file())
        keys = r.scan()["keys"]
        self.assertEqual(len(keys), 1)
        colons = subprocess.run(["gpg", "--batch", "--show-keys", "--with-colons",
                                 str(self.key_file())], capture_output=True, text=True).stdout
        fpr = next(ln.split(":")[9] for ln in colons.splitlines() if ln.startswith("fpr:"))
        self.assertEqual(keys[0]["fingerprint"], fpr)
        self.assertEqual(keys[0]["fingerprint"], self.own_key)
        self.assertEqual(keys[0]["device"], "sda1")
        self.assertEqual(keys[0]["path"], str(r.run / "usb" / "sda1" / "MPE-Update" / "keys" / "mine.gpg"))
        self.assertIn("Own Builds", keys[0]["uid"])

    def test_oversized_and_malformed_keys_are_skipped(self) -> None:
        r = self.rig
        r.add_disk("sda", parts=("sda1",))
        r.put("sda1", "MPE-Update/keys/big.gpg", self.key_file().read_bytes() + b"\0" * 70_000)
        r.put("sda1", "MPE-Update/keys/junk.gpg", b"hello")
        r.put("sda1", "MPE-Update/keys/armor.gpg", b"-----BEGIN PGP PUBLIC KEY BLOCK-----\n")
        self.assertEqual(r.scan()["keys"], [])

    def test_at_most_four_keys(self) -> None:
        r = self.rig
        r.add_disk("sda", parts=("sda1",))
        for i in range(6):
            r.put("sda1", f"MPE-Update/keys/k{i}.gpg", self.key_file())
        self.assertEqual(len(r.scan()["keys"]), 4)

    def test_fingerprint_refuses_other_key_versions_and_secret_keys(self) -> None:
        data = self.key_file().read_bytes()
        self.assertEqual(usb.key_info(data)["fingerprint"], self.own_key)
        # new-format public-key packet (tag 6), version 5
        body = bytes([5]) + b"\0" * 20
        self.assertIsNone(usb.key_info(bytes([0xC6, len(body)]) + body))
        # a secret-key packet (tag 5) first
        self.assertIsNone(usb.key_info(bytes([0xC5, len(body)]) + b"\x04" + body[1:]))
        self.assertIsNone(usb.key_info(b""))

    def test_trust_key_copies_the_key_and_an_own_signed_release_is_then_trusted(self) -> None:
        r = self.rig
        r.add_disk("sda", parts=("sda1",))
        r.put("sda1", "MPE-Update/own.mpeu", self.own_signed)
        keyfile = r.put("sda1", "MPE-Update/keys/mine.gpg", self.key_file())
        self.assertEqual(r.scan()["offers"], [])
        mounted = r.run / "usb" / "sda1" / "MPE-Update" / "keys" / "mine.gpg"
        self.assertTrue(mounted.is_file())
        r.assert_rc(usb.main(r.args("trust-key", str(mounted))), 0)
        dest = r.update / "trusted-keys" / f"{self.own_key}.gpg"
        self.assertEqual(dest.read_bytes(), keyfile.read_bytes())
        self.assertEqual(stat.S_IMODE(dest.stat().st_mode), 0o644)
        offers = r.scan()["offers"]
        self.assertEqual([o["signature"] for o in offers], ["trusted-key"])

    def test_trust_key_refuses_a_path_outside_the_usb_mounts(self) -> None:
        r = self.rig
        outside = r.base / "elsewhere.gpg"
        outside.write_bytes(self.key_file().read_bytes())
        r.assert_rc(usb.main(r.args("trust-key", str(outside))), 1)
        self.assertEqual(list((r.update / "trusted-keys").iterdir()), [])

    def test_trust_key_refuses_a_link_out_of_the_usb_mounts(self) -> None:
        r = self.rig
        d = r.run / "usb" / "sda1"
        d.mkdir(parents=True)
        outside = r.base / "elsewhere.gpg"
        outside.write_bytes(self.key_file().read_bytes())
        (d / "k.gpg").symlink_to(outside)
        r.assert_rc(usb.main(r.args("trust-key", str(d / "k.gpg"))), 1)
        self.assertEqual(list((r.update / "trusted-keys").iterdir()), [])

    def test_trust_key_refuses_a_bad_key_and_writes_nothing(self) -> None:
        r = self.rig
        d = r.run / "usb" / "sda1"
        d.mkdir(parents=True)
        (d / "bad.gpg").write_bytes(b"\xc6\x16\x05" + b"\0" * 21)
        r.assert_rc(usb.main(r.args("trust-key", str(d / "bad.gpg"))), 1)
        self.assertEqual(list((r.update / "trusted-keys").iterdir()), [])


class DeviceTests(Fixtures):
    def test_removal_clears_the_offer_and_unmounts(self) -> None:
        r = self.rig
        r.add_disk("sda", parts=("sda1",))
        r.put("sda1", "MPE-Update/a.mpeu", self.signed)
        self.assertEqual(len(r.scan()["offers"]), 1)
        r.remove_disk("sda")
        self.assertEqual(r.scan()["offers"], [])
        self.assertTrue(any(c.startswith("umount ") and "-l" in c for c in r.calls()))
        self.assertFalse((r.run / "usb" / "sda1").exists())

    def test_the_boot_disk_is_never_scanned(self) -> None:
        r = self.rig
        r.add_disk("sdb", parts=("sdb1", "sdb3"))
        r.set_boot("sdb3")
        r.put("sdb1", "MPE-Update/a.mpeu", self.signed)
        r.put("sdb3", "MPE-Update/a.mpeu", self.signed)
        self.assertEqual(r.scan()["offers"], [])
        self.assertEqual(r.mounted(), [])
        self.assertFalse(any("sdb" in c for c in r.calls() if c.startswith("blkid")))

    def test_without_a_known_boot_disk_nothing_is_scanned(self) -> None:
        r = self.rig
        r.add_disk("sda", parts=("sda1",))
        r.put("sda1", "MPE-Update/a.mpeu", self.signed)
        r.boot_env.unlink()
        self.assertEqual(r.scan()["offers"], [])
        self.assertEqual(r.mounted(), [])

    def test_a_non_usb_disk_is_not_scanned(self) -> None:
        r = self.rig
        r.add_disk("mmcblk1", usb_bus=False, parts=("mmcblk1p1",))
        r.put("mmcblk1p1", "MPE-Update/a.mpeu", self.signed)
        self.assertEqual(r.scan()["offers"], [])
        self.assertEqual(r.mounted(), [])

    def test_partitions_are_scanned_not_their_disk(self) -> None:
        r = self.rig
        r.add_disk("sda", parts=("sda1",))
        (r.types / "sda").write_text("vfat\n")
        r.put("sda1", "MPE-Update/a.mpeu", self.signed)
        r.put("sda", "MPE-Update/a.mpeu", self.signed)
        r.scan()
        self.assertEqual(len(r.mounted()), 1)
        self.assertRegex(r.mounted()[0], r"sda1")

    def test_a_disk_without_partitions_is_scanned_whole(self) -> None:
        r = self.rig
        r.add_disk("sdc")
        r.put("sdc", "MPE-Update/a.mpeu", self.signed)
        self.assertEqual([o["device"] for o in r.scan()["offers"]], ["sdc"])

    def test_mounts_are_read_only_nosuid_nodev_noexec_and_typed(self) -> None:
        r = self.rig
        r.add_disk("sda", parts=("sda1",), fstype="exfat")
        r.put("sda1", "MPE-Update/a.mpeu", self.signed)
        r.scan()
        self.assertEqual(r.mounted(), [
            f"mount -o ro,nosuid,nodev,noexec -t exfat {r.dev / 'sda1'} {r.run / 'usb' / 'sda1'}"])
        self.assertEqual(r.calls()[0].split()[:5], ["blkid", "-o", "value", "-s", "TYPE"])

    def test_other_filesystems_are_not_mounted(self) -> None:
        r = self.rig
        r.add_disk("sda", parts=("sda1",), fstype="ntfs")
        r.put("sda1", "MPE-Update/a.mpeu", self.signed)
        self.assertEqual(r.scan()["offers"], [])
        self.assertEqual(r.mounted(), [])

    def test_ext4_is_allowed(self) -> None:
        r = self.rig
        r.add_disk("sda", parts=("sda1",), fstype="ext4")
        r.put("sda1", "MPE-Update/a.mpeu", self.signed)
        self.assertEqual(len(r.scan()["offers"]), 1)

    def test_a_stick_with_nothing_is_unmounted_again(self) -> None:
        r = self.rig
        r.add_disk("sda", parts=("sda1",))
        r.put("sda1", "photos/cat.jpg", b"x")
        out = r.scan()
        self.assertEqual((out["offers"], out["keys"]), ([], []))
        self.assertTrue(any(c.startswith("umount ") for c in r.calls()))
        self.assertFalse((r.run / "usb" / "sda1").exists())

    def test_odd_device_names_are_never_passed_on(self) -> None:
        r = self.rig
        r.add_disk("sdz;touch x", parts=())
        r.add_disk("sdy", parts=("sdy1 -o suid",))
        self.assertEqual(r.scan()["offers"], [])
        self.assertEqual(r.mounted(), [])
        self.assertEqual([c for c in r.calls() if c.startswith("blkid")], [])

    def test_a_failed_mount_gives_no_offer_and_no_crash(self) -> None:
        r = self.rig
        r.add_disk("sda", parts=("sda1",))
        r.mount.write_text("#!/bin/sh\nexit 32\n")
        self.assertEqual(r.scan()["offers"], [])
        self.assertFalse((r.run / "usb" / "sda1").exists())

    def test_the_result_is_world_readable_json(self) -> None:
        r = self.rig
        r.scan()
        p = r.run / "usb-update.json"
        self.assertEqual(stat.S_IMODE(p.stat().st_mode), 0o644)
        self.assertEqual(json.loads(p.read_text())["offers"], [])

    def test_a_scan_with_a_changing_device_set_runs_again(self) -> None:
        r = self.rig
        r.add_disk("sda", parts=("sda1",))
        r.put("sda1", "MPE-Update/a.mpeu", self.signed)
        # a second stick is plugged in while the first is being read
        state = {"done": False}
        real = usb.list_devices

        def spy(*a, **kw):
            if r.mounted() and not state["done"]:
                state["done"] = True
                r.add_disk("sdd", parts=("sdd1",))
                r.put("sdd1", "MPE-Update/b.mpeu", self.signed)
            return real(*a, **kw)

        usb.list_devices = spy
        self.addCleanup(setattr, usb, "list_devices", real)
        self.assertEqual(sorted(o["device"] for o in r.scan()["offers"]), ["sda1", "sdd1"])


class SourceTests(unittest.TestCase):
    def test_it_never_uses_a_shell(self) -> None:
        text = SCRIPT.read_text(encoding="utf-8")
        self.assertNotIn("shell=True", text)
        self.assertNotIn("os.system", text)
        self.assertNotRegex(text, r"^import (requests|urllib3)", re.M)

    def test_it_is_stdlib_only(self) -> None:
        text = SCRIPT.read_text(encoding="utf-8")
        for mod in re.findall(r"^(?:import|from) (\w+)", text, re.M):
            self.assertTrue(mod in sys.stdlib_module_names or mod in
                            {"mpe_update", "mpe_check", "mpe_release"}, mod)


class UnitTests(unittest.TestCase):
    def test_the_udev_rule(self) -> None:
        rule = (CONFIG / "99-mpe-usb-update.rules").read_text(encoding="utf-8")
        lines = [ln for ln in rule.splitlines() if ln.strip() and not ln.startswith("#")]
        self.assertEqual(lines, ['ACTION=="add|remove", SUBSYSTEM=="block", ENV{ID_BUS}=="usb", '
                                 'RUN+="/usr/bin/systemctl start --no-block mpe-usb-update.service"'])

    def test_install_udev_rules_installs_it(self) -> None:
        text = (REPO / "scripts" / "install-udev-rules.sh").read_text(encoding="utf-8")
        self.assertIn("99-mpe-usb-update.rules", text)

    def test_the_service(self) -> None:
        text = (CONFIG / "mpe-usb-update.service").read_text(encoding="utf-8")
        self.assertEqual(_directive(text, "Type"), ["oneshot"])
        self.assertEqual(_directive(text, "Nice"), ["19"])
        self.assertEqual(_directive(text, "CPUAffinity"), ["0 1"])
        self.assertEqual(_directive(text, "IOSchedulingClass"), ["idle"])
        self.assertEqual(_directive(text, "TimeoutStartSec"), ["120"])
        self.assertEqual(_directive(text, "ExecStart"), [
            "/usr/bin/python3 -I @MPE_MODULE_REPO@/scripts/update/mpe_usb_offer.py scan"])
        self.assertNotRegex(text, r"(?m)^\[Install\]")
        self.assertTrue(SCRIPT.is_file())

    def test_there_is_no_template_unit(self) -> None:
        self.assertEqual(list(CONFIG.glob("mpe-usb-update@*")), [])

    def test_the_rollback_restore_unit_names_it(self) -> None:
        restore = (CONFIG / "mpe-update-rollback-restore.service").read_text(encoding="utf-8")
        before = " ".join(_directive(restore, "Before")).split()
        self.assertIn("mpe-usb-update.service", before)

    def test_the_image_allowlist_has_the_unit_and_the_rule(self) -> None:
        paths = mpe_release.config_unit_paths(CONFIG)
        self.assertIn("etc/systemd/system/mpe-usb-update.service", paths)
        self.assertIn("etc/udev/rules.d/99-mpe-usb-update.rules", paths)


if __name__ == "__main__":
    unittest.main()
