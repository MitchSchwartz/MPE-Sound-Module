"""The release public keys on the image (offline-image-build, task 4.0).

config/image/keys/ holds the release public keys as binary .gpg exports. The build
(build-image.sh) and the seal (seal-appliance.sh) install them to
/usr/share/mpe/keys/, which the update check and installer read first.
sign-release.sh --channel prints the publish command for that channel.
Never a private key here.
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import image_release_fixture as fx  # noqa: E402

sys.path.insert(0, str(fx.REPO / "scripts" / "update"))
import mpe_update  # noqa: E402

REPO = fx.REPO
KEYS = REPO / "config/image/keys"
BUILD = REPO / "scripts/image/build-image.sh"
SEAL = REPO / "scripts/image/seal-appliance.sh"
SIGN = REPO / "scripts/image/sign-release.sh"
#: The two release public keys (main, backup). Public information.
FINGERPRINTS = {"763DF4648D2833DF38B2B05E9B190395BAC1D568",
                "1C573F87D8073A2D4372EEC515BAB6DC1A92DB2B"}
MISSING = fx.missing_tools("gpg", "gpgv")
SKIP_WHY = f"needs {', '.join(MISSING)}"


def bash(script: Path, body: str, **env: str) -> subprocess.CompletedProcess:
    return subprocess.run(["bash", "-c", f'source "{script}"\n{body}'], capture_output=True, text=True,
                          env={**os.environ, **env}, timeout=60)


def gpg(*args: str) -> str:
    return subprocess.run(["gpg", "--batch", *args], capture_output=True, text=True, check=True).stdout


@unittest.skipIf(MISSING, SKIP_WHY)
class CommittedKeys(unittest.TestCase):
    def files(self) -> list[Path]:
        return sorted(p for p in KEYS.iterdir() if p.is_file()) if KEYS.is_dir() else []

    def test_exactly_the_two_release_keys(self) -> None:
        files = self.files()
        self.assertEqual([p.suffix for p in files], [".gpg"] * 2, [p.name for p in files])
        fprs = set()
        for f in files:
            colons = gpg("--show-keys", "--with-colons", str(f)).splitlines()
            pubs = [ln for ln in colons if ln.startswith("pub:")]
            self.assertEqual(len(pubs), 1, f.name)
            fprs.add(next(ln.split(":")[9] for ln in colons if ln.startswith("fpr:")))
        self.assertEqual(fprs, FINGERPRINTS)

    def test_public_only_binary_and_no_email(self) -> None:
        for f in self.files():
            data = f.read_bytes()
            self.assertFalse(data.lstrip().startswith(b"-----BEGIN"), f"{f.name} is armored; export binary")
            colons = gpg("--show-keys", "--with-colons", str(f))
            self.assertNotIn("\nsec:", "\n" + colons)
            self.assertNotIn("\nssb:", "\n" + colons)
            packets = gpg("--list-packets", str(f))
            self.assertNotIn("secret key packet", packets)
            self.assertNotIn("secret sub key packet", packets)
            uids = [ln.split(":")[9] for ln in colons.splitlines() if ln.startswith("uid:")]
            self.assertTrue(uids)
            for u in uids:
                self.assertNotIn("@", u)
                self.assertNotIn("<", u)


class BuildInstallsKeys(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)

    def test_build_leaves_the_committed_keys_in_the_image(self) -> None:
        root = self.tmp / "root"
        root.mkdir()
        p = bash(BUILD, f'bi_install_keys "{root}"')
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(sorted(x.name for x in (root / "usr/share/mpe/keys").glob("*.gpg")),
                         sorted(x.name for x in KEYS.glob("*.gpg")))
        for k in KEYS.glob("*.gpg"):
            self.assertEqual((root / "usr/share/mpe/keys" / k.name).read_bytes(), k.read_bytes())
        self.assertTrue(list(KEYS.glob("*.gpg")), "no committed keys")

    def test_the_imager_step_installs_them(self) -> None:
        root = self.tmp / "root"
        (root / "etc/ssh/sshd_config.d").mkdir(parents=True)
        p = bash(BUILD, f'ROOT_MNT="{root}"; bi_chroot_root() {{ :; }}; bi_step_imager')
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(sorted(x.name for x in (root / "usr/share/mpe/keys").glob("*.gpg")),
                         sorted(x.name for x in KEYS.glob("*.gpg")))

    def test_build_refuses_with_no_keys(self) -> None:
        empty = self.tmp / "none"
        empty.mkdir()
        p = bash(BUILD, f'BI_KEYS_SRC="{empty}"; bi_install_keys "{self.tmp / "r"}"')
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("no release keys", p.stderr)

    def test_seal_installs_them_under_the_seal_root(self) -> None:
        root = self.tmp / "sealroot"
        root.mkdir()
        p = bash(SEAL, f'R="{root}"; seal_install_keys "{KEYS}"')
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(sorted(x.name for x in (root / "usr/share/mpe/keys").glob("*.gpg")),
                         sorted(x.name for x in KEYS.glob("*.gpg")))

    def test_seal_refuses_with_no_keys(self) -> None:
        empty = self.tmp / "none"
        empty.mkdir()
        p = bash(SEAL, f'R="{self.tmp / "r"}"; set +e; (seal_install_keys "{empty}")')
        self.assertIn("no release keys", p.stderr)

    def test_seal_step_calls_it(self) -> None:
        text = SEAL.read_text()
        self.assertIn('seal_install_keys "$repo/config/image/keys"', text)

    def test_keys_are_not_in_the_allowlist_guard_scope(self) -> None:
        # usr/share/mpe/** is build-owned, so the keys need no allowed-paths line.
        sys.path.insert(0, str(REPO / "scripts/image"))
        import mpe_release
        self.assertIn("usr/share/mpe/**", mpe_release.BUILD_OWNED)


@unittest.skipIf(MISSING, SKIP_WHY)
class ImageKeyringVerifies(unittest.TestCase):
    def test_a_manifest_signed_by_a_throwaway_key_verifies_against_the_image_keyring(self) -> None:
        with tempfile.TemporaryDirectory() as t:
            tmp = Path(t)
            home = tmp / "gnupg"
            fx.make_gpg_home(home, "Throwaway")
            self.addCleanup(fx.kill_gpg_agent, home)
            src = tmp / "keys-src"
            src.mkdir()
            (src / "throwaway.gpg").write_bytes(
                subprocess.run(["gpg", "--homedir", str(home), "--batch", "--export"],
                               capture_output=True, check=True).stdout)
            root = tmp / "root"
            root.mkdir()
            self.assertEqual(bash(BUILD, f'BI_KEYS_SRC="{src}"; bi_install_keys "{root}"').returncode, 0)
            manifest = b'{"version": "2026.12.16"}\n'
            (tmp / "m.json").write_bytes(manifest)
            subprocess.run(["gpg", "--homedir", str(home), "--batch", "--detach-sign", "--output",
                            str(tmp / "m.sig"), str(tmp / "m.json")], check=True, capture_output=True)
            work = tmp / "work"
            work.mkdir()
            got = mpe_update.check_signature(manifest, (tmp / "m.sig").read_bytes(),
                                             root / "usr/share/mpe/keys", tmp / "no-trusted", False, work)
            self.assertEqual(got, "release-key")
            work2 = tmp / "work2"
            work2.mkdir()
            with self.assertRaises(mpe_update.InstallError):
                mpe_update.check_signature(manifest + b" ", (tmp / "m.sig").read_bytes(),
                                           root / "usr/share/mpe/keys", tmp / "no-trusted", False, work2)


class SignReleaseChannel(unittest.TestCase):
    def run_sign(self, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run(["bash", str(SIGN), *args], capture_output=True, text=True, timeout=30)

    def test_channel_is_required(self) -> None:
        p = self.run_sign("/nonexistent", "--key", "X")
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("--channel beta|stable is required", p.stderr)

    def test_channel_must_be_beta_or_stable(self) -> None:
        p = self.run_sign("/nonexistent", "--key", "X", "--channel", "nightly")
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("--channel must be beta or stable", p.stderr)


@unittest.skipIf(fx.missing_tools("mksquashfs", "unsquashfs", "gpg", "gpgv", "git", "dpkg-query"), "needs the release tools")
class SignReleasePublishLine(unittest.TestCase):
    def publish_line(self, channel: str) -> str:
        with tempfile.TemporaryDirectory() as t:
            f = fx.Fixture(Path(t))
            self.addCleanup(f.close)
            parts = Path(t) / "parts"
            mk = f.make_release(sign=False, out=parts, env={"MPE_RELEASE_CHUNK_BYTES": "4096"})
            self.assertEqual(mk.returncode, 0, mk.stdout + mk.stderr)
            p = f.sign_release(parts, "--channel", channel)
            self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
            lines = p.stdout.splitlines()
            i = next(n for n, ln in enumerate(lines) if "gh release create" in ln)
            return " ".join(lines[i:]).replace("\\", " ")

    def test_beta_is_a_prerelease(self) -> None:
        line = self.publish_line("beta")
        self.assertIn("--prerelease", line)
        self.assertIn(".manifest.json ", line + " ")
        self.assertIn(".manifest.json.sig", line)

    def test_stable_is_a_normal_release(self) -> None:
        line = self.publish_line("stable")
        self.assertNotIn("--prerelease", line)
        self.assertIn(".manifest.json ", line)
        self.assertIn(".manifest.json.sig", line)


if __name__ == "__main__":
    unittest.main()
