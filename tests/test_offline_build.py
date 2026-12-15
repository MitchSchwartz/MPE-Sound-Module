"""Offline image build mode (MPE_OFFLINE_BUILD=1): the install scripts only write files.

The image root is built in a chroot that is never booted (offline-image-build spec,
task 1). Every script the build runs must then leave running units, udev, the
network, the build host's /sys and /proc and its device tree alone, and take the
appliance user and the platform from what it is given.

Two layers:

* HelperTests and the per-library tests run anywhere: fake `systemctl`, `sudo` and
  friends on PATH log every call, and a forbidden one fails the test.
* SandboxTests run the real scripts, in build order, as root in a chroot inside a
  user and mount namespace (`unshare -rm`): the host's /usr read-only, a copy of
  its /etc, fresh /home, /var, /boot and /root, and fake /proc/irq,
  /sys/bus/usb/devices and device-tree trees that show any /proc or /sys write. They skip
  when the host forbids unprivileged namespaces, unless MPE_REQUIRE_SANDBOX=1
  (set in CI, which must run them).
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
LIB = REPO / "scripts" / "lib"

#: Never called in an offline build, with any arguments.
FORBIDDEN = ("udevadm", "hostnamectl", "iw", "nmcli", "tailscale", "reboot", "poweroff",
             "shutdown", "free", "su", "whoami", "logname")
#: systemctl verbs that only write unit links (allowed, never with --now).
LINK_VERBS = ("enable", "disable", "mask", "unmask", "is-enabled", "list-unit-files", "preset", "cat")
#: Shim names: the forbidden ones, systemctl, and the harmless ones the scripts need.
HARMLESS = ("sudo", "apt", "apt-get", "pip3", "debconf-set-selections", "usermod", "make",
            "pkg-config", "jackd")

SHIM = r"""#!/bin/bash
n="$(basename "$0")"
printf '%s\n' "$n $*" >>"@LOG@"
case "$n" in
    sudo)
        while [ $# -gt 0 ]; do
            case "$1" in -u) shift 2 ;; -n | -E | -H) shift ;; *) break ;; esac
        done
        exec "$@" ;;
    pip3) [ "${1:-}" = show ] && exit 1 ;;
    jackd) echo "jackdmp 1.9.22" ;;
esac
exit 0
"""


def write_shims(bindir: Path, log: Path) -> None:
    bindir.mkdir(parents=True, exist_ok=True)
    for name in (*FORBIDDEN, "systemctl", *HARMLESS):
        p = bindir / name
        p.write_text(SHIM.replace("@LOG@", str(log)))
        p.chmod(0o755)


def violations(log_text: str) -> list[str]:
    """Every logged call an offline build must not make."""
    bad = []
    for line in log_text.splitlines():
        words = line.split()
        if not words:
            continue
        if words[0] in FORBIDDEN:
            bad.append(line)
        elif words[0] == "systemctl":
            args = words[1:]
            verb = next((a for a in args if not a.startswith("-")), "")
            if verb not in LINK_VERBS or "--now" in args:
                bad.append(line)
    return bad


class ShimTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.log = self.tmp / "calls.log"
        self.log.write_text("")
        write_shims(self.tmp / "bin", self.log)

    def bash(self, script: str, *args: str, offline: bool = True, **env: str) -> subprocess.CompletedProcess:
        e = {**os.environ, "PATH": f"{self.tmp / 'bin'}:{os.environ['PATH']}", "MPE_ENV_FILE": "", **env}
        if offline:
            e.update(MPE_OFFLINE_BUILD="1", MPE_PI_USER="pi")
        return subprocess.run(["bash", "-c", script, "_", *args], capture_output=True, text=True,
                              env=e, timeout=120)

    def assertNoViolations(self) -> None:
        self.assertEqual(violations(self.log.read_text()), [], self.log.read_text())


class HelperTests(ShimTestCase):
    """scripts/lib/offline-build.sh: the one place the rules are applied."""

    def test_systemctl_keeps_only_link_verbs_offline(self) -> None:
        p = self.bash(f'source "{LIB}/offline-build.sh"; '
                      'mpe_sudo_sctl enable --now a.service; mpe_sctl disable --now b.service; '
                      'mpe_sctl --global mask c.service; mpe_sctl daemon-reload; mpe_sctl restart d; '
                      'mpe_sudo_sctl stop e; mpe_sctl daemon-reexec; mpe_sctl poweroff; '
                      'mpe_sctl is-active --quiet f; echo "is-active=$?"')
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("is-active=3", p.stdout)
        calls = [ln for ln in self.log.read_text().splitlines() if ln.startswith("systemctl")]
        self.assertEqual(calls, ["systemctl enable a.service", "systemctl disable b.service",
                                 "systemctl --global mask c.service"])
        self.assertNoViolations()

    def test_without_the_switch_systemctl_runs_unchanged(self) -> None:
        p = self.bash(f'source "{LIB}/offline-build.sh"; mpe_sudo_sctl enable --now a.service; '
                      'mpe_sctl daemon-reload; mpe_runtime_only udevadm trigger', offline=False)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(self.log.read_text().splitlines(),
                         ["sudo systemctl enable --now a.service", "systemctl enable --now a.service",
                          "systemctl daemon-reload", "udevadm trigger"])

    def test_runtime_only_commands_are_skipped(self) -> None:
        p = self.bash(f'source "{LIB}/offline-build.sh"; mpe_runtime_only sudo udevadm trigger; '
                      'mpe_runtime_only hostnamectl set-hostname x')
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(self.log.read_text(), "")

    def test_sudo_hands_the_switch_over(self) -> None:
        p = self.bash(f'source "{LIB}/offline-build.sh"; MPE_PLATFORM=pi5 mpe_sudo -u pi true')
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(self.log.read_text().splitlines()[0],
                         "sudo -u pi env MPE_OFFLINE_BUILD=1 MPE_PI_USER=pi MPE_PLATFORM=pi5 true")


class PlatformTests(ShimTestCase):
    """The platform comes from --platform / MPE_PLATFORM, never the device tree offline."""

    def detect(self, offline: bool, **env: str) -> str:
        model = self.tmp / "model"
        model.write_text("Raspberry Pi 4 Model B Rev 1.5\0")
        p = self.bash(f'source "{LIB}/detect-pi-platform.sh"; mpe_detect_pi_platform', offline=offline,
                      MPE_DT_MODEL_FILE=str(model), **env)
        self.assertEqual(p.returncode, 0, p.stderr)
        return p.stdout.strip()

    def test_the_device_tree_still_answers_without_the_switch(self) -> None:
        self.assertEqual(self.detect(False), "pi4")

    def test_offline_the_device_tree_is_not_read(self) -> None:
        self.assertEqual(self.detect(True), "unknown")

    def test_the_given_platform_wins(self) -> None:
        self.assertEqual(self.detect(True, MPE_PLATFORM="pi5"), "pi5")

    def test_dsi_config_refuses_offline_without_a_platform(self) -> None:
        p = self.bash(f'"{REPO}/scripts/apply-dsi-config.sh" --dry-run')
        self.assertEqual(p.returncode, 2, p.stdout + p.stderr)
        self.assertIn("--platform", p.stderr)


class ServicesLibTests(ShimTestCase):
    """mpe-services.sh enables the core units; offline it starts none of them."""

    def test_enable_core_services_only_writes_links(self) -> None:
        p = self.bash(f'source "{LIB}/paths.sh"; source "{LIB}/mpe-services.sh"; '
                      'MPE_UI_MODE=touch mpe_enable_core_services; mpe_restart_core_services',
                      MPE_MODULE_REPO=str(REPO))
        self.assertEqual(p.returncode, 0, p.stderr)
        log = self.log.read_text()
        self.assertIn("systemctl enable surge-xt-cli.service", log, "positive control: units enabled")
        self.assertIn("systemctl enable touch-patch-browser.service", log)
        self.assertNoViolations()


class JackLimitsTests(ShimTestCase):
    def test_offline_needs_the_user_and_skips_the_login(self) -> None:
        script = str(REPO / "scripts" / "verify-jack-rt-limits.sh")
        p = self.bash(f'"{script}"')
        self.assertEqual(p.returncode, 2, p.stdout + p.stderr)
        self.bash(f'"{script}" pi')
        self.assertNoViolations()


def _sandbox_available() -> bool:
    if not shutil.which("unshare"):
        return False
    p = subprocess.run(["unshare", "-rm", "sh", "-c", "mount -t tmpfs none /mnt"],
                       capture_output=True, timeout=30)
    return p.returncode == 0


#: Runs as root in the new namespaces: builds a root file system at $T/rootfs from
#: the host's /usr (read-only), a copy of its /etc and fresh /home, /var, /boot,
#: /root, /tmp, then chroots into it. Writes land in $T/rootfs, where the test
#: reads them. Fake /proc/irq, /sys/bus/usb/devices and device-tree trees are
#: bound over the real ones, so any write or device-tree read shows.
SANDBOX_OUTER = r"""
set -euo pipefail
T="$1"
R="$T/rootfs"
mkdir -p "$R"/usr "$R"/etc "$R"/proc "$R"/sys "$R"/dev "$R"/tmp "$R"/var/lib "$R"/root "$R"/opt "$R"/run
chmod 1777 "$R/tmp"
mount --rbind /usr "$R/usr"
for d in bin sbin lib lib32 lib64; do
    if [ -L "/$d" ]; then ln -sfn "$(readlink "/$d")" "$R/$d"
    elif [ -d "/$d" ]; then mkdir -p "$R/$d"; mount --rbind "/$d" "$R/$d"; fi
done
mount --bind "$T/shims" "$R/usr/local/bin"
mkdir -p "$T/doc"
mount --bind "$T/doc" "$R/usr/share/doc"
cp -a /etc/. "$R/etc/" 2>/dev/null || true
mount --rbind /proc "$R/proc"
mount --bind "$T/fake/irq" "$R/proc/irq"
if [ -e /proc/device-tree ]; then mount --bind "$T/fake/dt" "$R/proc/device-tree"; fi
mount --rbind /sys "$R/sys"
if [ -d /sys/bus/usb/devices ]; then mount --bind "$T/fake/usb" "$R/sys/bus/usb/devices"; fi
mount --rbind /dev "$R/dev"
exec chroot "$R" /bin/bash /inner.sh
"""

SANDBOX_INNER = r"""
set -euo pipefail
# The appliance user, as the build creates it (spec step 4).
grep -q '^pi:' /etc/passwd || echo "pi:x:1000:1000::/home/pi:/bin/bash" >>/etc/passwd
grep -q '^pi:' /etc/group || echo "pi:x:1000:" >>/etc/group
grep -q '^audio:' /etc/group || echo "audio:x:29:" >>/etc/group
sed -i -e '/^audio:/ s/$/,pi/' -e '/^audio:/ s/:,pi$/:pi/' /etc/group
rm -rf /etc/mpe /etc/cloud
mkdir -p /etc/cloud /etc/udev/rules.d /etc/security/limits.d /etc/systemd/system /etc/modprobe.d
echo mpe-build >/etc/hostname
cd /home/pi/MPE-Module
export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
export MPE_OFFLINE_BUILD=1 MPE_PI_USER=pi HOME=/home/pi
unset MPE_ENV_FILE MPE_PLATFORM
"""


@unittest.skipUnless(_sandbox_available() or os.environ.get("MPE_REQUIRE_SANDBOX") == "1",
                     "unprivileged user and mount namespaces are not available here")
class SandboxTests(unittest.TestCase):
    """The real scripts, in the build's order (spec step 8), as root in a namespace."""

    #: (relative path, original content) of every fake /proc and /sys file.
    FAKE_FILES = {"irq/41/smp_affinity_list": "0-3\n", "irq/57/smp_affinity_list": "0-3\n",
                  "usb/1-1/power/control": "auto\n", "usb/usb1/power/control": "auto\n",
                  "dt/model": "Raspberry Pi 4 Model B Rev 1.5\0"}

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self._tmp.cleanup)
        t = self.t = Path(self._tmp.name)
        r = self.r = t / "rootfs"
        (r / "home").mkdir(parents=True)
        self.log = r / "calls.log"
        self.log.write_text("")
        write_shims(t / "shims", Path("/calls.log"))
        for rel, text in self.FAKE_FILES.items():
            (t / "fake" / rel).parent.mkdir(parents=True, exist_ok=True)
            (t / "fake" / rel).write_text(text)
        fw = r / "boot" / "firmware"
        fw.mkdir(parents=True)
        (fw / "config.txt").write_text("dtparam=audio=on\ndisplay_auto_detect=1\n[all]\n")
        (fw / "cmdline.txt").write_text("console=tty1 root=PARTUUID=x-02 rootwait\n")
        home = r / "home" / "pi"
        repo = home / "MPE-Module"
        repo.mkdir(parents=True)
        for name in ("scripts", "config", "patch_browser", "native"):
            shutil.copytree(REPO / name, repo / name, ignore=shutil.ignore_patterns("__pycache__", "*.o"))
        for name in ("requirements.txt", ".gitignore"):
            shutil.copy(REPO / name, repo / name)
        git = ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.invalid"]
        subprocess.run(["git", "init", "-q", str(repo)], check=True)
        subprocess.run(git + ["add", "-A"], check=True)
        subprocess.run(git + ["commit", "-q", "-m", "x"], check=True)
        cli = home / "surge/build/surge_xt_products/surge-xt-cli"
        cli.parent.mkdir(parents=True)
        cli.write_text("#!/bin/sh\necho 'Surge XT CLI 1.3.4.253f8d86'\n")
        cli.chmod(0o755)

    def run_in_sandbox(self, body: str) -> subprocess.CompletedProcess:
        (self.r / "inner.sh").write_text(SANDBOX_INNER + body)
        outer = self.t / "outer.sh"
        outer.write_text(SANDBOX_OUTER)
        p = subprocess.run(["unshare", "-rm", "bash", str(outer), str(self.t)],
                           capture_output=True, text=True, timeout=600)
        self.out = p.stdout + p.stderr
        return p

    def upper(self, rel: str) -> Path:
        """A file the sandbox wrote, by its path inside the sandbox."""
        rel = rel.lstrip("/")
        if rel.startswith("usr/share/doc/"):
            return self.t / "doc" / rel[len("usr/share/doc/"):]
        return self.r / rel

    def assertClean(self) -> None:
        log = self.log.read_text()
        self.assertEqual(violations(log), [], f"forbidden calls:\n{log}\n--- output ---\n{self.out[-4000:]}")
        for rel, text in self.FAKE_FILES.items():
            self.assertEqual((self.t / "fake" / rel).read_text(), text, f"/proc or /sys written: {rel}")

    def test_the_whole_install_order(self) -> None:
        p = self.run_in_sandbox(r"""
./scripts/install-pi5-day0-tier1.sh
./scripts/install-pi5-player-tier3.sh
MPE_UI_MODE=touch ./scripts/setup-touch-pi.sh --platform pi5
./scripts/build-mpe-peak-meter.sh --required
./scripts/build-mpe-xrun-probe.sh
./scripts/provision/first-boot.sh --platform pi5
""")
        self.assertEqual(p.returncode, 0, self.out[-6000:])
        self.assertClean()
        env = self.upper("/etc/mpe/mpe.env").read_text()
        for line in ("MPE_PI_USER=pi", "MPE_HOME=/home/pi", "MPE_MODULE_REPO=/home/pi/MPE-Module",
                     "# Player parity (pi5)", 'MPE_UI_MODE="touch"'):
            self.assertIn(line, env)
        self.assertIn("dtoverlay=vc4-kms-dsi-7inch", (self.r / "boot/firmware/mpe-device.txt").read_text())
        self.assertTrue(self.upper("/etc/systemd/system/mpe-irq-affinity.service").is_file())
        prov = self.upper("/usr/share/doc/mpe/licenses/PROVENANCE.txt").read_text()
        self.assertIn("path=/home/pi/surge/build/surge_xt_products/surge-xt-cli", prov)
        self.assertIn("commit=253f8d8634625246b8f3baff3796173b321736a0", prov)
        stamp = self.upper("/var/lib/mpe/first-boot.stamp").read_text()
        self.assertIn("hostname=mpe-build", stamp)
        self.assertIn("user=pi", stamp)

    def test_install_units(self) -> None:
        p = self.run_in_sandbox("./scripts/install-units.sh\n")
        self.assertEqual(p.returncode, 0, self.out[-4000:])
        self.assertIn("systemctl enable mpe-jackd.service", self.log.read_text())
        self.assertClean()

    def test_appliance_hygiene(self) -> None:
        p = self.run_in_sandbox("./scripts/apply-appliance-hygiene.sh\n")
        self.assertEqual(p.returncode, 0, self.out[-4000:])
        self.assertTrue(self.upper("/etc/systemd/system.conf.d/mpe-appliance.conf").is_file())
        self.assertClean()

    def test_udev_rules(self) -> None:
        p = self.run_in_sandbox("./scripts/install-udev-rules.sh\n")
        self.assertEqual(p.returncode, 0, self.out[-4000:])
        self.assertTrue(self.upper("/etc/udev/rules.d/99-usb-audio.rules").is_file())
        self.assertClean()

    def test_sanitize_for_clone(self) -> None:
        p = self.run_in_sandbox("mkdir -p /var/lib/tailscale; ./scripts/provision/sanitize-for-clone.sh "
                                "--strip-authorized-keys\n")
        self.assertEqual(p.returncode, 0, self.out[-4000:])
        self.assertClean()

    def test_seal_preflight_takes_the_platform_and_never_powers_off(self) -> None:
        p = self.run_in_sandbox(r"""
printf 'MPE_PI_USER=pi\nMPE_HOME=/home/pi\nMPE_MODULE_REPO=/home/pi/MPE-Module\n' >/etc/mpe.env.tmp
mkdir -p /etc/mpe && mv /etc/mpe.env.tmp /etc/mpe/mpe.env
if ./scripts/image/seal-appliance.sh --dry-run --skip-initramfs --base-image-sha256 aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa; then echo "SEAL-WITHOUT-PLATFORM-PASSED"; fi
./scripts/image/seal-appliance.sh --dry-run --skip-initramfs --platform pi5 --version 2026.12.15 \
    --base-image-sha256 aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa
""")
        self.assertEqual(p.returncode, 0, self.out[-4000:])
        self.assertNotIn("SEAL-WITHOUT-PLATFORM-PASSED", self.out)
        self.assertIn("pass --platform pi5", self.out)
        self.assertNotIn("not a Raspberry Pi 5", self.out)
        self.assertNotIn("would: systemctl poweroff", self.out)
        self.assertIn("[16/16]", self.out)
        self.assertClean()


if __name__ == "__main__":
    unittest.main()
