from __future__ import annotations

import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from enum import Enum
from pathlib import Path
from typing import Callable, Optional

import gi

gi.require_version("Adw", "1")
gi.require_version("Gtk", "4.0")

from gi.repository import Adw, GLib, Gtk  # noqa: E402

import humanize  # noqa: E402

from photo_importer import settings as settings_mod
from photo_importer.core import conflicts as conflicts_mod
from photo_importer.core import ejector as ejector_mod
from photo_importer.core import importer as importer_mod
from photo_importer.core import metadata as metadata_mod
from photo_importer.core import scanner as scanner_mod
from photo_importer.core.importer import ProgressEvent
from photo_importer.core.thumbnailer import Thumbnailer
from photo_importer.models import (
    ConflictPolicy,
    FileResolution,
    ImportConfig,
    ImportResult,
    PhotoFile,
    PhotoMetadata,
    PlannedFile,
)
from photo_importer.widgets.conflict_compare_dialog import (
    CompareDecision,
    ConflictCompareDialog,
)
from photo_importer.widgets.conflict_dialog import (
    RESPONSE_CANCEL,
    RESPONSE_CONTINUE,
    ConflictPolicyDialog,
)
from photo_importer.widgets.dest_bar import DestBar
from photo_importer.widgets.import_bar import ImportBar
from photo_importer.widgets.photo_grid import PhotoGrid
from photo_importer.widgets.rename_bar import RenameBar
from photo_importer.widgets.scan_status import ScanStatus
from photo_importer.widgets.source_bar import SourceBar
from photo_importer.widgets.stream_route_bar import StreamRouteBar

logger = logging.getLogger(__name__)


class WindowState(Enum):
    IDLE = "idle"
    SCANNED = "scanned"
    READY_TO_IMPORT = "ready_to_import"
    CONFLICT_REVIEW = "conflict_review"
    IMPORTING = "importing"
    COMPLETE = "complete"


_MOVE_RESPONSE_CANCEL = "cancel"
_MOVE_RESPONSE_MOVE = "move"
_COMPLETE_RESPONSE_DONE = "done"
_COMPLETE_RESPONSE_EJECT = "eject"

# EXIF reads are mostly waiting on the drive, so a small pool overlaps them.
_METADATA_WORKERS = 8
_METADATA_BATCH_SIZE = 25
_METADATA_BATCH_SECONDS = 0.1


class MainWindow(Adw.ApplicationWindow):
    """Top-level window: composes widgets, drives the state machine.

    Worker boundaries (scanner / metadata / importer / ejector) are passed in
    by keyword so tests can substitute pure stubs and avoid hitting the disk
    or spawning real threads.
    """

    __gtype_name__ = "PhotoImporterMainWindow"

    def __init__(
        self,
        application: Optional[Adw.Application] = None,
        settings: Optional[settings_mod.AppSettings] = None,
        *,
        thumbnailer: Optional[Thumbnailer] = None,
        scanner_fn: Callable[..., list[Path]] = scanner_mod.scan,
        metadata_fn: Callable[[Path], PhotoMetadata] = metadata_mod.extract,
        importer_fn: Callable = importer_mod.run_import,
        eject_fn: Callable[[Path], tuple[bool, str]] = ejector_mod.eject,
        find_device_fn: Callable[[Path], Optional[str]] = ejector_mod.find_device,
        save_settings_fn: Callable = settings_mod.save,
        run_in_thread: Callable[[Callable[[], None]], None] = None,
        post_to_main: Callable = None,
    ) -> None:
        if application is not None:
            super().__init__(application=application)
        else:
            super().__init__()
        self.set_title("Photo Importer")
        self.set_default_size(1200, 800)

        self._settings = settings or settings_mod.AppSettings()
        self._thumbnailer = thumbnailer or Thumbnailer()
        self._scanner_fn = scanner_fn
        self._metadata_fn = metadata_fn
        self._importer_fn = importer_fn
        self._eject_fn = eject_fn
        self._find_device_fn = find_device_fn
        self._save_settings_fn = save_settings_fn
        # Worker dispatcher — overridable so tests can run "threads" inline.
        self._run_in_thread = run_in_thread or _spawn_daemon_thread
        # Cross-thread main-loop dispatcher. Default is GLib.idle_add; tests
        # substitute a synchronous invoker so they don't need a running loop.
        self._post_to_main = post_to_main or GLib.idle_add

        self._state = WindowState.IDLE
        self._photos: list[PhotoFile] = []

        # Background loading progress. ``_scan_gen`` invalidates results from a
        # superseded scan (user picked another source, or reset).
        self._scan_gen = 0
        self._meta_done = 0
        self._meta_total = 0
        self._thumb_done = 0
        self._thumb_total = 0

        # Working destination for the current session. Seeded from the last
        # imported folder but only written back to persisted settings once an
        # import actually completes (see _on_import_complete), so merely picking
        # a folder — or changing the pattern afterwards — never overwrites the
        # remembered starting point.
        self._destination: str = self._settings.destination

        # Per-import conflict-resolution scratch state.
        self._pending_plan: list[PlannedFile] = []
        self._pending_config: Optional[ImportConfig] = None
        self._compare_queue: list[PlannedFile] = []
        self._compare_decisions: dict[Path, FileResolution] = {}
        self._compare_total: int = 0
        self._compare_dialog: Optional[ConflictCompareDialog] = None

        self._build_ui()
        self._restore_from_settings()
        self._apply_state(WindowState.IDLE)

    # ===== UI construction =====

    def _build_ui(self) -> None:
        self._source_bar = SourceBar()
        self._dest_bar = DestBar()
        self._rename_bar = RenameBar()
        self._raw_bar = StreamRouteBar(
            title="RAW Files",
            enable_label="Send RAW files to a separate folder",
            dialog_title="Select RAW Destination Folder",
        )
        self._video_bar = StreamRouteBar(
            title="Video Files",
            enable_label="Send video files to a separate folder",
            dialog_title="Select Video Destination Folder",
        )
        self._photo_grid = PhotoGrid()
        self._import_bar = ImportBar()

        self._source_bar.connect("path-selected", self._on_source_selected)
        self._dest_bar.connect("path-selected", self._on_dest_selected)
        self._rename_bar.connect("pattern-changed", self._on_pattern_changed)
        self._raw_bar.connect("route-changed", self._on_stream_route_changed)
        self._video_bar.connect("route-changed", self._on_stream_route_changed)
        self._photo_grid.connect("selection-changed", self._on_selection_changed)
        self._import_bar.connect("import-requested", self._on_import_requested)
        self._import_bar.connect("move-mode-changed", self._on_move_mode_changed)

        # ---- Settings sidebar (scrolls independently, fixed width) ----
        settings_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        settings_box.set_margin_top(12)
        settings_box.set_margin_bottom(12)
        settings_box.set_margin_start(12)
        settings_box.set_margin_end(12)
        settings_box.append(self._source_bar)
        settings_box.append(self._dest_bar)
        settings_box.append(self._rename_bar)
        settings_box.append(self._raw_bar)
        settings_box.append(self._video_bar)

        sidebar = Gtk.ScrolledWindow()
        sidebar.set_child(settings_box)
        sidebar.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        sidebar.set_size_request(360, -1)

        # ---- Grid area (the focus — fills all remaining space) ----
        toolbar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self._selection_label = Gtk.Label(xalign=0.0)
        self._selection_label.set_hexpand(True)
        toolbar.append(self._selection_label)

        self._select_all_btn = Gtk.Button(label="Select All")
        self._select_all_btn.connect("clicked", lambda _b: self._photo_grid.select_all())
        self._select_none_btn = Gtk.Button(label="Select None")
        self._select_none_btn.connect("clicked", lambda _b: self._photo_grid.deselect_all())
        toolbar.append(self._select_all_btn)
        toolbar.append(self._select_none_btn)

        self._scan_status = ScanStatus()
        self._photo_grid.set_vexpand(True)
        grid_area = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        grid_area.set_margin_top(12)
        grid_area.set_margin_bottom(12)
        grid_area.set_margin_start(12)
        grid_area.set_margin_end(12)
        grid_area.set_hexpand(True)
        grid_area.set_vexpand(True)
        grid_area.append(toolbar)
        grid_area.append(self._scan_status)
        grid_area.append(self._photo_grid)

        body = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        body.set_vexpand(True)
        body.append(sidebar)
        body.append(Gtk.Separator(orientation=Gtk.Orientation.VERTICAL))
        body.append(grid_area)

        # Import bar pinned to the bottom, full width.
        self._import_bar.set_margin_top(6)
        self._import_bar.set_margin_bottom(12)
        self._import_bar.set_margin_start(12)
        self._import_bar.set_margin_end(12)

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        root.append(Adw.HeaderBar())
        root.append(body)
        root.append(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL))
        root.append(self._import_bar)
        self.set_content(root)

        self._update_selection_label()

    def _restore_from_settings(self) -> None:
        if self._settings.destination:
            self._dest_bar.set_path(Path(self._settings.destination))
        self._rename_bar.set_pattern(self._settings.pattern)
        self._raw_bar.set_state(self._settings.raw)
        self._video_bar.set_state(self._settings.video)
        self._import_bar.set_move_mode(self._settings.move_mode)
        self._import_bar.set_destination_set(bool(self._settings.destination))
        self._import_bar.set_pattern_set(bool(self._settings.pattern))
        self._import_bar.set_streams_ready(self._streams_ready())

    # ===== state machine =====

    def _transition(self, state: WindowState) -> None:
        logger.debug("state transition: %s -> %s", self._state.value, state.value)
        self._state = state
        self._apply_state(state)

    def _apply_state(self, state: WindowState) -> None:
        """Single point that maps state → widget sensitivity."""
        idle_like = state in (WindowState.IDLE, WindowState.SCANNED, WindowState.READY_TO_IMPORT)
        importing = state is WindowState.IMPORTING
        in_dialog = state is WindowState.CONFLICT_REVIEW

        # Source / dest / rename and selection controls are interactive only
        # outside of CONFLICT_REVIEW and IMPORTING.
        for widget in (
            self._source_bar,
            self._dest_bar,
            self._rename_bar,
            self._raw_bar,
            self._video_bar,
            self._photo_grid,
            self._select_all_btn,
            self._select_none_btn,
        ):
            widget.set_sensitive(idle_like)

        # Import button readiness lives inside ImportBar; the window mirrors
        # the importing flag so the bar disables its button during the run.
        if importing:
            pass  # already toggled by start_progress
        elif in_dialog:
            # While the conflict dialog is up, freeze the import button.
            self._import_bar.set_sensitive(False)
        else:
            self._import_bar.set_sensitive(True)

    # ===== source / scan =====

    def _on_source_selected(self, _bar: SourceBar, path_str: str) -> None:
        self._start_scan(Path(path_str))

    def _start_scan(self, source: Path) -> None:
        gen = self._begin_generation()
        self._photos = []
        self._photo_grid.load([])
        self._rename_bar.set_sample(None)
        self._update_selection_label()
        self._scan_status.show_indeterminate("Scanning for files…")

        def on_found(count: int) -> None:
            self._post_to_main(self._on_scan_found, count, gen)

        def worker() -> None:
            paths = self._scanner_fn(source, on_found)
            # Show the grid straight away with empty metadata; EXIF and
            # thumbnails fill in behind it. Reading every file's details up
            # front is what used to make big imports look frozen.
            photos = [
                PhotoFile(
                    path=path,
                    metadata=PhotoMetadata(),
                    is_video=scanner_mod.is_video(path),
                )
                for path in paths
            ]
            self._post_to_main(self._on_scan_complete, photos, gen, True)
            self._load_metadata(photos, gen)

        self._run_in_thread(worker)

    def _begin_generation(self) -> int:
        """Invalidate any in-flight scan and clear progress counters."""
        self._scan_gen += 1
        self._thumbnailer.cancel_pending()
        self._meta_done = self._meta_total = 0
        self._thumb_done = self._thumb_total = 0
        self._import_bar.set_details_ready(True)
        return self._scan_gen

    def _on_scan_found(self, count: int, gen: int) -> bool:
        if gen == self._scan_gen:
            self._scan_status.show_indeterminate(f"Scanning… {count:,} files found")
        return False

    def _on_scan_complete(
        self,
        photos: list[PhotoFile],
        gen: Optional[int] = None,
        load_details: bool = False,
    ) -> bool:
        if gen is not None and gen != self._scan_gen:
            return False  # a newer scan superseded this one
        self._photos = photos
        self._photo_grid.load(photos)

        # Thumbnails start immediately, top of the grid first; results land via
        # GLib.idle_add in the thumbnailer.
        def on_thumb(photo: PhotoFile, pixbuf) -> None:
            self._on_thumb_ready(photo, pixbuf, gen)

        def on_preview(photo: PhotoFile, pixbuf) -> None:
            self._on_preview_ready(photo, pixbuf, gen)

        for photo in photos:
            self._thumbnailer.request(photo, on_thumb, on_preview)
        self._thumb_done = 0
        self._thumb_total = sum(1 for p in photos if not p.is_video)
        if load_details:
            self._meta_done = 0
            self._meta_total = sum(1 for p in photos if not p.is_video)

        # First scanned photo seeds the rename preview.
        self._rename_bar.set_sample(photos[0] if photos else None)
        self._transition(WindowState.SCANNED)
        self._update_selection_label()
        self._update_progress()
        self._refresh_ready_state()
        return False  # for GLib.idle_add: fire once

    def _load_metadata(self, photos: list[PhotoFile], gen: int) -> None:
        """Worker-thread side: read EXIF in parallel, posting results in
        batches so the main loop isn't flooded."""
        todo = [p for p in photos if not p.is_video]
        if not todo:
            return
        batch: list[tuple[PhotoFile, PhotoMetadata]] = []
        last_post = time.monotonic()
        with ThreadPoolExecutor(max_workers=_METADATA_WORKERS) as pool:
            futures = {pool.submit(self._metadata_fn, p.path): p for p in todo}
            for future in as_completed(futures):
                if gen != self._scan_gen:
                    for f in futures:
                        f.cancel()
                    return
                try:
                    meta = future.result()
                except Exception as err:  # noqa: BLE001 — one bad file mustn't stall the rest
                    logger.warning("metadata failed for %s: %s", futures[future].path, err)
                    meta = PhotoMetadata()
                batch.append((futures[future], meta))
                now = time.monotonic()
                if (
                    len(batch) >= _METADATA_BATCH_SIZE
                    or now - last_post >= _METADATA_BATCH_SECONDS
                ):
                    self._post_to_main(self._on_metadata_batch, batch, gen)
                    batch, last_post = [], now
        if batch:
            self._post_to_main(self._on_metadata_batch, batch, gen)

    def _on_metadata_batch(
        self, batch: list[tuple[PhotoFile, PhotoMetadata]], gen: int
    ) -> bool:
        if gen != self._scan_gen:
            return False
        for photo, meta in batch:
            photo.metadata = meta
            self._photo_grid.refresh_photo(photo)
        self._meta_done += len(batch)
        if self._meta_done >= self._meta_total and self._photos:
            # Details are complete: refresh the preview with real EXIF.
            self._rename_bar.set_sample(self._photos[0])
        self._update_progress()
        self._refresh_ready_state()
        return False

    def _update_progress(self) -> None:
        """Single place that renders the status strip and the import gate."""
        details_pending = self._meta_done < self._meta_total
        thumbs_pending = self._thumb_done < self._thumb_total
        self._import_bar.set_details_ready(not details_pending)

        if not details_pending and not thumbs_pending:
            self._scan_status.hide_status()
            return

        parts = [f"{len(self._photos):,} files found"]
        if details_pending:
            parts.append(f"reading details {self._meta_done:,} / {self._meta_total:,}")
        if thumbs_pending:
            parts.append(f"thumbnails {self._thumb_done:,} / {self._thumb_total:,}")
        total = self._meta_total + self._thumb_total
        done = self._meta_done + self._thumb_done
        self._scan_status.show_progress(" · ".join(parts), done / total if total else 0.0)

    def _on_preview_ready(self, photo: PhotoFile, pixbuf, gen: Optional[int] = None) -> None:
        """Quick low-res thumbnail; the full one replaces it later. Not counted
        towards progress."""
        if gen is not None and gen != self._scan_gen:
            return
        if pixbuf is not None and photo.thumbnail is None:
            photo.thumbnail = pixbuf
            self._photo_grid.refresh_photo(photo)

    def _on_thumb_ready(self, photo: PhotoFile, pixbuf, gen: Optional[int] = None) -> None:
        if gen is not None and gen != self._scan_gen:
            return
        if pixbuf is not None:
            photo.thumbnail = pixbuf
            # Repaint the on-screen tile immediately; off-screen tiles read the
            # new thumbnail on their next bind.
            self._photo_grid.refresh_photo(photo)
        self._thumb_done += 1
        self._update_progress()

    # ===== destination / pattern / move mode =====

    def _on_dest_selected(self, _bar: DestBar, path_str: str) -> None:
        # Update the working destination only; persistence is deferred until an
        # import completes so the remembered folder always reflects the last
        # place we actually imported to.
        self._destination = path_str
        self._import_bar.set_destination_set(True)
        self._refresh_ready_state()

    def _on_pattern_changed(self, _bar: RenameBar, pattern: str) -> None:
        self._settings.pattern = pattern
        self._save_settings_fn(self._settings)
        self._import_bar.set_pattern_set(bool(pattern))
        self._refresh_ready_state()

    def _on_move_mode_changed(self, _bar: ImportBar, value: bool) -> None:
        self._settings.move_mode = value
        self._save_settings_fn(self._settings)

    def _on_stream_route_changed(self, _bar: StreamRouteBar) -> None:
        # Persist stream routes immediately (like move_mode / pattern); a valid
        # route can still fail readiness until its destination/pattern is set.
        self._settings.raw = self._raw_bar.to_route()
        self._settings.video = self._video_bar.to_route()
        self._save_settings_fn(self._settings)
        self._import_bar.set_streams_ready(self._streams_ready())
        self._refresh_ready_state()

    def _streams_ready(self) -> bool:
        return self._raw_bar.is_valid() and self._video_bar.is_valid()

    # ===== selection =====

    def _on_selection_changed(self, _grid: PhotoGrid) -> None:
        self._update_selection_label()
        self._refresh_ready_state()

    def _update_selection_label(self) -> None:
        selected = len(self._photo_grid.selected_photos)
        total = len(self._photos)
        self._selection_label.set_text(f"{selected} of {total} selected")
        self._import_bar.set_selection_count(selected)

    def _refresh_ready_state(self) -> None:
        if self._state in (WindowState.CONFLICT_REVIEW, WindowState.IMPORTING):
            return
        selected = self._photo_grid.selected_photos
        has_dest = bool(self._destination)
        has_pattern = bool(self._settings.pattern)
        streams_ok = self._streams_ready()
        details_ok = self._meta_done >= self._meta_total
        if (
            selected
            and details_ok
            and has_dest
            and has_pattern
            and streams_ok
            and self._state is not WindowState.IDLE
        ):
            self._transition(WindowState.READY_TO_IMPORT)
        elif self._state is WindowState.READY_TO_IMPORT:
            self._transition(WindowState.SCANNED)

    # ===== import flow =====

    def _on_import_requested(self, _bar: ImportBar) -> None:
        config = self._current_config()
        if config is None:
            return
        selected = self._photo_grid.selected_photos
        if not selected:
            return

        if config.move_mode:
            self._confirm_move(len(selected), lambda: self._begin_plan(selected, config))
        else:
            self._begin_plan(selected, config)

    def _current_config(self) -> Optional[ImportConfig]:
        if not self._destination or not self._settings.pattern:
            return None
        raw = self._raw_bar.to_route()
        video = self._video_bar.to_route()
        return ImportConfig(
            destination=Path(self._destination),
            pattern=self._settings.pattern,
            move_mode=self._settings.move_mode,
            raw_destination=_route_destination(raw),
            video_destination=_route_destination(video),
        )

    def _confirm_move(self, count: int, on_yes: Callable[[], None]) -> None:
        dialog = Adw.AlertDialog(
            heading="Move Files?",
            body=(
                f"This will delete {count} files from the source after transfer.\n"
                "This cannot be undone."
            ),
        )
        dialog.add_response(_MOVE_RESPONSE_CANCEL, "Cancel")
        dialog.add_response(_MOVE_RESPONSE_MOVE, "Move Files")
        dialog.set_response_appearance(
            _MOVE_RESPONSE_MOVE, Adw.ResponseAppearance.SUGGESTED
        )
        dialog.set_default_response(_MOVE_RESPONSE_CANCEL)
        dialog.set_close_response(_MOVE_RESPONSE_CANCEL)

        def on_response(d, response_id):
            d.close()
            if response_id == _MOVE_RESPONSE_MOVE:
                on_yes()

        dialog.connect("response", on_response)
        dialog.present(self)

    def _begin_plan(self, photos: list[PhotoFile], config: ImportConfig) -> None:
        plan = conflicts_mod.build_plan(photos, config)
        conflict_entries = conflicts_mod.conflicts(plan)
        if not conflict_entries:
            self._start_import(plan, config)
            return

        self._pending_plan = plan
        self._pending_config = config
        self._transition(WindowState.CONFLICT_REVIEW)
        self._show_policy_dialog(conflict_entries)

    def _show_policy_dialog(self, conflict_entries: list[PlannedFile]) -> None:
        dialog = ConflictPolicyDialog(len(conflict_entries))

        def on_response(d: ConflictPolicyDialog, response_id: str):
            policy = d.chosen_policy
            d.close()
            self._on_policy_chosen(response_id, policy, conflict_entries)

        dialog.connect("response", on_response)
        dialog.present(self)

    def _on_policy_chosen(
        self,
        response_id: str,
        policy: ConflictPolicy,
        conflict_entries: list[PlannedFile],
    ) -> None:
        if response_id != RESPONSE_CONTINUE:
            self._discard_pending_and_return_to_ready()
            return
        if policy is ConflictPolicy.DECIDE_EACH:
            self._start_compare_loop(conflict_entries)
        else:
            conflicts_mod.apply_policy(self._pending_plan, policy)
            self._start_import(self._pending_plan, self._pending_config)

    # ===== per-file decide loop =====

    def _start_compare_loop(self, conflict_entries: list[PlannedFile]) -> None:
        self._compare_queue = list(conflict_entries)
        self._compare_decisions = {}
        self._compare_total = len(self._compare_queue)
        self._compare_dialog = self._build_compare_dialog(self._compare_total)
        self._compare_dialog.connect("decision", self._on_compare_decision)
        self._compare_dialog.connect("cancelled", self._on_compare_cancelled)
        self._show_next_compare()
        self._compare_dialog.present()

    def _build_compare_dialog(self, total: int) -> ConflictCompareDialog:
        # Extracted so tests can override and inject a fake dialog.
        return ConflictCompareDialog(total, parent=self)

    def _show_next_compare(self) -> None:
        current = self._compare_queue[0]
        current_index = self._compare_total - len(self._compare_queue) + 1
        # dest_thumb=None — the dialog falls back to image-missing per FR-51.
        # A future enhancement could generate it via the thumbnailer.
        self._compare_dialog.show_pair(
            current.photo, current.dest, None, current_index
        )

    def _on_compare_decision(
        self,
        _dialog: ConflictCompareDialog,
        decision: CompareDecision,
    ) -> None:
        current = self._compare_queue.pop(0)
        current_src = current.photo.path

        if decision is CompareDecision.SKIP:
            self._compare_decisions[current_src] = FileResolution.SKIP
        elif decision is CompareDecision.OVERWRITE:
            self._compare_decisions[current_src] = FileResolution.OVERWRITE
        elif decision is CompareDecision.SKIP_ALL_REMAINING:
            self._compare_decisions[current_src] = FileResolution.SKIP
            for remaining in self._compare_queue:
                self._compare_decisions[remaining.photo.path] = FileResolution.SKIP
            self._compare_queue.clear()
        elif decision is CompareDecision.OVERWRITE_ALL_REMAINING:
            self._compare_decisions[current_src] = FileResolution.OVERWRITE
            for remaining in self._compare_queue:
                self._compare_decisions[remaining.photo.path] = FileResolution.OVERWRITE
            self._compare_queue.clear()

        if self._compare_queue:
            self._show_next_compare()
        else:
            self._close_compare_dialog()
            conflicts_mod.apply_policy(
                self._pending_plan,
                ConflictPolicy.DECIDE_EACH,
                self._compare_decisions,
            )
            self._start_import(self._pending_plan, self._pending_config)

    def _on_compare_cancelled(self, _dialog: ConflictCompareDialog) -> None:
        self._compare_queue.clear()
        self._compare_decisions = {}
        self._close_compare_dialog()
        self._discard_pending_and_return_to_ready()

    def _close_compare_dialog(self) -> None:
        if self._compare_dialog is not None:
            self._compare_dialog.close()
            self._compare_dialog = None

    def _discard_pending_and_return_to_ready(self) -> None:
        self._pending_plan = []
        self._pending_config = None
        self._transition(WindowState.READY_TO_IMPORT)

    # ===== import thread =====

    def _start_import(self, plan: list[PlannedFile], config: ImportConfig) -> None:
        # Don't let background thumbnail sharpening compete with the copy for
        # the drive's bandwidth.
        self._thumbnailer.cancel_pending()
        self._scan_status.hide_status()
        self._transition(WindowState.IMPORTING)
        self._import_bar.start_progress(total=len(plan))

        def progress_cb(event: ProgressEvent) -> None:
            self._post_to_main(self._import_bar.update_progress, event)

        def worker() -> None:
            try:
                result = self._importer_fn(plan, config, progress_cb)
            except Exception as err:  # noqa: BLE001 — surface any unexpected failure
                logger.exception("import worker crashed")
                result = ImportResult(failed=[(Path("(import)"), str(err))])
            self._post_to_main(self._on_import_complete, result, config)

        self._run_in_thread(worker)

    def _on_import_complete(self, result: ImportResult, config: ImportConfig) -> bool:
        self._import_bar.end_progress()
        # Remember the folder we just imported to as the default starting point
        # for next time.
        self._settings.destination = str(config.destination)
        self._save_settings_fn(self._settings)
        self._transition(WindowState.COMPLETE)
        self._show_completion(result, config)
        return False

    # ===== completion =====

    def _show_completion(self, result: ImportResult, config: ImportConfig) -> None:
        source = self._source_bar.path
        device = self._find_device_fn(source) if source is not None else None

        heading, body = _build_completion_text(result, config)
        dialog = Adw.AlertDialog(heading=heading, body=body)
        if device is not None:
            dialog.add_response(_COMPLETE_RESPONSE_EJECT, "Eject Drive")
        dialog.add_response(_COMPLETE_RESPONSE_DONE, "Done")
        dialog.set_default_response(_COMPLETE_RESPONSE_DONE)
        dialog.set_close_response(_COMPLETE_RESPONSE_DONE)

        def on_response(d, response_id):
            d.close()
            self._handle_completion_response(response_id, source)

        dialog.connect("response", on_response)
        dialog.present(self)

    def _handle_completion_response(
        self, response_id: str, source: Optional[Path]
    ) -> None:
        # Adw.AlertDialog closes itself once a response fires, so we run the
        # eject inline and always reset to idle — the window must never be left
        # stranded in the COMPLETE state (which freezes every input widget).
        if response_id == _COMPLETE_RESPONSE_EJECT and source is not None:
            ok, message = self._eject_fn(source)
            self._show_eject_result(ok, message)
        self._reset_to_idle()

    def _show_eject_result(self, ok: bool, message: str) -> None:
        dialog = Adw.AlertDialog(
            heading="Drive Ejected" if ok else "Eject Failed",
            body="The drive is safe to remove." if ok else message,
        )
        dialog.add_response(_COMPLETE_RESPONSE_DONE, "OK")
        dialog.set_default_response(_COMPLETE_RESPONSE_DONE)
        dialog.set_close_response(_COMPLETE_RESPONSE_DONE)
        dialog.connect("response", lambda d, _r: d.close())
        dialog.present(self)

    def _reset_to_idle(self) -> None:
        self._begin_generation()
        self._scan_status.hide_status()
        self._photos = []
        self._photo_grid.load([])
        self._source_bar.set_path(None)
        self._rename_bar.set_sample(None)
        self._update_selection_label()
        self._transition(WindowState.IDLE)

    # ===== shutdown =====

    def shutdown(self) -> None:
        self._scan_gen += 1  # stops the metadata worker
        self._thumbnailer.shutdown()


# ===== module-level helpers (pure / testable) =====

def _build_completion_text(
    result: ImportResult, config: Optional[ImportConfig] = None
) -> tuple[str, str]:
    """Format the heading + body for the completion dialog."""
    transferred = len(result.succeeded)
    lines = [
        f"{transferred} files transferred ({humanize.naturalsize(result.total_bytes)})"
    ]
    breakdown = _stream_breakdown(result.succeeded, config)
    if breakdown:
        lines.append("")
        lines.extend(breakdown)
    if result.skipped:
        lines.append(f"{len(result.skipped)} files skipped (existing kept)")
    if result.failed:
        n = len(result.failed)
        lines.append(f"⚠ {n} file{'s' if n != 1 else ''} failed:")
        for path, err in result.failed[:5]:
            lines.append(f"  {path.name} — {err}")
        if n > 5:
            lines.append(f"  …and {n - 5} more")
    return "Import Complete", "\n".join(lines)


def _stream_breakdown(
    succeeded: list[Path], config: Optional[ImportConfig]
) -> list[str]:
    """Per-target 'N stream → root' lines, only when a stream override was used."""
    if config is None:
        return []
    if config.raw_destination is None and config.video_destination is None:
        return []

    labels = {
        conflicts_mod.TARGET_MAIN: "standard",
        conflicts_mod.TARGET_RAW: "RAW",
        conflicts_mod.TARGET_VIDEO: "video",
    }
    counts: dict[str, int] = {}
    for source in succeeded:
        target = conflicts_mod.classify(source, config)
        counts[target] = counts.get(target, 0) + 1

    lines: list[str] = []
    for target in (conflicts_mod.TARGET_MAIN, conflicts_mod.TARGET_RAW, conflicts_mod.TARGET_VIDEO):
        if not counts.get(target):
            continue
        root = conflicts_mod.target_root(target, config)
        lines.append(f"{counts[target]} {labels[target]} → {root}")
    return lines


def _route_destination(route: settings_mod.StreamRoute) -> Optional[Path]:
    if route.enabled and route.destination:
        return Path(route.destination)
    return None


def _spawn_daemon_thread(target: Callable[[], None]) -> None:
    threading.Thread(target=target, daemon=True).start()
