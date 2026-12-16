"""What a pad press means — as pure functions over engine state.

SooperLooper is the authority on what a loop is doing. The bench used to keep
a parallel `self.state` and *write* to it the moment a command was sent, which
made the two disagree for as long as the engine took to answer. Every symptom
that followed was a variation on the same theme: a pad lit solid green over a
loop that had recorded nothing, a queued stop that a poll silently cancelled,
a grid that stayed quantized after a reset.

The fix is not to delete the bench's idea of state — that idea is load-bearing.
A double tap has to mean "record exactly one cycle" even though the engine has
not yet acknowledged the first tap, and a second tap during a quantized mute
has to mean "actually, keep playing". Both need to know what we just asked for.

The fix is to stop calling intent truth. There are two variables here:

    sl_state   what the engine reports. Authoritative, always.
    pending    what we asked for and have not yet seen confirmed. Expires.

Dispatch reads the two together. The LED renders `pending` as a *blink* and
only ever paints a solid colour from `sl_state` — so an unconfirmed intent is
always visually distinct from an accomplished fact. That distinction is the
whole design, and it is what a solid-green-over-silence bug is made of.

Everything here is a pure function: no OSC, no MIDI, no clock. The caller
executes the plan.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import looper_timing as timing

from sl_loop_states import (
    ACTIVE_PLAY,
    SL_STATE_INSERTING,
    SL_STATE_MUTE,
    SL_STATE_MULTIPLYING,
    SL_STATE_OFF,
    SL_STATE_OFF_MUTED,
    SL_STATE_OVERDUBBING,
    SL_STATE_PAUSED,
    SL_STATE_PLAYING,
    SL_STATE_RECORDING,
    SL_STATE_WAIT_START,
    SL_STATE_WAIT_STOP,
)

STATE_IDLE = "idle"
STATE_RECORDING = "recording"
STATE_PLAYING = "playing"
STATE_STOPPED = "stopped"

_FROM_SL = {
    SL_STATE_OFF: STATE_IDLE,
    SL_STATE_RECORDING: STATE_RECORDING,
    SL_STATE_WAIT_START: STATE_RECORDING,
    SL_STATE_WAIT_STOP: STATE_RECORDING,
    SL_STATE_PLAYING: STATE_PLAYING,
    SL_STATE_OVERDUBBING: STATE_PLAYING,
    SL_STATE_MULTIPLYING: STATE_PLAYING,
    SL_STATE_INSERTING: STATE_PLAYING,
    SL_STATE_PAUSED: STATE_STOPPED,
    SL_STATE_MUTE: STATE_STOPPED,
    SL_STATE_OFF_MUTED: STATE_IDLE,
}


def derive_state(sl_state: int) -> str:
    """The engine's state, in the bench's vocabulary. Total, never guesses.

    Unknown codes fall back to idle rather than raising: an engine that invents
    a state must not take the control surface down with it.
    """
    return _FROM_SL.get(sl_state, STATE_IDLE)


def effective_state(sl_state: int, pending: str | None) -> str:
    """What the pad should behave as, given truth and unconfirmed intent.

    `pending` wins until the engine catches up. It is the caller's job to expire
    it — see `pending_resolved`.
    """
    return pending if pending is not None else derive_state(sl_state)


def pending_resolved(sl_state: int, pending: str | None) -> bool:
    """Has the engine caught up with what we asked for?

    True also when the engine went somewhere we did not ask for at all. That is
    not an error to suppress: the engine is the authority, and a pending intent
    that reality has overtaken is stale by definition.
    """
    if pending is None:
        return True
    return derive_state(sl_state) == pending


@dataclass(frozen=True)
class Plan:
    """What to do about a tap. Commands are SooperLooper `hit` verbs, in order."""

    commands: tuple[str, ...] = ()
    # Derived state to hold until the engine confirms it. None = expect nothing.
    expect: str | None = None
    arm_grid: bool = False
    queue_stop: bool = False
    begin_quantize_wait: bool = False
    # A re-tap that aborts a queued mute or launch: clear intent, expect nothing.
    cancel_pending: bool = False
    note: str = ""


def plan_gesture(
    *,
    edge: str,
    sl_state: int,
    pending: str | None,
    grid_established: bool,
    is_defining: bool,
    tail_capture_enabled: bool = False,
    sounding: bool | None = None,
) -> Plan:
    """The whole gesture vocabulary, split by which physical edge fired.

    Record **starts on pad down** so the player can touch and play on the same
    beat. The old release-to-start path ate everything played during the press
    and until lift — especially painful on the first/defining take.

    Record **stops on pad down** while the engine is actually capturing; launch
    and mute stay on pad up (musical toggles, not time-critical attacks).
    """
    if edge == "up" and pending is not None:
        # Pending cancel is checked against engine truth, not effective_state.
        # Otherwise a queued mute makes the pad look Stopped and a re-tap
        # launches instead of aborting the mute (multi-clip-per-track-spec P0).
        if pending == STATE_STOPPED and sl_state in ACTIVE_PLAY:
            return Plan(
                commands=("mute_off",),
                cancel_pending=True,
                note="cancel pending mute — keep playing",
            )
        if pending == STATE_PLAYING and sl_state in (SL_STATE_MUTE, SL_STATE_PAUSED):
            # pause_on clears a queued trigger at the bar. CONFIRMED on
            # hardware by ear, SP3b-B (2026-08-27): clip stopped, tap to queue
            # the launch, tap again before the bar, and it stays silent.
            # Verified by ear rather than by polling state on purpose — SL sets
            # the target state optimistically the instant the trigger is
            # queued, so /sl/N/get state reports 4 for a launch that is later
            # cancelled. Two automated runs PASSed vacuously on exactly that.
            return Plan(
                commands=("pause_on",),
                cancel_pending=True,
                note="cancel pending launch",
            )

    state = effective_state(sl_state, pending)

    if state == STATE_IDLE:
        if edge != "down":
            return Plan()
        # This branch used to answer "does this record wait?" itself, from
        # `grid_established`. That is the same question `slot_runtime` asks for
        # launching, and answering it here with a different predicate is how
        # "a silent session needs no count-in" came to apply to launching and
        # never to recording -- D0. The table decides now: when D0 is answered,
        # the row changes and this call site follows without being edited.
        moment = timing.when(
            timing.RECORD_START,
            timing.Session(
                grid=grid_established,
                sounding=sounding,
                defining=not grid_established,
            ),
        )
        if not grid_established:
            return Plan(
                commands=("record",),
                expect=STATE_RECORDING,
                arm_grid=True,
                note=moment.why,
            )
        return Plan(commands=("record",), expect=STATE_RECORDING)

    if state == STATE_RECORDING:
        if edge != "down":
            return Plan()
        if sl_state == SL_STATE_WAIT_STOP:
            # A stop is already queued in the engine and the quantize wait has
            # since expired. `record` here cancels that stop and keeps
            # recording, which is what a player tapping again means.
            return Plan(commands=("record",))
        if is_defining and tail_capture_enabled:
            # Defining take: one `overdub` hit closes the take AND starts
            # overdubbing at the same sample, inside SL's audio thread. The
            # ring-out of the notes the take cut off lands in the loop head.
            # Works even when OSC lags (OffMuted / WAIT_START) — never queue_stop.
            # `overdub` only when the engine is genuinely RECORDING. From
            # WAIT_START / OffMuted (OSC lagging) a bare `record` is what stops
            # the take; sending `overdub` there is untested and losing the take
            # is worse than losing the ring-out. Never queue_stop either way.
            recording = sl_state == SL_STATE_RECORDING
            return Plan(
                commands=("overdub",) if recording else ("record",),
                expect=STATE_PLAYING,
                note=("stop + overdub the ring-out (one hit)" if recording
                      else "stop now — engine not confirmed recording, no ring-out"),
            )
        if sl_state != SL_STATE_RECORDING:
            # Armed, or asked-for-but-unconfirmed. Either way the engine may be
            # sitting in WAIT_START, where `record` arrives as CANCEL and loses
            # the take outright. Queue the stop and fire it the moment recording
            # actually begins, so a double tap records exactly one cycle:
            # starts on the next boundary, ends on the one after.
            return Plan(
                queue_stop=True,
                expect=STATE_RECORDING,
                note="stop queued — will record exactly one cycle",
            )
        # Not decided here. `looper_timing` owns "does this wait?" for every
        # action on the surface, and this used to be the second place that
        # answered it -- off a `quantized` flag the bench set ONCE at startup
        # from MPE_SL_SYNC_MODE and never updated afterwards. That is the
        # mode, not the state, and the looper transport clock design named
        # tracking the setting instead of the state as "the recurring bug
        # shape" before this line was ever written.
        wait = not timing.when(
            timing.RECORD_CLOSE,
            timing.Session(grid=grid_established, sounding=True,
                           defining=is_defining),
        ).immediate
        if tail_capture_enabled and grid_established and not is_defining:
            return Plan(
                commands=("overdub",),
                expect=None if wait else STATE_PLAYING,
                begin_quantize_wait=wait,
                note=(
                    "stop at bar + overdub the ring-out"
                    if wait
                    else "stop + overdub the ring-out"
                ),
            )
        return Plan(
            commands=("record",),
            expect=None if wait else STATE_PLAYING,
            begin_quantize_wait=wait,
        )

    if sl_state == SL_STATE_OVERDUBBING:
        # The take closed into an overdub; this press ends it. Checked against
        # sl_state directly because derive_state folds OVERDUBBING into
        # "playing", where a press means mute.
        if edge != "down":
            return Plan()
        return Plan(
            commands=("overdub",),
            expect=STATE_PLAYING,
            note="end the ring-out overdub",
        )

    if state == STATE_PLAYING:
        if edge != "up":
            return Plan()
        # Mute rather than pause: a muted loop keeps RUNNING, so it stays locked
        # to the grid and relaunching it is back in phase with everything else.
        return Plan(commands=("mute_on",), expect=STATE_STOPPED)

    if state == STATE_STOPPED:
        if edge != "up":
            return Plan()
        # `trigger` alone: it lifts a mute AND a pause, waits for the bar and
        # plays from the top (MEASURED 2026-09-07, tests/engine). The
        # `pause_off` that used to precede it resumes at once from the stored
        # position — the mid-loop launch heard on 2026-08-30. Same answer as
        # slot_runtime.LAUNCH_COMMANDS; keep them in step.
        return Plan(
            commands=("trigger",),
            expect=STATE_PLAYING,
            note="launch queued — starts on the bar",
        )

    if edge == "up":
        return Plan(commands=("record",), expect=STATE_RECORDING)
    return Plan()


def plan_tap(
    *,
    sl_state: int,
    pending: str | None,
    grid_established: bool,
    is_defining: bool,
    tail_capture_enabled: bool = False,
) -> Plan:
    """Legacy entry: both edges on release. Prefer plan_gesture in the bench."""
    down = plan_gesture(
        edge="down",
        sl_state=sl_state,
        pending=pending,
        grid_established=grid_established,
        is_defining=is_defining,
        tail_capture_enabled=tail_capture_enabled,
    )
    if down.commands or down.queue_stop or down.arm_grid:
        return down
    return plan_gesture(
        edge="up",
        sl_state=sl_state,
        pending=pending,
        grid_established=grid_established,
        is_defining=is_defining,
        tail_capture_enabled=tail_capture_enabled,
    )
