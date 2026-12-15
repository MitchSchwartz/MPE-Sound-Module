#!/usr/bin/env python3
"""Rewrite autoboot.txt in place: one 512-byte sector, nothing else. Stdlib only.

autoboot.txt is exactly 512 bytes (docs/IMAGE-LAYOUT.md), so its contents fill
the first sector of the one cluster it owns on partition 1 (mpe-autoboot). This
module finds that sector by reading the FAT boot sector and the root directory,
then overwrites only those 512 bytes, with O_DIRECT|O_SYNC where the device
allows it (the equivalent of `dd conv=notrunc oflag=direct,sync`), and reads
them back. The FAT, the directory entry, the file size and the cluster chain are
never written, so a power cut leaves either the old sector or the new one, and
both are a valid autoboot.txt.

The partition must not be mounted: a mounted vfat would cache the old contents
and could write them back. On the appliance partition 1 is never mounted.

  autoboot_writer.py show DEVICE
  autoboot_writer.py write DEVICE --default {2,3}
"""

from __future__ import annotations

import argparse
import mmap
import os
import re
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "image"))
import mpe_release as rel  # noqa: E402

SECTOR = rel.AUTOBOOT_SIZE  # 512
NAME_83 = b"AUTOBOOTTXT"
#: Which boot partition each slot boots from (IMAGE-LAYOUT.md "Partitions").
SLOT_PARTITION = {"a": 2, "b": 3}


class AutobootError(Exception):
    pass


def _u16(b: bytes, off: int) -> int:
    return struct.unpack_from("<H", b, off)[0]


def _u32(b: bytes, off: int) -> int:
    return struct.unpack_from("<I", b, off)[0]


def _pread(fd: int, offset: int, n: int) -> bytes:
    data = os.pread(fd, n, offset)
    if len(data) != n:
        raise AutobootError(f"short read at {offset}")
    return data


def locate(fd: int) -> tuple[int, int]:
    """(byte offset of autoboot.txt's first data sector, its size in the directory).

    FAT12/16 keep the root directory in a fixed region; FAT32 keeps it in a
    cluster chain starting at the boot sector's root cluster."""
    bs = _pread(fd, 0, SECTOR)
    if bs[510:512] != b"\x55\xaa":
        raise AutobootError("no FAT boot sector (missing 0x55AA signature)")
    bps, spc = _u16(bs, 11), bs[13]
    reserved, nfats, root_entries = _u16(bs, 14), bs[16], _u16(bs, 17)
    fatsz = _u16(bs, 22) or _u32(bs, 36)
    if bps not in (512, 1024, 2048, 4096) or spc == 0 or nfats == 0 or fatsz == 0:
        raise AutobootError("the boot sector does not describe a FAT filesystem")
    fat32 = root_entries == 0 and _u16(bs, 22) == 0
    root_sectors = (root_entries * 32 + bps - 1) // bps
    data_start = (reserved + nfats * fatsz + root_sectors) * bps
    cluster = spc * bps

    def cluster_offset(n: int) -> int:
        return data_start + (n - 2) * cluster

    if fat32:
        regions, clus, seen = [], _u32(bs, 44) & 0x0FFFFFFF, set()
        while 2 <= clus < 0x0FFFFFF8 and clus not in seen:
            seen.add(clus)
            regions.append((cluster_offset(clus), cluster))
            clus = _u32(_pread(fd, reserved * bps + clus * 4, 4), 0) & 0x0FFFFFFF
    else:
        regions = [((reserved + nfats * fatsz) * bps, root_sectors * bps)]

    for off, length in regions:
        block = _pread(fd, off, length)
        for e in range(0, length, 32):
            ent = block[e:e + 32]
            if ent[0] == 0x00:
                raise AutobootError("autoboot.txt is not in the root directory")
            attr = ent[11]
            if ent[0] == 0xE5 or attr == 0x0F or attr & 0x18:
                continue  # deleted, long-name part, volume label or directory
            if ent[:11] == NAME_83:
                first = _u16(ent, 26) | ((_u16(ent, 20) << 16) if fat32 else 0)
                if first < 2:
                    raise AutobootError("autoboot.txt has no data cluster")
                return cluster_offset(first), _u32(ent, 28)
    raise AutobootError("autoboot.txt is not in the root directory")


_BODY = re.compile(rb"\A\[all\]\ntryboot_a_b=1\nboot_partition=([23])\n"
                   rb"\[tryboot\]\nboot_partition=([23])\n")


def parse(data: bytes) -> tuple[int, int]:
    """(default, tryboot) boot partitions of a 512-byte autoboot.txt."""
    m = _BODY.match(data)
    if len(data) != SECTOR or not m or m.group(1) == m.group(2):
        raise AutobootError("the sector is not an MPE autoboot.txt")
    return int(m.group(1)), int(m.group(2))


class _Device:
    """The partition, opened for one aligned sector of I/O."""

    def __init__(self, path: Path, write: bool) -> None:
        flags = (os.O_RDWR | os.O_SYNC if write else os.O_RDONLY) | os.O_CLOEXEC
        self.direct = False
        if hasattr(os, "O_DIRECT"):
            try:
                self.fd = os.open(path, flags | os.O_DIRECT)
                self.direct = True
            except OSError:
                pass
        if not self.direct:
            try:
                self.fd = os.open(path, flags)
            except OSError as e:
                raise AutobootError(f"cannot open {path}: {e}") from e
        self.buf = mmap.mmap(-1, mmap.PAGESIZE)  # page-aligned, as O_DIRECT needs

    def read_sector(self, offset: int) -> bytes:
        view = memoryview(self.buf)[:SECTOR]
        try:
            if os.preadv(self.fd, [view], offset) != SECTOR:
                raise AutobootError(f"short read at {offset}")
            return bytes(view)
        finally:
            view.release()

    def write_sector(self, offset: int, data: bytes) -> None:
        view = memoryview(self.buf)[:SECTOR]
        try:
            view[:] = data
            if os.pwritev(self.fd, [view], offset) != SECTOR:
                raise AutobootError(f"short write at {offset}")
        finally:
            view.release()
        os.fsync(self.fd)
        if not self.direct and hasattr(os, "posix_fadvise"):
            os.posix_fadvise(self.fd, 0, 0, os.POSIX_FADV_DONTNEED)

    def close(self) -> None:
        os.close(self.fd)
        self.buf.close()


def _locate_path(path: Path) -> tuple[int, int]:
    """locate() through a buffered descriptor. The FAT and directory reads are
    unaligned, which an O_DIRECT descriptor refuses on a real block device
    (EINVAL, found on a Pi 5): only the one aligned sector goes through O_DIRECT."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_CLOEXEC)
    except OSError as e:
        raise AutobootError(f"cannot open {path}: {e}") from e
    try:
        return locate(fd)
    finally:
        os.close(fd)


def read(path: Path) -> tuple[int, int]:
    """(default, tryboot) as autoboot.txt on PATH says now."""
    offset, size = _locate_path(path)
    if size != SECTOR:
        raise AutobootError(f"autoboot.txt is {size} bytes, not {SECTOR}")
    dev = _Device(path, write=False)
    try:
        return parse(dev.read_sector(offset))
    finally:
        dev.close()


def write(path: Path, default: int) -> bool:
    """Make DEFAULT the default boot partition and the other one [tryboot].
    False when autoboot.txt already says so (nothing written)."""
    want = rel.autoboot_txt(default, 5 - default)  # 2 <-> 3
    offset, size = _locate_path(path)
    if size != SECTOR:
        raise AutobootError(f"autoboot.txt is {size} bytes, not {SECTOR}: refusing to "
                            "rewrite it in place")
    dev = _Device(path, write=True)
    try:
        current = dev.read_sector(offset)
        parse(current)  # refuse to overwrite a sector that is not autoboot.txt
        if current == want:
            return False
        dev.write_sector(offset, want)
        if dev.read_sector(offset) != want:
            raise AutobootError("autoboot.txt does not read back as written")
        return True
    finally:
        dev.close()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="autoboot_writer.py", description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("show")
    p.add_argument("device", type=Path)
    p = sub.add_parser("write")
    p.add_argument("device", type=Path)
    p.add_argument("--default", type=int, choices=(2, 3), required=True)
    a = ap.parse_args(argv)
    try:
        if a.cmd == "show":
            default, tryboot = read(a.device)
            print(f"boot_partition={default} tryboot={tryboot}")
        else:
            changed = write(a.device, a.default)
            print("written" if changed else "unchanged")
    except AutobootError as e:
        print(f"autoboot_writer: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
