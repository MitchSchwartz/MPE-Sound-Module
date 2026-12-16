"""The background update check: scripts/update/mpe_check.py.

A local http.server stands in for the release host (releases list, ETag, assets),
a throwaway gpg key made here signs the manifests, and plain files stand in for
the tracker, meter, looper HUD, /proc and the update directory. Clocks are
injected. Rootless. Skips with a reason when gpg is missing (CI installs it).
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import image_release_fixture as fx  # noqa: E402

sys.path.insert(0, str(fx.REPO / "scripts" / "image"))
sys.path.insert(0, str(fx.REPO / "scripts" / "update"))
import mpe_check  # noqa: E402

CHECK = fx.REPO / "scripts" / "update" / "mpe_check.py"
MISSING = fx.missing_tools("gpg", "gpgv")
SKIP_WHY = f"update check tests need {', '.join(MISSING)} (CI installs them)"
REPO_NAME = "owner/repo"
NOW = 1_800_000_000.0          # wall clock of the test run
MONO = 50_000.0                # CLOCK_MONOTONIC of the test run
BOOT = NOW - 3600              # the unit booted an hour ago
INSTALLED = 20261215185930
NEWER = 20261220120000


def iso(epoch: float) -> str:
    return mpe_check.iso_utc(epoch)


class Host:
    """The release host: GET /repos/<repo>/releases and /assets/<name>."""

    def __init__(self) -> None:
        self.releases: list[dict] = []
        self.assets: dict[str, bytes] = {}
        self.etag = 'W/"one"'
        self.requests: list[tuple[str, dict]] = []
        self.status_override: int | None = None
        self.fail_paths: set[str] = set()
        host = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):  # noqa: D102
                pass

            def do_GET(self):  # noqa: N802
                host.requests.append((self.path, dict(self.headers)))
                if self.path in host.fail_paths:
                    self.send_response(503)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                if host.status_override:
                    self.send_response(host.status_override)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                if self.path.startswith(f"/repos/{REPO_NAME}/releases"):
                    if self.headers.get("If-None-Match") == host.etag:
                        self.send_response(304)
                        self.send_header("ETag", host.etag)
                        self.send_header("Content-Length", "0")
                        self.end_headers()
                        return
                    body = json.dumps(host.releases).encode()
                    self.send_response(200)
                    self.send_header("ETag", host.etag)
                elif self.path.startswith("/assets/") and self.path[8:] in host.assets:
                    body = host.assets[self.path[8:]]
                    self.send_response(200)
                else:
                    body = b"{}"
                    self.send_response(404)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        self.api = f"http://127.0.0.1:{self.port}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def stop(self) -> None:
        self.server.shutdown()
        self.server.server_close()

    def api_requests(self) -> list[str]:
        return [p for p, _ in self.requests]

    def add_release(self, version: str, gnupg: Path, key: str, *, build: int,
                    published: str, prerelease: bool = False, summary: str = "Fixes.",
                    sign_with: tuple[Path, str] | None = None, tamper: bool = False,
                    omit: tuple[str, ...] = (), tag: str | None = None) -> bytes:
        manifest = {"format": "mpeu-1", "version": version, "build": build,
                    "summary": summary,
                    "members": [{"name": "system.squashfs", "size": 1000},
                                {"name": "boot.tar", "size": 24}]}
        raw = (json.dumps(manifest, sort_keys=True) + "\n").encode()
        with tempfile.TemporaryDirectory() as d:
            p = Path(d, "m.json")
            p.write_bytes(raw)
            home, k = sign_with or (gnupg, key)
            fx.run(["gpg", "--homedir", str(home), "--batch", "--yes", "--local-user", k,
                    "--detach-sign", "--output", str(Path(d, "m.sig")), str(p)])
            sig = Path(d, "m.sig").read_bytes()
        served = raw.replace(b"Fixes.", b"EVIL.") if tamper else raw
        names = {f"mpe-{version}.mpeu": b"x" * 10,
                 f"mpe-{version}.manifest.json": served,
                 f"mpe-{version}.manifest.json.sig": sig}
        assets = []
        for name, data in names.items():
            if name in omit:
                continue
            self.assets[name] = data
            assets.append({"name": name, "size": len(data),
                           "browser_download_url": f"{self.api}/assets/{name}"})
        self.releases.append({"tag_name": tag or f"v{version}", "draft": False,
                              "prerelease": prerelease, "published_at": published,
                              "assets": assets})
        return raw


@unittest.skipIf(MISSING, SKIP_WHY)
class CheckerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.base = Path(tempfile.mkdtemp(prefix="mpe-check-"))
        cls.gnupg = cls.base / "gnupg"
        cls.key = fx.make_gpg_home(cls.gnupg)
        cls.keyring = fx.export_keyring(cls.gnupg, cls.base / "release.gpg")
        cls.other = cls.base / "other"
        cls.other_key = fx.make_gpg_home(cls.other, "Someone Else")

    @classmethod
    def tearDownClass(cls) -> None:
        fx.kill_gpg_agent(cls.gnupg)
        fx.kill_gpg_agent(cls.other)

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="case-", dir=self.base))
        self.update = self.tmp / "update"
        self.update.mkdir()
        self.run_dir = self.tmp / "run"
        self.run_dir.mkdir()
        self.keys = self.tmp / "keys"
        self.keys.mkdir()
        (self.keys / "release.gpg").write_bytes(self.keyring.read_bytes())
        self.cmdline = self.tmp / "cmdline"
        self.cmdline.write_text("console=tty1 mpe.slot=a quiet\n")
        self.release_json = self.tmp / "release.json"
        self.set_installed(INSTALLED)
        self.proc_stat = self.tmp / "stat"
        self.proc_stat.write_text(f"cpu  1 2 3\nbtime {int(BOOT)}\n")
        self.synced = self.tmp / "synchronized"
        self.synced.write_text("")
        self.host = Host()
        self.addCleanup(self.host.stop)
        self.paths = self.make_paths()
        self.quiet(NOW)

    def make_paths(self, api: str | None = None) -> mpe_check.Paths:
        return mpe_check.Paths(
            update_dir=self.update, run_dir=self.run_dir, cmdline=self.cmdline,
            release_json=self.release_json, proc_stat=self.proc_stat,
            synchronized=self.synced, keys_dir=self.keys,
            trusted_dir=self.update / "trusted-keys",
            tracker=self.run_dir / "poly-voice-tracker.json",
            meter=self.run_dir / "meter.state", hud=self.run_dir / "sl-hud-state.json",
            api=api or self.host.api, repo=REPO_NAME)

    # ---- fixtures

    def set_installed(self, build: int) -> None:
        self.release_json.write_text(json.dumps({"version": "2026.12.15.11", "build": build}))

    def quiet(self, wall: float) -> None:
        """No notes, a fresh silent meter, no looper."""
        self.paths.tracker.write_text(json.dumps(
            {"active_count": 0, "notes": [], "pedals": [], "last_note_on_at": None,
             "updated_at": MONO}))
        self.write_meter(wall, 0.0)
        if self.paths.hud.exists():
            self.paths.hud.unlink()

    def write_meter(self, wall: float, peak: float) -> None:
        self.paths.meter.write_text(
            f"peak_linear={peak:.9g}\nclip=0\nxruns=0\nupdated={int(wall)}\n")

    def release(self, version="2026.12.20", build=NEWER, published="2026-12-20T12:00:00Z",
                **kw) -> None:
        self.host.add_release(version, self.gnupg, self.key, build=build,
                              published=published, **kw)

    def run_check(self, wall: float = NOW, mono: float = MONO) -> str:
        return mpe_check.run_check(self.paths, wall, mono)

    def status(self) -> dict:
        return json.loads((self.update / "status.json").read_text())

    def record(self) -> dict:
        return json.loads((self.run_dir / "update-check.json").read_text())

    def request(self, request_id: str = "1734304204.512") -> None:
        (self.run_dir / "update-check-request.json").write_text(
            json.dumps({"request_id": request_id}))

    # ---- fetch outcomes

    def test_newer_signed_build_is_available_with_the_manifests_summary(self) -> None:
        self.release(summary="Quieter fans.")
        self.assertEqual(self.run_check(), "ok")
        s = self.status()
        self.assertEqual(s["result"], "available")
        self.assertEqual(s["schema"], 1)
        self.assertEqual(s["channel"], "stable")
        self.assertEqual(s["installed"], {"version": "2026.12.15.11", "build": INSTALLED})
        self.assertEqual(s["checked_at"], iso(NOW))
        self.assertEqual(s["etag"], self.host.etag)
        a = s["available"]
        self.assertEqual((a["build"], a["version"], a["tag"], a["prerelease"]),
                         (NEWER, "2026.12.20", "v2026.12.20", False))
        self.assertEqual(a["summary"], "Quieter fans.")
        self.assertEqual(a["mpeu_url"], f"{self.host.api}/assets/mpe-2026.12.20.mpeu")
        self.assertEqual(a["payload_bytes"], 1024)
        self.assertEqual(a["manifest_sha256"], hashlib.sha256(
            self.host.assets["mpe-2026.12.20.manifest.json"]).hexdigest())
        self.assertEqual(a["signature"], "release-key")
        self.assertEqual(self.record()["outcome"], "ok")
        self.assertIsNone(self.record()["request_id"])
        self.assertIn("User-Agent", self.host.requests[0][1])
        self.assertEqual(self.host.requests[0][1]["User-Agent"], "mpe-update-check")
        self.assertIn("per_page=10", self.host.requests[0][0])

    def test_the_installed_build_is_current(self) -> None:
        self.release(build=INSTALLED)
        self.assertEqual(self.run_check(), "ok")
        s = self.status()
        self.assertEqual(s["result"], "current")
        self.assertIsNone(s["available"])

    def test_an_older_build_is_current(self) -> None:
        self.release(build=INSTALLED - 1000)
        self.run_check()
        self.assertEqual(self.status()["result"], "current")

    def test_a_bad_signature_never_gives_available(self) -> None:
        self.release(sign_with=(self.other, self.other_key))
        self.run_check()
        self.assertEqual(self.status()["result"], "current")
        self.assertIsNone(self.status()["available"])

    def test_a_tampered_manifest_never_gives_available(self) -> None:
        self.release(tamper=True)
        self.run_check()
        self.assertIsNone(self.status()["available"])

    def test_allow_unsigned_in_settings_does_not_open_the_online_check(self) -> None:
        (self.update / "settings.json").write_text(
            json.dumps({"schema": 1, "beta": False, "allow_unsigned": True}))
        self.release(sign_with=(self.other, self.other_key))
        self.run_check()
        self.assertIsNone(self.status()["available"])

    def test_a_bad_signature_on_the_newest_falls_back_to_the_best_valid(self) -> None:
        self.release("2026.12.19", build=NEWER - 5000, published="2026-12-19T12:00:00Z")
        self.release("2026.12.20", build=NEWER, published="2026-12-20T12:00:00Z",
                     sign_with=(self.other, self.other_key))
        self.run_check()
        self.assertEqual(self.status()["available"]["build"], NEWER - 5000)

    def test_a_prerelease_is_ignored_with_beta_off_and_chosen_with_it_on(self) -> None:
        self.release("2026.12.20", prerelease=True)
        self.run_check()
        self.assertIsNone(self.status()["available"])
        (self.update / "settings.json").write_text(
            json.dumps({"schema": 1, "beta": True, "allow_unsigned": False}))
        self.request()
        self.run_check(NOW + 60)
        s = self.status()
        self.assertEqual(s["available"]["build"], NEWER)
        self.assertTrue(s["available"]["prerelease"])
        self.assertEqual(s["channel"], "beta")

    def test_a_release_without_assets_is_ignored(self) -> None:
        self.host.releases.append({"tag_name": "demo-video", "draft": False,
                                   "prerelease": False, "published_at": "2026-12-21T00:00:00Z",
                                   "assets": []})
        self.release()
        self.run_check()
        self.assertEqual(self.status()["available"]["build"], NEWER)

    def test_a_release_missing_one_of_the_three_assets_is_ignored(self) -> None:
        self.release(omit=("mpe-2026.12.20.manifest.json.sig",))
        self.run_check()
        self.assertIsNone(self.status()["available"])

    def test_a_draft_is_ignored(self) -> None:
        self.release()
        self.host.releases[-1]["draft"] = True
        self.run_check()
        self.assertIsNone(self.status()["available"])

    # ---- 304

    def test_a_304_keeps_available_then_turns_current_once_installed(self) -> None:
        self.release()
        self.run_check()
        before = self.status()
        self.request("a")
        self.assertEqual(self.run_check(NOW + 60), "ok")
        sent = self.host.requests[-1][1]
        self.assertEqual(sent.get("If-None-Match"), self.host.etag)
        self.assertEqual(len(self.host.api_requests()), 4)  # list, manifest, sig, list(304)
        again = self.status()
        self.assertEqual(again["available"], before["available"])
        self.assertEqual(again["result"], "available")
        self.assertEqual(again["checked_at"], iso(NOW + 60))
        self.set_installed(NEWER)
        self.request("b")
        self.run_check(NOW + 120)
        done = self.status()
        self.assertEqual(done["result"], "current")
        self.assertIsNone(done["available"])
        self.assertEqual(done["installed"]["build"], NEWER)
        self.assertEqual(len(self.host.api_requests()), 5)

    def test_a_transient_asset_failure_is_not_cached_behind_a_304(self) -> None:
        self.release()
        self.host.fail_paths.add("/assets/mpe-2026.12.20.manifest.json")
        self.run_check()
        s = self.status()
        self.assertEqual(s["result"], "current")
        self.assertIsNone(s["etag"])
        self.host.fail_paths.clear()
        self.request()
        self.run_check(NOW + 60)
        self.assertNotIn("If-None-Match", self.host.requests[-4][1])
        self.assertEqual(self.status()["result"], "available")
        self.assertEqual(self.status()["etag"], self.host.etag)

    def test_a_changed_channel_does_not_send_the_stored_etag(self) -> None:
        self.release()
        self.run_check()
        (self.update / "settings.json").write_text(
            json.dumps({"schema": 1, "beta": True, "allow_unsigned": False}))
        self.request()
        self.run_check(NOW + 60)
        self.assertNotIn("If-None-Match", self.host.requests[-1][1])

    def test_a_background_run_after_a_channel_change_fetches_not_due(self) -> None:
        self.release()
        self.run_check()
        self.assertEqual(self.run_check(NOW + 3600), "not-due")
        (self.update / "settings.json").write_text(
            json.dumps({"schema": 1, "beta": True, "allow_unsigned": False}))
        n = len(self.host.api_requests())
        self.quiet(NOW + 3601)
        self.assertEqual(self.run_check(NOW + 3601), "ok")
        self.assertGreater(len(self.host.api_requests()), n)
        self.assertEqual(self.status()["channel"], "beta")
        self.quiet(NOW + 3602)
        self.assertEqual(self.run_check(NOW + 3602), "dedup")

    def test_a_background_run_after_a_channel_change_skips_dedup(self) -> None:
        self.release()
        self.run_check()
        self.assertEqual(self.run_check(NOW + 60), "dedup")
        (self.update / "settings.json").write_text(
            json.dumps({"schema": 1, "beta": True, "allow_unsigned": False}))
        self.quiet(NOW + 61)
        self.assertEqual(self.run_check(NOW + 61), "ok")
        self.assertEqual(self.status()["channel"], "beta")

    def test_a_channel_change_still_waits_for_an_idle_unit(self) -> None:
        self.release()
        self.run_check()
        (self.update / "settings.json").write_text(
            json.dumps({"schema": 1, "beta": True, "allow_unsigned": False}))
        self.paths.tracker.write_text(json.dumps(
            {"active_count": 1, "notes": [], "last_note_on_at": MONO, "updated_at": MONO}))
        self.assertEqual(self.run_check(NOW + 700), "busy")

    # ---- offline and failures

    def test_offline_leaves_status_byte_identical_and_records_it(self) -> None:
        self.release()
        self.run_check()
        raw = (self.update / "status.json").read_bytes()
        self.host.stop()
        self.request("r1")
        self.assertEqual(self.run_check(NOW + 90_000), "offline")
        self.assertEqual((self.update / "status.json").read_bytes(), raw)
        self.assertEqual(self.record()["outcome"], "offline")
        self.assertEqual(self.record()["request_id"], "r1")

    def test_no_clock_sync_is_offline_without_any_request(self) -> None:
        self.synced.unlink()
        self.release()
        self.assertEqual(self.run_check(), "offline")
        self.assertEqual(self.host.requests, [])
        self.assertFalse((self.update / "status.json").exists())
        self.assertEqual(self.record()["outcome"], "offline")

    def test_an_http_error_is_error_and_leaves_status_alone(self) -> None:
        self.release()
        self.run_check()
        raw = (self.update / "status.json").read_bytes()
        self.host.status_override = 403
        self.request()
        self.assertEqual(self.run_check(NOW + 60), "error")
        self.assertEqual((self.update / "status.json").read_bytes(), raw)
        self.assertEqual(self.record()["outcome"], "error")

    # ---- gates

    def test_not_an_image_makes_no_request(self) -> None:
        self.cmdline.write_text("console=tty1 quiet\n")
        self.release()
        self.request("m")
        self.assertEqual(self.run_check(), "not-image")
        self.assertEqual(self.host.requests, [])
        self.assertEqual(self.record()["outcome"], "not-image")
        self.assertFalse((self.run_dir / "update-check-request.json").exists())

    def test_two_slot_arguments_is_not_an_image(self) -> None:
        self.cmdline.write_text("mpe.slot=a mpe.slot=b\n")
        self.assertEqual(self.run_check(), "not-image")

    def test_no_release_json_is_not_an_image(self) -> None:
        self.release_json.unlink()
        self.assertEqual(self.run_check(), "not-image")
        self.assertEqual(self.host.requests, [])

    def test_an_open_update_makes_no_request(self) -> None:
        self.release()
        (self.update / "pending.json").write_text("{}")
        self.request()
        self.assertEqual(self.run_check(), "update-open")
        self.assertEqual(self.host.requests, [])

    def test_a_running_install_makes_no_request_but_a_finished_one_does_not_block(self) -> None:
        self.release()
        progress = self.run_dir / "update-progress.json"
        progress.write_text(json.dumps({"schema": 1, "state": "downloading"}))
        self.assertEqual(self.run_check(), "update-open")
        self.assertEqual(self.host.requests, [])
        for i, state in enumerate(("failed", "cancelled"), start=1):
            progress.write_text(json.dumps({"schema": 1, "state": state}))
            self.assertEqual(self.run_check(NOW + 700 * i), "ok", state)
            (self.update / "status.json").unlink()

    def test_the_second_run_within_ten_minutes_is_dedup(self) -> None:
        self.release()
        self.run_check()
        n = len(self.host.requests)
        self.assertEqual(self.run_check(NOW + 599), "dedup")
        self.assertEqual(len(self.host.requests), n)
        self.assertEqual(self.record()["outcome"], "dedup")

    def test_a_failed_attempt_also_dedups(self) -> None:
        self.host.status_override = 500
        self.assertEqual(self.run_check(), "error")
        self.assertEqual(self.run_check(NOW + 120), "dedup")

    def test_dedup_ends_after_ten_minutes_and_a_boot_check_is_still_due(self) -> None:
        self.host.status_override = 500
        self.run_check()
        self.host.status_override = None
        self.release()
        self.assertEqual(self.run_check(NOW + 601), "ok")

    def test_a_manual_request_bypasses_dedup_and_idle_and_is_echoed(self) -> None:
        self.release()
        self.run_check()
        self.paths.tracker.write_text(json.dumps(
            {"active_count": 3, "notes": [], "last_note_on_at": MONO, "updated_at": MONO}))
        self.request("1734304204.512")
        self.assertEqual(self.run_check(NOW + 5), "ok")
        self.assertEqual(self.record()["request_id"], "1734304204.512")
        self.assertFalse((self.run_dir / "update-check-request.json").exists())
        self.assertEqual(self.run_check(NOW + 6), "dedup")
        self.assertIsNone(self.record()["request_id"])

    def test_the_request_file_shape_the_ui_writes(self) -> None:
        (self.run_dir / "update-check-request.json").write_text('{"request_id": "1734304204.512"}')
        self.release()
        self.run_check()
        self.assertEqual(self.record()["request_id"], "1734304204.512")

    def test_no_check_since_boot_fetches_even_when_busy(self) -> None:
        self.release()
        self.paths.tracker.write_text(json.dumps(
            {"active_count": 2, "notes": [], "last_note_on_at": MONO, "updated_at": MONO}))
        self.assertEqual(self.run_check(), "ok")

    def test_a_check_before_boot_does_not_count(self) -> None:
        self.release()
        self.run_check()
        s = self.status()
        s["checked_at"] = iso(BOOT - 10)
        (self.update / "status.json").write_text(json.dumps(s))
        self.assertEqual(self.run_check(NOW + 700), "ok")

    def test_not_due_busy_and_due(self) -> None:
        self.release()
        self.run_check()
        self.assertEqual(self.run_check(NOW + 3600 * 23), "not-due")
        late = NOW + 3600 * 25
        self.paths.tracker.write_text(json.dumps(
            {"active_count": 1, "notes": [], "last_note_on_at": MONO, "updated_at": MONO}))
        self.assertEqual(self.run_check(late), "busy")
        self.assertEqual(self.record()["outcome"], "busy")
        self.quiet(late + 700)
        self.assertEqual(self.run_check(late + 700), "ok")

    def test_a_missing_run_dir_skips_the_attempt_record_and_creates_nothing(self) -> None:
        self.release()
        for p in self.run_dir.iterdir():
            p.unlink()
        self.run_dir.rmdir()
        self.assertEqual(self.run_check(), "ok")
        self.assertFalse(self.run_dir.exists())
        self.assertEqual(self.status()["result"], "available")

    # ---- the CLI

    def test_cli_run_under_isolated_python_exits_zero(self) -> None:
        self.release()
        env = {"PATH": os.environ["PATH"], "MPE_UPDATE_API": self.host.api,
               "MPE_UPDATE_REPO": REPO_NAME, "MPE_UPDATE_DIR": str(self.update),
               "MPE_RUN_DIR": str(self.run_dir), "MPE_CHECK_CMDLINE": str(self.cmdline),
               "MPE_RELEASE_JSON": str(self.release_json),
               "MPE_CHECK_PROC_STAT": str(self.proc_stat),
               "MPE_CHECK_SYNCED": str(self.synced), "MPE_CHECK_KEYS_DIR": str(self.keys)}
        self.proc_stat.write_text("btime 1\n")
        out = subprocess.run([sys.executable, "-I", str(CHECK), "run"], env=env,
                             capture_output=True, text=True)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(self.status()["available"]["build"], NEWER)

    def test_cli_idle_prints_a_verdict(self) -> None:
        env = {"PATH": os.environ["PATH"], "MPE_RUN_DIR": str(self.run_dir)}
        out = subprocess.run([sys.executable, "-I", str(CHECK), "idle"], env=env,
                             capture_output=True, text=True)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertTrue(out.stdout.strip())

    # ---- settings

    def test_set_is_root_only(self) -> None:
        with mock.patch.object(os, "geteuid", return_value=1000):
            rc = mpe_check.main(["set", "beta", "on"], update_dir=self.update)
        self.assertNotEqual(rc, 0)
        self.assertFalse((self.update / "settings.json").exists())

    def test_set_writes_settings_and_keeps_the_other_key(self) -> None:
        with mock.patch.object(os, "geteuid", return_value=0):
            self.assertEqual(mpe_check.main(["set", "beta", "on"], update_dir=self.update), 0)
            self.assertEqual(mpe_check.main(["set", "allow-unsigned", "on"],
                                            update_dir=self.update), 0)
            self.assertEqual(mpe_check.main(["set", "beta", "off"], update_dir=self.update), 0)
        self.assertEqual(json.loads((self.update / "settings.json").read_text()),
                         {"schema": 1, "beta": False, "allow_unsigned": True})

    def test_set_rejects_unknown_names_and_values(self) -> None:
        with mock.patch.object(os, "geteuid", return_value=0):
            for argv in (["set", "colour", "on"], ["set", "beta", "maybe"]):
                with mock.patch.object(sys, "stderr"), self.assertRaises(SystemExit) as ctx:
                    mpe_check.main(argv, update_dir=self.update)
                self.assertNotEqual(ctx.exception.code, 0)
        self.assertFalse((self.update / "settings.json").exists())

    def test_a_missing_or_garbled_settings_file_means_both_off(self) -> None:
        self.assertEqual(mpe_check.read_settings(self.update),
                         {"beta": False, "allow_unsigned": False})
        (self.update / "settings.json").write_text("{nope")
        self.assertEqual(mpe_check.read_settings(self.update),
                         {"beta": False, "allow_unsigned": False})


class IdleTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="idle-"))
        self.tracker = self.tmp / "tracker.json"
        self.meter = self.tmp / "meter.state"
        self.hud = self.tmp / "hud.json"

    def tracker_json(self, active=0, last=None) -> None:
        self.tracker.write_text(json.dumps(
            {"active_count": active, "notes": [], "pedals": [], "last_note_on_at": last,
             "updated_at": MONO}))

    def meter_text(self, peak=0.0, age=1.0) -> None:
        self.meter.write_text(f"peak_linear={peak}\nupdated={int(NOW - age)}\n")

    def hud_json(self, state, age=1.0) -> None:
        self.hud.write_text(json.dumps({"state": state, "updated_at": NOW - age}))

    def verdict(self, mono=MONO):
        return mpe_check.idle(mono, NOW, self.tracker, self.meter, self.hud)

    def test_all_quiet_is_idle(self) -> None:
        self.tracker_json()
        self.meter_text()
        self.assertEqual(self.verdict()[0], True)

    def test_a_missing_tracker_counts_as_no_notes(self) -> None:
        self.meter_text()
        self.assertTrue(self.verdict()[0])

    def test_a_note_five_minutes_ago_is_busy(self) -> None:
        self.tracker_json(last=MONO - 300)
        self.meter_text()
        ok, why = self.verdict()
        self.assertFalse(ok)
        self.assertTrue(why)

    def test_the_monotonic_note_clock_compares_at_the_fifteen_minute_edge(self) -> None:
        self.meter_text()
        self.tracker_json(last=MONO - 899)
        self.assertFalse(self.verdict()[0])
        self.tracker_json(last=MONO - 900)
        self.assertTrue(self.verdict()[0])
        # a wall-clock-sized value would read as a note in the far future
        self.tracker_json(last=NOW - 3600)
        self.assertFalse(self.verdict()[0])

    def test_held_notes_are_busy_even_with_an_old_last_note(self) -> None:
        self.tracker_json(active=1, last=MONO - 5000)
        self.meter_text()
        self.assertFalse(self.verdict()[0])

    def test_a_loud_meter_is_busy(self) -> None:
        self.tracker_json()
        self.meter_text(peak=0.01)
        self.assertFalse(self.verdict()[0])
        self.meter_text(peak=0.0009)
        self.assertTrue(self.verdict()[0])

    def test_a_stale_or_missing_meter_is_busy(self) -> None:
        self.tracker_json()
        self.assertFalse(self.verdict()[0])
        self.meter_text(age=6)
        self.assertFalse(self.verdict()[0])
        self.meter_text(age=5)
        self.assertTrue(self.verdict()[0])

    def test_a_garbled_meter_is_busy(self) -> None:
        self.tracker_json()
        self.meter.write_text("peak_linear=nan\nupdated=abc\n")
        self.assertFalse(self.verdict()[0])

    def test_looper_states_that_record_or_play_are_busy(self) -> None:
        self.tracker_json()
        self.meter_text()
        for state in (1, 2, 3, 5, 6, 7, 8):
            self.hud_json(state)
            self.assertFalse(self.verdict()[0], state)
        for state in (0, 4, 9, -1, None):
            self.hud_json(state)
            self.assertTrue(self.verdict()[0], state)

    def test_a_stale_hud_is_ignored(self) -> None:
        self.tracker_json()
        self.meter_text()
        self.hud_json(2, age=6)
        self.assertTrue(self.verdict()[0])


class ChooseReleaseTest(unittest.TestCase):
    def rel(self, v, published, *, draft=False, pre=False, names=None) -> dict:
        names = names if names is not None else (
            f"mpe-{v}.mpeu", f"mpe-{v}.manifest.json", f"mpe-{v}.manifest.json.sig")
        return {"tag_name": f"v{v}", "draft": draft, "prerelease": pre,
                "published_at": published,
                "assets": [{"name": n, "size": 1, "browser_download_url": f"https://host.invalid/{n}"}
                           for n in names]}

    def run_choose(self, releases, beta=False, installed=1, bad=()):
        calls = []

        def fetch(url, cap):
            calls.append((url, cap))
            if url.endswith(".sig"):
                return b"sig:" + url.split("/")[-1].encode()
            v = url.split("mpe-")[1].split(".manifest")[0]
            return json.dumps({"version": v, "build": int(v.replace(".", "")),
                               "summary": "s", "members": [
                                   {"name": "system.squashfs", "size": 10},
                                   {"name": "boot.tar", "size": 5}]}).encode()

        def verify(manifest, sig):
            v = json.loads(manifest)["version"]
            return None if v in bad else "release-key"

        return mpe_check.choose_release(releases, beta, fetch, verify, installed), calls

    def test_only_the_newest_three_are_looked_at_and_the_best_build_wins(self) -> None:
        rs = [self.rel(f"2026.12.0{i}", f"2026-12-0{i}T00:00:00Z") for i in range(1, 6)]
        got, calls = self.run_choose(rs)
        self.assertEqual(got["version"], "2026.12.05")
        self.assertEqual(len(calls), 6)
        self.assertTrue(all("2026.12.01" not in u and "2026.12.02" not in u for u, _ in calls))

    def test_caps_are_64k_for_manifests_and_4k_for_signatures(self) -> None:
        _, calls = self.run_choose([self.rel("2026.12.05", "2026-12-05T00:00:00Z")])
        caps = {u.rsplit("/", 1)[1]: c for u, c in calls}
        self.assertEqual(caps["mpe-2026.12.05.manifest.json"], 64 * 1024)
        self.assertEqual(caps["mpe-2026.12.05.manifest.json.sig"], 4 * 1024)

    def test_nothing_newer_than_installed_is_none(self) -> None:
        got, _ = self.run_choose([self.rel("2026.12.05", "2026-12-05T00:00:00Z")],
                                 installed=20261205)
        self.assertIsNone(got)

    def test_mismatched_versions_across_the_three_assets_are_not_a_candidate(self) -> None:
        names = ("mpe-2026.12.05.mpeu", "mpe-2026.12.06.manifest.json",
                 "mpe-2026.12.05.manifest.json.sig")
        got, calls = self.run_choose([self.rel("2026.12.05", "2026-12-05T00:00:00Z",
                                               names=names)])
        self.assertIsNone(got)
        self.assertEqual(calls, [])

    def test_a_version_that_is_not_dated_is_not_a_candidate(self) -> None:
        got, _ = self.run_choose([self.rel("latest", "2026-12-05T00:00:00Z")])
        self.assertIsNone(got)

    def test_a_fourth_dotted_number_is_allowed(self) -> None:
        got, _ = self.run_choose([self.rel("2026.12.05.2", "2026-12-05T00:00:00Z")])
        self.assertEqual(got["version"], "2026.12.05.2")

    def test_drafts_and_unverified_are_skipped(self) -> None:
        rs = [self.rel("2026.12.05", "2026-12-05T00:00:00Z", draft=True),
              self.rel("2026.12.04", "2026-12-04T00:00:00Z"),
              self.rel("2026.12.03", "2026-12-03T00:00:00Z")]
        got, _ = self.run_choose(rs, bad=("2026.12.04",))
        self.assertEqual(got["version"], "2026.12.03")

    def test_prereleases_follow_beta(self) -> None:
        rs = [self.rel("2026.12.05", "2026-12-05T00:00:00Z", pre=True),
              self.rel("2026.12.04", "2026-12-04T00:00:00Z")]
        self.assertEqual(self.run_choose(rs, beta=False)[0]["version"], "2026.12.04")
        self.assertEqual(self.run_choose(rs, beta=True)[0]["version"], "2026.12.05")


class ParityTest(unittest.TestCase):
    """The checker reads files other programs write; it must name them as they do."""

    def test_file_and_field_names_match_the_writers(self) -> None:
        sys.path.insert(0, str(fx.REPO))
        from patch_browser import audio_engine, poly_voice_tracker, sl_hud_state
        self.assertEqual(mpe_check.TRACKER_NAME, poly_voice_tracker.VOICE_TRACKER_FILE.name)
        self.assertEqual(mpe_check.HUD_NAME, sl_hud_state.SL_HUD_STATE_FILE.name)
        self.assertEqual(mpe_check.METER_NAME, audio_engine.METER_STATE_FILE.name)
        snap = poly_voice_tracker.PolyVoiceTracker().snapshot()
        for key in (mpe_check.TRACKER_COUNT_KEY, mpe_check.TRACKER_LAST_NOTE_KEY):
            self.assertIn(key, snap)
        meter_c = (fx.REPO / "native" / "mpe-peak-meter" / "mpe-peak-meter.c").read_text()
        for key in (mpe_check.METER_PEAK_KEY, mpe_check.METER_UPDATED_KEY):
            self.assertIn(f'"{key}=', meter_c)
        hud_src = (fx.REPO / "patch_browser" / "sl_hud_state.py").read_text()
        for key in (mpe_check.HUD_STATE_KEY, mpe_check.HUD_UPDATED_KEY):
            self.assertIn(f'"{key}"', hud_src)
        self.assertEqual(sl_hud_state.TRANSPORT_STALE_AFTER_S, mpe_check.HUD_STALE_S)


if __name__ == "__main__":
    unittest.main()
