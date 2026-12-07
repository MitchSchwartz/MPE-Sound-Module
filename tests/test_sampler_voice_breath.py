"""The Sampler's voice file tells the router which preset it describes and
whether that preset is a breath preset (pressure drives CC 2)."""

from __future__ import annotations

import json
import unittest

from tests.fake_pygame import install_fake_pygame

install_fake_pygame()

from patch_browser import engine_slots as es  # noqa: E402
from tests.sf2_builder import cc_source, make_sf2_with_mods, mod  # noqa: E402
from tests.test_engine_provider import ProviderCase  # noqa: E402

ATTENUATION = 48


class VoiceFilePublication(ProviderCase):
    def setUp(self):
        super().setUp()
        # An Expr. preset and its bank 0 twin, one font.
        self.font = make_sf2_with_mods(self.fonts / "Expr.sf2", [
            {"bank": 0, "program": 73, "name": "Flute", "inst_mods": []},
            {"bank": 17, "program": 73, "name": "Flute Expr.", "inst_mods": [mod(cc_source(2), ATTENUATION)]},
        ])
        self.provider = self.sampler_browser().providers["sampler"]

    def patch(self, bank, program):
        return {"name": f"{bank}:{program}", "path": str(self.font), "bank": bank, "program": program}

    def voice(self):
        return json.loads((self.root / "sampler-voice.json").read_text())

    def test_an_expr_preset_writes_breath_and_its_preset_key(self):
        self.provider.voice_changed(self.patch(17, 73))
        voice = self.voice()
        self.assertIs(voice["breath"], True)
        self.assertEqual(voice["preset"], f"{es.font_key(self.font)}@17:73")

    def test_a_normal_preset_writes_breath_false_and_its_own_key(self):
        self.provider.voice_changed(self.patch(0, 73))
        voice = self.voice()
        self.assertIs(voice["breath"], False)
        self.assertEqual(voice["preset"], f"{es.font_key(self.font)}@0:73")

    def test_the_second_selection_rewrites_the_file_though_level_and_tail_did_not_change(self):
        self.provider.voice_changed(self.patch(17, 73))
        first = self.voice()
        self.provider.voice_changed(self.patch(0, 73))
        second = self.voice()
        self.assertEqual((first["cc7"], first["tail_tc"]), (second["cc7"], second["tail_tc"]))
        self.assertIs(first["breath"], True)
        self.assertIs(second["breath"], False)
        self.assertNotEqual(first["preset"], second["preset"])

    def test_the_same_selection_twice_writes_once(self):
        self.provider.voice_changed(self.patch(17, 73))
        path = self.root / "sampler-voice.json"
        path.write_text(path.read_text() + " ")  # a marker only a rewrite removes
        self.provider.voice_changed(self.patch(17, 73))
        self.assertTrue(path.read_text().endswith(" "))

    def test_the_level_and_tail_are_still_published(self):
        self.provider.voice_changed(self.patch(0, 73))
        self.assertEqual({"cc7", "tail_tc", "preset", "breath"}, set(self.voice()))

    def test_a_font_that_cannot_be_read_is_never_breath(self):
        broken = self.fonts / "broken.sf2"
        broken.write_bytes(b"nope")
        self.provider.voice_changed({"name": "x", "path": str(broken), "bank": 17, "program": 73})
        self.assertIs(self.voice()["breath"], False)


if __name__ == "__main__":
    unittest.main()
