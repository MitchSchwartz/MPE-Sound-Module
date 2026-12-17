"""Shared pressed-state tracking for touch targets.

Inside a scrollable area a press is *delayed* (the platform pattern: Android's
"prepressed" state, iOS ``delaysContentTouches``): the highlight shows only once
``PRESS_DELAY_S`` has passed with the finger still down and not scrolling. A
drag that starts first calls ``cancel()`` and the highlight never appears. A tap
released before the delay still flashes for ``PRESS_RELEASE_FLASH_S``.
Outside scrollable areas the press shows at once, as before.
"""

from __future__ import annotations

import time
from typing import Callable

from patch_browser.touch_ui_constants import PRESS_DELAY_S, PRESS_RELEASE_FLASH_S


class TouchPressState:
    """Which tappable control is currently held (pointer down until up)."""

    __slots__ = ("active_id", "clock", "_delayed", "_started", "_flash_id", "_flash_until")

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self.active_id: str | None = None
        self.clock = clock
        self._delayed = False
        self._started = 0.0
        self._flash_id: str | None = None
        self._flash_until = 0.0

    def clear(self) -> None:
        """The finger is up or the press is over. A pending quick-tap flash survives."""
        self.active_id = None
        self._delayed = False

    def cancel(self) -> None:
        """The press became a scroll: nothing is shown, now or after the lift."""
        self.clear()
        self._flash_id = None

    def set(self, target_id: str | None, *, delayed: bool = False) -> None:
        self.active_id = target_id
        self._delayed = bool(delayed) and target_id is not None
        self._started = self.clock()
        self._flash_id = None

    def release(self) -> None:
        """A valid tap lifted. A delayed press that never got shown flashes briefly."""
        if self.active_id is not None and self._delayed and not self._shown():
            self._flash_id = self.active_id
            self._flash_until = self.clock() + PRESS_RELEASE_FLASH_S
        self.clear()

    def _shown(self) -> bool:
        return not self._delayed or self.clock() - self._started >= PRESS_DELAY_S

    @property
    def pressed_id(self) -> str | None:
        """The id to draw as pressed right now, or None."""
        if self.active_id is not None and self._shown():
            return self.active_id
        if self._flash_id is not None:
            if self.clock() < self._flash_until:
                return self._flash_id
            self._flash_id = None
        return None

    def is_pressed(self, target_id: str) -> bool:
        return self.pressed_id == target_id

    def needs_frames(self) -> bool:
        """True while a highlight is due to appear or end: the frame loop must run active."""
        if self.active_id is not None and self._delayed and not self._shown():
            return True
        return self._flash_id is not None and self.clock() < self._flash_until
