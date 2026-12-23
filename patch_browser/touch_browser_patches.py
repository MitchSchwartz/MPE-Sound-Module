"""Touch patch browser — patches mixin."""

from __future__ import annotations

import threading
import time
from pathlib import Path

import pygame

from patch_browser.dsi_splash import boot_animation_phase
from patch_browser.favorites_sections import HEADER_KIND, favorite_row_key, section_starts, sectioned_entries
from patch_browser.instrument_filter import (
    filter_patches_by_instrument,
    patches_in_browse_subtree,
)
from patch_browser.patch_identity import is_surge_patch
from patch_browser.patch_scanner import favorites_display_name
from patch_browser.patch_sidecar_key import clear_path_caches
from patch_browser.touch_ui_constants import (
    ALL_PATCHES_ROW_HEIGHT,
    ALL_PATCHES_SCROLL_ANIM_S,
    AZ_RAIL_FEEDBACK_S,
    NAV_SECTION_HEADER_H,
    PATCHES_ROW_HEIGHT,
)
from patch_browser.jump_strip import scrub_fraction, section_cell_at
from patch_browser.touch_ui_enums import LeftNavMode



def _same_item(a: dict, b: dict) -> bool | None:
    """Whether two rows are the same item: by stable key when both have one
    (a SoundFont's presets share one file, so the path cannot tell them
    apart), else by path. None when neither says."""
    ka, kb = a.get("stable_key"), b.get("stable_key")
    if ka and kb:
        return ka == kb
    pa, pb = a.get("path"), b.get("path")
    if pa and pb:
        return pa == pb
    return None

class TouchBrowserPatchesMixin:
    """Mixin — expects TouchPatchBrowser host attributes."""

    def _surge_ready_for_patch_load(self) -> bool:
        if not self.loader.osc_enabled:
            return False
        healthy, _ = self.surge_monitor.check_health()
        if not healthy:
            return False
        return bool(self.surge_monitor.osc_port_in_use())

    def _queue_patch_reload(
        self, patch: dict, *, delay_s: float = 2.0, toast: bool = True
    ) -> None:
        path = patch.get("path")
        if (
            path
            and self._pending_last_patch
            and self._pending_last_patch.get("path") == path
            and time.time() < self._pending_load_next
        ):
            return
        self._pending_last_patch = dict(patch)
        self._pending_load_toast = toast
        next_at = time.time() + delay_s
        if next_at > self._pending_load_next:
            self._pending_load_next = next_at

    def _note_surge_patch_load_success(self) -> None:
        self._last_known_surge_pid = self.surge_monitor.surge_pid
        self._surge_was_healthy = True

    def _maybe_requeue_patch_after_surge_change(self) -> None:
        if getattr(self, "_profile_switch_reload_active", False):
            return

        healthy, _ = self.surge_monitor.check_health()
        pid = self.surge_monitor.surge_pid if healthy else None
        prev_pid = self._last_known_surge_pid
        was_healthy = self._surge_was_healthy

        if not self._surge_liveness_initialized:
            self._surge_liveness_initialized = True
            self._surge_was_healthy = healthy
            if healthy and pid is not None:
                self._last_known_surge_pid = pid
            return

        pid_changed = (
            healthy
            and pid is not None
            and prev_pid is not None
            and pid != prev_pid
        )
        recovered = (not was_healthy) and healthy

        self._surge_was_healthy = healthy
        if healthy and pid is not None:
            self._last_known_surge_pid = pid

        if not (pid_changed or recovered):
            return

        patch = self.surge_session.loaded_patch_info or self._pending_last_patch
        if patch:
            self._queue_patch_reload(patch, delay_s=1.0, toast=False)

    def _bootstrap_patches(self) -> None:
        """Boot restore: Surge's last patch, into Surge's session."""
        session = self.surge_session
        scanner = self.surge_scanner
        last = scanner.load_last_patch()
        if last:
            category_path = Path(last["patch_path"]).parent
            quick = scanner.quick_scan_category(category_path)
            if quick:
                scanner.patches[last["category"]] = quick
                session.categories = [last["category"]]
                session.open_on({
                    "name": Path(last["patch_path"]).stem,
                    "category": last["category"],
                    "path": last["patch_path"],
                })
                if self._try_load_patch_path(last["patch_path"], last["category"]):
                    session.loaded_patch_info = dict(session.detail_patch)
                    self._apply_volume(self.volume_level, persist=False)
                    self._sync_pressure_live()
                    self._note_surge_patch_load_success()
                    self._layout()
                else:
                    self._queue_patch_reload(session.detail_patch)
                    self._layout()
        self._refresh_lists(scroll_to_selection=True)

    def _try_load_patch_path(
        self,
        patch_path: str,
        category: str,
        *,
        stable_key: str | None = None,
    ) -> bool:
        if not self._surge_ready_for_patch_load() or not is_surge_patch(patch_path, stable_key):
            return False
        return bool(self.loader.load_patch(patch_path, stable_key=stable_key))

    def _reload_loaded_patch_after_norm_change(self) -> bool:
        """Re-load the current patch so Surge + normalization baseline stay in sync."""
        loaded = self.surge_session.loaded_patch_info
        if not loaded or not self.loader.osc_enabled:
            return False
        if not self._try_load_patch_path(
            loaded["path"],
            loaded["category"],
            stable_key=loaded.get("stable_key"),
        ):
            return False
        self._apply_volume(self.volume_level, persist=False)
        self._sync_pressure_live()
        self._note_surge_patch_load_success()
        return True

    def _retry_pending_load(self) -> None:
        self._maybe_requeue_patch_after_surge_change()
        if not self._pending_last_patch or time.time() < self._pending_load_next:
            return
        patch = self._pending_last_patch
        if self._try_load_patch_path(
            patch["path"],
            patch["category"],
            stable_key=patch.get("stable_key"),
        ):
            surge = self.surge_session
            surge.loaded_patch_info = dict(patch)
            surge.detail_patch = dict(patch)
            if getattr(self, "_profile_switch_reload_active", False):
                if not getattr(self, "_profile_switch_sent_once", False):
                    self._profile_switch_sent_once = True
                    self._pending_last_patch = dict(patch)
                    self._pending_load_next = time.time() + 2.0
                    self._apply_volume(self.volume_level, persist=False)
                    self._sync_pressure_live()
                    self._note_surge_patch_load_success()
                    return
                self._profile_switch_reload_active = False
                self._profile_switch_sent_once = False
            self._pending_last_patch = None
            self._apply_volume(self.volume_level, persist=False)
            self._sync_pressure_live()
            if self.session is surge:  # another tab's list is not scrolled to Surge's patch
                self._refresh_lists(scroll_to_selection=True)
            self._layout()
            self._note_surge_patch_load_success()
            if getattr(self, "_pending_load_toast", True):
                self._toast("Patch loaded", 1.5)
            self._pending_load_toast = True
        else:
            self._pending_load_next = time.time() + 2.0
    def _rebuild_all_patches_index(self) -> None:
        self.all_patches_flat, self.all_patches_letter_index = self.provider.flat_patch_list()

    def _apply_scan_results(self) -> None:
        # Sidecar key lookup memoises resolved patch paths for the frame loop; a rescan
        # is the point where those paths may have changed (see patch_sidecar_key).
        clear_path_caches()
        with self._scan_lock:
            for engine, provider in self.providers.items():
                # A catalog still scanning is taken when it finishes (`_scan_dirty` again).
                if provider.catalog.scan_complete.is_set():
                    self._sync_session_catalog(engine)
                    session = self.sessions[engine]
                    session.all_patches_flat, session.all_patches_letter_index = provider.flat_patch_list()
        # A scan that finishes after the first refresh: the playing preset's
        # setup waits on the catalog (`EngineProvider.refresh`).
        self._refresh_engine_slots(force=True)
        surge = self.surge_session
        self._refresh_lists()
        if not surge.categories:
            self._toast("No patches found — check Surge patch symlinks", 4.0)
    def _start_background_scan(self) -> None:
        def worker(provider) -> None:
            provider.start_scan()
            provider.catalog.wait_for_scan(timeout=120)
            self._scan_dirty = True

        for engine, provider in self.providers.items():
            threading.Thread(
                target=worker, args=(provider,), daemon=True, name=f"TouchScanSync-{engine}"
            ).start()
    def _wait_for_initial_scan(self) -> None:
        if self.surge_scanner.scan_complete.is_set():
            self._apply_scan_results()
            return

        start = time.monotonic()
        clock = pygame.time.Clock()
        max_wait = 8.0
        while not self.surge_scanner.scan_complete.is_set():
            elapsed = time.monotonic() - start
            boot_elapsed = time.monotonic() - getattr(
                self, "_boot_splash_started", start
            )
            self._paint_boot_splash_frame(
                animation_phase=boot_animation_phase(boot_elapsed),
            )
            if elapsed >= max_wait:
                break
            if self.surge_scanner.wait_for_scan(timeout=0.15):
                break
            clock.tick(30)

        if self.surge_scanner.scan_complete.is_set():
            self._apply_scan_results()
        else:
            print("Patch scan still running — list will update when complete")
    def _browse_category_name(self) -> str:
        if not self.categories:
            return "(No patches)"
        return self.categories[self.browse_folder_index]

    def _browse_inner_segments(self) -> tuple[str, ...]:
        return tuple(getattr(self, "browse_inner_segments", ()) or ())

    @staticmethod
    def _patch_inner_segments(patch: dict | None) -> tuple[str, ...]:
        if not patch:
            return ()
        return tuple(patch.get("inner_segments") or ())

    def _patch_in_browse_location(self, patch: dict | None) -> bool:
        if not patch:
            return False
        if patch.get("category") != self._browse_category_name():
            return False
        return self._patch_inner_segments(patch) == self._browse_inner_segments()

    def _patch_in_browse_subtree(self, patch: dict | None) -> bool:
        """True when patch lives at or below the current browse folder."""
        if not patch:
            return False
        if patch.get("category") != self._browse_category_name():
            return False
        here = self._browse_inner_segments()
        there = self._patch_inner_segments(patch)
        return there[: len(here)] == here

    def _patch_visible_in_browse_list(self, patch: dict | None) -> bool:
        if not patch:
            return False
        if self._instrument_filter_active():
            return self._patch_in_browse_subtree(patch) and self._patch_passes_instrument_filter(
                patch
            )
        return self._patch_in_browse_location(patch)

    def _rebuild_browse_nav_entries(self) -> list[dict]:
        category = self._browse_category_name()
        inner = self._browse_inner_segments()
        entries: list[dict] = []
        if self._instrument_filter_active():
            patches = filter_patches_by_instrument(
                patches_in_browse_subtree(self.scanner, category, inner),
                self.instrument_filter,
            )
            patches.sort(
                key=lambda patch: (
                    self._patch_inner_segments(patch),
                    (patch.get("name") or "").lower(),
                )
            )
            for patch in patches:
                entries.append(self._patch_entry(patch))
            return entries
        for name in self.scanner.get_subfolders(category, inner):
            entries.append({"kind": "folder", "name": name, "label": f"{name}  >"})
        patch_entries: list[dict] = []
        for patch in self.scanner.get_patches_in_folder(category, inner):
            if not self._patch_passes_instrument_filter(patch):
                continue
            patch_entries.append(self._patch_entry(patch))
        if not self.provider.sectioned(category):
            return entries + patch_entries
        # Sectioned folders: instrument sections under header rows, in the one list.
        sections = self.scanner.favorite_sections([e["patch"] for e in patch_entries])
        for entry in patch_entries:
            # The header names the instrument; the row drops its subtitle line,
            # except where the provider has one to tell two rows apart.
            entry["sectioned"] = True
            subtitle = self.provider.row_subtitle(entry["patch"])
            if subtitle:
                entry["subtitle"] = subtitle
        return entries + sectioned_entries(
            patch_entries,
            lambda patch: sections[favorite_row_key(patch)],
        )

    def _row_hold(self, patch: dict) -> str | None:
        """Why the active tab cannot load this row now (its provider's answer,
        if it gives one): the row is greyed with the reason and ignores taps."""
        hold = getattr(self.provider, "row_hold", None)
        return hold(patch) if hold else None

    def _patch_entry(self, patch: dict) -> dict:
        entry = {"kind": "patch", "patch": patch, "label": patch["name"]}
        reason = self._row_hold(patch)
        if reason:
            entry["blocked"] = reason
        return entry

    def _patches_in_browse_folder(self) -> list[dict]:
        if not self.categories:
            return []
        return self.scanner.get_patches_in_folder(
            self._browse_category_name(),
            self._browse_inner_segments(),
        )

    def _browse_folder_title(self) -> str:
        name = self._browse_category_name()
        inner = self._browse_inner_segments()
        if inner:
            return f"{name} / {' / '.join(inner)}"
        return name

    def _select_nav_index(self, idx: int) -> None:
        if self.left_nav_mode == LeftNavMode.ALL_PATCHES:
            if idx < len(self._all_patches_display_flat):
                self._select_patch(self._all_patches_display_flat[idx])
            return
        if self.left_nav_mode == LeftNavMode.FOLDERS:
            self._enter_folder(idx)
            return
        if idx < 0 or idx >= len(self._browse_nav_entries):
            return
        entry = self._browse_nav_entries[idx]
        if entry["kind"] == HEADER_KIND:
            return
        if entry["kind"] == "folder":
            self._enter_subfolder(entry["name"])
        else:
            self._select_patch(entry["patch"])
    def _show_current_folder_button(self) -> bool:
        return (
            self.loaded_patch_info is not None
            and (
                self.browse_folder_index != self.loaded_folder_index
                or self._browse_inner_segments() != self.loaded_inner_segments
            )
        )
    def _patch_list_index(self, patches: list[dict], patch: dict | None) -> int | None:
        if not patch:
            return None
        for i, candidate in enumerate(patches):
            same = _same_item(candidate, patch)
            if same:
                return i
            if same is None and (
                candidate.get("name") == patch.get("name")
                and candidate.get("category") == patch.get("category")
                and self._patch_inner_segments(candidate) == self._patch_inner_segments(patch)
            ):
                return i
        return None

    def _browse_entry_index_for_patch(self, patch: dict | None) -> int | None:
        if not patch:
            return None
        for i, entry in enumerate(self._browse_nav_entries):
            if entry["kind"] != "patch":
                continue
            if _same_item(entry["patch"], patch):
                return i
        return None

    def _refresh_lists(self, *, scroll_to_selection: bool = False) -> None:
        if self.left_nav_collapsed:
            return

        saved_scroll = self.nav_list._scroll_pixels
        saved_velocity = self.nav_list._velocity
        saved_momentum = self.nav_list._momentum_active

        if self.left_nav_mode == LeftNavMode.ALL_PATCHES:
            self.nav_list.row_height = ALL_PATCHES_ROW_HEIGHT
        else:
            self.nav_list.row_height = (
                PATCHES_ROW_HEIGHT if self.left_nav_mode == LeftNavMode.PATCHES else 44
            )

        if self.left_nav_mode == LeftNavMode.ALL_PATCHES:
            display_patches = self._display_all_patches()
            names = [p["name"] for p in display_patches]
            loaded_idx = self._patch_list_index(display_patches, self.loaded_patch_info)
            self.nav_list.set_items(
                names,
                highlight_index=None,
                loaded_marker_index=loaded_idx,
                preserve_scroll=not scroll_to_selection,
            )
            if scroll_to_selection and loaded_idx is not None:
                self.nav_list.scroll_to_index(loaded_idx)
            elif not scroll_to_selection:
                self.nav_list._scroll_pixels = min(saved_scroll, self.nav_list._max_scroll_pixels())
                self.nav_list._sync_scroll_offset()
                if saved_momentum:
                    self.nav_list._velocity = saved_velocity
                    self.nav_list._momentum_active = True
        elif self.left_nav_mode == LeftNavMode.FOLDERS:
            loaded_idx = self.loaded_folder_index if self.loaded_patch_info else None
            folder_labels = [f"{name}  >" for name in self.categories]
            self.nav_list.set_items(
                folder_labels,
                highlight_index=self.browse_folder_index,
                loaded_marker_index=loaded_idx,
            )
            if scroll_to_selection:
                self.nav_list.scroll_to_index(self.browse_folder_index)
            else:
                self.nav_list._scroll_pixels = min(saved_scroll, self.nav_list._max_scroll_pixels())
                self.nav_list._sync_scroll_offset()
                if saved_momentum:
                    self.nav_list._velocity = saved_velocity
                    self.nav_list._momentum_active = True
        else:
            self._browse_nav_entries = self._rebuild_browse_nav_entries()
            labels = [entry["label"] for entry in self._browse_nav_entries]
            highlight = None
            loaded_idx = None
            if self.detail_patch and self._patch_visible_in_browse_list(self.detail_patch):
                highlight = self._browse_entry_index_for_patch(self.detail_patch)
            if self.loaded_patch_info and self._patch_visible_in_browse_list(
                self.loaded_patch_info
            ):
                loaded_idx = self._browse_entry_index_for_patch(self.loaded_patch_info)
            kinds = [entry["kind"] for entry in self._browse_nav_entries]
            sectioned = HEADER_KIND in kinds
            self.nav_list.set_items(
                labels,
                highlight_index=highlight,
                loaded_marker_index=loaded_idx,
                row_heights=(
                    [NAV_SECTION_HEADER_H if k == HEADER_KIND else PATCHES_ROW_HEIGHT for k in kinds]
                    if sectioned
                    else None
                ),
                selectable=[k != HEADER_KIND for k in kinds] if sectioned else None,
            )
            if scroll_to_selection:
                if highlight is not None:
                    self.nav_list.scroll_to_index(highlight)
                elif loaded_idx is not None:
                    self.nav_list.scroll_to_index(loaded_idx)
            else:
                self.nav_list._scroll_pixels = min(saved_scroll, self.nav_list._max_scroll_pixels())
                self.nav_list._sync_scroll_offset()
                if saved_momentum:
                    self.nav_list._velocity = saved_velocity
                    self.nav_list._momentum_active = True
        self._layout_jump_strip()
        self._refresh_instrument_chips()
    def _load_patch(self, patch: dict) -> None:
        """What tapping a row does: the active tab's provider decides, and the
        browser shows what it answers."""
        self._show_activation(self.provider.activate(patch))

    def _show_activation(self, result) -> None:
        """What a provider answered to a tap: its toast, its loader, and a fresh
        layout when it changed its own session."""
        if result.message:
            self._toast(result.message, 3.0)
        if result.load is not None:
            self._begin_engine_load(result.load)
        if result.needs_layout:
            self._refresh_engine_slots(force=True)
            self._layout()

    def _load_surge_patch(self, patch: dict) -> bool:
        """SurgeProvider.activate: load a Surge patch."""
        if not is_surge_patch(item=patch):
            self._toast("Not a Surge patch", 3)  # the backstop: Surge never gets a SoundFont preset
            return False
        if not self.loader.osc_enabled:
            self._toast("OSC unavailable", 3)
            return False
        if self.loader.load_patch(
            patch["path"],
            stable_key=patch.get("stable_key"),
        ):
            surge = self.surge_session
            surge.mark_loaded(patch)
            self._pending_last_patch = None
            self.surge_scanner.save_last_patch(patch["category"], patch["path"])
            self._note_surge_patch_load_success()
            self._apply_volume(self.volume_level, persist=False)
            self._sync_pressure_live()
            self._layout()
            return True
        self._toast("Load failed", 3)
        return False
    def _enter_folder(self, index: int) -> None:
        if not self.categories:
            return
        self._enter_nav_mode(
            LeftNavMode.PATCHES,
            browse_folder_index=index,
            browse_inner_segments=(),
            reset_list_scroll=True,
        )

    def _enter_subfolder(self, segment: str) -> None:
        inner = self._browse_inner_segments() + (segment,)
        self._enter_nav_mode(
            LeftNavMode.PATCHES,
            browse_inner_segments=inner,
            reset_list_scroll=True,
        )

    def _all_is_open(self) -> bool:
        """The nav header's All button is the open view: the A-Z list, or the
        provider's All folder (the Sampler's "All presets")."""
        if self.left_nav_mode == LeftNavMode.ALL_PATCHES:
            return True
        folder = self.provider.all_category()
        return (
            folder is not None
            and self.left_nav_mode == LeftNavMode.PATCHES
            and self._browse_category_name() == folder
        )

    def _enter_all_patches(self) -> None:
        folder = self.provider.all_category()
        if folder is not None and folder in self.categories:
            # An engine whose All is a folder (sectioned like favourites), not the A-Z list.
            self._enter_nav_mode(
                LeftNavMode.PATCHES,
                browse_folder_index=self.categories.index(folder),
                browse_inner_segments=(),
                left_nav_collapsed=False,
                reset_list_scroll=True,
            )
            return
        self._enter_nav_mode(
            LeftNavMode.ALL_PATCHES,
            left_nav_collapsed=False,
            rebuild_all_patches=True,
            restore_all_scroll=True,
        )

    def _go_back_from_all_patches(self) -> None:
        self._enter_nav_mode(
            LeftNavMode.FOLDERS,
            snapshot_all_scroll=True,
            scroll_to_selection=True,
        )

    def _go_up_to_folders(self) -> None:
        if self.left_nav_mode == LeftNavMode.ALL_PATCHES:
            self._go_back_from_all_patches()
            return
        inner = self._browse_inner_segments()
        if inner:
            self._enter_nav_mode(
                LeftNavMode.PATCHES,
                browse_inner_segments=inner[:-1],
                reset_list_scroll=True,
                scroll_to_selection=True,
            )
            return
        self._enter_nav_mode(
            LeftNavMode.FOLDERS,
            browse_inner_segments=(),
            scroll_to_selection=True,
        )

    def _jump_all_patches_to_letter(self, letter: str) -> None:
        letter_index = self._all_patches_display_letter_index
        index = letter_index.get(letter)
        if index is None:
            for bucket in sorted(letter_index):
                if bucket >= letter:
                    index = letter_index[bucket]
                    break
        if index is None and letter_index:
            index = max(letter_index.values())
        if index is not None:
            self.nav_list.animate_scroll_to_index(
                index,
                align="top",
                duration=ALL_PATCHES_SCROLL_ANIM_S,
            )
            self._az_rail_active_letter = letter
            self._az_rail_active_until = time.time() + AZ_RAIL_FEEDBACK_S

    def _handle_az_rail_touch(self, kind: str, pos: tuple[int, int]) -> bool:
        if self.left_nav_mode != LeftNavMode.ALL_PATCHES:
            return False
        if kind == "down":
            letter = self._az_rail_letter_at(pos)
            if letter is None:
                return False
            self._az_rail_capture = True
            self._az_rail_scrub_letter = letter
            self._jump_all_patches_to_letter(letter)
            return True
        if kind == "motion" and self._az_rail_capture:
            letter = self._az_rail_letter_at(pos)
            if letter is not None and letter != self._az_rail_scrub_letter:
                self._az_rail_scrub_letter = letter
                self._jump_all_patches_to_letter(letter)
            return True
        if kind == "up" and self._az_rail_capture:
            self._az_rail_capture = False
            self._az_rail_scrub_letter = None
            return True
        return False
    def _jump_strip_sections(self) -> list[tuple[str, int]]:
        """(group, header row) per section in the list; [] when unsectioned.

        Only read while the strip is up, which is only in a patch list.
        """
        return section_starts(self._browse_nav_entries)

    def _jump_strip_seek(self, pos: tuple[int, int]) -> None:
        rect = self.jump_strip_rect
        sections = self._jump_strip_sections()
        if sections:
            cell = section_cell_at(pos[1], rect.y, rect.h, len(sections))
            if cell == self._jump_strip_cell:
                return
            self._jump_strip_cell = cell
            self.nav_list.animate_scroll_to_index(
                sections[cell][1],
                align="top",
                duration=ALL_PATCHES_SCROLL_ANIM_S,
            )
            return
        fraction = scrub_fraction(pos[1], rect.y, rect.h, self._jump_strip_thumb_h())
        self.nav_list.set_scroll_pixels(fraction * self.nav_list.max_scroll_pixels())

    def _handle_jump_strip_touch(self, kind: str, pos: tuple[int, int]) -> bool:
        """Tap or drag on the strip at the list's right edge: jump, not scroll."""
        rect = getattr(self, "jump_strip_rect", None)
        if kind == "down":
            if rect is None or rect.w <= 0 or not rect.contains(*pos):
                return False
            self._jump_strip_capture = True
            self._jump_strip_cell = None
            self._cancel_long_press()
            self._jump_strip_seek(pos)
            return True
        if not getattr(self, "_jump_strip_capture", False):
            return False
        if kind == "motion":
            self._jump_strip_seek(pos)
            return True
        if kind == "up":
            self._jump_strip_capture = False
            self._jump_strip_cell = None
            return True
        return False

    def _loaded_folder_location(self) -> tuple[int, tuple[str, ...]] | None:
        """The folder the playing patch was last selected from: (index, inner
        segments), or None with no patch or a folder this list does not have.

        The loaded row keeps the folder it was tapped in (`mark_loaded` files it
        under the row's own category), so a pick from Favorites says Favorites
        and a pick from a category says that category; a patch that arrived
        without a tap (boot, a scene, the engine's own choice) is the library
        row, filed under its category. A Favorites pick whose favourite has
        since been removed falls back to the patch's own category folder."""
        info = self.loaded_patch_info
        if not info:
            return None
        favorite = self._favorite_location(info)
        if favorite is not None:
            # A favourite opens Favorites wherever it was loaded from (a scene,
            # boot, a category tap), so the other favourites are one tap away
            # (Mitch, 2026-12-23).
            return favorite
        category, inner = info.get("category"), self._patch_inner_segments(info)
        scanner = self.scanner
        if category == scanner.favorites_label() and not scanner.is_patch_in_favorites(info):
            source = scanner.get_patch_by_stable_key(info.get("stable_key") or "")
            if source is not None:
                category, inner = source.get("category"), self._patch_inner_segments(source)
        if category not in self.categories:
            return None
        return self.categories.index(category), inner

    def _favorites_folder_index(self) -> int | None:
        """Where Favorites sits in this tab's folder list, or None without one."""
        label = self.scanner.favorites_label()
        return self.categories.index(label) if label in self.categories else None

    def _favorite_location(self, info: dict) -> tuple[int, tuple[str, ...]] | None:
        """The playing patch's place in Favorites: (folder index, the favourite's
        own subfolder), or None when it is not a favourite."""
        idx = self._favorites_folder_index()
        scanner = self.scanner
        if idx is None or not scanner.is_patch_in_favorites(info):
            return None
        key = scanner.favorite_stable_key_for_patch(info)
        for row in scanner.get_patches_in_category(self.categories[idx]):
            if not row.get("missing") and scanner.favorite_stable_key_for_patch(row) == key:
                return idx, self._patch_inner_segments(row)
        return idx, ()

    def _favorites_is_open(self) -> bool:
        idx = self._favorites_folder_index()
        return (
            idx is not None
            and self.left_nav_mode == LeftNavMode.PATCHES
            and self.browse_folder_index == idx
        )

    def _enter_favorites(self) -> None:
        """The nav header's Favorites button: the Favorites folder, at its top."""
        idx = self._favorites_folder_index()
        if idx is None:
            return
        from_all = self.left_nav_mode == LeftNavMode.ALL_PATCHES
        self._enter_nav_mode(
            LeftNavMode.PATCHES,
            browse_folder_index=idx,
            browse_inner_segments=(),
            left_nav_collapsed=False,
            snapshot_all_scroll=from_all,
            relayout=from_all,
            reset_list_scroll=True,
        )

    def _go_to_loaded_folder(self) -> None:
        location = self._loaded_folder_location()
        if location is None:
            return
        idx, inner = location
        from_all = self.left_nav_mode == LeftNavMode.ALL_PATCHES
        self._enter_nav_mode(
            LeftNavMode.PATCHES,
            browse_folder_index=idx,
            browse_inner_segments=inner,
            snapshot_all_scroll=from_all,
            scroll_to_selection=not from_all,
            relayout=from_all,
        )
        if from_all:
            self._refresh_lists(scroll_to_selection=True)

    def _toggle_nav_collapsed(self) -> None:
        self.left_nav_collapsed = not self.left_nav_collapsed
        self._relayout()
    def _select_patch(self, patch: dict) -> None:
        if patch.get("missing"):
            # A favorite whose patch is gone from the library: hold the row to remove it.
            self._toast("Patch missing from the library", 2.5)
            return
        hold = self._row_hold(patch)
        if hold:
            # Greyed in the list, or an estimate that arrived after the list was
            # drawn (an sf3 parsed in the background): either way a tap says why.
            self._toast(f"Font not loaded: {hold}", 2.5)
            return
        from_all = self.left_nav_mode == LeftNavMode.ALL_PATCHES
        folder_idx = None
        inner: tuple[str, ...] = ()
        if patch.get("category") in self.categories:
            folder_idx = self.categories.index(patch["category"])
            inner = self._patch_inner_segments(patch)
        self._enter_nav_mode(
            LeftNavMode.PATCHES,
            browse_folder_index=folder_idx,
            browse_inner_segments=inner,
            left_nav_collapsed=False if from_all else None,
            snapshot_all_scroll=from_all,
            relayout=from_all,
        )
        self._load_patch(patch)
        self._refresh_lists(scroll_to_selection=True)
    def _patch_is_favorited(self, patch: dict) -> bool:
        return self.scanner.is_patch_in_favorites(patch)
    def _sync_categories_after_favorites_change(self) -> None:
        with self._scan_lock:
            self.scanner.rescan_favorites_category()
            self.categories = self.scanner.get_categories()
            self._rebuild_all_patches_index()
        self._refresh_lists()

    def _pop_browse_after_folder_delete(self, folder_key: str) -> None:
        inner = self._browse_inner_segments()
        if not inner:
            return
        prefix = tuple(part for part in folder_key.split("/") if part)
        if not prefix or inner[: len(prefix)] != prefix:
            return
        self.browse_inner_segments = inner[: max(0, len(prefix) - 1)]
    def _toggle_favorites(self) -> None:
        if not self.detail_patch:
            return

        quick_label = favorites_display_name().lstrip("!")
        patch = self.detail_patch
        if self._patch_is_favorited(patch):
            if self.scanner.remove_patch_from_favorites(patch):
                self._sync_categories_after_favorites_change()
                self._toast(f"Removed from {quick_label}", 2.0)
            else:
                self._toast("Could not remove from Quick Select", 2.5)
            return

        if self.scanner.add_patch_to_favorites(patch):
            self._sync_categories_after_favorites_change()
            self._toast("Added to Quick Select", 2.0)
        else:
            if self._patch_is_favorited(patch):
                self._toast(f"Already in {quick_label}", 2.0)
            else:
                self._toast(f"Could not add to {quick_label}", 2.5)
