"""Guard: a layered Surge + Sampler A route gives Surge exactly what a Surge-only
route gives it, and every note-on gets its note-off on both legs.

Written for the 2026-12-05 "buzzing + stuck note when layering Surge and
Sampler A" report. It passes on the code as of 669fb86f: the router was not
shown to be the cause. Drop into tests/ to keep the invariant pinned."""

from __future__ import annotations

import unittest

from tests.test_midi_routing import FanOut, KEYS, KEYS_KEY, LUMI, LUMI_KEY

APC = "APC mini mk2:APC mini mk2 Notes 32:1"
APC_KEY = "APC mini mk2:APC mini mk2 Notes"


def mpe_stream():
    out = []
    for i, (ch, note) in enumerate([(1, 60), (2, 64), (3, 67)]):
        out += [[0x90 | ch, note, 100], [0xE0 | ch, 0, 64 + i], [0xD0 | ch, 50 + i * 10], [0xB0 | ch, 74, 30 + i]]
    for ch, note in [(1, 60), (2, 64), (3, 67)]:
        out += [[0xD0 | ch, 0], [0x80 | ch, note, 0]]
    return out


def classic_stream():
    return [[0x90, 60, 100], [0x90, 64, 100], [0xD0, 70], [0xE0, 0, 70], [0x80, 60, 0], [0x90, 64, 0]]


def unbalanced(sent):
    held: dict[tuple[int, int], int] = {}
    for m in sent:
        kind, key = m[0] & 0xF0, (m[0] & 0x0F, m[1] if len(m) > 1 else None)
        if kind == 0x90 and m[2] > 0:
            held[key] = held.get(key, 0) + 1
        elif kind == 0x80 or kind == 0x90:
            held[key] = held.get(key, 0) - 1
    return {k: v for k, v in held.items() if v}


class LayeredSurgeIsSurgeOnly(FanOut):
    def surge_and_sampler(self, port, key, route, stream, start="sampler_a"):
        self.ports = [LUMI, KEYS, APC]
        self.route(key, start)
        self.ready()
        self.route(key, route)  # a rebind, as from the touch menu
        self.tick()
        self.daemon._drain_queue()
        self.surge.clear()
        self.sampler_out().sent.clear()
        for raw in stream:
            self.play(port, raw)
        return list(self.surge), list(self.sampler_out().sent)

    def check(self, port, key, stream):
        solo, _ = self.surge_and_sampler(port, key, "surge", stream)
        self.daemon._close_inputs()
        layered, sampler = self.surge_and_sampler(port, key, ["surge", "sampler_a"], stream)
        self.assertEqual(layered, solo)
        self.assertEqual(unbalanced(layered), {})
        self.assertEqual(unbalanced(sampler), {})

    def test_an_mpe_controller(self):
        self.check(LUMI, LUMI_KEY, mpe_stream())

    def test_a_keyboard(self):
        self.check(KEYS, KEYS_KEY, classic_stream())

    def test_the_apc_notes_port(self):
        self.check(APC, APC_KEY, classic_stream())


if __name__ == "__main__":
    unittest.main()
