"""Test path setup — bench modules use bare imports (apc_grid, sl_loop_states)."""

from __future__ import annotations

import sys
from pathlib import Path

_SOOPERLOOPER = Path(__file__).resolve().parents[1] / "scripts" / "sooperlooper"
if str(_SOOPERLOOPER) not in sys.path:
    sys.path.insert(0, str(_SOOPERLOOPER))

# The owner's engine switch lives in the real home directory. A suite must not
# read it: point it at a path that does not exist, so tests see the defaults
# unless they set their own file.
import os  # noqa: E402
import tempfile  # noqa: E402

os.environ.setdefault(
    "MPE_ENGINES_OFF_FILE", os.path.join(tempfile.mkdtemp(prefix="mpe-engines-"), "engines")
)
