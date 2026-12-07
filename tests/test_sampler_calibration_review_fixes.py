"""PR #216 review fixes: the level is republished when its inputs move (F1),
a missing gain file is the engine's own gain (F2), a trim keeps its mark (F3),
device headroom from the first publish (F6), the migration report persists (F8)."""

from __future__ import annotations

import json
import os
import re
import threading
import unittest
from pathlib import Path
from unittest import mock

from tests.test_sampler_calibration_ui import (  # noqa: E402
    DEEP_BASS, GAIN_AT_1, CalibratedCase, cc7_of,
)
from patch_browser import sampler_calibration as sc  # noqa: E402
from patch_browser import sampler_stores  # noqa: E402

REPO = Path(__file__).resolve().parent.parent


class F1RepublishWithoutForce(CalibratedCase):
    def frame(self, b):
        self.now += 2
        b._engine_slot_checked_at = -1e9
        b._refresh_engine_slots()  # the per-frame path: no force

    def test_a_hash_landing_republishes_the_calibrated_level(self):
        with sc._lock:
            sc._cache.clear()
        release = threading.Event()
        real = sc._hash_file
        with mock.patch.object(sc, "_hash_file", lambda p: (release.wait(5), real(p))[1]):
            b = self.on_sampler()
            self.device(b)
            b._apply_volume(0.2, persist=False)
            self.assertEqual(self.cc7(), 60)
            self.frame(b)
            release.set()
            self.assertTrue(sc.wait_for_fingerprints(5.0))
        for _ in range(3):
            self.frame(b)
        self.assertEqual(self.cc7(), 69)

    def test_a_calibration_file_pull_republishes(self):
        b = self.on_sampler()
        self.device(b)
        b._apply_volume(0.2, persist=False)
        self.assertEqual(self.cc7(), 69)
        digest = json.loads(self.cal_file.read_text())["_fonts"]["system/Big.sf2"]["fingerprint"]
        self.write_cal(digest, gain=10.0)
        for _ in range(3):
            self.frame(b)
        self.assertEqual(self.cc7(), cc7_of(10.0 - 20 * __import__("math").log10(5) - 9))

    def test_a_gain_file_change_republishes(self):
        b = self.on_sampler()
        self.device(b)
        b._apply_volume(0.2, persist=False)
        self.assertEqual(self.cc7(), 69)
        self.gain_file.write_text("0.2\n")
        os.utime(self.gain_file, (1, 1))
        for _ in range(3):
            self.frame(b)
        self.assertEqual(self.cc7(), cc7_of(16.64 - 9))

    def test_the_normalization_switch_republishes(self):
        b = self.on_sampler()
        self.device(b)
        b._apply_volume(0.2, persist=False)
        provider = b.providers["sampler"]
        provider.normalization_enabled = lambda: False
        for _ in range(3):
            self.frame(b)
        self.assertEqual(self.cc7(), 60)


class F2GainFileAbsent(CalibratedCase):
    def level(self, b):
        self.device(b)
        b._apply_volume(0.2, persist=False)
        return self.cc7()

    def test_no_file_reads_the_gain_the_engine_is_started_with(self):
        with mock.patch.dict(os.environ, {"MPE_SAMPLER_GAIN": "1.0"}):
            with_file = self.level(self.on_sampler())
            self.gain_file.unlink()
            sc._gain_cache.clear()
            without = self.level(self.on_sampler())
        self.assertEqual(with_file, 69)
        self.assertEqual(without, with_file)

    def test_no_file_reads_the_appliance_env_file(self):
        env = self.root / "mpe.env"
        env.write_text("MPE_SAMPLER_GAIN=1.0\n")
        self.gain_file.unlink()
        clean = {k: v for k, v in os.environ.items() if k != "MPE_SAMPLER_GAIN"}
        with mock.patch.dict(os.environ, {**clean, "MPE_APPLIANCE_ENV_FILE": str(env)}, clear=True):
            self.assertEqual(sc.engine_gain(self.root), 1.0)

    def test_no_file_and_no_env_is_the_scripts_own_default(self):
        self.gain_file.unlink()
        clean = {k: v for k, v in os.environ.items() if k != "MPE_SAMPLER_GAIN"}
        with mock.patch.dict(os.environ, {**clean, "MPE_APPLIANCE_ENV_FILE": str(self.root / "none")}, clear=True):
            self.assertEqual(sc.engine_gain(self.root), sc.DEFAULT_ENGINE_GAIN)

    def test_the_default_is_the_start_scripts_default(self):
        text = (REPO / "scripts" / "start-sampler.sh").read_text()
        m = re.search(r'GAIN="\$\{MPE_SAMPLER_GAIN:-([0-9.]+)\}"', text)
        self.assertIsNotNone(m)
        self.assertEqual(float(m.group(1)), sc.DEFAULT_ENGINE_GAIN)


class F3TrimMark(CalibratedCase):
    def test_a_trim_set_mid_hash_survives_the_hash_finishing(self):
        b = self.on_sampler()
        self.device(b)
        b._apply_volume(0.2, persist=False)
        store = b.providers["sampler"].stores.norm
        store.set_trim_db("Deep Bass", -8.0, stable_key=DEEP_BASS)
        with sc._lock:
            sc._cache.clear()
        release = threading.Event()
        real = sc._hash_file
        with mock.patch.object(sc, "_hash_file", lambda p: (release.wait(5), real(p))[1]):
            store.set_trim_db("Deep Bass", -8.5, stable_key=DEEP_BASS)
            release.set()
            self.assertTrue(sc.wait_for_fingerprints(5.0))
        self.assertEqual(store.get_trim_db("Deep Bass", stable_key=DEEP_BASS), -8.5)

    def test_a_first_trim_while_the_hash_is_pending_is_marked_when_a_row_exists(self):
        b = self.on_sampler()
        store = b.providers["sampler"].stores.norm
        store.clear_trim_db("Deep Bass", stable_key=DEEP_BASS)
        with sc._lock:
            sc._cache.clear()
        release = threading.Event()
        real = sc._hash_file
        with mock.patch.object(sc, "_hash_file", lambda p: (release.wait(5), real(p))[1]):
            store.set_trim_db("Deep Bass", -5.0, stable_key=DEEP_BASS)
            release.set()
            self.assertTrue(sc.wait_for_fingerprints(5.0))
        self.assertEqual(store.get_trim_db("Deep Bass", stable_key=DEEP_BASS), -5.0)

    def test_a_preset_with_no_row_still_migrates_later(self):
        b = self.on_sampler()
        store = b.providers["sampler"].stores.norm
        key = "sf:system/Big.sf2@0:2"
        store.set_trim_db("Prog 2", -4.0, stable_key=key)
        self.assertNotIn("trim_law", store._data[key])


class F6HeadroomFromTheFirstPublish(CalibratedCase):
    def test_device_mode_is_bound_before_the_boot_splash_draws(self):
        """The splash's frames draw (and so publish the Sampler's level) before
        the loop's first `_poll_device_volume`: the bind must come first."""
        b = self.sampler_browser()
        order = []
        b._boot_splash_done = False
        b._poll_device_volume = lambda: order.append("bind")

        def splash():
            order.append("splash")
            b._running = False
            return False

        b._tick_boot_splash_until_ready = splash
        import patch_browser.touch_browser_app as app

        with mock.patch("signal.signal"), mock.patch.object(app.pygame.event, "get", create=True,
                                                            return_value=[]):
            b.run()
        self.assertEqual(order[:2], ["bind", "splash"])


class F8Report(CalibratedCase):
    def test_the_report_is_beside_the_norm_store_and_lists_the_old_trim(self):
        b = self.on_sampler()
        store = b.providers["sampler"].stores.norm
        store.path = self.root / "state" / "norm.json"
        store.path.parent.mkdir()
        store._data[DEEP_BASS] = {"trim_db": -10.0}
        store.get_trim_db("Deep Bass", stable_key=DEEP_BASS)
        reports = list(store.path.parent.glob("sampler-trim-migration-*.json"))
        self.assertEqual(len(reports), 1)
        rows = json.loads(reports[0].read_text())
        self.assertEqual([(r["key"], r["old"], r["old_trim_db"]) for r in rows],
                         [(DEEP_BASS, -10.0, -10.0)])
        self.assertEqual(list(Path(self.root).glob("sampler-trim-migration-*")), [])


if __name__ == "__main__":
    unittest.main()
