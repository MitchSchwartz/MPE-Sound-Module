"""paths.sh respects MPE_ENV_FILE for hermetic subprocess tests."""

from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests.hermetic_env import hermetic_env_skip_system, hermetic_env_with_profile

REPO_ROOT = Path(__file__).resolve().parents[1]
PATHS_SH = REPO_ROOT / "scripts" / "lib" / "paths.sh"


class MpeEnvFileTests(unittest.TestCase):
    def _profile_from_paths(self, env: dict[str, str]) -> str:
        body = f"""
source {PATHS_SH}
printf '%s' "${{MPE_AUDIO_PROFILE:-}}"
"""
        result = subprocess.run(
            ["bash", "-c", body],
            capture_output=True,
            text=True,
            env=env,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def test_empty_mpe_env_file_uses_process_env(self) -> None:
        env = os.environ.copy()
        env.update(hermetic_env_skip_system())
        env["MPE_AUDIO_PROFILE"] = "usb-host"
        self.assertEqual(self._profile_from_paths(env), "usb-host")

    def test_mpe_env_file_overrides_process_env(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env = os.environ.copy()
            env["MPE_AUDIO_PROFILE"] = "standalone"
            env.update(hermetic_env_with_profile(Path(tmp), "usb-host-session"))
            self.assertEqual(self._profile_from_paths(env), "usb-host-session")

    @mock.patch.dict(
        os.environ,
        {"MPE_ENV_FILE": "", "MPE_AUDIO_PROFILE": "usb-host"},
        clear=False,
    )
    def test_profile_env_path_none_when_hermetic(self) -> None:
        from patch_browser import audio_profile

        self.assertIsNone(audio_profile.profile_env_path())
        self.assertEqual(audio_profile.current_profile(), "usb-host")



class RuntimeLogsAndStateLeaveTheHomeDir(unittest.TestCase):
    """Logs moved from $HOME to /run/mpe/log; persistent non-setting state goes to
    MPE_STATE_DIR, never the code tree (read-only in an image)."""

    def _paths(self, extra: dict[str, str]) -> dict[str, str]:
        body = f"""
source {PATHS_SH}
printf 'LOG_FILE=%s\\nMPE_LOG_DIR=%s\\nMPE_STATE_DIR=%s\\n' "$LOG_FILE" "$MPE_LOG_DIR" "$MPE_STATE_DIR"
"""
        env = {k: v for k, v in os.environ.items()
               if k not in ("MPE_SURGE_LOG", "MPE_LOG_DIR", "MPE_RUN_DIR", "MPE_STATE_DIR")}
        env.update(hermetic_env_skip_system())
        env.update(extra)
        out = subprocess.run(["bash", "-c", body], capture_output=True, text=True, env=env, check=True)
        return dict(line.split("=", 1) for line in out.stdout.splitlines())

    def test_defaults_are_run_dir_and_state_dir(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            got = self._paths({"HOME": tmp})
        self.assertEqual(got["MPE_LOG_DIR"], "/run/mpe/log")
        self.assertEqual(got["LOG_FILE"], "/run/mpe/log/surge-cli.log")
        self.assertEqual(got["MPE_STATE_DIR"], f"{tmp}/.mpe/state")
        self.assertFalse(got["MPE_STATE_DIR"].startswith(str(REPO_ROOT)))

    def test_run_dir_and_overrides_are_followed(self) -> None:
        got = self._paths({"MPE_RUN_DIR": "/x/run"})
        self.assertEqual(got["LOG_FILE"], "/x/run/log/surge-cli.log")
        got = self._paths({"MPE_SURGE_LOG": "/y/s.log", "MPE_LOG_DIR": "/z"})
        self.assertEqual(got["LOG_FILE"], "/y/s.log")
        self.assertEqual(got["MPE_LOG_DIR"], "/z")

    def test_prepare_log_creates_the_dir_or_falls_back(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            body = f"""
source {PATHS_SH}
mpe_prepare_log "{tmp}/run/log/a.log"; echo
mkdir -p "{tmp}/ro"; chmod 555 "{tmp}/ro"
mpe_prepare_log "{tmp}/ro/log/b.log"; echo
"""
            env = dict(os.environ, TMPDIR=f"{tmp}/t", **hermetic_env_skip_system())
            out = subprocess.run(["bash", "-c", body], capture_output=True, text=True, env=env)
            os.chmod(f"{tmp}/ro", 0o755)
            lines = out.stdout.splitlines()
            self.assertEqual(lines[0], f"{tmp}/run/log/a.log")
            self.assertTrue(Path(f"{tmp}/run/log").is_dir())
            if os.geteuid() != 0:  # root writes anywhere; the fallback is for the user units
                self.assertEqual(lines[1], f"{tmp}/t/mpe/log/b.log")
                self.assertIn("not writable", out.stderr)

    def test_surge_monitor_reads_where_start_surge_cli_writes(self) -> None:
        from patch_browser.surge_monitor import default_surge_log

        with mock.patch.dict(os.environ, {"MPE_RUN_DIR": "/x/run"}, clear=False):
            os.environ.pop("MPE_LOG_DIR", None)
            self.assertEqual(str(default_surge_log()), self._paths({"MPE_RUN_DIR": "/x/run"})["LOG_FILE"])


if __name__ == "__main__":
    unittest.main()
