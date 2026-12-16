"""The taps of the Software screen that act: write a request file and start a unit.

The only module of the update UI that forks, once per tap, in the pattern of
``patch_browser.restart_bench.trigger``. ``--no-block`` matters: the install
unit restarts the unit itself, so waiting for it would mean waiting to be
killed. The reading side is ``patch_browser.update_status`` and never forks.
"""

from __future__ import annotations

import json
import os
import subprocess
import time
from pathlib import Path

from patch_browser.update_status import UpdatePaths

CHECK_UNIT = "mpe-update-check.service"
INSTALL_UNIT = "mpe-update-install.service"


def _write_json(path: Path, data: dict) -> None:
    """Temp file plus replace in the same directory, so a reader never sees half a file."""
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(data), encoding="utf-8")
    os.replace(tmp, path)


def _start_unit(unit: str) -> tuple[bool, str]:
    try:
        proc = subprocess.run(
            ["sudo", "-n", "systemctl", "start", "--no-block", unit],
            capture_output=True,
            text=True,
            timeout=10,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return False, f"Could not start: {exc}"[:80]
    if proc.returncode != 0:
        detail = (proc.stderr or "").strip().splitlines()
        return False, f"Could not start: {detail[0] if detail else 'unknown'}"[:80]
    return True, ""


SET_SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "update" / "mpe_check.py"


def set_toggle(name: str, on: bool) -> tuple[bool, str]:
    """Run ``mpe_check.py set <name> on|off`` as root, once per tap.

    ``name`` is ``beta`` or ``allow-unsigned``. The script writes settings.json
    (root-owned); the UI sees the change through its mtime-gated reader.
    """
    try:
        proc = subprocess.run(
            ["sudo", "-n", "python3", "-I", str(SET_SCRIPT), "set", name, "on" if on else "off"],
            capture_output=True,
            text=True,
            timeout=10,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return False, f"Could not change the setting: {exc}"[:80]
    if proc.returncode != 0:
        detail = (proc.stderr or "").strip().splitlines()
        return False, f"Could not change the setting: {detail[0] if detail else 'unknown'}"[:80]
    return True, ""


USB_SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "update" / "mpe_usb_offer.py"


def trust_key(path: str) -> tuple[bool, str]:
    """Run ``mpe_usb_offer.py trust-key PATH`` as root, once per tap. The script
    accepts only a key file under /run/mpe/usb and works out the fingerprint itself."""
    try:
        proc = subprocess.run(
            ["sudo", "-n", "python3", "-I", str(USB_SCRIPT), "trust-key", path],
            capture_output=True,
            text=True,
            timeout=15,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return False, f"Could not trust the key: {exc}"[:80]
    if proc.returncode != 0:
        detail = (proc.stderr or "").strip().splitlines()
        return False, f"Could not trust the key: {detail[0] if detail else 'unknown'}"[:80]
    return True, ""


def request_check(paths: UpdatePaths) -> tuple[bool, str, str]:
    """Ask for a check now. Returns (ok, message, request_id)."""
    request_id = f"{time.time():.3f}"
    try:
        _write_json(paths.check_request_file, {"request_id": request_id})
    except OSError as exc:
        return False, f"Could not ask for a check: {exc}"[:80], request_id
    ok, message = _start_unit(CHECK_UNIT)
    return ok, message, request_id


def request_install(paths: UpdatePaths, *, source: str, build: int, manifest_sha256: str) -> tuple[bool, str]:
    """Write request v2, then start the install unit. A failed start removes the request."""
    request = {"action": "start", "source": source, "build": build, "manifest_sha256": manifest_sha256}
    return _request_and_start(paths, request)


def request_finish(paths: UpdatePaths) -> tuple[bool, str]:
    return _request_and_start(paths, {"action": "finish"})


def _request_and_start(paths: UpdatePaths, request: dict) -> tuple[bool, str]:
    try:
        paths.cancel_file.unlink(missing_ok=True)
        _write_json(paths.request_file, request)
    except OSError as exc:
        return False, f"Could not write the request: {exc}"[:80]
    ok, message = _start_unit(INSTALL_UNIT)
    if not ok:
        paths.request_file.unlink(missing_ok=True)
    return ok, message


def request_cancel(paths: UpdatePaths) -> tuple[bool, str]:
    """Cancel during the restart countdown. A file, not a fork."""
    try:
        paths.cancel_file.write_text("", encoding="utf-8")
    except OSError as exc:
        return False, f"Could not cancel: {exc}"[:80]
    return True, ""
