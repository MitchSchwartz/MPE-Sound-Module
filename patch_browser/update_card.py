"""The Software settings update card as one state machine.

A phone's software-update page has ONE primary control in a fixed place. Its
label, detail, indicator and action all follow one state. This module is that
state, written once:

* ``update_phase`` is a pure function: files (``UpdateView``), the reader's
  derived text (``ReaderFacts``), the UI's own transient state (``UiState``)
  and the time give one ``Phase``.
* ``card_for`` turns the phase into the one description of the card (label,
  detail lines, indicator, action id). Layout, drawing and tap dispatch all read
  that description, so they cannot disagree about what the card is.
* ``UpdateCardController`` owns the transient state the files cannot know
  (verifying, confirming, an install asked for and not yet started, the
  "newer than" note). It takes a clock, so tests drive time without sleeping.

Precedence: a progress record wins over any UI-owned state. An install started
over SSH shows INSTALLING with no tap on this unit.

Nothing here forks, blocks or touches the network.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, replace
from enum import Enum
from typing import Callable

from patch_browser.ui_text import settings_detail_lines
from patch_browser.update_status import UpdateStatusReader, UpdateView

# No progress record within this long of the install request being written
# means the installer never ran (the unit failed to start, or the request was
# dropped). The installer's first record normally appears within a second or two.
START_TIMEOUT_S = 30.0

DID_NOT_START = "The update did not start"


class Phase(Enum):
    NOT_IMAGE = "not-image"
    DEV_MODE = "dev-mode"
    IDLE = "idle"
    CHECKING = "checking"
    AVAILABLE = "available"
    VERIFYING = "verifying"
    CONFIRMING = "confirming"
    STARTING = "starting"
    INSTALLING = "installing"
    RESTARTING = "restarting"
    FINISH_PENDING = "finish-pending"
    FAILED = "failed"

    @property
    def busy(self) -> bool:
        """An install is under way (or about to be): nothing else is offered."""
        return self in (Phase.STARTING, Phase.INSTALLING, Phase.RESTARTING)


class Indicator(Enum):
    NONE = "none"
    SPINNER = "spinner"
    BAR = "bar"  # determinate: Card.fraction
    BAR_INDETERMINATE = "bar-indeterminate"

    @property
    def is_bar(self) -> bool:
        return self in (Indicator.BAR, Indicator.BAR_INDETERMINATE)


@dataclass(frozen=True)
class ReaderFacts:
    """What the status reader derives from its files and clock."""

    checking: bool = False
    check_message: str | None = None
    check_lines: tuple[str, ...] = ()
    progress_line: str | None = None
    progress_fraction: float | None = None


def reader_facts(reader: UpdateStatusReader) -> ReaderFacts:
    return ReaderFacts(
        checking=reader.checking,
        check_message=reader.check_message(),
        check_lines=reader.check_lines(),
        progress_line=reader.progress_line(),
        progress_fraction=reader.progress_fraction(),
    )


@dataclass(frozen=True)
class UiState:
    """The transient state only the UI knows."""

    verifying: bool = False
    confirming: bool = False
    # Set when an install request was written; cleared by a retry or when the
    # install ends in anything but a failure. ``install_baseline`` is the
    # progress record that was on disk then, so an older terminal record is not
    # mistaken for this install's answer.
    install_asked_at: float | None = None
    install_baseline: dict | None = None
    install_version: str = ""
    newer_note: tuple[int, str] | None = None


@dataclass(frozen=True)
class Card:
    """The one description of the primary card."""

    phase: Phase
    label: str = ""
    detail: tuple[str, ...] = ()
    indicator: Indicator = Indicator.NONE
    action: str | None = None
    fraction: float | None = None


def finish_text(view: UpdateView) -> tuple[str, str]:
    label = "Remove the USB stick to finish" if view.finish_remove_stick else "Finish update"
    sub = f"Version {view.finish_version}" if view.finish_version else "Install interrupted"
    return label, sub


def finish_hit_name(view: UpdateView) -> str:
    return "software_finish_wait" if view.finish_remove_stick else "software_outcome"


def _fresh_progress(view: UpdateView, ui: UiState) -> bool:
    """A progress record that this install wrote (not the one already on disk)."""
    return view.progress is not None and view.progress != ui.install_baseline


def _install_failed(view: UpdateView, ui: UiState) -> bool:
    """This session's install ended in a terminal failure the main card owns.

    A code 11 failure (a bootable stick is attached) is a finish, not a failure
    (FINISH_PENDING, or the USB row when the install came from the stick).
    """
    return (
        _fresh_progress(view, ui)
        and (view.progress or {}).get("state") == "failed"
        and not view.finish_pending
    )


def update_phase(view: UpdateView, facts: ReaderFacts, ui: UiState, now: float) -> Phase:
    if not view.is_image:
        return Phase.NOT_IMAGE
    # Files first: a progress record always wins over what the UI believes.
    if view.installing:
        return Phase.RESTARTING if (view.progress or {}).get("state") == "restarting" else Phase.INSTALLING
    if ui.install_asked_at is not None:
        if not _fresh_progress(view, ui):
            if now - ui.install_asked_at >= START_TIMEOUT_S:
                return Phase.FAILED
            return Phase.STARTING
        if _install_failed(view, ui):
            return Phase.FAILED
    if view.finish_pending and view.finish_via != "usb":
        return Phase.FINISH_PENDING
    if view.dev_mode:
        return Phase.DEV_MODE
    if ui.confirming:
        return Phase.CONFIRMING
    if ui.verifying:
        return Phase.VERIFYING
    if facts.checking:
        return Phase.CHECKING
    if view.update_ready:
        return Phase.AVAILABLE
    return Phase.IDLE


def _available_detail(view: UpdateView, facts: ReaderFacts, ui: UiState) -> tuple[str, ...]:
    available = view.available or {}
    version = str(available.get("version", ""))
    lines = [f"Version {version}"] if version else []
    if ui.newer_note and _as_int(available.get("build")) == ui.newer_note[0]:
        lines.append(ui.newer_note[1])
    summary = str(available.get("summary") or "")
    if summary:
        lines.append(summary)
    if facts.check_message:
        lines.append(facts.check_message)
    return tuple(lines)


def _as_int(value) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _failure_reason(view: UpdateView) -> str:
    outcome = view.outcome
    if outcome and outcome[0] == "failed":
        return outcome[1]
    return DID_NOT_START


def card_for(view: UpdateView, facts: ReaderFacts, ui: UiState, now: float) -> Card:
    phase = update_phase(view, facts, ui, now)
    if phase is Phase.NOT_IMAGE:
        return Card(phase)
    if phase in (Phase.IDLE, Phase.DEV_MODE):
        detail = settings_detail_lines(*facts.check_lines, facts.check_message or "")
        return Card(phase, "Check for updates", tuple(detail), action="software_check")
    if phase is Phase.CHECKING:
        return Card(phase, "Check for updates", ("Checking…",), Indicator.SPINNER)
    if phase is Phase.AVAILABLE:
        return Card(phase, "Install update", _available_detail(view, facts, ui), action="software_install")
    if phase is Phase.VERIFYING:
        return Card(phase, "Install update", ("Checking for a newer version…",), Indicator.SPINNER)
    if phase is Phase.CONFIRMING:
        return Card(phase, "Install update", _available_detail(view, facts, ui))
    if phase is Phase.STARTING:
        return Card(phase, "Installing", ("Starting…",), Indicator.BAR_INDETERMINATE)
    if phase in (Phase.INSTALLING, Phase.RESTARTING):
        progress = view.progress or {}
        version = progress.get("version") or ui.install_version or view.finish_version
        lines = ([f"Version {version}"] if version else []) + [facts.progress_line or "Preparing"]
        fraction = facts.progress_fraction if phase is Phase.INSTALLING else None
        indicator = Indicator.BAR if fraction is not None else Indicator.BAR_INDETERMINATE
        return Card(phase, "Installing", tuple(lines), indicator, fraction=fraction)
    if phase is Phase.FINISH_PENDING:
        label, sub = finish_text(view)
        return Card(phase, label, (sub,), action=finish_hit_name(view))
    # FAILED
    return Card(phase, "Update failed", (_failure_reason(view),), action="software_retry")


class UpdateCardController:
    """The UI-owned transient state of the card, with an injected clock."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self.ui = UiState()
        self._verify: dict | None = None

    def now(self) -> float:
        return self._clock()

    # -- reads -------------------------------------------------------------

    def card(self, reader: UpdateStatusReader) -> Card:
        return card_for(reader.view, reader_facts(reader), self.ui, self._clock())

    def phase(self, reader: UpdateStatusReader) -> Phase:
        return update_phase(reader.view, reader_facts(reader), self.ui, self._clock())

    # -- verify (the install tap's re-check) -------------------------------

    def begin_verify(self, build: int, version: str) -> None:
        self._verify = {"build": build, "version": version, "request_id": None}
        self.ui = replace(self.ui, verifying=True, newer_note=None)

    def verify_requested(self, request_id: str | None) -> None:
        self._verify["request_id"] = request_id

    def abandon_verify(self) -> None:
        self._verify = None
        self.ui = replace(self.ui, verifying=False)

    def resolve_verify(self, view: UpdateView, checking: bool) -> str | None:
        """Finish the check an Install tap started.

        None: no verify was under way. "wait": the answer is not in yet.
        "confirm": same build, or the check failed (the build already found is
        still valid): open the confirm screen. "newer": a newer build is on
        offer (note recorded). "withdrawn": the release is gone.
        """
        verify = self._verify
        if not verify:
            return None
        if checking:
            return "wait"
        self._verify = None
        self.ui = replace(self.ui, verifying=False)
        answered = view.check_request_id == verify["request_id"]
        if answered and view.update_ready and _as_int(view.available.get("build")) > verify["build"]:
            self.ui = replace(
                self.ui,
                newer_note=(
                    _as_int(view.available.get("build")),
                    f"Newer than {verify['version']}, found just now",
                ),
            )
            return "newer"
        if answered and not view.update_ready:
            return "withdrawn"
        return "confirm"

    # -- confirm -----------------------------------------------------------

    def open_confirm(self) -> None:
        self.ui = replace(self.ui, confirming=True)

    def cancel_confirm(self) -> None:
        self.ui = replace(self.ui, confirming=False)

    def sync_confirm_screen(self, confirm_open: bool) -> None:
        """The confirm screen was left some other way (back, power): no longer confirming."""
        if self.ui.confirming and not confirm_open:
            self.cancel_confirm()

    # -- install -----------------------------------------------------------

    def install_requested(self, version: str, baseline_progress: dict | None) -> None:
        self.ui = replace(
            self.ui,
            confirming=False,
            install_asked_at=self._clock(),
            install_baseline=dict(baseline_progress) if baseline_progress else None,
            install_version=version,
        )

    def install_not_requested(self) -> None:
        self.cancel_confirm()

    def retry(self) -> None:
        """Leave FAILED: the next card is a fresh start."""
        self.ui = replace(self.ui, install_asked_at=None, install_baseline=None, install_version="")

    def observe(self, view: UpdateView) -> None:
        """Drop the install bookkeeping once the install ended in anything but a failure."""
        ui = self.ui
        if ui.install_asked_at is None or view.installing or not _fresh_progress(view, ui):
            return
        if not _install_failed(view, ui):
            self.retry()
