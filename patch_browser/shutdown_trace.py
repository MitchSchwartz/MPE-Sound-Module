"""Persistent shutdown trace events (JSONL) for post-reboot measurement.

Writes ``$MPE_STATE_DIR/logs/shutdown-trace.jsonl`` (default
``~/.mpe/state/logs/``) so events survive reboot, unlike
``/tmp/mpe-shutdown-splash.log`` on tmpfs-only images. It used to be written
into the code tree (``$REPO/logs/``), which an image mounts read-only.

Size-capped: past ``MPE_SHUTDOWN_TRACE_MAX_BYTES`` (default 1 MiB) the file is
renamed to ``.1`` (replacing the previous one) and a new one started, so two
files at most. One stat per event, and events only happen around a shutdown.
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any

from patch_browser.mpe_state_dir import state_dir

TRACE_PATH = Path(
    os.environ.get("MPE_SHUTDOWN_TRACE_PATH", "").strip()
    or state_dir() / "logs" / "shutdown-trace.jsonl"
).expanduser()
MARKER_PATH = TRACE_PATH.with_name("shutdown-test-marker.json")


def _max_bytes() -> int:
    try:
        return max(4096, int(os.environ.get("MPE_SHUTDOWN_TRACE_MAX_BYTES", "1048576")))
    except ValueError:
        return 1048576


def _rotate_if_full(path: Path) -> None:
    try:
        if path.stat().st_size >= _max_bytes():
            os.replace(path, path.with_name(path.name + ".1"))
    except OSError:
        pass


_session_t0: float | None = None


def shutdown_splash_disabled() -> bool:
    """Diagnostic mode: skip branded shutdown/boot splash (see MPE_SHUTDOWN_SKIP_SPLASH)."""
    return os.environ.get("MPE_SHUTDOWN_SKIP_SPLASH", "").strip().lower() in (
        "1",
        "true",
        "yes",
    )


def begin_shutdown_session(source: str) -> None:
    """Mark T0 for elapsed_s on subsequent trace events in this shutdown."""
    global _session_t0
    _session_t0 = time.monotonic()
    log_shutdown_event("shutdown_session_begin", source=source)


def reset_shutdown_session() -> None:
    """Clear session anchor (tests only)."""
    global _session_t0
    _session_t0 = None


def log_shutdown_event(event: str, **fields: Any) -> None:
    """Append one JSON line; never raises (shutdown path must stay safe)."""
    payload: dict[str, Any] = {
        "ts_wall": time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime()),
        "ts_epoch": round(time.time(), 3),
        "event": event,
        "pid": os.getpid(),
    }
    if _session_t0 is not None:
        payload["elapsed_s"] = round(time.monotonic() - _session_t0, 3)
    if shutdown_splash_disabled():
        payload["skip_splash"] = True
    payload.update(fields)
    try:
        TRACE_PATH.parent.mkdir(parents=True, exist_ok=True)
        _rotate_if_full(TRACE_PATH)
        with TRACE_PATH.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(payload, separators=(",", ":")) + "\n")
    except OSError:
        pass


def systemd_shutdown_pending() -> bool:
    """True when systemd has already entered a halt/poweroff/reboot transaction."""
    if Path("/run/systemd/shutdown/scheduled").exists():
        return True
    try:
        result = __import__("subprocess").run(
            ["systemctl", "is-system-running"],
            capture_output=True,
            text=True,
            timeout=2,
            check=False,
        )
        state = (result.stdout or "").strip()
        return state in ("stopping", "maintenance", "degraded")
    except (OSError, __import__("subprocess").TimeoutExpired):
        return False
