"""Each slot's Oct as a stepped fader, right after Effect on the Patch screen
and the open Rack card (`mixer_controls.OctaveControl`, `rack_octave`). The
collapsed cards keep only Level, Mod and FX.

It is a fader like the others (grab, lift rollback, double-tap to 0), whose
value is a whole number of octaves: the handle always rests on a step. Each
step is etched beside the track on both sides, as a control panel's scale
is engraved: never across the slot (Mitch, 2026-12-08). The centre (0) is a
little longer, so it reads as stepped at a glance where the other faders
are continuous. A slot with no patch shows no Oct.
"""

from __future__ import annotations

import pygame

from patch_browser.mixer import MixerChannel

#: Each etched mark starts this far from the track's side and is this long;
#: the centre's is longer.
STEP_MARK_GAP = 3
STEP_MARK_LEN = 8
STEP_MARK_LEN_CENTRE = 12
#: Soft: an etch is a groove in the panel, lit from the top left (`soft_skin`):
#: a dark line, and under it a faint light line where the groove's lower wall
#: catches the light.
#: Every step carries the full etch (Mitch, 2026-12-08: the lighter ones were
#: invisible at arm's length); the centre differs only in length.
ETCH_DARK = (0x06, 0x06, 0x07)
ETCH_LIGHT = (0x3C, 0x3D, 0x43)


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
        """An etched mark each side of the track at each step, level with where
        the handle's centre rests on it; never across the track itself."""
        track = channel.track_rect
        for value in steps:
            y = int(round(self._value_to_track_y(channel, value)))
            is_centre = value == 0
            length = STEP_MARK_LEN_CENTRE if is_centre else STEP_MARK_LEN
            left = (track.x - STEP_MARK_GAP - length, track.x - STEP_MARK_GAP - 1)
            right = (track.right + STEP_MARK_GAP, track.right + STEP_MARK_GAP + length - 1)
            for x0, x1 in (left, right):
                if self.theme.soft:
                    # A 2 px groove (rows y and y+1, centred on the step) and its lit lower edge.
                    pygame.draw.line(self.screen, ETCH_DARK, (x0, y), (x1, y), 1)
                    pygame.draw.line(self.screen, ETCH_DARK, (x0, y + 1), (x1, y + 1), 1)
                    pygame.draw.line(self.screen, ETCH_LIGHT, (x0, y + 2), (x1, y + 2), 1)
                else:
                    pygame.draw.line(self.screen, self.theme.muted, (x0, y), (x1, y), 1)
