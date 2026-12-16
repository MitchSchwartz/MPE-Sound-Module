"""scripts/image/build-image.sh: the offline image build (spec: offline-image-build, task 2).

The build itself needs root, loop devices and an arm64 chroot, so it runs only in
CI (.github/workflows/image-build.yml). These tests run without root: the
script is sourced (it defines its functions without running) and each piece is
checked with fakes for mount, umount, losetup and chroot on PATH.

Covered: argument handling, the root check, the disk check, the base image's
sha256 check, the cleanup trap, the step order, the step-8 install order and
the environment each command gets in the chroot, resolv.conf save and restore,
policy-rc.d, the trace check, the runtime-state filter, the Surge sidecar
check, the patch sets and the sudoers rule.
"""

from __future__ import annotations

import hashlib
import lzma
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
SCRIPT = REPO / "scripts" / "image" / "build-image.sh"
SURGE_PIN = (REPO / "config" / "platform" / "surge-commit").read_text().strip()

#: A fake command: logs "NAME ARGS" and succeeds. umount fails unless lazy (-l)
#: when FAIL_UMOUNT is set, to exercise the fallback.
FAKE = r"""#!/bin/bash
n="$(basename "$0")"
printf '%s\n' "$n $*" >>"@LOG@"
if [ "$n" = umount ] && [ -n "${FAIL_UMOUNT:-}" ] && [ "$1" != -l ]; then exit 32; fi
if [ "$n" = losetup ] && [ "$1" = --find ]; then echo /dev/loop9; fi
exit 0
"""


class BuildImageCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.log = self.tmp / "calls.log"
        self.log.write_text("")
        self.bin = self.tmp / "bin"
        self.bin.mkdir()

    def fake(self, *names: str) -> None:
        for name in names:
            p = self.bin / name
            p.write_text(FAKE.replace("@LOG@", str(self.log)))
            p.chmod(0o755)

    def calls(self) -> list[str]:
        return self.log.read_text().splitlines()

    def bash(self, body: str, **env: str) -> subprocess.CompletedProcess:
        """BODY after sourcing the script, with the fakes first on PATH."""
        e = {**os.environ, "PATH": f"{self.bin}:{os.environ['PATH']}", **env}
        return subprocess.run(["bash", "-c", f'source "{SCRIPT}"\n{body}'], capture_output=True,
                              text=True, env=e, timeout=120)

    def run_script(self, *args: str, **env: str) -> subprocess.CompletedProcess:
        e = {**os.environ, **env}
        return subprocess.run(["bash", str(SCRIPT), *args], capture_output=True, text=True,
                              env=e, timeout=60)

    def surge_bin(self, commit: str = SURGE_PIN, mcpu: str = "cortex-a76", sha: str | None = None) -> Path:
        d = self.tmp / "surge"
        d.mkdir(exist_ok=True)
        b = d / "surge-xt-cli"
        b.write_bytes(b"\x7fELF fake surge")
        b.chmod(0o755)
        digest = sha or hashlib.sha256(b.read_bytes()).hexdigest()
        (d / "surge-xt-cli.provenance").write_text(
            f"arch=a76\nmcpu={mcpu}\ncommit={commit[:8]}\nversion=Surge XT CLI 1.3.4.{commit[:8]}\n"
            f"sha256={digest}\nartifact=/surge-src/build-a76/x\ninstalled=2026-12-15T00:00:00+00:00\n")
        return b


class ArgsTests(BuildImageCase):
    def valid(self) -> list[str]:
        return ["--version", "2026.12.16", "--platform", "pi5", "--surge-bin", str(self.surge_bin()),
                "--work", str(self.tmp / "work")]

    def test_version_must_be_calver(self) -> None:
        p = self.run_script("--version")
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("--version needs a value", p.stderr)
        for bad in ("2026-12-16", "26.12.16", "2026.12.16.x", "2026.12.16.1.2"):
            args = self.valid()
            args[1] = bad
            p = self.run_script(*args)
            self.assertNotEqual(p.returncode, 0, bad)
            self.assertIn("--version must be CalVer", p.stderr, bad)

    def test_platform_must_be_pi5(self) -> None:
        args = self.valid()
        args[3] = "pi4"
        p = self.run_script(*args)
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("--platform must be pi5", p.stderr)

    def test_surge_bin_is_required(self) -> None:
        p = self.run_script("--version", "2026.12.16", "--platform", "pi5")
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("--surge-bin is required", p.stderr)

    def test_unknown_option(self) -> None:
        p = self.run_script(*self.valid(), "--bogus")
        self.assertEqual(p.returncode, 2)
        self.assertIn("unknown option: --bogus", p.stderr)

    def test_work_and_out_must_be_outside_the_repo(self) -> None:
        for flag in ("--work", "--out"):
            p = self.run_script(*self.valid(), flag, str(REPO / "build-here"))
            self.assertNotEqual(p.returncode, 0, flag)
            self.assertIn("is inside the repo", p.stderr, flag)
        self.assertFalse((REPO / "build-here").exists())

    @unittest.skipIf(os.geteuid() == 0, "the root check is only seen as a user")
    def test_refuses_without_root(self) -> None:
        p = self.run_script(*self.valid())
        self.assertEqual(p.returncode, 1)
        self.assertIn("run as root", p.stderr)
        self.assertFalse((self.tmp / "work").exists(), "nothing is created before the root check")


class DiskCheckTests(BuildImageCase):
    def test_refuses_when_free_space_is_too_small(self) -> None:
        p = self.bash(f'bi_disk_check "{self.tmp}"', MPE_BUILD_MIN_FREE_GB="100000000")
        self.assertEqual(p.returncode, 1, p.stdout)
        self.assertIn("REFUSED", p.stderr)
        self.assertIn("the build needs 100000000 GiB", p.stderr)

    def test_passes_with_enough_space(self) -> None:
        p = self.bash(f'bi_disk_check "{self.tmp}"', MPE_BUILD_MIN_FREE_GB="0")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("MiB free on", p.stdout)

    def test_the_disk_check_is_the_first_step(self) -> None:
        p = self.bash('echo "${BI_STEPS[0]}"')
        self.assertEqual(p.stdout.strip(), "bi_step_disk")


class BaseImageTests(BuildImageCase):
    """bi_fetch_base with --base-xz (a local copy): the sha256 against the pin."""

    def setUp(self) -> None:
        super().setUp()
        self.content = b"not really a disk image\n" * 100
        self.xz = self.tmp / "base.img.xz"
        self.xz.write_bytes(lzma.compress(self.content, format=lzma.FORMAT_XZ))
        self.work = self.tmp / "work"
        self.work.mkdir()

    def fetch(self, sha: str) -> subprocess.CompletedProcess:
        pin = self.tmp / "base-image.pi5"
        pin.write_text(f"url=https://example.invalid/base.img.xz\nsha256={sha}\n")
        return self.bash(f'WORK="{self.work}"; PLATFORM=pi5; BASE_XZ="{self.xz}"; bi_fetch_base',
                         MPE_BASE_PIN=str(pin))

    def test_sha_mismatch_refuses_and_decompresses_nothing(self) -> None:
        p = self.fetch("0" * 64)
        self.assertEqual(p.returncode, 1, p.stdout)
        self.assertIn("base image sha256 mismatch", p.stderr)
        self.assertFalse((self.work / "base.img").exists())
        self.assertTrue(self.xz.exists(), "a --base-xz copy is the caller's: never deleted")

    def test_matching_sha_decompresses(self) -> None:
        p = self.fetch(hashlib.sha256(self.xz.read_bytes()).hexdigest())
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("matches the pin", p.stdout)
        self.assertEqual((self.work / "base.img").read_bytes(), self.content)

    def test_the_real_pin_is_read(self) -> None:
        p = self.bash('PLATFORM=pi5; python3 -I "$BI_PY" base-pin --field url "$(bi_pin_file)"')
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertTrue(p.stdout.startswith("https://downloads.raspberrypi.com/"), p.stdout)


class CleanupTests(BuildImageCase):
    def setUp(self) -> None:
        super().setUp()
        self.fake("mount", "umount", "losetup")

    def test_unmounts_in_reverse_then_detaches(self) -> None:
        p = self.bash("BI_MOUNTS=(/w/root /w/root/boot/firmware /w/root/dev /w/root/dev/pts)\n"
                      "BI_LOOPS=(/dev/loop3 /dev/loop4)\nbi_cleanup\nbi_cleanup\necho rc=$?")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(self.calls(), ["umount /w/root/dev/pts", "umount /w/root/dev",
                                        "umount /w/root/boot/firmware", "umount /w/root",
                                        "losetup -d /dev/loop4", "losetup -d /dev/loop3"],
                         "a second cleanup finds nothing left to do")
        self.assertIn("rc=0", p.stdout)

    def test_a_busy_mount_is_detached_lazily(self) -> None:
        p = self.bash("BI_MOUNTS=(/w/root)\nbi_cleanup", FAIL_UMOUNT="1")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(self.calls(), ["umount /w/root", "umount -l /w/root"])

    def test_the_trap_cleans_up_when_a_step_fails(self) -> None:
        p = self.bash("bi_install_trap\nBI_LOOPS+=(/dev/loop5)\n"
                      "bi_mount /dev/loop5 /w/root\nbi_mount -t proc proc /w/root/proc\n"
                      "false\necho not-reached")
        self.assertNotEqual(p.returncode, 0)
        self.assertNotIn("not-reached", p.stdout)
        self.assertEqual(self.calls(), ["mount /dev/loop5 /w/root", "mount -t proc proc /w/root/proc",
                                        "umount /w/root/proc", "umount /w/root",
                                        "losetup -d /dev/loop5"])

    def test_the_trap_cleans_up_after_a_refusal(self) -> None:
        p = self.bash("bi_install_trap\nBI_MOUNTS=(/w/root)\nbi_die 'something'")
        self.assertEqual(p.returncode, 1)
        self.assertEqual(self.calls(), ["umount /w/root"])

    def test_attach_records_the_loop_for_the_trap(self) -> None:
        img = self.tmp / "disk.img"
        img.write_bytes(b"")
        p = self.bash('bi_part_offsets() { echo "8388608 536870912"; }\n'
                      f'bi_attach ROOT_LOOP "{img}" 2\necho "loop=$ROOT_LOOP n=${{#BI_LOOPS[@]}}"')
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("loop=/dev/loop9 n=1", p.stdout)
        self.assertEqual(self.calls(), [f"losetup --find --show --offset 8388608 --sizelimit 536870912 {img}"])


#: The spec's order (steps 1-11); the trace cleanup (9b) follows the seal
#: because the seal's pip needs the build's resolv.conf.
SPEC_STEPS = ["bi_step_disk", "bi_step_base", "bi_step_mounts", "bi_step_user", "bi_step_imager",
              "bi_step_code", "bi_step_surge", "bi_step_install", "bi_step_check_runtime",
              "bi_step_seal", "bi_step_traces", "bi_step_release"]


class OrderTests(BuildImageCase):
    def test_main_runs_the_steps_in_the_spec_order(self) -> None:
        stubs = "\n".join(f'{s}() {{ echo "{s}"; }}' for s in SPEC_STEPS)
        p = self.bash(f"{stubs}\nbi_preflight() {{ :; }}\nbi_cleanup() {{ echo cleanup; }}\n"
                      f"bi_main --version 2026.12.16 --platform pi5 --surge-bin /x --work {self.tmp}/w")
        self.assertEqual(p.returncode, 0, p.stderr)
        ran = [ln for ln in p.stdout.splitlines() if ln.startswith("bi_step_") or ln == "cleanup"]
        # The last step is followed by the cleanup (and the EXIT trap's, a no-op by then).
        self.assertEqual(ran[:len(SPEC_STEPS) + 1], SPEC_STEPS + ["cleanup"])

    def test_install_order_and_who_runs_each(self) -> None:
        root = self.tmp / "root"
        (root / "home/pi/surge").mkdir(parents=True)
        p = self.bash(f'ROOT_MNT="{root}"; WORK="{self.tmp}"; PLATFORM=pi5\n'
                      'bi_install_pi() { echo "pi: $1"; }\n'
                      'bi_install_root() { echo "root: $1"; }\n'
                      'bi_patch_sets() { echo "host: patch sets $1 -> ${2#"$ROOT_MNT"}"; }\n'
                      'bi_touch_mode() { echo "host: MPE_UI_MODE=touch"; }\n'
                      'chown() { :; }\n'
                      'bi_step_install')
        self.assertEqual(p.returncode, 0, p.stderr)
        got = [ln for ln in p.stdout.splitlines() if ln.split(":")[0] in ("pi", "root", "host")]
        self.assertEqual(got, [
            "pi: ./scripts/install-pi5-day0-tier1.sh",
            "pi: ./scripts/install-pi5-player-tier3.sh",
            f"host: patch sets {self.tmp}/surge-src -> /home/pi/surge/resources/data",
            "host: MPE_UI_MODE=touch",
            "pi: MPE_UI_MODE=touch ./scripts/setup-touch-pi.sh --platform pi5",
            "pi: ./scripts/build-mpe-peak-meter.sh --required && ./scripts/build-mpe-xrun-probe.sh",
            "root: ./scripts/provision/first-boot.sh --platform pi5",
        ])


class ChrootEnvTests(BuildImageCase):
    """Every step-8 command and the seal get a clean environment with the offline switch."""

    def setUp(self) -> None:
        super().setUp()
        self.fake("chroot")

    def chroot_args(self) -> list[str]:
        lines = [ln for ln in self.calls() if ln.startswith("chroot ")]
        self.assertEqual(len(lines), 1, self.calls())
        return lines[0].split()

    def assertOffline(self, args: list[str], home: str = "HOME=/home/pi") -> None:
        for want in ("MPE_OFFLINE_BUILD=1", "MPE_PI_USER=pi", "MPE_PLATFORM=pi5", home):
            self.assertIn(want, args)
        i = args.index("/usr/bin/env")
        self.assertEqual(args[i + 1], "-i", "env -i: nothing from the build host reaches the image")
        self.assertFalse(any(a.startswith("HOST_ONLY_SECRET") for a in args))

    def test_pi_commands(self) -> None:
        p = self.bash('ROOT_MNT=/w/root; PLATFORM=pi5; bi_install_pi "./scripts/x.sh"',
                      HOST_ONLY_SECRET="leak")
        self.assertEqual(p.returncode, 0, p.stderr)
        args = self.chroot_args()
        self.assertEqual(args[1], "/w/root")
        self.assertEqual(args[2:6], ["/usr/bin/setpriv", "--reuid=1000", "--regid=1000", "--init-groups"])
        self.assertOffline(args)
        self.assertIn("cd /home/pi/MPE-Module && ./scripts/x.sh", " ".join(args))

    def test_root_commands(self) -> None:
        p = self.bash('ROOT_MNT=/w/root; PLATFORM=pi5; bi_install_root "./scripts/provision/first-boot.sh"',
                      HOST_ONLY_SECRET="leak")
        self.assertEqual(p.returncode, 0, p.stderr)
        args = self.chroot_args()
        self.assertNotIn("/usr/bin/setpriv", args)
        self.assertOffline(args)

    def test_seal_arguments(self) -> None:
        sha = "a" * 64
        p = self.bash(f'ROOT_MNT=/w/root; PLATFORM=pi5; VERSION=2026.12.16; SURGE_COMMIT={SURGE_PIN}\n'
                      f'BASE_SHA={sha}; bi_step_seal', HOST_ONLY_SECRET="leak")
        self.assertEqual(p.returncode, 0, p.stderr)
        args = self.chroot_args()
        self.assertOffline(args, home="HOME=/root")
        joined = " ".join(args)
        self.assertIn("./scripts/image/seal-appliance.sh --yes --no-poweroff", joined)
        self.assertEqual(args[-5:], ["/home/pi/MPE-Module", "2026.12.16", SURGE_PIN, "pi5", sha])
        for flag in ("--version", "--surge-commit", "--platform", "--base-image-sha256"):
            self.assertIn(flag, joined)


class ResolvAndPolicyTests(BuildImageCase):
    def setUp(self) -> None:
        super().setUp()
        self.root = self.tmp / "root"
        (self.root / "etc").mkdir(parents=True)
        (self.root / "usr/sbin").mkdir(parents=True)
        (self.root / "usr/bin").mkdir(parents=True)
        self.work = self.tmp / "work"
        self.work.mkdir()

    def cycle(self) -> subprocess.CompletedProcess:
        r, w = self.root, self.work
        return self.bash(f'WORK="{w}"\n'
                         f'bi_resolv_install "{r}" "{w}/resolv.conf.base"\n'
                         f'[ -f "{r}/etc/resolv.conf" ] && [ ! -L "{r}/etc/resolv.conf" ] && echo plain\n'
                         f'cmp -s /etc/resolv.conf "{r}/etc/resolv.conf" && echo host-copy\n'
                         f'bi_resolv_restore "{r}" "{w}/resolv.conf.base"\n'
                         f'bi_resolv_same "{r}" "{w}/resolv.conf.base" && echo same')

    @unittest.skipUnless(Path("/etc/resolv.conf").exists(), "the host has no /etc/resolv.conf")
    def test_regular_file_restored_byte_identical(self) -> None:
        base = b"nameserver 192.0.2.53\n"
        (self.root / "etc/resolv.conf").write_bytes(base)
        p = self.cycle()
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(p.stdout.split(), ["plain", "host-copy", "same"])
        self.assertEqual((self.root / "etc/resolv.conf").read_bytes(), base)

    @unittest.skipUnless(Path("/etc/resolv.conf").exists(), "the host has no /etc/resolv.conf")
    def test_symlink_restored(self) -> None:
        (self.root / "etc/resolv.conf").symlink_to("../run/NetworkManager/resolv.conf")
        p = self.cycle()
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(p.stdout.split(), ["plain", "host-copy", "same"])
        self.assertEqual(os.readlink(self.root / "etc/resolv.conf"), "../run/NetworkManager/resolv.conf")

    @unittest.skipUnless(Path("/etc/resolv.conf").exists(), "the host has no /etc/resolv.conf")
    def test_absent_stays_absent(self) -> None:
        p = self.cycle()
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("same", p.stdout)
        self.assertFalse((self.root / "etc/resolv.conf").exists())

    def test_changed_resolv_conf_is_a_trace(self) -> None:
        (self.root / "etc/resolv.conf").write_text("nameserver 192.0.2.53\n")
        shutil.copy(self.root / "etc/resolv.conf", self.work / "resolv.conf.base")
        (self.root / "etc/resolv.conf").write_text("nameserver 192.0.2.54\n")
        p = self.bash(f'WORK="{self.work}"; bi_trace_problems "{self.root}"')
        self.assertIn("/etc/resolv.conf is not the base image's", p.stdout)

    def test_policy_rc_refuses_starts_and_is_removed(self) -> None:
        (self.root / "etc/resolv.conf").write_text("nameserver 192.0.2.53\n")
        shutil.copy(self.root / "etc/resolv.conf", self.work / "resolv.conf.base")
        f = self.root / "usr/sbin/policy-rc.d"
        p = self.bash(f'bi_policy_rc_install "{self.root}"')
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(subprocess.run([str(f), "ssh", "start"]).returncode, 101)
        p = self.bash(f'bi_policy_rc_install "{self.root}"')
        self.assertNotEqual(p.returncode, 0, "a second policy-rc.d (or the base image's) is refused")
        p = self.bash(f'WORK="{self.work}"; bi_trace_problems "{self.root}"')
        self.assertIn("/usr/sbin/policy-rc.d is still there", p.stdout)
        p = self.bash(f'WORK="{self.work}"; bi_remove_traces "{self.root}"; bi_trace_problems "{self.root}"')
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(p.stdout.strip(), "")
        self.assertFalse(f.exists())

    def test_qemu_helper_and_installer_temp_files_are_traces(self) -> None:
        (self.root / "etc/resolv.conf").write_text("x\n")
        shutil.copy(self.root / "etc/resolv.conf", self.work / "resolv.conf.base")
        (self.root / "usr/bin/qemu-aarch64-static").write_text("")
        (self.root / "tmp").mkdir()
        (self.root / "tmp/mpe-requirements-no-rtmidi.txt").write_text("python-osc\n")
        p = self.bash(f'WORK="{self.work}"; bi_trace_problems "{self.root}"')
        self.assertIn("qemu helper left: /usr/bin/qemu-aarch64-static", p.stdout)
        self.assertIn("/tmp/mpe-requirements-no-rtmidi.txt is still there", p.stdout)
        p = self.bash(f'WORK="{self.work}"; BI_QEMU_HELPER=/usr/bin/qemu-aarch64-static\n'
                      f'bi_remove_traces "{self.root}"; bi_trace_problems "{self.root}"')
        self.assertEqual(p.stdout.strip(), "")


class RuntimeStateTests(BuildImageCase):
    def test_only_runtime_state_counts(self) -> None:
        root = self.tmp / "root"
        (root / "var/lib/NetworkManager").mkdir(parents=True)
        (root / "var/lib/NetworkManager/NetworkManager.state").write_text("[main]\n")
        (root / "var/lib/systemd/rfkill").mkdir(parents=True)
        (root / "var/lib/systemd/rfkill/platform-soc:bluetooth").write_text("0\n")
        (root / "etc").mkdir()
        # The seal's to fix, not runtime state: an unlocked hash.
        (root / "etc/shadow").write_text("pi:$6$salt$hash:20000:0:99999:7:::\n")
        p = self.bash(f'bi_runtime_state "{root}"')
        self.assertEqual(p.returncode, 0, p.stderr)
        lines = p.stdout.splitlines()
        self.assertEqual(len(lines), 2, lines)
        self.assertTrue(any(ln.startswith("/var/lib/NetworkManager/NetworkManager.state:") for ln in lines))
        self.assertTrue(any(ln.startswith("/var/lib/systemd/rfkill/platform-soc:bluetooth:") for ln in lines))
        self.assertFalse(any("shadow" in ln for ln in lines))

    def test_check_refuses_runtime_state(self) -> None:
        root = self.tmp / "root"
        (root / "var/lib/systemd").mkdir(parents=True)
        (root / "var/lib/systemd/random-seed").write_bytes(b"\0" * 32)
        p = self.bash(f'ROOT_MNT="{root}"; bi_step_check_runtime')
        self.assertEqual(p.returncode, 1, p.stdout)
        self.assertIn("/var/lib/systemd/random-seed", p.stderr)
        self.assertIn("the build wrote runtime state", p.stderr)

    def test_check_passes_a_clean_root(self) -> None:
        root = self.tmp / "root"
        (root / "var/lib/bluetooth").mkdir(parents=True)  # an empty directory is no state
        p = self.bash(f'ROOT_MNT="{root}"; bi_step_check_runtime')
        self.assertEqual(p.returncode, 0, p.stderr)


class SurgeTests(BuildImageCase):
    def check(self, b: Path) -> subprocess.CompletedProcess:
        return self.bash(f'bi_check_surge_sidecar "{b}" "{b}.provenance" {SURGE_PIN}')

    def test_good_sidecar(self) -> None:
        p = self.check(self.surge_bin())
        self.assertEqual(p.returncode, 0, p.stderr)

    def test_wrong_sha(self) -> None:
        p = self.check(self.surge_bin(sha="0" * 64))
        self.assertEqual(p.returncode, 1)
        self.assertIn("sha256 is not the binary's", p.stderr)

    def test_wrong_commit(self) -> None:
        p = self.check(self.surge_bin(commit="0123456789abcdef0123456789abcdef01234567"))
        self.assertEqual(p.returncode, 1)
        self.assertIn("names commit '01234567'", p.stderr)

    def test_wrong_cpu(self) -> None:
        p = self.check(self.surge_bin(mcpu="cortex-a72"))
        self.assertEqual(p.returncode, 1)
        self.assertIn("a pi5 needs cortex-a76", p.stderr)

    def test_patch_sets_from_the_source_tree(self) -> None:
        src = self.tmp / "surge-src"
        (src / "resources/data/patches_factory/Keys").mkdir(parents=True)
        (src / "resources/data/patches_factory/Keys/A.fxp").write_bytes(b"fxp")
        dest = self.tmp / "dest"
        p = self.bash(f'bi_patch_sets "{src}" "{dest}"')
        self.assertEqual(p.returncode, 1, "no patches_3rdparty: refused")
        self.assertIn("no resources/data/patches_3rdparty", p.stderr)
        (src / "resources/data/patches_3rdparty/Someone").mkdir(parents=True)
        (src / "resources/data/patches_3rdparty/Someone/B.fxp").write_bytes(b"fxp")
        (src / "resources/data/wavetables").mkdir()
        p = self.bash(f'bi_patch_sets "{src}" "{dest}"')
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual((dest / "patches_factory/Keys/A.fxp").read_bytes(), b"fxp")
        self.assertEqual((dest / "patches_3rdparty/Someone/B.fxp").read_bytes(), b"fxp")
        self.assertFalse((dest / "wavetables").exists(), "only the two patch sets")


class UserTests(BuildImageCase):
    def test_sudoers_rule_satisfies_the_seal(self) -> None:
        text = (REPO / "config/image/sudoers.d/010_pi-nopasswd").read_text()
        rules = [ln for ln in text.splitlines() if ln.strip() and not ln.startswith("#")]
        self.assertEqual(rules, ["pi ALL=(ALL) NOPASSWD: ALL"])
        # seal_strip_credentials warns unless a rule matches this.
        self.assertRegex(rules[0], r"^\s*pi\s.*NOPASSWD:\s*ALL\s*$")
        allowed = (REPO / "config/image/allowed-paths.txt").read_text().splitlines()
        self.assertIn("/etc/sudoers.d/010_pi-nopasswd", allowed)

    def test_imager_step_installs_wired_dhcp_default_not_a_profile(self) -> None:
        # No profile ships (make-release.sh refuses system-connections), so the wired
        # port's "keep trying DHCP, hold a link-local address" is a global default.
        root = self.tmp / "root"
        (root / "etc/ssh/sshd_config.d").mkdir(parents=True)
        p = self.bash(f'ROOT_MNT="{root}"; bi_chroot_root() {{ :; }}; bi_step_imager')
        self.assertEqual(p.returncode, 0, p.stderr)
        conf = root / "etc/NetworkManager/conf.d/10-mpe-wired-default.conf"
        self.assertTrue(conf.is_file())
        self.assertFalse((root / "etc/NetworkManager/system-connections").exists())
        lines = [ln.strip() for ln in conf.read_text().splitlines()
                 if ln.strip() and not ln.startswith("#")]
        self.assertEqual(lines, ["[connection-mpe-wired]", "match-device=type:ethernet",
                                 "ipv4.dhcp-timeout=2147483647", "ipv4.link-local=4"])
        allowed = (REPO / "config/image/allowed-paths.txt").read_text().splitlines()
        self.assertIn("/etc/NetworkManager/conf.d/10-mpe-wired-default.conf", allowed)

    def test_imager_step_removes_the_new_user_ssh_banner(self) -> None:
        # userconf-pi's drop-in prints "SSH may not work until a valid user has been
        # set up" on every login; its first-boot service, masked here, deleted it.
        root = self.tmp / "root"
        d = root / "etc/ssh/sshd_config.d"
        d.mkdir(parents=True)
        (d / "rename_user.conf").write_text("Banner /usr/share/userconf-pi/sshd_banner\n")
        (d / "mpe-state.conf").write_text("HostKey /state/etc/ssh/ssh_host_ed25519_key\n")
        p = self.bash(f'ROOT_MNT="{root}"; bi_chroot_root() {{ :; }}; bi_step_imager')
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertFalse((d / "rename_user.conf").exists())
        self.assertTrue((d / "mpe-state.conf").exists())

    def test_groups_are_the_units_set(self) -> None:
        p = self.bash('echo "${BI_GROUPS[*]}"; echo "$BI_UID:$BI_GID:$BI_USER"')
        groups, ids = p.stdout.splitlines()
        self.assertEqual(sorted(groups.split()), sorted(
            "users adm dialout audio netdev video plugdev cdrom games input gpio spi i2c render sudo".split()))
        self.assertEqual(ids, "1000:1000:pi")


class ShellcheckTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("shellcheck"), "shellcheck is not installed")
    def test_no_findings(self) -> None:
        p = subprocess.run(["shellcheck", "-x", str(SCRIPT)], capture_output=True, text=True,
                           cwd=REPO, timeout=120)
        self.assertEqual(p.returncode, 0, p.stdout)


class WorkflowTests(unittest.TestCase):
    """.github/workflows/image-build.yml: pinned actions, minimal permissions, no secrets."""

    def setUp(self) -> None:
        self.text = (REPO / ".github/workflows/image-build.yml").read_text()

    def test_actions_pinned_by_commit(self) -> None:
        uses = re.findall(r"^\s*-?\s*uses:\s*(\S+)", self.text, re.MULTILINE)
        self.assertTrue(uses)
        for u in uses:
            if u.startswith("./"):
                continue
            self.assertRegex(u, r"^[\w.-]+/[\w.-]+@[0-9a-f]{40}$", u)

    def test_no_secrets_and_minimal_permissions(self) -> None:
        self.assertNotIn("secrets.", self.text)
        self.assertRegex(self.text, r"(?m)^permissions:\n  contents: read\n")
        self.assertEqual(self.text.count("id-token: write"), 1)
        self.assertEqual(self.text.count("attestations: write"), 1)

    def test_runs_build_image_on_arm64_and_attests(self) -> None:
        self.assertIn("runs-on: ubuntu-24.04-arm", self.text)
        self.assertIn("scripts/image/build-image.sh", self.text)
        self.assertIn("uses: ./.github/workflows/surge-build.yml", self.text)
        self.assertIn("actions/attest-build-provenance@", self.text)
        self.assertRegex(self.text, r'tags:\n\s+- "image-\*"')
        self.assertIn("workflow_dispatch:", self.text)
        self.assertNotRegex(self.text, r"branches:", "no temporary branch trigger left")


if __name__ == "__main__":
    unittest.main()
