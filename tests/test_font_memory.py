"""The memory guard's estimate and budget: calibrated against what was measured
on the device, on synthetic sf2 and sf3 fixtures."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests.fake_pygame import install_fake_pygame

install_fake_pygame()

from patch_browser import engine_slots as es  # noqa: E402
from patch_browser import font_memory as fm  # noqa: E402
from tests.test_engine_provider import ProviderCase  # noqa: E402
from tests.sf2_builder import make_sf2
from tests.sf3_builder import make_sf3

MB = fm.MB

#: Measured on the device, FluidSynth 2.4.4, 2026-12-05: RSS above an empty
#: engine after loading one font. (name, kind, file MB, loaded MB)
MEASURED = (
    ("TimGM6mb", "sf2", 6, 6),
    ("GeneralUser GS", "sf2", 31, 40),
    ("jRhodes3b", "sf2", 31, 24),
    ("FluidR3 GM", "sf2", 145, 149),
    ("Yamaha Grand v2.1", "sf2", 238, 233),
    ("Salamander C5", "sf2", 606, 613),
    ("MuseScore General", "sf3", 84, 498),
)


def sized(path: Path, megabytes: float) -> Path:
    with open(path, "r+b") as f:
        f.truncate(int(megabytes * MB))
    return path


class Fixtures(unittest.TestCase):
    def setUp(self):
        self.dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        fm._cache.clear()
        self.addCleanup(fm._cache.clear)


class Estimate(Fixtures):
    def test_an_sf2_is_its_file_size_plus_five_percent(self):
        font = sized(make_sf2(self.dir / "a.sf2", [(0, 0, "P")]), 100)
        self.assertEqual(fm.estimate_bytes(font), int(100 * MB * 1.05))

    def test_an_sf3_is_its_decoded_frames_times_two_bytes(self):
        font = make_sf3(self.dir / "a.sf3", [("vorbis", 1000), ("vorbis", 2000), ("vorbis", 4000)])
        self.assertEqual(fm.estimate_bytes(font), 7000 * 2)
        self.assertLess(font.stat().st_size, 7000 * 2 + 5000, "the file is not the decoded size")

    def test_frames_come_from_the_last_page_not_the_first(self):
        font = make_sf3(self.dir / "a.sf3", [("vorbis", 123456)])
        self.assertEqual(fm.estimate_bytes(font), 123456 * 2)

    def test_a_sample_that_is_not_compressed_counts_its_own_frames(self):
        font = make_sf3(self.dir / "a.sf3", [("vorbis", 1000), ("pcm", 500)])
        self.assertEqual(fm.estimate_bytes(font), 1500 * 2)

    def test_an_sf3_that_does_not_parse_is_six_times_its_size(self):
        for name, data in (("junk.sf3", b"not a soundfont" * 100),
                           ("empty.sf3", b""),
                           ("riff.sf3", b"RIFF\x04\x00\x00\x00sfbk")):
            font = self.dir / name
            font.write_bytes(data)
            self.assertEqual(fm.estimate_bytes(font), 6 * len(data), name)

    def test_an_sf3_whose_samples_point_past_the_file_falls_back(self):
        font = make_sf3(self.dir / "a.sf3", [("vorbis", 1000)])
        data = bytearray(font.read_bytes())
        font.write_bytes(bytes(data[:len(data) - 400]))  # cut inside the last stream
        self.assertEqual(fm.estimate_bytes(font), 6 * font.stat().st_size)

    def test_a_missing_file_has_no_estimate(self):
        self.assertIsNone(fm.estimate_bytes(self.dir / "gone.sf2"))

    def test_sf2_and_sf3_are_told_apart_by_the_suffix(self):
        sf2 = make_sf3(self.dir / "x.sf2", [("vorbis", 1000)])
        self.assertEqual(fm.estimate_bytes(sf2), int(sf2.stat().st_size * 1.05))


class Calibration(Fixtures):
    """The estimator against the device's measurements: the rule, not a fit to
    each row. An sf2 is within 10% (or 10 MB) of what it took; an sf3's fallback
    is within 5%."""

    def test_sf2_estimates_match_what_the_device_measured(self):
        for name, kind, file_mb, loaded_mb in MEASURED:
            if kind != "sf2":
                continue
            font = sized(make_sf2(self.dir / f"{name}.sf2", [(0, 0, "P")]), file_mb)
            got = fm.estimate_bytes(font) / MB
            self.assertLessEqual(abs(got - loaded_mb), max(0.10 * loaded_mb, 10), (name, got, loaded_mb))

    def test_the_sf3_fallback_matches_the_musescore_measurement(self):
        name, _kind, file_mb, loaded_mb = next(m for m in MEASURED if m[1] == "sf3")
        font = self.dir / "MuseScore.sf3"
        font.write_bytes(b"x")
        sized(font, file_mb)  # not parseable: the fallback
        got = fm.estimate_bytes(font) / MB
        self.assertLessEqual(abs(got - loaded_mb) / loaded_mb, 0.05, (name, got))

    def test_a_parsed_sf3_is_not_the_fallback(self):
        """The frames decide, whatever the file's size says."""
        font = make_sf3(self.dir / "a.sf3", [("vorbis", 50_000)])
        self.assertEqual(fm.estimate_bytes(font), 100_000)
        self.assertNotEqual(fm.estimate_bytes(font), 6 * font.stat().st_size)


class Cache(Fixtures):
    def test_a_second_ask_does_not_read_the_file(self):
        font = make_sf3(self.dir / "a.sf3", [("vorbis", 1000)])
        fm.estimate_bytes(font)
        with mock.patch("builtins.open", side_effect=AssertionError("read again")):
            self.assertEqual(fm.estimate_bytes(font), 2000)

    def test_a_changed_file_is_estimated_again(self):
        font = make_sf3(self.dir / "a.sf3", [("vorbis", 1000)])
        self.assertEqual(fm.estimate_bytes(font), 2000)
        make_sf3(font, [("vorbis", 3000)])
        self.assertEqual(fm.estimate_bytes(font), 6000)

    def test_an_sf3_that_is_asked_without_waiting_is_parsed_in_the_background(self):
        font = make_sf3(self.dir / "a.sf3", [("vorbis", 1000)])
        self.assertIsNone(fm.estimate_bytes(font, wait=False))
        for thread in __import__("threading").enumerate():
            if thread.name == "FontMemory":
                thread.join(5)
        self.assertEqual(fm.estimate_bytes(font, wait=False), 2000)

    def test_an_sf2_never_waits(self):
        font = sized(make_sf2(self.dir / "a.sf2", [(0, 0, "P")]), 10)
        self.assertEqual(fm.estimate_bytes(font, wait=False), int(10 * MB * 1.05))

    def test_nothing_in_it_forks_a_process(self):
        text = Path(fm.__file__).read_text()
        for name in ("subprocess", "os.system", "Popen", "fork"):
            self.assertNotIn(name, text)


class Meminfo(unittest.TestCase):
    TEXT = "MemTotal:        3945000 kB\nMemFree:          100000 kB\nMemAvailable:    2900000 kB\n"

    def test_mem_available_is_read_in_bytes(self):
        self.assertEqual(fm.available_bytes(self.TEXT), 2_900_000 * 1024)

    def test_a_file_is_read_too_and_a_missing_one_is_none(self):
        path = Path(tempfile.mkdtemp()) / "meminfo"
        path.write_text(self.TEXT)
        self.assertEqual(fm.available_bytes(path), 2_900_000 * 1024)
        self.assertIsNone(fm.available_bytes(path.parent / "gone"))
        path.write_text("MemTotal: 1 kB\n")
        self.assertIsNone(fm.available_bytes(path))


class Budget(unittest.TestCase):
    def test_budget_is_available_plus_what_the_engine_holds_less_the_reserve(self):
        self.assertEqual(fm.budget_bytes(2900 * MB, 300 * MB), 2800 * MB)
        self.assertEqual(fm.RESERVE_BYTES, 400 * MB)

    def test_a_font_that_fits_beside_the_other_is_fine(self):
        self.assertIsNone(fm.verdict(600 * MB, 600 * MB, 2000 * MB))

    def test_a_font_that_does_not_fit_beside_the_other_is_over_memory(self):
        self.assertEqual(fm.verdict(1500 * MB, 600 * MB, 2000 * MB), "over memory")

    def test_a_font_that_does_not_fit_alone_is_too_large(self):
        self.assertEqual(fm.verdict(2500 * MB, 0, 2000 * MB), "too large")
        self.assertEqual(fm.verdict(2500 * MB, 600 * MB, 2000 * MB), "too large")


class VerdictBoundary(unittest.TestCase):
    """A font that needs exactly the budget fits: the refusal starts one byte over,
    alone (too large) and beside the other slot's (over memory)."""

    def test_exactly_the_budget_fits_and_one_byte_more_does_not(self):
        budget = 2000 * MB
        self.assertIsNone(fm.verdict(budget, 0, budget))
        self.assertEqual(fm.verdict(budget + 1, 0, budget), fm.TOO_LARGE)
        self.assertIsNone(fm.verdict(1400 * MB, 600 * MB, budget))
        self.assertEqual(fm.verdict(1400 * MB, 600 * MB + 1, budget), fm.OVER_MEMORY)


class Guard(Fixtures):
    def guard(self, available_mb, loaded=()):
        return fm.MemoryGuard(available=lambda: available_mb * MB, loaded_fonts=lambda: loaded)

    def font(self, name, mb):
        return sized(make_sf2(self.dir / name, [(0, 0, "P")]), mb / 1.05)

    def test_the_other_slots_font_counts_against_the_budget(self):
        big, other = self.font("big.sf2", 1000), self.font("other.sf2", 700)
        guard = self.guard(2000)  # budget 1600
        self.assertEqual(guard.hold_reason(big, other), "over memory")
        self.assertIsNone(guard.hold_reason(big, None))

    def test_a_font_over_the_whole_budget_is_too_large(self):
        huge = self.font("huge.sf2", 1700)
        self.assertEqual(self.guard(2000).hold_reason(huge, None), "too large")

    def test_the_same_font_in_the_other_slot_is_loaded_once(self):
        font = self.font("a.sf2", 1000)
        self.assertIsNone(self.guard(2000).hold_reason(font, font))

    def test_what_the_engine_holds_now_is_given_back_by_a_restart(self):
        held, new = self.font("held.sf2", 900), self.font("new.sf2", 900)
        self.assertEqual(self.guard(1000).hold_reason(new, None), "too large")
        self.assertIsNone(self.guard(1000, loaded=[held]).hold_reason(new, None))

    def test_a_font_already_loaded_is_never_refused(self):
        font = self.font("a.sf2", 3000)
        self.assertIsNone(self.guard(100, loaded=[font]).hold_reason(font, None))

    def test_nothing_known_means_nothing_refused(self):
        font = self.font("a.sf2", 3000)
        guard = fm.MemoryGuard(available=lambda: None)
        self.assertIsNone(guard.hold_reason(font, None))
        self.assertIsNone(self.guard(100).hold_reason(self.dir / "gone.sf2", None))

    def test_meminfo_and_the_marker_are_read_once_per_list_not_once_per_row(self):
        reads, markers = [], []
        guard = fm.MemoryGuard(available=lambda: reads.append(1) or 2000 * MB,
                               loaded_fonts=lambda: markers.append(1) or (), clock=lambda: 5.0)
        font = self.font("a.sf2", 10)
        for _ in range(50):
            guard.hold_reason(font, None)
        self.assertEqual((len(reads), len(markers)), (1, 1))


class RowsInTheBrowser(ProviderCase):
    """Sampler rows the memory guard refuses are greyed with the reason and
    ignore taps, on either Sampler tab."""

    def setUp(self):
        super().setUp()
        sized(self.big, 1000 / 1.05)    # Big.sf2 ~1000 MB
        sized(self.other, 700 / 1.05)   # Other.sf2 ~700 MB
        fm._cache.clear()
        self.addCleanup(fm._cache.clear)

    def browser(self, available_mb, *, loaded=()):
        b = self.sampler_browser()
        for engine in ("sampler", "sampler_b"):
            b.providers[engine].memory = fm.MemoryGuard(
                available=lambda: available_mb * MB, loaded_fonts=lambda: loaded)
        return b

    def open(self, b, engine, folder):
        rect = b.engine_slot_rects[engine]
        b._handle_browser_tap((rect.x + rect.w // 2, rect.y + rect.h // 2))
        b._enter_folder(b.categories.index(folder))

    def blocked(self, b):
        return {e["patch"]["name"]: e.get("blocked") for e in b._browse_nav_entries if e["kind"] == "patch"}

    def test_b_greys_a_font_that_does_not_fit_beside_as(self):
        es.set_choice(self.other)  # A keeps Other (700 MB)
        b = self.browser(2000)     # budget 1600: Big 1000 + Other 700 does not fit
        self.open(b, "sampler_b", "Big")
        self.assertEqual(set(self.blocked(b).values()), {"over memory"})
        self.open(b, "sampler_b", "Other")
        self.assertEqual(set(self.blocked(b).values()), {None}, "A's own font adds nothing")

    def test_a_font_that_does_not_fit_even_alone_is_too_large(self):
        b = self.browser(1000)  # budget 600
        self.open(b, "sampler_b", "Big")
        self.assertEqual(set(self.blocked(b).values()), {"too large"})

    def test_a_greys_too_given_bs_font(self):
        es.set_choice(self.big, preset=es.Preset(0, 0, "Grand"), slot=es.SLOT_B)
        b = self.browser(2000)
        self.open(b, "sampler", "Other")
        self.assertEqual(set(self.blocked(b).values()), {"over memory"})

    def test_a_greyed_row_is_still_listed_and_ignores_taps(self):
        es.set_choice(self.other)
        b = self.browser(2000)
        self.open(b, "sampler_b", "Big")
        names = [e["patch"]["name"] for e in b._browse_nav_entries if e["kind"] == "patch"]
        self.assertIn("Deep Bass", names)
        with mock.patch.object(es, "restart_sampler", return_value=True) as restart:
            b._select_nav_index(self.row(b, "Deep Bass"))
        restart.assert_not_called()
        self.assertFalse(es.CHOICE_FILE_B.exists())

    def test_a_tap_on_a_row_whose_estimate_arrived_after_the_list_was_drawn_says_why(self):
        # An sf3 is "unknown" (allowed) until the background parse finishes.
        b = self.browser(2000)
        self.open(b, "sampler_b", "Big")
        self.assertEqual(set(self.blocked(b).values()), {None}, "drawn as allowed")
        b.providers["sampler_b"].row_hold = lambda patch: "over memory"
        with mock.patch.object(es, "restart_sampler", return_value=True) as restart:
            b._select_nav_index(self.row(b, "Deep Bass"))
        restart.assert_not_called()
        self.assertIn("over memory", b.toast_message)

    def test_a_tap_on_a_greyed_row_says_why_too(self):
        es.set_choice(self.other)
        b = self.browser(2000)
        self.open(b, "sampler_b", "Big")
        b._select_nav_index(self.row(b, "Deep Bass"))
        self.assertIn("over memory", b.toast_message)

    def test_the_reason_is_drawn_on_the_row(self):
        es.set_choice(self.other)
        b = self.browser(2000)
        self.open(b, "sampler_b", "Big")
        seen = []
        real = b.font_sm.render
        with mock.patch.object(b.font_sm, "render", side_effect=lambda t, *a, **k: seen.append(t) or real(t, *a, **k)):
            b._draw_browse_patches_list()
        self.assertIn("over memory", seen)

    def test_a_font_the_engine_already_holds_is_never_greyed(self):
        es.set_choice(self.other)
        b = self.browser(2000, loaded=[self.big, self.other])
        self.open(b, "sampler_b", "Big")
        self.assertEqual(set(self.blocked(b).values()), {None})

    def test_a_stopped_engine_holds_nothing_so_its_fonts_are_not_counted_twice(self):
        # MemAvailable already has the stopped engine's memory back; a stale
        # marker must not add it to the budget again, nor make a font "loaded".
        b = self.sampler_browser()
        a = b.providers["sampler"]
        with mock.patch.object(es, "marker_offsets", return_value={str(self.big): 0}):
            a.off = False
            self.assertEqual(list(a.memory._loaded_fonts()), [str(self.big)])
            a.off = True
            self.assertEqual(list(a.memory._loaded_fonts()), [])

    def test_surge_rows_are_never_greyed(self):
        b = self.browser(10)
        self.assertFalse(hasattr(b.providers["surge"], "row_hold"))


class OneFontTwoSpellings(Fixtures):
    """The library reaches fonts through linked roots, and the ready marker may
    spell a font differently from the path being judged. One file is one font
    to the guard, as it is to the engine (`engine_slots.font_key`): already
    loaded, counted once, never twice."""

    def font(self, name, mb):
        return sized(make_sf2(self.dir / name, [(0, 0, "P")]), mb / fm.SF2_FACTOR)

    def link(self, target, name):
        import os
        path = self.dir / name
        os.symlink(target, path)
        return path

    def guard(self, available_mb, loaded=()):
        return fm.MemoryGuard(available=lambda: available_mb * MB, loaded_fonts=lambda: loaded)

    def test_a_font_loaded_under_another_spelling_is_already_loaded(self):
        font = self.font("a.sf2", 3000)
        linked = self.link(font, "linked.sf2")
        self.assertIsNone(self.guard(100, loaded=[str(font)]).hold_reason(linked, None))
        self.assertIsNone(self.guard(100, loaded=[str(linked)]).hold_reason(font, None))

    def test_the_other_slot_on_a_link_to_the_same_file_is_loaded_once(self):
        font = self.font("a.sf2", 1000)
        linked = self.link(font, "linked.sf2")
        self.assertIsNone(self.guard(2000).hold_reason(font, linked))  # budget 1600

    def test_a_held_font_listed_under_two_spellings_gives_back_its_memory_once(self):
        held, new = self.font("held.sf2", 900), self.font("new.sf2", 900)
        linked = self.link(held, "linked.sf2")
        # 100 free + 900 held - 400 reserve = 600: the new font does not fit.
        self.assertEqual(self.guard(100, loaded=[held, linked]).hold_reason(new, None), fm.TOO_LARGE)

    def test_a_list_rebuild_resolves_each_spelling_once(self):
        """`font_key` is a realpath (several lstats, slower on the Pi's card):
        hold_reason runs for every patch row, so it resolves each spelling once
        per guard refresh, not twice per row."""
        font, other = self.font("a.sf2", 100), self.font("b.sf2", 100)
        now = [0.0]
        guard = fm.MemoryGuard(available=lambda: 2000 * MB, loaded_fonts=lambda: (), clock=lambda: now[0])
        with mock.patch.object(fm, "font_key", wraps=fm.font_key) as key:
            for _ in range(200):
                guard.hold_reason(font, other)
            self.assertLessEqual(key.call_count, 2)
            now[0] += fm.MEMINFO_MAX_AGE_S  # a refresh re-resolves (a link may have moved)
            guard.hold_reason(font, other)
            self.assertLessEqual(key.call_count, 4)
            self.assertGreater(key.call_count, 2)

    def test_fit_and_margin_count_one_file_once_whatever_its_spelling(self):
        font = self.font("a.sf2", 600)
        linked = self.link(font, "linked.sf2")
        self.assertEqual(fm.fit([font, linked], free=400 * MB, held=[str(linked)]), (None, None),
                         "the font plays now: nothing arrives")
        self.assertEqual(fm.margin([font, linked], free=1100 * MB),
                         1100 * MB - fm.RESERVE_BYTES - fm.estimate_bytes(font))
        self.assertEqual(fm.margin([font], free=1100 * MB, held=[font, linked]),
                         1100 * MB - fm.RESERVE_BYTES, "held once, needed once")

    def test_the_same_spelling_is_judged_as_before(self):
        font, other = self.font("a.sf2", 1000), self.font("b.sf2", 700)
        self.assertEqual(self.guard(2000).hold_reason(font, other), fm.OVER_MEMORY)
        self.assertIsNone(self.guard(100, loaded=[font]).hold_reason(font, None))
        self.assertEqual(fm.fit([font, other], free=1000 * MB, held=[font]), (fm.OVER_MEMORY, other))


class SceneFit(Fixtures):
    """A scene's fonts judged together (`fit`, `margin`), against the release 1
    table: Salamander C5 (sf2, 613 MB loaded) and MuseScore General (498 MB)."""

    def setUp(self):
        super().setUp()
        # Salamander's estimate is its measured RSS; MuseScore's is the sf3
        # fallback of its 84 MB file (6 x), within 5% of the 498 MB measured.
        self.salamander = sized(make_sf2(self.dir / "Salamander.sf2", [(0, 0, "P")]), 613 / fm.SF2_FACTOR)
        self.musescore = self.dir / "MuseScore.sf3"
        self.musescore.write_bytes(b"x")
        sized(self.musescore, 498 / fm.SF3_FALLBACK_FACTOR)
        self.pair = [self.salamander, self.musescore]
        for font in self.pair:
            fm.estimate_bytes(font)  # parsed, as opening the list warms them

    def test_the_pair_with_1_2_gb_free_and_nothing_held_is_refused_naming_salamander(self):
        reason, font = fm.fit(self.pair, free=1200 * MB, held=())
        self.assertEqual(reason, fm.OVER_MEMORY)
        self.assertEqual(font, self.salamander)

    def test_the_same_pair_with_both_held_fits(self):
        self.assertEqual(fm.fit(self.pair, free=1200 * MB, held=self.pair), (None, None))

    def test_one_font_loaded_and_the_other_not_is_still_judged(self):
        # hold_reason passes a font that is loaded without looking at the other:
        guard = fm.MemoryGuard(available=lambda: 1200 * MB, loaded_fonts=lambda: [self.salamander])
        self.assertIsNone(guard.hold_reason(self.salamander, self.musescore))
        reason, font = fm.fit(self.pair, free=600 * MB, held=[self.salamander])
        self.assertEqual(reason, fm.OVER_MEMORY)
        self.assertEqual(font, self.musescore, "the font not loaded yet is the one named")

    def test_one_font_too_large_on_its_own(self):
        self.assertEqual(fm.fit([self.salamander], free=900 * MB), (fm.TOO_LARGE, self.salamander))

    def test_a_small_arriving_font_beside_a_big_held_one_is_over_memory_not_too_large(self):
        """300 MB free, Salamander (613) stays loaded, a 50 MB font arrives: the
        budget is 300 + 613 - 400 = 513, the set needs 663. The refusal names the
        small font, and over memory: it is not too large on its own."""
        small = sized(make_sf2(self.dir / "Small.sf2", [(0, 0, "P")]), 50 / fm.SF2_FACTOR)
        fm.estimate_bytes(small)
        self.assertEqual(fm.fit([self.salamander, small], free=300 * MB, held=[self.salamander]),
                         (fm.OVER_MEMORY, small))
        # Even when the held font alone is over the budget (free under the reserve).
        self.assertEqual(fm.fit([self.salamander, small], free=100 * MB, held=[self.salamander]),
                         (fm.OVER_MEMORY, small))
        # And an arriving font that alone breaks the budget is still too large.
        self.assertEqual(fm.fit([small, self.salamander], free=300 * MB, held=[small]),
                         (fm.TOO_LARGE, self.salamander))

    def test_the_same_file_in_both_slots_counts_once(self):
        self.assertEqual(fm.fit([self.salamander, self.salamander], free=1100 * MB), (None, None))
        self.assertEqual(fm.margin([self.salamander, self.salamander], free=1100 * MB),
                         1100 * MB - fm.RESERVE_BYTES - fm.estimate_bytes(self.salamander))

    def test_a_pair_200_mb_under_the_budget_warns_and_400_mb_under_does_not(self):
        need = sum(fm.estimate_bytes(f) for f in self.pair)
        for under, warns in ((200 * MB, True), (400 * MB, False)):
            free = need + fm.RESERVE_BYTES + under
            with self.subTest(under=under // MB):
                headroom = fm.margin(self.pair, free=free)
                self.assertEqual(headroom, under)
                self.assertEqual(fm.close_to_limit(headroom), warns)
                self.assertEqual(fm.fit(self.pair, free=free), (None, None), "a warning is not a refusal")
        self.assertEqual(fm.WARN_MARGIN_BYTES, 300 * MB)

    def test_an_sf3_not_parsed_yet_is_unknown_never_refused_nor_warned(self):
        fresh = make_sf3(self.dir / "fresh.sf3", [("vorbis", 1000)])
        self.assertEqual(fm.fit([self.salamander, fresh], free=10 * MB, wait=False), (None, None))
        other = make_sf3(self.dir / "other.sf3", [("vorbis", 1000)])
        self.assertIsNone(fm.margin([self.salamander, other], free=10 * MB, wait=False))
        self.assertFalse(fm.close_to_limit(None))

    def test_unknown_free_memory_refuses_nothing(self):
        self.assertEqual(fm.fit(self.pair, free=None), (None, None))
        self.assertIsNone(fm.margin(self.pair, free=None))


if __name__ == "__main__":
    unittest.main()
