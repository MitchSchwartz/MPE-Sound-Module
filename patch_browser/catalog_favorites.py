"""The favourites logic every catalog shares: the index of pointers, the views
of the source rows, and the sections they are listed under.

PatchScanner (Surge) and SoundfontCatalog (the sampler) both mix this in, each
with its own `FavoritesIndex` file. The mixin needs the host to provide:

    favorites_index, metadata_index        the pointer file and the user instruments
    patches, patches_by_stable_key,        the library rows, filed by category and by key
    folder_tree, scan_lock
    get_patch_by_path / _by_stable_key     lookups the host already has
    favorites_label()                      the label of the virtual favourites category

and may override `_favorite_source` (Surge maps its legacy version-1 copies onto
the entry; a catalog with no legacy keeps the default).

A favorite is a pointer (favorites_index). Its row in the favorites category
is a *view* of the source patch: a copy of the source's dict that keeps the
source's stable_key and path, so loading it and every per-patch setting read
and write go to the source with no special case, and that carries the
favorites label and the entry's folder as its category and inner segments.
Views are never put in patches_by_path or patches_by_stable_key.
"""

from __future__ import annotations

from pathlib import Path

from patch_browser.favorites_index import DEFAULT_FAVORITES_FOLDER
from patch_browser.favorites_sections import OTHER_GROUP, favorite_group, favorite_row_key
from patch_browser.patch_identity import build_folder_tree


class CatalogFavoritesMixin:
    """Favourites for a catalog. See the module docstring for the host contract."""

    _legacy_alias: dict[str, str]

    def favorites_label(self) -> str:
        raise NotImplementedError

    def _favorite_source(
        self, key: str, entry: dict, patches_by_key: dict[str, dict], alias: dict[str, str]
    ) -> dict | None:
        """The library row a favourite points at, or None when it is missing."""
        return patches_by_key.get(key)

    def _stable_key_for_path(self, patch_path: str | Path | None) -> str | None:
        if not patch_path:
            return None
        entry = self.get_patch_by_path(patch_path)
        if entry and entry.get("stable_key"):
            return str(entry["stable_key"])
        return None

    def favorite_stable_key_for_patch(self, patch: dict | None) -> str | None:
        """The key a patch dict (library row or favorites view) is favorited under."""
        if not patch:
            return None
        stable_key = patch.get("stable_key")
        if not stable_key:
            stable_key = self._stable_key_for_path(patch.get("path"))
        if not stable_key:
            return None
        return self._legacy_alias.get(str(stable_key), str(stable_key))

    def _favorite_view(self, key: str, entry: dict, source: dict | None) -> dict:
        segments = tuple(part for part in str(entry.get("folder") or "").split("/") if part)
        label = self.favorites_label()
        if source is not None:
            view = dict(source)
            view["missing"] = False
        else:
            root, _sep, rest = key.partition(":")
            view = {
                "name": Path(rest or key).name,
                "path": "",
                "relative_path": "",
                "patch_root": root,
                "stable_key": key,
                "instrument_primary": "other",
                "missing": True,
            }
        view["category"] = label
        view["folder_segments"] = segments
        view["inner_segments"] = segments
        view["favorite_view"] = True
        return view

    def _favorite_rows(self, patches_by_key: dict[str, dict]) -> list[dict]:
        """Views for every index entry: ordered ones first, then A-Z by name.

        `alias` maps a key the library shows a favourite under back to the entry's
        (see `_favorite_source`); it is how heart, remove and move find the entry.
        """
        rows: list[tuple[tuple, dict]] = []
        alias: dict[str, str] = {}
        for key, entry in self.favorites_index.entries.items():
            source = self._favorite_source(key, entry, patches_by_key, alias)
            view = self._favorite_view(key, entry, source)
            order = entry.get("order")
            has_order = isinstance(order, int) and not isinstance(order, bool)
            rows.append(((0, order, "", key) if has_order else (1, 0, view["name"].casefold(), key), view))
        rows.sort(key=lambda item: item[0])
        self._legacy_alias = alias
        return [view for _sort, view in rows]

    def _tree_with_favorite_folders(self, tree: dict[str, dict]) -> dict[str, dict]:
        """Folders created in the index show even while they hold no favorite."""
        label = self.favorites_label()
        for folder in self.favorites_index.folders:
            node = tree.setdefault(label, {"patches": [], "children": {}})
            for segment in (part for part in folder.split("/") if part):
                node = node["children"].setdefault(segment, {"patches": [], "children": {}})
        return tree

    def invalidate_favorite_cache(self) -> None:
        """Re-read what the favorites views copy from their sources (an instrument
        set on a patch, say). Any favorites change or rescan lands here."""
        self.rescan_favorites_category()

    def favorite_sections(self, patches: list[dict]) -> dict[str, str]:
        """Section group for each favorites row, keyed by its stable_key.

        The group is ``favorite_group``'s decision; this method only gathers its
        inputs, all dict lookups.
        """
        out: dict[str, str] = {}
        for patch in patches:
            key = favorite_row_key(patch)
            if patch.get("missing"):
                out[key] = OTHER_GROUP
                continue
            source = self.get_patch_by_stable_key(key) or patch
            out[key] = favorite_group(
                user_instrument=self.metadata_index.user_instrument(key),
                primary=source.get("instrument_primary"),
            )
        return out

    def is_patch_in_favorites(self, patch) -> bool:
        """True when the patch is in the favorites index. A dict lookup, safe to call
        per visible row per frame."""
        if not patch:
            return False
        key = self.favorite_stable_key_for_patch(patch)
        return bool(key) and self.favorites_index.is_favorited(key)

    def rescan_favorites_category(self) -> list[dict]:
        """Rebuild the favorites category from the index. No disk, no library scan."""
        with self.scan_lock:
            rows = self._favorite_rows(self.patches_by_stable_key)
            rest = {k: v for k, v in self.patches.items() if k != self.favorites_label()}
            self.patches = {self.favorites_label(): rows, **rest}
            self.folder_tree = self._tree_with_favorite_folders(build_folder_tree(self.patches))
        return rows

    def _source_exists(self, patch: dict, key: str) -> bool:
        if key in self.patches_by_stable_key:
            return True
        path = patch.get("path")
        return bool(path) and Path(path).exists()

    def add_patch_to_favorites(
        self,
        patch: dict,
        *,
        folder: str = DEFAULT_FAVORITES_FOLDER,
        save_and_rescan: bool = True,
    ) -> bool:
        """Add one index entry for the patch. Nothing is copied."""
        if not patch or patch.get("missing"):
            return False
        stable_key = self.favorite_stable_key_for_patch(patch)
        if not stable_key:
            print(f"Error: cannot resolve stable_key for {patch.get('name')}")
            return False
        if not self._source_exists(patch, stable_key):
            print(f"Error: Source patch not found: {patch.get('path')}")
            return False
        if self.favorites_index.is_favorited(stable_key):
            print(f"Patch already in favorites index: {stable_key}")
            return False
        self.favorites_index.add(stable_key, folder=folder.strip())
        if save_and_rescan:
            self.favorites_index.save()
            self.invalidate_favorite_cache()
        return True

    def remove_patch_from_favorites(self, patch) -> bool:
        """Drop the index entry. The patch file is never touched."""
        stable_key = self.favorite_stable_key_for_patch(patch)
        if not stable_key or not self.favorites_index.is_favorited(stable_key):
            return False
        self.favorites_index.remove(stable_key)
        self.favorites_index.save()
        self.invalidate_favorite_cache()
        return True

    def move_patch_to_favorites_folder(self, patch: dict, folder: str) -> bool:
        """Change which favorites folder the entry is listed in."""
        stable_key = self.favorite_stable_key_for_patch(patch)
        if not stable_key or not self.favorites_index.move(stable_key, folder):
            return False
        self.favorites_index.save()
        self.invalidate_favorite_cache()
        return True

    def add_patches_to_favorites(
        self,
        patches: list[dict],
        *,
        folder: str = DEFAULT_FAVORITES_FOLDER,
    ) -> tuple[int, int]:
        """Bulk add. Returns (added, skipped). Only the index file is backed up first."""
        if patches:
            from patch_browser.favorites_backup import snapshot_index

            snapshot_index(self.favorites_index.path, label="pre-bulk-add")
        added = 0
        skipped = 0
        for patch in patches:
            if self.add_patch_to_favorites(patch, folder=folder, save_and_rescan=False):
                added += 1
            else:
                skipped += 1
        if added:
            self.favorites_index.save()
            self.invalidate_favorite_cache()
        return added, skipped

    def remove_patches_from_favorites_bulk(self, patches: list[dict]) -> int:
        """Remove many index entries; rebuild once at the end."""
        removed = 0
        for patch in patches:
            stable_key = self.favorite_stable_key_for_patch(patch)
            if stable_key and self.favorites_index.remove(stable_key) is not None:
                removed += 1
        if removed:
            self.favorites_index.save()
            self.invalidate_favorite_cache()
        return removed
