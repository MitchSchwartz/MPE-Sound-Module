"""The /state partition: the bind list, the fstab block, and the setup script.

Phase 1, task 1.1 of the update plan. `config/platform/state-binds.list` is the
one list of what lives on /state; `scripts/state/setup-state-partition.sh` turns
it into fstab binds on today's mutable root, and the initramfs will read the same
list in phase 2. Nothing here needs root or mounts anything: the script takes a
fake root (MPE_STATE_SETUP_ROOT) and fake privileged tools on PATH.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path, PurePosixPath

REPO = Path(__file__).resolve().parents[1]
SCRIPT = REPO / "scripts" / "state" / "setup-state-partition.sh"
BINDS = REPO / "config" / "platform" / "state-binds.list"
PRECIOUS = REPO / "config" / "platform" / "external-state-paths.list"
USER_TOKEN = "@MPE_PI_USER@"
HOME_TARGET = f"/home/{USER_TOKEN}"


def parse_binds(text: str) -> list[tuple[str, str, str, str]]:
    out = []
    for raw in text.splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        fields = line.split()
        assert len(fields) == 4, f"expected 4 fields: {raw!r}"
        out.append(tuple(fields))  # type: ignore[arg-type]
    return out


def precious_paths() -> list[str]:
    out = []
    for raw in PRECIOUS.read_text().splitlines():
        line = raw.strip()
        if line and not line.startswith("#"):
            out.append(line)
    return out


def bound_targets(entries) -> list[str]:
    """Targets whose contents really appear from /state at boot (fstab binds)."""
    return [tgt for _src, tgt, typ, when in entries if typ in ("dir", "file") and when == "boot"]


def covered(path: str, targets: list[str]) -> bool:
    absolute = path if path.startswith("/") else f"{HOME_TARGET}/{path}"
    p = PurePosixPath(absolute)
    return any(p == PurePosixPath(t) or PurePosixPath(t) in p.parents for t in targets)


def bash(snippet: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
    """Run SNIPPET with the script sourced (functions only, nothing runs)."""
    return subprocess.run(
        ["bash", "-c", f'source "{SCRIPT}"; set +e; {snippet}'],
        capture_output=True, text=True, env={**os.environ, **(env or {})},
    )


class BindListTests(unittest.TestCase):

    def setUp(self) -> None:
        self.entries = parse_binds(BINDS.read_text())

    def test_the_list_is_not_empty(self) -> None:
        """Positive control: every check below is vacuous on an empty list."""
        self.assertGreaterEqual(len(self.entries), 8)
        self.assertIn(HOME_TARGET, [t for _s, t, _ty, _w in self.entries])

    def test_sources_under_state_targets_absolute_no_duplicates(self) -> None:
        sources = [s for s, _t, _ty, _w in self.entries]
        targets = [t for _s, t, _ty, _w in self.entries]
        for s in sources:
            self.assertTrue(s.startswith("/state/") and len(s) > len("/state/"), s)
        for t in targets:
            self.assertTrue(t.startswith("/"), t)
            self.assertFalse(t == "/state" or t.startswith("/state/"), t)
        self.assertEqual(len(sources), len(set(sources)), "duplicate SOURCE")
        self.assertEqual(len(targets), len(set(targets)), "duplicate TARGET")

    def test_types_and_phases_are_known(self) -> None:
        for s, _t, typ, when in self.entries:
            self.assertIn(typ, ("dir", "file", "hostkeys"), s)
            self.assertIn(when, ("boot", "early"), s)

    def test_no_target_is_nested_in_another(self) -> None:
        """A nested bind would depend on mount order; the list keeps them disjoint."""
        targets = [PurePosixPath(t) for _s, t, _ty, _w in self.entries]
        nested = [f"{a} in {b}" for a in targets for b in targets if a != b and b in a.parents]
        self.assertEqual(nested, [])

    def test_every_precious_path_resolves_under_a_bound_target(self) -> None:
        paths = precious_paths()
        self.assertIn("/etc/mpe/mpe.env", paths, "positive control: the list was read")
        targets = bound_targets(self.entries)
        missing = [p for p in paths if not covered(p, targets)]
        self.assertEqual(missing, [], "these would stay on the root filesystem")

    def test_the_coverage_check_can_fail(self) -> None:
        """Negative control for the check above."""
        targets = bound_targets(self.entries)
        self.assertFalse(covered("/opt/mpe/surge/thing", targets))
        self.assertFalse(covered("/etc/mpe-other/x", targets))
        self.assertTrue(covered(".patch_browser_favorites.json", targets))

    def test_device_identity_is_kept(self) -> None:
        targets = {t: (ty, w) for _s, t, ty, w in self.entries}
        for t in ("/etc/machine-id", "/etc/hostname", "/etc/ssh",
                  "/etc/NetworkManager/system-connections", "/var/lib/tailscale",
                  "/var/lib/systemd/timesync", "/var/lib/mpe"):
            self.assertIn(t, targets)
        # systemd reads these two before fstab: an fstab bind would be too late.
        self.assertEqual(targets["/etc/machine-id"], ("file", "early"))
        self.assertEqual(targets["/etc/hostname"], ("file", "early"))

    def test_the_script_reads_the_list_the_same_way(self) -> None:
        proc = bash(f'state_binds_read "{BINDS}" someone')
        self.assertEqual(proc.returncode, 0, proc.stderr)
        got = [tuple(line.split()) for line in proc.stdout.splitlines()]
        want = [tuple(f.replace(USER_TOKEN, "someone") for f in e) for e in self.entries]
        self.assertEqual(got, want)
        self.assertNotIn(USER_TOKEN, proc.stdout)

    def test_the_script_rejects_malformed_lines(self) -> None:
        bad = {
            "relative source": "state/x /x dir boot\n",
            "source outside /state": "/var/x /x dir boot\n",
            "relative target": "/state/x x dir boot\n",
            "unknown type": "/state/x /x tree boot\n",
            "unknown phase": "/state/x /x dir later\n",
            "three fields": "/state/x /x dir\n",
            "five fields": "/state/x /x dir boot extra\n",
        }
        with tempfile.TemporaryDirectory() as tmp:
            for name, line in bad.items():
                with self.subTest(name):
                    p = Path(tmp) / "list"
                    p.write_text("# header\n" + line)
                    proc = bash(f'state_binds_read "{p}" u')
                    self.assertNotEqual(proc.returncode, 0, proc.stdout)
                    self.assertIn("ERROR", proc.stderr)


class FstabBlockTests(unittest.TestCase):

    ORIGINAL = (
        "proc /proc proc defaults 0 0\n"
        "PARTUUID=abcd-02 / ext4 defaults,noatime 0 1\n"
        "# a comment the owner wrote\n"
    )

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = Path(self._tmp.name)
        self.fstab = self.dir / "fstab"
        self.fstab.write_text(self.ORIGINAL)

    def block(self, binds: str, mount: str = "image") -> Path:
        line = ('"$(state_mount_line_image /var/lib/mpe-state.img)"' if mount == "image"
                else '"$(state_mount_line_device 1234-abcd)"')
        out = self.dir / "block"
        proc = bash(f"printf '{binds}' | state_fstab_block {line} > '{out}'")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return out

    def apply(self, block: Path) -> str:
        proc = bash(f"fstab_apply_block '{self.fstab}' '{block}'")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return proc.stdout.strip()

    def remove(self) -> str:
        proc = bash(f"fstab_remove_block '{self.fstab}'")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return proc.stdout.strip()

    def test_apply_is_idempotent_and_undo_removes_exactly_the_block(self) -> None:
        b = self.block("/state/home/u /home/u\\n/state/etc/mpe /etc/mpe\\n")
        self.assertEqual(self.apply(b), "updated")
        once = self.fstab.read_text()
        self.assertTrue(once.startswith(self.ORIGINAL), "the owner's lines are kept in place")
        self.assertEqual(once.count("# BEGIN mpe-state"), 1)
        self.assertEqual(self.apply(b), "unchanged")
        self.assertEqual(self.fstab.read_text(), once, "second run changed the file")
        self.assertEqual(self.remove(), "removed")
        self.assertEqual(self.fstab.read_text(), self.ORIGINAL, "undo is byte-exact")
        self.assertEqual(self.remove(), "unchanged")

    def test_a_changed_bind_set_replaces_the_block(self) -> None:
        self.apply(self.block("/state/home/u /home/u\\n"))
        self.fstab.write_text(self.fstab.read_text() + "tmpfs /tmp tmpfs defaults 0 0\n")
        self.assertEqual(self.apply(self.block("/state/home/u /home/u\\n/state/etc/mpe /etc/mpe\\n")), "updated")
        text = self.fstab.read_text()
        self.assertEqual(text.count("# BEGIN mpe-state"), 1)
        self.assertEqual(text.count("# END mpe-state"), 1)
        self.assertIn("/state/etc/mpe /etc/mpe none bind", text)
        self.assertIn("tmpfs /tmp tmpfs defaults 0 0", text, "a line added after the block survives")
        self.remove()
        self.assertEqual(self.fstab.read_text(), self.ORIGINAL + "tmpfs /tmp tmpfs defaults 0 0\n")

    def test_every_line_is_nofail_and_ordered(self) -> None:
        for mount in ("image", "device"):
            with self.subTest(mount):
                lines = [ln for ln in self.block("/state/home/u /home/u\\n", mount).read_text().splitlines()
                         if ln and not ln.startswith("#")]
                self.assertEqual(len(lines), 2, "positive control: mount + one bind")
                for ln in lines:
                    opts = ln.split()[3].split(",")
                    self.assertIn("nofail", opts, ln)
                    self.assertIn("x-systemd.before=local-fs.target", opts, ln)
                state, bind = lines
                self.assertEqual(state.split()[1], "/state")
                for o in ("noatime", "errors=remount-ro", "commit=5"):
                    self.assertIn(o, state.split()[3].split(","))
                if mount == "image":
                    self.assertIn("loop", state.split()[3].split(","))
                else:
                    self.assertTrue(state.startswith("UUID=1234-abcd "))
                    self.assertIn("x-systemd.device-timeout=10s", state.split()[3].split(","))
                    self.assertEqual(state.split()[5], "2", "a block device gets fsck")
                self.assertEqual(bind.split()[:3], ["/state/home/u", "/home/u", "none"])
                bopts = bind.split()[3].split(",")
                self.assertIn("bind", bopts)
                self.assertIn("x-systemd.requires-mounts-for=/state", bopts)

    def test_dry_run_prints_the_block_and_writes_nothing(self) -> None:
        b = self.block("/state/home/u /home/u\\n")
        proc = bash(f"DRY=true; fstab_apply_block '{self.fstab}' '{b}'")
        self.assertIn("would: write this block", proc.stdout)
        self.assertIn("/state/home/u /home/u none bind", proc.stdout)
        self.assertEqual(self.fstab.read_text(), self.ORIGINAL)


FAKE_TOOLS = {
    # Privileged tools only log; the test asserts on the log.
    "mount": 'echo "mount $*" >>"$FAKE_LOG"; touch "$FAKE_STATE_MOUNTED"',
    "chattr": 'echo "chattr $*" >>"$FAKE_LOG"',
    "fallocate": 'echo "fallocate $*" >>"$FAKE_LOG"; : >"${@: -1}"',
    "mkfs.ext4": 'echo "mkfs.ext4 $*" >>"$FAKE_LOG"',
    "systemctl": 'echo "systemctl $*" >>"$FAKE_LOG"',
    "sshd": 'echo "sshd $*" >>"$FAKE_LOG"',
    "id": '[ "$1" = -u ] && { echo "${FAKE_UID:-0}"; exit 0; }; exec /usr/bin/id "$@"',
    # findmnt -M <root>/state succeeds once the fake mount ran.
    "findmnt": 'case " $* " in *" -M "*) [ -e "$FAKE_STATE_MOUNTED" ] ;; *) exit 1 ;; esac',
}


class SetupScriptTests(unittest.TestCase):

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        base = Path(self._tmp.name)
        self.root = base / "root"
        self.bin = base / "bin"
        self.log = base / "tool.log"
        self.mounted_flag = base / "mounted"
        self.bin.mkdir()
        for name, body in FAKE_TOOLS.items():
            p = self.bin / name
            p.write_text("#!/usr/bin/env bash\n" + body + "\n")
            p.chmod(p.stat().st_mode | stat.S_IEXEC)
        r = self.root
        (r / "home/u/.mpe/looper-songs").mkdir(parents=True)
        (r / "home/u/.patch_browser_favorites.json").write_text('{"a": 1}\n')
        (r / "home/u/.mpe/looper-songs/song.json").write_text("{}\n")
        (r / "etc/mpe").mkdir(parents=True)
        (r / "etc/mpe/mpe.env").write_text("MPE_PI_USER=u\nMPE_JACK_BUFFER=256\n")
        (r / "etc/ssh").mkdir(parents=True)
        (r / "etc/ssh/ssh_host_ed25519_key").write_text("PRIVATE\n")
        (r / "etc/ssh/ssh_host_ed25519_key.pub").write_text("PUBLIC\n")
        (r / "etc/ssh/sshd_config").write_text("Include /etc/ssh/sshd_config.d/*.conf\n")
        (r / "etc/machine-id").write_text("0123456789abcdef\n")
        (r / "etc/hostname").write_text("box\n")
        (r / "var/lib/mpe").mkdir(parents=True)
        (r / "var/lib/mpe/first-boot.stamp").write_text("done\n")
        (r / "etc/fstab").write_text("proc /proc proc defaults 0 0\n")
        (r / "boot/firmware").mkdir(parents=True)

    def run_script(self, *args: str, uid: str = "0") -> subprocess.CompletedProcess:
        env = {
            "PATH": f"{self.bin}:{os.environ['PATH']}",
            "HOME": str(self.root / "home/u"),
            "MPE_STATE_SETUP_ROOT": str(self.root),
            "FAKE_LOG": str(self.log),
            "FAKE_STATE_MOUNTED": str(self.mounted_flag),
            "FAKE_UID": uid,
        }
        env.pop("MPE_PI_USER", None)
        return subprocess.run(["bash", str(SCRIPT), *args], capture_output=True, text=True, env=env)

    def snapshot(self) -> dict[str, str]:
        out = {}
        for p in sorted(self.root.rglob("*")):
            rel = p.relative_to(self.root).as_posix()
            st = p.lstat()
            if p.is_file():
                out[rel] = hashlib.sha256(p.read_bytes()).hexdigest() + f":{st.st_mtime_ns}:{oct(st.st_mode)}"
            else:
                out[rel] = f"dir:{oct(st.st_mode)}"
        return out

    def tool_log(self) -> str:
        return self.log.read_text() if self.log.exists() else ""

    def test_dry_run_prints_every_action_and_touches_nothing(self) -> None:
        before = self.snapshot()
        proc = self.run_script("--image", "/var/lib/mpe-state.img", "--size", "4G", "--dry-run", uid="1000")
        self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
        out = proc.stdout
        for expected in ("would: fallocate -l 4G", "would: mkfs.ext4", "would: chattr +i",
                         "would: mount -t ext4 -o loop,noatime,errors=remount-ro,commit=5",
                         "would: rsync -aHAX --numeric-ids --delete",
                         "would: write this block", "would: write", "mpe-state.conf"):
            self.assertIn(expected, out)
        self.assertIn(f"{self.root}/home/u/ {self.root}/state/home/u/", out)
        self.assertEqual(self.snapshot(), before, "the dry run changed the tree")
        self.assertEqual(self.tool_log(), "", "the dry run ran a privileged tool")

    def test_an_image_inside_a_bound_directory_is_refused(self) -> None:
        proc = self.run_script("--image", "/home/u/state.img", "--size", "1G", "--dry-run", uid="1000")
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("itself bound", proc.stderr)

    def test_not_root_without_dry_run_is_refused(self) -> None:
        proc = self.run_script("--image", "/var/lib/mpe-state.img", "--size", "4G", uid="1000")
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("run as root", proc.stderr)

    def test_full_run_copies_binds_and_is_idempotent(self) -> None:
        proc = self.run_script("--image", "/var/lib/mpe-state.img", "--size", "4G")
        self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
        r = self.root
        self.assertEqual((r / "state/home/u/.patch_browser_favorites.json").read_text(), '{"a": 1}\n')
        self.assertEqual((r / "state/home/u/.mpe/looper-songs/song.json").read_text(), "{}\n")
        self.assertEqual((r / "state/etc/mpe/mpe.env").read_text(), "MPE_PI_USER=u\nMPE_JACK_BUFFER=256\n")
        self.assertEqual((r / "state/etc/machine-id").read_text(), "0123456789abcdef\n")
        self.assertEqual((r / "state/etc/ssh/ssh_host_ed25519_key").read_text(), "PRIVATE\n")
        # Originals untouched: they are the fallback underneath the bind.
        self.assertEqual((r / "home/u/.patch_browser_favorites.json").read_text(), '{"a": 1}\n')
        self.assertTrue((r / "etc/machine-id").exists())
        fstab = (r / "etc/fstab").read_text()
        self.assertIn("/state/home/u /home/u none bind,nofail", fstab)
        self.assertIn("/state/etc/mpe /etc/mpe none bind", fstab)
        self.assertIn("/state/var/lib/mpe /var/lib/mpe none bind", fstab)
        self.assertNotIn("/etc/machine-id none", fstab, "early entries are not fstab binds")
        self.assertNotIn("/etc/hostname none", fstab)
        self.assertNotIn("tailscale", fstab, "a missing source gets no bind")
        dropin = (r / "etc/ssh/sshd_config.d/mpe-state.conf").read_text().splitlines()
        hostkeys = [ln for ln in dropin if ln.startswith("HostKey")]
        self.assertEqual(hostkeys, ["HostKey /state/etc/ssh/ssh_host_ed25519_key",
                                    "HostKey /etc/ssh/ssh_host_ed25519_key"])
        log = self.tool_log()
        self.assertIn("fallocate -l 4G", log)
        self.assertIn("mkfs.ext4 -q -F -L mpe-state", log)
        self.assertIn("chattr +i", log)

        # Second run: nothing changes, nothing is copied again.
        (r / "state/home/u/.patch_browser_favorites.json").write_text('{"newer": 2}\n')
        before = self.snapshot()
        self.log.write_text("")
        again = self.run_script("--image", "/var/lib/mpe-state.img", "--size", "4G")
        self.assertEqual(again.returncode, 0, again.stderr + again.stdout)
        self.assertIn("fstab: unchanged", again.stdout)
        self.assertIn("sshd drop-in: unchanged", again.stdout)
        self.assertIn("Nothing changed", again.stdout)
        self.assertEqual(self.snapshot(), before, "the second run changed the tree")
        self.assertEqual((r / "state/home/u/.patch_browser_favorites.json").read_text(), '{"newer": 2}\n',
                         "a seeded /state copy was overwritten from the original")
        self.assertNotIn("mkfs", self.tool_log())

        # Undo: the block and drop-in go; /state data and originals stay.
        undo = self.run_script("--undo")
        self.assertEqual(undo.returncode, 0, undo.stderr + undo.stdout)
        self.assertEqual((r / "etc/fstab").read_text(), "proc /proc proc defaults 0 0\n")
        self.assertFalse((r / "etc/ssh/sshd_config.d/mpe-state.conf").exists())
        self.assertTrue((r / "state/home/u/.patch_browser_favorites.json").exists())
        self.assertTrue((r / "home/u/.patch_browser_favorites.json").exists())

    def test_a_target_holding_data_is_refused_without_force_format(self) -> None:
        img = self.root / "var/lib/mpe-state.img"
        img.write_bytes(os.urandom(2 * 1048576))
        proc = self.run_script("--image", "/var/lib/mpe-state.img", "--dry-run", uid="1000")
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("Not formatting it", proc.stderr)
        forced = self.run_script("--image", "/var/lib/mpe-state.img", "--dry-run", "--force-format", uid="1000")
        self.assertEqual(forced.returncode, 0, forced.stderr)
        self.assertIn("would: mkfs.ext4", forced.stdout)

    @unittest.skipUnless(shutil.which("mkfs.ext4") and shutil.which("blkid"), "needs e2fsprogs + blkid")
    def test_an_existing_state_filesystem_is_reused_not_formatted(self) -> None:
        img = self.root / "var/lib/mpe-state.img"
        with img.open("wb") as f:
            f.truncate(16 * 1048576)
        subprocess.run(["mkfs.ext4", "-q", "-F", "-L", "mpe-state", str(img)], check=True,
                       env={**os.environ, "PATH": f"/usr/sbin:/sbin:{os.environ['PATH']}"})
        proc = self.run_script("--image", "/var/lib/mpe-state.img", "--dry-run", uid="1000")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("reusing it", proc.stdout)
        self.assertNotIn("would: mkfs", proc.stdout)
        other = self.root / "var/lib/other.img"
        shutil.copy(img, other)
        subprocess.run(["/usr/sbin/tune2fs" if Path("/usr/sbin/tune2fs").exists() else "tune2fs",
                        "-L", "music", str(other)], check=True, capture_output=True)
        refused = self.run_script("--image", "/var/lib/other.img", "--dry-run", uid="1000")
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn("labelled music", refused.stderr)


if __name__ == "__main__":
    unittest.main()
