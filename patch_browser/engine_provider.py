"""What an instrument engine hands the one browser.

The browser reads almost everything through one catalog object (folders, rows,
favourites, instrument metadata: what `PatchScanner` offers) and activates a row
through one call. An `EngineProvider` bundles those for one engine tab, plus the
few engine-specific answers the navigator needs, so the draw and input code
never asks which engine is up:

    catalog          the scanner-shaped object the navigator lists from
    all_category()   the folder the All button opens, or None for the A-Z list
    sectioned(cat)   whether a folder is listed under instrument headers
    row_subtitle(p)  the small line under a row's name ("" for none)
    flat_patch_list  the A-Z list and its letter index ([] when there is none)
    activate(patch)  what tapping a row does
    current_item()   the row already playing when the tab is first opened
    start_scan()     begin scanning in the background
    status()         a short data string for the engine's state, or None. Data
                     only: nothing draws it (the panel always shows its normal
                     layout; loading feedback is the loader toast's job)

SurgeProvider is an adapter over what the browser already had: the scanner and
the browser's own Surge load. SamplerProvider lists a `SoundfontCatalog` and
selects through the browser's sampler load. A third engine is a new file with
the same shape. Each engine's `NavSession` (nav_session.py) holds where you are.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, Protocol

from patch_browser import engine_slots, engine_switch
from patch_browser.all_patches_index import build_flat_patch_list
from patch_browser.patch_scanner import favorites_folder_matches
from patch_browser.soundfont_catalog import ALL_LABEL


class EngineProvider(Protocol):
    engine: str
    catalog: Any

    def all_category(self) -> str | None: ...
    def sectioned(self, category: str) -> bool: ...
    def row_subtitle(self, patch: dict) -> str: ...
    def flat_patch_list(self) -> tuple[list[dict], dict[str, int]]: ...
    def activate(self, patch: dict) -> bool: ...
    def current_item(self) -> dict | None: ...
    def start_scan(self) -> None: ...
    def status(self) -> str | None: ...


class SurgeProvider:
    engine = "surge"

    def __init__(self, scanner, activate: Callable[[dict], bool]) -> None:
        self.catalog = scanner
        self._activate = activate

    def all_category(self) -> str | None:
        return None  # Surge's All is the A-Z list

    def sectioned(self, category: str) -> bool:
        return favorites_folder_matches(category)  # only the favourites folder

    def row_subtitle(self, patch: dict) -> str:
        return ""

    def flat_patch_list(self) -> tuple[list[dict], dict[str, int]]:
        return build_flat_patch_list(self.catalog)

    def activate(self, patch: dict) -> bool:
        return self._activate(patch)

    def current_item(self) -> dict | None:
        return None  # the boot restore seeds Surge's session

    def start_scan(self) -> None:
        self.catalog.scan_patches_background()

    def status(self) -> str | None:
        return None


class SamplerProvider:
    engine = "sampler"

    def __init__(self, catalog, activate: Callable[[dict], bool]) -> None:
        self.catalog = catalog
        self._activate = activate

    def all_category(self) -> str | None:
        return ALL_LABEL

    def sectioned(self, category: str) -> bool:
        return True  # every folder is flat, under instrument headers

    def row_subtitle(self, patch: dict) -> str:
        return self.catalog.row_subtitle(patch)

    def flat_patch_list(self) -> tuple[list[dict], dict[str, int]]:
        return [], {}  # its All is the "All presets" folder, not an A-Z list

    def activate(self, patch: dict) -> bool:
        return self._activate(patch)

    def current_item(self) -> dict | None:
        """The preset the engine is playing, as its row in the font's folder."""
        sf = engine_slots.effective_soundfont()
        if sf.preset is None:
            return None
        return self.catalog.item_for(Path(sf.path), sf.preset.bank, sf.preset.program)

    def start_scan(self) -> None:
        self.catalog.scan_patches_background()

    def status(self) -> str | None:
        return "Sampler is off" if engine_switch.is_off(engine_switch.ENGINE_SAMPLER) else None
