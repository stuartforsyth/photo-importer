from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Callable

import gi
import pytest

gi.require_version("Adw", "1")
gi.require_version("Gtk", "4.0")

from gi.repository import Adw, Gtk  # noqa: E402

from photo_importer import settings as settings_mod
from photo_importer.models import (
    ConflictPolicy,
    FileResolution,
    ImportConfig,
    ImportResult,
    PhotoFile,
    PhotoMetadata,
    PlannedFile,
)
from photo_importer.widgets.conflict_compare_dialog import CompareDecision
from photo_importer.widgets.conflict_dialog import (
    RESPONSE_CANCEL,
    RESPONSE_CONTINUE,
)
from photo_importer.window import (
    _COMPLETE_RESPONSE_DONE,
    _COMPLETE_RESPONSE_EJECT,
    MainWindow,
    WindowState,
    _build_completion_text,
)


@pytest.fixture(scope="module", autouse=True)
def _gtk_init():
    if not Gtk.init_check():
        pytest.skip("no display available for GTK widget tests")
    Adw.init()


# ----- helpers / fixtures -----

class _FakeThumbnailer:
    def __init__(self) -> None:
        self.requests: list[PhotoFile] = []
        self.shutdown_called = False

    def request(self, photo, callback, on_preview=None) -> None:
        self.requests.append(photo)

    def cancel_pending(self) -> None:
        self.cancelled = getattr(self, "cancelled", 0) + 1

    def shutdown(self) -> None:
        self.shutdown_called = True


def _photo(name: str, *, is_video: bool = False, dt: datetime | None = None) -> PhotoFile:
    return PhotoFile(
        path=Path("/src") / name,
        metadata=PhotoMetadata(capture_dt=dt),
        is_video=is_video,
    )


def _make_window(
    *,
    photos: list[PhotoFile] | None = None,
    settings: settings_mod.AppSettings | None = None,
    importer_fn: Callable | None = None,
    eject_fn: Callable | None = None,
    find_device_fn: Callable | None = None,
) -> tuple[MainWindow, _FakeThumbnailer, list]:
    """Construct a MainWindow with stubbed worker boundaries.

    Returns (window, thumbnailer_stub, saved_settings_log).
    """
    saved: list = []
    thumb = _FakeThumbnailer()
    paths = [p.path for p in (photos or [])]
    photo_by_path = {p.path: p for p in (photos or [])}

    win = MainWindow(
        application=None,
        settings=settings or settings_mod.AppSettings(),
        thumbnailer=thumb,
        scanner_fn=lambda _src, _on_found=None: paths,
        metadata_fn=lambda p: photo_by_path[p].metadata if p in photo_by_path else PhotoMetadata(),
        importer_fn=importer_fn or (lambda plan, cfg, cb: ImportResult()),
        eject_fn=eject_fn or (lambda p: (True, "")),
        find_device_fn=find_device_fn or (lambda p: None),
        save_settings_fn=saved.append,
        run_in_thread=lambda fn: fn(),  # inline — no real threads
        post_to_main=lambda fn, *args: fn(*args),  # call inline, skip the loop
    )
    return win, thumb, saved


# ===== construction & initial state =====

def test_window_constructs_in_idle_state():
    win, _, _ = _make_window()
    assert win._state is WindowState.IDLE


def test_window_loads_settings_into_widgets():
    s = settings_mod.AppSettings(
        destination="/home/user/Photos",
        pattern="{year}/{original}",
        move_mode=True,
    )
    win, _, _ = _make_window(settings=s)
    assert win._dest_bar.path == Path("/home/user/Photos")
    assert win._rename_bar.pattern == "{year}/{original}"
    assert win._import_bar.move_mode is True


# ===== _apply_state =====

@pytest.mark.parametrize("state", list(WindowState))
def test_apply_state_does_not_crash_for_any_state(state):
    win, _, _ = _make_window()
    win._apply_state(state)  # smoke test


def test_apply_state_disables_inputs_while_importing():
    win, _, _ = _make_window()
    win._apply_state(WindowState.IMPORTING)
    assert not win._source_bar.get_sensitive()
    assert not win._dest_bar.get_sensitive()
    assert not win._rename_bar.get_sensitive()
    assert not win._photo_grid.get_sensitive()


def test_apply_state_re_enables_inputs_when_returning_to_idle():
    win, _, _ = _make_window()
    win._apply_state(WindowState.IMPORTING)
    win._apply_state(WindowState.IDLE)
    assert win._source_bar.get_sensitive()
    assert win._dest_bar.get_sensitive()
    assert win._rename_bar.get_sensitive()
    assert win._photo_grid.get_sensitive()


# ===== scan flow =====

def test_source_selection_populates_grid_and_transitions_to_scanned():
    photos = [_photo("A.JPG"), _photo("B.JPG")]
    win, thumb, _ = _make_window(photos=photos)
    win._on_source_selected(win._source_bar, "/media/ssd")
    assert len(win._photos) == 2
    assert win._state is WindowState.SCANNED


def test_scan_requests_thumbnail_for_each_photo():
    photos = [_photo("A.JPG"), _photo("B.JPG"), _photo("C.MP4", is_video=True)]
    win, thumb, _ = _make_window(photos=photos)
    win._on_source_selected(win._source_bar, "/media/ssd")
    # Video files are submitted too — the Thumbnailer itself handles the skip.
    assert len(thumb.requests) == 3


def test_first_scanned_photo_seeds_rename_preview():
    photos = [_photo("A.JPG", dt=datetime(2024, 1, 1))]
    settings = settings_mod.AppSettings(pattern="{year}/{original}")
    win, _, _ = _make_window(photos=photos, settings=settings)
    win._on_source_selected(win._source_bar, "/media/ssd")
    assert "A.JPG" in win._rename_bar._preview.get_text()


def test_empty_scan_leaves_grid_empty_but_transitions_to_scanned():
    win, _, _ = _make_window(photos=[])
    win._on_source_selected(win._source_bar, "/media/ssd")
    assert win._photos == []
    assert win._state is WindowState.SCANNED


# ===== selection / config triggers READY_TO_IMPORT =====

def _scan_into(win):
    win._on_scan_complete([_photo("A.JPG"), _photo("B.JPG")])


def test_full_config_plus_selection_reaches_ready_to_import():
    s = settings_mod.AppSettings(
        destination="/dest", pattern="{original}", move_mode=False
    )
    win, _, _ = _make_window(settings=s)
    _scan_into(win)
    win._photo_grid.select_all()
    assert win._state is WindowState.READY_TO_IMPORT


def test_deselecting_returns_to_scanned():
    s = settings_mod.AppSettings(destination="/dest", pattern="{original}")
    win, _, _ = _make_window(settings=s)
    _scan_into(win)
    win._photo_grid.select_all()
    assert win._state is WindowState.READY_TO_IMPORT
    win._photo_grid.deselect_all()
    assert win._state is WindowState.SCANNED


def test_destination_change_updates_working_value_but_does_not_persist():
    # Picking a folder must NOT persist it — the remembered starting point only
    # updates once an import completes.
    win, _, saved = _make_window()
    saves_before = len(saved)
    win._on_dest_selected(win._dest_bar, "/new/dest")
    assert win._destination == "/new/dest"
    assert win._settings.destination == ""  # untouched
    assert len(saved) == saves_before  # picking a folder writes nothing


def test_destination_persists_on_import_complete():
    s = settings_mod.AppSettings(pattern="{original}")
    photos = [_photo("A.JPG")]
    win, _, saved = _make_window(photos=photos, settings=s)
    _scan_into(win)
    win._on_dest_selected(win._dest_bar, "/media/ssd/Trip")
    win._photo_grid.select_all()
    win._begin_plan(win._photo_grid.selected_photos, win._current_config())
    assert win._state is WindowState.COMPLETE
    assert win._settings.destination == "/media/ssd/Trip"
    assert saved and saved[-1] is win._settings


def test_pattern_change_persists_and_updates_readiness():
    win, _, saved = _make_window()
    win._on_pattern_changed(win._rename_bar, "{original}")
    assert win._settings.pattern == "{original}"
    assert saved


def test_move_mode_change_persists():
    win, _, saved = _make_window()
    win._on_move_mode_changed(win._import_bar, True)
    assert win._settings.move_mode is True


# ===== import: no conflicts → IMPORTING → COMPLETE =====

def test_import_with_no_conflicts_runs_importer_inline():
    captured_plan: list = []

    def fake_importer(plan, config, on_progress):
        captured_plan.extend(plan)
        return ImportResult(succeeded=[p.dest for p in plan], total_bytes=100)

    s = settings_mod.AppSettings(destination="/nowhere", pattern="{original}")
    photos = [_photo("A.JPG")]
    win, _, _ = _make_window(
        photos=photos, settings=s, importer_fn=fake_importer
    )
    _scan_into(win)
    win._photo_grid.select_all()
    # Trigger import directly via the handler (skips Move confirm).
    win._begin_plan(win._photo_grid.selected_photos, win._current_config())
    assert len(captured_plan) == 2  # both photos scanned in
    assert win._state is WindowState.COMPLETE


def test_completion_eject_response_ejects_and_returns_to_idle():
    calls: list = []
    win, _, _ = _make_window(eject_fn=lambda p: (calls.append(p), (True, ""))[1])
    win._transition(WindowState.COMPLETE)
    win._handle_completion_response(_COMPLETE_RESPONSE_EJECT, Path("/media/ssd"))
    assert calls == [Path("/media/ssd")]
    # Regression: the eject path must not strand the window in COMPLETE.
    assert win._state is WindowState.IDLE


def test_completion_done_response_returns_to_idle_without_ejecting():
    calls: list = []
    win, _, _ = _make_window(eject_fn=lambda p: (calls.append(p), (True, ""))[1])
    win._transition(WindowState.COMPLETE)
    win._handle_completion_response(_COMPLETE_RESPONSE_DONE, Path("/media/ssd"))
    assert calls == []
    assert win._state is WindowState.IDLE


# ===== conflict resolution flow =====

def _planned(name: str, exists: bool = True) -> PlannedFile:
    p = _photo(name)
    return PlannedFile(
        photo=p,
        dest=Path("/dest") / name,
        exists=exists,
        resolution=FileResolution.OVERWRITE,
    )


def test_policy_cancel_returns_to_ready_to_import():
    win, _, _ = _make_window(
        settings=settings_mod.AppSettings(destination="/dest", pattern="{original}")
    )
    win._pending_plan = [_planned("A.JPG")]
    win._pending_config = ImportConfig(Path("/dest"), "{original}", False)
    win._transition(WindowState.CONFLICT_REVIEW)
    win._on_policy_chosen(
        RESPONSE_CANCEL, ConflictPolicy.DECIDE_EACH, win._pending_plan
    )
    assert win._state is WindowState.READY_TO_IMPORT
    assert win._pending_plan == []
    assert win._pending_config is None


def test_bulk_policy_applies_and_starts_import():
    captured: dict = {}

    def fake_importer(plan, config, on_progress):
        captured["plan"] = plan
        return ImportResult()

    win, _, _ = _make_window(importer_fn=fake_importer)
    p1 = _planned("A.JPG")
    p2 = _planned("B.JPG")
    win._pending_plan = [p1, p2]
    win._pending_config = ImportConfig(Path("/dest"), "{original}", False)
    win._on_policy_chosen(RESPONSE_CONTINUE, ConflictPolicy.SKIP_ALL, [p1, p2])
    assert captured["plan"][0].resolution is FileResolution.SKIP
    assert captured["plan"][1].resolution is FileResolution.SKIP


# ===== per-file decide loop (testable without a live dialog) =====

class _FakeCompareDialog:
    def __init__(self, total):
        self.total = total
        self.shown: list[tuple] = []
        self.presented = False
        self.closed = False
        self._handlers: dict[str, list] = {"decision": [], "cancelled": []}

    def connect(self, signal, handler):
        self._handlers[signal].append(handler)

    def show_pair(self, source, dest, dest_thumb, current_index):
        self.shown.append((source, dest, current_index))

    def present(self):
        self.presented = True

    def close(self):
        self.closed = True

    def emit_decision(self, decision):
        for h in self._handlers["decision"]:
            h(self, decision)

    def emit_cancelled(self):
        for h in self._handlers["cancelled"]:
            h(self)


def _patch_compare_dialog(win, fake):
    win._build_compare_dialog = lambda total: fake  # type: ignore[method-assign]


def test_decide_each_per_file_skip_then_overwrite_calls_importer_with_decisions():
    captured = {}

    def fake_importer(plan, cfg, cb):
        captured["plan"] = plan
        return ImportResult()

    win, _, _ = _make_window(importer_fn=fake_importer)
    p1 = _planned("A.JPG")
    p2 = _planned("B.JPG")
    win._pending_plan = [p1, p2]
    win._pending_config = ImportConfig(Path("/dest"), "{original}", False)

    fake = _FakeCompareDialog(total=2)
    _patch_compare_dialog(win, fake)
    win._start_compare_loop([p1, p2])
    assert fake.presented is True
    assert fake.shown[0][2] == 1  # first showing is "1 of 2"

    fake.emit_decision(CompareDecision.SKIP)
    assert fake.shown[1][2] == 2  # advances

    fake.emit_decision(CompareDecision.OVERWRITE)
    # All decided → dialog closed and importer called
    assert fake.closed is True
    assert captured["plan"][0].resolution is FileResolution.SKIP
    assert captured["plan"][1].resolution is FileResolution.OVERWRITE


def test_skip_all_remaining_short_circuits_queue():
    captured = {}

    def fake_importer(plan, cfg, cb):
        captured["plan"] = plan
        return ImportResult()

    win, _, _ = _make_window(importer_fn=fake_importer)
    plan = [_planned("A.JPG"), _planned("B.JPG"), _planned("C.JPG")]
    win._pending_plan = list(plan)
    win._pending_config = ImportConfig(Path("/dest"), "{original}", False)

    fake = _FakeCompareDialog(total=3)
    _patch_compare_dialog(win, fake)
    win._start_compare_loop(plan)
    # First conflict only — Skip All Remaining short-circuits the rest.
    fake.emit_decision(CompareDecision.SKIP_ALL_REMAINING)
    assert fake.closed is True
    for entry in captured["plan"]:
        assert entry.resolution is FileResolution.SKIP


def test_overwrite_all_remaining_short_circuits_queue():
    captured = {}

    def fake_importer(plan, cfg, cb):
        captured["plan"] = plan
        return ImportResult()

    win, _, _ = _make_window(importer_fn=fake_importer)
    plan = [_planned("A.JPG"), _planned("B.JPG"), _planned("C.JPG")]
    win._pending_plan = list(plan)
    win._pending_config = ImportConfig(Path("/dest"), "{original}", False)

    fake = _FakeCompareDialog(total=3)
    _patch_compare_dialog(win, fake)
    win._start_compare_loop(plan)
    fake.emit_decision(CompareDecision.OVERWRITE_ALL_REMAINING)
    assert fake.closed is True
    for entry in captured["plan"]:
        assert entry.resolution is FileResolution.OVERWRITE


def test_compare_cancel_returns_to_ready_and_discards_decisions():
    win, _, _ = _make_window()
    plan = [_planned("A.JPG"), _planned("B.JPG")]
    win._pending_plan = list(plan)
    win._pending_config = ImportConfig(Path("/dest"), "{original}", False)

    fake = _FakeCompareDialog(total=2)
    _patch_compare_dialog(win, fake)
    win._start_compare_loop(plan)
    fake.emit_decision(CompareDecision.SKIP)  # record one decision
    fake.emit_cancelled()
    assert win._state is WindowState.READY_TO_IMPORT
    assert win._compare_decisions == {}
    assert win._compare_queue == []


# ===== completion message =====

def test_completion_text_with_only_transferred():
    result = ImportResult(
        succeeded=[Path("/d/a.jpg"), Path("/d/b.jpg")],
        total_bytes=2 * 1024 * 1024,
    )
    heading, body = _build_completion_text(result)
    assert heading == "Import Complete"
    assert "2 files transferred" in body
    assert "MB" in body
    assert "skipped" not in body
    assert "failed" not in body


def test_completion_text_with_skipped():
    result = ImportResult(
        succeeded=[Path("/d/a.jpg")],
        skipped=[Path("/s/x.jpg"), Path("/s/y.jpg")],
        total_bytes=1024,
    )
    _, body = _build_completion_text(result)
    assert "2 files skipped (existing kept)" in body


def test_completion_text_with_failures():
    result = ImportResult(
        succeeded=[],
        failed=[(Path("/s/bad.jpg"), "permission denied")],
        total_bytes=0,
    )
    _, body = _build_completion_text(result)
    assert "1 file failed" in body
    assert "bad.jpg" in body
    assert "permission denied" in body


def test_completion_text_truncates_long_failure_list():
    failed = [(Path(f"/s/x{i}.jpg"), "err") for i in range(8)]
    result = ImportResult(succeeded=[], failed=failed, total_bytes=0)
    _, body = _build_completion_text(result)
    assert "8 files failed" in body
    assert "…and 3 more" in body


# ===== per-stream routing (RAW / Video) =====

def test_enabling_stream_without_folder_blocks_import():
    s = settings_mod.AppSettings(destination="/dest", pattern="{original}")
    win, _, _ = _make_window(settings=s)
    _scan_into(win)
    win._photo_grid.select_all()
    assert win._state is WindowState.READY_TO_IMPORT

    # Turn on separate-RAW with no folder chosen → no longer ready.
    win._raw_bar._enable_switch.set_active(True)
    assert win._streams_ready() is False
    assert win._import_bar._import_btn.get_sensitive() is False
    assert win._state is not WindowState.READY_TO_IMPORT


def test_choosing_stream_folder_restores_readiness():
    s = settings_mod.AppSettings(destination="/dest", pattern="{original}")
    win, _, _ = _make_window(settings=s)
    _scan_into(win)
    win._photo_grid.select_all()
    win._raw_bar._enable_switch.set_active(True)
    assert win._streams_ready() is False

    win._raw_bar._set_path(Path("/archive"))
    win._raw_bar.emit("route-changed")
    assert win._streams_ready() is True
    assert win._state is WindowState.READY_TO_IMPORT


def test_current_config_carries_stream_overrides():
    s = settings_mod.AppSettings(destination="/dest", pattern="{original}")
    win, _, _ = _make_window(settings=s)
    win._raw_bar._enable_switch.set_active(True)
    win._raw_bar._set_path(Path("/archive"))
    win._video_bar._enable_switch.set_active(True)
    win._video_bar._set_path(Path("/media"))

    cfg = win._current_config()
    assert cfg.raw_destination == Path("/archive")
    assert cfg.video_destination == Path("/media")


def test_stream_route_change_persists_settings():
    win, _, saved = _make_window()
    win._raw_bar._enable_switch.set_active(True)
    assert win._settings.raw.enabled is True
    assert saved and saved[-1] is win._settings


def test_settings_restore_populates_stream_bars():
    s = settings_mod.AppSettings(
        destination="/d",
        raw=settings_mod.StreamRoute(enabled=True, destination="/archive"),
    )
    win, _, _ = _make_window(settings=s)
    assert win._raw_bar.enabled is True
    assert win._raw_bar.to_route().destination == "/archive"
    assert win._video_bar.enabled is False


def test_completion_text_shows_stream_breakdown():
    config = ImportConfig(
        Path("/main"), "{original}", False, raw_destination=Path("/archive")
    )
    result = ImportResult(
        succeeded=[Path("/src/A.JPG"), Path("/src/B.CR2")], total_bytes=1024
    )
    _, body = _build_completion_text(result, config)
    assert "1 standard → /main" in body
    assert "1 RAW → /archive" in body


def test_completion_text_no_breakdown_without_overrides():
    config = ImportConfig(Path("/main"), "{original}", False)
    result = ImportResult(succeeded=[Path("/src/A.JPG")], total_bytes=1024)
    _, body = _build_completion_text(result, config)
    assert "→" not in body


# ===== shutdown =====

def test_shutdown_propagates_to_thumbnailer():
    win, thumb, _ = _make_window()
    win.shutdown()
    assert thumb.shutdown_called is True


# ===== streaming scan: grid first, details + thumbnails behind =====

def _staged_window(n=3):
    s = settings_mod.AppSettings(destination="/dest", pattern="{original}")
    win, thumb, _ = _make_window(settings=s)
    photos = [_photo(f"IMG_{i}.JPG") for i in range(n)]
    win._scan_gen += 1
    win._on_scan_complete(photos, win._scan_gen, True)
    return win, thumb, photos


def test_grid_appears_before_metadata_loads():
    win, thumb, photos = _staged_window()
    assert win._state is WindowState.SCANNED
    assert len(thumb.requests) == 3           # thumbnails already requested
    assert win._scan_status.get_visible()
    assert "3 files found" in win._scan_status.text
    assert "reading details 0 / 3" in win._scan_status.text


def test_import_blocked_until_details_finish():
    win, _, photos = _staged_window()
    win._photo_grid.select_all()
    assert win._state is not WindowState.READY_TO_IMPORT
    assert win._import_bar._import_btn.get_sensitive() is False

    win._on_metadata_batch([(p, PhotoMetadata()) for p in photos], win._scan_gen)
    assert win._state is WindowState.READY_TO_IMPORT
    assert win._import_bar._import_btn.get_sensitive() is True


def test_metadata_batch_updates_photos_and_progress():
    win, _, photos = _staged_window()
    dt = datetime(2026, 1, 2, 3, 4, 5)
    win._on_metadata_batch([(photos[0], PhotoMetadata(capture_dt=dt))], win._scan_gen)
    assert photos[0].metadata.capture_dt == dt
    assert "reading details 1 / 3" in win._scan_status.text


def test_status_hides_when_details_and_thumbnails_done():
    win, _, photos = _staged_window(2)
    win._on_metadata_batch([(p, PhotoMetadata()) for p in photos], win._scan_gen)
    assert win._scan_status.get_visible()     # thumbnails still pending
    for p in photos:
        win._on_thumb_ready(p, None, win._scan_gen)
    assert not win._scan_status.get_visible()


def test_progress_fraction_counts_details_and_thumbnails():
    win, _, photos = _staged_window(2)       # 2 details + 2 thumbs = 4 units
    win._on_metadata_batch([(photos[0], PhotoMetadata())], win._scan_gen)
    win._on_thumb_ready(photos[0], None, win._scan_gen)
    assert win._scan_status.fraction == pytest.approx(0.5)


def test_stale_scan_results_are_ignored():
    win, _, photos = _staged_window()
    stale = win._scan_gen
    win._begin_generation()                   # user picked another source
    win._on_metadata_batch([(photos[0], PhotoMetadata(camera_model="X"))], stale)
    win._on_thumb_ready(photos[0], None, stale)
    win._on_scan_complete([_photo("OLD.JPG")], stale, True)
    assert photos[0].metadata.camera_model is None
    assert win._thumb_done == 0
    assert win._photos == photos              # untouched by the stale completion


def test_new_scan_cancels_pending_thumbnails():
    win, thumb, _ = _make_window()
    win._on_source_selected(win._source_bar, "/media/ssd")
    assert thumb.cancelled >= 1


def test_scan_progress_message_shows_live_count():
    win, _, _ = _make_window()
    win._on_scan_found(1234, win._scan_gen)
    assert "1,234 files found" in win._scan_status.text
    assert win._scan_status.get_visible()


def test_metadata_worker_reads_every_photo_and_survives_failures():
    photos = [_photo(f"IMG_{i}.JPG") for i in range(30)]
    calls: list[Path] = []
    win, _, _ = _make_window()

    def flaky(path):
        calls.append(path)
        if path.name == "IMG_7.JPG":
            raise OSError("unreadable")
        return PhotoMetadata(camera_model="OK")

    win._metadata_fn = flaky
    win._scan_gen += 1
    win._on_scan_complete(photos, win._scan_gen, True)
    win._load_metadata(photos, win._scan_gen)

    assert len(calls) == 30
    assert win._meta_done == 30
    assert photos[7].metadata == PhotoMetadata()
    assert photos[8].metadata.camera_model == "OK"


def test_starting_import_cancels_background_thumbnails():
    win, thumb, _ = _make_window()
    before = getattr(thumb, "cancelled", 0)
    win._start_import([], ImportConfig(Path("/d"), "{original}", False))
    assert thumb.cancelled == before + 1
    assert not win._scan_status.get_visible()
