"""The Tail baseline is the patch as it is on disk, never Surge's live envelope.

Regression, 2026-12-05: "the Bass Ocarina just has a very long tail that it
never had before". The hold file's baseline for the patch had grown by exactly
the stored Tail multiplier to the fifth power (1.1185^5 = 1.7509 on decay and
both releases): five reloads of the patch Surge already held, each re-reading
the envelope the previous Tail apply had stretched.

Why a reload reads the stretched envelope: `/patch/load` only queues the load
for Surge's audio thread, while `/q/param` is answered at once from the live
values. Loading the patch Surge already holds (the browser's boot restore after
a deploy restarts it while Surge keeps running) is confirmed at once, because
`/q/patch` already names that path, so the capture races the load and loses.

The fake Surge here models exactly that: a load is applied lazily, on the
first `/q/patch` that asks for a *different* path than the one Surge holds, and
parameter queries answer whatever is live.
"""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from patch_browser.patch_hold import PatchHoldStore
from patch_browser.patch_loader import PatchLoader

AUTHORED = {
    "a": {"sustain": 1.0, "decay": 0.4615, "release": 0.5627},
    "b": {"sustain": 1.0, "decay": 0.4615, "release": 0.2308},
}
TAIL = 1.1185394667552804


def fxp_bytes(env: dict) -> bytes:
    """A Surge .fxp as far as the Tail reads it: a binary header, then the patch
    XML holding each amp-EG stage's plain value (decay and release in log2
    seconds, -8..5; sustain 0..1), from the normalized values `env` gives."""
    params = []
    for scene, stages in env.items():
        for stage, norm in stages.items():
            plain = norm if stage == "sustain" else norm * 13.0 - 8.0
            params.append(f'<{scene}_env1_{stage} type="2" value="{plain:.14f}" />')
            params.append(f'<{scene}_env2_{stage} type="2" value="0.5" />')  # the filter EG: not the Tail's
    return b"CcnK\x00\x00sub3<patch revision=\"16\"><parameters>" + "".join(params).encode() + b"</parameters></patch>\x00wt"


class _Osc:
    def __init__(self, surge: "_FakeSurge") -> None:
        self.surge = surge

    def send_message(self, address: str, value) -> None:
        self.surge.receive(address, value)


class _FakeSurge:
    """Holds one patch and its live AEG values; a load lands only once Surge
    reports a different path than before (a same-path reload never does in
    time, which is the race)."""

    def __init__(self, files: dict[str, dict]) -> None:
        self.files = files
        self.path: str | None = None
        self.live: dict[str, float] = {}
        self._queued: str | None = None

    def boot_with(self, path_no_ext: str, *, stretch: float = 1.0) -> None:
        self.path = path_no_ext
        self.live = self._authored(path_no_ext, stretch)

    def _authored(self, path_no_ext: str, stretch: float = 1.0) -> dict[str, float]:
        env = self.files[path_no_ext]
        out = {}
        for scene, stages in env.items():
            for stage, val in stages.items():
                out[f"/param/{scene}/aeg/{stage}"] = min(1.0, val * stretch)
        return out

    def receive(self, address: str, value) -> None:
        if address == "/patch/load":
            self._queued = value[0] if isinstance(value, list) else value
        elif address.startswith("/param/"):
            self.live[address] = float(value)

    def query_patch(self) -> str | None:
        if self._queued is not None and self._queued != self.path:
            self.path = self._queued
            self.live = self._authored(self.path)
            self._queued = None
        return self.path

    def query_param(self, osc_path: str) -> float | None:
        return self.live.get(osc_path)


class _Rig:
    def __init__(self, tmp: Path) -> None:
        self.dir = tmp
        self.patch = tmp / "Tuned Patches" / "Bass Ocarina.fxp"
        self.patch.parent.mkdir(parents=True)
        self.patch.write_bytes(fxp_bytes(AUTHORED))
        self.other = tmp / "Tuned Patches" / "Other.fxp"
        self.other.write_bytes(fxp_bytes(AUTHORED))
        self.key = "user:Tuned Patches/Bass Ocarina"
        self.no_ext = str(self.patch)[:-4]
        self.surge = _FakeSurge({self.no_ext: AUTHORED, str(self.other)[:-4]: AUTHORED})
        self.hold_path = tmp / "hold.json"

    def loader(self) -> PatchLoader:
        """A fresh browser process (a deploy restarts the browser, not Surge)."""
        hold = PatchHoldStore(self.hold_path)
        loader = PatchLoader(hold_store=hold)
        loader.osc_client = _Osc(self.surge)
        loader.osc_enabled = True
        return loader

    def load(self, loader: PatchLoader, path: Path | None = None, *, stable_key: str | None = "") -> bool:
        path = path or self.patch
        key = self.key if stable_key == "" else stable_key
        with mock.patch.object(loader, "query_loaded_patch_path", side_effect=self.surge.query_patch), \
                mock.patch.object(loader, "_query_osc_float", side_effect=self.surge.query_param), \
                mock.patch.object(loader, "_apply_playback_policy"), \
                mock.patch("patch_browser.patch_loader.ensure_reuse_single_patch", side_effect=Path), \
                mock.patch("patch_browser.patch_identity.is_surge_patch", return_value=True), \
                mock.patch("patch_browser.patch_loader.time.sleep"):
            return loader.load_patch(str(path), stable_key=key)

    def baseline(self, key: str | None = None) -> dict:
        store = PatchHoldStore(self.hold_path)
        return store.get_baseline("Bass Ocarina", stable_key=key or self.key)


class BaselineRatchetTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.rig = _Rig(Path(self._tmp.name))

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_restarts_with_surge_warm_never_grow_the_baseline(self) -> None:
        """The device's sequence: first load captures the patch as authored; the
        player sets Tail; then the browser restarts five times while Surge keeps
        the patch (and the stretched envelope), each boot restore reloading it."""
        rig = self.rig
        rig.surge.boot_with(str(rig.other)[:-4])  # Surge on another patch
        first = rig.loader()
        self.assertTrue(rig.load(first))
        first.hold.set_user_hold_mult("Bass Ocarina", TAIL, stable_key=rig.key)
        first.refresh_hold("Bass Ocarina")
        self.assertAlmostEqual(rig.surge.live["/param/a/aeg/release"], 0.5627 * TAIL, places=4)

        for _restart in range(5):
            self.assertTrue(rig.load(rig.loader()))

        base = rig.baseline()
        self.assertAlmostEqual(base["a"]["release"], 0.5627, places=4)
        self.assertAlmostEqual(base["b"]["release"], 0.2308, places=4)
        self.assertAlmostEqual(base["a"]["decay"], 0.4615, places=4)
        # And what Surge plays is the authored envelope times the Tail, once.
        self.assertAlmostEqual(rig.surge.live["/param/a/aeg/release"], 0.5627 * TAIL, places=4)

    def test_tail_reset_after_restarts_gives_back_the_patch_as_authored(self) -> None:
        """The symptom: with the Tail back at 0 the release must be the patch's."""
        rig = self.rig
        rig.surge.boot_with(str(rig.other)[:-4])
        first = rig.loader()
        rig.load(first)
        first.hold.set_user_hold_mult("Bass Ocarina", TAIL, stable_key=rig.key)
        first.refresh_hold("Bass Ocarina")
        for _restart in range(5):
            rig.load(rig.loader())
        last = rig.loader()
        last.hold.clear_user_hold_mult("Bass Ocarina", stable_key=rig.key)
        last._loaded_stable_key = rig.key
        last._loaded_patch_path = str(rig.patch)
        last.refresh_hold("Bass Ocarina")
        self.assertAlmostEqual(rig.surge.live["/param/a/aeg/release"], 0.5627, places=4)

    def test_a_changed_patch_file_is_captured_again(self) -> None:
        """Keeping the first capture forever would play an edited patch with its
        old envelope: a file that changed on disk is read again (on a load that
        really changes Surge's patch)."""
        rig = self.rig
        rig.surge.boot_with(str(rig.other)[:-4])
        rig.load(rig.loader())
        edited = {
            "a": {"sustain": 0.9, "decay": 0.3, "release": 0.4},
            "b": {"sustain": 0.9, "decay": 0.3, "release": 0.2},
        }
        rig.surge.files[rig.no_ext] = edited
        rig.patch.write_bytes(fxp_bytes(edited))
        st = os.stat(rig.patch)
        os.utime(rig.patch, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))
        loader = rig.loader()
        rig.load(loader, rig.other, stable_key="user:Tuned Patches/Other")
        rig.load(loader)
        self.assertAlmostEqual(rig.baseline()["a"]["release"], 0.4, places=4)

    def test_a_changed_file_reloaded_in_place_is_not_read_from_the_live_envelope(self) -> None:
        """The edited file reloaded while Surge still holds the (stretched) old
        one: the live values are not the file's, so the old baseline stays
        until a load that really changes Surge's patch."""
        rig = self.rig
        rig.surge.boot_with(str(rig.other)[:-4])
        first = rig.loader()
        rig.load(first)
        first.hold.set_user_hold_mult("Bass Ocarina", TAIL, stable_key=rig.key)
        first.refresh_hold("Bass Ocarina")
        st = os.stat(rig.patch)
        os.utime(rig.patch, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))
        rig.load(rig.loader())
        self.assertAlmostEqual(rig.baseline()["a"]["release"], 0.5627, places=4)

    def test_a_loader_never_bound_to_the_scanner_keys_the_patch_as_the_browser_does(self) -> None:
        """One patch, one key: a loader in another process (a load script, a
        measurement harness) that no scanner bound to the patch roots must not
        write the patch under its bare stem beside the browser's stable key."""
        rig = self.rig
        rig.surge.boot_with(str(rig.other)[:-4])
        loader = rig.loader()
        with mock.patch("patch_browser.patch_scanner.SURGE_PATCH_DIRS", [rig.dir]):
            rig.load(loader, stable_key=None)
        import json
        keys = set(json.loads(rig.hold_path.read_text()))
        self.assertEqual(keys, {rig.key})


class _SlowSurgeRig(_Rig):
    """Surge has not landed the queued load within the browse's confirm
    window: `/q/patch` still names the outgoing patch."""

    def __init__(self, tmp: Path) -> None:
        super().__init__(tmp)
        self.slow = True
        real = self.surge.query_patch
        self.surge.query_patch = lambda: self.surge.path if self.slow else real()


class BaselineIsTheFileTests(unittest.TestCase):
    """The baseline is read from the patch file, so neither an unconfirmed
    load nor a baseline that compounded before signatures can lock a tail
    the patch never had."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)

    def assert_authored(self, got: dict) -> None:
        for scene, stages in AUTHORED.items():
            for stage, value in stages.items():
                self.assertAlmostEqual(got[scene][stage], value, places=4, msg=f"{scene}/{stage}: {got}")

    def test_an_unconfirmed_first_load_does_not_store_the_outgoing_patchs_envelope(self) -> None:
        rig = _SlowSurgeRig(Path(self._tmp.name))
        rig.surge.boot_with(str(rig.other)[:-4], stretch=1.7)  # Other plays with a long Tail
        rig.load(rig.loader())  # first ever load of Bass Ocarina; Surge slow
        rig.slow = False
        rig.load(rig.loader())  # next boot: the file is unchanged
        self.assert_authored(rig.baseline())

    def test_a_legacy_compounded_baseline_is_repaired_from_the_file(self) -> None:
        """A baseline from before signatures may be a live capture that
        ratcheted (Bass Ocarina, 1.1185^5): it is read again from the file,
        on a cold load and on a reload of the patch Surge holds alike."""
        ratcheted = {sc: {k: min(1.0, v * TAIL**5) for k, v in st.items()} for sc, st in AUTHORED.items()}
        for warm in (False, True):
            with self.subTest(warm=warm):
                rig = _Rig(Path(self._tmp.name) / str(warm))
                PatchHoldStore(rig.hold_path).set_baseline("Bass Ocarina", ratcheted, stable_key=rig.key)
                if warm:
                    rig.surge.boot_with(rig.no_ext, stretch=TAIL**5)  # Surge holds it, stretched
                else:
                    rig.surge.boot_with(str(rig.other)[:-4])
                rig.load(rig.loader())
                self.assert_authored(rig.baseline())
                self.assertIsNotNone(PatchHoldStore(rig.hold_path).get_baseline_source("Bass Ocarina", stable_key=rig.key))

    def test_surges_live_envelope_is_never_read(self) -> None:
        rig = _Rig(Path(self._tmp.name))
        rig.surge.boot_with(str(rig.other)[:-4])
        asked = []
        real = rig.surge.query_param
        rig.surge.query_param = lambda path: asked.append(path) or real(path)  # `_Rig.load` routes queries here
        rig.load(rig.loader())
        self.assertEqual([p for p in asked if "/aeg/" in p], [])
        self.assert_authored(rig.baseline())

    def test_a_file_without_an_amp_envelope_keeps_the_stored_baseline(self) -> None:
        rig = _Rig(Path(self._tmp.name))
        stored = {sc: {k: 0.3 for k in st} for sc, st in AUTHORED.items()}
        PatchHoldStore(rig.hold_path).set_baseline("Bass Ocarina", stored, stable_key=rig.key)
        rig.patch.write_bytes(b"not a patch")
        rig.surge.boot_with(str(rig.other)[:-4], stretch=1.7)
        rig.load(rig.loader())
        self.assertEqual(rig.baseline(), stored)


class ReadPatchAegTests(unittest.TestCase):
    def test_the_plain_values_become_surges_normalized_ones(self) -> None:
        """Bass Ocarina's file: decay -2, release -0.68457 (a) and -5 (b), sustain 1;
        Surge's OSC answered 0.4615, 0.5627 and 0.2308 for them on the device."""
        from patch_browser.patch_hold import read_patch_aeg_baseline

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "p.fxp"
            path.write_bytes(
                b"hdr<patch><parameters>"
                b'<a_env1_attack type="2" value="-8.0" /><a_env1_decay type="2" value="-2.00000000000000" />'
                b'<a_env1_sustain type="2" value="1.0" /><a_env1_release type="2" value="-0.68457031250000" />'
                b'<a_env2_decay type="2" value="5.0" />'
                b'<b_env1_decay type="2" value="-2.0" /><b_env1_sustain type="2" value="1.0" />'
                b'<b_env1_release type="2" value="-5.0" /></parameters></patch>\x00'
            )
            got = read_patch_aeg_baseline(path)
            self.assertAlmostEqual(got["a"]["decay"], 0.4615, places=4)
            self.assertAlmostEqual(got["a"]["release"], 0.5627, places=4)
            self.assertAlmostEqual(got["b"]["release"], 0.2308, places=4)
            self.assertEqual(got["a"]["sustain"], 1.0)
            path.write_bytes(b'hdr<patch><a_env1_decay type="2" value="0" /></patch>')
            self.assertIsNone(read_patch_aeg_baseline(path), "a stage missing")
            path.write_bytes(b"fxp")
            self.assertIsNone(read_patch_aeg_baseline(path))
            self.assertIsNone(read_patch_aeg_baseline(Path(tmp) / "missing.fxp"))

if __name__ == "__main__":
    unittest.main()
