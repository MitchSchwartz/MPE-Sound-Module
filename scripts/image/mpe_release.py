#!/usr/bin/env python3
"""The A/B image's shared values and the .mpeu container. Stdlib only.

docs/IMAGE-LAYOUT.md is the contract; this module is its one copy in code. The
release tooling (make-release.sh, make-flash-image.sh) calls the CLI below, and
the installer that comes later can import it.

Subcommands:
  manifest  --release-json F --member NAME=PATH ... [--source NAME=PATH ...]
            [--summary S] [--min-bootloader V] --out manifest.json
  pack      --out FILE.mpeu --member NAME=PATH ... (in container order)
  verify    FILE.mpeu                 offsets, sizes, sha256 and chunk hashes
  extract   FILE.mpeu MEMBER OUT      one member, hash-checked
  show      FILE.mpeu KEY             one top-level manifest field
  autoboot  [--default 2] [--tryboot 3]          prints autoboot.txt (512 bytes)
  cmdline-template [--require F] CMDLINE.TXT     prints cmdline.txt.in
            (F: the boot side's cmdline.mpe; its tokens replace same-key ones)
  config-txt --lines F CONFIG.TXT     prints CONFIG with F's lines before the
            final [all] + include mpe-device.txt (F: config.txt.mpe)
  slot-cmdline --template F --slot a|b [--extra F]
            (boot=, root=, init= and mpe.* tokens in the extra file are dropped)
  firstboot-units                     Pi OS first-boot units the seal masks
  slot-marker --slot a|b --manifest F
  layout                              prints the partition table, one per line
  sfdisk-script --size BYTES          prints the sfdisk input for a flash image
  scan      --root DIR --regex RE [--exclude PATTERN ...] [--denylist F]
            leak scan: prints each offending file, exit 1 if any, 2 if a file
            could not be read (an unread file is never reported clean)
  dpkg-packages ROOT                  installed packages: name, version, source
  credentials [--root R] [--boot B ...] [--files]
            the build device's credentials still present (cloud-init seed and
            state, netplan, Imager boot files, unlocked /etc/shadow hashes,
            cloud-init not disabled): one line each, exit 1 if any. --files
            prints only the paths the seal removes, exit 0
  lock-shadow --root R [--dry-run]    every password hash in R's shadow files
            becomes '*' (accounts kept); prints "/FILE: NAME" per entry
  state-owners --squashfs F --prefix P --image EXT4 [--add REL:UID:GID:MODE ...]
            give EXT4 (made with mke2fs -d from an unprivileged extraction of P)
            the squashfs's real owners and modes, then read every inode back
  package-list --root R               the root's installed packages, in the
            release's package-list format (dpkg-query --admindir)
  base-pin  [--field F] FILE          check a config/platform/base-image.* pin
            ("-" reads stdin); prints FIELD (default sha256)
  identity  --root R --repo REPO [--manifest F] [--no-dpkg-query]
            the release identity: built_by is offline, the base image sha
            equals the pin at release.json's git_sha in REPO, the package list
            matches its hash (and the root's dpkg database); with --manifest,
            the manifest names the same release. One line per problem, exit 1
  base-list --root R [--exclude PATTERN ...]
            every directory, file and symlink in R, one path per line: the
            base image's recorded list for the allowlist guard
  allowlist --root R --base-list F [--allowed-paths F] [--allowed-generated F]
            [--units-from CONFIG_DIR] [--exclude PATTERN ...]
            every path in R not from the base image, a package, the build or
            the allowlist, one per line, exit 1 if any
  check-parts --dir D                 the loose parts of an unsigned release
            (make-release.sh --no-sign) against their manifest: sizes, sha256,
            chunk hashes and the payload offsets the container will have
"""

from __future__ import annotations

import argparse
import fnmatch
import hashlib
import json
import os
import re
import subprocess
import sys
import tarfile
from pathlib import Path

MiB = 1024 * 1024
GiB = 1024 * MiB
SECTOR = 512
ALIGN = 4 * MiB

#: GitHub's per-asset limit. make-release refuses an output at or over it.
#: MPE_RELEASE_MAX_BYTES overrides it (tests fake a small limit with it).
ASSET_LIMIT = 2 * GiB

#: Chunk size for resumable writes. MPE_RELEASE_CHUNK_BYTES overrides it (tests).
CHUNK_SIZE = 32 * MiB

#: Container member order. The payloads come first so their offsets do not
#: depend on the manifest.
MEMBERS = ("system.squashfs", "boot.tar", "manifest.json", "manifest.json.sig")
PAYLOADS = MEMBERS[:2]

FAT_TYPE = "EBD0A0A2-B9E5-4433-87C0-68B6B72699C7"    # Microsoft basic data
LINUX_TYPE = "0FC63DAF-8483-4772-8E79-3D69D8477DE4"  # Linux filesystem

#: (number, PARTLABEL, size in bytes, type GUID, filesystem)
PARTITIONS = (
    (1, "mpe-autoboot", 64 * MiB, FAT_TYPE, "vfat16"),
    (2, "mpe-boot-a", 256 * MiB, FAT_TYPE, "vfat32"),
    (3, "mpe-boot-b", 256 * MiB, FAT_TYPE, "vfat32"),
    (4, "mpe-system-a", 4 * GiB, LINUX_TYPE, "squashfs"),
    (5, "mpe-system-b", 4 * GiB, LINUX_TYPE, "squashfs"),
    (6, "mpe-state", 512 * MiB, LINUX_TYPE, "ext4"),
)
FIRST_OFFSET = 4 * MiB

#: The smallest card sold as 16 GB is above this.
MIN_CARD_BYTES = 15_000_000_000

#: Room the backup GPT needs at the end of the disk (33 sectors), rounded up.
GPT_TAIL = 1 * MiB

HYGIENE_TOKENS = ("irqaffinity=0,1", "threadirqs", "video=HDMI-A-1:d", "video=HDMI-A-2:d")
#: Token prefixes the image's cmdline.txt.in never carries.
STRIP_PREFIXES = ("root=", "rootfstype=", "init=", "boot=", "mpe.", "systemd.run=",
                  "systemd.run_success_action=", "systemd.unit=")
#: Tokens a cmdline.txt.extra may not carry: a later boot= overrides boot=mpe and
#: the initramfs panics; root=/init= and mpe.* would redirect the boot the same way.
EXTRA_FORBIDDEN_PREFIXES = ("boot=", "root=", "init=", "mpe.")
#: Where the boot side (task 2.2) installs the lines the image's boot files must
#: carry (config/boot-mpe/cmdline.mpe and config.txt.mpe in the repo). Read from
#: the sealed root, so there is one copy of them.
BOOT_REFERENCE_DIR = "usr/share/mpe/boot"
#: Raspberry Pi OS first-boot units the seal step masks: host keys go to /state
#: (mpe-state-hostkeys.service) and the resize is mpe-state-grow's. Names Pi OS
#: has used across releases; masking an absent unit is harmless.
#: systemd-machine-id-commit.service is masked with them: it runs when
#: /etc/machine-id is a mount point, taking that for a transient tmpfs ID, and
#: fails on the image's bind from /state ("not on a temporary file system"),
#: where the ID is already persistent. A failed unit at every boot would count
#: against the health check.
#: userconfig.service is Pi OS's first-boot username prompt. Imager used to
#: disable it on the build device; an image built offline never meets Imager,
#: so the seal masks it and a flashed unit never asks for a username.
#: rpi-zram-writeback.timer is rpi-swap's, generated from /etc/rpi/swap.conf. The
#: image runs without swap (no swap file, the resize unit above masked), so the
#: timer fails a few hours after boot with nothing to write back to (2026-12-17).
#: apply-appliance-hygiene.sh masks it on a provisioned card; the seal does the
#: same here. A mask in /etc/systemd/system outranks the generator's copy.
FIRSTBOOT_UNITS = ("regenerate_ssh_host_keys.service", "rpi-resize.service",
                   "resize2fs_once.service", "rpi-resize-swap-file.service",
                   "systemd-machine-id-commit.service", "userconfig.service",
                   "rpi-zram-writeback.timer")
AUTOBOOT_SIZE = 512


class ReleaseError(Exception):
    pass


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name, "")
    return int(raw) if raw.strip() else default


def asset_limit() -> int:
    return _env_int("MPE_RELEASE_MAX_BYTES", ASSET_LIMIT)


def chunk_size() -> int:
    n = _env_int("MPE_RELEASE_CHUNK_BYTES", CHUNK_SIZE)
    if n <= 0 or n % 4096:
        raise ReleaseError(f"chunk size must be a positive multiple of 4096, got {n}")
    return n


# --------------------------------------------------------------------- layout

def layout() -> list[dict]:
    """The partition table: offsets in bytes, each aligned to 4 MiB."""
    out, off = [], FIRST_OFFSET
    for num, label, size, typ, fs in PARTITIONS:
        assert off % ALIGN == 0 and size % ALIGN == 0
        out.append({"number": num, "label": label, "offset": off, "size": size,
                    "type": typ, "fs": fs})
        off += size
    return out


def layout_end() -> int:
    last = layout()[-1]
    return last["offset"] + last["size"]


def sfdisk_script(disk_bytes: int) -> str:
    if disk_bytes < layout_end() + GPT_TAIL:
        raise ReleaseError(f"disk of {disk_bytes} bytes cannot hold the layout "
                           f"({layout_end() + GPT_TAIL} bytes)")
    lines = ["label: gpt", "unit: sectors", "sector-size: 512", ""]
    for p in layout():
        lines.append(f"start={p['offset'] // SECTOR}, size={p['size'] // SECTOR}, "
                     f"type={p['type']}, name=\"{p['label']}\"")
    return "\n".join(lines) + "\n"


# ------------------------------------------------------------- boot contents

def autoboot_txt(default: int = 2, tryboot: int = 3) -> bytes:
    """autoboot.txt, exactly 512 bytes: the content, then # padding lines."""
    for n in (default, tryboot):
        if n not in (2, 3):
            raise ReleaseError(f"boot partition must be 2 or 3, got {n}")
    if default == tryboot:
        raise ReleaseError("default and tryboot partitions must differ")
    body = (f"[all]\ntryboot_a_b=1\nboot_partition={default}\n"
            f"[tryboot]\nboot_partition={tryboot}\n").encode()
    note = b"# Exactly 512 bytes: rewritten in place, one sector. docs/IMAGE-LAYOUT.md\n"
    out = body + note
    while AUTOBOOT_SIZE - len(out) > 64:
        out += b"#" * 63 + b"\n"
    rest = AUTOBOOT_SIZE - len(out)
    out += b"#" * (rest - 1) + b"\n"
    assert len(out) == AUTOBOOT_SIZE
    return out


def reference_lines(path: Path) -> list[str]:
    """The non-blank, non-comment lines of a boot reference file."""
    out = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if line and not line.startswith("#"):
            out.append(line)
    return out


def _key(token: str) -> str:
    return token.split("=", 1)[0]


def cmdline_template(cmdline: str, required: list[str] | tuple[str, ...] = ()) -> str:
    """cmdline.txt.in from a build device's cmdline.txt (one line).

    REQUIRED are the boot side's tokens (cmdline.mpe); each replaces any token
    with the same key, so the build device's panic=0 cannot survive panic=10.
    """
    required = [t for line in required for t in line.split()]
    for t in required:
        if any(t == p.rstrip("=") or t.startswith(p) for p in STRIP_PREFIXES):
            raise ReleaseError(f"a required cmdline token is one the template strips: {t}")
    req_keys = {_key(t) for t in required}
    tokens = [t for t in cmdline.split()
              if not any(t == p.rstrip("=") or t.startswith(p) for p in STRIP_PREFIXES)
              and _key(t) not in req_keys]
    tokens += required
    for t in HYGIENE_TOKENS:
        if t not in tokens:
            if t.startswith("irqaffinity=") and any(x.startswith("irqaffinity=") for x in tokens):
                raise ReleaseError(f"cmdline has a different irqaffinity= (expected {t})")
            tokens.append(t)
    return " ".join(tokens)


def slot_tokens(slot: str) -> list[str]:
    if slot not in ("a", "b"):
        raise ReleaseError(f"slot must be a or b, got {slot!r}")
    return ["boot=mpe", f"mpe.slot={slot}", f"mpe.system=PARTLABEL=mpe-system-{slot}",
            f"mpe.boot=PARTLABEL=mpe-boot-{slot}"]


def extra_tokens(extra: str) -> tuple[list[str], list[str]]:
    """(kept, dropped) tokens of /state/boot/cmdline.extra."""
    kept, dropped = [], []
    for t in extra.split():
        (dropped if t.startswith(EXTRA_FORBIDDEN_PREFIXES) else kept).append(t)
    return kept, dropped


def slot_cmdline(template: str, slot: str, extra: str = "") -> str:
    base = template.split()
    for t in base:
        if any(t.startswith(p) for p in ("boot=", "mpe.", "root=", "init=")):
            raise ReleaseError(f"cmdline.txt.in carries a slot token: {t}")
    kept, dropped = extra_tokens(extra)
    for t in dropped:
        print(f"mpe_release: dropped {t} from cmdline.extra (only the slot tokens may "
              "set boot=, root=, init= or mpe.*)", file=sys.stderr)
    return " ".join(base + slot_tokens(slot) + kept) + "\n"


def config_txt(config: str, lines: list[str]) -> str:
    """CONFIG with the boot side's LINES placed before the final [all] +
    include mpe-device.txt, so they come after anything that could override
    them and before the per-device fragment."""
    out = config.splitlines()
    idx = [i for i, ln in enumerate(out) if ln.strip() == "include mpe-device.txt"]
    if not idx:
        raise ReleaseError("config.txt has no include mpe-device.txt line")
    at = idx[-1]
    if at > 0 and out[at - 1].strip() == "[all]":
        at -= 1
    block = list(lines)
    if not block or block[0] != "[all]":
        block = ["[all]"] + block
    return "\n".join(out[:at] + block + out[at:]) + "\n"


def slot_marker(slot: str, manifest: dict) -> str:
    if slot not in ("a", "b"):
        raise ReleaseError(f"slot must be a or b, got {slot!r}")
    system = member_entry(manifest, "system.squashfs")
    marker = {"slot": slot, "build": manifest["build"], "version": manifest["version"],
              "system_sha256": system["sha256"]}
    return json.dumps(marker, sort_keys=True) + "\n"


# ------------------------------------------------------------------ manifest

def _pad512(n: int) -> int:
    return (n + 511) // 512 * 512


def hash_file(path: Path, chunk: int) -> tuple[str, list[str], int]:
    whole, chunks, size = hashlib.sha256(), [], 0
    with open(path, "rb") as f:
        while True:
            block = f.read(chunk)
            if not block:
                break
            whole.update(block)
            chunks.append(hashlib.sha256(block).hexdigest())
            size += len(block)
    return whole.hexdigest(), chunks, size


def payload_offsets(sizes: list[int]) -> list[int]:
    """Data offsets of the leading ustar members, each after a 512-byte header."""
    offsets, pos = [], 0
    for size in sizes:
        offsets.append(pos + 512)
        pos += 512 + _pad512(size)
    return offsets


def build_manifest(release: dict, members: list[tuple[str, Path]],
                   sources: list[tuple[str, Path]], summary: str,
                   min_bootloader: str | None) -> dict:
    names = [n for n, _p in members]
    if tuple(names) != PAYLOADS:
        raise ReleaseError(f"members must be {PAYLOADS}, got {tuple(names)}")
    for key in ("version", "build", "git_sha"):
        if key not in release or release[key] in ("", None):
            raise ReleaseError(f"release.json has no {key}")
    if not isinstance(release["build"], int):
        raise ReleaseError("release.json build must be an integer")
    chunk = chunk_size()
    entries, sizes = [], []
    for name, path in members:
        digest, chunks, size = hash_file(path, chunk)
        sizes.append(size)
        entries.append({"name": name, "size": size, "sha256": digest, "chunks": chunks})
    for entry, off in zip(entries, payload_offsets(sizes)):
        entry["offset"] = off
    src_entries = []
    for name, path in sources:
        digest, _c, size = hash_file(path, 1 << 20)
        src_entries.append({"name": name, "size": size, "sha256": digest})
    return {
        "format": "mpeu-1",
        "version": release["version"],
        "build": release["build"],
        "git_sha": release["git_sha"],
        "summary": summary,
        "min_bootloader": min_bootloader,
        "surge": release.get("surge", {}),
        "chunk_size": chunk,
        "members": entries,
        "sources": src_entries,
    }


def member_entry(manifest: dict, name: str) -> dict:
    for m in manifest.get("members", []):
        if m.get("name") == name:
            return m
    raise ReleaseError(f"manifest has no member {name}")


# ----------------------------------------------------------------- container

def pack(out: Path, members: list[tuple[str, Path]]) -> None:
    names = tuple(n for n, _p in members)
    if names != MEMBERS:
        raise ReleaseError(f"container members must be {MEMBERS}, got {names}")
    with tarfile.open(out, "w", format=tarfile.USTAR_FORMAT) as tar:
        for name, path in members:
            info = tarfile.TarInfo(name)
            info.size = path.stat().st_size
            info.mode, info.uid, info.gid, info.mtime = 0o644, 0, 0, 0
            info.uname = info.gname = "root"
            with open(path, "rb") as f:
                tar.addfile(info, f)


def read_container(path: Path) -> tuple[dict, dict[str, tarfile.TarInfo]]:
    with tarfile.open(path, "r:") as tar:
        infos = tar.getmembers()
        names = tuple(i.name for i in infos)
        if names != MEMBERS:
            raise ReleaseError(f"{path}: members are {names}, expected {MEMBERS}")
        by_name = {i.name: i for i in infos}
        f = tar.extractfile(by_name["manifest.json"])
        assert f is not None
        manifest = json.loads(f.read())
    return manifest, by_name


def verify(path: Path) -> dict:
    """Check every payload against the manifest: offset, size, sha256, chunks."""
    manifest, infos = read_container(path)
    chunk = int(manifest["chunk_size"])
    with open(path, "rb") as f:
        for name in PAYLOADS:
            entry = member_entry(manifest, name)
            info = infos[name]
            if info.offset_data != entry["offset"]:
                raise ReleaseError(f"{name}: offset {info.offset_data} != manifest {entry['offset']}")
            if info.size != entry["size"]:
                raise ReleaseError(f"{name}: size {info.size} != manifest {entry['size']}")
            f.seek(entry["offset"])
            whole, left, i = hashlib.sha256(), entry["size"], 0
            while left > 0:
                block = f.read(min(chunk, left))
                if not block:
                    raise ReleaseError(f"{name}: truncated")
                left -= len(block)
                if i >= len(entry["chunks"]) or hashlib.sha256(block).hexdigest() != entry["chunks"][i]:
                    raise ReleaseError(f"{name}: chunk {i} does not match the manifest")
                whole.update(block)
                i += 1
            if i != len(entry["chunks"]):
                raise ReleaseError(f"{name}: {i} chunks, manifest lists {len(entry['chunks'])}")
            if whole.hexdigest() != entry["sha256"]:
                raise ReleaseError(f"{name}: sha256 does not match the manifest")
    return manifest


def extract(path: Path, name: str, out: Path) -> None:
    manifest = verify(path)
    entry = member_entry(manifest, name)
    with open(path, "rb") as src, open(out, "wb") as dst:
        src.seek(entry["offset"])
        left = entry["size"]
        while left > 0:
            block = src.read(min(8 * MiB, left))
            if not block:
                raise ReleaseError(f"{name}: truncated")
            dst.write(block)
            left -= len(block)
    digest, _c, _s = hash_file(out, 8 * MiB)
    if digest != entry["sha256"]:
        raise ReleaseError(f"{name}: extracted copy does not match the manifest")


# ------------------------------------------------------------------ leak scan

def _excluded(rel: str, patterns: list[str]) -> bool:
    return any(fnmatch.fnmatchcase(rel, p) for p in patterns)


def read_denylist(path: Path) -> list[bytes]:
    out = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if line and not line.startswith("#"):
            out.append(line.lower().encode())
    return out


class PublicContent:
    """Says whether a file in a root is byte-identical to content already public:
    the file its Debian package shipped (the root's own dpkg md5sums), or the blob
    at a git commit of this repository. A secret-shaped string in such a file is
    a test vector, an example or a pattern, never the build device's secret,
    because every device and every mirror carries the same bytes.

    Only an exact match counts: a file the device changed after install is not
    public, whatever its path."""

    _MD5SUMS_LINE = re.compile(r"^([0-9a-f]{32})  (.+)$")

    def __init__(self) -> None:
        self.dpkg: dict[str, str] = {}
        self.git: dict[str, str] = {}
        self.git_label = ""

    def load_dpkg(self, root: Path) -> None:
        info = root / "var" / "lib" / "dpkg" / "info"
        if not info.is_dir():
            return
        for f in sorted(info.glob("*.md5sums")):
            for line in f.read_text(encoding="utf-8", errors="surrogateescape").splitlines():
                m = self._MD5SUMS_LINE.match(line)
                if m:
                    self.dpkg[m.group(2)] = m.group(1)

    def load_git(self, repo: Path, sha: str, prefix: str) -> None:
        """Blobs of REPO at SHA, keyed as PREFIX/path. Raises CalledProcessError
        when the commit is not in the repository."""
        out = subprocess.run(
            ["git", "-c", "safe.directory=*", "-C", str(repo), "ls-tree", "-r", "-z", sha],
            check=True, capture_output=True).stdout
        for entry in out.split(b"\0"):
            if not entry:
                continue
            meta, path = entry.split(b"\t", 1)
            mode, kind, blob = meta.split()
            if kind == b"blob" and mode != b"120000":
                key = os.path.join(prefix, os.fsdecode(path)) if prefix else os.fsdecode(path)
                self.git[key] = blob.decode()
        self.git_label = f"{repo.name} at {sha[:12]}"

    def why(self, rel: str, full: str) -> str:
        """Where the identical bytes come from, or "" when they are not public."""
        want_md5 = self.dpkg.get(rel)
        want_blob = self.git.get(rel)
        if not want_md5 and not want_blob:
            return ""
        md5 = hashlib.md5(usedforsecurity=False)
        size = os.path.getsize(full)
        blob = hashlib.sha1(f"blob {size}\0".encode(), usedforsecurity=False)
        with open(full, "rb") as f:
            for chunk in iter(lambda: f.read(4 * MiB), b""):
                md5.update(chunk)
                blob.update(chunk)
        if want_md5 and md5.hexdigest() == want_md5:
            return "its Debian package"
        if want_blob and blob.hexdigest() == want_blob:
            return self.git_label
        return ""


def scan_tree(root: Path, regex: str, excludes: list[str],
              deny: list[bytes], public: PublicContent | None = None,
              ) -> tuple[list[str], list[str]]:
    """(findings, errors). The regex runs on text files (no NUL in the first
    8 KiB, as grep -I decides), case-insensitive like the capture scan; denylist
    strings run on every regular file. Symlinks and special files are not read.

    With PUBLIC, a secret-pattern hit in a file byte-identical to public content
    (PublicContent.why) is reported as "public:" and is not a finding. A
    denylist hit is always a finding: the denylist names private strings, and a
    public file that carries one still needs a person to look at it."""
    pat = re.compile(regex.encode(), re.IGNORECASE)
    findings, errors = [], []
    overlap = 4096

    def onerror(e: OSError) -> None:
        errors.append(f"{e.filename}: {e.strerror}")

    for dirpath, dirnames, filenames in os.walk(root, onerror=onerror):
        rel_dir = os.path.relpath(dirpath, root)
        rel_dir = "" if rel_dir == "." else rel_dir
        dirnames[:] = sorted(d for d in dirnames
                             if not _excluded(os.path.join(rel_dir, d), excludes))
        for name in sorted(filenames):
            rel = os.path.join(rel_dir, name)
            if _excluded(rel, excludes):
                continue
            full = os.path.join(dirpath, name)
            try:
                st = os.lstat(full)
                if not os.path.isfile(full) or os.path.islink(full):
                    continue
                if st.st_size == 0:
                    continue
                with open(full, "rb") as f:
                    head = f.read(8192)
                    text = b"\0" not in head
                    tail, block, hit = b"", head, None
                    while block:
                        window = tail + block
                        if text and pat.search(window):
                            hit = "secret pattern"
                        low = window.lower() if deny else b""
                        for d in deny:
                            if d in low:
                                hit = "denylisted string"
                                break
                        if hit == "denylisted string" or (hit and not deny):
                            break
                        tail = window[-overlap:]
                        block = f.read(4 * MiB)
            except OSError as e:
                errors.append(f"{rel}: {e.strerror}")
                continue
            if hit == "secret pattern" and public is not None:
                try:
                    source = public.why(rel, full)
                except OSError as e:
                    errors.append(f"{rel}: {e.strerror}")
                    continue
                if source:
                    hit = f"public: secret-shaped text, identical to {source}"
            if hit:
                findings.append(f"{rel}: {hit}")
    return findings, errors


# ------------------------------------------------- build device credentials
# The build device is set up with Raspberry Pi Imager: on trixie that is a
# cloud-init seed on the boot partition (Wi-Fi PSK, password hash, SSH keys),
# before it userconf.txt / firstrun.sh / wpa_supplicant.conf. cloud-init then
# copies the seed into its state, writes the Wi-Fi PSK into netplan, logs what
# it did, and sets the login user's password hash in /etc/shadow. None of it
# may reach a release. The seal step removes these (credential_files) and
# locks the hashes (lock_shadow); make-release refuses a root or boot tree
# where credential_problems still finds one.

#: Top-level boot partition files a first-boot customisation leaves. FAT is
#: case-insensitive, so names are compared lowercased.
BOOT_CREDENTIAL_FILES = ("user-data", "network-config", "meta-data", "userconf.txt", "userconf",
                         "firstrun.sh", "wpa_supplicant.conf", "ssh", "ssh.txt")
#: cloud-init's documented off switch: its systemd generator checks it before
#: any stage runs (the same one apply-appliance-hygiene.sh writes).
CLOUD_INIT_DISABLED = "etc/cloud/cloud-init.disabled"
#: Present when cloud-init is installed in the root.
CLOUD_INIT_PRESENT = ("usr/bin/cloud-init", "etc/cloud/cloud.cfg")
#: Single files the build device wrote at run time (root-relative, why).
RUNTIME_STATE_FILES = (
    ("var/lib/systemd/random-seed", "systemd random seed (every unit would start from the same one)"),
    ("var/swap", "the build device's swap file"),
)
#: shadow-format files whose second field is a password hash.
SHADOW_FILES = ("etc/shadow", "etc/shadow-", "etc/gshadow", "etc/gshadow-")
#: A cloud-config key that carries a credential, at the start of a line (a
#: list item's dash allowed). lock_passwd and ssh_pwauth are settings, not secrets.
CLOUD_CFG_SECRET = re.compile(
    rb"^[ \t]*(?:-[ \t]*)?(?:passwd|hashed_passwd|plain_text_passwd|password|chpasswd|"
    rb"ssh_authorized_keys|ssh_keys|wifis|access-points|psk)[ \t]*:", re.MULTILINE)


def boot_credential_files(boot: Path) -> list[Path]:
    if not boot.is_dir():
        return []
    return sorted(p for p in boot.iterdir() if p.name.lower() in BOOT_CREDENTIAL_FILES)


def _cloud_cfg_has_secret(path: Path) -> bool:
    try:
        return bool(CLOUD_CFG_SECRET.search(path.read_bytes()))
    except OSError:
        return True  # unread is never clean


def root_credential_files(root: Path) -> list[tuple[Path, str]]:
    """(path, why) for every file or directory in ROOT the seal removes."""
    out: list[tuple[Path, str]] = []

    def children(rel: str, pattern: str = "*") -> list[Path]:
        d = root / rel
        return sorted(d.glob(pattern)) if d.is_dir() else []

    out += [(p, "cloud-init state (copies of the seed)") for p in children("var/lib/cloud")]
    out += [(p, "netplan file (cloud-init writes the Wi-Fi PSK here)")
            for p in children("etc/netplan", "*.yaml")]
    out += [(p, "cloud-init log") for p in children("var/log", "cloud-init*")]
    out += [(p, "Wi-Fi config") for p in children("etc/wpa_supplicant", "wpa_supplicant*.conf")]
    out += [(p, "cloud-config with a credential key")
            for p in children("etc/cloud/cloud.cfg.d")
            if p.is_file() and not p.is_symlink() and _cloud_cfg_has_secret(p)]
    # Runtime state the build device wrote while it ran. Not secrets, but they
    # name the build device's network and board, and every unit would share them.
    out += [(p, "NetworkManager runtime state (DHCP lease, access points seen)")
            for p in children("var/lib/NetworkManager")]
    out += [(p, "Bluetooth adapter state (named by the build board's address)")
            for p in children("var/lib/bluetooth")]
    for rel in ("var/lib/systemd/rfkill", "var/lib/systemd/backlight"):
        out += [(p, "per-device systemd state") for p in children(rel)]
    for rel, why in RUNTIME_STATE_FILES:
        p = root / rel
        if p.exists() or p.is_symlink():
            out.append((p, why))
    return out


def _locked(field: str) -> bool:
    """A shadow password field that holds no password: only lock characters."""
    return bool(field) and not field.strip("!*")


def shadow_problems(root: Path) -> list[str]:
    out = []
    for rel in SHADOW_FILES:
        path = root / rel
        if not path.exists():
            continue
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError as e:
            out.append(f"/{rel}: cannot read ({e.strerror}; run with sudo)")
            continue
        for line in lines:
            fields = line.split(":")
            if len(fields) < 2 or _locked(fields[1]):
                continue
            what = "an empty password" if fields[1] == "" else "a password hash"
            out.append(f"/{rel}: '{fields[0]}' has {what} (not locked)")
    return out


def lock_shadow(root: Path, dry: bool = False) -> list[str]:
    """Replace every password field that is not only lock characters with '*'
    (no password; SSH key logins still work, with or without PAM, where '!' is
    "locked" to sshd without PAM). The accounts and the other fields stay.
    Returns "/FILE: NAME" for each entry changed."""
    changed = []
    for rel in SHADOW_FILES:
        path = root / rel
        if not path.exists():
            continue
        text = path.read_text(encoding="utf-8")
        new_lines, here = [], []
        for line in text.splitlines(keepends=True):
            body = line.rstrip("\n")
            fields = body.split(":")
            if len(fields) >= 2 and not _locked(fields[1]):
                fields[1] = "*"
                here.append(f"/{rel}: {fields[0]}")
                line = ":".join(fields) + line[len(body):]
            new_lines.append(line)
        changed += here
        if dry or not here:
            continue
        st = path.stat()
        tmp = path.with_name(f".{path.name}.mpe-seal")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, st.st_mode & 0o7777)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write("".join(new_lines))
        os.chmod(tmp, st.st_mode & 0o7777)
        os.chown(tmp, st.st_uid, st.st_gid)
        os.replace(tmp, path)
    return changed


def credential_problems(root: Path | None, boots: list[Path]) -> list[str]:
    """Every build device credential still in ROOT or a BOOT tree, one line each."""
    out = []
    for boot in boots:
        out += [f"{p}: first-boot seed or credential file on the boot partition"
                for p in boot_credential_files(boot)]
    if root is not None:
        out += [f"/{p.relative_to(root)}: {why}" for p, why in root_credential_files(root)]
        cfg = root / "etc/cloud/cloud.cfg"
        if cfg.is_file() and _cloud_cfg_has_secret(cfg):
            out.append("/etc/cloud/cloud.cfg: cloud-config with a credential key")
        out += shadow_problems(root)
        if any((root / rel).exists() for rel in CLOUD_INIT_PRESENT) \
                and not (root / CLOUD_INIT_DISABLED).exists():
            out.append(f"/{CLOUD_INIT_DISABLED} missing: cloud-init is installed and not disabled")
    return out


def dpkg_packages(root: Path) -> list[tuple[str, str, str]]:
    status = root / "var/lib/dpkg/status"
    out, cur = [], {}
    for line in status.read_text(encoding="utf-8", errors="replace").splitlines() + [""]:
        if not line.strip():
            if cur.get("Status", "").endswith(" installed") and "Package" in cur:
                src = cur.get("Source", cur["Package"]).split()[0]
                ver = cur.get("Version", "")
                m = re.search(r"\(([^)]*)\)", cur.get("Source", ""))
                out.append((cur["Package"], ver, f"{src} {m.group(1) if m else ver}"))
            cur = {}
        elif not line[0].isspace() and ":" in line:
            k, _sep, v = line.partition(":")
            cur[k] = v.strip()
    return sorted(out)


# --------------------------------------------------- state partition owners

_TYPE_BITS = {"d": 0o040000, "-": 0o100000, "l": 0o120000, "c": 0o020000,
              "b": 0o060000, "p": 0o010000, "s": 0o140000}


def mode_from_ls(text: str) -> int:
    """'drwsr-xr-t' -> 0o45755 (type bits included)."""
    if len(text) != 10 or text[0] not in _TYPE_BITS:
        raise ReleaseError(f"unexpected mode string {text!r}")
    mode = _TYPE_BITS[text[0]]
    for i, (r, w, x) in enumerate(((1, 2, 3), (4, 5, 6), (7, 8, 9))):
        shift = 6 - 3 * i
        mode |= (text[r] == "r") << (shift + 2)
        mode |= (text[w] == "w") << (shift + 1)
        if text[x] in "xst":
            mode |= 1 << shift
    if text[3] in "sS":
        mode |= 0o4000
    if text[6] in "sS":
        mode |= 0o2000
    if text[9] in "tT":
        mode |= 0o1000
    return mode


def squashfs_owners(squashfs: Path, prefix: str) -> list[tuple[str, int, int, int]]:
    """(path relative to PREFIX, uid, gid, mode) for every entry below PREFIX."""
    prefix = prefix.strip("/")
    p = subprocess.run(["unsquashfs", "-lln", str(squashfs), prefix],
                       capture_output=True, text=True)
    if p.returncode != 0:
        raise ReleaseError(f"unsquashfs -lln failed: {p.stderr.strip()}")
    base = f"squashfs-root/{prefix}/"
    out = []
    for line in p.stdout.splitlines():
        parts = line.split(None, 5)
        if len(parts) < 6 or "/" not in parts[1]:
            continue
        mode_s, owner, path = parts[0], parts[1], parts[5]
        if mode_s.startswith("l") and " -> " in path:
            path = path.split(" -> ", 1)[0]
        if not path.startswith(base):
            continue
        uid, gid = (int(x) for x in owner.split("/"))
        out.append((path[len(base):], uid, gid, mode_from_ls(mode_s)))
    if not out:
        raise ReleaseError(f"{prefix} is empty or missing in {squashfs}")
    return out


def _dq(path: str) -> str:
    if '"' in path or "\n" in path:
        raise ReleaseError(f"path not representable in a debugfs command: {path!r}")
    return f'"/{path}"'


def ext4_set_owners(image: Path, entries: list[tuple[str, int, int, int]]) -> None:
    cmds = []
    for rel, uid, gid, mode in entries:
        if uid > 65535 or gid > 65535:
            raise ReleaseError(f"{rel}: uid/gid above 65535 is not supported here")
        q = _dq(rel)
        cmds += [f"sif {q} uid {uid}", f"sif {q} gid {gid}", f"sif {q} mode 0{mode:o}"]
    run = subprocess.run(["debugfs", "-w", "-f", "-", str(image)], input="\n".join(cmds) + "\n",
                         capture_output=True, text=True)
    if run.returncode != 0:
        raise ReleaseError(f"debugfs failed: {run.stderr.strip()}")
    # debugfs exits 0 when a command fails, so read every inode back.
    stat = subprocess.run(["debugfs", "-f", "-", str(image)],
                          input="\n".join(f"stat {_dq(r)}" for r, *_x in entries) + "\n",
                          capture_output=True, text=True)
    got = re.findall(r"Mode:\s+0?([0-7]+).*?\nUser:\s+(\d+)\s+Group:\s+(\d+)", stat.stdout, re.S)
    if len(got) != len(entries):
        raise ReleaseError(f"read back {len(got)} of {len(entries)} inodes: {stat.stderr.strip()}")
    for (rel, uid, gid, mode), (m, u, g) in zip(entries, got):
        if (int(u), int(g), int(m, 8)) != (uid, gid, mode & 0o7777):
            raise ReleaseError(f"{rel}: owner {u}:{g} mode {m}, wanted {uid}:{gid} {mode & 0o7777:o}")


# ---------------------------------------------------------- release identity
# A release is built offline from a pinned Raspberry Pi OS image
# (scripts/image/build-image.sh), never captured from a booted device. The seal
# records how the root was built; make-release.sh and sign-release.sh refuse a
# root whose record is not that (docs/IMAGE-LAYOUT.md, "release.json").

#: release.json's built_by for a root built without booting it.
BUILT_BY_OFFLINE = "offline"
RELEASE_JSON_IN_ROOT = "usr/lib/mpe/release.json"
#: The seal's package list, and the line format. Explicit fields, not
#: dpkg-query's default: its binary:Package qualifies a foreign-architecture
#: package (":arm64" read on an amd64 laptop), so the same database would read
#: differently on the build host and the laptop.
PACKAGE_LIST_IN_ROOT = "usr/lib/mpe/packages.txt"
PACKAGE_LIST_FORMAT = "${Package}\t${Architecture}\t${Version}\t${db:Status-Abbrev}\n"
#: config/platform/base-image.<platform>, read at the release's git_sha.
BASE_PIN_PATH = "config/platform/base-image.{platform}"
_HEX40 = re.compile(r"^[0-9a-f]{40}$")
_HEX64 = re.compile(r"^[0-9a-f]{64}$")


def package_list(root: Path) -> str:
    """ROOT's dpkg database as the release's package list: one package per line,
    package, architecture, version and status, tab-separated, sorted."""
    admindir = root / "var" / "lib" / "dpkg"
    if not (admindir / "status").is_file():
        raise ReleaseError(f"no dpkg database at {admindir}")
    p = subprocess.run(["dpkg-query", f"--admindir={admindir}", "-W", "-f", PACKAGE_LIST_FORMAT],
                       capture_output=True, text=True, env={**os.environ, "LC_ALL": "C"})
    if p.returncode != 0:
        raise ReleaseError(f"dpkg-query failed on {admindir}: {p.stderr.strip()}")
    lines = sorted(line.rstrip() for line in p.stdout.splitlines() if line.strip())
    if not lines:
        raise ReleaseError(f"dpkg-query listed no packages in {admindir}")
    return "\n".join(lines) + "\n"


def read_base_pin(text: str) -> dict[str, str]:
    """config/platform/base-image.<platform>: '#' comments, then exactly one
    url=https://... line (the .img.xz) and one sha256=<64 hex> line (of that
    .img.xz, as published beside it)."""
    out: dict[str, str] = {}
    for n, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        key, sep, val = line.partition("=")
        key, val = key.strip(), val.strip()
        if not sep or key not in ("url", "sha256"):
            raise ReleaseError(f"base image pin line {n}: expected url=... or sha256=..., got {raw!r}")
        if key in out:
            raise ReleaseError(f"base image pin line {n}: {key} given twice")
        out[key] = val
    for key in ("url", "sha256"):
        if key not in out:
            raise ReleaseError(f"base image pin has no {key}= line")
    if not _HEX64.match(out["sha256"]):
        raise ReleaseError(f"base image pin sha256 is not 64 lowercase hex: {out['sha256']!r}")
    if not out["url"].startswith("https://"):
        raise ReleaseError(f"base image pin url is not https: {out['url']!r}")
    return out


def git_show(repo: Path, sha: str, path: str) -> str:
    if not _HEX40.match(sha):
        raise ReleaseError(f"git_sha {sha!r} is not a full 40-hex commit")
    p = subprocess.run(["git", "-c", "safe.directory=*", "-C", str(repo), "show", f"{sha}:{path}"],
                       capture_output=True, text=True)
    if p.returncode != 0:
        raise ReleaseError(f"cannot read {path} at {sha[:12]} in {repo}: {p.stderr.strip()}")
    return p.stdout


def identity_problems(root: Path, repo: Path, manifest: dict | None = None,
                      dpkg_query: bool = True) -> list[str]:
    """Why ROOT cannot become a release, one line each (empty: it can).

    built_by must be offline; base_image_sha256 must equal the pin in REPO at
    release.json's git_sha (REPO's own history, never a file the root carries);
    packages.txt must match package_list_sha256 and, with DPKG_QUERY, the
    root's dpkg database. With MANIFEST, the manifest must name the same
    version, build and commit."""
    rj = root / RELEASE_JSON_IN_ROOT
    try:
        release = json.loads(rj.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        return [f"/{RELEASE_JSON_IN_ROOT}: cannot read it ({e})"]
    out = []
    built_by = release.get("built_by")
    if built_by != BUILT_BY_OFFLINE:
        out.append(f"release.json built_by is {built_by!r}, not '{BUILT_BY_OFFLINE}': "
                   "a root captured from a booted device cannot become a release")
    platform = str(release.get("platform", ""))
    base = str(release.get("base_image_sha256", ""))
    if not re.fullmatch(r"[a-z0-9]+", platform):
        out.append(f"release.json platform {platform!r} cannot name a base image pin")
    else:
        pin_rel = BASE_PIN_PATH.format(platform=platform)
        sha = str(release.get("git_sha", ""))
        try:
            pin = read_base_pin(git_show(repo, sha, pin_rel))
        except ReleaseError as e:
            out.append(f"base image pin: {e}")
        else:
            if base != pin["sha256"]:
                out.append(f"release.json base_image_sha256 {base or '(empty)'} does not match "
                           f"{pin_rel} at {sha[:12]} ({pin['sha256']})")
    pl = root / PACKAGE_LIST_IN_ROOT
    want = str(release.get("package_list_sha256", ""))
    if not pl.is_file():
        out.append(f"no /{PACKAGE_LIST_IN_ROOT} (the seal writes it after the purge)")
    else:
        data = pl.read_bytes()
        got = hashlib.sha256(data).hexdigest()
        if got != want:
            out.append(f"/{PACKAGE_LIST_IN_ROOT} has sha256 {got}, release.json package_list_sha256 "
                       f"is {want or '(empty)'}")
        elif dpkg_query:
            try:
                now = package_list(root)
            except ReleaseError as e:
                out.append(f"package list: {e}")
            else:
                if now.encode() != data:
                    out.append(f"/{PACKAGE_LIST_IN_ROOT} does not match the root's dpkg database")
    if manifest is not None:
        for key in ("version", "build", "git_sha"):
            if manifest.get(key) != release.get(key):
                out.append(f"manifest {key} {manifest.get(key)!r} is not release.json's {release.get(key)!r}")
    return out


# ------------------------------------------------------------ allowlist guard
# Every directory, file and symlink in the root must be accounted for: in the
# base image's recorded list, listed by a Debian package (or a directory one of
# those needs), under a path only the build writes, named exactly in
# config/image/allowed-paths.txt (or generated here from config/'s units and
# rules), or matched by a glob in config/image/allowed-generated.txt. Anything
# else stops the release: an unknown file is never shipped because nobody
# thought to delete it (docs/IMAGE-LAYOUT.md, "The allowlist guard").

ALLOWLIST_WHY = "not from the base image, a package, the build or the allowlist"
#: Paths only the build writes, as allowlist globs. Their parent directories are
#: accounted for with them.
BUILD_OWNED = ("opt/mpe/**", "usr/share/mpe/**", "usr/lib/mpe/**", "usr/share/doc/mpe/**",
               "usr/local/lib/python3*/dist-packages/**", "usr/local/lib/python3*/site-packages/**",
               "home/pi/**")
#: Top-level directories that are symlinks into /usr on a merged-/usr system:
#: a package list naming /lib/x means /usr/lib/x there.
_USRMERGE_DIRS = ("bin", "sbin", "lib", "lib32", "lib64", "libx32")


class Glob:
    """An allowlist glob over root-relative paths (a leading / is ignored).

    Matched one path component at a time: * matches any run of characters
    within one component (a leading dot included), ? one character, [...] one
    character of a set. ** as a whole component matches zero or more whole
    components, so DIR/** covers DIR itself and everything under it."""

    def __init__(self, pattern: str) -> None:
        self.pattern = pattern
        parts = pattern.strip().strip("/").split("/")
        if any(p == "" for p in parts):
            raise ReleaseError(f"bad glob {pattern!r}")
        self.parts: list[re.Pattern | None] = [
            None if p == "**" else re.compile(fnmatch.translate(p)) for p in parts]

    def _match(self, pi: int, comps: list[str], ci: int) -> bool:
        if pi == len(self.parts):
            return ci == len(comps)
        part = self.parts[pi]
        if part is None:
            return any(self._match(pi + 1, comps, k) for k in range(ci, len(comps) + 1))
        return ci < len(comps) and bool(part.match(comps[ci])) and self._match(pi + 1, comps, ci + 1)

    def match(self, rel: str) -> bool:
        return self._match(0, rel.split("/"), 0)

    def is_parent(self, rel: str) -> bool:
        """REL is a directory above the glob's fixed leading components."""
        comps = rel.split("/")
        if len(comps) >= len(self.parts):
            return False
        for part, comp in zip(self.parts, comps):
            if part is None or not part.match(comp):
                return False
        return True


def _list_lines(path: Path) -> list[tuple[int, str, str]]:
    """(line number, entry, comment) for each non-blank, non-comment line."""
    out = []
    for n, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        entry, _sep, comment = line.partition("#")
        out.append((n, entry.strip(), comment.strip()))
    return out


def read_allowed_paths(path: Path) -> set[str]:
    """config/image/allowed-paths.txt: one exact path per line, '#' comments."""
    out = set()
    for n, entry, _c in _list_lines(path):
        if any(ch in entry for ch in "*?[") or " " in entry or "\t" in entry:
            raise ReleaseError(f"{path}:{n}: {entry!r} is not an exact path (globs belong in "
                               "allowed-generated.txt, with a reason)")
        out.add(entry.strip("/"))
    return out


def read_allowed_generated(path: Path) -> list[Glob]:
    """config/image/allowed-generated.txt: GLOB  # reason, one per line. A line
    without a reason is refused: every generated path needs a stated cause."""
    out = []
    for n, entry, reason in _list_lines(path):
        if not reason:
            raise ReleaseError(f"{path}:{n}: {entry!r} has no reason (each line is GLOB  # reason)")
        if " " in entry or "\t" in entry:
            raise ReleaseError(f"{path}:{n}: {entry!r}: one glob per line, then # reason")
        out.append(Glob(entry))
    return out


def _install_targets(unit: Path) -> list[str]:
    """'<target>.wants' / '<target>.requires' for each WantedBy= / RequiredBy=."""
    out, section = [], ""
    for raw in unit.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if line.startswith("[") and line.endswith("]"):
            section = line
            continue
        if section != "[Install]" or "=" not in line:
            continue
        key, _sep, val = line.partition("=")
        suffix = {"WantedBy": "wants", "RequiredBy": "requires"}.get(key.strip())
        if suffix:
            out += [f"{t}.{suffix}" for t in val.split()]
    return out


def config_unit_paths(config: Path) -> set[str]:
    """Exact image paths of our own units and rules, from config/: each
    config/*.service and config/*.timer in /etc/systemd/system, each config/boot-mpe/*.service in
    /usr/lib/systemd/system, the wants/requires link of every [Install] target,
    each config/*.rules in /etc/udev/rules.d, the masks of FIRSTBOOT_UNITS, and
    the /state bind mount points of config/platform/state-binds.list."""
    out: set[str] = set()
    for unit_dir, dest in ((config, "etc/systemd/system"),
                           (config / "boot-mpe", "usr/lib/systemd/system")):
        for unit in sorted(unit_dir.glob("*.service")):
            out.add(f"{dest}/{unit.name}")
            for t in _install_targets(unit):
                out.add(f"etc/systemd/system/{t}/{unit.name}")
    for timer in sorted(config.glob("*.timer")):
        out.add(f"etc/systemd/system/{timer.name}")
        for t in _install_targets(timer):
            out.add(f"etc/systemd/system/{t}/{timer.name}")
    for rule in sorted(config.glob("*.rules")):
        out.add(f"etc/udev/rules.d/{rule.name}")
    for unit in FIRSTBOOT_UNITS:
        out.add(f"etc/systemd/system/{unit}")
    out |= bind_targets(config / "platform" / "state-binds.list")
    return out


def bind_targets(binds: Path, user: str = "pi") -> set[str]:
    """The mount point of every /state bind (state-binds.list's second column,
    @MPE_PI_USER@ as USER): the seal makes each one, empty, in the image."""
    out = set()
    if not binds.is_file():
        return out
    for raw in binds.read_text(encoding="utf-8").splitlines():
        fields = raw.split("#", 1)[0].split()
        if len(fields) >= 2:
            out.add(fields[1].replace("@MPE_PI_USER@", user).strip("/"))
    return out


def _parents(rel: str) -> list[str]:
    parts = rel.split("/")
    return ["/".join(parts[:i]) for i in range(1, len(parts))]


def dpkg_paths(root: Path) -> set[str]:
    """Every path a package in ROOT lists (var/lib/dpkg/info/*.list), the
    diverted names (var/lib/dpkg/diversions), and their parent directories."""
    out: set[str] = set()
    info = root / "var" / "lib" / "dpkg" / "info"
    lists = sorted(info.glob("*.list")) if info.is_dir() else []
    for f in lists:
        for line in f.read_text(encoding="utf-8", errors="surrogateescape").splitlines():
            rel = line.strip("/")
            if rel and rel != ".":
                out.add(rel)
    div = root / "var" / "lib" / "dpkg" / "diversions"
    if div.is_file():
        lines = div.read_text(encoding="utf-8", errors="surrogateescape").splitlines()
        for i in range(1, len(lines), 3):
            rel = lines[i].strip("/")
            if rel:
                out.add(rel)
    merged = {}
    for top in _USRMERGE_DIRS:
        link = root / top
        if link.is_symlink():
            merged[top] = os.readlink(link).strip("/")
    for rel in list(out):
        top, sep, rest = rel.partition("/")
        if sep and top in merged:
            out.add(f"{merged[top]}/{rest}")
    for rel in list(out):
        out.update(_parents(rel))
    return out


def walk_paths(root: Path, excludes: list[str]) -> tuple[list[tuple[str, str]], list[str]]:
    """((rel, kind), errors) for every directory, file and symlink in ROOT; kind
    is 'directory', 'symlink' or 'file'. Symlinks are not followed. EXCLUDES
    are the leak scan's patterns (the squashfs's exclusions)."""
    found: list[tuple[str, str]] = []
    errors: list[str] = []

    def onerror(e: OSError) -> None:
        errors.append(f"{e.filename}: {e.strerror}")

    for dirpath, dirnames, filenames in os.walk(root, onerror=onerror):
        rel_dir = os.path.relpath(dirpath, root)
        rel_dir = "" if rel_dir == "." else rel_dir
        keep = []
        for d in sorted(dirnames):
            rel = os.path.join(rel_dir, d)
            if _excluded(rel, excludes):
                continue
            if os.path.islink(os.path.join(dirpath, d)):
                found.append((rel, "symlink"))
            else:
                found.append((rel, "directory"))
                keep.append(d)
        dirnames[:] = keep
        for name in sorted(filenames):
            rel = os.path.join(rel_dir, name)
            if _excluded(rel, excludes):
                continue
            kind = "symlink" if os.path.islink(os.path.join(dirpath, name)) else "file"
            found.append((rel, kind))
    for rel, _k in found:
        if "\n" in rel:
            raise ReleaseError(f"a path with a newline cannot be listed: {rel!r}")
    return found, errors


def allowlist_problems(root: Path, base: set[str], exact: set[str], generated: list[Glob],
                       excludes: list[str]) -> tuple[list[str], list[str]]:
    """('/path (kind): why' for each unexplained path in ROOT, errors)."""
    found, errors = walk_paths(root, excludes)
    listed = dpkg_paths(root)
    owned = [Glob(g) for g in BUILD_OWNED]
    out = []
    for rel, kind in found:
        if rel in base or rel in listed or rel in exact:
            continue
        if any(g.match(rel) or g.is_parent(rel) for g in owned):
            continue
        if any(g.match(rel) for g in generated):
            continue
        out.append(f"/{rel} ({kind}): {ALLOWLIST_WHY}")
    return out, errors


# ------------------------------------------------------- unsigned release parts

def part_name(version: str, member: str) -> str:
    """The file name of a loose part (make-release.sh --no-sign)."""
    return f"mpe-{version}.{member}"


def check_parts(d: Path) -> dict:
    """The loose parts in D against their manifest: each payload's size, sha256
    and chunk hashes, the offsets the container will give them, and each
    source's size and sha256. Returns the manifest."""
    manifests = sorted(d.glob("mpe-*.manifest.json"))
    if len(manifests) != 1:
        raise ReleaseError(f"{d}: expected one mpe-*.manifest.json, found {len(manifests)}")
    manifest = json.loads(manifests[0].read_text(encoding="utf-8"))
    version = str(manifest.get("version", ""))
    if manifests[0].name != part_name(version, "manifest.json"):
        raise ReleaseError(f"{manifests[0].name} does not name the manifest's version {version!r}")
    if manifest.get("format") != "mpeu-1":
        raise ReleaseError(f"manifest format is {manifest.get('format')!r}, not mpeu-1")
    names = [m.get("name") for m in manifest.get("members", [])]
    if tuple(names) != PAYLOADS:
        raise ReleaseError(f"manifest members are {names}, expected {list(PAYLOADS)}")
    chunk = int(manifest["chunk_size"])
    if chunk <= 0 or chunk % 4096:
        raise ReleaseError(f"manifest chunk_size {chunk} is not a positive multiple of 4096")
    sizes = []
    for name in PAYLOADS:
        entry = member_entry(manifest, name)
        f = d / part_name(version, name)
        digest, chunks, size = hash_file(f, chunk)
        if size != entry["size"]:
            raise ReleaseError(f"{f.name}: size {size} != manifest {entry['size']}")
        if chunks != entry["chunks"]:
            bad = next((i for i, (a, b) in enumerate(zip(chunks, entry["chunks"])) if a != b),
                       min(len(chunks), len(entry["chunks"])))
            raise ReleaseError(f"{f.name}: chunk {bad} does not match the manifest")
        if digest != entry["sha256"]:
            raise ReleaseError(f"{f.name}: sha256 does not match the manifest")
        sizes.append(size)
    for name, off in zip(PAYLOADS, payload_offsets(sizes)):
        if member_entry(manifest, name)["offset"] != off:
            raise ReleaseError(f"{name}: manifest offset {member_entry(manifest, name)['offset']} "
                               f"is not where the container puts it ({off})")
    for src in manifest.get("sources", []):
        name = str(src.get("name", ""))
        if "/" in name or not name.startswith(f"mpe-{version}."):
            raise ReleaseError(f"manifest source {name!r} is not a release asset name")
        digest, _c, size = hash_file(d / name, 1 << 20)
        if size != src["size"] or digest != src["sha256"]:
            raise ReleaseError(f"{name}: does not match the manifest (size or sha256)")
    return manifest


# ----------------------------------------------------------------------- CLI

def _pairs(values: list[str] | None) -> list[tuple[str, Path]]:
    out = []
    for v in values or []:
        name, sep, path = v.partition("=")
        if not sep or not name or not path:
            raise ReleaseError(f"expected NAME=PATH, got {v!r}")
        out.append((name, Path(path)))
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="mpe_release.py")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("manifest")
    p.add_argument("--release-json", required=True)
    p.add_argument("--member", action="append")
    p.add_argument("--source", action="append")
    p.add_argument("--summary", default="")
    p.add_argument("--min-bootloader", default=None)
    p.add_argument("--out", required=True)

    p = sub.add_parser("pack")
    p.add_argument("--out", required=True)
    p.add_argument("--member", action="append")

    p = sub.add_parser("verify")
    p.add_argument("mpeu")

    p = sub.add_parser("extract")
    p.add_argument("mpeu")
    p.add_argument("member")
    p.add_argument("out")

    p = sub.add_parser("show")
    p.add_argument("mpeu")
    p.add_argument("key")

    p = sub.add_parser("autoboot")
    p.add_argument("--default", type=int, default=2)
    p.add_argument("--tryboot", type=int, default=3)

    p = sub.add_parser("cmdline-template")
    p.add_argument("--require", default="")
    p.add_argument("cmdline")

    p = sub.add_parser("config-txt")
    p.add_argument("--lines", required=True)
    p.add_argument("config")

    sub.add_parser("firstboot-units")

    p = sub.add_parser("slot-cmdline")
    p.add_argument("--template", required=True)
    p.add_argument("--slot", required=True)
    p.add_argument("--extra", default="")

    p = sub.add_parser("slot-marker")
    p.add_argument("--slot", required=True)
    p.add_argument("--manifest", required=True)

    sub.add_parser("layout")

    p = sub.add_parser("sfdisk-script")
    p.add_argument("--size", type=int, required=True)

    p = sub.add_parser("scan")
    p.add_argument("--root", required=True)
    p.add_argument("--regex", required=True)
    p.add_argument("--exclude", action="append", default=[])
    p.add_argument("--denylist", default="")
    p.add_argument("--public-dpkg", action="store_true",
                   help="clear secret-pattern hits in files identical to the root's dpkg md5sums")
    p.add_argument("--public-git", nargs=3, metavar=("REPO", "SHA", "PREFIX"),
                   help="clear secret-pattern hits in files identical to REPO at SHA, under PREFIX")

    p = sub.add_parser("dpkg-packages")
    p.add_argument("root")

    p = sub.add_parser("credentials")
    p.add_argument("--root", default="")
    p.add_argument("--boot", action="append", default=[])
    p.add_argument("--files", action="store_true")

    p = sub.add_parser("lock-shadow")
    p.add_argument("--root", required=True)
    p.add_argument("--dry-run", action="store_true")

    p = sub.add_parser("state-owners")
    p.add_argument("--squashfs", required=True)
    p.add_argument("--prefix", required=True)
    p.add_argument("--image", required=True)
    p.add_argument("--add", action="append", default=[])

    p = sub.add_parser("package-list")
    p.add_argument("--root", required=True)

    p = sub.add_parser("base-pin")
    p.add_argument("--field", default="sha256", choices=("sha256", "url"))
    p.add_argument("file")

    p = sub.add_parser("identity")
    p.add_argument("--root", required=True)
    p.add_argument("--repo", required=True)
    p.add_argument("--manifest", default="")
    p.add_argument("--no-dpkg-query", action="store_true",
                   help="do not compare packages.txt with the root's dpkg database")

    p = sub.add_parser("base-list")
    p.add_argument("--root", required=True)
    p.add_argument("--exclude", action="append", default=[])

    p = sub.add_parser("allowlist")
    p.add_argument("--root", required=True)
    p.add_argument("--base-list", required=True)
    p.add_argument("--allowed-paths", default="")
    p.add_argument("--allowed-generated", default="")
    p.add_argument("--units-from", default="", metavar="CONFIG_DIR")
    p.add_argument("--exclude", action="append", default=[])

    p = sub.add_parser("check-parts")
    p.add_argument("--dir", required=True)

    a = ap.parse_args(argv)
    try:
        if a.cmd == "manifest":
            release = json.loads(Path(a.release_json).read_text(encoding="utf-8"))
            m = build_manifest(release, _pairs(a.member), _pairs(a.source), a.summary,
                               a.min_bootloader or None)
            Path(a.out).write_text(json.dumps(m, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        elif a.cmd == "pack":
            pack(Path(a.out), _pairs(a.member))
        elif a.cmd == "verify":
            m = verify(Path(a.mpeu))
            for e in m["members"]:
                print(f"ok {e['name']} offset={e['offset']} size={e['size']} chunks={len(e['chunks'])}")
        elif a.cmd == "extract":
            extract(Path(a.mpeu), a.member, Path(a.out))
        elif a.cmd == "show":
            m, _i = read_container(Path(a.mpeu))
            v = m.get(a.key, "")
            print(json.dumps(v) if isinstance(v, (dict, list)) else v)
        elif a.cmd == "autoboot":
            sys.stdout.buffer.write(autoboot_txt(a.default, a.tryboot))
        elif a.cmd == "cmdline-template":
            req = reference_lines(Path(a.require)) if a.require else []
            print(cmdline_template(Path(a.cmdline).read_text(encoding="utf-8"), req))
        elif a.cmd == "config-txt":
            sys.stdout.write(config_txt(Path(a.config).read_text(encoding="utf-8"),
                                        reference_lines(Path(a.lines))))
        elif a.cmd == "firstboot-units":
            print("\n".join(FIRSTBOOT_UNITS))
        elif a.cmd == "slot-cmdline":
            extra = ""
            if a.extra and Path(a.extra).is_file():
                extra = Path(a.extra).read_text(encoding="utf-8")
            sys.stdout.write(slot_cmdline(Path(a.template).read_text(encoding="utf-8"), a.slot, extra))
        elif a.cmd == "slot-marker":
            m = json.loads(Path(a.manifest).read_text(encoding="utf-8"))
            sys.stdout.write(slot_marker(a.slot, m))
        elif a.cmd == "layout":
            for p in layout():
                print(p["number"], p["label"], p["offset"], p["size"], p["type"], p["fs"])
        elif a.cmd == "sfdisk-script":
            sys.stdout.write(sfdisk_script(a.size))
        elif a.cmd == "scan":
            deny = read_denylist(Path(a.denylist)) if a.denylist else []
            public = None
            if a.public_dpkg or a.public_git:
                public = PublicContent()
                if a.public_dpkg:
                    public.load_dpkg(Path(a.root))
                if a.public_git:
                    repo, sha, prefix = a.public_git
                    try:
                        public.load_git(Path(repo), sha, prefix)
                    except (OSError, subprocess.CalledProcessError):
                        print(f"mpe_release: {sha} is not in {repo}: files under {prefix} "
                              "are scanned without the public-content check", file=sys.stderr)
            findings, errors = scan_tree(Path(a.root), a.regex, a.exclude, deny, public)
            cleared = [f for f in findings if ": public: " in f]
            real = [f for f in findings if ": public: " not in f]
            for f in cleared:
                print(f)
            for f in real:
                print(f)
            for e in errors:
                print(f"mpe_release: scan could not read {e}", file=sys.stderr)
            if errors:
                return 2
            return 1 if real else 0
        elif a.cmd == "state-owners":
            entries = squashfs_owners(Path(a.squashfs), a.prefix)
            for item in a.add:
                rel, uid, gid, mode = item.rsplit(":", 3)
                entries.append((rel, int(uid), int(gid), int(mode, 8)))
            ext4_set_owners(Path(a.image), entries)
            print(f"owners and modes set and read back: {len(entries)} inodes")
        elif a.cmd == "credentials":
            root = Path(a.root) if a.root else None
            boots = [Path(b) for b in a.boot]
            if a.files:
                paths = [p for b in boots for p in boot_credential_files(b)]
                if root is not None:
                    paths += [p for p, _why in root_credential_files(root)]
                for p in paths:
                    print(p)
                return 0
            problems = credential_problems(root, boots)
            for line in problems:
                print(line)
            return 1 if problems else 0
        elif a.cmd == "lock-shadow":
            for entry in lock_shadow(Path(a.root), a.dry_run):
                print(entry)
        elif a.cmd == "dpkg-packages":
            for name, ver, src in dpkg_packages(Path(a.root)):
                print(f"{name}\t{ver}\t{src}")
        elif a.cmd == "package-list":
            sys.stdout.write(package_list(Path(a.root)))
        elif a.cmd == "base-pin":
            text = sys.stdin.read() if a.file == "-" else Path(a.file).read_text(encoding="utf-8")
            print(read_base_pin(text)[a.field])
        elif a.cmd == "identity":
            manifest = json.loads(Path(a.manifest).read_text(encoding="utf-8")) if a.manifest else None
            problems = identity_problems(Path(a.root), Path(a.repo), manifest, not a.no_dpkg_query)
            for line in problems:
                print(line)
            return 1 if problems else 0
        elif a.cmd == "base-list":
            found, errors = walk_paths(Path(a.root), a.exclude)
            for e in errors:
                print(f"mpe_release: base-list could not read {e}", file=sys.stderr)
            if errors:
                return 2
            for rel, _kind in sorted(found):
                print(rel)
        elif a.cmd == "allowlist":
            base = {line.strip("/") for line in
                    Path(a.base_list).read_text(encoding="utf-8").splitlines() if line.strip()}
            if not base:
                raise ReleaseError(f"the base list {a.base_list} is empty")
            exact = read_allowed_paths(Path(a.allowed_paths)) if a.allowed_paths else set()
            if a.units_from:
                exact |= config_unit_paths(Path(a.units_from))
            generated = read_allowed_generated(Path(a.allowed_generated)) if a.allowed_generated else []
            problems, errors = allowlist_problems(Path(a.root), base, exact, generated, a.exclude)
            for line in problems:
                print(line)
            for e in errors:
                print(f"mpe_release: allowlist could not read {e}", file=sys.stderr)
            if errors:
                return 2
            return 1 if problems else 0
        elif a.cmd == "check-parts":
            m = check_parts(Path(a.dir))
            for e in m["members"]:
                print(f"ok {e['name']} size={e['size']} chunks={len(e['chunks'])}")
            for e in m.get("sources", []):
                print(f"ok {e['name']} size={e['size']}")
    except (ReleaseError, OSError, ValueError, KeyError, tarfile.TarError) as e:
        print(f"mpe_release: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
