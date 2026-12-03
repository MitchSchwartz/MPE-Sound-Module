"""A sampler preset as the browser sees it: its key and its item dict.

The browser lists patch dicts. A SoundFont preset is one too, in the same shape
a Surge patch has, so the navigator, the favourites, the instrument chips and
the per-row code never learn which engine a row belongs to:

    name, path (the font file), category, inner_segments, stable_key,
    instrument_primary, plus what only the sampler needs: bank, program, engine.

The key is ``sf:<root>/<font relpath>@<bank>:<program>``. Surge keys are
``<root>:<relpath>`` where the root is one of `patch_identity.PATCH_ROOT_LABELS`;
``sf`` is not one of them, so a sampler key can never be read as a Surge patch
(its sidecar stores, its favourites) and a Surge key is never read as a preset
(`is_sampler_key`). Pure: nothing here touches the disk.
"""

from __future__ import annotations

from pathlib import Path

from patch_browser import engine_switch
from patch_browser.soundfont_presets import Preset, instrument_for

KEY_PREFIX = "sf:"
ENGINE = engine_switch.ENGINE_SAMPLER


def preset_key(root: str, font_relpath: str, bank: int, program: int) -> str:
    return f"{KEY_PREFIX}{root}/{font_relpath}@{bank}:{program}"


def is_sampler_key(key: str | None) -> bool:
    return bool(key) and str(key).startswith(KEY_PREFIX)


def parse_key(key: str) -> tuple[str, str, int, int] | None:
    """(root, font relpath, bank, program), or None when this is not a sampler key."""
    if not is_sampler_key(key):
        return None
    body, sep, tail = str(key)[len(KEY_PREFIX):].rpartition("@")
    root, slash, relpath = body.partition("/")
    try:
        bank, program = (int(n) for n in tail.split(":"))
    except ValueError:
        return None
    if not (sep and slash and root and relpath):
        return None
    return root, relpath, bank, program


def preset_item(
    *,
    font: Path,
    root: str,
    font_relpath: str,
    category: str,
    preset: Preset,
    font_presets: tuple[Preset, ...],
) -> dict:
    """The item dict for one preset. `category` is the folder it is listed in
    (the font's display name for the item itself; the catalog's views override it)."""
    return {
        "name": preset.name,
        "path": str(font),
        "category": category,
        "inner_segments": (),
        "folder_segments": (),
        "relative_path": font_relpath,
        "patch_root": root,
        "stable_key": preset_key(root, font_relpath, preset.bank, preset.program),
        "instrument_primary": instrument_for(preset, font_presets),
        "bank": preset.bank,
        "program": preset.program,
        "engine": ENGINE,
    }


def is_sampler_item(item: dict | None) -> bool:
    return bool(item) and item.get("engine") == ENGINE


SOUNDFONT_SUFFIXES = (".sf2", ".sf3")


def not_for_surge(patch_path=None, stable_key=None, item: dict | None = None) -> bool:
    """True for anything that is a SoundFont preset, not a Surge patch: the
    backstop at Surge's two doors (the browser's activate and the loader)."""
    if is_sampler_item(item) or is_sampler_key(stable_key or (item or {}).get("stable_key")):
        return True
    return str(patch_path or (item or {}).get("path") or "").lower().endswith(SOUNDFONT_SUFFIXES)
