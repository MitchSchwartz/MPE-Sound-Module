"""Patch scanning and favorites helpers (no GPIO / OLED dependencies)."""

from __future__ import annotations

import json
import os
import threading
from dataclasses import dataclass, field
from pathlib import Path

from patch_browser.patch_normalization import log_missing_normalization_summary
from patch_browser.patch_sidecar_migrate import migrate_loader_sidecars
from patch_browser.patch_identity import (
    build_folder_tree,
    category_and_inner_segments,
    make_patch_entry,
    patch_root_label,
    stable_key_for_relative_path,
)
from patch_browser.catalog_favorites import CatalogFavoritesMixin
from patch_browser.patch_metadata import PatchMetadataIndex
from patch_browser.favorites_index import (
    DEFAULT_FAVORITES_FOLDER,
    FavoritesIndex,
    is_legacy_liked_folder,
)


@dataclass
class ScannerConfig:
    favorites_name: str = field(
        default_factory=lambda: os.environ.get("MPE_FAVORITES_NAME", "!Quick Access")
    )


SCANNER_CONFIG = ScannerConfig()
FAVORITES_NAME = SCANNER_CONFIG.favorites_name
LAST_PATCH_FILE = Path.home() / ".patch_browser_last_patch.json"


def _is_readable_dir(path: Path) -> bool:
    """Probe a candidate directory without raising.

    Path.is_dir() propagates PermissionError when a parent is unreadable, so a
    plain `if candidate.is_dir()` crashes for any user who cannot traverse the
    path — which is every user except the appliance owner. Probing for a
    directory must treat "cannot tell" as "not there"; only the owner ever saw
    this work.
    """
    try:
        return path.is_dir()
    except OSError:
        return False


def resolve_user_patches_dir() -> Path:
    """User patch library — env override, then Documents (PC), then Linux Surge default."""
    surge_docs = os.environ.get("MPE_SURGE_DOCS", "").strip()
    if surge_docs:
        candidate = Path(surge_docs) / "Patches"
        if _is_readable_dir(candidate):
            return candidate

    documents = Path.home() / "Documents" / "Surge XT" / "Patches"
    if _is_readable_dir(documents):
        return documents

    linux_default = Path.home() / ".Surge Synth Team" / "Surge XT" / "Patches"
    return linux_default


def resolve_surge_resources_dir(home: Path | None = None) -> Path:
    """Surge's data dir, as scripts/lib/paths.sh resolves it: ``MPE_SURGE_RESOURCES``,
    else ``$MPE_SURGE_ROOT/resources/data``, else ``~/surge/resources/data``.
    Honouring MPE_SURGE_ROOT is what lets Surge live outside the home dir
    (``/opt/mpe/surge`` in an image)."""
    resources = os.environ.get("MPE_SURGE_RESOURCES", "").strip()
    if resources:
        return Path(resources)
    root = os.environ.get("MPE_SURGE_ROOT", "").strip()
    base = Path(root) if root else (home or Path.home()) / "surge"
    return base / "resources" / "data"


SURGE_PATCH_DIRS = [
    resolve_surge_resources_dir() / "patches_factory",
    resolve_surge_resources_dir() / "patches_3rdparty",
    resolve_user_patches_dir(),
]


# Folders that are never patch roots. ``appliance-state`` holds device captures,
# whose favorites backups contain hundreds of .fxp copies; ``state`` is where the
# personal repo keeps them now. Neither is ever a library of patches.
NON_PATCH_ASSET_DIRS = frozenset(
    {"patches", "user-data", "binaries", "appliance-state", "state"}
)
# Directory names pruned wherever the scan meets them, in any patch root.
NON_PATCH_DIR_NAMES = frozenset({"appliance-state"})


def resolve_personal_repo(module_repo: Path | None = None) -> Path | None:
    """Sibling MPE-Library / MPE-Personal assets repo, or ``MPE_PERSONAL_REPO`` env."""
    override = os.environ.get("MPE_PERSONAL_REPO", "").strip()
    if override:
        candidate = Path(override)
        return candidate if candidate.is_dir() else None

    root = module_repo or Path(__file__).resolve().parents[1]
    for name in ("MPE-Library", "MPE-Personal", "mpe-assets"):
        candidate = root.parent / name
        if candidate.is_dir():
            return candidate
    return None


def resolve_library_patch_dirs(module_repo: Path | None = None) -> list[Path]:
    """
    Patch scan roots from the private MPE-Library assets repo (PC / backup layout).

    Includes factory, third-party, user Patches, and CC0 collection folders under
    ``assets/`` that contain ``.fxp`` files.
    """
    personal = resolve_personal_repo(module_repo)
    if personal is None:
        return []

    assets = personal / "assets"
    if not assets.is_dir():
        return []

    dirs: list[Path] = []
    for rel in (
        "patches/patches_factory",
        "patches/third-party/patches_3rdparty",
        "user-data/Patches",
    ):
        candidate = assets / rel
        if candidate.is_dir():
            dirs.append(candidate)

    skip = set(NON_PATCH_ASSET_DIRS)
    for child in sorted(assets.iterdir()):
        if not child.is_dir() or child.name in skip:
            continue
        if any(child.rglob("*.fxp")):
            dirs.append(child)

    return dirs


def resolve_patch_scan_dirs(module_repo: Path | None = None) -> list[Path]:
    """Library assets repo when present, else live Surge install paths."""
    library_dirs = resolve_library_patch_dirs(module_repo)
    if library_dirs:
        return library_dirs
    return [p for p in SURGE_PATCH_DIRS if p.exists()]


def favorites_display_name(name=None):
    """Browser category label — leading ! sorts first. Idempotent if name already has !."""
    n = name if name is not None else FAVORITES_NAME
    return n if n.startswith("!") else f"!{n}"


def favorites_folder_matches(name):
    """True for the virtual favorites category (the label with its leading !).

    The category is built from the favorites index and has no folder on disk. A
    real folder of the same name under the user patch root is only the place a
    patch saved on a computer lands (``is_import_folder_name``); it is an ordinary
    category, so the two never collide.
    """
    return name.casefold() == favorites_display_name().casefold()


def is_import_folder_name(name):
    """True for the on-disk folder whose patches are favorited on scan (PC workflow)."""
    return name.lstrip("!").casefold() == FAVORITES_NAME.lstrip("!").casefold()


class PatchScanner(CatalogFavoritesMixin):
    """Scans and organizes Surge patches by category."""

    def __init__(self, patch_dirs, last_patch_file=LAST_PATCH_FILE):
        self.patch_dirs = patch_dirs
        self.last_patch_file = last_patch_file
        self.patches = {}
        self.patches_by_stable_key: dict[str, dict] = {}
        self.patches_by_path: dict[str, dict] = {}
        self.folder_tree: dict[str, dict] = {}
        self.metadata_index = PatchMetadataIndex()
        self.favorites_index = FavoritesIndex()
        self._legacy_alias: dict[str, str] = {}
        self._sidecar_loader = None
        self.scan_complete = threading.Event()
        self.scan_lock = threading.Lock()
        self.scan_thread = None

    def scan_patches(self):
        """Scan all patch directories and organize by category."""
        print("Scanning Surge patches...")
        total_patches = 0
        patches_by_key: dict[str, dict] = {}
        patches_by_path: dict[str, dict] = {}
        grouped: dict[str, list[dict]] = {}
        import_candidates: list[dict] = []

        for patch_dir in self.patch_dirs:
            if not patch_dir.exists():
                print(f"Warning: Patch directory not found: {patch_dir}")
                continue

            root_label = patch_root_label(patch_dir)

            for root, _dirs, files in os.walk(patch_dir):
                _dirs[:] = [d for d in _dirs if d not in NON_PATCH_DIR_NAMES]
                folder_rel = Path(root).relative_to(patch_dir)
                category, _inner = category_and_inner_segments(folder_rel)
                import_folder = root_label == "user" and is_import_folder_name(category)
                if import_folder:
                    # Not the virtual category: the label's "!" is what tells them apart.
                    category = category.lstrip("!")

                fxp_files = [f for f in files if f.lower().endswith(".fxp")]
                if not fxp_files:
                    continue

                if category not in grouped:
                    grouped[category] = []

                for fxp_file in fxp_files:
                    patch_path = Path(root) / fxp_file
                    path_key = str(patch_path.resolve())
                    if path_key in patches_by_path:
                        continue

                    patch_name = fxp_file.replace(".fxp", "").replace(".FXP", "")
                    entry = make_patch_entry(
                        name=patch_name,
                        path=patch_path,
                        patch_dir=patch_dir,
                        root_label=root_label,
                        category_override=category,
                    )
                    patches_by_path[path_key] = entry
                    patches_by_key[entry["stable_key"]] = entry
                    grouped[category].append(entry)
                    if import_folder:
                        import_candidates.append(entry)
                    total_patches += 1

        sorted_patches = {
            k: sorted(v, key=lambda x: (x["name"].casefold(), x["path"]))
            for k, v in sorted(grouped.items(), key=lambda item: (item[0], item[0]))
        }

        self.metadata_index.reload()
        self.metadata_index.enrich_all(patches_by_key)
        self._import_favorites_folder(import_candidates)
        fav_rows = self._favorite_rows(patches_by_key)
        sorted_patches = {favorites_display_name(): fav_rows, **sorted_patches}
        folder_tree = self._tree_with_favorite_folders(build_folder_tree(sorted_patches))

        with self.scan_lock:
            self.patches = sorted_patches
            self.patches_by_stable_key = patches_by_key
            self.patches_by_path = patches_by_path
            self.folder_tree = folder_tree

        missing = sum(1 for row in fav_rows if row.get("missing"))
        if missing:
            print(f"Favorites: {missing} point at patches that are not in the library")

        print(f"Found {total_patches} patches in {len(self.patches)} categories")
        cat_names = list(self.patches.keys())
        print(f"First 3 categories: {cat_names[:3]}")
        return self.patches

    def bind_sidecar_loader(self, loader) -> None:
        """Attach loader so post-scan sidecar migration can run."""
        self._sidecar_loader = loader
        for store in (loader.normalization, loader.hold, loader.pressure, loader.fx_store):
            store.set_patch_dirs(self.patch_dirs)

    def scan_patches_background(self):
        """Start background thread to scan patches."""

        def _scan_worker():
            try:
                self.scan_patches()
                all_patches: list[dict] = []
                with self.scan_lock:
                    for patches in self.patches.values():
                        # Favorites rows are views of patches listed elsewhere.
                        all_patches.extend(pt for pt in patches if not pt.get("favorite_view"))
                log_missing_normalization_summary(all_patches)
                if self._sidecar_loader is not None:
                    warnings = migrate_loader_sidecars(
                        self._sidecar_loader,
                        all_patches,
                        self.patch_dirs,
                    )
                    for msg in warnings:
                        print(f"Sidecar migration: {msg}")
                self.scan_complete.set()
                print("Background patch scan complete")
            except Exception as e:
                print(f"Error during background scan: {e}")
                with self.scan_lock:
                    if not self.patches:
                        self.patches = {
                            "Error": [{"name": "Scan failed", "path": "", "category": "Error"}]
                        }
                self.scan_complete.set()

        self.scan_thread = threading.Thread(target=_scan_worker, daemon=True, name="PatchScanner")
        self.scan_thread.start()
        print("Started background patch scanning...")

    def wait_for_scan(self, timeout=None):
        return self.scan_complete.wait(timeout=timeout)

    def quick_scan_category(self, category_path):
        patches = []
        if not category_path.exists():
            return patches

        patch_dir = self._patch_dir_for_path(category_path)
        root_label = patch_root_label(patch_dir) if patch_dir else "user"
        folder_rel = (
            category_path.relative_to(patch_dir)
            if patch_dir is not None
            else Path(category_path.name)
        )
        category_name, _inner = category_and_inner_segments(folder_rel)
        if is_import_folder_name(category_name):
            category_name = category_name.lstrip("!")

        for fxp_file in sorted(category_path.rglob("*.fxp")):
            if NON_PATCH_DIR_NAMES.intersection(fxp_file.relative_to(category_path).parts):
                continue
            patch_name = fxp_file.stem
            if patch_dir is not None:
                entry = make_patch_entry(
                    name=patch_name,
                    path=fxp_file,
                    patch_dir=patch_dir,
                    root_label=root_label,
                    category_override=category_name,
                )
            else:
                entry = {
                    "name": patch_name,
                    "path": str(fxp_file),
                    "category": category_name,
                    "folder_segments": (),
                    "inner_segments": (),
                    "relative_path": fxp_file.name,
                    "patch_root": root_label,
                    "stable_key": stable_key_for_relative_path(
                        root_label, Path(patch_name)
                    ),
                }
            patches.append(entry)

        for patch in patches:
            self.metadata_index.enrich_patch(patch)

        return sorted(patches, key=lambda x: (x["name"].casefold(), x["path"]))

    def save_last_patch(self, category, patch_path):
        try:
            state = {"category": category, "patch_path": str(patch_path)}
            with open(self.last_patch_file, "w") as f:
                json.dump(state, f, indent=2)
        except Exception as e:
            print(f"Warning: Could not save last patch state: {e}")

    def load_last_patch(self):
        if self.last_patch_file.exists():
            try:
                with open(self.last_patch_file, "r") as f:
                    state = json.load(f)
                    patch_path = Path(state["patch_path"])
                    if patch_path.exists():
                        return state
                    print(f"Last patch no longer exists: {patch_path}")
            except Exception as e:
                print(f"Warning: Could not load last patch state: {e}")
        return None

    def get_categories(self):
        with self.scan_lock:
            return list(self.patches.keys())

    def get_patches_in_category(self, category):
        with self.scan_lock:
            return list(self.patches.get(category, []))

    def get_patch_by_stable_key(self, stable_key: str) -> dict | None:
        with self.scan_lock:
            return self.patches_by_stable_key.get(stable_key)

    def get_patch_by_path(self, path: str | Path) -> dict | None:
        with self.scan_lock:
            try:
                return self.patches_by_path.get(str(Path(path).resolve()))
            except OSError:
                return self.patches_by_path.get(str(path))

    def _folder_tree_node(self, category: str, inner_segments: tuple[str, ...] = ()) -> dict | None:
        with self.scan_lock:
            node = self.folder_tree.get(category)
            if node is None:
                return None
            for segment in inner_segments:
                node = node.get("children", {}).get(segment)
                if node is None:
                    return None
            return node

    def get_subfolders(
        self, category: str, inner_segments: tuple[str, ...] = ()
    ) -> list[str]:
        node = self._folder_tree_node(category, inner_segments)
        if not node:
            return []
        subs = sorted(node.get("children", {}).keys(), key=str.casefold)
        if favorites_folder_matches(category):
            subs = [name for name in subs if not is_legacy_liked_folder(name)]
        return subs

    def get_patches_in_folder(
        self, category: str, inner_segments: tuple[str, ...] = ()
    ) -> list[dict]:
        node = self._folder_tree_node(category, inner_segments)
        if not node:
            return []
        return list(node.get("patches", []))

    def _patch_dir_for_path(self, path: Path) -> Path | None:
        try:
            resolved = path.resolve()
        except OSError:
            resolved = path
        for patch_dir in self.patch_dirs:
            if not patch_dir.exists():
                continue
            try:
                resolved.relative_to(patch_dir.resolve())
                return patch_dir
            except ValueError:
                continue
        return None

    # ------------------------------------------------------------- favorites
    #
    # The favourites logic is shared (catalog_favorites). What stays here is
    # Surge's: the label, the version-1 copies, and the PC import folder.

    def favorites_label(self) -> str:
        return favorites_display_name()

    def _favorite_source(self, key, entry, patches_by_key, alias):
        """Until the migration runs, the index is version 1 and the copies still sit
        in the favorites folder with their settings filed under the copy's key. A
        version-1 entry is shown through its copy when the copy is there, so the
        favorite keeps its calibration and its tuned sound; the alias maps the
        copy's key back to the entry for heart, remove and move."""
        source = patches_by_key.get(key)
        if self.favorites_index.legacy:
            copy_key = self._legacy_copy_key(entry)
            if copy_key and copy_key in patches_by_key:
                source = patches_by_key[copy_key]
                alias[copy_key] = key
        return source

    def _legacy_copy_key(self, entry: dict) -> str | None:
        """Version-1 entries name the copy they stand for (``dest_path``). The key of
        that copy, as the scan files it, or None."""
        dest = str(entry.get("dest_path") or "").replace("\\", "/")
        folder = FAVORITES_NAME.lstrip("!")
        marker = f"/{folder}/"
        at = dest.rfind(marker)
        if at < 0 or not dest.lower().endswith(".fxp"):
            return None
        return f"user:{folder}/{dest[at + len(marker):-4]}"

    def _import_favorites_folder(self, candidates: list[dict]) -> int:
        """Favorite, once, each patch found in the favorites folder on disk.

        The PC workflow: a patch saved into that folder from Surge on a computer is a
        user patch and becomes a favorite on the next scan. ``imported`` remembers it,
        so removing the favorite is not undone by the following scan. A legacy index
        is skipped: until the migration runs, that folder still holds the old copies.
        """
        index = self.favorites_index
        if index.legacy or not candidates:
            return 0
        added = 0
        for entry in candidates:
            key = entry["stable_key"]
            if index.was_imported(key):
                continue
            index.mark_imported(key)
            if not index.is_favorited(key):
                index.add(key, folder="/".join(entry.get("inner_segments") or ()))
            added += 1
        if added:
            index.save()
            print(f"Favorited {added} patch(es) saved into the {FAVORITES_NAME.lstrip('!')} folder")
        return added

    def get_favorites_folder_path(self) -> Path:
        """The folder under the user patch root that the PC workflow saves into.

        Only the scan reads it. Nothing is copied into it, and it is not created."""
        return resolve_user_patches_dir() / FAVORITES_NAME.lstrip("!")

    def copy_patch_to_favorites(self, patch_path, *, folder: str = DEFAULT_FAVORITES_FOLDER):
        """Favorite the patch at ``patch_path`` (the name predates pointers)."""
        entry = self.get_patch_by_path(patch_path)
        if entry:
            return self.add_patch_to_favorites(entry, folder=folder)
        patch = {"name": Path(patch_path).stem, "path": str(patch_path), "category": ""}
        stable_key = self._stable_key_for_path(patch_path)
        if stable_key:
            patch["stable_key"] = stable_key
        return self.add_patch_to_favorites(patch, folder=folder)
