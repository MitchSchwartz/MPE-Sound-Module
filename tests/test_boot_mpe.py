"""The boot=mpe root: cmdline, bind plan, /state fallback, sweep, grow, trial reboot.

Update plan task 2.2. Nothing here needs root, a block device or a Pi: the
initramfs functions (config/initramfs/scripts/mpe-functions) run under dash with
MPE_BOOT_DRYRUN=1, which prints each system command instead of running it, and
with stub blkid/e2fsck/mount on paths the tests choose. What only hardware can
show (the real mounts, the firmware's tryboot node, the watchdog) is listed in
docs/BOOT-MPE.md.
"""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
LIB = REPO / "config" / "initramfs" / "scripts" / "mpe-functions"
BOOT_SCRIPT = REPO / "config" / "initramfs" / "scripts" / "mpe"
HOOK = REPO / "config" / "initramfs" / "hooks" / "mpe"
BINDS = REPO / "config" / "platform" / "state-binds.list"
PHASE1 = REPO / "scripts" / "state" / "setup-state-partition.sh"
GENERATOR = REPO / "scripts" / "state" / "mpe-slot-generator.sh"
TRIAL = REPO / "scripts" / "state" / "reboot-if-trial.sh"
AUDIT = REPO / "scripts" / "state" / "overlay-audit.sh"
INSTALLER = REPO / "scripts" / "state" / "install-boot-mpe.sh"
GROW = REPO / "scripts" / "state" / "mpe_state_grow.py"
FIXTURES = REPO / "tests" / "fixtures" / "boot_mpe"
SH = shutil.which("dash") or "sh"

GOOD = ("console=tty1 boot=mpe mpe.slot=a mpe.system=PARTLABEL=mpe-system-a "
        "mpe.boot=PARTLABEL=mpe-boot-a panic=10 quiet")


def sh(snippet: str, env: dict[str, str] | None = None, shell: str = SH) -> subprocess.CompletedProcess:
    """Run SNIPPET under a POSIX shell with the boot functions sourced."""
    return subprocess.run(
        [shell, "-c", f'. "{LIB}"; {snippet}'],
        capture_output=True, text=True, env={**os.environ, **(env or {})},
    )


def write_exec(path: Path, body: str) -> Path:
    path.write_text(body)
    path.chmod(0o755)
    return path


def u32(value: int) -> bytes:
    return value.to_bytes(4, "big")


def load_grow():
    spec = importlib.util.spec_from_file_location("mpe_state_grow", GROW)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    sys.modules[spec.name] = mod  # dataclasses look the module up
    spec.loader.exec_module(mod)
    return mod


# --- command line --------------------------------------------------------------

class CmdlineTests(unittest.TestCase):

    def parse(self, cmdline: str) -> tuple[int, dict[str, str]]:
        proc = sh(f"mpe_parse_cmdline '{cmdline}'; rc=$?; "
                  'echo "rc=$rc"; echo "slot=$MPE_SLOT"; echo "system=$MPE_SYSTEM"; '
                  'echo "boot=$MPE_BOOT"; echo "state=$MPE_STATE"; '
                  'echo "noreboot=$MPE_NOREBOOT"; echo "err=$MPE_PARSE_ERROR"')
        self.assertEqual(proc.returncode, 0, proc.stderr)
        vals = dict(line.split("=", 1) for line in proc.stdout.splitlines())
        return int(vals.pop("rc")), vals

    def test_a_good_line_gives_every_value(self) -> None:
        rc, v = self.parse(GOOD)
        self.assertEqual(rc, 0, v)
        self.assertEqual(v["slot"], "a")
        self.assertEqual(v["system"], "PARTLABEL=mpe-system-a")
        self.assertEqual(v["boot"], "PARTLABEL=mpe-boot-a")
        self.assertEqual(v["state"], "PARTLABEL=mpe-state")  # default
        self.assertEqual(v["noreboot"], "0")

    def test_slot_b_and_explicit_state(self) -> None:
        rc, v = self.parse("boot=mpe mpe.slot=b mpe.system=PARTLABEL=mpe-system-b "
                           "mpe.boot=PARTLABEL=mpe-boot-b mpe.state=PARTUUID=0a1b-06 mpe.noreboot")
        self.assertEqual(rc, 0, v)
        self.assertEqual((v["slot"], v["state"], v["noreboot"]), ("b", "PARTUUID=0a1b-06", "1"))

    def test_device_paths_and_partuuids_are_accepted(self) -> None:
        rc, v = self.parse("boot=mpe mpe.slot=a mpe.system=/dev/mmcblk0p4 "
                           "mpe.boot=PARTUUID=1234ABCD-02")
        self.assertEqual(rc, 0, v)

    def test_not_an_mpe_boot(self) -> None:
        for line in ("root=/dev/mmcblk0p2 rootwait", "",
                     # the last boot= wins, as in initramfs-tools' /init
                     GOOD + " boot=local"):
            with self.subTest(line=line):
                rc, _v = self.parse(line)
                self.assertEqual(rc, 2)

    def test_malformed_lines_refuse(self) -> None:
        base = "boot=mpe mpe.system=PARTLABEL=mpe-system-a mpe.boot=PARTLABEL=mpe-boot-a"
        bad = {
            "no slot": base,
            "slot c": base + " mpe.slot=c",
            "slot A": base + " mpe.slot=A",
            "empty slot": base + " mpe.slot=",
            "no system": "boot=mpe mpe.slot=a mpe.boot=PARTLABEL=mpe-boot-a",
            "no boot": "boot=mpe mpe.slot=a mpe.system=PARTLABEL=mpe-system-a",
            "other slot's system": base.replace("system-a", "system-b") + " mpe.slot=a",
            "other slot's boot": base.replace("boot-a", "boot-b") + " mpe.slot=a",
            "wrong state label": base + " mpe.slot=a mpe.state=PARTLABEL=data",
            "conflicting repeat": base + " mpe.slot=a mpe.slot=b",
            "UUID= form": base.replace("PARTLABEL=mpe-boot-a", "UUID=1234") + " mpe.slot=a",
            "dotdot path": base.replace("PARTLABEL=mpe-boot-a", "/dev/../sda2") + " mpe.slot=a",
            "shell metachar": base.replace("mpe-boot-a", "mpe-boot-a;reboot") + " mpe.slot=a",
            "glob": base.replace("PARTLABEL=mpe-boot-a", "/dev/sd*") + " mpe.slot=a",
            "same partition twice": "boot=mpe mpe.slot=a mpe.system=/dev/sda4 mpe.boot=/dev/sda4",
        }
        for name, line in bad.items():
            with self.subTest(name):
                rc, v = self.parse(line)
                self.assertEqual(rc, 1, f"{line!r} -> {v}")
                self.assertTrue(v["err"], "a refusal must say why")

    def test_an_identical_repeat_is_fine(self) -> None:
        rc, v = self.parse(GOOD + " mpe.slot=a")
        self.assertEqual(rc, 0, v)

    def test_a_glob_on_the_line_is_not_expanded(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            Path(d, "boot=mpe").touch()
            proc = subprocess.run([SH, "-c", f'cd "{d}"; . "{LIB}"; mpe_parse_cmdline "*"; echo $?'],
                                  capture_output=True, text=True)
            self.assertEqual(proc.stdout.strip(), "2", proc.stderr)


# --- devices -------------------------------------------------------------------

class DeviceTests(unittest.TestCase):

    def test_disk_of(self) -> None:
        cases = {"/dev/mmcblk0p6": "mmcblk0", "/dev/sda6": "sda", "/dev/sdp6": "sdp",
                 "/dev/sdab12": "sdab", "/dev/nvme0n1p4": "nvme0n1", "/dev/loop0p6": "loop0"}
        snippet = "; ".join(f"mpe_disk_of {k}" for k in cases)
        proc = sh(snippet)
        self.assertEqual(proc.stdout.split(), list(cases.values()), proc.stderr)

    def test_pick_device(self) -> None:
        cases = [
            ("1", "/dev/sda4", "/dev/sda4"),                       # one candidate
            ("1", "/dev/sda4 /dev/mmcblk0p4", "/dev/mmcblk0p4"),   # booted from SD
            ("4", "/dev/mmcblk0p4 /dev/sda4", "/dev/sda4"),        # booted from USB
            ("6", "/dev/nvme0n1p4 /dev/sda4", "/dev/nvme0n1p4"),
            ("", "/dev/sda4 /dev/mmcblk0p4", None),                # unknown mode: refuse
            ("4", "/dev/sda4 /dev/sdb4", None),                    # two USB sticks: refuse
            ("1", "", None),
        ]
        for mode, cands, want in cases:
            with self.subTest(mode=mode, cands=cands):
                proc = sh(f'mpe_pick_device "{mode}" {cands}; echo "rc=$?"; echo "err=$MPE_PICK_ERROR"')
                lines = proc.stdout.splitlines()
                if want is None:
                    self.assertIn("rc=1", lines)
                    self.assertTrue([x for x in lines if x.startswith("err=") and len(x) > 4])
                else:
                    self.assertEqual(lines[0], want)
                    self.assertIn("rc=0", lines)

    def test_read_dt_u32(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)
            (p / "one").write_bytes(u32(1))
            (p / "big").write_bytes(u32(0x01020304))
            (p / "short").write_bytes(b"\x00\x01")
            proc = sh(f'mpe_read_dt_u32 {p}/one; mpe_read_dt_u32 {p}/big; '
                      f'mpe_read_dt_u32 {p}/short || echo short-fails; '
                      f'mpe_read_dt_u32 {p}/missing || echo missing-fails')
            self.assertEqual(proc.stdout.split(),
                             ["1", str(0x01020304), "short-fails", "missing-fails"], proc.stderr)


# --- /state decision and sweep --------------------------------------------------

class StateDecisionTests(unittest.TestCase):

    def test_decision_table(self) -> None:
        table = [
            ("0", "", "fallback missing"),
            ("0", "0", "fallback missing"),
            ("1", "0", "mount"),
            ("1", "1", "mount"),            # errors corrected
            ("1", "2", "mount"),            # corrected, reboot advised (not root: fine)
            ("1", "3", "mount"),
            ("1", "4", "fallback fsck-failed"),
            ("1", "12", "fallback fsck-failed"),
            ("1", "8", "mount-unchecked"),  # operational error: fsck could not check
            ("1", "32", "mount-unchecked"),
            ("1", "127", "mount-unchecked"),  # e2fsck missing: bit 4 must not misfire
            ("1", "", "mount-unchecked"),
        ]
        for found, rc, want in table:
            with self.subTest(found=found, rc=rc):
                proc = sh(f'mpe_state_decide "{found}" "{rc}"')
                self.assertEqual(proc.stdout.strip(), want, proc.stderr)

    def test_the_sweep_removes_only_stale_temp_files(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            home = Path(d, "home", "someone")
            (home / ".config" / "x").mkdir(parents=True)
            stale = [home / ".patch_browser_favorites.json.ab12cd.tmp",
                     home / ".mpe_clock_3f2a.json",
                     home / ".config" / "x" / "session.json.tmp.4242",
                     home / "midi-clock.json.tmp"]
            keep = [home / ".patch_browser_favorites.json", home / "notes.tmp.txt",
                    home / ".mpe_clock_state.json.bak", home / "tmp", home / "a.tmpl",
                    home / ".config" / "x" / "session.json"]
            for f in stale + keep:
                f.write_text("x")
            proc = sh(f'mpe_sweep_stale "{d}/home"')
            self.assertEqual(proc.returncode, 0, proc.stderr)
            for f in stale:
                self.assertFalse(f.exists(), f)
            for f in keep:
                self.assertTrue(f.exists(), f)
            self.assertEqual(len(proc.stdout.splitlines()), len(stale))

    def test_the_sweep_dry_run_deletes_nothing(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            f = Path(d, "home", "someone", "x.tmp")
            f.parent.mkdir(parents=True)
            f.write_text("x")
            proc = sh(f'mpe_sweep_stale "{d}/home"', env={"MPE_BOOT_DRYRUN": "1"})
            self.assertTrue(f.exists())
            self.assertEqual(proc.stdout.strip(), f"rm -f {f}")

    def test_the_sweep_tolerates_a_missing_home(self) -> None:
        proc = sh('mpe_sweep_stale /nonexistent/home; echo "rc=$?"')
        self.assertEqual(proc.stdout.strip(), "rc=0")


# --- the bind list ------------------------------------------------------------

class FakeRoot:
    """A tree that looks like the merged root after the overlay is mounted."""

    def __init__(self, base: Path, *, with_template: bool = False, user: str | None = "someone") -> None:
        self.root = base / "root"
        r = self.root
        (r / "usr/share/mpe").mkdir(parents=True)
        shutil.copy(BINDS, r / "usr/share/mpe/state-binds.list")
        if user:
            (r / "usr/share/mpe/mpe.env.image").write_text(f"MPE_PI_USER={user}\nMPE_HOME=/home/{user}\n")
        (r / "etc/mpe").mkdir(parents=True)
        (r / "etc/mpe/mpe.env").write_text("from-image\n")
        (r / "etc/NetworkManager/system-connections").mkdir(parents=True)
        (r / "var/lib/systemd/timesync").mkdir(parents=True)
        (r / "etc/hostname").write_text("mpe\n")
        (r / "etc/machine-id").write_text("0123456789abcdef0123456789abcdef\n")  # a bad seal
        (r / "etc/passwd").write_text("root:x:0:0::/root:/bin/sh\nsomeone:x:1000:1000::/home/someone:/bin/bash\n")
        (r / "state").mkdir()
        if with_template:
            t = r / "usr/share/mpe/state-template"
            (t / "home/someone").mkdir(parents=True)
            (t / "home/someone/.patch_browser_ui.json").write_text("{}")
            (t / "etc/mpe").mkdir(parents=True)
            (t / "etc/hostname").parent.mkdir(parents=True, exist_ok=True)
            (t / "etc/hostname").write_text("template\n")


class BindPlanTests(unittest.TestCase):

    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        self.base = Path(self._td.name)

    def tearDown(self) -> None:
        self._td.cleanup()

    def ops(self, fake: FakeRoot, user: str = "someone") -> list[str]:
        r = fake.root
        proc = sh(f'mpe_plan_binds "{r}/usr/share/mpe/state-binds.list" "{user}" "{r}" '
                  f'| mpe_apply_ops', env={"MPE_BOOT_DRYRUN": "1", "MPE_RUN_DIR": str(self.base / "run")})
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return [line.replace(str(r), "R") for line in proc.stdout.splitlines()]

    def test_the_initramfs_reads_the_list_the_same_way_as_phase_1(self) -> None:
        ours = sh(f'mpe_binds_read "{BINDS}" someone')
        theirs = subprocess.run(["bash", "-c", f'source "{PHASE1}"; state_binds_read "{BINDS}" someone'],
                                capture_output=True, text=True)
        self.assertEqual(ours.returncode, 0, ours.stderr)
        self.assertEqual(theirs.returncode, 0, theirs.stderr)
        self.assertEqual(ours.stdout, theirs.stdout)
        self.assertGreaterEqual(len(ours.stdout.splitlines()), 8)

    def test_malformed_lines_are_refused(self) -> None:
        bad = {
            "relative source": "state/x /x dir boot\n",
            "source outside /state": "/data/x /x dir boot\n",
            "relative target": "/state/x x dir boot\n",
            "three fields": "/state/x /x dir\n",
            "five fields": "/state/x /x dir boot extra\n",
            "unknown type": "/state/x /x fifo boot\n",
            "unknown when": "/state/x /x dir late\n",
            "dotdot": "/state/../etc /x dir boot\n",
        }
        for name, text in bad.items():
            with self.subTest(name):
                f = self.base / "bad.list"
                f.write_text("# comment\n\n" + text)
                proc = sh(f'mpe_binds_read "{f}" someone')
                self.assertNotEqual(proc.returncode, 0, proc.stdout)
                self.assertIn("ERROR", proc.stderr)

    def test_a_fresh_state_gives_these_operations_in_this_order(self) -> None:
        got = self.ops(FakeRoot(self.base))
        want = [
            # early: machine-id and hostname, before anything else
            "mkdir -p R/state/etc",
            "touch R/state/etc/machine-id",          # never copied from the image
            "mount -o bind R/state/etc/machine-id R/etc/machine-id",
            "mkdir -p R/state/etc",
            "cp -a R/etc/hostname R/state/etc/hostname",
            "mount -o bind R/state/etc/hostname R/etc/hostname",
            # boot, in list order
            "mkdir -p R/state/home/someone",              # neither template nor image has it
            "chown 1000:1000 R/state/home/someone",
            "mkdir -p R/home/someone",
            "mount -o bind R/state/home/someone R/home/someone",
            "mkdir -p R/state/etc/mpe",
            "cp -a R/etc/mpe/. R/state/etc/mpe/",
            "mount -o bind R/state/etc/mpe R/etc/mpe",
            "mkdir -p R/state/etc/NetworkManager/system-connections",
            "cp -a R/etc/NetworkManager/system-connections/. R/state/etc/NetworkManager/system-connections/",
            "mount -o bind R/state/etc/NetworkManager/system-connections R/etc/NetworkManager/system-connections",
            "mkdir -p R/state/var/lib/tailscale",
            "mkdir -p R/var/lib/tailscale",
            "mount -o bind R/state/var/lib/tailscale R/var/lib/tailscale",
            "mkdir -p R/state/var/lib/systemd/timesync",
            "cp -a R/var/lib/systemd/timesync/. R/state/var/lib/systemd/timesync/",
            "mount -o bind R/state/var/lib/systemd/timesync R/var/lib/systemd/timesync",
            "mkdir -p R/state/var/lib/mpe",
            "mkdir -p R/var/lib/mpe",
            "mount -o bind R/state/var/lib/mpe R/var/lib/mpe",
            # hostkeys: a directory for the keys, no mount
            "mkdir -p R/state/etc/ssh",
        ]
        self.assertEqual(got, want)

    def test_a_populated_state_is_only_bound(self) -> None:
        fake = FakeRoot(self.base)
        s = fake.root / "state"
        for d in ("home/someone", "etc/mpe", "etc/NetworkManager/system-connections", "var/lib/tailscale",
                  "var/lib/systemd/timesync", "var/lib/mpe", "etc/ssh"):
            (s / d).mkdir(parents=True)
        (s / "etc/machine-id").write_text("x\n")
        (s / "etc/hostname").write_text("unit7\n")
        (fake.root / "home/someone").mkdir(parents=True)
        (fake.root / "var/lib/tailscale").mkdir(parents=True)
        (fake.root / "var/lib/mpe").mkdir(parents=True)
        got = self.ops(fake)
        self.assertTrue(all(line.startswith("mount -o bind ") for line in got), got)
        self.assertEqual([line.split()[-1] for line in got], [
            "R/etc/machine-id", "R/etc/hostname", "R/home/someone", "R/etc/mpe",
            "R/etc/NetworkManager/system-connections", "R/var/lib/tailscale",
            "R/var/lib/systemd/timesync", "R/var/lib/mpe"])

    def test_the_template_wins_over_the_image(self) -> None:
        got = self.ops(FakeRoot(self.base, with_template=True))
        tpl = "R/usr/share/mpe/state-template"
        self.assertIn(f"cp -a {tpl}/home/someone/. R/state/home/someone/", got)
        self.assertIn(f"cp -a {tpl}/etc/mpe/. R/state/etc/mpe/", got)
        self.assertIn(f"cp -a {tpl}/etc/hostname R/state/etc/hostname", got)
        self.assertNotIn("chown 1000:1000 R/state/home/someone", got)  # template carries ownership
        self.assertIn("touch R/state/etc/machine-id", got)

    def test_an_unknown_user_skips_only_the_home_bind(self) -> None:
        fake = FakeRoot(self.base, user=None)
        r = fake.root
        proc = sh(f'u="$(mpe_resolve_user "{r}")" || u=""; '
                  f'mpe_plan_binds "{r}/usr/share/mpe/state-binds.list" "$u" "{r}"')
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("skip /home/@MPE_PI_USER@ user-unknown", proc.stdout)
        binds = [x for x in proc.stdout.splitlines() if x.startswith("bind ")]
        self.assertEqual(len(binds), 7)

    def test_the_user_comes_from_the_image_env_then_state(self) -> None:
        fake = FakeRoot(self.base, user=None)
        r = fake.root
        (r / "state/etc/mpe").mkdir(parents=True)
        (r / "state/etc/mpe/mpe.env").write_text('MPE_PI_USER="owner"\n')
        self.assertEqual(sh(f'mpe_resolve_user "{r}"').stdout.strip(), "owner")
        (r / "usr/share/mpe/mpe.env.image").write_text("MPE_PI_USER=someone\n")
        self.assertEqual(sh(f'mpe_resolve_user "{r}"').stdout.strip(), "someone")
        (r / "usr/share/mpe/mpe.env.image").write_text("MPE_PI_USER=bad;name\n")
        self.assertEqual(sh(f'mpe_resolve_user "{r}"').stdout.strip(), "owner")

    def test_wrong_kinds_are_skipped_not_bound(self) -> None:
        fake = FakeRoot(self.base)
        (fake.root / "state/etc").mkdir(parents=True)
        (fake.root / "state/etc/mpe").write_text("a file where a dir belongs")
        (fake.root / "state/etc/hostname").mkdir()
        got = self.ops(fake)
        self.assertFalse([x for x in got if x.endswith(" R/etc/mpe")], got)
        self.assertFalse([x for x in got if x.endswith(" R/etc/hostname")], got)

    def test_apply_really_seeds_and_reports_a_failed_bind(self) -> None:
        fake = FakeRoot(self.base)
        r = fake.root
        fail_mount = write_exec(self.base / "mount", "#!/bin/sh\nexit 1\n")
        run = self.base / "run"
        run.mkdir()
        proc = sh(f'mpe_plan_binds "{r}/usr/share/mpe/state-binds.list" someone "{r}" | mpe_apply_ops; echo "rc=$?"',
                  env={"MPE_MOUNT": str(fail_mount), "MPE_RUN_DIR": str(run)})
        self.assertIn("rc=1", proc.stdout)
        self.assertEqual((r / "state/etc/hostname").read_text(), "mpe\n")
        self.assertEqual((r / "state/etc/machine-id").read_text(), "")
        self.assertEqual((r / "state/etc/mpe/mpe.env").read_text(), "from-image\n")
        self.assertTrue((r / "state/etc/ssh").is_dir())
        self.assertIn("the image's copy stays visible", (run / "boot.log").read_text())


# --- the whole initramfs root setup, dry-run --------------------------------------

class BootMainTests(unittest.TestCase):

    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        self.base = Path(self._td.name)
        self.fake = FakeRoot(self.base, with_template=True)
        self.run_dir = self.base / "run"
        self.dt = self.base / "dt"
        self.dt.mkdir()
        (self.dt / "boot-mode").write_bytes(u32(1))
        self.blkid = write_exec(self.base / "blkid", """#!/bin/sh
case "$2" in
  PARTLABEL=mpe-system-a) echo /dev/sda4; echo /dev/mmcblk0p4 ;;
  PARTLABEL=mpe-boot-a) echo /dev/mmcblk0p2; echo /dev/sda2 ;;
  PARTLABEL=mpe-state) [ -n "$NO_STATE" ] || { echo /dev/sda6; echo /dev/mmcblk0p6; } ;;
esac
""")
        self.fsck = write_exec(self.base / "fsck", '#!/bin/sh\necho "fsck $*"\nexit ${FSCK_RC:-0}\n')

    def tearDown(self) -> None:
        self._td.cleanup()

    def main(self, cmdline: str = GOOD, **env: str) -> tuple[subprocess.CompletedProcess, list[str]]:
        r = self.fake.root
        e = {"MPE_BOOT_DRYRUN": "1", "MPE_RUN_DIR": str(self.run_dir), "MPE_DT_BOOTLOADER": str(self.dt),
             "MPE_BLKID": str(self.blkid), "MPE_FSCK": str(self.fsck), "MPE_ROOTDELAY": "0", **env}
        proc = sh(f'mpe_boot_main "{r}" "{cmdline}"; echo "rc=$?"; echo "fatal=$MPE_FATAL"', env=e)
        return proc, [x.replace(str(r), "R") for x in proc.stdout.splitlines()]

    def status(self, name: str) -> str:
        return (self.run_dir / name).read_text().strip()

    def test_happy_path_order_and_disk_choice(self) -> None:
        proc, out = self.main()
        self.assertIn("rc=0", out, proc.stderr)
        mounts = [x for x in out if x.startswith("mount ")]
        self.assertEqual(mounts[:5], [
            "mount -t squashfs -o ro /dev/mmcblk0p4 /run/mpe-overlay/lower",
            "mount -t tmpfs -o mode=0755,size=256M tmpfs /run/mpe-overlay/rw",
            "mount -t overlay -o lowerdir=/run/mpe-overlay/lower,upperdir=/run/mpe-overlay/rw/upper,"
            "workdir=/run/mpe-overlay/rw/work overlay R",
            "mount -t ext4 -o noatime,errors=remount-ro,commit=5 /dev/mmcblk0p6 R/state",
            "mount -o bind R/state/etc/machine-id R/etc/machine-id",
        ])
        self.assertEqual(mounts[-1], "mount -t vfat -o ro,noatime,fmask=0022,dmask=0022 /dev/mmcblk0p2 R/boot/firmware")
        self.assertEqual(self.status("state-status"), "mounted")
        self.assertFalse((self.run_dir / "state-fallback").exists())
        env = dict(x.split("=", 1) for x in self.status("boot.env").splitlines())
        self.assertEqual(env["MPE_SLOT"], "a")
        self.assertEqual(env["MPE_STATE_DEV"], "/dev/mmcblk0p6")
        self.assertEqual(env["MPE_OVERLAY_UPPER"], "/run/mpe-overlay/rw/upper")

    def test_usb_boot_picks_the_usb_disk_for_everything(self) -> None:
        (self.dt / "boot-mode").write_bytes(u32(4))
        _proc, out = self.main()
        self.assertIn("mount -t squashfs -o ro /dev/sda4 /run/mpe-overlay/lower", out)
        self.assertIn("mount -t ext4 -o noatime,errors=remount-ro,commit=5 /dev/sda6 R/state", out)
        self.assertIn("mount -t vfat -o ro,noatime,fmask=0022,dmask=0022 /dev/sda2 R/boot/firmware", out)

    def _assert_fallback(self, out: list[str], reason: str) -> None:
        self.assertIn("rc=0", out)
        self.assertIn("mount -t tmpfs -o mode=0755,size=25% tmpfs R/state", out)
        self.assertIn("cp -a R/usr/share/mpe/state-template/. R/state/", out)
        self.assertFalse([x for x in out if x.startswith("mount -t ext4")], out)
        self.assertEqual(self.status("state-status"), "fallback")
        self.assertEqual(self.status("state-fallback"), reason)
        # the binds still happen, onto the tmpfs
        self.assertIn("mount -o bind R/state/etc/mpe R/etc/mpe", out)

    def test_no_state_partition_falls_back(self) -> None:
        _proc, out = self.main(NO_STATE="1")
        self._assert_fallback(out, "missing")

    def test_fsck_failure_falls_back_without_mounting(self) -> None:
        _proc, out = self.main(FSCK_RC="4")
        self._assert_fallback(out, "fsck-failed")

    def test_mount_failure_falls_back(self) -> None:
        mnt = write_exec(self.base / "mount", '#!/bin/sh\ncase "$2" in ext4) exit 32;; esac\nexit 0\n')
        self.run_dir.mkdir()
        # not dry-run for mount only: a real stub decides; other commands still print
        proc = subprocess.run(
            [SH, "-c", f'. "{LIB}"; MPE_STATE=PARTLABEL=mpe-state; mpe_mount_state "{self.fake.root}" mmcblk0 1; echo "$MPE_STATE_STATUS"'],
            capture_output=True, text=True,
            env={**os.environ, "MPE_RUN_DIR": str(self.run_dir), "MPE_BLKID": str(self.blkid),
                 "MPE_FSCK": str(self.fsck), "MPE_MOUNT": str(mnt)})
        self.assertEqual(proc.stdout.strip().splitlines()[-1], "fallback", proc.stderr)
        self.assertIn("e2fsck -p /dev/mmcblk0p6: exit 0", (self.run_dir / "boot.log").read_text())
        self.assertEqual(self.status("state-fallback"), "mount-failed")
        # the template was really copied into the (here plain) /state directory
        self.assertTrue((self.fake.root / "state/home/someone/.patch_browser_ui.json").exists())

    def test_fsck_that_cannot_run_still_mounts(self) -> None:
        _proc, out = self.main(FSCK_RC="8")
        self.assertIn("mount -t ext4 -o noatime,errors=remount-ro,commit=5 /dev/mmcblk0p6 R/state", out)
        self.assertEqual(self.status("state-status"), "mounted-unchecked")

    def test_stale_files_are_swept_before_binds(self) -> None:
        home = self.fake.root / "state/home/someone"
        home.mkdir(parents=True)
        (home / ".x.json.ab.tmp").write_text("x")
        _proc, out = self.main()
        log = (self.run_dir / "boot.log").read_text()
        self.assertIn("stale temp files removed from /state/home: 1", log)
        self.assertTrue((home / ".x.json.ab.tmp").exists(), "dry-run must not delete")

    def test_fatal_cases_return_nonzero_with_a_reason(self) -> None:
        cases = {
            "no boot=mpe": ("root=/dev/sda2", {}),
            "bad cmdline": ("boot=mpe mpe.slot=z", {}),
            "no system partition": (GOOD, {"MPE_BLKID": "/bin/true"}),
            "ambiguous": (GOOD, {}),
        }
        for name, (line, env) in cases.items():
            with self.subTest(name):
                if name == "ambiguous":
                    (self.dt / "boot-mode").write_bytes(u32(2))  # network: no class
                proc, out = self.main(line, **env)
                self.assertIn("rc=1", out, proc.stderr)
                fatal = [x for x in out if x.startswith("fatal=")][0]
                self.assertGreater(len(fatal), len("fatal="), out)
                self.assertFalse([x for x in out if x.startswith("mount -t overlay")], out)

    def test_the_boot_script_defines_the_initramfs_entry_points(self) -> None:
        proc = subprocess.run([SH, "-c", f'. "{BOOT_SCRIPT}"; for f in mountroot mount_top mount_premount '
                               'mount_bottom; do type "$f" >/dev/null || echo "missing $f"; done'],
                              capture_output=True, text=True)
        self.assertEqual(proc.stdout, "", proc.stderr)


# --- trial reboot -------------------------------------------------------------

class RebootIfTrialTests(unittest.TestCase):

    def decide(self, tryboot: bytes | None, cmdline: str = GOOD) -> str:
        with tempfile.TemporaryDirectory() as d:
            dt = Path(d, "dt")
            dt.mkdir()
            if tryboot is not None:
                (dt / "tryboot").write_bytes(tryboot)
            cl = Path(d, "cmdline")
            cl.write_text(cmdline + "\n")
            proc = subprocess.run([SH, str(TRIAL), "--decide"], capture_output=True, text=True,
                                  env={**os.environ, "MPE_DT_BOOTLOADER": str(dt), "MPE_CMDLINE": str(cl),
                                       "MPE_BOOT_FUNCTIONS": str(LIB)})
            self.assertEqual(proc.returncode, 0, proc.stderr)
            return proc.stdout.strip()

    def test_decision_table(self) -> None:
        table = [
            (u32(1), GOOD, "reboot trial"),
            (u32(1), GOOD + " mpe.noreboot", "stay trial-noreboot"),
            (u32(0), GOOD, "stay not-trial"),
            (u32(0), GOOD + " mpe.noreboot", "stay not-trial"),
            (None, GOOD, "stay tryboot-unknown"),
            (b"\x01", GOOD, "stay tryboot-unknown"),
            (u32(2), GOOD, "stay not-trial"),
        ]
        for tb, cl, want in table:
            with self.subTest(tryboot=tb, cmdline=cl[-14:]):
                self.assertEqual(self.decide(tb, cl), want)

    def test_it_reboots_only_on_a_trial(self) -> None:
        for tb, want in ((u32(1), True), (u32(0), False), (None, False)):
            with self.subTest(tryboot=tb), tempfile.TemporaryDirectory() as d:
                dt = Path(d, "dt")
                dt.mkdir()
                if tb is not None:
                    (dt / "tryboot").write_bytes(tb)
                cl = Path(d, "cmdline")
                cl.write_text(GOOD)
                marker = Path(d, "rebooted")
                proc = subprocess.run([SH, str(TRIAL)], capture_output=True, text=True,
                                      env={**os.environ, "MPE_DT_BOOTLOADER": str(dt), "MPE_CMDLINE": str(cl),
                                           "MPE_BOOT_FUNCTIONS": str(LIB),
                                           "MPE_REBOOT_CMD": f"touch {marker}"})
                self.assertEqual(proc.returncode, 0, proc.stderr)
                self.assertEqual(marker.exists(), want)


# --- slot generator ---------------------------------------------------------------

class SlotGeneratorTests(unittest.TestCase):

    def run_gen(self, cmdline: str, preexisting: bool = False) -> Path:
        d = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, d)
        cl = d / "cmdline"
        cl.write_text(cmdline + "\n")
        run = d / "run"
        if preexisting:
            run.mkdir()
            (run / "slot").write_text("b\n")
        proc = subprocess.run([SH, str(GENERATOR), str(d / "n"), str(d / "e"), str(d / "l")],
                              capture_output=True, text=True,
                              env={**os.environ, "MPE_CMDLINE": str(cl), "MPE_RUN_DIR": str(run),
                                   "MPE_BOOT_FUNCTIONS": str(LIB)})
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return run / "slot"

    def test_writes_the_slot(self) -> None:
        self.assertEqual(self.run_gen(GOOD).read_text(), "a\n")

    def test_writes_nothing_without_boot_mpe(self) -> None:
        self.assertFalse(self.run_gen("root=/dev/mmcblk0p2 rootwait").exists())

    def test_a_malformed_line_removes_any_slot(self) -> None:
        self.assertFalse(self.run_gen("boot=mpe mpe.slot=c", preexisting=True).exists())


# --- overlay audit ----------------------------------------------------------------

class OverlayAuditTests(unittest.TestCase):

    def test_lists_writes_and_checks(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            upper = Path(d, "upper")
            (upper / "etc/sub").mkdir(parents=True)
            (upper / "etc/sub/x.conf").write_text("12345")
            (upper / "var").mkdir()
            os.symlink("/nowhere", upper / "var/link")
            proc = subprocess.run(["bash", str(AUDIT), "--upper", str(upper)], capture_output=True, text=True)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(proc.stdout.splitlines(), ["file\t5\t/etc/sub/x.conf", "symlink\t8\t/var/link"])
            chk = subprocess.run(["bash", str(AUDIT), "--upper", str(upper), "--check", "--count"],
                                 capture_output=True, text=True)
            self.assertEqual((chk.returncode, chk.stdout.strip()), (1, "2"))
            alld = subprocess.run(["bash", str(AUDIT), "--upper", str(upper), "--all"],
                                  capture_output=True, text=True)
            self.assertIn("dir\t0\t/etc/sub", alld.stdout)

    def test_an_empty_upper_passes_and_a_missing_one_is_exit_2(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            ok = subprocess.run(["bash", str(AUDIT), "--upper", d, "--check"], capture_output=True, text=True)
            self.assertEqual((ok.returncode, ok.stdout), (0, ""))
            gone = subprocess.run(["bash", str(AUDIT), "--upper", d + "/nope"], capture_output=True, text=True)
            self.assertEqual(gone.returncode, 2)


# --- mpe-state-grow -----------------------------------------------------------------

class StateGrowTests(unittest.TestCase):

    def setUp(self) -> None:
        self.grow = load_grow()
        self.table = json.loads((FIXTURES / "sfdisk-flashed.json").read_text())

    def with_lastlba(self, lastlba: int) -> dict:
        t = json.loads(json.dumps(self.table))
        t["partitiontable"]["lastlba"] = lastlba
        return t

    def test_the_fixture_matches_the_contract_layout(self) -> None:
        names = [p["name"] for p in self.table["partitiontable"]["partitions"]]
        self.assertEqual(names, ["mpe-autoboot", "mpe-boot-a", "mpe-boot-b",
                                 "mpe-system-a", "mpe-system-b", "mpe-state"])
        dump = (FIXTURES / "sfdisk-flashed.dump").read_text()
        for p in self.table["partitiontable"]["partitions"]:
            self.assertIn(f"start={p['start']:>12}, size={p['size']:>12}", dump)

    def test_as_flashed_there_is_nothing_to_grow(self) -> None:
        plan = self.grow.plan_grow(self.table)
        self.assertFalse(plan.changes)

    def test_on_a_32gb_card_only_partition_6_grows_aligned(self) -> None:
        total = 62_333_952  # sectors of a typical "32 GB" card
        t = self.with_lastlba(total - 34)
        plan = self.grow.plan_grow(t)
        self.assertTrue(plan.changes)
        new = self.grow.apply_table_change(t, plan)
        old_parts = t["partitiontable"]["partitions"]
        new_parts = new["partitiontable"]["partitions"]
        self.assertEqual(old_parts[:5], new_parts[:5])
        self.assertEqual(new_parts[5]["start"], old_parts[5]["start"])
        for k in ("type", "uuid", "name"):
            self.assertEqual(new_parts[5][k], old_parts[5][k])
        end = new_parts[5]["start"] + new_parts[5]["size"] - 1
        self.assertLessEqual(end, total - 34)
        self.assertEqual(new_parts[5]["size"] % 8192, 0)  # 4 MiB multiples
        self.assertLess(total - 34 - end, 8192)           # within 4 MiB of the end
        self.assertEqual(plan.sfdisk_line(), f"{old_parts[5]['start']},{plan.new_size}\n")

    def test_it_never_shrinks(self) -> None:
        t = self.with_lastlba(self.table["partitiontable"]["partitions"][5]["start"] + 1000)
        plan = self.grow.plan_grow(t)
        self.assertFalse(plan.changes)
        self.assertEqual(plan.new_size, plan.old_size)

    def test_it_refuses_layouts_it_must_not_touch(self) -> None:
        cases = {}
        t = json.loads(json.dumps(self.table)); t["partitiontable"]["label"] = "dos"
        cases["mbr"] = t
        t = json.loads(json.dumps(self.table)); t["partitiontable"]["partitions"][5]["name"] = "data"
        cases["p6 not mpe-state"] = t
        t = json.loads(json.dumps(self.table)); t["partitiontable"]["partitions"].pop()
        cases["no p6"] = t
        t = json.loads(json.dumps(self.table))
        t["partitiontable"]["partitions"][4]["start"] = 30_000_000
        cases["p6 not last"] = t
        for name, tab in cases.items():
            with self.subTest(name):
                with self.assertRaises(self.grow.GrowError):
                    self.grow.plan_grow(tab)

    @unittest.skipUnless(shutil.which("sfdisk"), "sfdisk not installed")
    def test_end_to_end_on_an_image_file(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            img = Path(d, "disk.img")
            layout = "label: gpt\n" + "".join(
                f"start={p['start']}, size={p['size']}, type={p['type']}, name=\"{p['name']}\"\n"
                for p in self.table["partitiontable"]["partitions"])
            pt = self.table["partitiontable"]
            with open(img, "wb") as f:
                f.truncate((pt["lastlba"] + 34) * 512)
            subprocess.run(["sfdisk", "-q", str(img)], input=layout, text=True, check=True,
                           capture_output=True)
            before = json.loads(subprocess.run(["sfdisk", "--json", str(img)], capture_output=True,
                                               text=True, check=True).stdout)
            os.truncate(img, 16 * 1024 ** 3)  # written to a bigger card
            args = ["--disk", str(img), "--partition", f"{img}6", "--no-kernel", "--no-resize", "--no-stamp"]
            dry = subprocess.run(["python3", str(GROW), *args, "--dry-run"], capture_output=True, text=True)
            self.assertEqual(dry.returncode, 0, dry.stderr)
            self.assertIn("would run: sfdisk --relocate gpt-bak-std", dry.stdout)
            first = subprocess.run(["python3", str(GROW), *args], capture_output=True, text=True)
            self.assertEqual(first.returncode, 0, first.stderr)
            self.assertIn("growing partition 6", first.stdout)
            after = json.loads(subprocess.run(["sfdisk", "--json", str(img)], capture_output=True,
                                              text=True, check=True).stdout)
            bp, ap = before["partitiontable"]["partitions"], after["partitiontable"]["partitions"]
            self.assertEqual(bp[:5], ap[:5])
            self.assertEqual({k: v for k, v in bp[5].items() if k != "size"},
                             {k: v for k, v in ap[5].items() if k != "size"})
            self.assertGreater(ap[5]["size"], bp[5]["size"])
            self.assertEqual(after["partitiontable"]["lastlba"], 16 * 1024 ** 3 // 512 - 34)
            second = subprocess.run(["python3", str(GROW), *args], capture_output=True, text=True)
            self.assertEqual(second.returncode, 0, second.stderr)
            self.assertIn("already fills the disk", second.stdout)

    def test_it_refuses_a_partition_that_is_not_6(self) -> None:
        proc = subprocess.run(["python3", str(GROW), "--disk", "/dev/null", "--partition", "/dev/sda5",
                               "--dry-run", "--no-stamp"], capture_output=True, text=True)
        self.assertNotEqual(proc.returncode, 0)


# --- installer --------------------------------------------------------------------

class InstallerTests(unittest.TestCase):

    def test_installs_everything_cleans_fstab_and_is_idempotent(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "etc").mkdir()
            (root / "etc/fstab").write_text(
                "proc /proc proc defaults 0 0\n"
                "PARTUUID=1234-01 /boot/firmware vfat defaults 0 2\n"
                "PARTUUID=1234-02 / ext4 defaults,noatime 0 1\n"
                "# a comment about /\n"
                "tmpfs /tmp tmpfs defaults 0 0\n")
            dry = subprocess.run(["bash", str(INSTALLER), "--root", d, "--dry-run"], capture_output=True, text=True)
            self.assertEqual(dry.returncode, 0, dry.stderr)
            self.assertFalse((root / "usr").exists())
            self.assertIn("/boot/firmware", (root / "etc/fstab").read_text())
            first = subprocess.run(["bash", str(INSTALLER), "--root", d], capture_output=True, text=True)
            self.assertEqual(first.returncode, 0, first.stderr)
            expect = {
                "etc/initramfs-tools/hooks/mpe": 0o755,
                "etc/initramfs-tools/scripts/mpe": 0o644,
                "etc/initramfs-tools/scripts/mpe-functions": 0o644,
                "usr/lib/mpe/boot-functions.sh": 0o644,
                "usr/share/mpe/initramfs/e2fsck.conf": 0o644,
                "usr/share/mpe/state-binds.list": 0o644,
                "usr/lib/systemd/system-generators/mpe-slot": 0o755,
                "usr/lib/mpe/reboot-if-trial": 0o755,
                "usr/lib/mpe/overlay-audit": 0o755,
                "usr/lib/mpe/mpe-state-grow": 0o755,
                "usr/lib/systemd/system/mpe-state-grow.service": 0o644,
                "usr/lib/systemd/system/mpe-state-hostkeys.service": 0o644,
                "etc/systemd/system/emergency.service.d/mpe-reboot-if-trial.conf": 0o644,
                "etc/systemd/system/rescue.service.d/mpe-reboot-if-trial.conf": 0o644,
                "etc/systemd/journald.conf.d/mpe-volatile.conf": 0o644,
                "etc/systemd/system.conf.d/mpe-watchdog.conf": 0o644,
                "etc/ssh/sshd_config.d/mpe-state.conf": 0o644,
                "usr/share/mpe/boot/config.txt.mpe": 0o644,
                "usr/share/mpe/boot/cmdline.mpe": 0o644,
            }
            for rel, mode in expect.items():
                with self.subTest(rel):
                    p = root / rel
                    self.assertTrue(p.is_file(), rel)
                    self.assertEqual(stat.S_IMODE(p.stat().st_mode), mode)
            self.assertEqual((root / "usr/share/mpe/state-binds.list").read_bytes(), BINDS.read_bytes())
            for unit in ("mpe-state-grow.service", "mpe-state-hostkeys.service"):
                link = root / "etc/systemd/system/multi-user.target.wants" / unit
                self.assertEqual(os.readlink(link), f"/usr/lib/systemd/system/{unit}")
            fstab = (root / "etc/fstab").read_text()
            self.assertEqual(fstab, "proc /proc proc defaults 0 0\n# a comment about /\n"
                                    "tmpfs /tmp tmpfs defaults 0 0\n")
            sshd = (root / "etc/ssh/sshd_config.d/mpe-state.conf").read_text().splitlines()
            keys = [x for x in sshd if x.startswith("HostKey")]
            self.assertEqual(keys[0], "HostKey /state/etc/ssh/ssh_host_ed25519_key")
            self.assertEqual(keys[1], "HostKey /etc/ssh/ssh_host_ed25519_key")
            self.assertEqual(len(keys), 6)
            journald = (root / "etc/systemd/journald.conf.d/mpe-volatile.conf").read_text()
            self.assertIn("Storage=volatile", journald)
            self.assertIn("RuntimeMaxUse=64M", journald)
            self.assertIn("RuntimeWatchdogSec=15",
                          (root / "etc/systemd/system.conf.d/mpe-watchdog.conf").read_text())
            self.assertIn("ExecStartPre=-/usr/lib/mpe/reboot-if-trial",
                          (root / "etc/systemd/system/emergency.service.d/mpe-reboot-if-trial.conf").read_text())
            self.assertIn("dtparam=watchdog=on", (root / "usr/share/mpe/boot/config.txt.mpe").read_text())
            self.assertIn("panic=10", (root / "usr/share/mpe/boot/cmdline.mpe").read_text().split())
            second = subprocess.run(["bash", str(INSTALLER), "--root", d], capture_output=True, text=True)
            self.assertEqual(second.returncode, 0, second.stderr)
            changed = [x for x in second.stdout.splitlines() if not x.startswith("unchanged")]
            self.assertEqual(changed, [])


# --- shell hygiene ------------------------------------------------------------------

POSIX_SCRIPTS = [LIB, BOOT_SCRIPT, HOOK, GENERATOR, TRIAL]
BASH_SCRIPTS = [AUDIT, INSTALLER]


class ShellHygieneTests(unittest.TestCase):

    @unittest.skipUnless(shutil.which("shellcheck"), "shellcheck not installed")
    def test_shellcheck_warning_clean(self) -> None:
        for f in POSIX_SCRIPTS:
            with self.subTest(f.name):
                proc = subprocess.run(["shellcheck", "-x", "-s", "sh", "-S", "warning", str(f)],
                                      capture_output=True, text=True, cwd=REPO)
                self.assertEqual(proc.returncode, 0, proc.stdout)
        for f in BASH_SCRIPTS:
            with self.subTest(f.name):
                proc = subprocess.run(["shellcheck", "-x", "-S", "warning", str(f)],
                                      capture_output=True, text=True, cwd=REPO)
                self.assertEqual(proc.returncode, 0, proc.stdout)

    def test_the_initramfs_scripts_parse_in_every_available_posix_shell(self) -> None:
        shells = [s for s in ("dash", "sh") if shutil.which(s)]
        if shutil.which("busybox"):
            shells.append("busybox sh")
        for shell in shells:
            for f in POSIX_SCRIPTS:
                with self.subTest(shell=shell, script=f.name):
                    proc = subprocess.run([*shell.split(), "-n", str(f)], capture_output=True, text=True)
                    self.assertEqual(proc.returncode, 0, proc.stderr)

    @unittest.skipUnless(shutil.which("busybox"), "busybox not installed")
    def test_cmdline_parsing_under_busybox_ash(self) -> None:
        proc = subprocess.run(["busybox", "sh", "-c", f'. "{LIB}"; mpe_parse_cmdline \'{GOOD}\'; '
                               'echo "$?:$MPE_SLOT:$MPE_SYSTEM"'], capture_output=True, text=True)
        self.assertEqual(proc.stdout.strip(), "0:a:PARTLABEL=mpe-system-a", proc.stderr)

    def test_the_hook_names_every_tool_the_functions_call(self) -> None:
        hook = HOOK.read_text()
        tools_line = [x for x in hook.splitlines() if x.startswith("for tool in")][0]
        for tool in ("mount", "e2fsck", "find", "cp", "mkdir", "chown", "sed", "head", "tail", "tr", "wc", "od"):
            self.assertIn(f" {tool} ", tools_line.replace(";", " "))


if __name__ == "__main__":
    unittest.main()
