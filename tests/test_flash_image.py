"""Flashable A/B image, task 2.3 of the update plan: make-flash-image.sh.

The release is assembled here from parts (its own squashfs with chosen owners,
boot.tar, a manifest signed by a throwaway key), so the image checks do not
depend on make-release.sh; one test runs the two scripts end to end. Everything
is rootless. Skips with a reason when a tool is missing locally; CI installs
squashfs-tools, gnupg, mtools and dosfstools (.github/workflows/test.yml).
"""

from __future__ import annotations

import errno
import hashlib
import io
import json
import os
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import image_release_fixture as fx  # noqa: E402

sys.path.insert(0, str(fx.REPO / "scripts" / "image"))
import mpe_release  # noqa: E402

TOOLS = ("sfdisk", "mkfs.vfat", "mcopy", "mmd", "mke2fs", "debugfs", "mksquashfs", "unsquashfs",
         "gpg", "gpgv", "git", "numfmt")
MISSING = fx.missing_tools(*TOOLS)
SKIP_WHY = f"flash image tests need {', '.join(MISSING)} (CI installs them)"
TEMPLATE = "usr/share/mpe/state-template"
HOME_UID, HOME_GID = 4321, 4322  # not the test runner's, not root: the owners must come from the squashfs
CARD = 16_000_000_000


def has_data(path: Path, start: int, end: int) -> bool:
    """True when any byte in [start, end) of a sparse file is allocated."""
    fd = os.open(path, os.O_RDONLY)
    try:
        pos = os.lseek(fd, start, os.SEEK_DATA)
    except OSError as e:
        if e.errno == errno.ENXIO:
            return False
        raise
    finally:
        os.close(fd)
    return pos < end


def read_at(path: Path, offset: int, size: int) -> bytes:
    with open(path, "rb") as f:
        f.seek(offset)
        return f.read(size)


def part(n: int) -> dict:
    return mpe_release.layout()[n - 1]


def fat_read(image: Path, n: int, name: str) -> bytes:
    p = subprocess.run(["mcopy", "-n", "-i", f"{image}@@{part(n)['offset']}", f"::{name}", "-"],
                       capture_output=True, env={**os.environ, "MTOOLS_SKIP_CHECK": "1"})
    if p.returncode != 0:
        raise AssertionError(f"mcopy {name}: {p.stderr.decode()}")
    return p.stdout


def copy_partition(image: Path, n: int, out: Path) -> None:
    """Copy partition N out of IMAGE, sparse, reading only allocated extents."""
    p = part(n)
    start, end = p["offset"], p["offset"] + p["size"]
    with open(image, "rb") as src, open(out, "wb") as dst:
        dst.truncate(p["size"])
        fd, pos = src.fileno(), start
        while pos < end:
            try:
                data = os.lseek(fd, pos, os.SEEK_DATA)
            except OSError:
                break
            if data >= end:
                break
            hole = min(os.lseek(fd, data, os.SEEK_HOLE), end)
            src.seek(data)
            dst.seek(data - start)
            dst.write(src.read(hole - data))
            pos = hole


def debugfs(img: Path, cmd: str) -> str:
    return subprocess.run(["debugfs", "-R", cmd, str(img)], capture_output=True, text=True).stdout


def build_release(base: Path, gnupg: Path, key: str,
                  boot_extra: tuple[tuple[str, bytes], ...] = ()) -> tuple[Path, dict]:
    """An .mpeu with a squashfs whose template has distinct owners. BOOT_EXTRA
    adds files to boot.tar (a release made before make-release refused them)."""
    base.mkdir(parents=True, exist_ok=True)
    root = base / "rootfs"

    def w(rel: str, text: str, mode: int = 0o644) -> None:
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
        p.chmod(mode)

    w("usr/lib/mpe/release.json", json.dumps({"version": fx.VERSION, "build": fx.BUILD, "git_sha": "b" * 40}))
    w(f"{TEMPLATE}/home/pi/.patch_browser_favorites.json", '{"factory": true}\n')
    w(f"{TEMPLATE}/home/pi/Documents/Surge XT/readme.txt", "user patches go here\n")
    w(f"{TEMPLATE}/etc/mpe/mpe.env", "MPE_PI_USER=pi\n")
    w(f"{TEMPLATE}/etc/machine-id", "")
    w(f"{TEMPLATE}/etc/hostname", "mpe\n")
    (root / TEMPLATE / "etc/ssh").mkdir(parents=True)
    w(f"{TEMPLATE}/boot/mpe-device.txt", "# BEGIN usb-gadget\n[pi5]\ndtoverlay=dwc2,dr_mode=peripheral\n[all]\n# END usb-gadget\n")
    w(f"{TEMPLATE}/boot/cmdline.extra", "usbcore.autosuspend=-1\n")
    (root / "home").mkdir()
    pseudo = []
    for p in sorted((root / TEMPLATE).rglob("*")) + [root / TEMPLATE]:
        rel = str(p.relative_to(root))
        under_home = rel.startswith(f"{TEMPLATE}/home/pi")
        uid, gid = (HOME_UID, HOME_GID) if under_home else (0, 0)
        mode = 0o750 if (p.is_dir() and rel == f"{TEMPLATE}/home/pi") else (0o755 if p.is_dir() else 0o644)
        pseudo += ["-p", f'"{rel}" m {mode:o} {uid} {gid}']
    sq = base / "system.squashfs"
    fx.run(["mksquashfs", str(root), str(sq), "-comp", "zstd", "-noappend", "-no-progress", *pseudo])

    boot_tar = base / "boot.tar"
    with tarfile.open(boot_tar, "w") as t:
        for name, data in (("./config.txt", b"[all]\narm_64bit=1\n[all]\ninclude mpe-device.txt\n"),
                           ("./cmdline.txt.in", b"console=tty1 rootwait quiet irqaffinity=0,1 threadirqs "
                                                b"video=HDMI-A-1:d video=HDMI-A-2:d"),
                           ("./kernel_2712.img", os.urandom(200_000)),
                           ("./overlays/dwc2.dtbo", b"\xd0\x0d\xfe\xed" + os.urandom(500)),
                           *boot_extra):
            info = tarfile.TarInfo(name)
            info.size = len(data)
            t.addfile(info, io.BytesIO(data))

    release = {"version": fx.VERSION, "build": fx.BUILD, "git_sha": "b" * 40}
    manifest = mpe_release.build_manifest(release, [("system.squashfs", sq), ("boot.tar", boot_tar)],
                                          [], "test release", None)
    man = base / "manifest.json"
    man.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    sig = base / "manifest.json.sig"
    fx.run(["gpg", "--homedir", str(gnupg), "--batch", "--yes", "--local-user", key,
            "--detach-sign", "--output", str(sig), str(man)])
    mpeu = base / "test.mpeu"
    mpe_release.pack(mpeu, [("system.squashfs", sq), ("boot.tar", boot_tar),
                            ("manifest.json", man), ("manifest.json.sig", sig)])
    return mpeu, manifest


def make_flash(mpeu: Path, out: Path, *extra: str) -> subprocess.CompletedProcess:
    return fx.run(["bash", str(fx.MAKE_FLASH), "--mpeu", str(mpeu), "--out", str(out), *extra], check=False)


@unittest.skipIf(MISSING, SKIP_WHY)
class FlashImage(unittest.TestCase):

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        cls.base = Path(cls._tmp.name)
        cls.gnupg = cls.base / "gnupg"
        cls.key = fx.make_gpg_home(cls.gnupg)
        cls.keyring = fx.export_keyring(cls.gnupg, cls.base / "keyring.gpg")
        cls.mpeu, cls.manifest = build_release(cls.base, cls.gnupg, cls.key)
        cls.pub = cls.base / "unit_key.pub"
        cls.pub.write_text("ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIFakeFakeFakeFakeFakeFakeFakeFakeFakeFakeFake unit\n")
        cls.img = cls.base / "card.img"
        cls.proc = make_flash(cls.mpeu, cls.img, "--size", str(CARD), "--keyring", str(cls.keyring),
                              "--authorized-keys", str(cls.pub))
        if cls.proc.returncode == 0:
            cls.state = cls.base / "state.ext4"
            copy_partition(cls.img, 6, cls.state)

    @classmethod
    def tearDownClass(cls) -> None:
        fx.kill_gpg_agent(cls.gnupg)
        cls._tmp.cleanup()

    def setUp(self) -> None:
        self.assertEqual(self.proc.returncode, 0, self.proc.stdout + self.proc.stderr)

    def test_sfdisk_shows_the_six_partitions(self) -> None:
        dump = json.loads(subprocess.run(["sfdisk", "--json", str(self.img)], capture_output=True,
                                         text=True, check=True).stdout)["partitiontable"]
        self.assertEqual(dump["label"], "gpt")
        got = [(p["name"], p["type"], p["start"] * 512, p["size"] * 512) for p in dump["partitions"]]
        want = [(p["label"], p["type"], p["offset"], p["size"]) for p in mpe_release.layout()]
        self.assertEqual(got, want)
        text = subprocess.run(["sfdisk", "-d", str(self.img)], capture_output=True, text=True, check=True).stdout
        for label in ("mpe-autoboot", "mpe-boot-a", "mpe-boot-b", "mpe-system-a", "mpe-system-b", "mpe-state"):
            self.assertEqual(text.count(f'name="{label}"'), 1, label)
        self.assertEqual(self.img.stat().st_size, CARD // (1 << 20) * (1 << 20))

    def test_every_partition_is_4mib_aligned(self) -> None:
        for p in mpe_release.layout():
            self.assertEqual(p["offset"] % (4 << 20), 0, p["label"])

    def test_autoboot_txt_is_exactly_512_bytes(self) -> None:
        data = fat_read(self.img, 1, "autoboot.txt")
        self.assertEqual(len(data), 512)
        self.assertTrue(data.startswith(
            b"[all]\ntryboot_a_b=1\nboot_partition=2\n[tryboot]\nboot_partition=3\n"))
        self.assertEqual(data, mpe_release.autoboot_txt(2, 3))

    def test_boot_a_has_the_marker_and_the_contract_cmdline(self) -> None:
        marker = json.loads(fat_read(self.img, 2, "mpe-slot.json"))
        sq = mpe_release.member_entry(self.manifest, "system.squashfs")
        self.assertEqual(marker, {"slot": "a", "build": fx.BUILD, "version": fx.VERSION,
                                  "system_sha256": sq["sha256"]})
        cmdline = fat_read(self.img, 2, "cmdline.txt").decode()
        self.assertEqual(cmdline.count("\n"), 1)
        tokens = cmdline.split()
        for t in ("boot=mpe", "mpe.slot=a", "mpe.system=PARTLABEL=mpe-system-a",
                  "mpe.boot=PARTLABEL=mpe-boot-a", "irqaffinity=0,1", "threadirqs",
                  "video=HDMI-A-1:d", "video=HDMI-A-2:d", "usbcore.autosuspend=-1"):
            self.assertIn(t, tokens)
        self.assertFalse([t for t in tokens if t.startswith("root=")])
        self.assertIn(b"dr_mode=peripheral", fat_read(self.img, 2, "mpe-device.txt"))
        self.assertIn(b"include mpe-device.txt", fat_read(self.img, 2, "config.txt"))
        self.assertEqual(fat_read(self.img, 2, "overlays/dwc2.dtbo")[:4], b"\xd0\x0d\xfe\xed")

    def test_system_a_is_the_squashfs_and_slot_b_is_empty(self) -> None:
        sq = mpe_release.member_entry(self.manifest, "system.squashfs")
        blob = read_at(self.img, part(4)["offset"], sq["size"])
        self.assertEqual(hashlib.sha256(blob).hexdigest(), sq["sha256"])
        for n in (3, 5):
            self.assertFalse(has_data(self.img, part(n)["offset"], part(n)["offset"] + part(n)["size"]),
                             f"partition {n} should be empty")
        self.assertTrue(has_data(self.img, part(4)["offset"], part(4)["offset"] + part(4)["size"]),
                        "positive control for the emptiness check")

    def test_state_is_seeded_with_the_image_owners(self) -> None:
        stats = debugfs(self.state, "stats")
        self.assertRegex(stats, r"Filesystem volume name:\s+mpe-state")
        home = debugfs(self.state, 'stat "/home/pi"')
        self.assertRegex(home, rf"User:\s+{HOME_UID}\s+Group:\s+{HOME_GID}")
        self.assertRegex(home, r"Mode:\s+0750")
        self.assertRegex(debugfs(self.state, 'stat "/home/pi/Documents/Surge XT/readme.txt"'),
                         rf"User:\s+{HOME_UID}\s+Group:\s+{HOME_GID}")
        self.assertRegex(debugfs(self.state, 'stat "/etc/mpe/mpe.env"'), r"User:\s+0\s+Group:\s+0")
        self.assertEqual(debugfs(self.state, 'cat "/home/pi/.patch_browser_favorites.json"'), '{"factory": true}\n')
        self.assertIn("mpe\n", debugfs(self.state, 'cat "/etc/hostname"'))

    def test_authorized_keys_go_to_state_only(self) -> None:
        ak = debugfs(self.state, 'stat "/home/pi/.ssh/authorized_keys"')
        self.assertRegex(ak, rf"User:\s+{HOME_UID}\s+Group:\s+{HOME_GID}")
        self.assertRegex(ak, r"Mode:\s+0600")
        self.assertRegex(debugfs(self.state, 'stat "/home/pi/.ssh"'), r"Mode:\s+0700")
        self.assertIn("unit", debugfs(self.state, 'cat "/home/pi/.ssh/authorized_keys"'))

    def test_the_image_is_sparse(self) -> None:
        st = self.img.stat()
        self.assertLess(st.st_blocks * 512, st.st_size // 50, "allocated blocks should be a few MiB")
        self.assertIn("on disk (sparse)", self.proc.stdout)


@unittest.skipIf(MISSING, SKIP_WHY)
class FlashImageRefusals(unittest.TestCase):

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        cls.base = Path(cls._tmp.name)
        cls.gnupg = cls.base / "gnupg"
        cls.key = fx.make_gpg_home(cls.gnupg)
        cls.mpeu, _m = build_release(cls.base, cls.gnupg, cls.key)

    @classmethod
    def tearDownClass(cls) -> None:
        fx.kill_gpg_agent(cls.gnupg)
        cls._tmp.cleanup()

    def assertRefused(self, proc: subprocess.CompletedProcess, why: str, out: Path) -> None:
        self.assertNotEqual(proc.returncode, 0, proc.stdout)
        self.assertIn(why, proc.stderr)
        self.assertFalse(out.exists())

    def test_a_card_under_16gb_is_refused(self) -> None:
        out = self.base / "small.img"
        self.assertRefused(make_flash(self.mpeu, out, "--size", "8GB"), "smallest supported card", out)

    def test_a_tampered_release_is_refused(self) -> None:
        bad = self.base / "bad.mpeu"
        data = bytearray(self.mpeu.read_bytes())
        data[600] ^= 0x01
        bad.write_bytes(bytes(data))
        out = self.base / "bad.img"
        self.assertRefused(make_flash(bad, out), "does not match its manifest", out)

    def test_another_key_is_refused(self) -> None:
        other = self.base / "other-gnupg"
        fx.make_gpg_home(other, "Not The Release Key")
        try:
            ring = fx.export_keyring(other, self.base / "other.gpg")
        finally:
            fx.kill_gpg_agent(other)
        out = self.base / "other.img"
        self.assertRefused(make_flash(self.mpeu, out, "--keyring", str(ring)), "signature does not verify", out)

    def test_a_release_carrying_the_imager_seed_is_refused(self) -> None:
        seeded, _m = build_release(self.base / "seeded", self.gnupg, self.key, (
            ("./user-data", fx.imager_user_data().encode()),
            ("./network-config", fx.imager_network_config().encode())))
        out = self.base / "seeded.img"
        proc = make_flash(seeded, out)
        self.assertRefused(proc, "first-boot seed or credential files", out)
        self.assertIn("user-data: first-boot seed", proc.stderr)
        self.assertNotIn(fx.FAKE_PSK, proc.stdout + proc.stderr)

    def test_a_private_key_as_authorized_keys_is_refused(self) -> None:
        priv = self.base / "id_test"
        priv.write_text(fx.FAKE_PRIVATE_KEY + "x\n")
        out = self.base / "priv.img"
        self.assertRefused(make_flash(self.mpeu, out, "--authorized-keys", str(priv)), "private key", out)


@unittest.skipIf(MISSING, SKIP_WHY)
class ReleaseToFlashImage(unittest.TestCase):
    """make-release.sh then make-flash-image.sh, as the hardware recipe runs them."""

    def test_end_to_end(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            f = fx.Fixture(Path(tmp))
            try:
                rel = f.make_release()
                self.assertEqual(rel.returncode, 0, rel.stdout + rel.stderr)
                ring = fx.export_keyring(f.gnupg, Path(tmp) / "ring.gpg")
                img = Path(tmp) / "e2e.img"
                p = make_flash(f.mpeu(), img, "--keyring", str(ring))
                self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
                self.assertIn(b"dtoverlay=vc4-kms-dsi-7inch", fat_read(img, 2, "mpe-device.txt"))
                marker = json.loads(fat_read(img, 2, "mpe-slot.json"))
                self.assertEqual((marker["slot"], marker["build"]), ("a", fx.BUILD))
                # The boot side's lines reach the card (config/boot-mpe/, via the sealed root).
                tokens = fat_read(img, 2, "cmdline.txt").decode().split()
                self.assertIn("panic=10", tokens)
                self.assertEqual([t for t in tokens if t.startswith("boot=")], ["boot=mpe"])
                self.assertIn(b"dtparam=watchdog=on", fat_read(img, 2, "config.txt"))
            finally:
                f.close()


if __name__ == "__main__":
    unittest.main()
