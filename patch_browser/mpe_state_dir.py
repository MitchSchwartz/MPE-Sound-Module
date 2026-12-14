"""Persistent appliance state that is not a user setting -- mirrors ``MPE_STATE_DIR`` in paths.sh.

Never the code tree: in an image the code is read-only and replaced on update,
and anything written beside it would vanish with the next one. Default
``~/.mpe/state``; ``MPE_STATE_DIR`` overrides.
"""

from __future__ import annotations

import os
from pathlib import Path


def state_dir() -> Path:
    configured = os.environ.get("MPE_STATE_DIR", "").strip()
    if configured:
        return Path(configured).expanduser()
    return Path.home() / ".mpe" / "state"
