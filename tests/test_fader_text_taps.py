"""A fader takes a press on its track only. The value and name lines drawn under
the track are text: one tap on them set the level from below the track (its
minimum) and saved it, on the Rack cards, the strips, the open card, the Patch
screen and the Vol popover alike, because the press was tested against the
whole column."""

from __future__ import annotations

import unittest

from tests.fake_pygame import install_fake_pygame

install_fake_pygame()

from tests.test_rack_faders import ENGINES, _FadersCase, center  # noqa: E402
from tests.test_vol_chip import _ChipCase  # noqa: E402

PATHS = ("pygame", "evdev")
#: Text under a fader's track: the value line, and the name line at the column's foot.
TEXT_SPOTS = (
    ("value", lambda c: (c.column_rect.centerx, c.track_rect.bottom + 12)),
    ("label", lambda c: (c.column_rect.centerx, c.column_rect.bottom - 8)),
)


def values(b, channels):
    return {c.key: round(b._mixer_value(c), 4) for c in channels}


class _TextTaps(_FadersCase):
    def assert_text_taps_inert(self, make, channels_of, skip=("effect",)):
        """Tap each text spot of each fader `channels_of(b)` lists on a fresh
        browser `make()`, on both paths; nothing may move."""
        failures = []
        for path in PATHS:
            probe = make()
            for channel in channels_of(probe):
                if channel.channel_id in skip:
                    continue  # the FX name opens the effect picker (its own tests)
                for where, spot in TEXT_SPOTS:
                    b = make()
                    live = channels_of(b)
                    target = next(c for c in live if c.key == channel.key)
                    before = values(b, live)
                    self.touch(path, b, spot(target))
                    after = values(b, live)
                    if before != after or b._dragging_mixer_id is not None:
                        failures.append((path, channel.key, where, before, after))
        self.assertEqual(failures, [], "a tap on a fader's text moved a value")


class RackCards(_TextTaps):
    def rack_surge_active(self):
        b = self.rack()
        b.active_engine = "surge"
        b._layout()
        return b

    def test_a_tap_on_a_cards_fader_text_moves_nothing(self):
        self.assert_text_taps_inert(self.rack_surge_active, lambda b: b.rack_channels)

    def test_a_drag_on_the_track_still_sets_the_level(self):
        # (A bare press only grabs; the value follows the finger's move.)
        for path in PATHS:
            b = self.rack_surge_active()
            for engine in ENGINES:
                c = next(c for c in b.rack_channels if c.engine == engine and c.channel_id == "patch_mod")
                before = b._mixer_value(c)
                x = c.column_rect.centerx
                held = round(b._value_to_track_y(c, before))
                self.touch(path, b, (x, held), end=(x, c.track_rect.y + 2))
                with self.subTest(path=path, engine=engine):
                    self.assertNotEqual(b._mixer_value(c), before)


class OpenCard(_TextTaps):
    def open(self):
        b = self.rack()
        b._handle_browser_tap(center(b.rack_cards["sampler_b"].expand_rect))
        self.assertEqual(b.rack_expanded, "sampler_b")
        return b

    def test_a_tap_on_the_open_cards_fader_text_moves_nothing(self):
        self.assert_text_taps_inert(self.open, lambda b: b.mixer_channels)

    def test_a_tap_on_a_strips_norm_text_moves_nothing(self):
        self.assert_text_taps_inert(self.open, lambda b: b.rack_channels)


class PatchScreen(_TextTaps):
    def patch_screen(self):
        b = self.rack()
        b._open_patch_screen("sampler")
        return b

    def test_a_tap_on_the_patch_screens_fader_text_moves_nothing(self):
        self.assert_text_taps_inert(self.patch_screen, lambda b: b.mixer_channels)


class VolPopover(_ChipCase):
    def test_one_tap_on_the_vol_value_or_name_text_keeps_the_master_volume(self):
        for path in self.PATHS:
            for where, spot in TEXT_SPOTS:
                b = self.make()
                self.tap(path, b, center(b.vol_chip_rect))  # open it, as the player does
                self.assertTrue(b._vol_popover_up())
                before = b.volume_level
                pos = spot(b.vol_channel)
                self.assertTrue(b.vol_popover_rect.contains(*pos))
                self.tap(path, b, pos)
                with self.subTest(path=path, where=where):
                    self.assertEqual(b.volume_level, before)
                    self.assertTrue(b._vol_popover_up(), "a tap inside the popover keeps it open")


if __name__ == "__main__":
    unittest.main()
