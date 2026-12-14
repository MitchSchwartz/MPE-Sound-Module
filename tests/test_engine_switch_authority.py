"""`patch_browser/engine_switch.py` is the one authority for "should engine X run".

This file guards the authority itself (a total mapping, one file format, the
same answer from every reader) and the rule that nothing else decides.
"""

from __future__ import annotations

import itertools
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from patch_browser import engine_switch as sw  # noqa: E402

D = sw.Decision


class TotalMapping(unittest.TestCase):
    def test_every_combination_has_a_row(self):
        for key in itertools.product(sw.ENGINES, sw.CHOICES, (True, False)):
            self.assertIn(key, sw.RULES)
        self.assertEqual(len(sw.RULES), len(sw.ENGINES) * len(sw.CHOICES) * 2)

    def test_a_missing_row_stops_the_import(self):
        broken = {k: v for k, v in sw.RULES.items() if k != ("looper", "off", True)}
        with mock.patch.object(sw, "RULES", broken):
            with self.assertRaises(RuntimeError):
                sw._require_total()

    def test_an_engine_without_units_or_a_default_stops_the_import(self):
        with mock.patch.object(sw, "UNITS", {"sampler": ("mpe-sampler",)}):
            with self.assertRaises(RuntimeError):
                sw._require_total()
        with mock.patch.object(sw, "DEFAULTS", {"sampler": "on"}):
            with self.assertRaises(RuntimeError):
                sw._require_total()

    def test_an_unknown_engine_raises(self):
        with self.assertRaises(ValueError):
            sw.decide("bogus")
        with self.assertRaises(ValueError):
            sw.set_off("bogus", True, Path(os.devnull))

    def test_the_decisions(self):
        self.assertIs(sw.RULES[("sampler", "on", True)], D.RUN)
        self.assertIs(sw.RULES[("sampler", "on", False)], D.OFF_UNPROVISIONED)
        self.assertIs(sw.RULES[("looper", "off", True)], D.OFF_OWNER)

    def test_with_no_owner_choice_the_defaults_decide(self):
        absent = Path(tempfile.gettempdir()) / "no-such-engines-file"
        env = {"MPE_SAMPLER": "1"}
        self.assertIs(sw.decide("looper", absent, env), D.OFF_DEFAULT)
        self.assertIs(sw.decide("sampler", absent, env), D.RUN)
        self.assertIs(sw.decide("sampler", absent, {}), D.OFF_UNPROVISIONED)


class FileFormat(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "engines"

    def test_round_trip_writes_an_explicit_choice_either_way(self):
        sw.set_off("looper", False, self.path)
        self.assertEqual(self.path.read_text(), "looper=on\n")
        self.assertEqual(sw.owner_choice("looper", self.path), "on", "on beats the default of off")
        sw.set_off("sampler", True, self.path)
        self.assertEqual(self.path.read_text(), "sampler=off\nlooper=on\n")

    def test_a_legacy_bare_name_means_off(self):
        self.path.write_text("sampler\n")
        self.assertEqual(sw.owner_choices(self.path), {"sampler": "off"})

    def test_junk_is_no_choice(self):
        self.path.write_text("bogus\nlooper=maybe\nsampler==on\n")
        self.assertEqual(sw.owner_choices(self.path), {})
        self.assertEqual(sw.owner_choice("looper", self.path), "off")

    def test_an_absent_or_unreadable_file_names_no_choice(self):
        self.assertEqual(sw.owner_choices(self.path), {})
        self.path.mkdir()
        self.assertEqual(sw.owner_choices(self.path), {})

    def test_the_stamp_moves_with_the_file_and_is_none_when_absent(self):
        self.assertIsNone(sw.off_stamp(self.path))
        sw.set_off("looper", True, self.path)
        self.assertIsNotNone(sw.off_stamp(self.path))

    def test_the_cached_reader_rereads_only_when_the_stamp_moves(self):
        cached = sw.CachedDecision("looper", self.path, {})
        self.assertFalse(cached.running())
        sw.set_off("looper", False, self.path)
        self.assertTrue(cached.running())
        with mock.patch.object(sw, "decide") as decide:
            cached.running()
            decide.assert_not_called()


class HomeResolution(unittest.TestCase):
    def test_root_and_user_resolve_the_same_file(self):
        """A root unit has HOME=/root; the file is in the appliance user's home."""
        env = {"HOME": "/root", "MPE_PI_USER": "appuser"}
        fake = mock.Mock(pw_dir="/home/appuser")
        with mock.patch.object(sw.pwd, "getpwnam", return_value=fake) as lookup:
            self.assertEqual(sw.resolve_off_file(env), Path("/home/appuser/.patch_browser_engines_off"))
        lookup.assert_called_with("appuser")

    def test_the_user_can_come_from_the_appliance_env_file(self):
        path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "mpe.env"
        path.write_text("FOO=1\nMPE_PI_USER='appuser'\n")
        env = {"HOME": "/root", "MPE_APPLIANCE_ENV_FILE": str(path)}
        with mock.patch.object(sw.pwd, "getpwnam", return_value=mock.Mock(pw_dir="/home/appuser")):
            self.assertEqual(sw.resolve_off_file(env).parent, Path("/home/appuser"))

    def test_explicit_overrides_and_the_fallback(self):
        self.assertEqual(sw.resolve_off_file({"MPE_ENGINES_OFF_FILE": "/x/f"}), Path("/x/f"))
        self.assertEqual(sw.resolve_off_file({"MPE_HOME": "/h"}), Path("/h/.patch_browser_engines_off"))
        self.assertEqual(sw.resolve_off_file({"HOME": "/root"}).name, ".patch_browser_engines_off")


class CommandLine(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "engines"

    def run_cli(self, *args):
        env = {"PATH": os.environ["PATH"], "MPE_ENGINES_OFF_FILE": str(self.path), "MPE_SAMPLER": "1"}
        return subprocess.run([sys.executable, "-I", str(REPO / "patch_browser" / "engine_switch.py"), *args],
                              cwd=REPO, env=env, capture_output=True, text=True, timeout=30)

    def test_check_exits_0_to_run_and_10_when_off(self):
        self.assertEqual(self.run_cli("check", "sampler").returncode, 0)
        off = self.run_cli("check", "looper")
        self.assertEqual(off.returncode, 10)
        self.assertIn("decision=off-default", off.stdout)
        self.run_cli("set", "looper", "on")
        self.assertEqual(self.run_cli("check", "looper").returncode, 0)

    def test_an_unknown_engine_or_verb_is_not_0_or_10(self):
        self.assertEqual(self.run_cli("check", "bogus").returncode, 2)
        self.assertEqual(self.run_cli("nonsense").returncode, 2)

    def test_show_and_units(self):
        out = self.run_cli("show").stdout
        self.assertIn("sampler=run", out)
        self.assertIn("looper=off-default", out)
        self.assertEqual(self.run_cli("units", "looper").stdout.split(), ["mpe-sooperlooper", "mpe-looper-session"])

    def test_apply_argv_is_one_batched_non_interactive_systemctl(self):
        self.assertEqual(
            sw.apply_argv("looper", False),
            [["sudo", "-n", "systemctl", "stop", "mpe-looper-session.service", "mpe-sooperlooper.service"]],
        )
        self.assertEqual(sw.apply_argv("sampler", True, "restart")[0][:4], ["sudo", "-n", "systemctl", "restart"])


# --- the rule that nothing else decides -----------------------------------------

SCANNED = [*REPO.glob("scripts/**/*"), *REPO.glob("patch_browser/**/*"), *REPO.glob("config/*.service")]
SOURCES = sorted(p for p in SCANNED if p.is_file() and p.suffix in (".py", ".sh", ".service", ""))


def code_lines(path: Path) -> list[str]:
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError):
        return []
    return [line for line in lines if not line.lstrip().startswith("#")]


def files_matching(pattern: str) -> set[str]:
    rx = re.compile(pattern)
    return {p.relative_to(REPO).as_posix() for p in SOURCES if any(rx.search(line) for line in code_lines(p))}


#: Copies the file as device state; it never reads the decision out of it.
STATE_COPIERS = {"scripts/library-snapshot-settings.sh"}


#: Files that may name the published answer: the authority writes it, the shell
#: loop reader reads it, the router wrapper's sibling libs never touch it.
PUBLISHED_READERS = {"patch_browser/engine_switch.py", "scripts/lib/audio-engine.sh"}


class SingleDecisionSite(unittest.TestCase):
    """The authority is the only place a rule lives. Each test names one piece
    of rule logic and refuses it anywhere else, so a second implementation (or
    a parity test between two) cannot come back unnoticed."""

    def test_only_the_authority_names_the_switch_file(self):
        found = files_matching(r"patch_browser_engines_off")
        self.assertEqual(found - STATE_COPIERS, {"patch_browser/engine_switch.py"})

    def test_only_the_authority_tests_the_provisioning_flag(self):
        found = files_matching(r"""(?:["']|\$\{?)MPE_SAMPLER(?![A-Za-z0-9_])""")
        self.assertEqual(found, {"patch_browser/engine_switch.py"})

    def test_only_the_authority_and_the_loop_reader_name_the_published_file(self):
        self.assertEqual(files_matching(r"engines\.state|MPE_ENGINES_STATE_FILE"), PUBLISHED_READERS)

    def test_nothing_else_spells_the_decision_words_or_the_choice_grammar(self):
        """`off-owner`, `off-unprovisioned`, a default of on or off, and the
        `on|off` line grammar are rules. The loop reader sees only `off-*`."""
        found = files_matching(r"off-owner|off-unprovisioned|choice=(?:on|off)|engine_switch\.(?:DEFAULTS|RULES)|sw\.(?:DEFAULTS|RULES)")
        self.assertEqual(found, {"patch_browser/engine_switch.py"})

    def test_the_guard_refuses_a_second_decision_site(self):
        """Mutation: each planted rule is caught by the scan above."""
        planted = {
            "bash default": 'case "$name" in sampler) choice=on ;; looper) choice=off ;; esac',
            "bash provisioning": 'sampler="${MPE_SAMPLER:-0}"',
            "bash file": 'f="$HOME/.patch_browser_engines_off"',
            "python decision": 'if choice == "off-owner": pass',
        }
        patterns = (r"patch_browser_engines_off", r"""(?:["']|\$\{?)MPE_SAMPLER(?![A-Za-z0-9_])""",
                    r"off-owner|off-unprovisioned|choice=(?:on|off)|engine_switch\.(?:DEFAULTS|RULES)|sw\.(?:DEFAULTS|RULES)")
        for label, line in planted.items():
            self.assertTrue(any(re.search(p, line) for p in patterns), label)

    def test_the_scan_finds_what_it_should_find(self):
        """Positive control: a scan that finds nothing would pass everything above."""
        self.assertIn("scripts/lib/audio-engine.sh", files_matching(r"engines\.state"))
        self.assertIn("patch_browser/engine_switch.py", files_matching(r"patch_browser_engines_off"))


# --- the published answer ---------------------------------------------------------

def bash_off(engine: str, state: Path) -> bool:
    script = f'source "{REPO}/scripts/lib/audio-engine.sh"; mpe_engine_off {engine}'
    run_env = {"PATH": os.environ["PATH"], "MPE_ENGINES_STATE_FILE": str(state)}
    return subprocess.run(["bash", "-c", script], env=run_env, capture_output=True, timeout=30).returncode == 0


class PublishedAnswer(unittest.TestCase):
    """The authority publishes; the shell loop reader only reads."""

    def setUp(self):
        self.dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.owner = self.dir / "engines"
        self.state = self.dir / "run" / "engines.state"

    def test_publish_writes_one_resolved_decision_per_engine(self):
        sw.set_off("looper", True, self.owner)
        env_file = self.dir / "mpe.env"
        env_file.write_text("MPE_SAMPLER=1\n")
        self.assertTrue(sw.publish(self.state, self.owner, {"MPE_APPLIANCE_ENV_FILE": str(env_file)}))
        self.assertEqual(self.state.read_text().split(), ["sampler=run", "looper=off-owner"])
        env_file.write_text("")
        self.assertTrue(sw.publish(self.state, self.owner, {"MPE_APPLIANCE_ENV_FILE": str(env_file)}))
        self.assertEqual(self.state.read_text().split(), ["sampler=off-unprovisioned", "looper=off-owner"])

    def test_a_callers_own_sampler_flag_is_never_published(self):
        env_file = self.dir / "mpe.env"
        env_file.write_text("")
        self.assertTrue(sw.publish(self.state, self.owner,
                                   {"MPE_SAMPLER": "1", "MPE_APPLIANCE_ENV_FILE": str(env_file)}))
        self.assertIn("sampler=off-unprovisioned", self.state.read_text())

    def test_a_caller_that_redirects_the_inputs_but_not_the_output_publishes_nothing(self):
        env = {"MPE_ENGINES_OFF_FILE": str(self.owner), "MPE_RUN_DIR": ""}
        with mock.patch.object(sw, "resolve_published_file", return_value=self.state):
            self.assertFalse(sw.publish(None, None, env))
        self.assertFalse(self.state.exists())

    def test_a_default_off_is_not_an_owner_off(self):
        D = sw.Decision
        self.assertIs(sw.decide("looper", self.owner, {}), D.OFF_DEFAULT)
        sw.set_off("looper", True, self.owner)
        self.assertIs(sw.decide("looper", self.owner, {}), D.OFF_OWNER)
        self.assertEqual(sw.describe("looper", self.owner, {})["reason"], "switched off by owner")

    def test_an_unreadable_owner_file_is_unknown_not_default(self):
        self.owner.write_text("looper=off\n")
        self.owner.chmod(0)
        try:
            if os.access(self.owner, os.R_OK):
                self.skipTest("running as a user that ignores file modes")
            self.assertEqual(sw.describe("looper", self.owner, {})["source"], "unknown")
        finally:
            self.owner.chmod(0o644)

    def test_the_publish_verb_writes_the_authoritys_answer(self):
        env = {"PATH": os.environ["PATH"], "MPE_ENGINES_OFF_FILE": str(self.owner),
               "MPE_ENGINES_STATE_FILE": str(self.state)}
        r = subprocess.run([sys.executable, "-I", str(REPO / "patch_browser" / "engine_switch.py"), "publish"],
                           env=env, capture_output=True, timeout=30)
        self.assertEqual(r.returncode, 0)
        self.assertIn("looper=off-default", self.state.read_text())

    def test_setting_the_owner_choice_publishes(self):
        with mock.patch.object(sw, "OFF_FILE", self.owner), mock.patch.dict(
                os.environ, {"MPE_ENGINES_STATE_FILE": str(self.state)}):
            sw.set_off("looper", False)
            self.assertIn("looper=run", self.state.read_text())
            sw.set_off("looper", True)
            self.assertIn("looper=off-owner", self.state.read_text())

    def test_asking_the_command_line_publishes(self):
        env = {"PATH": os.environ["PATH"], "MPE_ENGINES_OFF_FILE": str(self.owner),
               "MPE_ENGINES_STATE_FILE": str(self.state), "MPE_SAMPLER": "1"}
        subprocess.run([sys.executable, "-I", str(REPO / "patch_browser" / "engine_switch.py"), "check", "looper"],
                       env=env, capture_output=True, timeout=30)
        self.assertIn("looper=off-default", self.state.read_text())
        self.assertIn("sampler=off-unprovisioned", self.state.read_text(), "the caller's MPE_SAMPLER is not the appliance's")

    def test_an_unwritable_place_is_false_not_an_exception(self):
        blocker = self.dir / "file"
        blocker.write_text("x")
        self.assertFalse(sw.publish(blocker / "engines.state", self.owner, {}))

    def test_the_shell_reader_reports_what_was_published_and_nothing_else(self):
        self.state.parent.mkdir()
        for content, looper, sampler in (
            ("sampler=run\nlooper=off-owner\n", True, False),
            ("sampler=off-unprovisioned\nlooper=run\n", False, True),
            ("sampler=run\nlooper=run\n", False, False),
            ("looper=off-owner", True, False),
        ):
            self.state.write_text(content)
            self.assertEqual(bash_off("looper", self.state), looper, content)
            self.assertEqual(bash_off("sampler", self.state), sampler, content)

    def test_absent_unreadable_or_odd_published_state_is_fail_open(self):
        self.assertFalse(bash_off("looper", self.state), "absent")
        self.state.parent.mkdir()
        self.state.write_text("looper=off-owner\n")
        self.state.chmod(0)
        try:
            self.assertFalse(bash_off("looper", self.state), "unreadable")
        finally:
            self.state.chmod(0o600)
        self.state.unlink()
        self.state.mkdir()
        self.assertFalse(bash_off("looper", self.state), "a directory")
        self.state.rmdir()
        for junk in ("looper=maybe\n", "looper=off\n", "bogus\n", "looper=\n", "\xff\n"):
            self.state.write_text(junk, errors="surrogateescape")
            self.assertFalse(bash_off("looper", self.state), junk)

    def test_the_shell_reader_applies_no_rule_of_its_own(self):
        """The owner's file says off and nothing was published: the loop reader
        does not go and look, it fails open."""
        self.owner.write_text("looper=off\n")
        run_env = {"PATH": os.environ["PATH"], "MPE_ENGINES_OFF_FILE": str(self.owner),
                   "MPE_ENGINES_STATE_FILE": str(self.state), "MPE_SAMPLER": ""}
        script = f'source "{REPO}/scripts/lib/audio-engine.sh"; mpe_engine_off looper && echo off || echo run'
        out = subprocess.run(["bash", "-c", script], env=run_env, capture_output=True, text=True, timeout=30)
        self.assertEqual(out.stdout.strip(), "run")

    def test_the_shell_reader_forks_nothing(self):
        text = (REPO / "scripts" / "lib" / "audio-engine.sh").read_text()
        body = text.split("mpe_engine_off() {", 1)[1].split("\n}\n", 1)[0]
        for fork in ("$(", "`", "| grep", "| tr", "grep ", "cat ", "sed ", "awk ", "cut "):
            self.assertNotIn(fork, body)

    def test_the_unreadable_owner_file_leaves_the_engine_on(self):
        self.owner.write_bytes(b"looper=off\n")
        self.owner.chmod(0)
        try:
            if os.access(self.owner, os.R_OK):
                self.skipTest("root reads everything")
            self.assertEqual(sw.owner_choice("looper", self.owner), "on")
            self.assertIs(sw.decide("looper", self.owner, {}), D.RUN)
        finally:
            self.owner.chmod(0o600)
        self.owner.unlink()
        self.assertEqual(sw.owner_choice("looper", self.owner), "off", "absent is the default, not a failure")

    def test_a_file_with_bad_encoding_leaves_the_engine_on_too(self):
        self.owner.write_bytes(b"\xff\xfelooper=off\n")
        self.assertEqual(sw.owner_choice("looper", self.owner), "on")


# --- the gate is fail-open ---------------------------------------------------------

GATE = REPO / "scripts" / "engine-gate.sh"


class FailOpenGate(unittest.TestCase):
    """Exit 1 only on a positive off answer. Everything else starts the unit."""

    def setUp(self):
        self.dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.file = self.dir / "engines"

    def gate(self, engine="looper", *, path=None, gate=GATE, **env):
        run_env = {"PATH": os.environ["PATH"], "MPE_ENGINES_OFF_FILE": str(self.file), "MPE_SAMPLER": "1", **env}
        if path is not None:
            run_env["PATH"] = path
        return subprocess.run(["bash", str(gate), engine], env=run_env, capture_output=True, text=True, timeout=30)

    def copy_gate(self, switch_source):
        """A copy of the repo layout with the authority replaced."""
        root = self.dir / "repo"
        (root / "scripts").mkdir(parents=True, exist_ok=True)
        (root / "patch_browser").mkdir(exist_ok=True)
        (root / "scripts" / "engine-gate.sh").write_text(GATE.read_text())
        (root / "patch_browser" / "engine_switch.py").write_text(switch_source)
        return root / "scripts" / "engine-gate.sh"

    def test_positive_off_skips_with_exit_1(self):
        sw.set_off("looper", True, self.file)
        p = self.gate("looper")
        self.assertEqual(p.returncode, 1)
        self.assertIn("not starting", p.stdout)

    def test_on_runs(self):
        sw.set_off("looper", False, self.file)
        self.assertEqual(self.gate("looper").returncode, 0)

    def test_garbage_file_falls_back_to_the_defaults_and_still_decides(self):
        self.file.write_bytes(b"\xff\x00looper=\n=\n")
        self.assertEqual(self.gate("sampler").returncode, 0)

    def test_an_authority_that_raises_starts_the_unit(self):
        for body in ("raise SystemExit(3)\n", "raise RuntimeError('boom')\n", "import sys; sys.exit(255)\n",
                     "this is not python\n"):
            p = self.gate("looper", gate=self.copy_gate(body))
            self.assertEqual(p.returncode, 0, body)
            self.assertIn("fail-open", p.stdout, body)

    def test_off_without_the_off_marker_is_not_a_skip(self):
        """rc 10 alone is not enough: the answer must say it is off."""
        p = self.gate("looper", gate=self.copy_gate("import sys; print('garbled'); sys.exit(10)\n"))
        self.assertEqual(p.returncode, 0)

    def test_a_hung_authority_times_out_and_starts_the_unit(self):
        if not subprocess.run(["which", "timeout"], capture_output=True).returncode == 0:
            self.skipTest("no timeout(1)")
        shim = self.dir / "bin"
        shim.mkdir()
        real = subprocess.run(["which", "timeout"], capture_output=True, text=True).stdout.strip()
        (shim / "timeout").write_text(f'#!/bin/sh\nshift\nexec {real} 0.3 "$@"\n')
        (shim / "timeout").chmod(0o755)
        gate = self.copy_gate("import time; time.sleep(30)\n")
        p = self.gate("looper", gate=gate, path=f"{shim}:{os.environ['PATH']}")
        self.assertEqual(p.returncode, 0)

    def test_no_python_on_the_path_starts_the_unit(self):
        bin_dir = self.dir / "bin"
        bin_dir.mkdir()
        for tool in ("bash", "dirname", "readlink", "timeout", "cat"):
            found = subprocess.run(["which", tool], capture_output=True, text=True).stdout.strip()
            if found:
                (bin_dir / tool).symlink_to(found)
        p = self.gate("looper", path=str(bin_dir))
        self.assertEqual(p.returncode, 0)
        self.assertIn("fail-open", p.stdout)

    def test_broken_libraries_cannot_stop_it(self):
        """The old gate sourced paths.sh and audio-engine.sh; any error there skipped the unit."""
        text = GATE.read_text()
        self.assertNotIn("source ", text)
        self.assertNotIn("set -e", text)

    def test_never_exits_255_or_anything_but_0_or_1(self):
        for engine in ("looper", "sampler", "bogus", ""):
            self.assertIn(self.gate(engine).returncode, (0, 1), engine)
        self.assertEqual(self.gate("bogus").returncode, 0, "an unknown engine is a failure to decide")
        self.assertEqual(self.gate("looper", gate=self.dir / "absent.sh").returncode, 127,
                         "control: a missing script is what systemd would report as 203")

    def test_with_nothing_on_the_path_at_all_the_gate_still_starts_the_unit(self):
        """No dirname, readlink, timeout or python: every failure inside the
        gate is a failure to decide, never a skip."""
        p = subprocess.run(["/bin/bash", str(GATE), "looper"], env={"PATH": ""}, capture_output=True,
                           text=True, timeout=30)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("fail-open", p.stdout)

    def test_the_unit_files_still_name_the_gate_so_a_missing_one_warns(self):
        text = (REPO / "scripts" / "install-units.sh").read_text()
        self.assertIn("Exec\\(Condition\\|", text)


class WatchdogNamedOnce(unittest.TestCase):
    def test_the_cli_and_the_teardown_agree_with_the_authority(self):
        from patch_browser import calibration_teardown as ct

        out = subprocess.run(["python3", "-I", str(REPO / "patch_browser" / "engine_switch.py"), "watchdog-unit"],
                             capture_output=True, text=True, timeout=30).stdout.strip()
        self.assertEqual(out, sw.WATCHDOG_UNIT)
        self.assertEqual(ct.WATCHDOG_UNIT, sw.WATCHDOG_UNIT)

    def test_no_installer_spells_the_watchdog_unit(self):
        for rel in ("scripts/install-units.sh", "scripts/lib/mpe-services.sh"):
            text = "\n".join(l for l in (REPO / rel).read_text().splitlines() if not l.lstrip().startswith("#"))
            self.assertNotIn("sl-watchdog", text, rel)


class OwnerFileWrites(unittest.TestCase):
    def setUp(self):
        self.dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.owner = self.dir / "owner"

    def test_an_unreadable_owner_file_is_not_rewritten_from_nothing(self):
        self.owner.write_text("looper=on\nsampler=off\n")
        self.owner.chmod(0)
        self.addCleanup(self.owner.chmod, 0o644)
        if os.access(self.owner, os.R_OK):
            self.skipTest("running as a user that ignores file modes")
        with self.assertRaises(OSError):
            sw.set_off("looper", True, self.owner)
        self.owner.chmod(0o644)
        self.assertEqual(self.owner.read_text(), "looper=on\nsampler=off\n")

    def test_the_written_file_is_world_readable(self):
        sw.set_off("looper", False, self.owner)
        self.assertEqual(self.owner.stat().st_mode & 0o777, 0o644)

    def test_a_failed_publish_is_reported_not_silent(self):
        env = {"MPE_ENGINES_OFF_FILE": str(self.owner), "MPE_ENGINES_STATE_FILE": "/proc/nope/engines.state",
               "PATH": os.environ["PATH"]}
        r = subprocess.run(["python3", "-I", str(REPO / "patch_browser" / "engine_switch.py"), "set", "looper", "on"],
                           env=env, capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, sw.EXIT_ERROR)
        self.assertIn("could not be written", r.stderr)
        self.assertEqual(self.owner.read_text(), "looper=on\n", "the choice itself is still saved")

    def test_the_gate_path_says_so_when_it_cannot_publish(self):
        env = {"MPE_ENGINES_OFF_FILE": str(self.owner), "MPE_ENGINES_STATE_FILE": "/proc/nope/engines.state",
               "PATH": os.environ["PATH"]}
        r = subprocess.run(["python3", "-I", str(REPO / "patch_browser" / "engine_switch.py"), "check", "looper"],
                           env=env, capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, sw.EXIT_OFF, "the answer is still given")
        self.assertIn("published answer not written", r.stderr)

    def test_set_off_returns_whether_it_published(self):
        with mock.patch.object(sw, "OFF_FILE", self.owner), mock.patch.object(sw, "publish", return_value=False):
            self.assertFalse(sw.set_off("looper", True))
        self.assertTrue(sw.set_off("looper", True, self.owner))


class OneShotNamesTheReason(unittest.TestCase):
    def say(self, engine: str, sampler_env: str) -> str:
        d = Path(self.enterContext(tempfile.TemporaryDirectory()))
        env = {"PATH": os.environ["PATH"], "MPE_ENGINES_OFF_FILE": str(d / "o"), "MPE_ENGINES_STATE_FILE": str(d / "p"),
               "MPE_APPLIANCE_ENV_FILE": str(d / "none"), "MPE_SAMPLER": sampler_env}
        (d / "o").write_text("looper=off\n")
        return subprocess.run(["bash", "-c", f'source "{REPO}/scripts/lib/measure-env.sh"; '
                               f'mpe_measure_require_engine {engine}'], env=env, capture_output=True,
                              text=True, timeout=30).stderr

    def test_unprovisioned_is_not_called_switched_off(self):
        err = self.say("sampler", "")
        self.assertIn("not provisioned", err)
        self.assertNotIn("switched off", err)

    def test_owner_off_says_how_to_switch_on(self):
        err = self.say("looper", "1")
        self.assertIn("switched off", err)
        self.assertIn("mpe looper on", err)


class ProvisioningDoesNotDependOnTheCallersShell(unittest.TestCase):
    """/etc/mpe/mpe.env has no `export` lines: systemd loads it, a sourcing shell
    does not pass it on. The authority reads it itself."""

    def run_cli(self, env_file_text: str | None, *args: str, **env):
        d = Path(self.enterContext(tempfile.TemporaryDirectory()))
        clean = {"PATH": os.environ["PATH"], "MPE_ENGINES_OFF_FILE": str(d / "owner"),
                 "MPE_ENGINES_STATE_FILE": str(d / "published"), **env}
        if env_file_text is not None:
            (d / "mpe.env").write_text(env_file_text)
            clean["MPE_APPLIANCE_ENV_FILE"] = str(d / "mpe.env")
        else:
            clean["MPE_APPLIANCE_ENV_FILE"] = str(d / "absent.env")
        return subprocess.run(["python3", "-I", str(REPO / "patch_browser" / "engine_switch.py"), *args],
                              env=clean, capture_output=True, text=True, timeout=30), d

    def test_a_clean_environment_and_an_env_file_saying_sampler_1_is_run(self):
        r, d = self.run_cli("MPE_SAMPLER=1\n", "check", "sampler")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(r.stdout.startswith("engine=sampler decision=run"), r.stdout)
        self.assertIn("sampler=run", (d / "published").read_text())

    def test_without_the_file_or_the_key_it_is_unprovisioned(self):
        for text in (None, "MPE_PI_USER=pi\n", "MPE_SAMPLER=0\n"):
            r, _ = self.run_cli(text, "check", "sampler")
            self.assertEqual(r.returncode, 10, text)
            self.assertIn("off-unprovisioned", r.stdout)

    def test_the_process_environment_overrides_the_file(self):
        r, _ = self.run_cli("MPE_SAMPLER=0\n", "check", "sampler", MPE_SAMPLER="1")
        self.assertEqual(r.returncode, 0)

    def test_provisioned_verb_agrees(self):
        self.assertEqual(self.run_cli("MPE_SAMPLER=1\n", "provisioned", "sampler")[0].returncode, 0)
        self.assertEqual(self.run_cli("", "provisioned", "sampler")[0].returncode, 10)


class OneShotReaderFailOpen(unittest.TestCase):
    """`mpe_engine_switched_off` (deploy, restart, bootstrap, smoke, measurement,
    mpe-cli) is fail-open like the unit gate: only the authority's positive
    off answer (exit 10) is "off"."""

    def setUp(self):
        self.dir = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def reader(self, switch_source: str | None) -> bool:
        root = self.dir / "repo"
        (root / "scripts" / "lib").mkdir(parents=True, exist_ok=True)
        (root / "patch_browser").mkdir(exist_ok=True)
        lib = root / "scripts" / "lib" / "engine-switch-check.sh"
        lib.write_text((REPO / "scripts" / "lib" / "engine-switch-check.sh").read_text())
        authority = root / "patch_browser" / "engine_switch.py"
        authority.unlink(missing_ok=True)
        if switch_source is not None:
            authority.write_text(switch_source)
        p = subprocess.run(["bash", "-c", f'source "{lib}"; mpe_engine_switched_off looper'],
                           env={"PATH": os.environ["PATH"]}, capture_output=True, timeout=30)
        return p.returncode == 0

    def test_only_exit_10_is_off(self):
        self.assertTrue(self.reader("import sys; sys.exit(10)\n"))

    def test_on_is_not_off(self):
        self.assertFalse(self.reader("import sys; sys.exit(0)\n"))

    def test_a_missing_authority_is_not_off(self):
        self.assertFalse(self.reader(None))

    def test_any_other_failure_is_not_off(self):
        for body in ("import sys; sys.exit(2)\n", "import sys; sys.exit(1)\n", "import sys; sys.exit(255)\n",
                     "raise RuntimeError('boom')\n", "this is not python\n"):
            self.assertFalse(self.reader(body), body)

    def test_the_real_authority_says_off_when_the_owner_did(self):
        off = self.dir / "engines"
        off.write_text("looper=off\n")
        script = f'source "{REPO}/scripts/lib/engine-switch-check.sh"; mpe_engine_switched_off looper'
        env = {"PATH": os.environ["PATH"], "MPE_ENGINES_OFF_FILE": str(off),
               "MPE_ENGINES_STATE_FILE": str(self.dir / "published")}
        self.assertEqual(subprocess.run(["bash", "-c", script], env=env, timeout=30).returncode, 0)
        off.write_text("looper=on\n")
        self.assertEqual(subprocess.run(["bash", "-c", script], env=env, timeout=30).returncode, 1)

    def test_unprovisioned_is_asked_of_the_authority_too(self):
        run = lambda sampler: subprocess.run(
            ["bash", "-c", f'source "{REPO}/scripts/lib/engine-switch-check.sh"; mpe_engine_unprovisioned sampler'],
            env={"PATH": os.environ["PATH"], "MPE_SAMPLER": sampler}, timeout=30).returncode
        self.assertEqual(run(""), 0)
        self.assertEqual(run("1"), 1)


class ConsumersAskTheAuthority(unittest.TestCase):
    """Positive control for the scan, and the consumers that must be in it."""

    def test_the_known_consumers_are_found(self):
        asks = files_matching(r"mpe_engine_off|mpe_engine_switched_off|engine_switch")
        for known in ("scripts/surge-watchdog.sh", "patch_browser/calibration_teardown.py",
                      "scripts/restart-bench.sh", "scripts/restart-looper-session.sh",
                      "scripts/looper-deploy.sh", "scripts/sooperlooper/restart-sooperlooper.sh",
                      "scripts/lib/measure-env.sh", "patch_browser/engine_slots.py"):
            self.assertIn(known, asks)

    def test_a_measurement_that_needs_the_looper_stops_when_it_is_off(self):
        off = Path(self.enterContext(tempfile.TemporaryDirectory())) / "engines"
        script = (f'source "{REPO}/scripts/lib/audio-engine.sh"; source "{REPO}/scripts/lib/measure-env.sh"; '
                  "mpe_measure_require_engine looper")
        for content, rc in (("looper=off\n", 1), ("looper=on\n", 0)):
            off.write_text(content)
            p = subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=30,
                               env={"PATH": os.environ["PATH"], "MPE_ENGINES_OFF_FILE": str(off)})
            self.assertEqual(p.returncode, rc, p.stderr)
            if rc:
                self.assertIn("switched off", p.stderr)


class UnitsCarryTheGate(unittest.TestCase):
    def gate_line(self, engine):
        return f"ExecCondition=@MPE_MODULE_REPO@/scripts/engine-gate.sh {engine}"

    def test_every_engine_unit_carries_exactly_its_gate_and_no_other_unit_does(self):
        gated = set()
        for engine, units in sw.UNITS.items():
            for unit in units:
                text = (REPO / "config" / f"{unit}.service").read_text()
                self.assertEqual(re.findall(r"^ExecCondition=.*$", text, re.M), [self.gate_line(engine)], unit)
                gated.add(unit)
        for path in sorted((REPO / "config").glob("*.service")):
            if path.stem not in gated:
                self.assertNotIn("engine-gate.sh", path.read_text(), f"{path.name} is not an engine unit")

    def test_the_watchdog_is_not_gated(self):
        text = (REPO / "config" / "sl-watchdog.service").read_text()
        self.assertNotIn("ExecCondition", text)
        self.assertNotIn("sl-watchdog", {u for units in sw.UNITS.values() for u in units})

    def test_the_lint_script_mirrors_it(self):
        self.assertIn("engine-gate.sh", (REPO / "scripts" / "lint-systemd-units.sh").read_text())


class DeployedVersionReadsTheAuthority(unittest.TestCase):
    """An engine the owner switched off is not a mismatch (it printed `(not active)` and rc=1)."""

    def setUp(self):
        self.dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        repo = self.dir / "repo"
        (repo / "patch_browser").mkdir(parents=True)
        (repo / "patch_browser" / "engine_switch.py").write_text(
            (REPO / "patch_browser" / "engine_switch.py").read_text())
        for cmd in (["init", "-q"], ["add", "-A"], ["-c", "user.name=t", "-c", "user.email=t@t", "commit",
                                                    "-q", "-m", "x"]):
            subprocess.run(["git", "-C", str(repo), *cmd], check=True, capture_output=True)
        self.repo = repo
        self.bin = self.dir / "bin"
        self.bin.mkdir()
        (self.bin / "systemctl").write_text(
            '#!/bin/sh\ncase "$1" in is-active) echo inactive; exit 3;; show) echo "";; esac\nexit 0\n')
        (self.bin / "systemctl").chmod(0o755)
        self.file = self.dir / "engines"

    def run_script(self, content, sampler="1"):
        self.file.write_text(content)
        env = {"PATH": f"{self.bin}:{os.environ['PATH']}", "MPE_MODULE_REPO": str(self.repo),
               "MPE_ENGINES_OFF_FILE": str(self.file), "MPE_SAMPLER": sampler,
               "MPE_UNITS": "mpe-sooperlooper mpe-looper-session mpe-sampler"}
        return subprocess.run(["bash", str(REPO / "scripts" / "deployed-version.sh")], env=env,
                              capture_output=True, text=True, timeout=30)

    def test_units_of_an_off_engine_read_off_by_owner_and_are_not_a_mismatch(self):
        p = self.run_script("looper=off\nsampler=on\n")
        self.assertIn("(switched off by owner)", p.stdout)
        self.assertEqual(p.stdout.count("(switched off by owner)"), 2, "engine and session")
        self.assertIn("(not active)", p.stdout, "the sampler is on but inactive: that IS a mismatch")
        self.assertEqual(p.returncode, 1)

    def test_a_unit_without_the_sampler_reads_not_provisioned_not_off_by_owner(self):
        p = self.run_script("looper=on\nsampler=on\n", sampler="")
        self.assertIn("(not provisioned on this unit)", p.stdout)
        self.assertEqual(p.stdout.count("(not provisioned on this unit)"), 1)
        self.assertNotIn("(switched off by owner)", p.stdout)

    def test_everything_off_is_clean(self):
        p = self.run_script("looper=off\nsampler=off\n")
        self.assertEqual(p.stdout.count("(switched off by owner)"), 3)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)

    def test_an_engine_that_should_run_and_does_not_still_fails(self):
        p = self.run_script("looper=on\nsampler=on\n")
        self.assertEqual(p.returncode, 1)
        self.assertNotIn("(switched off by owner)", p.stdout)


class DeployedVersionImageMode(unittest.TestCase):
    """No git checkout but an installed release.json: report the release, and
    judge staleness against boot time (it printed an empty commit before)."""

    def setUp(self):
        self.dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.tree = self.dir / "opt" / "mpe" / "MPE-Module"
        (self.tree / "scripts" / "lib").mkdir(parents=True)
        for rel in ("scripts/deployed-version.sh", "scripts/lib/units-health.sh",
                    "scripts/lib/engine-switch-check.sh"):
            (self.tree / rel).write_text((REPO / rel).read_text())
        (self.tree / "patch_browser").mkdir()
        (self.tree / "patch_browser" / "engine_switch.py").write_text(
            (REPO / "patch_browser" / "engine_switch.py").read_text())
        self.release = self.dir / "release.json"
        self.release.write_text('{"version": "2026.12.1", "build": "b42"}\n')
        self.bin = self.dir / "bin"
        self.bin.mkdir()
        self.stat = self.dir / "stat"
        self.stat.write_text("cpu  1 2 3\nbtime 1800000000\n")  # 2027-01-15

    def _systemctl(self, inactive=(), started="Mon 2027-02-01 10:00:00 UTC"):
        cases = " ".join(inactive) or "__none__"
        (self.bin / "systemctl").write_text(
            "#!/bin/sh\n"
            f'case "$1" in is-active) case "$2" in {cases.replace(" ", "|")}) echo inactive; exit 3;; '
            '*) echo active;; esac;;\n'
            f'show) echo "{started}";; esac\nexit 0\n')
        (self.bin / "systemctl").chmod(0o755)

    def run_script(self, units="mpe-jackd surge-xt-cli"):
        env = {"PATH": f"{self.bin}:{os.environ['PATH']}", "MPE_MODULE_REPO": str(self.tree),
               "MPE_RELEASE_JSON": str(self.release), "MPE_PROC_STAT": str(self.stat),
               "MPE_ENGINES_OFF_FILE": str(self.dir / "engines"), "MPE_UNITS": units,
               "HOME": str(self.dir)}
        return subprocess.run(["bash", str(self.tree / "scripts" / "deployed-version.sh")], env=env,
                              capture_output=True, text=True, timeout=30)

    def test_a_release_with_every_unit_current_is_ok(self):
        self._systemctl()
        p = self.run_script()
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn("version: 2026.12.1", p.stdout)
        self.assertIn("build:   b42", p.stdout)
        self.assertNotIn("commit:", p.stdout)
        self.assertEqual(p.stdout.count(" current"), 2, p.stdout)
        self.assertIn("OK — every unit is running release 2026.12.1.", p.stdout)

    def test_a_unit_that_should_run_and_does_not_fails(self):
        self._systemctl(inactive=("surge-xt-cli",))
        p = self.run_script()
        self.assertEqual(p.returncode, 1)
        self.assertIn("(not active)", p.stdout)

    def test_boot_time_is_the_reference(self):
        self._systemctl(started="Mon 2026-01-05 10:00:00 UTC")  # before the fake boot
        p = self.run_script()
        self.assertEqual(p.returncode, 1, p.stdout)
        self.assertEqual(p.stdout.count("STALE"), 2)

    def test_an_engine_switched_off_is_not_a_mismatch(self):
        (self.dir / "engines").write_text("looper=off\nsampler=off\n")
        self._systemctl(inactive=("mpe-sooperlooper",))
        p = self.run_script(units="mpe-jackd mpe-sooperlooper")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn("(switched off by owner)", p.stdout)

    def test_a_git_checkout_ignores_release_json(self):
        self._systemctl()
        subprocess.run(["git", "init", "-q", str(self.tree)], check=True)
        subprocess.run(["git", "-C", str(self.tree), "-c", "user.name=t", "-c", "user.email=t@t",
                        "commit", "-q", "--allow-empty", "-m", "x"], check=True)
        p = self.run_script()
        self.assertIn("commit:", p.stdout)
        self.assertNotIn("version:", p.stdout)
