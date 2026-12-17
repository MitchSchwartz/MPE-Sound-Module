"""A tiny fake sealed root, boot partition, Surge checkout and throwaway gpg key,
for the release pipeline tests (no root, no device). The private key is generated
inside a temporary GNUPGHOME and dies with it: nothing here is ever committed."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
MAKE_RELEASE = REPO / "scripts" / "image" / "make-release.sh"
SIGN_RELEASE = REPO / "scripts" / "image" / "sign-release.sh"
MAKE_FLASH = REPO / "scripts" / "image" / "make-flash-image.sh"
MPE_RELEASE = REPO / "scripts" / "image" / "mpe_release.py"

# Fake secrets, assembled at runtime so secret scanners on this repo do not
# flag the test source itself.
FAKE_PRIVATE_KEY = "-----BEGIN OPENSSH " + "PRIVATE KEY-----\n"
FAKE_TSKEY = "tsk" + "ey-auth-kFAKE0000CNTRL-0000000000000000"
# A yescrypt-shaped password hash and a Wi-Fi passphrase, fake, built the same way.
FAKE_HASH = "$" + "y$" + "j9T$" + "FAKEsalt0000" + "$" + "F" * 43
FAKE_PSK = "fake-" + "wifi-" + "passphrase"
#: Shadow lines as a sealed root has them: every password field lock characters only.
LOCKED_SHADOW = "root:*:20000:0:99999:7:::\npi:*:20000:0:99999:7:::\ndaemon:*:20000:0:99999:7:::\n"

# What Raspberry Pi Imager (trixie: cloud-init) leaves on the boot partition.
def imager_user_data() -> str:
    return ("#cloud-config\nhostname: private-host\nusers:\n  - name: pi\n"
            f"    passwd: {FAKE_HASH}\n    lock_passwd: false\n"
            "    ssh_authorized_keys:\n      - ssh-ed25519 AAAAfake builder@laptop\n")


def imager_network_config() -> str:
    return ("network:\n  version: 2\n  wifis:\n    wlan0:\n      access-points:\n"
            f"        \"PrivateNet\":\n          password: \"{FAKE_PSK}\"\n")

VERSION = "2026.12.14"
BUILD = 202612141530
#: The fixture's pinned base image sha (fake: a fixture repo pins it).
BASE_SHA = hashlib.sha256(b"fake raspios lite image").hexdigest()


def missing_tools(*tools: str) -> list[str]:
    return [t for t in tools if shutil.which(t) is None]


def run(cmd, env=None, check=True, **kw) -> subprocess.CompletedProcess:
    p = subprocess.run(cmd, capture_output=True, text=True, env={**os.environ, **(env or {})}, **kw)
    if check and p.returncode != 0:
        raise AssertionError(f"{cmd} failed ({p.returncode}):\n{p.stdout}\n{p.stderr}")
    return p


def make_surge_src(path: Path) -> str:
    path.mkdir(parents=True)
    (path / "README.md").write_text("fake surge\n")
    (path / "src").mkdir()
    (path / "src" / "engine.cpp").write_text("int main() { return 0; }\n")
    git = ["git", "-C", str(path), "-c", "user.name=t", "-c", "user.email=t@example.invalid"]
    run(["git", "init", "-q", str(path)])
    run(git + ["add", "-A"])
    run(git + ["commit", "-q", "-m", "fake surge"])
    return run(["git", "-C", str(path), "rev-parse", "HEAD"]).stdout.strip()


def make_pin_repo(path: Path, sha256: str = BASE_SHA) -> str:
    """A git repository whose one commit pins the base image, standing in for
    MPE-Module at the release's git_sha (make-release.sh reads the pin there,
    through its MPE_RELEASE_PIN_REPO test hook). Returns the commit."""
    pin = path / "config/platform/base-image.pi5"
    pin.parent.mkdir(parents=True)
    pin.write_text("# fixture pin\nurl=https://example.invalid/fake-lite.img.xz\n"
                   f"sha256={sha256}\n")
    git = ["git", "-C", str(path), "-c", "user.name=t", "-c", "user.email=t@example.invalid"]
    run(["git", "init", "-q", str(path)])
    run(git + ["add", "-A"])
    run(git + ["commit", "-q", "-m", "pin"])
    return run(["git", "-C", str(path), "rev-parse", "HEAD"]).stdout.strip()


def _writer(root: Path):
    def w(rel: str, text: str = "", mode: int = 0o644) -> None:
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
        p.chmod(mode)
    return w


def make_base(root: Path) -> None:
    """What the pinned Raspberry Pi OS image ships, in miniature: the paths the
    base list records before the build adds anything."""
    w = _writer(root)
    w("usr/bin/python3", "#!fake\n", 0o755)
    (root / "etc/systemd/system/multi-user.target.wants").mkdir(parents=True)
    w("etc/machine-id", "")
    w("etc/hostname", "raspberrypi\n")
    w("etc/ssh/sshd_config", "# fake\n")
    w("etc/fstab", "proc /proc proc defaults 0 0\n")
    w("etc/shadow", LOCKED_SHADOW, 0o640)
    w("etc/gshadow", "root:*::\nsudo:*::pi\n", 0o640)
    w("etc/cloud/cloud.cfg", "users:\n  - default\nsystem_info:\n  default_user:\n"
      "    name: pi\n    lock_passwd: true\nssh_pwauth: false\n")
    w("etc/cloud/cloud.cfg.d/05_logging.cfg", "_log:\n  - level: info\n")
    w("usr/bin/cloud-init", "#!fake\n", 0o755)
    (root / "var/lib/cloud").mkdir(parents=True)
    (root / "var/lib/systemd").mkdir(parents=True)
    (root / "etc/netplan").mkdir(parents=True)
    (root / "etc/NetworkManager/system-connections").mkdir(parents=True)
    (root / "home").mkdir()
    (root / "opt").mkdir()
    (root / "boot/firmware").mkdir(parents=True)
    w("var/log/syslog", "boot log\n")
    w("var/cache/apt/pkgcache.bin", "cache\n")
    w("var/lib/dpkg/status", _status(BASE_PACKAGES))


#: (package, version, source) in the base image, and the ones the build installs.
BASE_PACKAGES = [("bash", "5.2.37-1", ""), ("jackd2", "1.9.22~dfsg-4", "jack-audio-connection-kit (1.9.22~dfsg-4)")]
BUILD_PACKAGES = {"mtools": ["/usr/bin/mcopy", "/usr/bin/mdel", "/usr/bin/mtype"],
                  "dosfstools": ["/usr/sbin/mkfs.vfat"], "gpgv": ["/usr/bin/gpgv"]}


def _status(packages: list[tuple[str, str, str]]) -> str:
    out = ""
    for name, ver, src in packages:
        out += (f"Package: {name}\nStatus: install ok installed\nArchitecture: arm64\n"
                f"Maintainer: fake <fake@example.invalid>\nVersion: {ver}\n"
                + (f"Source: {src}\n" if src else "") + "Description: fake\n\n")
    return out + ("Package: gone\nStatus: deinstall ok config-files\nArchitecture: arm64\n"
                  "Maintainer: fake <fake@example.invalid>\nVersion: 1\nDescription: fake\n\n")


def make_root(root: Path, surge_commit: str, git_sha: str = "a" * 40,
              base_list: Path | None = None) -> None:
    """A sealed root, as seal-appliance.sh leaves it, in miniature: the base
    image (recorded in BASE_LIST when given), then what the build and the seal add."""
    make_base(root)
    if base_list is not None:
        base_list.write_text(run([sys.executable, "-I", str(MPE_RELEASE), "base-list",
                                  "--root", str(root)]).stdout)
    make_build(root, surge_commit, git_sha)


def make_build(root: Path, surge_commit: str, git_sha: str) -> None:
    w = _writer(root)
    w("usr/lib/mpe/release.json", json.dumps({
        "schema": 1, "version": VERSION, "build": BUILD, "git_sha": git_sha, "platform": "pi5",
        "built_by": "offline", "base_image_sha256": BASE_SHA, "package_list_sha256": "",
        "sealed_at": "2026-12-14T15:30:00Z",
        "surge": {"surge_arch": "a76", "surge_commit": surge_commit[:8], "surge_sha256": "0" * 64},
    }))
    w("opt/mpe/MPE-Module/scripts/build-surge.sh", "#!/bin/sh\necho build\n", 0o755)
    w("opt/mpe/MPE-Module/patch_browser/app.py", "print('hi')\n")
    w("opt/mpe/surge/build/surge_xt_products/surge-xt-cli", "\x7fELF fake binary\n", 0o755)
    w("usr/share/doc/mpe/licenses/PROVENANCE.txt", "sha256=0\ncommit=x\n")
    # The update installer's tools, from packages the build installs.
    for pkg, paths in BUILD_PACKAGES.items():
        for path in paths:
            w(path.lstrip("/"), "#!fake\n", 0o755)
        w(f"var/lib/dpkg/info/{pkg}:arm64.list", "/.\n/usr\n" + "".join(f"{x}\n" for x in paths))
    w("var/lib/dpkg/status", _status(BASE_PACKAGES + [(n, "1.0-1", "") for n in BUILD_PACKAGES]))
    # Factory defaults for /state, laid out like /state.
    t = "usr/share/mpe/state-template"
    w(f"{t}/home/pi/.patch_browser_favorites.json", "{}\n")
    w(f"{t}/etc/mpe/mpe.env", "MPE_PI_USER=pi\nMPE_MODULE_REPO=/opt/mpe/MPE-Module\n")
    w(f"{t}/etc/machine-id", "")
    w(f"{t}/etc/hostname", "mpe\n")
    (root / t / "etc/ssh").mkdir(parents=True)
    w(f"{t}/boot/mpe-device.txt", "# BEGIN dsi\ndtoverlay=vc4-kms-dsi-7inch\n# END dsi\n")
    w("usr/share/mpe/mpe.env.image", "MPE_MODULE_REPO=/opt/mpe/MPE-Module\n")
    # The boot side's reference lines (config/boot-mpe/, installed by install-initramfs.sh).
    w("usr/share/mpe/boot/cmdline.mpe", "# tokens boot=mpe needs\npanic=10\n")
    w("usr/share/mpe/boot/config.txt.mpe", "# lines boot=mpe needs\n[all]\ndtparam=watchdog=on\nauto_initramfs=1\n")
    # Pi OS first-boot unit, masked by the seal step.
    (root / "etc/systemd/system/regenerate_ssh_host_keys.service").symlink_to("/dev/null")
    # Bind targets: present as mount points, their build-time contents excluded.
    w("etc/hostname", "mpe\n")
    w("etc/mpe/mpe.env", "MPE_PI_USER=pi\n")
    w("etc/mpe/.mpe.env.swp", "editor leftovers\n")
    w("home/pi/.patch_browser_favorites.json", '{"live": true}\n')
    w("home/pi/.bashrc", "# dotfile\n")
    w("var/lib/mpe/.hidden-state", "per device\n")
    (root / "var/lib/systemd/timesync").mkdir(parents=True)
    (root / "var/lib/tailscale").mkdir(parents=True)
    (root / "state").mkdir()
    # As the seal leaves them: hashes locked, cloud-init installed but off, its
    # state and netplan empty. The package's own cloud.cfg has no credential key.
    w("etc/cloud/cloud-init.disabled", "")
    record_packages(root)


def record_packages(root: Path) -> None:
    """The seal's last word on packages: packages.txt and its hash in release.json."""
    sys.path.insert(0, str(MPE_RELEASE.parent))
    import mpe_release  # noqa: PLC0415
    text = mpe_release.package_list(root)
    (root / "usr/lib/mpe/packages.txt").write_text(text)
    rj = root / "usr/lib/mpe/release.json"
    d = json.loads(rj.read_text())
    d["package_list_sha256"] = hashlib.sha256(text.encode()).hexdigest()
    rj.write_text(json.dumps(d))


def make_boot(boot: Path) -> None:
    boot.mkdir(parents=True)
    (boot / "config.txt").write_text("[all]\narm_64bit=1\nauto_initramfs=1\n")
    (boot / "cmdline.txt").write_text(
        "console=serial0,115200 console=tty1 root=PARTUUID=1234abcd-02 rootfstype=ext4 "
        "fsck.repair=yes rootwait quiet irqaffinity=0,1 threadirqs panic=0\n")
    (boot / "kernel_2712.img").write_bytes(os.urandom(64 * 1024))
    (boot / "initramfs_2712").write_bytes(os.urandom(16 * 1024))
    (boot / "bcm2712-rpi-5-b.dtb").write_bytes(os.urandom(8 * 1024))
    (boot / "overlays").mkdir()
    (boot / "overlays" / "dwc2.dtbo").write_bytes(os.urandom(2048))
    (boot / "mpe-device.txt").write_text("# per-device, never in boot.tar\n")
    (boot / "config.txt.bak.20261214").write_text("old\n")


def make_gpg_home(home: Path, name: str = "MPE Test Release") -> str:
    """A throwaway signing key, generated here. Returns its fingerprint."""
    home.mkdir(mode=0o700)
    env = {"GNUPGHOME": str(home)}
    run(["gpg", "--batch", "--passphrase", "", "--quick-gen-key",
         f"{name} <release-test@example.invalid>", "ed25519", "sign", "never"], env=env)
    out = run(["gpg", "--batch", "--with-colons", "--list-secret-keys"], env=env).stdout
    fpr = next(line.split(":")[9] for line in out.splitlines() if line.startswith("fpr:"))
    return fpr


def kill_gpg_agent(home: Path) -> None:
    subprocess.run(["gpgconf", "--homedir", str(home), "--kill", "all"], capture_output=True)


def export_keyring(home: Path, out: Path) -> Path:
    data = subprocess.run(["gpg", "--homedir", str(home), "--batch", "--export"],
                          capture_output=True, check=True).stdout
    out.write_bytes(data)
    return out


class Fixture:
    """Everything make-release.sh needs, under one temporary directory."""

    def __init__(self, base: Path) -> None:
        self.base = base
        self.root = base / "root"
        self.boot = base / "boot"
        self.out = base / "out"
        self.gnupg = base / "gnupg"
        self.surge = base / "surge-src"
        self.pins = base / "pin-repo"
        self.base_list = base / "base-files.txt"
        self.surge_commit = make_surge_src(self.surge)
        self.git_sha = make_pin_repo(self.pins)
        make_root(self.root, self.surge_commit, self.git_sha, self.base_list)
        make_boot(self.boot)
        self.key = make_gpg_home(self.gnupg)

    @property
    def env(self) -> dict:
        return {"MPE_RELEASE_PIN_REPO": str(self.pins)}

    def make_release(self, *extra: str, env: dict | None = None, check: bool = False,
                     out: Path | None = None, sign: bool = True) -> subprocess.CompletedProcess:
        key = ["--key", self.key, "--gnupghome", str(self.gnupg)] if sign else ["--no-sign"]
        cmd = ["bash", str(MAKE_RELEASE), "--root", str(self.root), "--boot", str(self.boot),
               "--out", str(out or self.out), "--surge-src", str(self.surge),
               "--base-list", str(self.base_list), *key, *extra]
        return run(cmd, env={**self.env, **(env or {})}, check=check)

    def sign_release(self, parts: Path, *extra: str, env: dict | None = None,
                     check: bool = False) -> subprocess.CompletedProcess:
        channel = [] if "--channel" in extra else ["--channel", "beta"]
        cmd = ["bash", str(SIGN_RELEASE), str(parts), "--key", self.key,
               "--gnupghome", str(self.gnupg), *channel, *extra]
        return run(cmd, env={**self.env, **(env or {})}, check=check)

    def set_release(self, **fields) -> None:
        """Change release.json fields in the root (a test's tampering)."""
        rj = self.root / "usr/lib/mpe/release.json"
        d = json.loads(rj.read_text())
        d.update(fields)
        rj.write_text(json.dumps(d))

    def mpeu(self, out: Path | None = None) -> Path:
        return (out or self.out) / f"mpe-{VERSION}.mpeu"

    def close(self) -> None:
        kill_gpg_agent(self.gnupg)
