"""The sampler's catalog: the same surface the browser asks the Surge scanner.

Folders, in order: Favourites, All presets, then one per installed SoundFont.
Every folder is one flat list, sectioned by instrument (`sectioned_entries`,
the favourites layout). Rows are Surge-shaped item dicts (`sampler_items`); a
folder lists *views* of them whose category is that folder, as the favourites
category does for Surge.

State lives in its own files, never Surge's:
    favourites         ~/.patch_browser_sampler_favorites.json  (FavoritesIndex, via the mixin)
    Set instrument     ~/.patch_browser_sampler_metadata.json   (a PatchMetadataIndex, user rows only)

Scanning reads only each font's preset header and happens on a background
thread (`scan_background`); the browser never walks the disk in a frame.
"""

from __future__ import annotations

import os
import threading
from pathlib import Path

from patch_browser import engine_slots
from patch_browser.catalog_favorites import CatalogFavoritesMixin
from patch_browser.favorites_index import FavoritesIndex
from patch_browser.patch_identity import build_folder_tree
from patch_browser.patch_metadata import PatchMetadataIndex, load_metadata_file
from patch_browser.sampler_items import parse_key, preset_item
from patch_browser.soundfont_presets import Preset, instrument_for, read_presets

FAVORITES_LABEL = "Favourites"
ALL_LABEL = "All presets"


def default_favorites_path() -> Path:
    env = os.environ.get("MPE_SAMPLER_FAVORITES_FILE", "").strip()
    return Path(env).expanduser() if env else Path.home() / ".patch_browser_sampler_favorites.json"


def default_metadata_path() -> Path:
    env = os.environ.get("MPE_SAMPLER_METADATA_FILE", "").strip()
    return Path(env).expanduser() if env else Path.home() / ".patch_browser_sampler_metadata.json"


class SamplerMetadataIndex(PatchMetadataIndex):
    """User instrument rows only. With no row, the instrument is the preset's own,
    decided once at the scan (`note_own`, from `preset_item`'s `instrument_for`),
    not the Surge name-and-folder heuristic `enrich_patch` would otherwise apply.
    `instruments_for_patch` is the one place the choice is made: the scan asks it
    too."""

    def reload(self) -> None:
        self._baseline = {}
        self._user = {}
        self._own: dict[str, str] = {}
        if self.user_path.exists():
            self._user = load_metadata_file(self.user_path)

    def note_own(self, item: dict) -> None:
        """Keep the instrument a preset's item was built with (its own)."""
        self._own[item["stable_key"]] = item["instrument_primary"]

    def instruments_for_patch(self, patch: dict) -> list[str]:
        key = patch.get("stable_key")
        return [self.user_instrument(key) or self._own.get(key, "other")]


class SoundfontCatalog(CatalogFavoritesMixin):
    def __init__(self, roots=None, favorites_path: Path | None = None, metadata_path: Path | None = None):
        #: () -> [(root label, directory)]; called on the scan thread.
        self._roots = roots or engine_slots.soundfont_roots
        self.patches: dict[str, list[dict]] = {}
        self.patches_by_stable_key: dict[str, dict] = {}
        self.folder_tree: dict[str, dict] = {}
        self.metadata_index = SamplerMetadataIndex(user_path=metadata_path or default_metadata_path())
        self.favorites_index = FavoritesIndex(favorites_path or default_favorites_path())
        self._legacy_alias: dict[str, str] = {}
        self._repeated_names: frozenset[str] = frozenset()
        self._font_names: dict[str, str] = {}
        self._by_preset: dict[tuple[str, int, int], dict] = {}
        self.scan_complete = threading.Event()
        self.scan_lock = threading.Lock()
        self.scan_thread: threading.Thread | None = None

    # ------------------------------------------------------------- scanning

    def favorites_label(self) -> str:
        return FAVORITES_LABEL

    def invalidate_favorite_cache(self) -> None:
        """Also carry a Set instrument (made on the canonical row) into the folder
        and All presets views, which are copies: the chips and the sections of
        every list then agree without a rescan."""
        with self.scan_lock:
            for rows in self.patches.values():
                for row in rows:
                    source = self.patches_by_stable_key.get(row.get("stable_key"))
                    if source is not None:
                        for key in ("instrument_primary", "instruments"):
                            if key in source:
                                row[key] = source[key]
        super().invalidate_favorite_cache()

    def _fonts(self) -> list[tuple[str, Path, str, tuple[Preset, ...]]]:
        found, seen = [], set()
        for label, directory in self._roots():
            for font in engine_slots.list_soundfonts([directory]):
                real = font.resolve()
                presets = read_presets(font)
                if real in seen or not presets:
                    continue
                seen.add(real)
                found.append((label, font, font.relative_to(directory).as_posix(), presets))
        return found

    def scan(self) -> dict[str, list[dict]]:
        by_key: dict[str, dict] = {}
        by_font: dict[str, list[dict]] = {}
        font_names: dict[str, str] = {}
        fonts_of_name: dict[str, set[str]] = {}
        self.metadata_index.reload()
        for root, font, relpath, presets in self._fonts():
            name = engine_slots.soundfont_display_name(font)
            if name in by_font:  # two files, one display name: tell them apart
                name = relpath
            rows = []
            for preset in presets:
                item = preset_item(font=font, root=root, font_relpath=relpath, category=name,
                                   preset=preset, font_presets=presets)
                # `preset_item` filed it by its own program; a Set instrument row overrides that.
                self.metadata_index.note_own(item)
                item["instrument_primary"] = self.metadata_index.instruments_for_patch(item)[0]
                by_key[item["stable_key"]] = item
                rows.append(item)
                fonts_of_name.setdefault(preset.name.casefold(), set()).add(str(font))
            by_font[name] = rows
            font_names[str(font)] = name
        everything = sorted(by_key.values(), key=lambda p: (p["name"].casefold(), p["path"], p["bank"], p["program"]))
        folders = {
            ALL_LABEL: [dict(p, category=ALL_LABEL) for p in everything],
            **{
                name: [dict(p, category=name) for p in sorted(rows, key=lambda p: (p["name"].casefold(), p["bank"], p["program"]))]
                for name, rows in by_font.items()
            },
        }
        with self.scan_lock:
            self.patches_by_stable_key = by_key
            self._font_names = font_names
            self._by_preset = {
                (str(Path(i["path"]).resolve()), i["bank"], i["program"]): i for i in by_key.values()
            }
            self._repeated_names = frozenset(n for n, fonts in fonts_of_name.items() if len(fonts) > 1)
            self.patches = {self.favorites_label(): self._favorite_rows(by_key), **folders}
            self.folder_tree = self._tree_with_favorite_folders(build_folder_tree(self.patches))
        return self.patches

    def scan_patches_background(self) -> None:
        def worker() -> None:
            try:
                self.scan()
            except Exception as exc:  # a bad font must not leave the tab empty-handed
                print(f"Error during SoundFont scan: {exc}")
            self.scan_complete.set()

        self.scan_complete.clear()
        self.scan_thread = threading.Thread(target=worker, daemon=True, name="SoundfontCatalog")
        self.scan_thread.start()

    def wait_for_scan(self, timeout=None) -> bool:
        return self.scan_complete.wait(timeout=timeout)

    # -------------------------------------------------------------- queries

    def get_categories(self) -> list[str]:
        with self.scan_lock:
            return list(self.patches)

    def get_patches_in_category(self, category: str) -> list[dict]:
        with self.scan_lock:
            return list(self.patches.get(category, []))

    def _node(self, category: str, inner: tuple[str, ...]) -> dict | None:
        with self.scan_lock:
            node = self.folder_tree.get(category)
            for segment in inner:
                node = (node or {}).get("children", {}).get(segment)
            return node

    def get_subfolders(self, category: str, inner_segments: tuple[str, ...] = ()) -> list[str]:
        node = self._node(category, inner_segments)
        return sorted((node or {}).get("children", {}), key=str.casefold)

    def get_patches_in_folder(self, category: str, inner_segments: tuple[str, ...] = ()) -> list[dict]:
        node = self._node(category, inner_segments)
        return list((node or {}).get("patches", []))

    def get_patch_by_stable_key(self, stable_key: str) -> dict | None:
        with self.scan_lock:
            return self.patches_by_stable_key.get(stable_key)

    def font_for_key(self, stable_key: str) -> Path | None:
        """The font file a preset's `stable_key` names, on this machine's roots; None
        when the key is not a sampler key or no root holds that font."""
        from patch_browser.sampler_items import parse_key

        parsed = parse_key(stable_key)
        if parsed is None:
            return None
        label, relpath, _bank, _program = parsed
        for root_label, directory in self._roots():
            if root_label == label:
                path = Path(directory) / relpath
                if path.is_file():
                    return path
        return None

    def item_for(self, font: Path, bank: int, program: int) -> dict | None:
        """A preset's row in its font's folder (None until scanned, or when the
        font is not listed)."""
        with self.scan_lock:
            item = self._by_preset.get((str(Path(font).resolve()), bank, program))
        return None if item is None else dict(item, category=self._font_names.get(item["path"], item["category"]))

    def get_patch_by_path(self, path) -> dict | None:
        return None  # a font path names many presets; the key is the identity

    def row_subtitle(self, patch: dict) -> str:
        """The font's name, only on a row whose preset name repeats across fonts."""
        if str(patch.get("name", "")).casefold() in self._repeated_names:
            return self._font_names.get(str(patch.get("path")), "")
        return ""

    def _favorite_view(self, key: str, entry: dict, source: dict | None) -> dict:
        view = super()._favorite_view(key, entry, source)
        parsed = parse_key(key) if source is None else None
        if parsed:
            _root, relpath, bank, program = parsed
            view["name"] = f"{Path(relpath).stem} {bank}:{program}"
        return view

