#!/usr/bin/env python3
"""Grow the mpe-state partition (6) to the end of the disk, then its ext4 online.

Update plan §2 "Scaling" and task 2.2. The flash image ships /state at 512 MiB;
mpe-state-grow.service runs this once on first boot (it writes a stamp on /state
and the unit skips when the stamp exists). Installed as /usr/lib/mpe/mpe-state-grow.

What it touches, and nothing else:
  - the GPT backup header, moved to the real end of the disk when the image was
    written to a larger card (sfdisk --relocate gpt-bak-std); partition entries
    are not changed by that
  - partition 6's size, through `sfdisk -N 6` with the same start, so its type,
    UUID and name stay as they are
  - the ext4 inside partition 6 (resize2fs, online)
It refuses unless partition 6 is named mpe-state, is the last partition on the
disk, and the table is GPT. It never shrinks. A second run finds nothing to do.

Usage:
  mpe-state-grow                    # the device behind /state (findmnt)
  mpe-state-grow --disk D --partition P [--dry-run] [--no-kernel] [--no-resize]
  mpe-state-grow --plan-json FILE [--total-bytes N]   # math only, prints the plan

The partition math (plan_grow) is a pure function, tested against a recorded
`sfdisk --json` (tests/test_boot_mpe.py).
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

STATE_PARTNUM = 6
STATE_NAME = "mpe-state"
ALIGN_BYTES = 4 * 1024 * 1024
#: GPT reserves 33 sectors at the end (backup entries + header) plus the header LBA.
GPT_TAIL_SECTORS = 34
STAMP = Path("/state/.mpe-state/grown")


class GrowError(RuntimeError):
    pass


@dataclass(frozen=True)
class GrowPlan:
    start: int
    old_size: int
    new_size: int  # == old_size when there is nothing to do
    sector_size: int

    @property
    def changes(self) -> bool:
        return self.new_size > self.old_size

    def sfdisk_line(self) -> str:
        return f"{self.start},{self.new_size}\n"


def _partnum(node: str) -> int | None:
    digits = ""
    for ch in reversed(node):
        if not ch.isdigit():
            break
        digits = ch + digits
    return int(digits) if digits else None


def plan_grow(table: dict) -> GrowPlan:
    """The new size of partition 6 from `sfdisk --json` output.

    `table` must already reflect the real disk end (lastlba), i.e. read after
    the backup header was relocated. Raises GrowError when the layout is not one
    this tool may touch.
    """
    pt = table.get("partitiontable", table)
    if pt.get("label") != "gpt":
        raise GrowError(f"partition table is {pt.get('label')!r}, not gpt")
    sector = int(pt.get("sectorsize", 512))
    last_lba = int(pt["lastlba"])
    parts = pt.get("partitions") or []
    by_num = {}
    for p in parts:
        n = _partnum(str(p.get("node", "")))
        if n is None:
            raise GrowError(f"cannot read a partition number from {p.get('node')!r}")
        by_num[n] = p
    if STATE_PARTNUM not in by_num:
        raise GrowError(f"no partition {STATE_PARTNUM}")
    p6 = by_num[STATE_PARTNUM]
    if p6.get("name") != STATE_NAME:
        raise GrowError(f"partition {STATE_PARTNUM} is named {p6.get('name')!r}, not {STATE_NAME!r}")
    start, size = int(p6["start"]), int(p6["size"])
    for n, p in by_num.items():
        if n != STATE_PARTNUM and int(p["start"]) + int(p["size"]) > start:
            raise GrowError(f"partition {n} ends after partition {STATE_PARTNUM} starts; it must be last")
    align = max(1, ALIGN_BYTES // sector)
    room = last_lba + 1 - start
    new_size = (room // align) * align
    if new_size <= size:
        new_size = size  # never shrink; nothing to do
    return GrowPlan(start=start, old_size=size, new_size=new_size, sector_size=sector)


def apply_table_change(old: dict, plan: GrowPlan) -> dict:
    """The table `plan` produces (for tests and --dry-run): only p6's size moves."""
    new = json.loads(json.dumps(old))
    pt = new.get("partitiontable", new)
    for p in pt["partitions"]:
        if _partnum(str(p["node"])) == STATE_PARTNUM:
            p["size"] = plan.new_size
    return new


def _run(cmd: list[str], dry: bool, **kw) -> subprocess.CompletedProcess | None:
    if dry:
        print("would run:", " ".join(cmd))
        return None
    return subprocess.run(cmd, check=True, text=True, **kw)


def _sfdisk_json(disk: str) -> dict:
    out = subprocess.run(["sfdisk", "--json", disk], check=True, text=True,
                         capture_output=True).stdout
    return json.loads(out)


def _disk_bytes(disk: str) -> int:
    fd = os.open(disk, os.O_RDONLY)
    try:
        return os.lseek(fd, 0, os.SEEK_END)
    finally:
        os.close(fd)


def backup_header_misplaced(table: dict, total_bytes: int) -> bool:
    pt = table.get("partitiontable", table)
    sector = int(pt.get("sectorsize", 512))
    return int(pt["lastlba"]) < total_bytes // sector - GPT_TAIL_SECTORS


def _state_device() -> tuple[str, str]:
    src = subprocess.run(["findmnt", "-nro", "SOURCE,FSTYPE", "/state"], text=True,
                         capture_output=True).stdout.split()
    if len(src) != 2:
        raise GrowError("/state is not mounted")
    dev, fstype = src
    if fstype != "ext4":
        raise GrowError(f"/state is {fstype} (fallback?), not the mpe-state partition")
    name = os.path.basename(os.path.realpath(dev))
    sys_part = Path("/sys/class/block") / name
    if not (sys_part / "partition").exists():
        raise GrowError(f"{dev} is not a partition")
    disk = os.path.basename(os.path.realpath(sys_part / ".."))
    return f"/dev/{disk}", f"/dev/{name}"


def grow(disk: str, part: str, *, dry: bool, kernel: bool, resize: bool) -> GrowPlan:
    table = _sfdisk_json(disk)
    if backup_header_misplaced(table, _disk_bytes(disk)):
        print(f"moving the GPT backup header to the end of {disk}")
        _run(["sfdisk", "--relocate", "gpt-bak-std", disk], dry, capture_output=True)
        if not dry:
            table = _sfdisk_json(disk)
    pt = table.get("partitiontable", table)
    if int(_partnum(part) or 0) != STATE_PARTNUM:
        raise GrowError(f"{part} is not partition {STATE_PARTNUM}")
    if dry and backup_header_misplaced(table, _disk_bytes(disk)):
        # What the relocation would give: the last usable LBA at the real end.
        sector = int(pt.get("sectorsize", 512))
        pt["lastlba"] = _disk_bytes(disk) // sector - GPT_TAIL_SECTORS
    plan = plan_grow(table)
    if not plan.changes:
        print(f"partition {STATE_PARTNUM} already fills the disk ({plan.old_size} sectors)")
    else:
        print(f"growing partition {STATE_PARTNUM}: {plan.old_size} -> {plan.new_size} sectors "
              f"({plan.new_size * plan.sector_size // 1048576} MiB)")
        # --no-reread: /state is mounted, so the whole-disk re-read would refuse;
        # sfdisk still tells the kernel about the changed partition (BLKPG).
        _run(["sfdisk", "--no-reread", "-N", str(STATE_PARTNUM), disk], dry,
             input=plan.sfdisk_line(), capture_output=True)
        if kernel:
            _run(["partx", "-u", "--nr", str(STATE_PARTNUM), disk], dry)
    if resize:
        # Always: a previous run may have grown the partition and died before this.
        _run(["resize2fs", part], dry)
    return plan


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--disk")
    ap.add_argument("--partition")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--no-kernel", action="store_true", help="skip partx (image files)")
    ap.add_argument("--no-resize", action="store_true", help="skip resize2fs")
    ap.add_argument("--no-stamp", action="store_true")
    ap.add_argument("--plan-json", help="print the plan for this sfdisk --json file")
    args = ap.parse_args(argv)
    try:
        if args.plan_json:
            plan = plan_grow(json.loads(Path(args.plan_json).read_text()))
            print(json.dumps(plan.__dict__ | {"changes": plan.changes}))
            return 0
        if args.disk or args.partition:
            if not (args.disk and args.partition):
                raise GrowError("--disk and --partition go together")
            disk, part = args.disk, args.partition
        else:
            disk, part = _state_device()
        grow(disk, part, dry=args.dry_run, kernel=not args.no_kernel,
             resize=not args.no_resize)
        if not args.dry_run and not args.no_stamp:
            STAMP.parent.mkdir(parents=True, exist_ok=True)
            STAMP.write_text("ok\n")
    except (GrowError, subprocess.CalledProcessError) as exc:
        detail = getattr(exc, "stderr", None) or ""
        print(f"mpe-state-grow: {exc} {detail}".rstrip(), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
