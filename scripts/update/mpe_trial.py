#!/usr/bin/env python3
"""The update's trial boot: start, health verdict, commit, roll back. Stdlib only.

  mpe_trial.py start      snapshot settings, install into the inactive slot, write
                          pending.json, reboot into the trial (mpe-update-install.service)
  mpe_trial.py finish     an interrupted install: check the slot marker, then trial-boot
  mpe_trial.py boot       every boot, before the MPE services
                          (mpe-update-rollback-restore.service): restore after a rollback,
                          record that a trial boot started
  mpe_trial.py decide     print what this boot should do (see decide())
  mpe_trial.py identity   trial boot: is this the slot and build pending.json names?
  mpe_trial.py commit     health passed: autoboot.txt now boots the new slot
  mpe_trial.py rollback   health failed: record why, save the journal, plain reboot
  mpe_trial.py status     one JSON line for the UI

docs/IMAGE-LAYOUT.md ("Trial boot, commit and rollback") is the contract.

Files under STATE/mpe/update/:
  pending.json        {from_slot, to_slot, build, started} while an update is open;
                      tryboot_at, trial_seen and commit_started are added as it moves
  last-result.json    {result: ok, build} or {result: rolled_back, reason, check, build}
  pre-<build>/        the settings snapshot (manifest.json + copies)
  trial-<build>.log   the trial boot's last 500 journal lines, after a failed check
"""

from __future__ import annotations

import argparse
import json
import os
import pwd
import re
import shlex
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(HERE))
import autoboot_writer as ab  # noqa: E402
import mpe_update as upd  # noqa: E402

EXIT_OK = 0
EXIT_STATE = 10      # pending.json / the boot's state does not allow this step
EXIT_USB = 11        # a USB disk could take the trial boot
EXIT_MARKER = 12     # the inactive slot's marker does not match pending.json
EXIT_AUTOBOOT = 13   # autoboot.txt could not be rewritten
EXIT_REBOOT = 14     # the reboot command failed

#: Rollback reasons the UI shows as "Rolled back: <reason>".
REASON_NOT_STARTED = "did not finish starting"
REASON_POWER = "power lost during trial"
REASON_UNFINISHED = "health check did not finish"
#: The settings snapshot: the home-relative entries of the capture list that are
#: the patch browser's stores (not libraries, Surge user data or looper clips).
SETTINGS_LIST = REPO / "config" / "platform" / "external-state-paths.list"
SETTINGS_PREFIX = ".patch_browser_"
#: Firmware boot modes (BOOT_ORDER nibbles, /chosen/bootloader/boot-mode).
USB_MODES = (4, 5)
STORAGE_MODES = (1, 4, 5, 6)


class TrialError(Exception):
    def __init__(self, code: int, message: str) -> None:
        super().__init__(message)
        self.code = code


def note(message: str) -> None:
    print(f"mpe-update: {message}", file=sys.stderr, flush=True)


def _env_cmd(name: str, default: list[str]) -> list[str]:
    raw = os.environ.get(name, "")
    return shlex.split(raw) if raw.strip() else default


@dataclass
class Ctx:
    """Every path and command the lifecycle touches; the defaults are the appliance's."""
    state_dir: Path = Path("/state")
    cmdline: Path = Path("/proc/cmdline")
    dt_bootloader: Path = field(default_factory=lambda: Path(os.environ.get(
        "MPE_DT_BOOTLOADER", "/proc/device-tree/chosen/bootloader")))
    release_json: Path = field(default_factory=lambda: Path(os.environ.get(
        "MPE_RELEASE_JSON", "/usr/lib/mpe/release.json")))
    boot_env: Path = Path("/run/mpe/boot.env")
    sys_dir: Path = Path("/sys")
    dev_root: Path = Path("/dev")
    dev_dir: Path = Path("/dev/disk/by-partlabel")
    mounts: Path = Path("/proc/self/mounts")
    etc_mpe: Path = Path("/etc/mpe")
    home: Path | None = None
    autoboot_dev: Path | None = None
    keys_dir: Path = Path("/usr/share/mpe/keys")
    current_boot: Path = Path("/boot/firmware")
    settings_list: Path = SETTINGS_LIST
    tryboot_cmd: list[str] = field(default_factory=lambda: _env_cmd(
        "MPE_UPDATE_TRYBOOT_CMD", ["systemctl", "--reboot-argument=0 tryboot", "reboot"]))
    reboot_cmd: list[str] = field(default_factory=lambda: _env_cmd(
        "MPE_UPDATE_REBOOT_CMD", ["systemctl", "reboot"]))
    journal_cmd: list[str] = field(default_factory=lambda: _env_cmd(
        "MPE_UPDATE_JOURNAL_CMD", ["journalctl", "-b", "--no-pager", "-n", "500"]))
    boot_order_cmd: list[str] = field(default_factory=lambda: _env_cmd(
        "MPE_UPDATE_BOOT_ORDER_CMD", ["rpi-eeprom-config"]))

    @property
    def update_dir(self) -> Path:
        return self.state_dir / "mpe" / "update"

    @property
    def pending_path(self) -> Path:
        return self.update_dir / "pending.json"

    @property
    def result_path(self) -> Path:
        return self.update_dir / "last-result.json"

    def snapshot_dir(self, build: int) -> Path:
        return self.update_dir / f"pre-{build}"


# ------------------------------------------------------------------ files

def read_json(path: Path) -> dict | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _fsync_dir(path: Path) -> None:
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def write_json(path: Path, data: dict) -> None:
    """Temp file, fsync, rename, fsync the directory: a power cut leaves the
    old file or the new one."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, sort_keys=True)
        f.write("\n")
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)
    _fsync_dir(path.parent)


def remove(path: Path) -> None:
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path)
    else:
        path.unlink(missing_ok=True)
    if path.parent.is_dir():
        _fsync_dir(path.parent)


# -------------------------------------------------------------- the boot

def running_slot(cmdline: Path) -> str | None:
    try:
        tokens = cmdline.read_text().split()
    except OSError:
        return None
    slots = {t.split("=", 1)[1] for t in tokens if t.startswith("mpe.slot=")}
    return slots.pop() if len(slots) == 1 and slots <= {"a", "b"} else None


def read_dt_u32(path: Path) -> int | None:
    try:
        data = path.read_bytes()
    except OSError:
        return None
    return int.from_bytes(data, "big") if len(data) == 4 else None


def trial_flag(ctx: Ctx) -> int | None:
    """1 on a trial (tryboot) boot, 0 otherwise, None when it cannot be read."""
    v = read_dt_u32(ctx.dt_bootloader / "tryboot")
    return v if v in (0, 1) else None


def release_build(ctx: Ctx) -> int | None:
    data = read_json(ctx.release_json)
    build = data.get("build") if data else None
    return build if isinstance(build, int) else None


def boot_disk(ctx: Ctx) -> str | None:
    """The disk this boot came from (mmcblk0, sda, nvme0n1), from the initramfs's boot.env."""
    try:
        text = ctx.boot_env.read_text()
    except OSError:
        return None
    m = re.search(r"^MPE_SYSTEM_DEV=/dev/(\S+)$", text, re.M)
    if not m:
        return None
    name = m.group(1)
    if re.match(r"(sd|vd|hd|xvd)", name):
        return re.sub(r"\d+$", "", name)
    return re.sub(r"p\d+$", "", name)


def _partition_name(disk: str, number: int) -> str:
    return f"{disk}p{number}" if disk[-1].isdigit() else f"{disk}{number}"


def autoboot_device(ctx: Ctx) -> Path:
    """Partition 1 of the boot disk, checked to be labelled mpe-autoboot. Not the
    by-partlabel link: with two MPE disks attached that names either of them."""
    if ctx.autoboot_dev is not None:
        return ctx.autoboot_dev
    disk = boot_disk(ctx)
    if disk is None:
        raise TrialError(EXIT_AUTOBOOT, f"cannot tell the boot disk from {ctx.boot_env}")
    part = _partition_name(disk, 1)
    try:
        uevent = (ctx.sys_dir / "class" / "block" / part / "uevent").read_text()
    except OSError as e:
        raise TrialError(EXIT_AUTOBOOT, f"cannot read the label of {part}: {e}") from e
    if "PARTNAME=mpe-autoboot" not in uevent.split():
        raise TrialError(EXIT_AUTOBOOT, f"{part} is not labelled mpe-autoboot")
    return ctx.dev_root / part


# ------------------------------------------------------- state machine

def decide(pending: dict | None, trial: int | None, running: str | None,
           result: dict | None) -> tuple[str, str]:
    """(action, reason) for this boot.

    Actions: nothing; check (run the health check, which ends in commit or
    rollback); commit (autoboot.txt boots the new slot); rollback (record,
    plain reboot); restore (on the old slot: put the settings snapshot back and
    close the update); interrupted (the new slot is written, the trial did not
    finish: the UI offers "finish")."""
    if pending is None or running not in ("a", "b"):
        return "nothing", ""
    if result is not None and result.get("build") != pending.get("build"):
        result = None  # an earlier update's record
    outcome = result.get("result") if result else None
    to_slot = pending.get("to_slot")
    on_target = running == to_slot

    if trial == 1:
        if not on_target:
            return "rollback", f"the trial boot started slot {running}, not slot {to_slot}"
        if outcome == "ok":
            return "commit", ""          # the commit was cut off after it recorded
        if outcome == "rolled_back":
            return "rollback", result.get("reason") or "health check failed"
        return "check", ""
    if on_target:
        if trial is None:
            return "nothing", "cannot tell whether this is a trial boot"
        # Booted as the default without the trial flag: autoboot.txt already names
        # this slot, which only a commit writes.
        return "commit", ""
    # The old slot.
    if outcome == "rolled_back":
        return "restore", result.get("reason") or "health check failed"
    if outcome == "ok" or pending.get("commit_started"):
        # The commit's sector write did not land: the old sector booted.
        return "interrupted", "the switch to the new version did not finish"
    if not pending.get("tryboot_at"):
        return "interrupted", ""         # no trial was started
    if pending.get("trial_seen"):
        return "restore", REASON_POWER
    return "restore", REASON_NOT_STARTED


def current(ctx: Ctx) -> tuple[str, str, dict | None]:
    pending = read_json(ctx.pending_path)
    action, reason = decide(pending, trial_flag(ctx), running_slot(ctx.cmdline),
                            read_json(ctx.result_path))
    return action, reason, pending


# -------------------------------------------------------- the snapshot

def appliance_home(ctx: Ctx) -> Path | None:
    if ctx.home is not None:
        return ctx.home
    user = os.environ.get("MPE_PI_USER", "")
    if not user:
        try:
            for line in (ctx.etc_mpe / "mpe.env").read_text().splitlines():
                if line.startswith("MPE_PI_USER="):
                    user = line.split("=", 1)[1].strip().strip("\"'")
        except OSError:
            pass
    if not user:
        return None
    try:
        return Path(pwd.getpwnam(user).pw_dir)
    except KeyError:
        return None


def settings_names(list_path: Path) -> list[str]:
    names = []
    for raw in list_path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if line.startswith(SETTINGS_PREFIX) and "/" not in line:
            names.append(line)
    return names


def _copy(src: Path, dst: Path) -> dict:
    st = src.stat()
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(src, dst)
    return {"mode": st.st_mode & 0o7777, "uid": st.st_uid, "gid": st.st_gid}


def take_snapshot(ctx: Ctx, build: int) -> Path:
    """Copy the settings files into STATE/mpe/update/pre-<build>/. Replaces an
    earlier snapshot for the same build only once the new one is complete."""
    final = ctx.snapshot_dir(build)
    tmp = final.with_name(final.name + ".tmp")
    if tmp.exists():
        shutil.rmtree(tmp)
    tmp.mkdir(parents=True)
    entries: list[dict] = []
    home = appliance_home(ctx)
    if home is not None:
        for name in settings_names(ctx.settings_list):
            src = home / name
            if src.is_symlink() or (src.exists() and not src.is_file()):
                continue  # a directory (the *_backups folders) or a link: not a setting
            if src.is_file():
                entries.append({"path": str(src), "copy": f"home/{name}",
                                **_copy(src, tmp / "home" / name)})
            else:
                entries.append({"path": str(src), "absent": True})
    else:
        note("WARNING: no appliance user (MPE_PI_USER): the patch browser's settings are "
             "not in the snapshot")
    for root, tag in ((ctx.etc_mpe, "etc-mpe"), (ctx.state_dir / "boot", "state-boot")):
        if not root.is_dir():
            continue
        for src in sorted(root.rglob("*")):
            if src.is_file() and not src.is_symlink():
                rel = src.relative_to(root)
                entries.append({"path": str(src), "copy": f"{tag}/{rel}",
                                **_copy(src, tmp / tag / rel)})
    write_json(tmp / "manifest.json", {"build": build, "entries": entries})
    if final.exists():
        shutil.rmtree(final)
    os.replace(tmp, final)
    _fsync_dir(final.parent)
    return final


def restore_snapshot(snap: Path) -> int:
    """Put every file of the snapshot back where it came from (atomically, with
    its mode and owner); remove listed settings files that did not exist then.
    Files in /etc/mpe or /state/boot that are not in the snapshot are left alone.
    Returns the number of files restored."""
    manifest = read_json(snap / "manifest.json")
    if manifest is None:
        raise TrialError(EXIT_STATE, f"{snap}/manifest.json is missing or unreadable")
    count = 0
    for e in manifest.get("entries", []):
        dst = Path(e["path"])
        if e.get("absent"):
            if dst.is_file() and not dst.is_symlink():
                dst.unlink()
            continue
        dst.parent.mkdir(parents=True, exist_ok=True)
        tmp = dst.with_name(f".{dst.name}.mpe-restore")
        shutil.copyfile(snap / e["copy"], tmp)
        if os.geteuid() == 0:
            os.chown(tmp, e["uid"], e["gid"])
        os.chmod(tmp, e["mode"])
        with open(tmp, "rb") as f:
            os.fsync(f.fileno())
        os.replace(tmp, dst)
        count += 1
    return count


# ---------------------------------------------------------- USB guard

def boot_order(ctx: Ctx) -> list[int] | None:
    """BOOT_ORDER's modes in the order the firmware tries them, None if unknown."""
    try:
        p = subprocess.run(ctx.boot_order_cmd, capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.SubprocessError):
        return None
    if p.returncode != 0:
        return None
    found = re.findall(r"^\s*BOOT_ORDER=(0x[0-9a-fA-F]+)\s*$", p.stdout, re.M)
    if not found:
        return None
    value, modes = int(found[-1], 16), []
    while value:
        modes.append(value & 0xF)
        value >>= 4
    return modes


def _has_fat_boot_sector(dev: Path) -> bool:
    try:
        with open(dev, "rb") as f:
            bs = f.read(512)
    except OSError:
        return True  # cannot tell: treat as bootable
    return len(bs) == 512 and bs[510:512] == b"\x55\xaa" and (
        bs[54:57] == b"FAT" or bs[82:87] == b"FAT32")


def bootable_usb_disks(ctx: Ctx, exclude: str | None) -> list[str]:
    """USB disks other than EXCLUDE with a FAT filesystem on the disk or on a
    partition: what the firmware's USB boot could start."""
    out = []
    block = ctx.sys_dir / "block"
    if not block.is_dir():
        return out
    for disk in sorted(block.iterdir()):
        if disk.name == exclude or "/usb" not in os.path.realpath(disk):
            continue
        names = [disk.name] + sorted(p.name for p in disk.iterdir()
                                     if (p / "partition").exists())
        if any(_has_fat_boot_sector(ctx.dev_root / n) for n in names):
            out.append(disk.name)
    return out


def usb_guard(ctx: Ctx) -> None:
    """Refuse when a USB disk could boot instead of the trial slot: USB comes
    first among BOOT_ORDER's storage modes (or this boot is itself from USB), and
    a bootable USB disk other than the boot disk is attached. An unknown
    BOOT_ORDER counts as USB first."""
    others = bootable_usb_disks(ctx, boot_disk(ctx))
    if not others:
        return
    order = boot_order(ctx)
    storage = [m for m in (order or []) if m in STORAGE_MODES]
    mode = read_dt_u32(ctx.dt_bootloader / "boot-mode")
    usb_first = order is None or not storage or storage[0] in USB_MODES or mode in USB_MODES
    if usb_first:
        why = "BOOT_ORDER could not be read" if order is None else "USB boots first"
        raise TrialError(EXIT_USB, f"{why} and a bootable USB disk is attached "
                         f"({', '.join(others)}): unplug it, then try again")


# --------------------------------------------------------------- steps

def _run(cmd: list[str], what: str) -> None:
    note(f"{what}: {shlex.join(cmd)}")
    try:
        p = subprocess.run(cmd, capture_output=True, text=True)
    except OSError as e:
        raise TrialError(EXIT_REBOOT, f"{what} failed: {e}") from e
    if p.returncode != 0:
        raise TrialError(EXIT_REBOOT, f"{what} failed ({p.returncode}): {p.stderr.strip()}")


def tryboot(ctx: Ctx, pending: dict) -> None:
    """Record the trial, then reboot into it. tryboot_at is set only once the
    guard has passed, and taken back if the reboot command fails, so it means
    "the trial reboot was issued"."""
    usb_guard(ctx)
    for key in ("tryboot_at", "trial_seen", "commit_started"):
        pending.pop(key, None)
    pending["tryboot_at"] = int(time.time())
    write_json(ctx.pending_path, pending)
    os.sync()
    try:
        _run(ctx.tryboot_cmd, "trial reboot")
    except TrialError:
        pending.pop("tryboot_at", None)
        write_json(ctx.pending_path, pending)
        raise


def read_marker(boot_dev: Path) -> dict | None:
    p = subprocess.run(["mtype", "-i", str(boot_dev), f"::{upd.MARKER}"], capture_output=True,
                       text=True, env=upd.MTOOLS_ENV, stdin=subprocess.DEVNULL)
    if p.returncode != 0:
        return None
    try:
        data = json.loads(p.stdout)
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def check_marker(ctx: Ctx, pending: dict) -> None:
    to_slot = pending.get("to_slot")
    running = running_slot(ctx.cmdline)
    if running is None or to_slot == running or to_slot not in ("a", "b"):
        raise TrialError(EXIT_STATE, f"pending.json names slot {to_slot!r}, the running slot "
                         f"is {running!r}")
    marker = read_marker(ctx.dev_dir / f"mpe-boot-{to_slot}")
    if not marker or marker.get("slot") != to_slot or marker.get("build") != pending.get("build"):
        raise TrialError(EXIT_MARKER, f"slot {to_slot} does not hold build "
                         f"{pending.get('build')} (marker: {marker}); install it again")


def install_args(ctx: Ctx, source: str, rate: int) -> argparse.Namespace:
    return argparse.Namespace(
        source=source, allow_unsigned=False, rate=rate, cmdline=str(ctx.cmdline),
        dev_dir=str(ctx.dev_dir), keys_dir=str(ctx.keys_dir), trusted_keys_dir=None,
        state_dir=str(ctx.state_dir), current_boot=str(ctx.current_boot), work_dir=None,
        mounts=str(ctx.mounts), net_wait=upd.NET_WAIT_S)


def release_build_of(source: str) -> int:
    """The build a release names, read before its signature is checked: used only
    to name the snapshot. The installer checks the signature itself."""
    src = upd.open_source(source)
    try:
        _, manifest, _ = upd.read_container(src)
    finally:
        src.close()
    try:
        build = json.loads(manifest)["build"]
    except (ValueError, KeyError, TypeError) as e:
        raise TrialError(EXIT_STATE, f"{source}: no build in the manifest") from e
    if not isinstance(build, int) or build <= 0:
        raise TrialError(EXIT_STATE, f"{source}: build {build!r} is not a positive integer")
    return build


def start(ctx: Ctx, source: str, rate: int = 0) -> int:
    running = running_slot(ctx.cmdline)
    if running is None:
        raise TrialError(EXIT_STATE, f"{ctx.cmdline} names no running slot: not an A/B image")
    if trial_flag(ctx) == 1:
        raise TrialError(EXIT_STATE, "this is a trial boot: an update is being checked")
    usb_guard(ctx)
    build = release_build_of(source)
    snap = take_snapshot(ctx, build)
    note(f"settings snapshot: {snap}")
    try:
        code = upd.install(install_args(ctx, source, rate))
    except upd.InstallError:
        remove(snap)
        raise
    if code != upd.EXIT_OK:
        remove(snap)
        return code
    to_slot = "b" if running == "a" else "a"
    pending = {"from_slot": running, "to_slot": to_slot, "build": build,
               "started": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    write_json(ctx.pending_path, pending)
    remove(ctx.result_path)  # the earlier update's record: this attempt replaces it
    tryboot(ctx, pending)
    return EXIT_OK


def finish(ctx: Ctx) -> int:
    action, _, pending = current(ctx)
    if action != "interrupted" or pending is None:
        raise TrialError(EXIT_STATE, f"no interrupted install to finish (this boot: {action})")
    check_marker(ctx, pending)
    take_snapshot(ctx, pending["build"])  # the settings as they are now
    for key in ("interrupted", "restored"):
        pending.pop(key, None)
    tryboot(ctx, pending)
    return EXIT_OK


def identity(ctx: Ctx) -> list[str]:
    """What is wrong with this boot as the trial of pending.json's build."""
    pending = read_json(ctx.pending_path) or {}
    problems = []
    running, trial, build = running_slot(ctx.cmdline), trial_flag(ctx), release_build(ctx)
    if running != pending.get("to_slot"):
        problems.append(f"running slot {running}, expected {pending.get('to_slot')}")
    if trial != 1:
        problems.append(f"the trial flag is {trial}, not 1")
    if build != pending.get("build"):
        problems.append(f"release build {build}, expected {pending.get('build')}")
    return problems


def commit(ctx: Ctx) -> int:
    action, _, pending = current(ctx)
    if action != "commit" and action != "check":
        raise TrialError(EXIT_STATE, f"nothing to commit (this boot: {action})")
    assert pending is not None
    if not pending.get("commit_started"):
        pending["commit_started"] = int(time.time())
        write_json(ctx.pending_path, pending)
    dev = autoboot_device(ctx)
    mounted = upd.mounted_sources(ctx.mounts)
    if os.path.realpath(dev) in mounted:
        raise TrialError(EXIT_AUTOBOOT, f"{dev} is mounted: refusing to write its sectors")
    try:
        changed = ab.write(dev, ab.SLOT_PARTITION[pending["to_slot"]])
    except (ab.AutobootError, OSError) as e:
        raise TrialError(EXIT_AUTOBOOT, f"cannot rewrite autoboot.txt on {dev}: {e}") from e
    note(f"autoboot.txt {'now boots' if changed else 'already boots'} slot {pending['to_slot']}")
    write_json(ctx.result_path, {"result": "ok", "build": pending["build"]})
    remove(ctx.snapshot_dir(pending["build"]))
    remove(ctx.pending_path)
    return EXIT_OK


def rollback(ctx: Ctx, check: str | None, reason: str | None, if_unresolved: bool) -> int:
    action, decided_reason, pending = current(ctx)
    if if_unresolved and action != "check":
        return EXIT_OK  # committed, already rolled back, or not a trial
    if action not in ("check", "rollback"):
        raise TrialError(EXIT_STATE, f"nothing to roll back (this boot: {action})")
    assert pending is not None
    build = pending["build"]
    previous = read_json(ctx.result_path) or {}
    if previous.get("build") != build:
        previous = {}
    result = {"result": "rolled_back", "build": build,
              "reason": reason or previous.get("reason") or decided_reason
              or (REASON_UNFINISHED if if_unresolved else "health check failed"),
              "check": check or previous.get("check") or ("deadline" if if_unresolved else "")}
    write_json(ctx.result_path, result)
    try:
        p = subprocess.run(ctx.journal_cmd, capture_output=True, text=True, timeout=60)
        log = p.stdout + (p.stderr if p.returncode else "")
    except (OSError, subprocess.SubprocessError) as e:
        log = f"journal unavailable: {e}\n"
    log_path = ctx.update_dir / f"trial-{build}.log"
    log_path.write_text(log, encoding="utf-8")
    with open(log_path, "rb") as f:
        os.fsync(f.fileno())
    note(f"rolled back: {result['reason']} ({result['check']}); rebooting into slot "
         f"{pending.get('from_slot')}")
    os.sync()
    _run(ctx.reboot_cmd, "reboot")
    return EXIT_OK


def boot(ctx: Ctx) -> int:
    """Every boot, before the MPE services start."""
    action, reason, pending = current(ctx)
    note(f"this boot: {action}{f' ({reason})' if reason else ''}")
    if pending is None:
        return EXIT_OK
    if action == "check" and not pending.get("trial_seen"):
        pending["trial_seen"] = int(time.time())
        write_json(ctx.pending_path, pending)
    elif action == "restore":
        snap = ctx.snapshot_dir(pending["build"])
        restored = restore_snapshot(snap) if snap.is_dir() else None
        previous = read_json(ctx.result_path) or {}
        check = previous.get("check", "") if previous.get("build") == pending["build"] else ""
        write_json(ctx.result_path, {"result": "rolled_back", "build": pending["build"],
                                     "reason": reason, "check": check,
                                     "restored": restored is not None})
        note(f"rolled back: {reason}; {restored if restored is not None else 'no'} "
             "settings files restored")
        remove(snap)
        remove(ctx.pending_path)
    elif action == "interrupted" and pending.get("tryboot_at"):
        # A trial ran but its commit did not land: the settings it may have
        # changed go back, once, and the install waits for "finish".
        snap = ctx.snapshot_dir(pending["build"])
        if snap.is_dir():
            restore_snapshot(snap)
        for key in ("tryboot_at", "trial_seen", "commit_started"):
            pending.pop(key, None)
        pending["interrupted"] = reason
        write_json(ctx.pending_path, pending)
        if (read_json(ctx.result_path) or {}).get("result") == "ok":
            remove(ctx.result_path)
    return EXIT_OK


def status(ctx: Ctx) -> dict:
    action, reason, pending = current(ctx)
    if pending is not None:
        if action == "interrupted":
            return {"state": "interrupted", "build": pending.get("build"),
                    "message": "Install interrupted. Tap to finish"}
        return {"state": "in-progress", "build": pending.get("build"), "action": action}
    result = read_json(ctx.result_path)
    if result and result.get("result") == "rolled_back":
        return {"state": "rolled_back", "build": result.get("build"),
                "message": f"Rolled back: {result.get('reason')}"}
    if result and result.get("result") == "ok":
        return {"state": "ok", "build": result.get("build")}
    return {"state": "idle"}


# ---------------------------------------------------------------- main

def _ctx(a: argparse.Namespace) -> Ctx:
    ctx = Ctx(state_dir=Path(a.state_dir))
    for name in ("cmdline", "boot_env", "dev_dir", "mounts", "etc_mpe", "home", "autoboot_dev"):
        value = getattr(a, name)
        if value is not None:
            setattr(ctx, name, Path(value))
    return ctx


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="mpe_trial.py", description=__doc__.split("\n")[0])
    ap.add_argument("--state-dir", default="/state")
    ap.add_argument("--cmdline", default=None, help="default /proc/cmdline")
    ap.add_argument("--boot-env", default=None, help="default /run/mpe/boot.env")
    ap.add_argument("--dev-dir", default=None, help="default /dev/disk/by-partlabel")
    ap.add_argument("--mounts", default=None, help="default /proc/self/mounts")
    ap.add_argument("--etc-mpe", default=None, help="default /etc/mpe")
    ap.add_argument("--home", default=None, help="default: MPE_PI_USER's home")
    ap.add_argument("--autoboot-dev", default=None,
                    help="default: partition 1 of the boot disk, checked to be mpe-autoboot")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("start")
    p.add_argument("--request", default="/run/mpe/update-request.json",
                   help='JSON {"source": URL or path}; only the source is read from it')
    p.add_argument("--source", default=None, help="instead of --request")
    p.add_argument("--rate", type=int, default=0, metavar="BYTES_PER_S")
    sub.add_parser("finish")
    sub.add_parser("boot")
    sub.add_parser("decide")
    sub.add_parser("identity")
    sub.add_parser("commit")
    p = sub.add_parser("rollback")
    p.add_argument("--check", default=None)
    p.add_argument("--reason", default=None)
    p.add_argument("--if-unresolved", action="store_true",
                   help="only when a trial is still open (the health unit's ExecStopPost)")
    sub.add_parser("status")
    a = ap.parse_args(argv)
    ctx = _ctx(a)
    try:
        if a.cmd == "start":
            source = a.source or (read_json(Path(a.request)) or {}).get("source")
            if not isinstance(source, str) or not source:
                raise TrialError(EXIT_STATE, f"no source in {a.request}")
            return start(ctx, source, a.rate)
        if a.cmd == "finish":
            return finish(ctx)
        if a.cmd == "boot":
            return boot(ctx)
        if a.cmd == "decide":
            action, reason, _ = current(ctx)
            print(action)
            if reason:
                note(reason)
            return EXIT_OK
        if a.cmd == "identity":
            problems = identity(ctx)
            for line in problems:
                print(line)
            return 1 if problems else EXIT_OK
        if a.cmd == "commit":
            return commit(ctx)
        if a.cmd == "rollback":
            return rollback(ctx, a.check, a.reason, a.if_unresolved)
        print(json.dumps(status(ctx), sort_keys=True))
        return EXIT_OK
    except (TrialError, upd.InstallError) as e:
        note(f"FAILED: {e}")
        return e.code


if __name__ == "__main__":
    sys.exit(main())
