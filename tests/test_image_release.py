"""Release pipeline, task 2.1 of the update plan: seal-appliance.sh and make-release.sh.

A release is built from a tiny fake sealed root (tests/image_release_fixture.py):
no root, no device. The checks fail on any release whose container, hashes or
signature are wrong, and make-release must refuse a root that leaks.
Skips with a reason when mksquashfs or gpg is missing locally; CI installs both
(.github/workflows/test.yml).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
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

SEAL = fx.REPO / "scripts" / "image" / "seal-appliance.sh"
TOOLS = ("mksquashfs", "unsquashfs", "gpg", "gpgv", "git", "dpkg-query")
MISSING = fx.missing_tools(*TOOLS)
SKIP_WHY = f"release tests need {', '.join(MISSING)} (CI installs squashfs-tools and gnupg; dpkg-query is Debian's)"


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


@unittest.skipIf(MISSING, SKIP_WHY)
class ReleaseFromFakeRoot(unittest.TestCase):
    """One release, built once, checked from the outside."""

    CHUNK = 4096  # small, so a tiny member still has several chunks

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        cls.fx = fx.Fixture(Path(cls._tmp.name))
        cls.proc = cls.fx.make_release(env={"MPE_RELEASE_CHUNK_BYTES": str(cls.CHUNK)})
        cls.mpeu = cls.fx.mpeu()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.fx.close()
        cls._tmp.cleanup()

    def setUp(self) -> None:
        self.assertEqual(self.proc.returncode, 0, self.proc.stdout + self.proc.stderr)

    def members(self) -> list[tarfile.TarInfo]:
        with tarfile.open(self.mpeu, "r:") as t:
            return t.getmembers()

    def manifest(self) -> dict:
        return json.loads((self.fx.out / f"mpe-{fx.VERSION}.manifest.json").read_text())

    def test_outputs_and_size_report(self) -> None:
        names = sorted(p.name for p in self.fx.out.iterdir())
        v = fx.VERSION
        self.assertEqual(names, sorted([f"mpe-{v}.mpeu", f"mpe-{v}.manifest.json",
                                        f"mpe-{v}.manifest.json.sig", f"mpe-{v}.surge-source.tar.gz",
                                        f"mpe-{v}.SOURCES.md", f"mpe-{v}.packages.txt",
                                        f"mpe-{v}.base-files.txt"]))
        self.assertIn("Size report", self.proc.stdout)
        self.assertIn("slot 4096 MiB", self.proc.stdout)

    def test_container_is_ustar_in_contract_order(self) -> None:
        infos = self.members()
        self.assertEqual([i.name for i in infos], list(mpe_release.MEMBERS))
        with open(self.mpeu, "rb") as f:
            header = f.read(512)
        self.assertEqual(header[257:263], b"ustar\x00", "first header is POSIX ustar")

    def test_manifest_offsets_sizes_and_hashes_match_the_bytes(self) -> None:
        """Read each member straight from the .mpeu at the manifest's offset."""
        m = self.manifest()
        self.assertEqual((m["version"], m["build"], m["chunk_size"]), (fx.VERSION, fx.BUILD, self.CHUNK))
        data = self.mpeu.read_bytes()
        by_name = {i.name: i for i in self.members()}
        for name in mpe_release.PAYLOADS:
            e = mpe_release.member_entry(m, name)
            self.assertEqual(e["offset"], by_name[name].offset_data, name)
            blob = data[e["offset"]:e["offset"] + e["size"]]
            self.assertEqual(len(blob), by_name[name].size)
            self.assertEqual(sha256(blob), e["sha256"], name)
            chunks = [sha256(blob[i:i + self.CHUNK]) for i in range(0, len(blob), self.CHUNK)]
            self.assertEqual(chunks, e["chunks"], name)
        self.assertGreater(len(mpe_release.member_entry(m, "boot.tar")["chunks"]), 1,
                           "positive control: several chunks were hashed")

    def test_manifest_inside_equals_the_separate_asset(self) -> None:
        with tarfile.open(self.mpeu, "r:") as t:
            inner = t.extractfile("manifest.json").read()
            sig = t.extractfile("manifest.json.sig").read()
        self.assertEqual(inner, (self.fx.out / f"mpe-{fx.VERSION}.manifest.json").read_bytes())
        self.assertEqual(sig, (self.fx.out / f"mpe-{fx.VERSION}.manifest.json.sig").read_bytes())

    def test_sources_are_hashed_in_the_signed_manifest(self) -> None:
        for e in self.manifest()["sources"]:
            self.assertEqual(sha256((self.fx.out / e["name"]).read_bytes()), e["sha256"], e["name"])

    def test_verify_passes_and_catches_a_flipped_byte(self) -> None:
        self.assertEqual(mpe_release.verify(self.mpeu)["build"], fx.BUILD)
        bad = Path(self._tmp.name) / "bad.mpeu"
        data = bytearray(self.mpeu.read_bytes())
        off = mpe_release.member_entry(self.manifest(), "boot.tar")["offset"] + self.CHUNK + 7
        data[off] ^= 0xFF
        bad.write_bytes(bytes(data))
        with self.assertRaisesRegex(mpe_release.ReleaseError, "chunk 1"):
            mpe_release.verify(bad)

    def test_gpgv_verifies_with_the_throwaway_key_only(self) -> None:
        tmp = Path(self._tmp.name)
        ring = fx.export_keyring(self.fx.gnupg, tmp / "ring.gpg")
        man = self.fx.out / f"mpe-{fx.VERSION}.manifest.json"
        sig = self.fx.out / f"mpe-{fx.VERSION}.manifest.json.sig"
        ok = subprocess.run(["gpgv", "--keyring", str(ring), str(sig), str(man)], capture_output=True)
        self.assertEqual(ok.returncode, 0, ok.stderr)
        # Negative controls: a changed manifest, and a different key.
        changed = tmp / "changed.json"
        changed.write_bytes(man.read_bytes().replace(b'"build"', b'"bui1d"'))
        self.assertNotEqual(subprocess.run(["gpgv", "--keyring", str(ring), str(sig), str(changed)],
                                           capture_output=True).returncode, 0)
        other = tmp / "other-gnupg"
        fx.make_gpg_home(other, "Someone Else")
        try:
            other_ring = fx.export_keyring(other, tmp / "other.gpg")
            self.assertNotEqual(subprocess.run(["gpgv", "--keyring", str(other_ring), str(sig), str(man)],
                                               capture_output=True).returncode, 0)
        finally:
            fx.kill_gpg_agent(other)

    def test_squashfs_keeps_out_per_device_paths(self) -> None:
        tmp = Path(self._tmp.name) / "sq"
        mpe_release.extract(self.mpeu, "system.squashfs", tmp)
        listing = subprocess.run(["unsquashfs", "-l", str(tmp)], capture_output=True, text=True,
                                 check=True).stdout.splitlines()
        paths = {p.removeprefix("squashfs-root/") for p in listing}
        for keep in ("usr/lib/mpe/release.json", "usr/share/mpe/state-template/home/pi/.patch_browser_favorites.json",
                     "opt/mpe/MPE-Module/patch_browser/app.py", "etc/machine-id", "etc/mpe", "home", "state",
                     "var/log", "etc/NetworkManager/system-connections"):
            self.assertIn(keep, paths)
        for gone in ("etc/mpe/mpe.env", "var/log/syslog", "var/cache/apt/pkgcache.bin",
                     "home/pi/.patch_browser_favorites.json"):
            self.assertNotIn(gone, paths)

    def test_bind_targets_are_empty_mount_points_dotfiles_included(self) -> None:
        """A * in mksquashfs -wildcards skips dotfiles, and home/* took /home/pi itself."""
        tmp = Path(self._tmp.name) / "sq2"
        mpe_release.extract(self.mpeu, "system.squashfs", tmp)
        paths = {p.removeprefix("squashfs-root/") for p in subprocess.run(
            ["unsquashfs", "-l", str(tmp)], capture_output=True, text=True, check=True).stdout.splitlines()}
        for target in ("home/pi", "etc/mpe", "etc/NetworkManager/system-connections", "var/lib/tailscale",
                       "var/lib/systemd/timesync", "var/lib/mpe", "etc/ssh"):
            self.assertIn(target, paths)
        for target in ("home/pi", "etc/mpe", "var/lib/mpe"):
            self.assertEqual([p for p in paths if p.startswith(target + "/")], [], target)

    def test_boot_tar_has_the_template_and_not_the_per_device_files(self) -> None:
        tmp = Path(self._tmp.name) / "boot.tar"
        mpe_release.extract(self.mpeu, "boot.tar", tmp)
        with tarfile.open(tmp) as t:
            names = {n.removeprefix("./") for n in t.getnames()}
            cmdline = t.extractfile("./cmdline.txt.in").read().decode().split()
            config = t.extractfile("./config.txt").read().decode()
        self.assertIn("kernel_2712.img", names)
        self.assertIn("overlays/dwc2.dtbo", names)
        for gone in ("cmdline.txt", "mpe-device.txt", "config.txt.bak.20261214"):
            self.assertNotIn(gone, names)
        for token in mpe_release.HYGIENE_TOKENS:
            self.assertIn(token, cmdline)
        self.assertFalse([t for t in cmdline if t.startswith(("root=", "rootfstype=", "boot=", "mpe."))])
        # The boot side's cmdline.mpe, read from the sealed root, replaces the device's panic=0.
        self.assertEqual([t for t in cmdline if t.startswith("panic=")], ["panic=10"])
        lines = config.rstrip().splitlines()
        self.assertEqual(lines[-5:], ["[all]", "dtparam=watchdog=on", "auto_initramfs=1",
                                      "[all]", "include mpe-device.txt"])

    def test_surge_source_is_the_built_commit_plus_the_build_script(self) -> None:
        commit = self.fx.surge_commit[:8]
        with tarfile.open(self.fx.out / f"mpe-{fx.VERSION}.surge-source.tar.gz") as t:
            names = set(t.getnames())
        for want in (f"surge-{commit}/README.md", f"surge-{commit}/src/engine.cpp",
                     f"surge-{commit}/mpe-build/build-surge.sh", f"surge-{commit}/mpe-build/PROVENANCE.txt"):
            self.assertIn(want, names)
        notes = (self.fx.out / f"mpe-{fx.VERSION}.SOURCES.md").read_text()
        self.assertIn(commit, notes)
        self.assertIn("| jackd2 | 1.9.22~dfsg-4 | jack-audio-connection-kit 1.9.22~dfsg-4 |", notes)
        self.assertNotIn("| gone |", notes, "a removed package is not listed")


@unittest.skipIf(MISSING, SKIP_WHY)
class ReleaseRefusals(unittest.TestCase):
    """Each refusal leaves --out without any release file."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.fx = fx.Fixture(Path(self._tmp.name))
        self.addCleanup(self.fx.close)

    def assertRefused(self, proc: subprocess.CompletedProcess, why: str) -> None:
        self.assertNotEqual(proc.returncode, 0, proc.stdout)
        self.assertIn("REFUSED", proc.stderr)
        self.assertIn(why, proc.stdout + proc.stderr)
        out = self.fx.out
        left = [p.name for p in out.iterdir() if not p.name.startswith(".")] if out.exists() else []
        self.assertEqual(left, [], "nothing is emitted on a refusal")

    def test_control_the_untouched_fixture_is_accepted(self) -> None:
        self.assertEqual(self.fx.make_release().returncode, 0)

    def test_an_ssh_host_key_refuses(self) -> None:
        key = self.fx.root / "etc/ssh/ssh_host_ed25519_key"
        key.write_text(fx.FAKE_PRIVATE_KEY + "fake\n")
        self.assertRefused(self.fx.make_release(), "SSH host key present: /etc/ssh/ssh_host_ed25519_key")

    def test_a_tailscale_key_string_refuses(self) -> None:
        f = self.fx.root / "opt/mpe/MPE-Module/notes.txt"
        f.write_text("auth: " + fx.FAKE_TSKEY + "\n")
        self.assertRefused(self.fx.make_release(), "opt/mpe/MPE-Module/notes.txt: secret pattern")

    def test_a_secret_in_the_state_template_refuses(self) -> None:
        f = self.fx.root / "usr/share/mpe/state-template/home/pi/.ssh/id_ed25519"
        f.parent.mkdir(parents=True)
        f.write_text(fx.FAKE_PRIVATE_KEY + "x\n")
        self.assertRefused(self.fx.make_release(), "secret pattern")

    def test_a_secret_under_an_excluded_path_is_not_shipped_so_not_refused(self) -> None:
        """Control for the scan's excludes: /home is on /state, never in the image."""
        (self.fx.root / "home/pi/notes.txt").write_text(fx.FAKE_TSKEY + "\n")
        self.assertEqual(self.fx.make_release().returncode, 0)

    def test_a_root_without_the_update_installers_tools_refuses(self) -> None:
        (self.fx.root / "usr/bin/mcopy").unlink()
        self.assertRefused(self.fx.make_release(), "no mcopy (the update installer needs it")

    def test_a_root_without_the_boot_side_refuses(self) -> None:
        (self.fx.root / "usr/share/mpe/boot/cmdline.mpe").unlink()
        self.assertRefused(self.fx.make_release(), "no /usr/share/mpe/boot/cmdline.mpe")

    def test_an_enabled_firstboot_unit_refuses(self) -> None:
        sysd = self.fx.root / "etc/systemd/system"
        (sysd / "regenerate_ssh_host_keys.service").unlink()
        wants = sysd / "multi-user.target.wants"
        wants.mkdir(exist_ok=True)
        (wants / "regenerate_ssh_host_keys.service").symlink_to("/lib/systemd/system/regenerate_ssh_host_keys.service")
        self.assertRefused(self.fx.make_release(), "Pi OS first-boot unit enabled, not masked")

    # A real root carries public secret-shaped text: crypto test vectors and
    # cloud-init examples from Debian packages, this repo's own secret patterns.
    # The first real release (2026-12-15) was refused on 22 such files.
    def dpkg_file(self, rel: str, text: str, package: str = "python3-pycryptodome") -> Path:
        f = self.fx.root / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text)
        info = self.fx.root / "var/lib/dpkg/info"
        info.mkdir(parents=True, exist_ok=True)
        md5 = hashlib.md5(text.encode()).hexdigest()
        with open(info / f"{package}:arm64.md5sums", "a") as m:
            m.write(f"{md5}  {rel}\n")
        self.dpkg_list(rel, package)
        return f

    def dpkg_list(self, rel: str, package: str = "python3-pycryptodome") -> None:
        """The package's file list names REL (so the allowlist accounts for it)."""
        info = self.fx.root / "var/lib/dpkg/info"
        info.mkdir(parents=True, exist_ok=True)
        with open(info / f"{package}:arm64.list", "a") as m:
            m.write(f"/{rel}\n")

    def set_git_sha(self, sha: str) -> None:
        rj = self.fx.root / "usr/lib/mpe/release.json"
        d = json.loads(rj.read_text())
        d["git_sha"] = sha
        rj.write_text(json.dumps(d))

    def test_a_test_vector_identical_to_its_package_passes_and_is_listed(self) -> None:
        rel = "usr/lib/python3/dist-packages/Cryptodome/SelfTest/test_rsa.py"
        self.dpkg_file(rel, 'KEY = """' + fx.FAKE_PRIVATE_KEY + 'abc"""\n')
        p = self.fx.make_release()
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn(f"{rel}: public: secret-shaped text, identical to its Debian package", p.stdout)

    def test_a_package_file_changed_after_install_refuses(self) -> None:
        rel = "usr/share/doc/cloud-init/examples/cloud-config.txt"
        f = self.dpkg_file(rel, "# example\n" + fx.FAKE_PRIVATE_KEY)
        f.write_text("# example\n" + fx.FAKE_PRIVATE_KEY + "the device's real key\n")
        self.assertRefused(self.fx.make_release(), f"{rel}: secret pattern")

    def test_a_package_path_with_no_md5sums_entry_refuses(self) -> None:
        """Control: the path alone proves nothing; only the recorded bytes do."""
        f = self.fx.root / "usr/lib/python3/dist-packages/Cryptodome/leak.py"
        f.parent.mkdir(parents=True)
        f.write_text(fx.FAKE_PRIVATE_KEY)
        self.dpkg_list("usr/lib/python3/dist-packages/Cryptodome/leak.py")
        self.assertRefused(self.fx.make_release(), "Cryptodome/leak.py: secret pattern")

    def test_repo_code_identical_to_the_sealed_commit_passes(self) -> None:
        head = subprocess.run(["git", "-C", str(fx.REPO), "rev-parse", "HEAD"],
                              capture_output=True, text=True, check=True).stdout.strip()
        rel = "scripts/lib/secret-patterns.sh"
        blob = subprocess.run(["git", "-C", str(fx.REPO), "show", f"{head}:{rel}"],
                              capture_output=True, check=True).stdout
        self.assertIn(b"PRIVATE KEY", blob)  # it does carry the pattern
        dest = self.fx.root / "opt/mpe/MPE-Module" / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(blob)
        self.set_git_sha(head)
        # The commit is this repository's, so the base image pin is read here too.
        pin = subprocess.run(["git", "-C", str(fx.REPO), "show", f"{head}:config/platform/base-image.pi5"],
                             capture_output=True, text=True)
        if pin.returncode != 0:
            self.skipTest("HEAD has no config/platform/base-image.pi5 (commit it first)")
        self.fx.set_release(base_image_sha256=mpe_release.read_base_pin(pin.stdout)["sha256"])
        here = {"MPE_RELEASE_PIN_REPO": str(fx.REPO)}
        p = self.fx.make_release(env=here)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn(f"opt/mpe/MPE-Module/{rel}: public: secret-shaped text, identical to", p.stdout)
        # Control: one byte added and it is no longer the public file.
        shutil.rmtree(self.fx.out)
        dest.write_bytes(blob + b"#\n")
        self.assertRefused(self.fx.make_release(env=here), f"opt/mpe/MPE-Module/{rel}: secret pattern")

    def test_repo_code_with_an_unknown_commit_refuses(self) -> None:
        """The fixture's git_sha (its pin repository's) is not in this repo: nothing can be cleared."""
        dest = self.fx.root / "opt/mpe/MPE-Module/scripts/lib/secret-patterns.sh"
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes((fx.REPO / "scripts/lib/secret-patterns.sh").read_bytes())
        p = self.fx.make_release()
        self.assertRefused(p, "secret-patterns.sh: secret pattern")
        self.assertIn("is not in", p.stderr)

    def test_a_denylisted_string_in_a_package_file_still_refuses(self) -> None:
        rel = "usr/share/doc/foo/README"
        self.dpkg_file(rel, fx.FAKE_PRIVATE_KEY + "host = Private-Bench-Host\n", "foo")
        deny = Path(self._tmp.name) / "deny.txt"
        deny.write_text("private-bench-host\n")
        self.assertRefused(self.fx.make_release("--denylist", str(deny)), f"{rel}: denylisted string")

    def test_a_denylisted_string_refuses(self) -> None:
        (self.fx.root / "opt/mpe/MPE-Module/x.cfg").write_text("host = Private-Bench-Host\n")
        deny = Path(self._tmp.name) / "deny.txt"
        deny.write_text("# private names\nprivate-bench-host\n")
        self.assertRefused(self.fx.make_release("--denylist", str(deny)), "denylisted string")

    def test_a_denylist_inside_the_repo_is_refused(self) -> None:
        self.assertRefused(self.fx.make_release("--denylist", str(fx.REPO / "README.md")),
                           "inside the public repo")

    def test_the_2gib_guard_trips(self) -> None:
        proc = self.fx.make_release(env={"MPE_RELEASE_MAX_BYTES": "20000"})
        self.assertRefused(proc, "asset limit: nothing written")

    def test_an_unsealed_root_refuses(self) -> None:
        (self.fx.root / "opt/mpe/MPE-Module/.git").mkdir()
        (self.fx.root / "usr/bin/gcc").write_text("")
        proc = self.fx.make_release()
        self.assertRefused(proc, "still has .git")
        self.assertIn("toolchain still installed: /usr/bin/gcc", proc.stderr)

    def test_no_release_json_refuses(self) -> None:
        (self.fx.root / "usr/lib/mpe/release.json").unlink()
        self.assertRefused(self.fx.make_release(), "run scripts/image/seal-appliance.sh")

    def test_surge_source_at_another_commit_refuses(self) -> None:
        (self.fx.surge / "extra.txt").write_text("x\n")
        git = ["git", "-C", str(self.fx.surge), "-c", "user.name=t", "-c", "user.email=t@example.invalid"]
        fx.run(git + ["add", "-A"])
        fx.run(git + ["commit", "-q", "-m", "later"])
        self.assertRefused(self.fx.make_release(), "the image was built from")

    def test_surge_source_with_local_changes_refuses(self) -> None:
        (self.fx.surge / "README.md").write_text("edited\n")
        self.assertRefused(self.fx.make_release(), "local changes")

    # ---- the build device's credentials (Raspberry Pi Imager, cloud-init)

    def assertCredentialRefused(self, *names: str) -> subprocess.CompletedProcess:
        proc = self.fx.make_release()
        self.assertRefused(proc, "build device credential")
        for name in names:
            self.assertIn(name, proc.stderr)
        for secret in (fx.FAKE_HASH, fx.FAKE_PSK):
            self.assertNotIn(secret, proc.stdout + proc.stderr, "a refusal names files, never their contents")
        return proc

    def test_the_imager_seed_on_the_boot_partition_refuses(self) -> None:
        b = self.fx.boot
        (b / "user-data").write_text(fx.imager_user_data())
        (b / "network-config").write_text(fx.imager_network_config())
        (b / "meta-data").write_text("instance-id: rpi-imager-1\n")
        (b / "USERCONF.TXT").write_text(f"pi:{fx.FAKE_HASH}\n")  # FAT: any case
        (b / "firstrun.sh").write_text(f"#!/bin/sh\necho '{fx.FAKE_PSK}'\n")
        (b / "wpa_supplicant.conf").write_text(f'network={{\n psk="{fx.FAKE_PSK}"\n}}\n')
        (b / "ssh").write_text("")
        (b / "ssh.txt").write_text("")
        self.assertCredentialRefused(*(f"{b}/{n}: first-boot seed" for n in (
            "user-data", "network-config", "meta-data", "USERCONF.TXT", "firstrun.sh",
            "wpa_supplicant.conf", "ssh", "ssh.txt")))

    def test_cloud_init_state_refuses(self) -> None:
        f = self.fx.root / "var/lib/cloud/instances/rpi-imager-1/user-data.txt"
        f.parent.mkdir(parents=True)
        f.write_text(fx.imager_user_data())
        self.assertCredentialRefused("/var/lib/cloud/instances: cloud-init state")

    def test_a_netplan_file_refuses(self) -> None:
        (self.fx.root / "etc/netplan/50-cloud-init.yaml").write_text(fx.imager_network_config())
        self.assertCredentialRefused("/etc/netplan/50-cloud-init.yaml: netplan file")

    def test_cloud_init_logs_refuse(self) -> None:
        for name in ("cloud-init.log", "cloud-init-output.log"):
            (self.fx.root / "var/log" / name).write_text("set password for pi\n")
        self.assertCredentialRefused("/var/log/cloud-init.log: cloud-init log",
                                     "/var/log/cloud-init-output.log: cloud-init log")

    def test_a_cloud_config_with_a_credential_key_refuses(self) -> None:
        (self.fx.root / "etc/cloud/cloud.cfg.d/99_imager.cfg").write_text(
            f"chpasswd:\n  expire: false\npassword: {fx.FAKE_PSK}\n")
        self.assertCredentialRefused("/etc/cloud/cloud.cfg.d/99_imager.cfg: cloud-config with a credential key")

    def test_a_wpa_supplicant_file_in_the_root_refuses(self) -> None:
        f = self.fx.root / "etc/wpa_supplicant/wpa_supplicant.conf"
        f.parent.mkdir(parents=True)
        f.write_text(f'network={{\n psk="{fx.FAKE_PSK}"\n}}\n')
        self.assertCredentialRefused("/etc/wpa_supplicant/wpa_supplicant.conf: Wi-Fi config")

    def test_an_unlocked_password_refuses(self) -> None:
        cases = {
            "a hash": ("etc/shadow", f"pi:{fx.FAKE_HASH}:20000:0:99999:7:::\n",
                       "/etc/shadow: 'pi' has a password hash"),
            "usermod -L keeps the hash": ("etc/shadow", f"root:!{fx.FAKE_HASH}:20000:0:99999:7:::\n",
                                          "/etc/shadow: 'root' has a password hash"),
            "an empty password": ("etc/shadow", "pi::20000:0:99999:7:::\n",
                                  "/etc/shadow: 'pi' has an empty password"),
            "the backup copy": ("etc/shadow-", f"pi:{fx.FAKE_HASH}:19000:0:99999:7:::\n",
                                "/etc/shadow-: 'pi' has a password hash"),
            "a group password": ("etc/gshadow", f"sudo:{fx.FAKE_HASH}::pi\n",
                                 "/etc/gshadow: 'sudo' has a password hash"),
        }
        for why, (rel, line, msg) in cases.items():
            with self.subTest(why):
                f = self.fx.root / rel
                before = f.read_text() if f.exists() else None
                f.write_text(fx.LOCKED_SHADOW + line)
                try:
                    self.assertCredentialRefused(msg)
                finally:
                    f.unlink()
                    if before is not None:
                        f.write_text(before)

    def test_cloud_init_installed_and_not_disabled_refuses(self) -> None:
        (self.fx.root / "etc/cloud/cloud-init.disabled").unlink()
        self.assertCredentialRefused("/etc/cloud/cloud-init.disabled missing")


@unittest.skipIf(MISSING, SKIP_WHY)
class AllowlistGuard(unittest.TestCase):
    """Every path in the root comes from the base image, a package, the build or
    config/image/ (spec offline-image-build, acceptance 4)."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.fx = fx.Fixture(Path(self._tmp.name))
        self.addCleanup(self.fx.close)

    #: The fixture's bind-target contents, logs and caches, excluded as make-release.sh
    #: excludes them from the squashfs (and so from the guard).
    EXCLUDES = [x for d in ("etc/mpe", "var/lib/mpe", "home/*", "var/log", "var/cache/apt")
                for x in ("--exclude", f"{d}/*", "--exclude", f"{d}/.*")]

    def guard(self, *extra: str, generated: Path | None = None) -> subprocess.CompletedProcess:
        return fx.run([sys.executable, str(fx.MPE_RELEASE), "allowlist", "--root", str(self.fx.root),
                       "--base-list", str(self.fx.base_list),
                       "--allowed-paths", str(fx.REPO / "config/image/allowed-paths.txt"),
                       "--allowed-generated", str(generated or fx.REPO / "config/image/allowed-generated.txt"),
                       "--units-from", str(fx.REPO / "config"), *self.EXCLUDES, *extra], check=False)

    def test_control_the_clean_root_passes(self) -> None:
        p = self.guard()
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertEqual(p.stdout, "")

    def test_an_extra_file_fails_and_stops_the_release(self) -> None:
        f = self.fx.root / "var/lib/foo/state"
        f.parent.mkdir(parents=True)
        f.write_text("left by a running service\n")
        p = self.guard()
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        self.assertIn("/var/lib/foo/state (file): not from the base image, a package, the build or the allowlist",
                      p.stdout)
        self.assertIn("/var/lib/foo (directory): not from the base image", p.stdout)
        r = self.fx.make_release()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("/var/lib/foo/state (file): not from the base image", r.stderr)
        self.assertIn("REFUSED — paths in", r.stderr)
        self.assertFalse(self.fx.out.exists() and any(not n.name.startswith(".") for n in self.fx.out.iterdir()))

    def test_an_extra_empty_directory_fails(self) -> None:
        d = self.fx.root / "var/lib/bluetooth/02:00:00:00:00:01"
        d.mkdir(parents=True)
        p = self.guard()
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        self.assertIn("/var/lib/bluetooth/02:00:00:00:00:01 (directory): not from the base image, a package, "
                      "the build or the allowlist", p.stdout)

    def test_an_extra_symlink_fails(self) -> None:
        (self.fx.root / "etc/systemd/system/multi-user.target.wants/stray.service").symlink_to(
            "/usr/lib/systemd/system/stray.service")
        p = self.guard()
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        self.assertIn("/etc/systemd/system/multi-user.target.wants/stray.service (symlink)", p.stdout)

    def test_a_packaged_path_and_its_directories_pass(self) -> None:
        f = self.fx.root / "usr/share/foo/data/x.txt"
        f.parent.mkdir(parents=True)
        f.write_text("x\n")
        self.assertEqual(self.guard().returncode, 1, "positive control: unlisted, it fails")
        (self.fx.root / "var/lib/dpkg/info/foo:arm64.list").write_text("/usr/share/foo/data/x.txt\n")
        p = self.guard()
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)

    def test_our_unit_and_its_wants_link_pass_by_name_only(self) -> None:
        sysd = self.fx.root / "etc/systemd/system"
        (sysd / "mpe-jackd.service").write_text("[Unit]\n")
        (sysd / "multi-user.target.wants/mpe-jackd.service").symlink_to("/etc/systemd/system/mpe-jackd.service")
        self.assertEqual(self.guard().returncode, 0, self.guard().stdout)
        (sysd / "mpe-jackd2.service").write_text("[Unit]\n")
        self.assertIn("/etc/systemd/system/mpe-jackd2.service (file)", self.guard().stdout)

    def test_a_generated_path_passes_by_its_glob(self) -> None:
        f = self.fx.root / "usr/lib/python3/dist-packages/foo/__pycache__/x.cpython-313.pyc"
        f.parent.mkdir(parents=True)
        f.write_bytes(b"\0")
        p = self.guard()
        self.assertEqual(p.returncode, 1, "positive control: its directories are not accounted for")
        self.assertNotIn("__pycache__/x.cpython-313.pyc", p.stdout)

    def test_a_glob_without_a_reason_is_refused(self) -> None:
        gen = Path(self._tmp.name) / "allowed-generated.txt"
        gen.write_text("# header\netc/ld.so.cache  # ldconfig\nvar/lib/foo/**\n")
        p = self.guard(generated=gen)
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        self.assertIn("'var/lib/foo/**' has no reason", p.stderr)
        gen.write_text("var/lib/foo/**  #   \n")
        self.assertIn("has no reason", self.guard(generated=gen).stderr)

    def test_the_repo_lists_parse_and_every_glob_has_a_reason(self) -> None:
        globs = mpe_release.read_allowed_generated(fx.REPO / "config/image/allowed-generated.txt")
        self.assertGreater(len(globs), 10)
        exact = mpe_release.read_allowed_paths(fx.REPO / "config/image/allowed-paths.txt")
        self.assertIn("etc/cloud/cloud-init.disabled", exact)

    def test_glob_semantics(self) -> None:
        g = mpe_release.Glob("var/lib/dpkg/**")
        self.assertTrue(g.match("var/lib/dpkg"))
        self.assertTrue(g.match("var/lib/dpkg/info/x.list"))
        self.assertFalse(g.match("var/lib/dpkgx"))
        one = mpe_release.Glob("etc/ssl/certs/*")
        self.assertTrue(one.match("etc/ssl/certs/.hidden"))
        self.assertFalse(one.match("etc/ssl/certs/a/b"), "* stays in one component")
        mid = mpe_release.Glob("**/__pycache__/**")
        self.assertTrue(mid.match("__pycache__/x.pyc"))
        self.assertTrue(mid.match("a/b/__pycache__"))
        self.assertFalse(mid.match("a/b/pycache/x"))

    def test_base_list_records_files_symlinks_and_directories(self) -> None:
        lines = self.fx.base_list.read_text().splitlines()
        for rel in ("etc", "etc/fstab", "var/lib/cloud", "etc/systemd/system/multi-user.target.wants"):
            self.assertIn(rel, lines)
        self.assertNotIn("opt/mpe", lines, "the base list is taken before the build")


@unittest.skipIf(MISSING, SKIP_WHY)
class ReleaseIdentity(unittest.TestCase):
    """A root not built offline from the pinned image never becomes a release
    (spec offline-image-build, acceptance 5)."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.fx = fx.Fixture(Path(self._tmp.name))
        self.addCleanup(self.fx.close)

    def assertRefused(self, proc: subprocess.CompletedProcess, why: str) -> None:
        self.assertNotEqual(proc.returncode, 0, proc.stdout)
        self.assertIn("REFUSED", proc.stderr)
        self.assertIn(why, proc.stdout + proc.stderr)
        left = [p.name for p in self.fx.out.iterdir() if not p.name.startswith(".")] if self.fx.out.exists() else []
        self.assertEqual(left, [])

    def test_control_the_fixture_identity_passes(self) -> None:
        p = self.fx.make_release()
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn("built offline from base image", p.stdout)

    def test_a_device_build_is_refused(self) -> None:
        self.fx.set_release(built_by="device")
        self.assertRefused(self.fx.make_release(), "built_by is 'device', not 'offline'")

    def test_a_root_without_built_by_is_refused(self) -> None:
        rj = self.fx.root / "usr/lib/mpe/release.json"
        d = json.loads(rj.read_text())
        del d["built_by"]
        rj.write_text(json.dumps(d))
        self.assertRefused(self.fx.make_release(), "built_by is None, not 'offline'")

    def test_a_base_sha_that_is_not_the_pin_is_refused(self) -> None:
        self.fx.set_release(base_image_sha256="0" * 64)
        self.assertRefused(self.fx.make_release(), "does not match config/platform/base-image.pi5 at")

    def test_the_pin_is_read_at_the_release_commit_not_the_working_tree(self) -> None:
        """A later commit that moves the pin does not bless an old root."""
        pin = self.fx.pins / "config/platform/base-image.pi5"
        pin.write_text(f"url=https://example.invalid/x.img.xz\nsha256={'1' * 64}\n")
        self.fx.set_release(base_image_sha256="1" * 64)
        self.assertRefused(self.fx.make_release(), "does not match config/platform/base-image.pi5 at")

    def test_a_commit_without_a_pin_is_refused(self) -> None:
        self.fx.set_release(git_sha="b" * 40)
        self.assertRefused(self.fx.make_release(), "base image pin: cannot read config/platform/base-image.pi5")

    def test_a_package_list_that_does_not_match_its_hash_is_refused(self) -> None:
        with open(self.fx.root / "usr/lib/mpe/packages.txt", "a") as f:
            f.write("extra\tarm64\t1\tii\n")
        self.assertRefused(self.fx.make_release(), "release.json package_list_sha256 is")

    def test_a_package_list_that_is_not_the_roots_database_is_refused(self) -> None:
        pl = self.fx.root / "usr/lib/mpe/packages.txt"
        text = pl.read_text().replace("bash\tarm64\t5.2.37-1", "bash\tarm64\t5.2.37-9")
        pl.write_text(text)
        self.fx.set_release(package_list_sha256=hashlib.sha256(text.encode()).hexdigest())
        self.assertRefused(self.fx.make_release(), "does not match the root's dpkg database")

    def test_the_base_pin_format(self) -> None:
        pin = mpe_release.read_base_pin((fx.REPO / "config/platform/base-image.pi5").read_text())
        self.assertRegex(pin["sha256"], "^[0-9a-f]{64}$")
        self.assertTrue(pin["url"].startswith("https://downloads.raspberrypi.com/"))
        for bad in ("url=https://x\n", "sha256=" + "a" * 64 + "\n", "url=http://x\nsha256=" + "a" * 64,
                    "url=https://x\nsha256=" + "A" * 64, "url=https://x\nurl=https://y\nsha256=" + "a" * 64):
            with self.subTest(bad):
                with self.assertRaises(mpe_release.ReleaseError):
                    mpe_release.read_base_pin(bad)


@unittest.skipIf(MISSING, SKIP_WHY)
class UnsignedPartsAndSignRelease(unittest.TestCase):
    """CI makes the parts unsigned (--no-sign); the laptop checks, signs and packs
    them (sign-release.sh). Built once per test: the parts are tampered with."""

    CHUNK = 4096

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.fx = fx.Fixture(Path(self._tmp.name))
        self.addCleanup(self.fx.close)
        self.parts = Path(self._tmp.name) / "parts"
        self.env = {"MPE_RELEASE_CHUNK_BYTES": str(self.CHUNK)}
        self.proc = self.fx.make_release(sign=False, out=self.parts, env=self.env)
        self.assertEqual(self.proc.returncode, 0, self.proc.stdout + self.proc.stderr)
        self.v = fx.VERSION

    def part(self, name: str) -> Path:
        return self.parts / f"mpe-{self.v}.{name}"

    def test_no_sign_writes_the_parts_and_no_container_or_signature(self) -> None:
        names = sorted(p.name for p in self.parts.iterdir())
        self.assertEqual(names, sorted(f"mpe-{self.v}.{n}" for n in (
            "system.squashfs", "boot.tar", "manifest.json", "surge-source.tar.gz", "SOURCES.md",
            "packages.txt", "base-files.txt")))
        self.assertNotIn(".mpeu", " ".join(names))
        self.assertNotIn(".sig", " ".join(names))
        self.assertIn("unsigned", self.proc.stdout)
        m = json.loads(self.part("manifest.json").read_text())
        self.assertEqual({s["name"] for s in m["sources"]},
                         {f"mpe-{self.v}.{n}" for n in ("surge-source.tar.gz", "SOURCES.md", "packages.txt",
                                                        "base-files.txt")})
        self.assertEqual(self.part("packages.txt").read_bytes(),
                         (self.fx.root / "usr/lib/mpe/packages.txt").read_bytes())

    def test_no_sign_with_a_key_is_refused(self) -> None:
        p = self.fx.make_release("--key", self.fx.key, sign=False, out=Path(self._tmp.name) / "o2")
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("--key and --no-sign together", p.stderr)

    def test_sign_release_packs_a_container_that_verifies(self) -> None:
        p = self.fx.sign_release(self.parts)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn("NOTE: no --attest-repo", p.stdout)
        self.assertIn("allowlist: every path accounted for", p.stdout)
        mpeu = self.part("mpeu")
        m = mpe_release.verify(mpeu)
        self.assertEqual((m["version"], m["build"]), (fx.VERSION, fx.BUILD))
        with tarfile.open(mpeu, "r:") as t:
            self.assertEqual([i.name for i in t.getmembers()], list(mpe_release.MEMBERS))
            inner = t.extractfile("manifest.json").read()
            sig = t.extractfile("manifest.json.sig").read()
            squash = t.extractfile("system.squashfs").read()
        self.assertEqual(inner, self.part("manifest.json").read_bytes())
        self.assertEqual(sig, self.part("manifest.json.sig").read_bytes())
        self.assertEqual(squash, self.part("system.squashfs").read_bytes())
        ring = fx.export_keyring(self.fx.gnupg, Path(self._tmp.name) / "ring.gpg")
        v = subprocess.run(["gpgv", "--keyring", str(ring), str(self.part("manifest.json.sig")),
                            str(self.part("manifest.json"))], capture_output=True, text=True)
        self.assertEqual(v.returncode, 0, v.stderr)
        again = self.fx.sign_release(self.parts)
        self.assertNotEqual(again.returncode, 0)
        self.assertIn("already signed", again.stderr)

    def assertSignRefused(self, proc: subprocess.CompletedProcess, why: str) -> None:
        self.assertNotEqual(proc.returncode, 0, proc.stdout)
        self.assertIn("sign-release: REFUSED", proc.stderr)
        self.assertIn(why, proc.stdout + proc.stderr)
        self.assertFalse(self.part("mpeu").exists())
        self.assertFalse(self.part("manifest.json.sig").exists())
        self.assertEqual([p.name for p in self.parts.iterdir() if p.name.startswith(".sign-release")], [])

    def test_a_tampered_squashfs_is_refused(self) -> None:
        f = self.part("system.squashfs")
        data = bytearray(f.read_bytes())
        data[len(data) // 2] ^= 0xFF
        f.write_bytes(bytes(data))
        self.assertSignRefused(self.fx.sign_release(self.parts), "system.squashfs: chunk ")

    def test_a_tampered_source_is_refused(self) -> None:
        with open(self.part("base-files.txt"), "a") as f:
            f.write("var/lib/foo/state\n")
        self.assertSignRefused(self.fx.sign_release(self.parts), "base-files.txt: does not match the manifest")

    def test_a_truncated_boot_tar_is_refused(self) -> None:
        f = self.part("boot.tar")
        f.write_bytes(f.read_bytes()[:-512])
        self.assertSignRefused(self.fx.sign_release(self.parts), "boot.tar: size")

    def test_the_laptop_denylist_runs_on_the_unpacked_image(self) -> None:
        """CI never sees the denylist; the laptop's pass is what catches it."""
        (self.fx.root / "opt/mpe/MPE-Module/x.cfg").write_text("host = Private-Bench-Host\n")
        parts = Path(self._tmp.name) / "parts2"
        self.assertEqual(self.fx.make_release(sign=False, out=parts).returncode, 0)
        deny = Path(self._tmp.name) / "deny.txt"
        deny.write_text("private-bench-host\n")
        p = self.fx.sign_release(parts, "--denylist", str(deny))
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("opt/mpe/MPE-Module/x.cfg: denylisted string", p.stdout)
        self.assertFalse((parts / f"mpe-{self.v}.mpeu").exists())

    def test_the_identity_is_checked_again_on_the_laptop(self) -> None:
        """The laptop reads the pin from its own repository at the release's commit."""
        other = Path(self._tmp.name) / "other-pins"
        fx.make_pin_repo(other, "2" * 64)
        p = self.fx.sign_release(self.parts, env={"MPE_RELEASE_PIN_REPO": str(other)})
        self.assertSignRefused(p, "base image pin: cannot read config/platform/base-image.pi5")

    def fake_gh(self, rc: int) -> dict:
        bindir = Path(self._tmp.name) / "fakebin"
        bindir.mkdir(exist_ok=True)
        log = Path(self._tmp.name) / "gh.log"
        gh = bindir / "gh"
        gh.write_text(f'#!/bin/sh\necho "$*" >>"{log}"\nexit {rc}\n')
        gh.chmod(0o755)
        self.gh_log = log
        return {"PATH": f"{bindir}:{os.environ['PATH']}"}

    def test_attestation_is_verified_for_every_part(self) -> None:
        p = self.fx.sign_release(self.parts, "--attest-repo", "owner/repo", env=self.fake_gh(0))
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        calls = self.gh_log.read_text().splitlines()
        self.assertEqual(len(calls), 7, calls)
        self.assertTrue(all(c.startswith("attestation verify ") and c.endswith("--repo owner/repo")
                            for c in calls), calls)

    def test_a_part_without_an_attestation_is_refused(self) -> None:
        p = self.fx.sign_release(self.parts, "--attest-repo", "owner/repo", env=self.fake_gh(1))
        self.assertSignRefused(p, "has no valid build attestation from owner/repo")


class SealReleaseIdentity(unittest.TestCase):
    """The seal records how the root was built (release.json built_by and
    base_image_sha256) and, after the purge, the package list."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        r = self.root = Path(self._tmp.name) / "sys"
        repo = r / "home/pi/MPE-Module"
        (repo / "scripts").mkdir(parents=True)
        (repo / "requirements.txt").write_text("python-osc>=1.9\n")
        git = ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.invalid"]
        subprocess.run(["git", "init", "-q", str(repo)], check=True)
        subprocess.run(git + ["add", "-A"], check=True)
        subprocess.run(git + ["commit", "-q", "-m", "x"], check=True)
        cli = r / "home/pi/surge/build/surge_xt_products/surge-xt-cli"
        cli.parent.mkdir(parents=True)
        cli.write_text("#!/bin/sh\necho 'Surge XT CLI 1.3.4.253f8d86'\n")
        cli.chmod(0o755)
        (r / "etc/mpe").mkdir(parents=True)
        (r / "etc/mpe/mpe.env").write_text("MPE_PI_USER=pi\nMPE_HOME=/home/pi\n")
        make_build_device(r)

    def run_seal(self, *args: str, env: dict | None = None) -> subprocess.CompletedProcess:
        e = {k: v for k, v in os.environ.items() if k not in ("MPE_OFFLINE_BUILD", "MPE_BASE_IMAGE_SHA256")}
        e.update({"MPE_SEAL_ROOT": str(self.root), "MPE_PI_USER": "pi", **(env or {})})
        platform = ["--platform", "pi5"] if e.get("MPE_OFFLINE_BUILD") == "1" else []
        return subprocess.run(["bash", str(SEAL), "--dry-run", "--skip-initramfs", "--version", "2026.12.14",
                               "--build", "7", *platform, *args], capture_output=True, text=True, env=e)

    def test_the_default_build_number_has_seconds(self) -> None:
        # Two CI runs started in the same minute got the same build (2026-12-15),
        # and the trial matches slots and results by build.
        e = {k: v for k, v in os.environ.items() if k not in ("MPE_OFFLINE_BUILD", "MPE_BASE_IMAGE_SHA256")}
        e.update({"MPE_SEAL_ROOT": str(self.root), "MPE_PI_USER": "pi"})
        p = subprocess.run(["bash", str(SEAL), "--dry-run", "--skip-initramfs", "--version", "2026.12.14"],
                           capture_output=True, text=True, env=e)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        m = re.search(r'"build": (\d+)', p.stdout)
        self.assertIsNotNone(m, p.stdout)
        self.assertRegex(m.group(1), r"^20\d{12}$")

    def test_a_device_build_records_device_and_no_base_image(self) -> None:
        p = self.run_seal()
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn('"built_by": "device"', p.stdout)
        self.assertIn('"base_image_sha256": ""', p.stdout)
        self.assertIn("would write /usr/lib/mpe/packages.txt (dpkg-query)", p.stdout)

    def test_an_offline_build_records_offline_and_the_base_image(self) -> None:
        sha = "c" * 64
        p = self.run_seal("--base-image-sha256", sha, env={"MPE_OFFLINE_BUILD": "1"})
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn('"built_by": "offline"', p.stdout)
        self.assertIn(f'"base_image_sha256": "{sha}"', p.stdout)
        p = self.run_seal(env={"MPE_OFFLINE_BUILD": "1", "MPE_BASE_IMAGE_SHA256": sha})
        self.assertIn(f'"base_image_sha256": "{sha}"', p.stdout, "the environment carries it too")

    def test_an_offline_build_without_a_base_image_sha_is_refused(self) -> None:
        p = self.run_seal(env={"MPE_OFFLINE_BUILD": "1"})
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("an offline build needs --base-image-sha256", p.stderr)
        p = self.run_seal("--base-image-sha256", "abc", env={"MPE_OFFLINE_BUILD": "1"})
        self.assertNotEqual(p.returncode, 0)

    def test_a_device_build_with_a_base_image_sha_is_refused(self) -> None:
        p = self.run_seal("--base-image-sha256", "c" * 64)
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("--base-image-sha256 is for offline builds", p.stderr)

    @unittest.skipIf(shutil.which("dpkg-query") is None, "needs dpkg-query")
    def test_the_package_list_and_its_hash_go_into_release_json(self) -> None:
        sysroot = Path(self._tmp.name) / "pk"
        (sysroot / "usr/lib/mpe").mkdir(parents=True)
        (sysroot / "var/lib/dpkg").mkdir(parents=True)
        (sysroot / "var/lib/dpkg/status").write_text(fx._status(fx.BASE_PACKAGES))
        (sysroot / "usr/lib/mpe/release.json").write_text(json.dumps({"version": "x", "package_list_sha256": ""}))
        p = subprocess.run(["bash", "-c", 'source "$1"; DRY=false; seal_record_packages "$2"', "_",
                            str(SEAL), str(sysroot)], capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        text = (sysroot / "usr/lib/mpe/packages.txt").read_text()
        self.assertEqual(text, mpe_release.package_list(sysroot))
        self.assertIn("bash\tarm64\t5.2.37-1\tii", text)
        d = json.loads((sysroot / "usr/lib/mpe/release.json").read_text())
        self.assertEqual(d["package_list_sha256"], hashlib.sha256(text.encode()).hexdigest())
        self.assertEqual(d["version"], "x")


class SealTemplateTests(unittest.TestCase):
    """seal_seed_template, sourced: what the factory /state is made of."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.sys = Path(self._tmp.name) / "sys"
        self.dest = Path(self._tmp.name) / "template"
        h = self.sys / "home/pi"

        def w(rel: str, text: str = "x\n") -> None:
            p = self.sys / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text)

        w("home/pi/.patch_browser_favorites.json", "{}\n")
        w("home/pi/.local/share/Surge XT/SurgeXTUserDefaults.xml", "<x/>\n")
        w("home/pi/Documents/Surge XT/Patches/mine.fxp", "private patch\n")
        w("home/pi/.ssh/id_ed25519", fx.FAKE_PRIVATE_KEY)
        w("home/pi/.ssh/authorized_keys", "ssh-ed25519 AAAA owner\n")
        w("home/pi/.bash_history", "secret command\n")
        w("home/pi/.gitconfig", "[user]\nname = someone\n")
        w("home/pi/MPE-Library/assets/x", "private library\n")
        w("home/pi/src/sooperlooper-1.7.9/README", "src\n")
        w("home/pi/.local/lib/python3.13/site-packages/x.py", "user pip\n")
        w("home/pi/.mpe_clock_abc.json", "{}\n")
        w("home/pi/.cache/thing", "cache\n")
        w("home/pi/.mpe/state/logs/shutdown-trace.jsonl", '{"event": "build device shutdown"}\n')
        w("home/pi/.mpe/state/other.json", "{}\n")
        (h / "MPE-Module").symlink_to("/opt/mpe/MPE-Module")
        w("etc/mpe/mpe.env", "MPE_PI_USER=pi\n")
        w("etc/mpe/mpe.env.pre-library.1700000000", "MPE_MODULE_REPO=/home/pi/MPE-Module\n")
        w("etc/NetworkManager/system-connections/home.nmconnection", "psk=secret\n")
        w("var/lib/tailscale/tailscaled.state", "{}\n")
        w("var/lib/mpe/first-boot.stamp", "done\n")
        w("var/lib/mpe/other", "keep\n")
        w("etc/machine-id", "0123456789abcdef0123456789abcdef\n")
        w("etc/hostname", "private-host\n")
        w("etc/ssh/ssh_host_ed25519_key", fx.FAKE_PRIVATE_KEY)
        w("boot/firmware/mpe-device.txt", "# BEGIN dsi\ndtoverlay=x\n# END dsi\n")

    def seed(self) -> subprocess.CompletedProcess:
        return subprocess.run(
            ["bash", "-c", f'source "{SEAL}"; set +e; seal_seed_template "$1" "$2" pi mpe-generic',
             "_", str(self.sys), str(self.dest)], capture_output=True, text=True)

    def test_template_layout_and_exclusions(self) -> None:
        p = self.seed()
        self.assertEqual(p.returncode, 0, p.stderr)
        d = self.dest
        for keep in ("home/pi/.patch_browser_favorites.json",
                     "home/pi/.local/share/Surge XT/SurgeXTUserDefaults.xml",
                     "etc/mpe/mpe.env", "var/lib/mpe/other", "boot/mpe-device.txt",
                     "home/pi/.mpe/state/other.json"):
            self.assertTrue((d / keep).is_file(), keep)
        self.assertTrue((d / "home/pi/MPE-Module").is_symlink())
        self.assertTrue((d / "home/pi/Documents/Surge XT/Patches").is_dir())
        for gone in ("home/pi/.ssh", "home/pi/.bash_history", "home/pi/.gitconfig", "home/pi/MPE-Library",
                     "home/pi/src", "home/pi/.local/lib", "home/pi/.mpe_clock_abc.json", "home/pi/.cache",
                     "home/pi/Documents/Surge XT/Patches/mine.fxp", "var/lib/mpe/first-boot.stamp",
                     "etc/mpe/mpe.env.pre-library.1700000000",
                     "home/pi/.mpe/state/logs/shutdown-trace.jsonl"):
            self.assertFalse((d / gone).exists(), gone)
        self.assertTrue((d / "home/pi/.mpe/state/logs").is_dir(), "the log directory stays, empty")
        for empty in ("etc/NetworkManager/system-connections", "var/lib/tailscale", "etc/ssh"):
            self.assertEqual(list((d / empty).iterdir()), [], empty)
        self.assertEqual((d / "etc/machine-id").read_text(), "")
        self.assertEqual((d / "etc/hostname").read_text(), "mpe-generic\n")

    def test_firstboot_units_masked_and_bind_targets_made(self) -> None:
        wants = self.sys / "etc/systemd/system/multi-user.target.wants"
        wants.mkdir(parents=True)
        (wants / "regenerate_ssh_host_keys.service").symlink_to("/lib/systemd/system/x.service")
        shutil.rmtree(self.sys / "var/lib/tailscale")
        p = subprocess.run(["bash", "-c", f'source "{SEAL}"; set +e; seal_mask_firstboot "$1" && '
                            'seal_mount_points "$1" pi', "_", str(self.sys)], capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, p.stderr)
        for unit in mpe_release.FIRSTBOOT_UNITS:
            self.assertEqual(os.readlink(self.sys / "etc/systemd/system" / unit), "/dev/null", unit)
        self.assertFalse((wants / "regenerate_ssh_host_keys.service").is_symlink())
        for d in ("var/lib/tailscale", "var/lib/systemd/timesync", "etc/mpe", "home/pi"):
            self.assertTrue((self.sys / d).is_dir(), d)

    def test_zram_writeback_timer_is_masked_as_on_a_provisioned_card(self) -> None:
        """The image has no swap, so rpi-swap's writeback timer failed hours after
        boot (2026-12-17). The hygiene script masks it on a card; the seal must too."""
        hygiene = (fx.REPO / "scripts" / "apply-appliance-hygiene.sh").read_text(encoding="utf-8")
        self.assertIn("rpi-zram-writeback.timer", hygiene)
        self.assertIn("rpi-zram-writeback.timer", mpe_release.FIRSTBOOT_UNITS)
        p = subprocess.run(["bash", "-c", f'source "{SEAL}"; set +e; seal_mask_firstboot "$1"', "_",
                            str(self.sys)], capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(os.readlink(self.sys / "etc/systemd/system/rpi-zram-writeback.timer"),
                         "/dev/null")

    def test_machine_id_commit_is_masked_because_machine_id_is_a_bind(self) -> None:
        """/etc/machine-id is bound from /state, so systemd-machine-id-commit
        (ConditionPathIsMountPoint=/etc/machine-id) ran and failed at every boot of
        the first flashed image (2026-12-15). The seal masks it."""
        plan = subprocess.run(["bash", "-c", f'grep -rho "etc/machine-id" "{fx.REPO}/config/initramfs"'],
                              capture_output=True, text=True).stdout
        self.assertIn("etc/machine-id", plan)  # the bind this depends on
        self.assertIn("systemd-machine-id-commit.service", mpe_release.FIRSTBOOT_UNITS)
        p = subprocess.run(["bash", "-c", f'source "{SEAL}"; set +e; seal_mask_firstboot "$1"', "_",
                            str(self.sys)], capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(os.readlink(self.sys / "etc/systemd/system/systemd-machine-id-commit.service"),
                         "/dev/null")

    def test_the_template_passes_the_release_leak_scan(self) -> None:
        """The scan that make-release runs finds nothing in a seeded template, and
        finds the key the seeding left out when it is put back (negative control)."""
        self.assertEqual(self.seed().returncode, 0)
        sys_regex = subprocess.run(["bash", "-c", f'source "{fx.REPO}/scripts/lib/secret-patterns.sh"; '
                                    'printf %s "$MPE_SECRET_REGEX"'], capture_output=True, text=True).stdout
        self.assertEqual(mpe_release.scan_tree(self.dest, sys_regex, [], []), ([], []))
        (self.dest / "home/pi/leak").write_text(fx.FAKE_PRIVATE_KEY)
        found, _errors = mpe_release.scan_tree(self.dest, sys_regex, [], [])
        self.assertEqual(found, ["home/pi/leak: secret pattern"])


def make_build_device(sysroot: Path) -> None:
    """A build device as Raspberry Pi Imager and cloud-init left it, in miniature."""
    def w(rel: str, text: str = "x\n", mode: int = 0o644) -> None:
        p = sysroot / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
        p.chmod(mode)

    bf = "boot/firmware"
    w(f"{bf}/user-data", fx.imager_user_data())
    w(f"{bf}/network-config", fx.imager_network_config())
    w(f"{bf}/meta-data", "instance-id: rpi-imager-1\n")
    w(f"{bf}/userconf.txt", f"pi:{fx.FAKE_HASH}\n")
    w(f"{bf}/firstrun.sh", "#!/bin/sh\n")
    w(f"{bf}/wpa_supplicant.conf", f'psk="{fx.FAKE_PSK}"\n')
    w(f"{bf}/ssh", "")
    w(f"{bf}/kernel_2712.img", "kernel\n")
    w(f"{bf}/config.txt", "[all]\n")
    w(f"{bf}/cmdline.txt", "console=tty1 root=PARTUUID=1-02\n")
    w("var/lib/cloud/instances/rpi-imager-1/user-data.txt", fx.imager_user_data())
    w("var/lib/cloud/seed/nocloud/user-data", fx.imager_user_data())
    w("var/lib/cloud/data/status.json", "{}\n")
    w("etc/netplan/50-cloud-init.yaml", fx.imager_network_config())
    w("var/log/cloud-init.log", "log\n")
    w("var/log/cloud-init-output.log", "log\n")
    w("var/log/syslog", "other log\n")
    w("etc/cloud/cloud.cfg", "users:\n  - default\nsystem_info:\n  default_user:\n    lock_passwd: true\n")
    w("etc/cloud/cloud.cfg.d/05_logging.cfg", "_log:\n  - level: info\n")
    w("etc/cloud/cloud.cfg.d/99_imager.cfg", "ssh_authorized_keys:\n  - ssh-ed25519 AAAAfake\n")
    w("etc/wpa_supplicant/wpa_supplicant.conf", f'psk="{fx.FAKE_PSK}"\n')
    w("usr/bin/cloud-init", "#!fake\n", 0o755)
    w("etc/shadow", f"root:{fx.FAKE_HASH}:20000:0:99999:7:::\n"
                    f"pi:{fx.FAKE_HASH}:20000:0:99999:7:::\n"
                    "daemon:*:20000:0:99999:7:::\n"
                    "nobody:!:20000::::::\n"
                    "guest::20000:0:99999:7:::\n"
                    f"old:!{fx.FAKE_HASH}:20000:0:99999:7:::\n", 0o640)
    w("etc/shadow-", f"pi:{fx.FAKE_HASH}:19000:0:99999:7:::\n", 0o600)
    w("etc/sudoers.d/90-cloud-init-users", "# Created by cloud-init\npi ALL=(ALL) NOPASSWD:ALL\n", 0o440)
    # Runtime state the build device wrote while it ran.
    w("var/lib/NetworkManager/internal-0000-wlan0.lease", "ADDRESS=192.0.2.10\n")
    w("var/lib/NetworkManager/seen-bssids", "[seen-bssids]\n0000=02:00:00:00:00:01,\n")
    w("var/lib/NetworkManager/timestamps", "[timestamps]\n")
    w("var/lib/bluetooth/02:00:00:00:00:02/settings", "[General]\n")
    w("var/lib/systemd/random-seed", "seed\n", 0o600)
    w("var/lib/systemd/rfkill/platform-soc:bluetooth", "0\n")
    w("var/lib/systemd/backlight/platform-i2c:backlight", "255\n")
    w("var/lib/systemd/timers/stamp-fstrim.timer", "")
    w("var/swap", "\0" * 64, 0o600)


class SealPurgeTests(unittest.TestCase):
    """Step 10 purges every -dev package, except one whose purge would remove a
    package installed by name. On trixie python3-numpy depends on python3-numpy-dev,
    so the first sealed image (2026-12-15) lost numpy and python3-pygame: no touch UI."""

    # What `apt-get -s purge PKG` removes, per package, on the fake system.
    REMOVES = {
        "python3-numpy-dev": ["python3-numpy-dev", "python3-numpy", "python3-pygame"],
        "libasound2-dev": ["libasound2-dev"],
        "libfoo-dev": ["libfoo-dev"],
        "gcc": ["gcc"],
    }
    MANUAL = ["python3-pygame", "jackd2", "gcc", "libasound2-dev", "cmake"]

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        d = Path(self._tmp.name)
        table = d / "removes.txt"
        table.write_text("".join(f"{k} {' '.join(v)}\n" for k, v in self.REMOVES.items()))
        self.apt_get = d / "apt-get"
        self.apt_get.write_text(
            "#!/bin/bash\n"
            '[ "$1" = -s ] && [ "$2" = purge ] || exit 2\n'
            "shift 2\n"
            f'for p in "$@"; do grep "^$p " "{table}" | cut -d" " -f2- | tr " " "\\n"; done '
            "| sort -u | sed 's/^/Purg /'\n")
        self.apt_mark = d / "apt-mark"
        self.apt_mark.write_text("#!/bin/sh\n" + "".join(f"echo {p}\n" for p in self.MANUAL))
        self.apt_get.chmod(0o755)
        self.apt_mark.chmod(0o755)
        self.env = {**os.environ, "SEAL_APT_GET": str(self.apt_get), "SEAL_APT_MARK": str(self.apt_mark)}

    def sh(self, script: str, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run(["bash", "-c", f'source "{SEAL}"; set +e; {script}', "_", *args],
                              capture_output=True, text=True, env=self.env)

    def test_protected_is_the_manual_list_less_toolchain_and_dev(self) -> None:
        p = self.sh("seal_protected_packages")
        self.assertEqual(p.stdout.split(), ["python3-pygame", "jackd2"])

    def test_a_dev_package_that_takes_a_named_package_is_kept(self) -> None:
        p = self.sh('f=$(mktemp); seal_protected_packages >"$f"; seal_dev_purge_list "$f" "$@"',
                    "libasound2-dev", "python3-numpy-dev", "libfoo-dev")
        self.assertEqual(p.stdout.split(), ["libasound2-dev", "libfoo-dev"])
        self.assertIn("keeping python3-numpy-dev: purging it would remove python3-pygame", p.stderr)

    def test_control_with_nothing_protected_every_dev_package_goes(self) -> None:
        p = self.sh(': >/dev/null; f=$(mktemp); seal_dev_purge_list "$f" "$@"',
                    "libasound2-dev", "python3-numpy-dev")
        self.assertEqual(p.stdout.split(), ["libasound2-dev", "python3-numpy-dev"])

    def test_the_step_keeps_numpy_dev_in_the_real_purge_command(self) -> None:
        """The step's own logic, not only the helper: the purge line it builds."""
        body = SEAL.read_text()
        step = body.split('_step 10 "')[1].split('_step 11 "')[0]
        self.assertIn('seal_dev_purge_list "$protected" "${dev_pkgs[@]}"', step)
        self.assertIn('dev_pkgs=("${safe[@]}")', step)
        self.assertLess(step.index('dev_pkgs=("${safe[@]}")'), step.index("apt-get purge -y"))


class SealCredentialTests(unittest.TestCase):
    """seal_strip_credentials, sourced, on a fake build device."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.sys = Path(self._tmp.name) / "sys"
        make_build_device(self.sys)

    def strip(self) -> subprocess.CompletedProcess:
        return subprocess.run(["bash", "-c", f'source "{SEAL}"; set +e; seal_strip_credentials "$1" pi',
                               "_", str(self.sys)], capture_output=True, text=True)

    def check(self) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, "-I", str(fx.MPE_RELEASE), "credentials", "--root", str(self.sys),
                               "--boot", str(self.sys / "boot/firmware")], capture_output=True, text=True)

    def test_the_release_check_sees_the_build_device_before(self) -> None:
        """Control: the unsealed device fails the check make-release runs."""
        p = self.check()
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        self.assertIn("user-data: first-boot seed", p.stdout)
        self.assertIn("/etc/shadow: 'pi' has a password hash", p.stdout)
        self.assertIn("/etc/cloud/cloud-init.disabled missing", p.stdout)

    def test_strip_removes_the_seed_state_netplan_and_logs(self) -> None:
        p = self.strip()
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        s = self.sys
        for gone in ("boot/firmware/user-data", "boot/firmware/network-config", "boot/firmware/meta-data",
                     "boot/firmware/userconf.txt", "boot/firmware/firstrun.sh",
                     "boot/firmware/wpa_supplicant.conf", "boot/firmware/ssh",
                     "etc/netplan/50-cloud-init.yaml", "var/log/cloud-init.log",
                     "var/log/cloud-init-output.log", "etc/cloud/cloud.cfg.d/99_imager.cfg",
                     "etc/wpa_supplicant/wpa_supplicant.conf"):
            self.assertFalse((s / gone).exists(), gone)
        self.assertEqual(list((s / "var/lib/cloud").iterdir()), [], "cloud-init state emptied")
        for keep in ("boot/firmware/kernel_2712.img", "boot/firmware/config.txt", "boot/firmware/cmdline.txt",
                     "var/log/syslog", "etc/cloud/cloud.cfg", "etc/cloud/cloud.cfg.d/05_logging.cfg"):
            self.assertTrue((s / keep).is_file(), keep)
        self.assertTrue((s / "etc/netplan").is_dir())

    def test_the_release_check_sees_the_runtime_state(self) -> None:
        """2026-12-15: a release built from a sealed stick carried the build device's
        DHCP lease, the access point it had seen, its Bluetooth address, its
        random seed and its swap file."""
        p = self.check()
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        for line in ("/var/lib/NetworkManager/seen-bssids: NetworkManager runtime state",
                     "/var/lib/NetworkManager/internal-0000-wlan0.lease: NetworkManager runtime state",
                     "/var/lib/bluetooth/02:00:00:00:00:02: Bluetooth adapter state",
                     "/var/lib/systemd/random-seed: systemd random seed",
                     "/var/lib/systemd/rfkill/platform-soc:bluetooth: per-device systemd state",
                     "/var/swap: the build device's swap file"):
            self.assertIn(line, p.stdout)

    def test_strip_removes_the_runtime_state_and_keeps_its_directories(self) -> None:
        p = self.strip()
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        s = self.sys
        for gone in ("var/swap", "var/lib/systemd/random-seed"):
            self.assertFalse((s / gone).exists(), gone)
        for emptied in ("var/lib/NetworkManager", "var/lib/bluetooth", "var/lib/systemd/rfkill",
                        "var/lib/systemd/backlight"):
            self.assertTrue((s / emptied).is_dir(), emptied)
            self.assertEqual(list((s / emptied).iterdir()), [], emptied)
        self.assertTrue((s / "var/lib/systemd/timers/stamp-fstrim.timer").is_file())

    def test_strip_locks_every_password_and_keeps_the_accounts(self) -> None:
        mode = (self.sys / "etc/shadow").stat().st_mode & 0o7777
        p = self.strip()
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertEqual((self.sys / "etc/shadow").read_text(),
                         "root:*:20000:0:99999:7:::\n"
                         "pi:*:20000:0:99999:7:::\n"
                         "daemon:*:20000:0:99999:7:::\n"
                         "nobody:!:20000::::::\n"
                         "guest:*:20000:0:99999:7:::\n"
                         "old:*:20000:0:99999:7:::\n")
        self.assertEqual((self.sys / "etc/shadow-").read_text(), "pi:*:19000:0:99999:7:::\n")
        self.assertEqual((self.sys / "etc/shadow").stat().st_mode & 0o7777, mode)
        self.assertIn("password locked: /etc/shadow: pi", p.stdout)
        self.assertNotIn(fx.FAKE_HASH, p.stdout + p.stderr)

    def test_strip_disables_cloud_init_and_passes_the_release_check(self) -> None:
        p = self.strip()
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertTrue((self.sys / "etc/cloud/cloud-init.disabled").is_file())
        self.assertNotIn("WARN", p.stdout)
        c = self.check()
        self.assertEqual((c.returncode, c.stdout), (0, ""), c.stderr)

    def test_without_a_nopasswd_rule_it_warns(self) -> None:
        (self.sys / "etc/sudoers.d/90-cloud-init-users").unlink()
        p = self.strip()
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("WARN: no 'pi ... NOPASSWD: ALL' sudoers rule", p.stdout)


class SealDryRun(unittest.TestCase):
    """--dry-run against a fake system prints every step and changes nothing."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        r = self.root = Path(self._tmp.name) / "sys"
        repo = r / "home/pi/MPE-Module"
        (repo / "scripts").mkdir(parents=True)
        (repo / "requirements.txt").write_text("python-rtmidi>=1\npython-osc>=1.9\n")
        git = ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.invalid"]
        subprocess.run(["git", "init", "-q", str(repo)], check=True)
        subprocess.run(git + ["add", "-A"], check=True)
        subprocess.run(git + ["commit", "-q", "-m", "x"], check=True)
        cli = r / "home/pi/surge/build/surge_xt_products/surge-xt-cli"
        cli.parent.mkdir(parents=True)
        cli.write_text("#!/bin/sh\necho 'Surge XT CLI 1.3.4.253f8d86'\n")
        cli.chmod(0o755)
        (r / "etc/mpe").mkdir(parents=True)
        (r / "etc/mpe/mpe.env").write_text("MPE_PI_USER=pi\nMPE_HOME=/home/pi\n")
        make_build_device(r)

    def snapshot(self) -> dict[str, bytes]:
        return {str(p.relative_to(self.root)): (p.read_bytes() if p.is_file() else b"")
                for p in sorted(self.root.rglob("*"))}

    def run_seal(self, *args: str) -> subprocess.CompletedProcess:
        env = {**os.environ, "MPE_SEAL_ROOT": str(self.root), "MPE_PI_USER": "pi"}
        return subprocess.run(["bash", str(SEAL), *args], capture_output=True, text=True, env=env)

    def test_dry_run_prints_the_plan_and_touches_nothing(self) -> None:
        before = self.snapshot()
        p = self.run_seal("--dry-run", "--skip-initramfs", "--version", "2026.12.14", "--build", "7")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertEqual(self.snapshot(), before)
        for n in range(1, 17):
            self.assertIn(f"[{n}/16]", p.stdout)
        for action in ("would: mv", "/opt/mpe/MPE-Module", "would: pip3 install --break-system-packages",
                       "would: env DEBIAN_FRONTEND=noninteractive apt-get purge -y build-essential",
                       "would write", "/usr/lib/mpe/release.json", '"build": 7',
                       "would: systemctl poweroff"):
            self.assertIn(action, p.stdout)
        self.assertNotIn("python-rtmidi", p.stdout.split("[5/16]")[0].split("[4/16]")[1])
        step13 = p.stdout.split("[13/16]")[1].split("[14/16]")[0]
        for action in (f"would: rm -rf -- {self.root}/boot/firmware/user-data",
                       f"would: rm -rf -- {self.root}/var/lib/cloud/instances",
                       f"would: rm -rf -- {self.root}/etc/netplan/50-cloud-init.yaml",
                       "would lock password: /etc/shadow: pi", "would lock password: /etc/shadow-: pi",
                       "would write /etc/cloud/cloud-init.disabled"):
            self.assertIn(action, step13)
        self.assertNotIn(fx.FAKE_HASH, p.stdout + p.stderr)

    def test_without_the_boot_side_it_refuses(self) -> None:
        p = self.run_seal("--dry-run")
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("install-initramfs.sh", p.stderr)

    def test_a_dirty_checkout_refuses(self) -> None:
        (self.root / "home/pi/MPE-Module/stray.txt").write_text("x\n")
        p = self.run_seal("--dry-run", "--skip-initramfs")
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("uncommitted or untracked", p.stderr)

    def test_a_real_run_needs_yes_and_root(self) -> None:
        p = self.run_seal("--skip-initramfs")
        self.assertNotEqual(p.returncode, 0)
        self.assertRegex(p.stderr, "run as root|pass --yes")


class SharedValuesTests(unittest.TestCase):
    """mpe_release.py is the contract's one copy in code (docs/IMAGE-LAYOUT.md)."""

    def test_layout_matches_the_contract(self) -> None:
        got = [(p["number"], p["label"], p["offset"] // mpe_release.MiB, p["size"] // mpe_release.MiB)
               for p in mpe_release.layout()]
        self.assertEqual(got, [(1, "mpe-autoboot", 4, 64), (2, "mpe-boot-a", 68, 256),
                               (3, "mpe-boot-b", 324, 256), (4, "mpe-system-a", 580, 4096),
                               (5, "mpe-system-b", 4676, 4096), (6, "mpe-state", 8772, 512)])
        doc = (fx.REPO / "docs" / "IMAGE-LAYOUT.md").read_text()
        self.assertIn("4, 68, 324, 580, 4676 and 8772 MiB", doc)

    def test_autoboot_is_512_bytes_both_ways(self) -> None:
        for default, tryboot in ((2, 3), (3, 2)):
            data = mpe_release.autoboot_txt(default, tryboot)
            self.assertEqual(len(data), 512)
            self.assertTrue(data.startswith(
                f"[all]\ntryboot_a_b=1\nboot_partition={default}\n[tryboot]\nboot_partition={tryboot}\n".encode()))
            self.assertTrue(data.endswith(b"\n"))
            self.assertTrue(all(line.startswith(b"#") for line in data.split(b"\n")[5:-1]))

    def test_cmdline_template_and_slot_lines(self) -> None:
        tpl = mpe_release.cmdline_template(
            "console=tty1 root=PARTUUID=x-02 rootfstype=ext4 init=/usr/lib/raspberrypi-sys-mods/firstboot "
            "systemd.run=/boot/firstrun.sh systemd.unit=kernel-command-line.target rootwait mpe.slot=b boot=x\n")
        self.assertEqual(tpl, "console=tty1 rootwait irqaffinity=0,1 threadirqs video=HDMI-A-1:d video=HDMI-A-2:d")
        line = mpe_release.slot_cmdline(tpl, "b", "usbcore.autosuspend=-1\n")
        self.assertTrue(line.endswith(" boot=mpe mpe.slot=b mpe.system=PARTLABEL=mpe-system-b "
                                      "mpe.boot=PARTLABEL=mpe-boot-b usbcore.autosuspend=-1\n"))
        with self.assertRaises(mpe_release.ReleaseError):
            mpe_release.cmdline_template("irqaffinity=2,3 quiet")
        with self.assertRaises(mpe_release.ReleaseError):
            mpe_release.slot_cmdline("quiet boot=mpe", "a")

    def test_required_tokens_replace_the_devices_own(self) -> None:
        tpl = mpe_release.cmdline_template("console=tty1 panic=0 rootwait", ["panic=10"])
        self.assertEqual(tpl.split().count("panic=10"), 1)
        self.assertNotIn("panic=0", tpl.split())
        with self.assertRaises(mpe_release.ReleaseError):
            mpe_release.cmdline_template("quiet", ["init=/bin/sh"])

    def test_image_keeps_the_console_off_the_panel(self) -> None:
        """The repo's own cmdline.mpe carries the fbcon= token that
        apply-dsi-cmdline.sh sets, and it wins over an older map:0."""
        repo = Path(__file__).resolve().parent.parent
        dsi = (repo / "scripts/apply-dsi-cmdline.sh").read_text(encoding="utf-8")
        wanted = re.findall(r'^add_token "(fbcon=[^"]+)"', dsi, re.M)
        self.assertEqual(len(wanted), 1)
        with tempfile.TemporaryDirectory() as tmp:
            device = Path(tmp) / "cmdline.txt"
            device.write_text("console=tty1 fbcon=map:0 rootwait\n", encoding="utf-8")
            out = subprocess.run(
                [sys.executable, "-I", str(repo / "scripts/image/mpe_release.py"), "cmdline-template",
                 "--require", str(repo / "config/boot-mpe/cmdline.mpe"), str(device)],
                check=True, capture_output=True, text=True).stdout
        self.assertEqual([t for t in out.split() if t.startswith("fbcon=")], wanted)

    def test_cmdline_extra_cannot_redirect_the_boot(self) -> None:
        """A later boot= overrides boot=mpe and the initramfs panics: the extra
        file's boot=, root=, init= and mpe.* tokens are dropped."""
        line = mpe_release.slot_cmdline(
            "console=tty1 panic=10", "a",
            "usbcore.autosuspend=-1 boot=local root=/dev/sda2 init=/bin/sh mpe.slot=b mpe.system=/dev/x\n")
        tokens = line.split()
        self.assertEqual([t for t in tokens if t.startswith("boot=")], ["boot=mpe"])
        self.assertEqual([t for t in tokens if t.startswith("mpe.slot=")], ["mpe.slot=a"])
        self.assertEqual([t for t in tokens if t.startswith("mpe.system=")],
                         ["mpe.system=PARTLABEL=mpe-system-a"])
        self.assertFalse([t for t in tokens if t.startswith(("root=", "init="))])
        self.assertIn("usbcore.autosuspend=-1", tokens)

    def test_config_txt_puts_the_boot_lines_before_the_device_include(self) -> None:
        got = mpe_release.config_txt("arm_64bit=1\ndtparam=watchdog=off\n[all]\ninclude mpe-device.txt\n",
                                     ["[all]", "dtparam=watchdog=on"])
        self.assertEqual(got, "arm_64bit=1\ndtparam=watchdog=off\n[all]\ndtparam=watchdog=on\n"
                              "[all]\ninclude mpe-device.txt\n")
        with self.assertRaises(mpe_release.ReleaseError):
            mpe_release.config_txt("arm_64bit=1\n", ["dtparam=watchdog=on"])

    def test_surge_provenance_json_survives_a_version_with_spaces(self) -> None:
        """release.json's surge block: the version and sha256 used to read "unknown"."""
        with tempfile.TemporaryDirectory() as tmp:
            cli = Path(tmp) / "surge-xt-cli"
            cli.write_text("#!/bin/sh\necho 'Surge XT CLI 1.3.4.253f8d86'\n")
            cli.chmod(0o755)
            p = subprocess.run(["bash", "-c", 'source "$1"; mpe_surge_provenance_json "$2"', "_",
                                str(fx.REPO / "scripts/lib/surge-build-provenance.sh"), str(cli)],
                               capture_output=True, text=True)
            self.assertEqual(p.stderr, "")
            got = json.loads(p.stdout)
            self.assertEqual(got["surge_version"], "Surge XT CLI 1.3.4.253f8d86")
            self.assertEqual(got["surge_commit"], "253f8d86")
            self.assertEqual(got["surge_sha256"], hashlib.sha256(cli.read_bytes()).hexdigest())

    def test_boot_credential_files_any_case_top_level_only(self) -> None:
        """The list make-release drops from boot.tar and the flash image refuses."""
        with tempfile.TemporaryDirectory() as tmp:
            b = Path(tmp)
            for name in ("User-Data", "network-config", "SSH", "config.txt", "kernel_2712.img"):
                (b / name).write_text("x\n")
            (b / "overlays").mkdir()
            (b / "overlays/user-data").write_text("not the seed\n")
            self.assertEqual([p.name for p in mpe_release.boot_credential_files(b)],
                             ["SSH", "User-Data", "network-config"])

    def test_secret_regex_is_shared_with_the_capture(self) -> None:
        capture = (fx.REPO / "scripts/provision/capture-external-state.sh").read_text()
        release = (fx.REPO / "scripts/image/make-release.sh").read_text()
        for text in (capture, release):
            self.assertIn("secret-patterns.sh", text)
            self.assertIn('"$MPE_SECRET_REGEX"', text)



class SealRealRootTests(unittest.TestCase):
    """On a real seal MPE_SEAL_ROOT is unset, so R is empty. Every test sets it,
    so a ${R:?} guard passes the suite and aborts the real run (step 14,
    2026-12-14, after step 13 had already stripped the login)."""

    def test_no_null_guard_on_the_root_prefix(self) -> None:
        text = (Path(__file__).resolve().parents[1] / "scripts" / "image" / "seal-appliance.sh").read_text()
        self.assertIn('R="${MPE_SEAL_ROOT:-}"', text, "positive control: R defaults to empty")
        bad = [ln.strip() for ln in text.splitlines() if "${R:?" in ln or "${R?" in ln]
        self.assertEqual(bad, [], "R is empty on a real seal; guard the path after it instead")


if __name__ == "__main__":
    unittest.main()
