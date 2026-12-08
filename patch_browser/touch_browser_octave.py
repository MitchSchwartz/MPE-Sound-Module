"""Each slot's Oct as a stepped fader, right after Effect on the Patch screen
and the open Rack card (`mixer_controls.OctaveControl`, `rack_octave`). The
collapsed cards keep only Level, Mod and FX.

It is a fader like the others (grab, lift rollback, double-tap to 0), whose
value is a whole number of octaves: the handle always rests on a step. Each
step is drawn on the slider itself as a notch across the track, the centre
(0) a little longer, so it reads as stepped at a glance where the other
faders are continuous. A slot with no patch shows no Oct.
"""

from __future__ import annotations

import pygame

from patch_browser.mixer import MixerChannel
from patch_browser.ui_theme import INSTRUMENT

#: A notch reaches this far past each side of the track; the centre's further.
STEP_NOTCH_OVERHANG = 5
STEP_NOTCH_OVERHANG_CENTRE = 9


class TouchBrowserOctaveMixin:
    """Mixin — expects TouchPatchBrowser host attributes."""

    def _slot_octave(self, engine: str | None) -> int | None:
        """The slot's Oct, or None when it shows no Oct (no patch in it)."""
        provider = self.providers.get(engine) if engine is not None else None
        patch_id = getattr(provider, "level_patch_id", None)
        if provider is None or patch_id is None or patch_id() is None:
            return None
        octaves = getattr(self, "slot_octaves", None)
        return 0 if octaves is None else octaves.get(engine)

    def _pane_octave_sig(self) -> tuple:
        """What decides whether the Patch screen pane shows Oct: a patch coming
        into (or leaving) the slot lays the pane out again."""
        engine = getattr(self.provider, "engine", None)
        return (engine, self._slot_octave(engine) is not None)

    def _fader_steps(self, channel: MixerChannel):
        """The values a stepped fader rests on, or None for a continuous one."""
        control = self._channel_control(channel)
        steps = getattr(control, "steps", None)
        return None if steps is None else steps(self._channel_target(channel))

    def _draw_fader_steps(self, channel: MixerChannel, steps, *, enabled: bool) -> None:
        """A notch across the track at each step, where the handle's centre
        rests on it. Quiet ink; the centre (0) longer and a shade brighter."""
        track = channel.track_rect
        if self.theme.soft:
            minor, centre = INSTRUMENT.font_line, INSTRUMENT.label
        else:
            minor = centre = self.theme.muted
        if not enabled:
            centre = minor
        for value in steps:
            y = int(round(self._value_to_track_y(channel, value)))
            is_centre = value == 0
            reach = STEP_NOTCH_OVERHANG_CENTRE if is_centre else STEP_NOTCH_OVERHANG
            pygame.draw.line(self.screen, centre if is_centre else minor,
                             (track.x - reach, y), (track.right - 1 + reach, y), 1)
