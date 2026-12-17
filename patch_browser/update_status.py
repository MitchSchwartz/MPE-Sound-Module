"""What the touch UI knows about software updates, read from files only.

The checker and the installer write small JSON files; this module reads them
and turns them into one immutable view for the Settings badge and the Software
screen. It never forks and never touches the network: ``subprocess``,
``urllib``, ``socket`` and ``http`` are not imported here (a test lints this).
The taps that do fork live in ``patch_browser.update_actions``.

File schemas are fixed by the update spec (status, check attempt, progress,
USB offer, pending and last-result records).
"""

from __future__ import annotations

import json
import math
import os
import re
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Callable, Literal

POLL_INTERVAL_S = 2.0
CHECK_CAP_S = 30.0

# The estimate behind "takes up to N minutes". Task 4.7 replaces these with
# measured values.
#
# ONLINE_BYTES_PER_S: half of the one measured figure, about 2 MB/s over Wi-Fi
#   from a real GitHub release (progress.md, 2026-12-15 10:15).
# USB_BYTES_PER_S: a conservative bound, not measured.
# FIXED_S: read-back, reboot, the trial and the health check. "Request to
#   committed: about 2 minutes" was measured on 2026-12-15 09:00 and the health
#   check passed in 3 s, so 180 s leaves room.
ONLINE_BYTES_PER_S = 1_000_000
USB_BYTES_PER_S = 10_000_000
FIXED_S = 180
ROUND_TO_MIN = 5
RESTART_COUNTDOWN_S = 10

NON_TERMINAL = frozenset(
    {"preparing", "downloading", "reading", "waiting-network", "verifying", "writing-boot", "restarting"}
)

DEV_MODE_REFUSAL = "Turn off dev mode to install updates"

FAILURE_MESSAGES = {
    5: "No network. Tap Install to resume",
    4: "The update's signature is not trusted",
    11: "Remove the USB stick, then tap Finish",
}

CHECK_FAILURES = {
    "offline": "No connection",
    "error": "Couldn't check for updates",
    "dev-mode": "Dev mode is on",
}

UNSIGNED_WARNING = (
    "Updates not signed by a key this unit trusts could break it or contain anything. "
    "Only turn this on to install your own builds."
)

NOT_AN_IMAGE = "Development checkout"
UPDATED_TO = "Updated to "  # the outcome text of a finished install, then the version

_FPR_RE = re.compile(r"[0-9A-Fa-f]{40}")


def fingerprint_groups(fingerprint: str) -> str:
    """A 40 hex fingerprint as ten groups of four, upper case."""
    fpr = fingerprint.upper()
    return " ".join(fpr[i : i + 4] for i in range(0, len(fpr), 4))


def trust_key_text(fingerprint: str) -> tuple[str, list[str]]:
    """(title, paragraphs) of the "Trust this key?" confirmation."""
    return "Trust this key", [
        fingerprint_groups(fingerprint),
        "Updates signed with this key will install on this unit without a warning. "
        "Only trust a key you made yourself.",
    ]


def estimate_unavailable_s(payload_bytes: int, source: Literal["online", "usb"]) -> int:
    """Seconds the unit may be unusable, rounded up to a whole 5 minutes.

    The whole install counts as unavailable (spec decision 5). This is a
    warning, so it never understates: a true ceiling to the minute, then up to
    the next multiple of 5 (1.253 GB: 25 minutes online, 10 from USB).
    """
    rate = ONLINE_BYTES_PER_S if source == "online" else USB_BYTES_PER_S
    minutes = math.ceil((max(0, payload_bytes) / rate + FIXED_S) / 60)
    return max(1, math.ceil(minutes / ROUND_TO_MIN)) * ROUND_TO_MIN * 60


def confirmation_text(
    version: str,
    payload_bytes: int,
    source: Literal["online", "usb"],
    *,
    unsigned: bool = False,
) -> tuple[str, list[str]]:
    """(title, paragraphs) of the install confirmation (Mitch, 2026-12-15)."""
    minutes = estimate_unavailable_s(payload_bytes, source) // 60
    lead = "Downloading and installing" if source == "online" else "Installing from the USB stick"
    body = [
        f"{lead} takes up to {minutes} minutes. The unit can't be used for playing during that time.",
        f"When the update is ready the unit restarts by itself, after a {RESTART_COUNTDOWN_S} second "
        "countdown, and is back in about 2 minutes. If anything goes wrong it returns to this "
        "version by itself.",
        "Your patches and settings are kept.",
    ]
    if unsigned:
        body.append("This update is not signed by a key this unit trusts.")
    return f"Install {version}", body


@dataclass(frozen=True)
class UpdatePaths:
    state_dir: Path
    run_dir: Path
    release_json: Path
    cmdline: Path
    dev_flag: Path = Path("/state/mpe/dev-mode")
    dev_checkout: Path = Path("/state/dev/MPE-Module")
    dt_bootloader: Path | None = None  # tests only; the installer's default otherwise

    @classmethod
    def from_env(cls) -> "UpdatePaths":
        return cls(
            state_dir=Path(os.environ.get("MPE_UPDATE_STATE_DIR", "/state/mpe/update")),
            run_dir=Path(os.environ.get("MPE_RUN_DIR", "/run/mpe")),
            release_json=Path(os.environ.get("MPE_RELEASE_JSON", "/usr/lib/mpe/release.json")),
            cmdline=Path("/proc/cmdline"),
            dev_flag=Path(os.environ.get("MPE_DEV_FLAG", "/state/mpe/dev-mode")),
            dev_checkout=Path(os.environ.get("MPE_DEV_CHECKOUT", "/state/dev/MPE-Module")),
        )

    @property
    def request_file(self) -> Path:
        return self.run_dir / "update-request.json"

    @property
    def check_request_file(self) -> Path:
        return self.run_dir / "update-check-request.json"

    @property
    def cancel_file(self) -> Path:
        return self.run_dir / "update-cancel"


@dataclass(frozen=True)
class UpdateView:
    is_image: bool = False
    installed_version: str | None = None
    installed_build: int | None = None
    available: dict | None = None
    checked_at: str | None = None
    check_result: str | None = None  # status.json "result": current, available, ...
    usb_offer: dict | None = None
    usb_key: dict | None = None
    progress: dict | None = None
    outcome: tuple[str, str] | None = None
    check_request_id: str | None = None
    check_outcome: str | None = None
    beta: bool = False
    allow_unsigned: bool = False
    # The slot is written and waits for a restart (interrupted, or the installer
    # refused the restart with code 11 because a bootable stick is attached).
    finish_pending: bool = False
    finish_via: str | None = None  # "usb" when a USB install was refused
    usb_present: bool = False
    finish_version: str | None = None
    dev_mode: bool = False
    dev_branch: str | None = None
    dev_commit: str | None = None

    @property
    def dev_lines(self) -> tuple[str, ...]:
        """The detail of the Dev mode row: each fact on its own line."""
        lines = []
        if self.dev_branch:
            lines.append(f"Branch {self.dev_branch}")
        if self.dev_commit:
            lines.append(f"Commit {self.dev_commit}")
        return tuple(lines) or ("Checkout not readable",)

    @property
    def outcome_lines(self) -> tuple[str, ...]:
        """The detail of the Last update row: the verdict, then its version on its own line."""
        if not self.outcome:
            return ()
        kind, text = self.outcome
        if kind == "updated" and text.startswith(UPDATED_TO):
            return ("Updated", f"Version {text[len(UPDATED_TO):]}")
        return (text,)

    @property
    def finish_remove_stick(self) -> bool:
        """Finishing waits for the stick to come out."""
        return self.finish_pending and self.usb_present and self.finish_code11

    @property
    def finish_code11(self) -> bool:
        error = (self.progress or {}).get("error")
        return isinstance(error, dict) and _as_int(error.get("code")) == 11

    @property
    def installing(self) -> bool:
        return bool(self.progress) and self.progress.get("state") in NON_TERMINAL

    @property
    def update_ready(self) -> bool:
        """A newer signed release is on offer from the network."""
        if self.dev_mode or not self.is_image or not self.available:
            return False
        build = _as_int(self.available.get("build"))
        return build is not None and build > (self.installed_build or 0)

    @property
    def badge(self) -> bool:
        if self.dev_mode or not self.is_image or self.installing:
            return False
        return self.update_ready or self.usb_offer is not None

    @property
    def usb_offer_label(self) -> str:
        return f"Install update from USB ({(self.usb_offer or {}).get('version', 'new')})"

    @property
    def usb_offer_unsigned(self) -> bool:
        return bool(self.usb_offer) and self.usb_offer.get("signature") == "unchecked"

    @property
    def can_cancel(self) -> bool:
        return self.installing and (self.progress or {}).get("state") == "restarting"

    @property
    def version_lines(self) -> tuple[str, ...]:
        """The detail of the Version row: the version, then its build on its own line."""
        if not self.is_image:
            return (NOT_AN_IMAGE,)
        if self.installed_version and self.installed_build:
            return (self.installed_version, f"Build {self.installed_build}")
        return (self.installed_version or "Unknown",)

    @property
    def root_subtitle(self) -> str:
        if not self.is_image:
            return NOT_AN_IMAGE
        if self.update_ready:
            return f"Update available: {self.available.get('version', 'new')}"
        if self.usb_offer is not None:
            return f"Update available: {self.usb_offer.get('version', 'new')}"
        return f"Version {self.installed_version}" if self.installed_version else "Version unknown"


def _read_head(git_dir: Path) -> tuple[str | None, str | None]:
    """(branch, short commit) from a .git directory, read as files (no fork).

    A detached HEAD has no branch. A ref only in packed-refs is looked up there.
    """
    try:
        head = (git_dir / "HEAD").read_text().strip()
    except OSError:
        return None, None
    if not head.startswith("ref: "):
        return None, head[:7] or None
    ref = head[5:].strip()
    branch = ref[len("refs/heads/"):] if ref.startswith("refs/heads/") else ref
    sha = None
    try:
        sha = (git_dir / ref).read_text().strip()
    except OSError:
        try:
            for line in (git_dir / "packed-refs").read_text().splitlines():
                if line.endswith(" " + ref):
                    sha = line.split()[0]
        except OSError:
            pass
    return branch, (sha[:7] if sha else None)


def _load_trial():
    """The installer's ``mpe_trial`` module, from this checkout (None if absent)."""
    import importlib
    import sys

    here = str(Path(__file__).resolve().parents[1] / "scripts" / "update")
    if here not in sys.path:
        sys.path.append(here)
    try:
        return importlib.import_module("mpe_trial")
    except ImportError:
        return None


def _as_int(value) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _read_json(path: Path) -> dict | None:
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.loads(handle.read(65536))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _signature(path: Path):
    try:
        st = os.stat(path)
    except OSError:
        return None
    return (st.st_mtime_ns, st.st_size)


class UpdateStatusReader:
    """Stat the update files every ``POLL_INTERVAL_S`` and re-parse on change.

    Called once per frame from the run loop. Between rounds a call is a clock
    read and a comparison. The pending and last-result records are only
    watched while the Software view is open.
    """

    def __init__(
        self,
        paths: UpdatePaths | None = None,
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.paths = paths or UpdatePaths.from_env()
        self._clock = clock
        self._next_round = float("-inf")
        self._sigs: dict[str, object] = {}
        self._view = UpdateView()
        self._tap_id: str | None = None
        self._tap_at = 0.0
        self.rounds = 0
        self._last_offer_version: str | None = None

    @property
    def view(self) -> UpdateView:
        return self._view

    def _files(self, software_open: bool) -> dict[str, Path]:
        p = self.paths
        files = {
            "release": p.release_json,
            "cmdline": p.cmdline,
            "status": p.state_dir / "status.json",
            "check": p.run_dir / "update-check.json",
            "progress": p.run_dir / "update-progress.json",
            "usb": p.run_dir / "usb-update.json",
            "settings": p.state_dir / "settings.json",
            "trusted": p.state_dir / "trusted-keys",
            "dev": p.dev_flag,
            "dev_head": p.dev_checkout / ".git" / "HEAD",
            # A pull moves the branch's ref, not HEAD; the reflog changes with both.
            "dev_log": p.dev_checkout / ".git" / "logs" / "HEAD",
        }
        if software_open:
            files["pending"] = p.state_dir / "pending.json"
            files["result"] = p.state_dir / "last-result.json"
        return files

    def poll(self, *, software_open: bool = False) -> bool:
        """Run a round if one is due. True when the view was rebuilt."""
        now = self._clock()
        if now < self._next_round:
            return False
        self._next_round = now + POLL_INTERVAL_S
        self.rounds += 1
        files = self._files(software_open)
        sigs = {name: _signature(path) for name, path in files.items()}
        if sigs == self._sigs:
            return False
        self._sigs = sigs
        self._view = self._build(files)
        return True

    def _build(self, files: dict[str, Path]) -> UpdateView:
        release = _read_json(files["release"]) if self._sigs.get("release") else None
        try:
            cmdline = files["cmdline"].read_text(errors="replace").split()
        except OSError:
            cmdline = []
        is_image = release is not None and sum(1 for t in cmdline if t.startswith("mpe.slot=")) == 1

        status = _read_json(files["status"]) or {}
        installed = status.get("installed") if isinstance(status.get("installed"), dict) else {}
        release = release or {}
        version = release.get("version") or installed.get("version")
        build = _as_int(release.get("build")) or _as_int(installed.get("build"))

        available = status.get("available") if status.get("result") == "available" else None
        if not isinstance(available, dict):
            available = None

        check = _read_json(files["check"]) or {}
        progress = _read_json(files["progress"])
        usb = _read_json(files["usb"]) or {}
        settings = _read_json(files["settings"]) or {}
        allow_unsigned = settings.get("allow_unsigned") is True
        offer = self._usb_offer(usb, build, allow_unsigned)
        key = self._usb_key(usb, files["trusted"])

        outcome = None
        if progress and progress.get("state") not in NON_TERMINAL:
            outcome = self._progress_outcome(progress)
        if outcome is None and "pending" in files:
            outcome = self._record_outcome(files, version, build)

        code11 = (
            bool(progress)
            and progress.get("state") == "failed"
            and isinstance(progress.get("error"), dict)
            and _as_int(progress["error"].get("code")) == 11
        )
        finish_pending = bool(outcome) and (outcome[0] == "interrupted" or (outcome[0] == "failed" and code11))
        usb_present = any(bool(usb.get(k)) for k in ("offers", "keys", "devices"))
        if offer is not None:
            self._last_offer_version = str(offer.get("version", "")) or None
        finish_version = None
        if finish_pending:
            for src in (progress, offer, available):
                if isinstance(src, dict) and src.get("version"):
                    finish_version = str(src["version"])
                    break
            finish_version = finish_version or self._last_offer_version

        dev_mode = files["dev"].exists()
        dev_branch = dev_commit = None
        if dev_mode:
            dev_branch, dev_commit = _read_head(files["dev_head"].parent)

        return UpdateView(
            dev_mode=dev_mode,
            dev_branch=dev_branch,
            dev_commit=dev_commit,
            finish_pending=finish_pending,
            finish_via=(str((progress or {}).get("source")) if code11 else None),
            usb_present=usb_present,
            finish_version=finish_version,
            is_image=is_image,
            installed_version=version,
            installed_build=build,
            available=available,
            checked_at=status.get("checked_at") if isinstance(status.get("checked_at"), str) else None,
            check_result=status.get("result") if isinstance(status.get("result"), str) else None,
            usb_offer=offer,
            usb_key=key,
            progress=progress,
            outcome=outcome,
            check_request_id=check.get("request_id"),
            check_outcome=check.get("outcome") if isinstance(check.get("outcome"), str) else None,
            beta=settings.get("beta") is True,
            allow_unsigned=allow_unsigned,
        )

    @staticmethod
    def _usb_offer(usb: dict, installed_build: int | None, allow_unsigned: bool = False) -> dict | None:
        """The newest offer above the installed build. An unchecked one counts only
        while "Allow unsigned updates" is on: the list can outlive the setting."""
        offers = usb.get("offers")
        if not isinstance(offers, list):
            return None
        usable = [
            o
            for o in offers
            if isinstance(o, dict)
            and (_as_int(o.get("build")) or 0) > (installed_build or 0)
            and isinstance(o.get("path"), str)
            and (o.get("signature") != "unchecked" or allow_unsigned)
        ]
        if not usable:
            return None
        return max(usable, key=lambda o: _as_int(o.get("build")) or 0)

    @staticmethod
    def _usb_key(usb: dict, trusted_dir: Path) -> dict | None:
        """The first key on a stick that this unit does not trust yet."""
        keys = usb.get("keys")
        if not isinstance(keys, list):
            return None
        for key in keys:
            if not isinstance(key, dict) or not isinstance(key.get("path"), str):
                continue
            fpr = key.get("fingerprint")
            if not isinstance(fpr, str) or not _FPR_RE.fullmatch(fpr):
                continue
            if (trusted_dir / f"{fpr.upper()}.gpg").exists():
                continue
            return key
        return None

    @staticmethod
    def _progress_outcome(progress: dict) -> tuple[str, str] | None:
        state = progress.get("state")
        if state == "cancelled":
            return "cancelled", "Install cancelled"
        if state != "failed":
            return None
        error = progress.get("error") if isinstance(progress.get("error"), dict) else {}
        code = _as_int(error.get("code"))
        if code in FAILURE_MESSAGES:
            return "failed", FAILURE_MESSAGES[code]
        return "failed", f"Install failed (code {code if code is not None else '?'})"

    def _record_outcome(self, files, version, build) -> tuple[str, str] | None:
        """The verdict of ``mpe_trial.status`` (the installer's own state machine,
        so the two cannot drift): file reads only, no fork."""
        trial = _load_trial()
        if trial is None:
            return None
        paths = self.paths
        kwargs = {"state_dir": paths.state_dir.parent.parent, "cmdline": paths.cmdline}
        if paths.dt_bootloader is not None:
            kwargs["dt_bootloader"] = paths.dt_bootloader
        try:
            verdict = trial.status(trial.Ctx(**kwargs))
        except Exception:  # a record this module cannot read is no outcome
            return None
        state = verdict.get("state")
        if state == "interrupted":
            return "interrupted", "Install interrupted. Tap to finish"
        if state == "rolled_back":
            reason = str(verdict.get("message") or "Rolled back")
            return "rolled_back", reason
        if state == "ok":
            result = _read_json(files["result"]) or {}
            shown = result.get("version") or (version if _as_int(result.get("build")) == build else None)
            return "updated", f"{UPDATED_TO}{shown}" if shown else "Updated"
        return None

    # -- derived text ----------------------------------------------------

    def progress_line(self) -> str | None:
        """The one-line install state, with a live restart countdown."""
        view = self._view
        if not view.installing:
            return None
        progress = view.progress or {}
        state = progress.get("state")
        if state in ("downloading", "reading"):
            word = "Downloading" if state == "downloading" else "Reading"
            return f"{word} {progress.get('chunk', 0)} of {progress.get('of', 0)}"
        if state == "waiting-network":
            return "Waiting for network"
        if state in ("verifying", "writing-boot"):
            return "Checking"
        if state == "restarting":
            at = progress.get("restart_at")
            left = 0 if not isinstance(at, (int, float)) else max(0, math.ceil(at - time.time()))
            return f"Restarting in {left} s"
        return "Preparing"

    def progress_fraction(self) -> float | None:
        """How far the install is, 0..1, or None when no fraction is known.

        Only the chunked phases (downloading, reading) know one. Preparing,
        waiting for the network, checking and the restart have none, so the
        bar for them is indeterminate.
        """
        if not self._view.installing:
            return None
        progress = self._view.progress or {}
        if progress.get("state") not in ("downloading", "reading"):
            return None
        total, chunk = progress.get("of"), progress.get("chunk", 0)
        if not isinstance(total, (int, float)) or isinstance(total, bool) or total <= 0:
            return None
        if not isinstance(chunk, (int, float)) or isinstance(chunk, bool):
            return None
        return max(0.0, min(1.0, chunk / total))

    def now(self) -> float:
        """The reader's clock, so the update card's timers run on the same one."""
        return self._clock()

    def refresh_now(self) -> None:
        """Make the next poll a round (after a tap that changes the files)."""
        self._next_round = float("-inf")

    def note_check_tap(self, request_id: str) -> None:
        self._tap_id = request_id
        self._tap_at = self._clock()

    @property
    def checking(self) -> bool:
        if self._tap_id is None:
            return False
        if self._clock() - self._tap_at >= CHECK_CAP_S:
            return False
        return self._view.check_request_id != self._tap_id

    def check_message(self) -> str | None:
        """Why the last MANUAL check failed, or None.

        Only an attempt that answers this session's own tap counts (matching
        request_id), so background checks, which carry no id, stay silent.
        """
        if self._tap_id is None or self._view.check_request_id != self._tap_id:
            return None
        return CHECK_FAILURES.get(self._view.check_outcome)

    def check_lines(self) -> tuple[str, ...]:
        """When this unit last asked and what it found, one fact per line.

        Phones say so on the page after a check finds nothing (iOS "iOS is up
        to date", Android "Your system is up to date"), with when it checked.
        Each fact is its own detail line, so a time is never split by a wrap.
        """
        if self.checking:
            return ("Checking…",)
        stamp = self._view.checked_at
        if not stamp:
            return ("Not checked yet",)
        try:
            when = datetime.fromisoformat(stamp.replace("Z", "+00:00")).astimezone()
        except ValueError:
            return ("Not checked yet",)
        today = datetime.now().astimezone().date()
        if when.date() == today:
            stamp_text = f"today {when.strftime('%H:%M')}"
        elif (today - when.date()).days == 1:
            stamp_text = f"yesterday {when.strftime('%H:%M')}"
        else:
            stamp_text = when.strftime('%Y-%m-%d %H:%M')
        checked = f"Checked {stamp_text}"
        if self._view.check_result == "current":
            return ("Up to date", checked)
        return (checked,)
