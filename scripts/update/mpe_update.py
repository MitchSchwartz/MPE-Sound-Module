#!/usr/bin/env python3
"""Install a signed release (.mpeu) into the inactive A/B slot. Stdlib only.

  mpe_update.py install SOURCE [--allow-unsigned] [--rate BYTES_PER_S] [paths ...]

SOURCE is the .mpeu's URL (http/https: read with Range requests, redirects
followed) or a local file (a USB stick). Both take the same code path: every
read is (offset, length) into the container.

Order (docs/IMAGE-LAYOUT.md is the contract; mpe_release.py holds its values):

  1. the inactive slot is the one /proc/cmdline's mpe.slot= does not name
  2. the manifest's signature is checked with gpgv: the release keys
     (/usr/share/mpe/keys/*.gpg), then the owner's keys
     (/state/mpe/update/trusted-keys/*.gpg); neither verifying is refused
     unless --allow-unsigned
  3. the inactive boot partition's mpe-slot.json is deleted, so a half-written
     slot is never a bootable one
  4. each chunk of system.squashfs: what the partition already holds at that
     offset is hashed first and kept when it matches (this is the resume);
     otherwise the chunk is read from SOURCE, hashed in memory, and written
     only when it matches the manifest
  5. the whole member is read back from the partition and its sha256 checked
  6. the boot partition is formatted and filled from boot.tar, with
     cmdline.txt for this slot and the device's mpe-device.txt, and
     mpe-slot.json is written last

Restarting is always safe: what is left to do is read from the partitions.
Nothing here reboots or touches autoboot.txt.

stdout: one JSON object per line (event: start, chunk, verified, boot, done,
error). Human messages go to stderr. Exit codes: EXIT_* below.
"""

from __future__ import annotations

import argparse
import errno
import hashlib
import http.client
import json
import mmap
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "image"))
import mpe_release as rel  # noqa: E402

EXIT_OK = 0
EXIT_USAGE = 2
EXIT_SLOT = 3        # the running slot cannot be determined
EXIT_SIGNATURE = 4   # the manifest's signature is not accepted
EXIT_SOURCE = 5      # the release cannot be read (container, network, no Range support)
EXIT_CHUNK = 6       # a chunk from the source does not match the manifest
EXIT_VERIFY = 7      # the partition does not read back as the manifest says
EXIT_TARGET = 8      # a target partition or the boot step failed

HEADER = 512
#: Longest manifest.json / manifest.json.sig accepted, read whole into memory.
SMALL_MEMBER_MAX = 1 * rel.MiB
#: O_DIRECT needs aligned offsets, lengths and buffers; chunk sizes are multiples.
IO_ALIGN = 4096
MARKER = "mpe-slot.json"
MTOOLS_ENV = {**os.environ, "MTOOLS_SKIP_CHECK": "1"}


class InstallError(Exception):
    def __init__(self, code: int, message: str) -> None:
        super().__init__(message)
        self.code = code


#: Called with (event, fields) for every emitted event; mpe_trial.py sets it to
#: keep the UI's progress file current. Never raises into the install.
EVENT_HOOK = None


def emit(event: str, **fields) -> None:
    print(json.dumps({"event": event, **fields}, sort_keys=True), flush=True)
    hook = EVENT_HOOK
    if hook is not None:
        try:
            hook(event, fields)
        except Exception as e:  # a progress file must never fail an install
            note(f"progress hook failed: {e}")


def note(message: str) -> None:
    print(f"mpe-update: {message}", file=sys.stderr, flush=True)


# -------------------------------------------------------------------- sources

class FileSource:
    def __init__(self, path: str) -> None:
        self.name = path
        try:
            self._f = open(path, "rb")
        except OSError as e:
            raise InstallError(EXIT_SOURCE, f"cannot open {path}: {e}") from e

    def read(self, offset: int, n: int) -> bytes:
        self._f.seek(offset)
        data = self._f.read(n)
        if len(data) != n:
            raise InstallError(EXIT_SOURCE, f"{self.name}: short read at {offset}")
        return data

    def close(self) -> None:
        self._f.close()


#: How long a URL install keeps trying through a network outage before it gives
#: up. A Wi-Fi drop should not need a second tap; resume makes a later retry cheap
#: once it does give up.
NET_WAIT_S = 1800
#: Longest pause between two tries during an outage.
NET_RETRY_MAX_S = 15.0


class HttpSource:
    """Byte ranges of a URL. A server that answers a Range request with the
    whole file (200) is refused: the installer never downloads the release.

    A read that fails for a network reason (no route, DNS, reset, timeout, a
    5xx, 408 or 429) is tried again, with pauses growing to NET_RETRY_MAX_S,
    until the connection has been down for WAIT_S seconds. The outage is
    reported once as {"event": "network", "state": "waiting"} and its end as
    "state": "back". Any other HTTP error fails at once."""

    def __init__(self, url: str, timeout: float = 60, wait_s: float = NET_WAIT_S,
                 sleep=time.sleep, clock=time.monotonic) -> None:
        self.name, self.timeout, self.wait_s = url, timeout, wait_s
        self._sleep, self._clock = sleep, clock

    def read(self, offset: int, n: int) -> bytes:
        down_since: float | None = None
        pause = 1.0
        while True:
            try:
                data = self._read_once(offset, n)
            except urllib.error.HTTPError as e:
                if e.code < 500 and e.code not in (408, 429):
                    raise InstallError(EXIT_SOURCE, f"{self.name}: HTTP {e.code}") from e
                err: Exception = e
            except (urllib.error.URLError, OSError, http.client.HTTPException) as e:
                err = e
            else:
                if down_since is not None:
                    emit("network", state="back", waited_s=round(self._clock() - down_since))
                return data
            now = self._clock()
            if down_since is None:
                down_since = now
                emit("network", state="waiting", error=str(err), give_up_after_s=self.wait_s)
            down = now - down_since
            if down >= self.wait_s:
                raise InstallError(EXIT_SOURCE, f"{self.name}: no connection for {round(down)} s "
                                   f"(last error: {err})")
            self._sleep(min(pause, self.wait_s - down))
            pause = min(pause * 2, NET_RETRY_MAX_S)

    def _read_once(self, offset: int, n: int) -> bytes:
        end = offset + n - 1
        req = urllib.request.Request(self.name, headers={"Range": f"bytes={offset}-{end}",
                                                         "User-Agent": "mpe-update"})
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
            if resp.status != 206:
                raise InstallError(EXIT_SOURCE, f"{self.name} answered {resp.status} to a Range "
                                   "request; the release host must serve byte ranges")
            got = resp.headers.get("Content-Range", "")
            if not got.startswith(f"bytes {offset}-{end}/"):
                raise InstallError(EXIT_SOURCE, f"{self.name}: asked for bytes {offset}-{end}, "
                                   f"got Content-Range {got!r}")
            data = resp.read(n)
        if len(data) != n:
            raise OSError(f"short read: {len(data)} of {n} bytes at {offset}")
        return data

    def close(self) -> None:
        pass


def open_source(source: str, net_wait: float = NET_WAIT_S) -> FileSource | HttpSource:
    if source.startswith(("http://", "https://")):
        return HttpSource(source, wait_s=net_wait)
    return FileSource(source)


# ------------------------------------------------------------------ container

def read_container(src) -> tuple[dict[str, tuple[int, int]], bytes, bytes]:
    """Walk the ustar headers: {member: (data offset, size)}, manifest, signature."""
    members, pos = {}, 0
    for name in rel.MEMBERS:
        try:
            info = tarfile.TarInfo.frombuf(src.read(pos, HEADER), "utf-8", "surrogateescape")
        except tarfile.HeaderError as e:
            raise InstallError(EXIT_SOURCE, f"{src.name}: not an .mpeu ({e})") from e
        if info.name != name:
            raise InstallError(EXIT_SOURCE, f"{src.name}: member {len(members) + 1} is "
                               f"{info.name!r}, expected {name}")
        members[name] = (pos + HEADER, info.size)
        pos += HEADER + (info.size + 511) // 512 * 512
    small = []
    for name in rel.MEMBERS[2:]:
        off, size = members[name]
        if size > SMALL_MEMBER_MAX:
            raise InstallError(EXIT_SOURCE, f"{name} is {size} bytes; refusing to read it")
        small.append(src.read(off, size) if size else b"")
    return members, small[0], small[1]


def load_manifest(data: bytes, members: dict[str, tuple[int, int]]) -> dict:
    """The manifest, checked against the container it came in. Call only after
    the signature has been accepted."""
    try:
        manifest = json.loads(data)
        if manifest.get("format") != "mpeu-1":
            raise InstallError(EXIT_SOURCE, f"unknown release format {manifest.get('format')!r}")
        chunk = int(manifest["chunk_size"])
        if chunk <= 0 or chunk % IO_ALIGN:
            raise InstallError(EXIT_SOURCE, f"chunk_size {chunk} is not a multiple of {IO_ALIGN}")
        for name in rel.PAYLOADS:
            entry = rel.member_entry(manifest, name)
            if (entry["offset"], entry["size"]) != members[name]:
                raise InstallError(EXIT_SOURCE, f"{name}: the container and the manifest disagree "
                                   "on its offset or size")
            if len(entry["chunks"]) != -(-entry["size"] // chunk):
                raise InstallError(EXIT_SOURCE, f"{name}: wrong number of chunk hashes")
    except (ValueError, KeyError, TypeError, rel.ReleaseError) as e:
        raise InstallError(EXIT_SOURCE, f"manifest.json is not a valid manifest: {e}") from e
    return manifest


# ------------------------------------------------------------------ signature

def _keyrings(directory: Path) -> list[Path]:
    return sorted(p.resolve() for p in directory.glob("*.gpg") if p.is_file()) \
        if directory.is_dir() else []


def _gpgv(rings: list[Path], manifest: Path, sig: Path, home: Path) -> bool:
    if not rings or shutil.which("gpgv") is None:
        return False
    cmd = ["gpgv", "--homedir", str(home)]
    for ring in rings:
        cmd += ["--keyring", str(ring)]
    return subprocess.run(cmd + [str(sig), str(manifest)], capture_output=True).returncode == 0


def check_signature(manifest: bytes, sig: bytes, keys_dir: Path, trusted_dir: Path,
                    allow_unsigned: bool, work: Path) -> str:
    """Which keys accepted the manifest: release-key, trusted-key or unchecked."""
    home = work / "gnupg"
    home.mkdir(mode=0o700)
    (work / "manifest.json").write_bytes(manifest)
    (work / "manifest.json.sig").write_bytes(sig)
    args = (work / "manifest.json", work / "manifest.json.sig", home)
    if _gpgv(_keyrings(keys_dir), *args):
        return "release-key"
    if _gpgv(_keyrings(trusted_dir), *args):
        return "trusted-key"
    if allow_unsigned:
        note("WARNING: the manifest signature does not verify against any trusted key; "
             "installing anyway (--allow-unsigned)")
        return "unchecked"
    raise InstallError(EXIT_SIGNATURE, f"the manifest signature does not verify against "
                       f"{keys_dir}/*.gpg or {trusted_dir}/*.gpg (--allow-unsigned to override)")


# ----------------------------------------------------------------------- slot

def target_slot(cmdline: Path) -> str:
    try:
        tokens = cmdline.read_text().split()
    except OSError as e:
        raise InstallError(EXIT_SLOT, f"cannot read {cmdline}: {e}") from e
    running = {t.split("=", 1)[1] for t in tokens if t.startswith("mpe.slot=")}
    if len(running) != 1 or not running <= {"a", "b"}:
        raise InstallError(EXIT_SLOT, f"{cmdline} names no single running slot "
                           f"(mpe.slot= values: {sorted(running) or 'none'})")
    return "b" if running == {"a"} else "a"


# --------------------------------------------------------------- system write

def _align_up(n: int) -> int:
    return -(-n // IO_ALIGN) * IO_ALIGN


def _pwrite(fd: int, data: memoryview, offset: int) -> int:
    return os.pwrite(fd, data, offset)


class Throttle:
    """Caps the bytes read from and written to the target per second."""

    def __init__(self, rate: int) -> None:
        self.rate, self.start, self.done = rate, time.monotonic(), 0

    def account(self, n: int) -> None:
        if self.rate <= 0:
            return
        self.done += n
        ahead = self.done / self.rate - (time.monotonic() - self.start)
        if ahead > 0:
            time.sleep(ahead)


class SystemTarget:
    """The inactive system partition, with O_DIRECT where it is supported."""

    def __init__(self, path: Path, chunk: int) -> None:
        flags = os.O_RDWR | os.O_CLOEXEC
        self.direct = False
        if hasattr(os, "O_DIRECT"):
            try:
                self.fd = os.open(path, flags | os.O_DIRECT)
                self.direct = True
            except OSError as e:
                if e.errno != errno.EINVAL:
                    raise InstallError(EXIT_TARGET, f"cannot open {path}: {e}") from e
        if not self.direct:
            try:
                self.fd = os.open(path, flags)
            except OSError as e:
                raise InstallError(EXIT_TARGET, f"cannot open {path}: {e}") from e
        self.path = path
        self.size = os.lseek(self.fd, 0, os.SEEK_END)
        self.buf = mmap.mmap(-1, chunk)  # page-aligned, as O_DIRECT needs

    def read(self, offset: int, length: int) -> memoryview:
        view = memoryview(self.buf)[:length]
        if os.preadv(self.fd, [view], offset) != length:
            raise InstallError(EXIT_TARGET, f"{self.path}: short read at {offset}")
        return view

    def write(self, view: memoryview, offset: int) -> None:
        if _pwrite(self.fd, view, offset) != len(view):
            raise InstallError(EXIT_TARGET, f"{self.path}: short write at {offset}")

    def flush(self) -> None:
        """fsync, then drop the page cache, so the read-back reads the device."""
        os.fsync(self.fd)
        if not self.direct and hasattr(os, "posix_fadvise"):
            os.posix_fadvise(self.fd, 0, 0, os.POSIX_FADV_DONTNEED)

    def close(self) -> None:
        os.close(self.fd)
        try:
            self.buf.close()
        except BufferError:  # a view is still held by a traceback; freed with it
            pass


def write_system(src, target: SystemTarget, entry: dict, chunk: int,
                 throttle: Throttle) -> dict[str, int]:
    size, total = entry["size"], len(entry["chunks"])
    if _align_up(size) > target.size:
        raise InstallError(EXIT_TARGET, f"{target.path} is {target.size} bytes; "
                           f"system.squashfs needs {size}")
    counts = {"skipped": 0, "written": 0}
    for i, want in enumerate(entry["chunks"]):
        off = i * chunk
        n = min(chunk, size - off)
        length = _align_up(n)
        view = target.read(off, length)
        throttle.account(length)
        if hashlib.sha256(view[:n]).hexdigest() == want:
            counts["skipped"] += 1
            emit("chunk", index=i, of=total, action="skip")
            continue
        data = src.read(entry["offset"] + off, n)
        if hashlib.sha256(data).hexdigest() != want:
            raise InstallError(EXIT_CHUNK, f"system.squashfs chunk {i} from {src.name} does not "
                               "match the manifest; nothing was written for it")
        view[:n] = data
        view[n:length] = bytes(length - n)
        target.write(view, off)
        throttle.account(length)
        counts["written"] += 1
        emit("chunk", index=i, of=total, action="write")
    target.flush()
    return counts


def verify_system(target: SystemTarget, entry: dict, chunk: int, throttle: Throttle) -> None:
    whole, size = hashlib.sha256(), entry["size"]
    for off in range(0, size, chunk):
        n = min(chunk, size - off)
        whole.update(target.read(off, _align_up(n))[:n])
        throttle.account(_align_up(n))
    if whole.hexdigest() != entry["sha256"]:
        raise InstallError(EXIT_VERIFY, f"{target.path} does not read back as system.squashfs "
                           "(sha256 differs from the manifest)")


# ---------------------------------------------------------------- boot write

def _mtools(*args: str, check: bool = True) -> subprocess.CompletedProcess:
    p = subprocess.run(list(args), capture_output=True, text=True, env=MTOOLS_ENV,
                       stdin=subprocess.DEVNULL)
    if check and p.returncode != 0:
        raise InstallError(EXIT_TARGET, f"{args[0]} failed: {p.stderr.strip()}")
    return p


def _fsync_path(path: Path) -> None:
    fd = os.open(path, os.O_RDONLY | os.O_CLOEXEC)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def invalidate_boot(boot_dev: Path) -> None:
    """Delete the inactive slot's marker. A partition with no filesystem has none."""
    _mtools("mdel", "-i", str(boot_dev), f"::{MARKER}", check=False)
    if _mtools("mtype", "-i", str(boot_dev), f"::{MARKER}", check=False).returncode == 0:
        raise InstallError(EXIT_TARGET, f"could not delete {MARKER} from {boot_dev}")
    _fsync_path(boot_dev)


def fetch_member(src, entry: dict, chunk: int, out: Path) -> None:
    whole = hashlib.sha256()
    with open(out, "wb") as f:
        for i, want in enumerate(entry["chunks"]):
            off = i * chunk
            data = src.read(entry["offset"] + off, min(chunk, entry["size"] - off))
            if hashlib.sha256(data).hexdigest() != want:
                raise InstallError(EXIT_CHUNK, f"{entry['name']} chunk {i} from {src.name} does "
                                   "not match the manifest")
            whole.update(data)
            f.write(data)
    if whole.hexdigest() != entry["sha256"]:
        raise InstallError(EXIT_CHUNK, f"{entry['name']}: sha256 does not match the manifest")


def device_fragment(state_dir: Path, current_boot: Path) -> bytes:
    """mpe-device.txt for the new slot: /state's canonical copy, else the
    running slot's, else empty."""
    for candidate in (state_dir / "boot" / "mpe-device.txt", current_boot / "mpe-device.txt"):
        if candidate.is_file():
            return candidate.read_bytes()
    return b""


def write_boot(src, manifest: dict, slot: str, boot_dev: Path, state_dir: Path,
               current_boot: Path, work: Path) -> None:
    chunk = int(manifest["chunk_size"])
    tar_path, tree = work / "boot.tar", work / "boot"
    fetch_member(src, rel.member_entry(manifest, "boot.tar"), chunk, tar_path)
    tree.mkdir()
    try:
        with tarfile.open(tar_path) as t:
            t.extractall(tree, filter="data")
    except (tarfile.TarError, OSError) as e:
        raise InstallError(EXIT_TARGET, f"cannot extract boot.tar: {e}") from e
    template = tree / "cmdline.txt.in"
    if not template.is_file():
        raise InstallError(EXIT_TARGET, "boot.tar has no cmdline.txt.in")
    creds = rel.boot_credential_files(tree)
    if creds:
        raise InstallError(EXIT_TARGET, "boot.tar carries first-boot seed or credential files: "
                           + ", ".join(p.name for p in creds))
    (tree / MARKER).unlink(missing_ok=True)
    extra = state_dir / "boot" / "cmdline.extra"
    try:
        cmdline = rel.slot_cmdline(template.read_text(), slot,
                                   extra.read_text() if extra.is_file() else "")
    except rel.ReleaseError as e:
        raise InstallError(EXIT_TARGET, str(e)) from e
    (tree / "cmdline.txt").write_text(cmdline)
    (tree / "mpe-device.txt").write_bytes(device_fragment(state_dir, current_boot))

    p = subprocess.run(["mkfs.vfat", "-F", "32", "-n", f"MPE-BOOT-{slot.upper()}", str(boot_dev)],
                       capture_output=True, text=True)
    if p.returncode != 0:
        raise InstallError(EXIT_TARGET, f"mkfs.vfat {boot_dev} failed: {p.stderr.strip()}")
    entries = [str(e) for e in sorted(tree.iterdir())]
    _mtools("mcopy", "-s", "-m", "-D", "o", "-i", str(boot_dev), *entries, "::/")
    _fsync_path(boot_dev)
    # The marker last: a boot partition without it is not a bootable slot.
    marker = work / MARKER
    marker.write_text(rel.slot_marker(slot, manifest))
    _mtools("mcopy", "-i", str(boot_dev), str(marker), f"::{MARKER}")
    _fsync_path(boot_dev)


# ---------------------------------------------------------------------- main

def mounted_sources(mounts: Path) -> set[str]:
    """Real paths of every mounted source in a /proc/self/mounts-style file
    (octal escapes such as \\040 decoded)."""
    out = set()
    try:
        text = mounts.read_text(encoding="utf-8", errors="surrogateescape")
    except OSError as e:
        raise InstallError(EXIT_TARGET, f"cannot read {mounts}: {e}") from e
    for line in text.splitlines():
        fields = line.split()
        if not fields:
            continue
        src = re.sub(r"\\([0-7]{3})", lambda m: chr(int(m.group(1), 8)), fields[0])
        if src.startswith("/"):
            out.add(os.path.realpath(src))
    return out


def install(args: argparse.Namespace) -> int:
    slot = target_slot(Path(args.cmdline))
    dev_dir = Path(args.dev_dir)
    boot_dev, system_dev = dev_dir / f"mpe-boot-{slot}", dev_dir / f"mpe-system-{slot}"
    for dev in (boot_dev, system_dev):
        if not dev.exists():
            raise InstallError(EXIT_TARGET, f"{dev} does not exist")
    # Last guard before any write: a target that is mounted is the running slot
    # (its squashfs is the root's lower layer, its boot partition /boot/firmware)
    # or something else in use. The cmdline says which slot runs; this checks it.
    mounted = mounted_sources(Path(args.mounts))
    for dev in (boot_dev, system_dev):
        if os.path.realpath(dev) in mounted:
            raise InstallError(EXIT_TARGET, f"{dev} ({os.path.realpath(dev)}) is mounted: "
                               "refusing to write a partition in use")
    tools = ["mkfs.vfat", "mcopy", "mdel", "mtype"]
    missing = [t for t in tools if shutil.which(t) is None]
    if missing:
        raise InstallError(EXIT_TARGET, f"missing tools: {', '.join(missing)}")
    state_dir = Path(args.state_dir)
    trusted = Path(args.trusted_keys_dir or state_dir / "mpe" / "update" / "trusted-keys")
    work_parent = Path(args.work_dir or state_dir / "mpe" / "update")
    work_parent.mkdir(parents=True, exist_ok=True)

    src = open_source(args.source, getattr(args, "net_wait", NET_WAIT_S))
    try:
        with tempfile.TemporaryDirectory(prefix="install.", dir=work_parent) as tmp:
            work = Path(tmp)
            members, manifest_bytes, sig = read_container(src)
            signature = check_signature(manifest_bytes, sig, Path(args.keys_dir), trusted,
                                        args.allow_unsigned, work)
            manifest = load_manifest(manifest_bytes, members)
            chunk = int(manifest["chunk_size"])
            system = rel.member_entry(manifest, "system.squashfs")
            target = SystemTarget(system_dev, chunk)
            try:
                emit("start", slot=slot, version=manifest["version"], build=manifest["build"],
                     signature=signature, chunks=len(system["chunks"]), direct_io=target.direct)
                invalidate_boot(boot_dev)
                throttle = Throttle(args.rate)
                counts = write_system(src, target, system, chunk, throttle)
                emit("verifying", slot=slot)
                verify_system(target, system, chunk, throttle)
                emit("verified", slot=slot, sha256=system["sha256"])
            finally:
                target.close()
            write_boot(src, manifest, slot, boot_dev, state_dir, Path(args.current_boot), work)
            emit("boot", slot=slot)
            emit("done", slot=slot, version=manifest["version"], build=manifest["build"],
                 fetched=counts["written"], written=counts["written"], skipped=counts["skipped"])
            note(f"slot {slot}: release {manifest['version']} build {manifest['build']} installed "
                 f"({counts['written']} chunks written, {counts['skipped']} already there)")
    finally:
        src.close()
    return EXIT_OK


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="mpe_update.py", description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("install", help="write a release into the inactive slot")
    p.add_argument("source", help=".mpeu URL (http/https) or file path")
    p.add_argument("--allow-unsigned", action="store_true",
                   help="install even when no trusted key verifies the manifest")
    p.add_argument("--rate", type=int, default=0, metavar="BYTES_PER_S",
                   help="cap target I/O (reads and writes) at this many bytes per second")
    p.add_argument("--net-wait", type=float, default=NET_WAIT_S, metavar="SECONDS",
                   help="a URL install keeps retrying through a network outage this long "
                        f"(default {NET_WAIT_S})")
    p.add_argument("--cmdline", default="/proc/cmdline")
    p.add_argument("--dev-dir", default="/dev/disk/by-partlabel",
                   help="directory holding the partitions by PARTLABEL")
    p.add_argument("--keys-dir", default="/usr/share/mpe/keys")
    p.add_argument("--trusted-keys-dir", default=None,
                   help="default: STATE_DIR/mpe/update/trusted-keys")
    p.add_argument("--state-dir", default="/state")
    p.add_argument("--current-boot", default="/boot/firmware",
                   help="the running slot's boot partition")
    p.add_argument("--work-dir", default=None, help="default: STATE_DIR/mpe/update")
    p.add_argument("--mounts", default="/proc/self/mounts",
                   help="mount table to check the targets against")
    args = ap.parse_args(argv)
    try:
        return install(args)
    except InstallError as e:
        emit("error", code=e.code, message=str(e))
        note(f"FAILED: {e}")
        return e.code


if __name__ == "__main__":
    sys.exit(main())
