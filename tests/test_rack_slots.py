"""Which slots the Rack shows, and what its "+" does."""

from __future__ import annotations

import unittest
from pathlib import Path
from unittest import mock

from tests.fake_pygame import install_fake_pygame

install_fake_pygame()

from patch_browser import engine_slots as es  # noqa: E402
from patch_browser import midi_routing as routing  # noqa: E402
from patch_browser.engine_provider import SurgeProvider  # noqa: E402
from patch_browser.sampler_provider import SamplerBProvider, SamplerProvider  # noqa: E402


def font():
    return es.EffectiveSoundfont(Path("/x/Piano.sf2"), False)


def rack(*, provisioned=True, off=False, b_font=False, a_font=True):
    """`rack_slots` over the three real providers, set as `refresh` would set them."""
    surge = SurgeProvider(mock.Mock(), lambda patch: True)
    a = SamplerProvider(mock.Mock())
    a.off = off
    a._sf = font() if a_font else None
    b = SamplerBProvider(a)
    b._sf = font() if b_font else None
    live = routing.LiveDevices(sampler_enabled=provisioned, devices=(), sampler_provisioned=provisioned)
    with mock.patch.object(es, "effective_soundfont", return_value=None):
        return es.rack_slots([surge, a, b], live)


class RackSlotsMatrix(unittest.TestCase):
    def test_no_sampler_is_surge_alone_with_no_plus(self):
        self.assertEqual(rack(provisioned=False), es.RackSlots(("surge",), None))

    def test_no_sampler_ignores_a_stale_off_switch_and_a_b_font(self):
        self.assertEqual(rack(provisioned=False, off=True, b_font=True), es.RackSlots(("surge",), None))

    def test_sampler_off_is_surge_alone_and_plus_turns_it_on(self):
        self.assertEqual(rack(off=True), es.RackSlots(("surge",), es.ADD_SAMPLER_ON))

    def test_sampler_off_with_a_b_preset_keeps_b_out_until_a_is_back(self):
        self.assertEqual(rack(off=True, b_font=True), es.RackSlots(("surge",), es.ADD_SAMPLER_ON))

    def test_sampler_on_with_b_empty_shows_a_and_offers_b(self):
        self.assertEqual(rack(), es.RackSlots(("surge", "sampler"), es.ADD_SAMPLER_B))

    def test_sampler_on_with_b_set_shows_all_three_and_no_plus(self):
        self.assertEqual(rack(b_font=True), es.RackSlots(("surge", "sampler", "sampler_b"), None))

    def test_a_emptied_a_leaves_b_playing_and_offers_a(self):
        self.assertEqual(rack(a_font=False, b_font=True), es.RackSlots(("surge", "sampler_b"), es.ADD_SAMPLER_A))

    def test_both_empty_is_surge_alone_and_plus_adds_a_first(self):
        self.assertEqual(rack(a_font=False), es.RackSlots(("surge",), es.ADD_SAMPLER_A))

    def test_the_engines_come_in_tab_order(self):
        order = rack(b_font=True).engines
        self.assertEqual(order, tuple(sorted(order, key=("surge", "sampler", "sampler_b").index)))

    def test_a_slot_that_reads_off_or_empty_on_its_tab_is_not_in_the_rack(self):
        for kwargs in ({"off": True}, {}):
            surge = SurgeProvider(mock.Mock(), lambda patch: True)
            a = SamplerProvider(mock.Mock())
            a.off = kwargs.get("off", False)
            a._sf = font()
            b = SamplerBProvider(a)
            live = routing.LiveDevices(sampler_enabled=True, devices=(), sampler_provisioned=True)
            with mock.patch.object(es, "effective_soundfont", return_value=None):
                tabs = {s.engine: s.title for s in es.build_slots([surge, a, b], live)}
                in_rack = es.rack_slots([surge, a, b], live).engines
            for engine, title in tabs.items():
                if title in (es.OFF_TITLE, es.EMPTY_TITLE):
                    self.assertNotIn(engine, in_rack)


if __name__ == "__main__":
    unittest.main()
