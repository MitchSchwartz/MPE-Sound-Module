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
        self.assertIs(sw.decide("looper", absent, env), D.OFF_OWNER)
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
        self.path.write_bytes(b"bogus\nlooper=maybe\nsampler==on\n\xff\xfe\n")
        self.assertEqual(sw.owner_choices(self.path), {})
        self.assertEqual(sw.owner_choice("looper", self.path), "off")

    def test_an_unreadable_file_is_no_choice(self):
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
        self.assertIn("decision=off-owner", off.stdout)
        self.run_cli("set", "looper", "on")
        self.assertEqual(self.run_cli("check", "looper").returncode, 0)

    def test_an_unknown_engine_or_verb_is_not_0_or_10(self):
        self.assertEqual(self.run_cli("check", "bogus").returncode, 2)
        self.assertEqual(self.run_cli("nonsense").returncode, 2)

    def test_show_and_units(self):
        out = self.run_cli("show").stdout
        self.assertIn("sampler=run", out)
        self.assertIn("looper=off-owner", out)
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


class SingleDecisionSite(unittest.TestCase):
    def test_only_the_authority_and_its_shell_reader_name_the_switch_file(self):
        found = files_matching(r"patch_browser_engines_off")
        self.assertEqual(found - STATE_COPIERS,
                         {"patch_browser/engine_switch.py", "scripts/lib/audio-engine.sh"})

    def test_only_the_authority_tests_the_provisioning_flag(self):
        found = files_matching(r"""(?:["']|\$\{?)MPE_SAMPLER(?![A-Za-z0-9_])""")
        readers = {"patch_browser/engine_switch.py", "scripts/lib/audio-engine.sh"}
        self.assertEqual(found, readers | self.TEMPORARY)

    #: Named and temporary: each leaves with the task that migrates it.
    TEMPORARY = {
        "scripts/midi_router.py",
        "scripts/start-sampler.sh",
        "scripts/start-mpe-pressure-remap.sh",
    }

    def test_the_scan_finds_what_it_should_find(self):
        """Positive control: a scan that finds nothing would pass everything above."""
        self.assertIn("scripts/midi_router.py", files_matching(r"""["']MPE_SAMPLER["']"""))
        self.assertIn("patch_browser/engine_switch.py", files_matching(r"patch_browser_engines_off"))


# --- the shell reader answers what the authority answers -------------------------

FILE_CONTENTS = {
    "v2 off": b"sampler=off\nlooper=off\n",
    "v2 on": b"sampler=on\nlooper=on\n",
    "v2 mixed": b"sampler=off\nlooper=on\n",
    "legacy bare names": b"sampler\nlooper\n",
    "legacy sampler only": b"sampler\n",
    "crlf": b"sampler=off\r\nlooper=on\r\n",
    "blank lines": b"\n\nlooper=on\n\n\nsampler=off\n\n",
    "padding": b"  looper = on  \n\tsampler\t=\toff\n",
    "last line wins": b"looper=on\nlooper=off\nsampler=off\nsampler=on\n",
    "garbage": b"bogus\nlooper=maybe\nsampler==off\n#looper=on\n\xff\n",
    "garbage then a valid line": b"looper=maybe\nlooper=on\n",
    "no trailing newline": b"looper=on",
    "bare name no newline": b"sampler",
    "empty": b"",
}
ENVS = {"provisioned": {"MPE_SAMPLER": "1"}, "unprovisioned": {}, "zero": {"MPE_SAMPLER": "0"}, "blank": {"MPE_SAMPLER": " "}}


def bash_off(engine: str, path: Path, env: dict[str, str]) -> bool:
    script = f'source "{REPO}/scripts/lib/audio-engine.sh"; mpe_engine_off {engine}'
    run_env = {"PATH": os.environ["PATH"], "MPE_ENGINES_OFF_FILE": str(path), **env}
    return subprocess.run(["bash", "-c", script], env=run_env, capture_output=True, timeout=30).returncode == 0


class ShellReaderParity(unittest.TestCase):
    def setUp(self):
        self.dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = self.dir / "engines"

    def agree(self, label, env):
        for engine in sw.ENGINES:
            wanted = sw.decide(engine, self.path, env) is not D.RUN
            self.assertEqual(bash_off(engine, self.path, env), wanted, f"{label} / {engine} / {env}")

    def test_every_file_content_and_provisioning_agrees(self):
        for label, content in FILE_CONTENTS.items():
            self.path.write_bytes(content)
            for env in ENVS.values():
                self.agree(label, env)

    def test_an_absent_file_agrees(self):
        for env in ENVS.values():
            self.agree("absent", env)

    def test_an_unreadable_file_agrees(self):
        self.path.write_bytes(b"sampler=off\nlooper=on\n")
        self.path.chmod(0)
        try:
            for env in ENVS.values():
                self.agree("unreadable", env)
        finally:
            self.path.chmod(0o600)

    def test_a_directory_in_the_files_place_agrees(self):
        self.path.mkdir()
        self.agree("directory", {"MPE_SAMPLER": "1"})

    def test_an_unknown_engine_is_not_off_in_the_shell(self):
        self.assertFalse(bash_off("bogus", self.path, {}))

    def test_a_root_unit_reads_the_appliance_users_file_not_its_own_home(self):
        home = self.dir / "appliance"
        home.mkdir()
        (home / ".patch_browser_engines_off").write_text("looper=on\n")
        env = {"PATH": os.environ["PATH"], "HOME": str(self.dir / "root"), "MPE_HOME": str(home)}
        script = f'source "{REPO}/scripts/lib/audio-engine.sh"; mpe_engine_off looper && echo off || echo on'
        out = subprocess.run(["bash", "-c", script], env=env, capture_output=True, text=True, timeout=30)
        self.assertEqual(out.stdout.strip(), "on")

    def test_the_shell_reader_forks_nothing(self):
        text = (REPO / "scripts" / "lib" / "audio-engine.sh").read_text()
        body = text.split("mpe_engine_off() {", 1)[1].split("\n}\n", 1)[0]
        for fork in ("$(", "`", "| grep", "| tr", "grep ", "cat ", "sed ", "awk ", "cut "):
            self.assertNotIn(fork, body)
