"""Which engines the owner has switched off, kept through a reboot.

One file, one line per switched-off engine (`sampler`, `looper`), in the user's
home with the other settings. It is the whole decision:

  written by   the touch UI (the sampler picker's Off row, the looper toggle)
  read by      `scripts/engine-gate.sh`, run as `ExecCondition=` by
               mpe-sampler.service and mpe-sooperlooper.service: a unit whose
               gate says no is skipped at boot, on a udev start, and on a
               watchdog `systemctl start`, without failing or restarting
  read by      the looper reconcilers, so they do not start a unit the owner
               switched off

A flag file plus ExecCondition rather than `systemctl disable`: `disable` does
not stop udev starting mpe-looper-session (which pulls in the engine), and
install-units.sh re-enables or re-disables units on every deploy.
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

ENGINE_SAMPLER = "sampler"
ENGINE_LOOPER = "looper"
ENGINES = (ENGINE_SAMPLER, ENGINE_LOOPER)

OFF_FILE = Path.home() / ".patch_browser_engines_off"


def off_engines(path: Path | None = None) -> frozenset[str]:
    try:
        text = (path or OFF_FILE).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return frozenset()
    return frozenset(line.strip() for line in text.splitlines() if line.strip() in ENGINES)


def is_off(engine: str, path: Path | None = None) -> bool:
    return engine in off_engines(path)


def off_stamp(path: Path | None = None) -> int | None:
    """What a cheap change check compares: the file's mtime, None when absent."""
    try:
        return (path or OFF_FILE).stat().st_mtime_ns
    except OSError:
        return None


def set_off(engine: str, off: bool, path: Path | None = None) -> None:
    """Switch an engine off or on (atomic: temp file + rename)."""
    if engine not in ENGINES:
        raise ValueError(f"unknown engine {engine!r}")
    target = path or OFF_FILE
    wanted = set(off_engines(target))
    wanted.discard(engine)
    if off:
        wanted.add(engine)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=target.parent, prefix=f".{target.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write("".join(f"{name}\n" for name in sorted(wanted)))
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, target)
    except Exception:
        Path(tmp).unlink(missing_ok=True)
        raise
