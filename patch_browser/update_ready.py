"""The touch browser's "started" signal for the update health check.

``mpe-update-health.service`` (scripts/update/mpe-update-health.sh) passes a
trial boot only once ``<run dir>/browser-ready`` exists: the browser has drawn
its first full frame and the last-patch restore is no longer pending. Written
once per process, never refreshed: it is a fact about this start, not a
heartbeat. /run is a tmpfs, so every boot starts without it.
"""

from __future__ import annotations

import time
from pathlib import Path

from patch_browser.mpe_run_dir import run_dir

READY_NAME = "browser-ready"


def ready_path() -> Path:
    return run_dir() / READY_NAME


def signal_update_ready() -> None:
    try:
        ready_path().write_text(f"{time.time():.3f}\n", encoding="utf-8")
    except OSError:
        pass


def clear_update_ready() -> None:
    try:
        ready_path().unlink(missing_ok=True)
    except OSError:
        pass
