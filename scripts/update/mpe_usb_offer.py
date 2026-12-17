#!/usr/bin/env python3
"""The USB side of the update service: offers on a stick, and the owner's own key.

  mpe_usb_offer.py scan              started by config/mpe-usb-update.service on every
                                     USB block add and remove; writes /run/mpe/usb-update.json
  mpe_usb_offer.py trust-key PATH    root only; PATH is a key file on a mounted stick

Stdlib only. A stick is mounted read-only, nosuid, nodev and noexec at
/run/mpe/usb/<dev>; nothing on it is run. The boot disk is never looked at. A
release is offered only when its build is newer than the installed one and its
manifest verifies against the release key or a trusted key (or, with
allow_unsigned in the root-owned settings.json, against nothing).
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import os
import re
import shlex
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import mpe_check as chk  # noqa: E402
import mpe_update as upd  # noqa: E402

MOUNT_OPTS = "ro,nosuid,nodev,noexec"
FS_TYPES = frozenset({"vfat", "exfat", "ext4"})
MAX_OFFER_FILES = 8
MAX_KEY_FILES = 4
KEY_CAP = 64 * 1024
RESCANS = 3
CMD_TIMEOUT_S = 20
DEVICE_RE = re.compile(r"[a-z][a-z0-9]{1,15}")
FPR_RE = re.compile(r"[0-9A-F]{40}")


# ------------------------------------------------------------------ the key

def _packet(data: bytes, pos: int) -> tuple[int, bytes, int] | None:
    """(tag, body, next position) of the OpenPGP packet at POS, or None."""
    if pos >= len(data) or not data[pos] & 0x80:
        return None
    b = data[pos]
    pos += 1
    if b & 0x40:
        tag = b & 0x3F
        if pos >= len(data):
            return None
        first = data[pos]
        if first < 192:
            n, pos = first, pos + 1
        elif first < 224:
            if pos + 1 >= len(data):
                return None
            n, pos = ((first - 192) << 8) + data[pos + 1] + 192, pos + 2
        elif first == 255:
            if pos + 4 >= len(data):
                return None
            n, pos = int.from_bytes(data[pos + 1:pos + 5], "big"), pos + 5
        else:
            return None  # partial lengths: not in a public key
    else:
        tag = (b >> 2) & 0xF
        width = {0: 1, 1: 2, 2: 4}.get(b & 3)
        if width is None or pos + width > len(data):
            return None
        n, pos = int.from_bytes(data[pos:pos + width], "big"), pos + width
    if pos + n > len(data):
        return None
    return tag, data[pos:pos + n], pos + n


def key_info(data: bytes) -> dict | None:
    """{"fingerprint": 40 hex, "uid": str} for a binary OpenPGP public key whose
    first packet is a version 4 primary key, else None. The fingerprint is SHA-1
    over 0x99, a 2-byte length and the packet body, as RFC 4880 defines it."""
    if len(data) > KEY_CAP:
        return None
    first = _packet(data, 0)
    if first is None or first[0] != 6:
        return None
    _tag, body, pos = first
    if not body or body[0] != 4 or len(body) > 0xFFFF:
        return None
    fpr = hashlib.sha1(b"\x99" + len(body).to_bytes(2, "big") + body).hexdigest().upper()
    uid = ""
    while pos < len(data):
        nxt = _packet(data, pos)
        if nxt is None:
            break
        if nxt[0] == 13 and not uid:
            uid = nxt[1].decode("utf-8", "replace")
        pos = nxt[2]
    return {"fingerprint": fpr, "uid": uid}


# ---------------------------------------------------------------- the devices

def boot_disk(boot_env: Path) -> str | None:
    """The disk this boot came from, as mpe_trial.boot_disk reads it."""
    try:
        text = boot_env.read_text()
    except OSError:
        return None
    m = re.search(r"^MPE_SYSTEM_DEV=/dev/(\S+)$", text, re.M)
    if not m:
        return None
    name = m.group(1)
    if re.match(r"(sd|vd|hd|xvd)", name):
        return re.sub(r"\d+$", "", name)
    return re.sub(r"p\d+$", "", name)


def list_devices(sys_dir: Path, boot: str | None) -> list[str]:
    """Names of the USB partitions (or whole disks with none) to look at. Empty
    when the boot disk is unknown: the scan will not guess."""
    if boot is None:
        return []
    block = sys_dir / "class" / "block"
    try:
        names = sorted(p.name for p in block.iterdir())
    except OSError:
        return []
    disks: dict[str, list[str]] = {}
    odd: set[str] = set()
    for name in names:
        real = os.path.realpath(block / name)
        if "/usb" not in real:
            continue
        if os.path.exists(os.path.join(real, "partition")):
            disk = os.path.basename(os.path.dirname(real))
            if DEVICE_RE.fullmatch(disk):
                # A partition with an odd name still makes its disk "partitioned".
                parts = disks.setdefault(disk, [])
                if DEVICE_RE.fullmatch(name):
                    parts.append(name)
                else:
                    odd.add(disk)
        elif DEVICE_RE.fullmatch(name):
            disks.setdefault(name, [])
    out: list[str] = []
    for disk, parts in sorted(disks.items()):
        if disk == boot or any(p == boot for p in parts):
            continue
        if parts:
            out.extend(parts)
        elif disk not in odd:
            out.append(disk)
    return out


def _run(cmd: list[str]) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=CMD_TIMEOUT_S)
    except (OSError, subprocess.SubprocessError) as e:
        return subprocess.CompletedProcess(cmd, 127, "", str(e))


class Scanner:
    def __init__(self, args: argparse.Namespace) -> None:
        self.sys_dir = Path(args.sys_dir)
        self.dev_dir = Path(args.dev_dir)
        self.mount_cmd = shlex.split(args.mount_cmd)
        self.umount_cmd = shlex.split(args.umount_cmd)
        self.blkid_cmd = shlex.split(args.blkid_cmd)
        self.run_dir = Path(args.run_dir)
        self.update_dir = Path(args.update_dir)
        self.keys_dir = Path(args.keys_dir)
        self.release_json = Path(args.release_json)
        self.boot_env = Path(args.boot_env)
        self.mounts = Path(args.mounts)
        self.usb_root = self.run_dir / "usb"

    # -- mounting

    def _is_mounted(self, mp: Path) -> bool:
        try:
            text = self.mounts.read_text()
        except OSError:
            return False
        want = str(mp)
        return any(len(f) > 1 and f[1] == want for f in (ln.split() for ln in text.splitlines()))

    def _mount(self, name: str) -> Path | None:
        """The mount point of NAME, mounted read-only, or None."""
        dev = self.dev_dir / name
        if not dev.exists():
            return None
        out = _run([*self.blkid_cmd, "-o", "value", "-s", "TYPE", str(dev)])
        fstype = out.stdout.strip() if out.returncode == 0 else ""
        if fstype not in FS_TYPES:
            return None
        self.usb_root.mkdir(parents=True, exist_ok=True)
        mp = self.usb_root / name
        if mp.is_symlink():
            return None
        mp.mkdir(exist_ok=True)
        if self._is_mounted(mp):
            return mp
        done = _run([*self.mount_cmd, "-o", MOUNT_OPTS, "-t", fstype, str(dev), str(mp)])
        if done.returncode != 0:
            self._drop(mp, lazy=False)
            return None
        return mp

    def _drop(self, mp: Path, lazy: bool) -> None:
        if self._is_mounted(mp) or lazy or os.path.ismount(mp):
            _run([*self.umount_cmd, *(["-l"] if lazy else []), str(mp)])
        with contextlib.suppress(OSError):
            mp.rmdir()

    # -- reading a stick

    @staticmethod
    def _regular(path: Path) -> int | None:
        try:
            st = os.lstat(path)
        except OSError:
            return None
        return st.st_size if stat.S_ISREG(st.st_mode) else None

    def _offer_files(self, mp: Path) -> list[Path]:
        found = sorted(mp.glob("*.mpeu")) + sorted(mp.glob("MPE-Update/*.mpeu"))
        return [p for p in found if self._regular(p) is not None][:MAX_OFFER_FILES]

    def _offer(self, name: str, mp: Path, path: Path, settings: dict,
               installed: int | None) -> dict | None:
        if installed is None:
            return None
        size = self._regular(path)
        try:
            src = upd.FileSource(str(path))
        except upd.InstallError:
            return None
        try:
            members, manifest, sig = upd.read_container(src)
            if size is None or any(off + n > size for off, n in members.values()):
                return None  # the file is shorter than its own headers say
            with tempfile.TemporaryDirectory(prefix="mpe-usb-") as work:
                signature = upd.check_signature(manifest, sig, self.keys_dir,
                                                self.update_dir / "trusted-keys",
                                                settings["allow_unsigned"], Path(work))
            data = upd.load_manifest(manifest, members)
            build = data["build"]
            if isinstance(build, bool) or not isinstance(build, int) or build <= installed:
                return None
            payload = sum(members[m][1] for m in upd.rel.PAYLOADS)
            return {"device": name, "path": str(mp / path.relative_to(mp)),
                    "version": str(data.get("version") or ""), "build": build,
                    "summary": str(data.get("summary") or ""), "signature": signature,
                    "payload_bytes": payload,
                    "manifest_sha256": hashlib.sha256(manifest).hexdigest()}
        except (upd.InstallError, KeyError, TypeError, ValueError, OSError):
            return None
        finally:
            src.close()

    def _keys(self, name: str, mp: Path) -> list[dict]:
        out = []
        for path in sorted((mp / "MPE-Update" / "keys").glob("*.gpg"))[:MAX_KEY_FILES]:
            size = self._regular(path)
            if size is None or size > KEY_CAP:
                continue
            try:
                with open(path, "rb") as f:
                    data = f.read(KEY_CAP + 1)
            except OSError:
                continue
            info = key_info(data)
            if info:
                out.append({"device": name, "path": str(path), **info})
        return out

    # -- the scan

    def scan_once(self) -> tuple[list[str], dict]:
        devices = list_devices(self.sys_dir, boot_disk(self.boot_env))
        settings = chk.read_settings(self.update_dir)
        rel = chk.read_json(self.release_json)
        installed = rel.get("build") if rel else None
        if isinstance(installed, bool) or not isinstance(installed, int):
            installed = None
        offers: list[dict] = []
        keys: list[dict] = []
        keep: set[str] = set()
        for name in devices:
            mp = self._mount(name)
            if mp is None:
                continue
            found = [o for o in (self._offer(name, mp, p, settings, installed)
                                 for p in self._offer_files(mp)) if o]
            kfound = self._keys(name, mp)
            if found or kfound:
                keep.add(name)
                offers += found
                keys += kfound
            else:
                self._drop(mp, lazy=False)
        try:
            leftovers = sorted(p for p in self.usb_root.iterdir() if p.name not in keep)
        except OSError:
            leftovers = []
        for mp in leftovers:
            self._drop(mp, lazy=True)
        offers.sort(key=lambda o: (-o["build"], o["path"]))
        return devices, {"schema": 1, "updated": int(time.time()), "offers": offers, "keys": keys}

    def scan(self) -> dict:
        result: dict = {}
        for _ in range(RESCANS):
            before, result = self.scan_once()
            if list_devices(self.sys_dir, boot_disk(self.boot_env)) == before:
                break
        self.run_dir.mkdir(parents=True, exist_ok=True)
        chk.write_json_atomic(self.run_dir / "usb-update.json", result)
        return result


# ------------------------------------------------------------------ trust-key

def trust_key(path: str, usb_root: Path, update_dir: Path) -> int:
    real = os.path.realpath(path)
    root = os.path.realpath(usb_root)
    if os.path.commonpath([real, root]) != root or real == root:
        print(f"mpe_usb_offer.py: {path} is not under {usb_root}", file=sys.stderr)
        return 1
    try:
        st = os.lstat(real)
        if not stat.S_ISREG(st.st_mode) or st.st_size > KEY_CAP:
            raise OSError("not a regular file of at most 64 KiB")
        with open(real, "rb") as f:
            data = f.read(KEY_CAP + 1)
    except OSError as e:
        print(f"mpe_usb_offer.py: cannot read {path}: {e}", file=sys.stderr)
        return 1
    info = key_info(data)
    if info is None or not FPR_RE.fullmatch(info["fingerprint"]):
        print(f"mpe_usb_offer.py: {path} is not a version 4 OpenPGP public key", file=sys.stderr)
        return 1
    dest_dir = update_dir / "trusted-keys"
    dest_dir.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=dest_dir, prefix=".key.")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, 0o644)
        os.replace(tmp, dest_dir / f"{info['fingerprint']}.gpg")
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise
    print(info["fingerprint"])
    return 0


# ------------------------------------------------------------------------ CLI

def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="mpe_usb_offer.py")
    ap.add_argument("cmd", choices=["scan", "trust-key"])
    ap.add_argument("path", nargs="?", help="trust-key: the key file on a mounted stick")
    # Hooks for the CI fakes; the defaults are the appliance's.
    ap.add_argument("--sys-dir", default="/sys")
    ap.add_argument("--dev-dir", default="/dev")
    ap.add_argument("--mount-cmd", default="/usr/bin/mount")
    ap.add_argument("--umount-cmd", default="/usr/bin/umount")
    ap.add_argument("--blkid-cmd", default="/usr/sbin/blkid")
    ap.add_argument("--run-dir", default=os.environ.get("MPE_RUN_DIR", "/run/mpe"))
    ap.add_argument("--update-dir", default=os.environ.get("MPE_UPDATE_DIR", "/state/mpe/update"))
    ap.add_argument("--keys-dir", default=os.environ.get("MPE_CHECK_KEYS_DIR", "/usr/share/mpe/keys"))
    ap.add_argument("--release-json", default="/usr/lib/mpe/release.json")
    ap.add_argument("--boot-env", default="/run/mpe/boot.env")
    ap.add_argument("--mounts", default="/proc/mounts")
    args = ap.parse_args(argv)
    if os.geteuid() != 0 and "--update-dir" not in (argv or sys.argv):
        print("mpe_usb_offer.py: root only", file=sys.stderr)
        return 1
    if args.cmd == "scan":
        Scanner(args).scan()
        return 0
    if not args.path:
        ap.error("trust-key needs PATH")
    return trust_key(args.path, Path(args.run_dir) / "usb", Path(args.update_dir))


if __name__ == "__main__":
    sys.exit(main())
