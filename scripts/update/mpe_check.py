#!/usr/bin/env python3
"""The background update check. Stdlib only; runs under python3 -I.

  mpe_check.py run                    the timer's ExecStart: decide, maybe fetch, record
  mpe_check.py idle                   print the idle verdict and why (debugging)
  mpe_check.py set beta|allow-unsigned on|off     root only; writes settings.json

`run` always exits 0 (a bug excepted). It looks at the release list, verifies
the newest candidates' manifests against the release keys and records the best
build. It never downloads a release and never installs one: installs are manual.

Files (paths are the appliance's; MPE_* overrides exist for tests):
  <update dir>/status.json        written on each successful check only
  <update dir>/settings.json      {"schema": 1, "beta": false, "allow_unsigned": false}
  /run/mpe/update-check.json      one record per run, on tmpfs
  /run/mpe/update-check-request.json   a manual request, consumed here

Root writers never create /run/mpe: a root-owned directory would stop the
browser writing its own files. Without it the attempt record is skipped.
"""

from __future__ import annotations

import argparse
import calendar
import hashlib
import json
import os
import re
import sys
import tempfile
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

sys.path.insert(0, str(Path(__file__).resolve().parent))
import mpe_update  # noqa: E402

DEFAULT_API = "https://api.github.com"
DEFAULT_REPO = "MitchSchwartz/MPE-Sound-Module"
USER_AGENT = "mpe-update-check"

#: Names of the files other programs write, and the fields read from them.
#: tests/test_update_check.py compares each with its writer.
TRACKER_NAME = "poly-voice-tracker.json"
TRACKER_COUNT_KEY = "active_count"
TRACKER_LAST_NOTE_KEY = "last_note_on_at"
METER_NAME = "meter.state"
METER_PEAK_KEY = "peak_linear"
METER_UPDATED_KEY = "updated"
HUD_NAME = "sl-hud-state.json"
HUD_STATE_KEY = "state"
HUD_UPDATED_KEY = "updated_at"

#: A note this recently sent to Surge keeps the unit busy.
QUIET_AFTER_NOTE_S = 900.0
#: The meter writes every 200 ms; older than this it is not running.
METER_FRESH_S = 5.0
#: -60 dBFS.
SILENT_PEAK = 0.001
#: Looper states that mean recording or overdubbing (SooperLooper's codes).
HUD_BUSY_STATES = frozenset({1, 2, 3, 5, 6, 7, 8})
#: The HUD snapshot is stale after 2-5 s; the longest is used.
HUD_STALE_S = 5.0

DEDUP_S = 600.0
DAILY_S = 86400.0
REQUEST_TIMEOUT_S = 20.0
OVERALL_TIMEOUT_S = 90.0
MANIFEST_CAP = 64 * 1024
SIG_CAP = 4 * 1024
LIST_CAP = 4 * 1024 * 1024
CANDIDATES = 3
VERSION_RE = re.compile(r"\d{4}\.\d{2}\.\d{2}(\.\d+)?")
ASSET_RE = re.compile(r"mpe-(?P<v>.+?)\.(?P<kind>mpeu|manifest\.json|manifest\.json\.sig)$")
PAYLOAD_MEMBERS = ("system.squashfs", "boot.tar")
TERMINAL_PROGRESS = frozenset({"cancelled", "failed"})


@dataclass
class Paths:
    update_dir: Path
    run_dir: Path
    cmdline: Path
    release_json: Path
    proc_stat: Path
    synchronized: Path
    keys_dir: Path
    trusted_dir: Path
    tracker: Path
    meter: Path
    hud: Path
    api: str
    repo: str
    dev_flag: Path = Path("/state/mpe/dev-mode")

    @classmethod
    def from_env(cls, env: dict | None = None) -> "Paths":
        env = os.environ if env is None else env
        update = Path(env.get("MPE_UPDATE_DIR", "/state/mpe/update"))
        run = Path(env.get("MPE_RUN_DIR", "/run/mpe"))
        return cls(
            update_dir=update, run_dir=run,
            cmdline=Path(env.get("MPE_CHECK_CMDLINE", "/proc/cmdline")),
            release_json=Path(env.get("MPE_RELEASE_JSON", "/usr/lib/mpe/release.json")),
            proc_stat=Path(env.get("MPE_CHECK_PROC_STAT", "/proc/stat")),
            synchronized=Path(env.get("MPE_CHECK_SYNCED", "/run/systemd/timesync/synchronized")),
            keys_dir=Path(env.get("MPE_CHECK_KEYS_DIR", "/usr/share/mpe/keys")),
            trusted_dir=update / "trusted-keys",
            tracker=run / TRACKER_NAME, meter=run / METER_NAME, hud=run / HUD_NAME,
            api=env.get("MPE_UPDATE_API", DEFAULT_API).rstrip("/"),
            repo=env.get("MPE_UPDATE_REPO", DEFAULT_REPO),
            dev_flag=Path(env.get("MPE_DEV_FLAG", "/state/mpe/dev-mode")))


# ------------------------------------------------------------------ small I/O

def iso_utc(epoch: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(epoch))


def parse_iso(text) -> float | None:
    try:
        return float(calendar.timegm(time.strptime(text, "%Y-%m-%dT%H:%M:%SZ")))
    except (TypeError, ValueError):
        return None


def read_json(path: Path) -> dict | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def write_json_atomic(path: Path, data: dict) -> None:
    """A random temp file in the same directory, then os.replace: a link at the
    destination is replaced, never followed. World-readable: the UI reads it."""
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, sort_keys=True)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _number(value) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


# ----------------------------------------------------------------------- idle

def _read_meter(path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            key, sep, value = line.partition("=")
            if sep:
                out[key.strip()] = value.strip()
    except OSError:
        pass
    return out


def idle(now_mono: float, now_wall: float, tracker: Path, meter: Path,
         hud: Path) -> tuple[bool, str]:
    """True only when nothing is being played, recorded or sounding."""
    t = read_json(tracker) or {}
    count = _number(t.get(TRACKER_COUNT_KEY))
    if count is not None and count > 0:
        return False, f"{int(count)} note(s) held"
    last = _number(t.get(TRACKER_LAST_NOTE_KEY))
    if last is not None and now_mono - last < QUIET_AFTER_NOTE_S:
        return False, f"a note {now_mono - last:.0f}s ago (quiet needs {QUIET_AFTER_NOTE_S:.0f}s)"

    m = _read_meter(meter)
    try:
        updated = float(m[METER_UPDATED_KEY])
        peak = float(m[METER_PEAK_KEY])
    except (KeyError, ValueError):
        return False, "no readable meter"
    if now_wall - updated > METER_FRESH_S:
        return False, f"meter stale ({now_wall - updated:.0f}s old)"
    if not peak < SILENT_PEAK:
        return False, f"meter peak {peak:g}"

    h = read_json(hud)
    if h is not None:
        stamp = _number(h.get(HUD_UPDATED_KEY))
        state = h.get(HUD_STATE_KEY)
        if (stamp is not None and now_wall - stamp <= HUD_STALE_S
                and isinstance(state, int) and not isinstance(state, bool)
                and state in HUD_BUSY_STATES):
            return False, f"looper state {state}"
    return True, "idle"


# ------------------------------------------------------------------- settings

def read_settings(update_dir: Path) -> dict:
    raw = read_json(update_dir / "settings.json") or {}
    return {"beta": raw.get("beta") is True, "allow_unsigned": raw.get("allow_unsigned") is True}


def write_setting(update_dir: Path, key: str, value: bool) -> None:
    settings = read_settings(update_dir)
    settings[key] = value
    update_dir.mkdir(parents=True, exist_ok=True)
    write_json_atomic(update_dir / "settings.json", {"schema": 1, **settings})


# --------------------------------------------------------------- choosing one

def _candidate(release: dict, beta: bool) -> dict | None:
    """{"version", "published", "tag", "prerelease", "urls": {kind: url}} or None."""
    if release.get("draft") is True:
        return None
    pre = release.get("prerelease") is True
    if pre and not beta:
        return None
    versions: set[str] = set()
    urls: dict[str, str] = {}
    for asset in release.get("assets") or []:
        if not isinstance(asset, dict):
            continue
        hit = ASSET_RE.fullmatch(str(asset.get("name", "")))
        url = asset.get("browser_download_url")
        if hit and isinstance(url, str) and url.startswith(("https://", "http://")):
            versions.add(hit["v"])
            urls[hit["kind"]] = url
    if len(versions) != 1 or len(urls) != 3:
        return None
    version = versions.pop()
    if not VERSION_RE.fullmatch(version):
        return None
    return {"version": version, "published": str(release.get("published_at") or ""),
            "tag": str(release.get("tag_name") or ""), "prerelease": pre, "urls": urls}


def _available(cand: dict, manifest_raw: bytes, signature: str) -> dict:
    manifest = json.loads(manifest_raw)
    build = manifest["build"]
    if isinstance(build, bool) or not isinstance(build, int):
        raise ValueError("manifest build is not an integer")
    sizes = {m["name"]: m["size"] for m in manifest["members"]}
    payload = sum(sizes[name] for name in PAYLOAD_MEMBERS)
    if isinstance(payload, bool) or not isinstance(payload, int):
        raise ValueError("manifest member sizes are not integers")
    return {"version": str(manifest.get("version") or cand["version"]), "build": build,
            "tag": cand["tag"], "prerelease": cand["prerelease"],
            "summary": str(manifest.get("summary") or ""), "mpeu_url": cand["urls"]["mpeu"],
            "payload_bytes": payload,
            "manifest_sha256": hashlib.sha256(manifest_raw).hexdigest(),
            "signature": signature}


def choose_release(releases: list[dict], beta: bool, fetch: Callable[[str, int], bytes],
                   verify: Callable[[bytes, bytes], str | None],
                   installed_build: int, incomplete: list | None = None) -> dict | None:
    """The `available` record of the highest verified build newer than the installed
    one, among the newest CANDIDATES complete releases; None when there is none.

    A network failure (OSError other than an HTTP status) propagates: the caller
    reports it as offline. A candidate that is unreadable, oversized, unsigned or
    badly signed is skipped. A candidate skipped because its files could not be
    fetched (an HTTP error, an oversize file) is a transient failure: it is noted
    by appending to INCOMPLETE, so the caller does not cache the answer."""
    cands = [c for c in (_candidate(r, beta) for r in releases if isinstance(r, dict)) if c]
    cands.sort(key=lambda c: c["published"], reverse=True)
    best: dict | None = None
    for cand in cands[:CANDIDATES]:
        try:
            manifest = fetch(cand["urls"]["manifest.json"], MANIFEST_CAP)
            sig = fetch(cand["urls"]["manifest.json.sig"], SIG_CAP)
        except (urllib.error.HTTPError, ValueError):
            if incomplete is not None:
                incomplete.append(cand["version"])
            continue
        signature = verify(manifest, sig)
        if signature is None:
            continue
        try:
            found = _available(cand, manifest, signature)
        except (ValueError, KeyError, TypeError):
            continue
        if found["build"] > installed_build and (best is None or found["build"] > best["build"]):
            best = found
    return best


# ---------------------------------------------------------------------- fetch

class _Deadline:
    def __init__(self, total: float) -> None:
        self.end = time.monotonic() + total

    def timeout(self) -> float:
        left = self.end - time.monotonic()
        if left <= 0:
            raise TimeoutError("update check ran out of time")
        return min(REQUEST_TIMEOUT_S, left)


def _get(url: str, cap: int, deadline: _Deadline,
         headers: dict | None = None) -> tuple[bytes, str | None]:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, **(headers or {})})
    with urllib.request.urlopen(req, timeout=deadline.timeout()) as resp:
        data = resp.read(cap + 1)
        if len(data) > cap:
            raise ValueError(f"{url} is larger than {cap} bytes")
        return data, resp.headers.get("ETag")


def _fetch_outcome(paths: Paths, settings: dict, installed: dict, now_wall: float,
                   status: dict | None) -> tuple[str, bool]:
    """(outcome, a request was made). Writes status.json on success."""
    if not paths.synchronized.exists():
        return "offline", False
    channel = "beta" if settings["beta"] else "stable"
    deadline = _Deadline(OVERALL_TIMEOUT_S)
    headers = {}
    if status and status.get("channel") == channel and status.get("etag"):
        headers["If-None-Match"] = status["etag"]
    url = f"{paths.api}/repos/{paths.repo}/releases?per_page=10"
    try:
        try:
            body, etag = _get(url, LIST_CAP, deadline, headers)
            releases = json.loads(body)
            if not isinstance(releases, list):
                return "error", True
        except urllib.error.HTTPError as e:
            if e.code != 304 or not status:
                return "error", True
            releases, etag = None, status.get("etag")

        if releases is None:
            stored = status.get("available") if isinstance(status.get("available"), dict) else None
            found = stored if stored and _number(stored.get("build")) is not None \
                and stored["build"] > installed["build"] else None
        else:
            def fetch(u: str, cap: int) -> bytes:
                return _get(u, cap, deadline)[0]

            def verify(manifest: bytes, sig: bytes) -> str | None:
                with tempfile.TemporaryDirectory(prefix="mpe-check-") as work:
                    try:
                        return mpe_update.check_signature(
                            manifest, sig, paths.keys_dir, paths.trusted_dir, False, Path(work))
                    except mpe_update.InstallError:
                        return None

            incomplete: list = []
            found = choose_release(releases, settings["beta"], fetch, verify,
                                   installed["build"], incomplete)
            if incomplete:
                etag = None  # a transient failure must not be cached behind a 304
    except (OSError, TimeoutError):
        return "offline", True
    except ValueError:
        return "error", True

    paths.update_dir.mkdir(parents=True, exist_ok=True)
    write_json_atomic(paths.update_dir / "status.json", {
        "schema": 1, "installed": {"version": installed["version"], "build": installed["build"]},
        "channel": channel, "checked_at": iso_utc(now_wall), "etag": etag,
        "result": "available" if found else "current", "available": found})
    return "ok", True


# ------------------------------------------------------------------------ run

def _installed(paths: Paths) -> dict | None:
    rel = read_json(paths.release_json)
    if not rel or isinstance(rel.get("build"), bool) or not isinstance(rel.get("build"), int):
        return None
    return {"version": str(rel.get("version", "")), "build": rel["build"]}


def _is_image(paths: Paths) -> bool:
    try:
        tokens = paths.cmdline.read_text().split()
    except OSError:
        return False
    slots = {t.split("=", 1)[1] for t in tokens if t.startswith("mpe.slot=")}
    return len(slots) == 1 and slots <= {"a", "b"}


def _update_open(paths: Paths) -> bool:
    if (paths.update_dir / "pending.json").exists():
        return True
    progress = read_json(paths.run_dir / "update-progress.json")
    state = progress.get("state") if progress else None
    return isinstance(state, str) and state not in TERMINAL_PROGRESS


def _boot_time(paths: Paths) -> float:
    try:
        for line in paths.proc_stat.read_text().splitlines():
            if line.startswith("btime "):
                return float(line.split()[1])
    except (OSError, ValueError, IndexError):
        pass
    return 0.0


def run_check(paths: Paths, now_wall: float, now_mono: float) -> str:
    """One run of the checker. Returns the outcome it recorded."""
    request_path = paths.run_dir / "update-check-request.json"
    request = read_json(request_path)
    manual = request_path.exists()
    request_id = None
    if manual:
        if request and request.get("request_id") is not None:
            request_id = str(request["request_id"])
        try:
            request_path.unlink()
        except OSError:
            pass

    record_path = paths.run_dir / "update-check.json"
    previous = read_json(record_path) or {}
    last_fetch = parse_iso(previous.get("fetch_at"))
    fetch_at = previous.get("fetch_at") if last_fetch is not None else None
    status = read_json(paths.update_dir / "status.json")

    installed = _installed(paths)
    if paths.dev_flag.exists():
        # Dev mode (scripts/dev-mode.sh): the app runs from a checkout, so a release
        # check would offer an image that cannot be installed. No request is made.
        outcome = "dev-mode"
    elif not _is_image(paths) or installed is None:
        outcome = "not-image"
    elif _update_open(paths):
        outcome = "update-open"
    else:
        outcome = ""
        if not manual:
            # The last answer came from the other channel (beta turned on or off):
            # it says nothing about this one, so neither dedup nor "not due"
            # may skip the fetch. The idle gate still applies.
            wanted = "beta" if read_settings(paths.update_dir)["beta"] else "stable"
            stored = status.get("channel") if status else None
            changed = isinstance(stored, str) and stored != wanted
            if changed:
                ok, _why = idle(now_mono, now_wall, paths.tracker, paths.meter, paths.hud)
                outcome = "" if ok else "busy"
            elif last_fetch is not None and 0 <= now_wall - last_fetch < DEDUP_S:
                outcome = "dedup"
            else:
                checked = parse_iso(status.get("checked_at")) if status else None
                if checked is None or checked < _boot_time(paths):
                    pass
                elif now_wall - checked >= DAILY_S:
                    ok, _why = idle(now_mono, now_wall, paths.tracker, paths.meter, paths.hud)
                    outcome = "" if ok else "busy"
                else:
                    outcome = "not-due"
        if not outcome:
            outcome, requested = _fetch_outcome(paths, read_settings(paths.update_dir),
                                                installed, now_wall, status)
            if requested:
                fetch_at = iso_utc(now_wall)

    if paths.run_dir.is_dir():
        write_json_atomic(record_path, {
            "schema": 1, "request_id": request_id, "attempt_at": iso_utc(now_wall),
            "outcome": outcome, "fetch_at": fetch_at})
    return outcome


# ------------------------------------------------------------------------ CLI

def main(argv: list[str] | None = None, update_dir: Path | None = None) -> int:
    ap = argparse.ArgumentParser(prog="mpe_check.py")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("run")
    sub.add_parser("idle")
    p = sub.add_parser("set")
    p.add_argument("name", choices=["beta", "allow-unsigned"])
    p.add_argument("value", choices=["on", "off"])
    args = ap.parse_args(argv)
    paths = Paths.from_env()
    if update_dir is not None:
        paths.update_dir = update_dir

    if args.cmd == "run":
        run_check(paths, time.time(), time.monotonic())
        return 0
    if args.cmd == "idle":
        ok, why = idle(time.monotonic(), time.time(), paths.tracker, paths.meter, paths.hud)
        print(f"{'idle' if ok else 'busy'}: {why}")
        return 0
    if os.geteuid() != 0:
        print("mpe_check.py set: root only", file=sys.stderr)
        return 1
    write_setting(paths.update_dir, args.name.replace("-", "_"), args.value == "on")
    return 0


if __name__ == "__main__":
    sys.exit(main())
