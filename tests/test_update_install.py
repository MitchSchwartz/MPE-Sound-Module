"""Writing a release into the inactive slot: scripts/update/mpe_update.py install.

Regular files stand in for the partitions (--dev-dir), a local http.server that
honours Range requests stands in for the release host, and a throwaway gpg key
signs the manifest. Rootless. Skips with a reason when a tool is missing; CI
installs gnupg, mtools and dosfstools (.github/workflows/test.yml).
"""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import re
import signal
import subprocess
import sys
import tarfile
import tempfile
import threading
import unittest
import urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import image_release_fixture as fx  # noqa: E402

sys.path.insert(0, str(fx.REPO / "scripts" / "image"))
sys.path.insert(0, str(fx.REPO / "scripts" / "update"))
import mpe_release  # noqa: E402
import mpe_trial  # noqa: E402
import mpe_update  # noqa: E402

UPDATE = fx.REPO / "scripts" / "update" / "mpe_update.py"
TOOLS = ("gpg", "gpgv", "mkfs.vfat", "mcopy", "mdel", "mtype", "mdir", "mlabel")
MISSING = fx.missing_tools(*TOOLS)
SKIP_WHY = f"update install tests need {', '.join(MISSING)} (CI installs them)"
CHUNK = 64 * 1024
NCHUNKS = 7
SYSTEM_SIZE = (NCHUNKS - 1) * CHUNK + 1000  # the last chunk short: the padded write path
SYSTEM_PART = 1024 * 1024
BOOT_PART = 256 * 1024 * 1024
SENTINEL = b"\xee"
DEVICE_TXT = b"# BEGIN dsi\ndtoverlay=vc4-kms-dsi-7inch\n# END dsi\n"


def build_release(base: Path, gnupg: Path, key: str, seed: int, *, build: int = fx.BUILD,
                  sig: bytes | None = None, tamper: bool = False,
                  with_template: bool = True) -> tuple[Path, dict, bytes]:
    """An .mpeu with SYSTEM_SIZE bytes of fake squashfs, CHUNK-byte chunks.
    SIG replaces the signature; TAMPER edits the manifest after signing it."""
    base.mkdir(parents=True)
    system = hashlib.shake_256(seed.to_bytes(4, "big")).digest(SYSTEM_SIZE)
    sq = base / "system.squashfs"
    sq.write_bytes(system)
    boot_tar = base / "boot.tar"
    files = [("./config.txt", b"[all]\narm_64bit=1\n[all]\ninclude mpe-device.txt\n"),
             ("./kernel_2712.img", os.urandom(100_000)),
             ("./overlays/dwc2.dtbo", b"\xd0\x0d\xfe\xed" + os.urandom(500))]
    if with_template:
        files.append(("./cmdline.txt.in", b"console=tty1 rootwait quiet irqaffinity=0,1 threadirqs "
                                           b"video=HDMI-A-1:d video=HDMI-A-2:d"))
    with tarfile.open(boot_tar, "w") as t:
        for name, data in files:
            info = tarfile.TarInfo(name)
            info.size = len(data)
            t.addfile(info, io.BytesIO(data))
    release = {"version": fx.VERSION, "build": build, "git_sha": "c" * 40}
    with mock.patch.dict(os.environ, {"MPE_RELEASE_CHUNK_BYTES": str(CHUNK)}):
        manifest = mpe_release.build_manifest(
            release, [("system.squashfs", sq), ("boot.tar", boot_tar)], [], "test", None)
    man = base / "manifest.json"
    man.write_text(json.dumps(manifest, sort_keys=True) + "\n")
    sig_path = base / "manifest.json.sig"
    fx.run(["gpg", "--homedir", str(gnupg), "--batch", "--yes", "--local-user", key,
            "--detach-sign", "--output", str(sig_path), str(man)])
    if sig is not None:
        sig_path.write_bytes(sig)
    if tamper:
        man.write_text(man.read_text().replace('"summary": "test"', '"summary": "TEST"'))
    mpeu = base / "release.mpeu"
    mpe_release.pack(mpeu, [("system.squashfs", sq), ("boot.tar", boot_tar),
                            ("manifest.json", man), ("manifest.json.sig", sig_path)])
    return mpeu, manifest, system


class RangeServer:
    """Serves a directory over HTTP. With RANGES, Range requests get 206 and
    are logged; without, every GET gets the whole file (200). /moved/NAME
    redirects to /NAME, as GitHub's release URLs redirect to the asset host."""

    def __init__(self, root: Path, ranges: bool = True, fail_first: int = 0) -> None:
        self.log: list[tuple[int, int]] = []
        self.fail_left = fail_first
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802 (http.server's name)
                if self.path.startswith("/moved/"):
                    self.send_response(302)
                    self.send_header("Location", self.path[len("/moved"):])
                    self.end_headers()
                    return
                if outer.fail_left > 0:
                    outer.fail_left -= 1
                    self.send_error(503)
                    return
                path = root / self.path.lstrip("/")
                if not path.is_file():
                    self.send_error(404)
                    return
                data = path.read_bytes()
                m = re.fullmatch(r"bytes=(\d+)-(\d+)", self.headers.get("Range", ""))
                try:
                    if ranges and m:
                        start, end = int(m.group(1)), min(int(m.group(2)), len(data) - 1)
                        outer.log.append((start, end))
                        self.send_response(206)
                        self.send_header("Content-Range", f"bytes {start}-{end}/{len(data)}")
                        self.send_header("Content-Length", str(end - start + 1))
                        self.end_headers()
                        self.wfile.write(data[start:end + 1])
                    else:
                        self.send_response(200)
                        self.send_header("Content-Length", str(len(data)))
                        self.end_headers()
                        self.wfile.write(data)
                except (BrokenPipeError, ConnectionResetError):
                    pass

            def log_message(self, *args) -> None:
                pass

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def url(self, name: str) -> str:
        return f"http://127.0.0.1:{self.httpd.server_address[1]}/{name}"

    def system_chunks_served(self, manifest: dict) -> list[int]:
        entry = mpe_release.member_entry(manifest, "system.squashfs")
        return sorted((s - entry["offset"]) // CHUNK for s, _e in self.log
                      if entry["offset"] <= s < entry["offset"] + entry["size"])

    def close(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()


class Device:
    """A fake appliance: partitions as files, /proc/cmdline, /state, the keys."""

    def __init__(self, base: Path, keyring: Path, running: str = "a") -> None:
        self.base = base
        self.dev = base / "dev"
        self.dev.mkdir(parents=True)
        self.target = "b" if running == "a" else "a"
        self.boot = self.dev / f"mpe-boot-{self.target}"
        self.system = self.dev / f"mpe-system-{self.target}"
        with open(self.boot, "wb") as f:
            f.truncate(BOOT_PART)
        self.system.write_bytes(SENTINEL * SYSTEM_PART)
        self.cmdline = base / "cmdline"
        self.cmdline.write_text(f"console=tty1 boot=mpe mpe.slot={running} "
                                f"mpe.system=PARTLABEL=mpe-system-{running} quiet\n")
        self.keys = base / "keys"
        self.keys.mkdir()
        (self.keys / "release.gpg").write_bytes(keyring.read_bytes())
        self.state = base / "state"
        (self.state / "boot").mkdir(parents=True)
        (self.state / "boot" / "mpe-device.txt").write_bytes(DEVICE_TXT)
        (self.state / "boot" / "cmdline.extra").write_text("usbcore.autosuspend=-1 boot=bad\n")
        self.trusted = self.state / "mpe" / "update" / "trusted-keys"
        self.trusted.mkdir(parents=True)
        self.current_boot = base / "firmware"
        self.current_boot.mkdir()
        self.mounts = base / "mounts"
        self.mounts.write_text("proc /proc proc rw 0 0\n")

    def args(self, source: str, *extra: str) -> list[str]:
        return ["install", source, "--cmdline", str(self.cmdline), "--dev-dir", str(self.dev),
                "--keys-dir", str(self.keys), "--state-dir", str(self.state),
                "--current-boot", str(self.current_boot), "--mounts", str(self.mounts), *extra]

    def run(self, source: str, *extra: str) -> tuple[int, list[dict], str]:
        p = subprocess.run([sys.executable, str(UPDATE), *self.args(source, *extra)],
                           capture_output=True, text=True)
        return p.returncode, [json.loads(line) for line in p.stdout.splitlines()], p.stderr

    def fat(self, name: str) -> bytes | None:
        p = subprocess.run(["mtype", "-i", str(self.boot), f"::{name}"], capture_output=True,
                           env={**os.environ, "MTOOLS_SKIP_CHECK": "1"})
        return p.stdout if p.returncode == 0 else None

    def fat_names(self) -> list[str]:
        """Every path on the boot partition, in directory order."""
        p = subprocess.run(["mdir", "-b", "-/", "-i", str(self.boot), "::/"], capture_output=True,
                           text=True, env={**os.environ, "MTOOLS_SKIP_CHECK": "1"})
        return [ln.strip() for ln in p.stdout.splitlines() if ln.strip()]

    def marker(self) -> dict | None:
        raw = self.fat("mpe-slot.json")
        return json.loads(raw) if raw is not None else None

    def system_bytes(self) -> bytes:
        return self.system.read_bytes()[:SYSTEM_SIZE]

    def good_chunks(self, system: bytes) -> int:
        on = self.system_bytes()
        return sum(on[i:i + CHUNK] == system[i:i + CHUNK] for i in range(0, SYSTEM_SIZE, CHUNK))


def done(events: list[dict]) -> dict:
    return next(e for e in events if e["event"] == "done")


@unittest.skipIf(MISSING, SKIP_WHY)
class InstallTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        cls.base = Path(cls._tmp.name)
        cls.gnupg = cls.base / "gnupg"
        cls.key = fx.make_gpg_home(cls.gnupg)
        cls.keyring = fx.export_keyring(cls.gnupg, cls.base / "release.gpg")
        cls.other_gnupg = cls.base / "gnupg-other"
        cls.other_key = fx.make_gpg_home(cls.other_gnupg, "Someone Else")
        cls.other_keyring = fx.export_keyring(cls.other_gnupg, cls.base / "other.gpg")
        cls.rel_dir = cls.base / "releases"
        cls.mpeu1, cls.man1, cls.sys1 = build_release(cls.rel_dir / "v1", cls.gnupg, cls.key, 1)
        cls.mpeu2, cls.man2, cls.sys2 = build_release(cls.rel_dir / "v2", cls.gnupg, cls.key, 2,
                                                      build=fx.BUILD + 1)
        cls.server = RangeServer(cls.rel_dir)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.close()
        fx.kill_gpg_agent(cls.gnupg)
        fx.kill_gpg_agent(cls.other_gnupg)
        cls._tmp.cleanup()

    def setUp(self) -> None:
        self._case = tempfile.TemporaryDirectory()
        self.case = Path(self._case.name)
        self.server.log.clear()

    def tearDown(self) -> None:
        self._case.cleanup()

    def device(self, name: str = "dev", **kw) -> Device:
        return Device(self.case / name, self.keyring, **kw)

    def url(self, mpeu: Path) -> str:
        return self.server.url(str(mpeu.relative_to(self.rel_dir)))

    def assertInstalled(self, d: Device, manifest: dict, system: bytes) -> None:
        self.assertEqual(d.system_bytes(), system)
        marker = d.marker()
        self.assertIsNotNone(marker, "no mpe-slot.json after a successful install")
        self.assertEqual(marker, json.loads(mpe_release.slot_marker(d.target, manifest)))

    # ------------------------------------------------------------ the happy path

    def test_http_install_writes_slot_b_with_the_contract_boot_files(self) -> None:
        d = self.device()
        rc, events, err = d.run(self.url(self.mpeu1))
        self.assertEqual(rc, 0, err)
        self.assertInstalled(d, self.man1, self.sys1)
        self.assertEqual(done(events)["written"], NCHUNKS)
        self.assertEqual(self.server.system_chunks_served(self.man1), list(range(NCHUNKS)))
        tokens = d.fat("cmdline.txt").decode().split()
        self.assertEqual([t for t in tokens if t.startswith(("boot=", "mpe.slot="))],
                         ["boot=mpe", "mpe.slot=b"])
        self.assertIn("mpe.system=PARTLABEL=mpe-system-b", tokens)
        self.assertIn("usbcore.autosuspend=-1", tokens)  # /state/boot/cmdline.extra
        self.assertEqual(d.fat("mpe-device.txt"), DEVICE_TXT)
        self.assertIsNotNone(d.fat("overlays/dwc2.dtbo"))
        self.assertIn("MPE-BOOT-B", subprocess.run(
            ["mlabel", "-s", "-i", str(d.boot), "::"], capture_output=True, text=True,
            env={**os.environ, "MTOOLS_SKIP_CHECK": "1"}).stdout)

    def test_running_slot_b_installs_into_a(self) -> None:
        d = self.device(running="b")
        rc, _events, err = d.run(str(self.mpeu1))
        self.assertEqual(rc, 0, err)
        self.assertInstalled(d, self.man1, self.sys1)
        self.assertIn("mpe.slot=a", d.fat("cmdline.txt").decode().split())

    def test_a_cmdline_without_a_slot_is_refused(self) -> None:
        d = self.device()
        d.cmdline.write_text("console=tty1 root=/dev/mmcblk0p2 quiet\n")
        rc, events, _err = d.run(str(self.mpeu1))
        self.assertEqual(rc, mpe_update.EXIT_SLOT)
        self.assertEqual(events[-1]["event"], "error")
        self.assertEqual(d.system.read_bytes(), SENTINEL * SYSTEM_PART)

    def test_usb_file_and_http_produce_identical_slots(self) -> None:
        a, b = self.device("usb"), self.device("http")
        rc, _e, err = a.run(str(self.mpeu1))
        self.assertEqual(rc, 0, err)
        rc, _e, err = b.run(self.server.url("moved/" + str(self.mpeu1.relative_to(self.rel_dir))))
        self.assertEqual(rc, 0, err)
        self.assertEqual(a.system.read_bytes(), b.system.read_bytes())
        names = a.fat_names()
        self.assertEqual(names, b.fat_names())
        self.assertGreater(len(names), 5)
        for name in names:
            self.assertEqual(a.fat(name.lstrip(":/")), b.fat(name.lstrip(":/")), name)

    # ------------------------------------------------------------------ resume

    def test_resume_after_a_kill_rewrites_only_the_chunks_not_yet_written(self) -> None:
        d = self.device()
        rc, _e, err = d.run(str(self.mpeu1))
        self.assertEqual(rc, 0, err)
        self.assertIsNotNone(d.marker())
        # Slowed to ~2 chunks a second, killed (SIGKILL) after its third write.
        p = subprocess.Popen([sys.executable, str(UPDATE),
                              *d.args(self.url(self.mpeu2), "--rate", str(4 * CHUNK))],
                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        writes = 0
        assert p.stdout is not None
        for line in p.stdout:
            if json.loads(line).get("action") == "write":
                writes += 1
                if writes == 3:
                    p.send_signal(signal.SIGKILL)
                    break
        p.wait()
        p.stdout.close()
        self.assertEqual(p.returncode, -signal.SIGKILL)
        self.assertIsNone(d.marker(), "the marker survived a kill mid-write: it was not "
                          "deleted first, or was written before the system partition")
        already = d.good_chunks(self.sys2)
        self.assertGreaterEqual(already, 3)
        self.assertLess(already, NCHUNKS, "the kill came too late to test a resume")

        self.server.log.clear()
        rc, events, err = d.run(self.url(self.mpeu2))
        self.assertEqual(rc, 0, err)
        self.assertEqual((done(events)["written"], done(events)["skipped"]),
                         (NCHUNKS - already, already))
        self.assertEqual(len(self.server.system_chunks_served(self.man2)), NCHUNKS - already)
        self.assertInstalled(d, self.man2, self.sys2)

    def test_resume_rewrites_only_the_corrupted_chunks(self) -> None:
        d = self.device()
        rc, _e, err = d.run(self.url(self.mpeu1))
        self.assertEqual(rc, 0, err)
        with open(d.system, "r+b") as f:
            for i in (1, 4):
                f.seek(i * CHUNK + 100)
                f.write(b"\x00\x01\x02")
            f.seek(SYSTEM_SIZE - 1)  # the short last chunk
            f.write(b"\xff" if self.sys1[-1:] != b"\xff" else b"\x00")
        self.server.log.clear()
        rc, events, err = d.run(self.url(self.mpeu1))
        self.assertEqual(rc, 0, err)
        self.assertEqual(self.server.system_chunks_served(self.man1), [1, 4, NCHUNKS - 1])
        self.assertEqual((done(events)["written"], done(events)["skipped"]), (3, NCHUNKS - 3))
        self.assertInstalled(d, self.man1, self.sys1)

    # --------------------------------------------------------- refusals: data

    def test_a_corrupt_chunk_from_the_source_is_never_written(self) -> None:
        d = self.device()
        rc, _e, err = d.run(str(self.mpeu1))
        self.assertEqual(rc, 0, err)
        bad = self.case / "bad.mpeu"
        data = bytearray(self.mpeu2.read_bytes())
        sys_off = mpe_release.member_entry(self.man2, "system.squashfs")["offset"]
        data[sys_off + 3 * CHUNK + 7] ^= 0xFF  # the signed manifest is untouched
        bad.write_bytes(data)
        rc, events, _err = d.run(str(bad))
        self.assertEqual(rc, mpe_update.EXIT_CHUNK)
        self.assertEqual(events[-1]["event"], "error")
        on = d.system_bytes()
        self.assertEqual(on[3 * CHUNK:4 * CHUNK], self.sys1[3 * CHUNK:4 * CHUNK],
                         "the corrupt chunk's region changed: unverified data was written")
        self.assertEqual(on[:3 * CHUNK], self.sys2[:3 * CHUNK])  # the good ones before it were
        self.assertIsNone(d.marker(), "the marker survived a failed install")

    def test_a_device_that_drops_a_write_fails_the_read_back(self) -> None:
        d = self.device()
        real = mpe_update._pwrite

        def drop_chunk_2(fd, view, offset):
            return len(view) if offset == 2 * CHUNK else real(fd, view, offset)

        out = io.StringIO()
        with mock.patch.object(mpe_update, "_pwrite", drop_chunk_2), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            rc = mpe_update.main(d.args(str(self.mpeu1)))
        self.assertEqual(rc, mpe_update.EXIT_VERIFY, out.getvalue())
        self.assertIsNone(d.marker())

    def test_an_install_waits_through_a_short_outage(self) -> None:
        """2026-12-15: a 60 s Wi-Fi cut on the Pi failed the install after about
        3 s of retries. An outage now holds the install instead of ending it."""
        d = self.device()
        flaky = RangeServer(self.rel_dir, fail_first=2)
        try:
            rc, events, err = d.run(flaky.url(str(self.mpeu1.relative_to(self.rel_dir))))
        finally:
            flaky.close()
        self.assertEqual(rc, 0, err)
        states = [e["state"] for e in events if e["event"] == "network"]
        self.assertEqual(states, ["waiting", "back"])
        self.assertEqual(events[-1]["event"], "done")

    def test_a_server_without_range_support_is_refused(self) -> None:
        d = self.device()
        plain = RangeServer(self.rel_dir, ranges=False)
        try:
            rc, events, _err = d.run(plain.url(str(self.mpeu1.relative_to(self.rel_dir))))
        finally:
            plain.close()
        self.assertEqual(rc, mpe_update.EXIT_SOURCE)
        self.assertIn("Range", events[-1]["message"])
        self.assertEqual(d.system.read_bytes(), SENTINEL * SYSTEM_PART)

    def test_a_boot_step_failure_leaves_no_marker(self) -> None:
        d = self.device()
        rc, _e, err = d.run(str(self.mpeu1))
        self.assertEqual(rc, 0, err)
        mpeu, _m, sys3 = build_release(self.case / "notemplate", self.gnupg, self.key, 3,
                                       with_template=False)
        rc, _events, _err = d.run(str(mpeu))
        self.assertEqual(rc, mpe_update.EXIT_TARGET)
        self.assertEqual(d.system_bytes(), sys3)  # the system partition was done
        self.assertIsNone(d.marker())

    def test_the_marker_is_the_last_file_written(self) -> None:
        d = self.device()
        rc, _e, err = d.run(str(self.mpeu1))
        self.assertEqual(rc, 0, err)
        top = [n for n in d.fat_names() if n.count("/") == 1]  # the root directory's entries
        self.assertEqual(top[-1].lower(), "::/mpe-slot.json", top)

    # ---------------------------------------------------- refusals: signature

    def test_a_mounted_target_is_refused_before_anything_is_touched(self) -> None:
        """The inactive slot per the cmdline is mounted (the cmdline lies, or the
        partition is in use): no write, no marker change."""
        for part in ("system", "boot"):
            with self.subTest(part=part):
                d = self.device(f"dev-{part}")
                target = d.system if part == "system" else d.boot
                before = target.read_bytes()
                d.mounts.write_text(f"{os.path.realpath(target)} /run/x squashfs ro 0 0\n")
                rc, events, err = d.run(str(self.mpeu1))
                self.assertEqual(rc, mpe_update.EXIT_TARGET, err)
                self.assertIn("is mounted", events[-1]["message"])
                self.assertEqual(target.read_bytes(), before)

    def test_mount_table_escapes_are_decoded(self) -> None:
        d = self.device()
        spaced = d.dev.parent / "dir with space"
        spaced.mkdir()
        f = spaced / "part"
        f.write_bytes(b"x")
        d.mounts.write_text(f"{str(f).replace(' ', chr(92) + '040')} /mnt ext4 rw 0 0\n")
        self.assertIn(os.path.realpath(f), mpe_update.mounted_sources(d.mounts))

    def test_a_bad_signature_is_refused_before_anything_is_touched(self) -> None:
        d = self.device()
        rc, _e, err = d.run(str(self.mpeu1))
        self.assertEqual(rc, 0, err)
        before = d.system.read_bytes()
        mpeu, _m, _s = build_release(self.case / "tampered", self.gnupg, self.key, 4, tamper=True)
        rc, events, _err = d.run(str(mpeu))
        self.assertEqual(rc, mpe_update.EXIT_SIGNATURE)
        self.assertEqual(events[-1]["event"], "error")
        self.assertEqual(d.system.read_bytes(), before)
        self.assertEqual(d.marker(), json.loads(mpe_release.slot_marker("b", self.man1)))

    def test_another_key_needs_trust_in_state_or_the_flag(self) -> None:
        mpeu, man, system = build_release(self.case / "own", self.other_gnupg, self.other_key, 5)
        d = self.device("refused")
        rc, _e, _err = d.run(str(mpeu))
        self.assertEqual(rc, mpe_update.EXIT_SIGNATURE)
        self.assertEqual(d.system.read_bytes(), SENTINEL * SYSTEM_PART)

        d = self.device("trusted")
        (d.trusted / "own.gpg").write_bytes(self.other_keyring.read_bytes())
        rc, events, err = d.run(str(mpeu))
        self.assertEqual(rc, 0, err)
        self.assertEqual(events[0]["signature"], "trusted-key")
        self.assertInstalled(d, man, system)

        d = self.device("flag")
        rc, events, err = d.run(str(mpeu), "--allow-unsigned")
        self.assertEqual(rc, 0, err)
        self.assertEqual(events[0]["signature"], "unchecked")
        self.assertInstalled(d, man, system)

    def test_an_unsigned_release_needs_the_flag(self) -> None:
        mpeu, man, system = build_release(self.case / "unsigned", self.gnupg, self.key, 6, sig=b"")
        d = self.device("refused")
        rc, _e, _err = d.run(str(mpeu))
        self.assertEqual(rc, mpe_update.EXIT_SIGNATURE)
        self.assertEqual(d.system.read_bytes(), SENTINEL * SYSTEM_PART)
        d = self.device("flag")
        rc, events, err = d.run(str(mpeu), "--allow-unsigned")
        self.assertEqual(rc, 0, err)
        self.assertEqual(events[0]["signature"], "unchecked")
        self.assertInstalled(d, man, system)

    def trial_ctx(self, d: Device) -> mpe_trial.Ctx:
        """The lifecycle's context over the install tests' fake device."""
        calls = d.base / "calls.log"
        (d.base / "run").mkdir()
        (d.base / "dt").mkdir()
        (d.base / "home").mkdir()
        (d.base / "etc").mkdir()
        (d.base / "none.list").write_text("")
        return mpe_trial.Ctx(
            state_dir=d.state, cmdline=d.cmdline, dev_dir=d.dev, keys_dir=d.keys,
            mounts=d.mounts, current_boot=d.current_boot, dt_bootloader=d.base / "dt",
            sys_dir=d.base / "sys", boot_env=d.base / "boot.env", etc_mpe=d.base / "etc",
            home=d.base / "home", settings_list=d.base / "none.list",
            release_json=d.base / "release.json", run_dir=d.base / "run",
            usb_root=d.base / "usb", restart_delay_s=0.0, sleep=lambda _s: None,
            tryboot_cmd=["sh", "-c", f'echo tryboot >> "{calls}"'],
            boot_order_cmd=["sh", "-c", "echo BOOT_ORDER=0xf41"])

    def trial_start(self, d: Device, mpeu: Path, **kw) -> int:
        with contextlib.redirect_stdout(io.StringIO()):
            return mpe_trial.start(self.trial_ctx(d), str(mpeu), 0, **kw)

    def test_an_unsigned_release_installs_through_start_only_by_settings_json(self) -> None:
        mpeu, man, system = build_release(self.case / "unsigned", self.gnupg, self.key, 6, sig=b"")
        d = self.device("by-request")
        with self.assertRaises(mpe_update.InstallError) as cm:
            self.trial_start(d, mpeu)  # a request cannot ask for it: start() has no such input
        self.assertEqual(cm.exception.code, mpe_update.EXIT_SIGNATURE)
        self.assertEqual(d.system.read_bytes(), SENTINEL * SYSTEM_PART)
        progress = json.loads((d.base / "run" / "update-progress.json").read_text())
        self.assertEqual((progress["state"], progress["error"]["code"]), ("failed", 4))

        d = self.device("by-settings")
        settings = d.state / "mpe" / "update" / "settings.json"
        settings.write_text('{"schema": 1, "beta": false, "allow_unsigned": true}')
        os.chmod(settings, 0o644)
        self.assertEqual(self.trial_start(d, mpeu), 0)
        self.assertInstalled(d, man, system)
        self.assertEqual((d.base / "calls.log").read_text(), "tryboot\n")
        self.assertEqual(json.loads((d.base / "run" / "update-progress.json").read_text())["state"],
                         "restarting")

    def test_a_request_naming_another_manifest_installs_nothing(self) -> None:
        mpeu, man, _system = build_release(self.case / "named", self.gnupg, self.key, 7)
        sha = hashlib.sha256((self.case / "named" / "manifest.json").read_bytes()).hexdigest()
        d = self.device("mismatch")
        with self.assertRaises(mpe_trial.TrialError) as cm:
            self.trial_start(d, mpeu, expect_build=man["build"], expect_sha="0" * 64)
        self.assertEqual(cm.exception.code, mpe_trial.EXIT_MISMATCH)
        self.assertEqual(d.system.read_bytes(), SENTINEL * SYSTEM_PART)
        self.assertEqual(os.listdir(d.base / "run"), [])
        self.assertFalse((d.base / "calls.log").exists())
        d = self.device("match")
        self.assertEqual(self.trial_start(d, mpeu, expect_build=man["build"], expect_sha=sha), 0)


    def test_the_release_key_is_reported(self) -> None:
        d = self.device()
        rc, events, err = d.run(str(self.mpeu1))
        self.assertEqual(rc, 0, err)
        self.assertEqual(events[0]["signature"], "release-key")



class HttpOutageTests(unittest.TestCase):
    """HttpSource.read through an outage, on a fake clock."""

    def source(self, outcomes: list, wait_s: float = 600):
        clock = [0.0]
        slept: list[float] = []

        def sleep(t: float) -> None:
            slept.append(t)
            clock[0] += t

        src = mpe_update.HttpSource("http://example.invalid/x.mpeu", wait_s=wait_s,
                                    sleep=sleep, clock=lambda: clock[0])
        it = iter(outcomes)

        def once(_offset: int, _n: int) -> bytes:
            o = next(it)
            if isinstance(o, BaseException):
                raise o
            return o

        src._read_once = once
        return src, slept

    @staticmethod
    def http_error(code: int) -> urllib.error.HTTPError:
        return urllib.error.HTTPError("http://example.invalid/x.mpeu", code, "x", {}, None)

    def test_a_long_outage_inside_the_window_is_waited_out(self) -> None:
        down = [urllib.error.URLError("Temporary failure in name resolution")] * 12
        src, slept = self.source(down + [b"data"])
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(src.read(0, 4), b"data")
        self.assertGreater(sum(slept), 60, "waited longer than the old 3 s")
        self.assertLessEqual(max(slept), mpe_update.NET_RETRY_MAX_S)
        lines = [json.loads(l) for l in out.getvalue().splitlines()]
        self.assertEqual([l["state"] for l in lines], ["waiting", "back"])

    def test_an_outage_past_the_window_fails_with_the_source_code(self) -> None:
        src, slept = self.source([ConnectionResetError("reset")] * 1000, wait_s=120)
        with contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaises(mpe_update.InstallError) as cm:
                src.read(0, 4)
        self.assertEqual(cm.exception.code, mpe_update.EXIT_SOURCE)
        self.assertIn("no connection for 120 s", str(cm.exception))
        self.assertAlmostEqual(sum(slept), 120)

    def test_a_server_error_is_retried_and_a_client_error_is_not(self) -> None:
        src, _slept = self.source([self.http_error(503), self.http_error(429), b"ok"])
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(src.read(0, 2), b"ok")
        src, slept = self.source([self.http_error(404), b"never"])
        with self.assertRaises(mpe_update.InstallError) as cm:
            src.read(0, 5)
        self.assertIn("HTTP 404", str(cm.exception))
        self.assertEqual(slept, [])


if __name__ == "__main__":
    unittest.main()

