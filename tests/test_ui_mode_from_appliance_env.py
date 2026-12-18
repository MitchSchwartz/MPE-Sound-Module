"""The UI unit choice reads /etc/mpe/mpe.env when MPE_UI_MODE is not in the
environment: sudo, ssh and the dev-mode deploy do not carry the units'
EnvironmentFile, and a touch unit got the OLED browser (2026-12-17)."""

from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
LIB = REPO / "scripts" / "lib" / "mpe-services.sh"


def unit(env_file: Path | None, **env: str) -> str:
    base = {k: v for k, v in os.environ.items() if k != "MPE_UI_MODE"}
    base["MPE_APPLIANCE_ENV"] = str(env_file) if env_file else "/nonexistent/mpe.env"
    base.update(env)
    return subprocess.run(["bash", "-c", f'source "{LIB}"; mpe_patch_browser_unit'],
                          capture_output=True, text=True, check=True, env=base).stdout.strip()


class UiModeFromApplianceEnv(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.env_file = Path(tmp.name) / "mpe.env"

    def test_unset_reads_touch_from_the_appliance_file(self) -> None:
        self.env_file.write_text('MPE_AUDIO_PROFILE=standalone\nMPE_UI_MODE="touch"\n')
        self.assertEqual(unit(self.env_file), "touch-patch-browser.service")

    def test_the_environment_wins_over_the_file(self) -> None:
        self.env_file.write_text('MPE_UI_MODE="touch"\n')
        self.assertEqual(unit(self.env_file, MPE_UI_MODE="oled"), "patch-browser.service")

    def test_no_setting_anywhere_stays_oled(self) -> None:
        self.assertEqual(unit(None), "patch-browser.service")
        self.env_file.write_text("MPE_AUDIO_PROFILE=standalone\n")
        self.assertEqual(unit(self.env_file), "patch-browser.service")


if __name__ == "__main__":
    unittest.main()
