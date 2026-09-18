# Implementation Task List

Tasks are ordered by dependency. Each task must be complete (implementation + tests passing) before the next begins. No task may be started until the spec sections it references are approved.

Spec sign-off required before any coding begins: `requirements.md`, `design.md`, `ui.md`.

**Spec sign-off:** ✅ 2026-06-13 — requirements.md, design.md, ui.md approved (includes video import + destination conflict policy).

---

## Phase 1 — Project Scaffold

### TASK-01: Project scaffold
**Refs:** design §1  
**Deliverables:**
- `pyproject.toml` with dependencies: `PyGObject`, `rawpy`, `Pillow`, `exifread`
- Empty package structure (`photo_importer/`, `tests/`, `spec/`)
- `.gitignore`
- Runnable stub: `python -m photo_importer` opens a blank `Adw.ApplicationWindow`

**Acceptance criteria:**
- `pip install -e .` succeeds in a clean venv
- `python -m photo_importer` opens a window without errors

---

## Phase 2 — Core Logic (no UI dependency)

### TASK-02: `models.py` — data classes and enums
**Refs:** design §2  
**Deliverables:** `PhotoMetadata`, `PhotoFile`, `ImportConfig`, `ImportResult`, `PlannedFile` dataclasses; `ConflictPolicy`, `FileResolution` enums  
**Tests:** instantiation, field defaults, enum string values  
**Acceptance criteria:**
- All fields match spec; `thumb_state` defaults to `"pending"`; `is_video` defaults to `False`
- `ImportResult` has `succeeded`, `skipped`, `failed`, `total_bytes`
- `ConflictPolicy` includes `OVERWRITE_ALL`, `SKIP_ALL`, `KEEP_BOTH`, `DECIDE_EACH`
- `FileResolution` includes `OVERWRITE`, `SKIP`, `KEEP_BOTH`

---

### TASK-03: `core/scanner.py`
**Refs:** FR-03, FR-04, FR-05, FR-44, design §3.1  
**Deliverables:** `PHOTO_EXTENSIONS`, `VIDEO_EXTENSIONS`, `SUPPORTED_EXTENSIONS`, `is_video(path)`, `scan(source)`  
**Tests:**
- Returns sorted list of matching files
- Case-insensitive extension matching
- Photo and video files both discovered in a single scan
- `is_video()` returns True for each video extension, False for each photo extension
- Ignores non-media files
- Returns `[]` for non-existent path
- Handles permission errors without raising

---

### TASK-04: `core/metadata.py`
**Refs:** FR-08, FR-20, FR-46, design §3.2  
**Deliverables:** `extract(path) -> PhotoMetadata`  
**Tests:**
- JPEG with full EXIF → correct datetime and camera model
- JPEG with no EXIF → both fields `None`
- Unreadable file → both fields `None`, no raise
- RAW file with EXIF → correct datetime
- Video file (`.mp4`, `.mov`) → both fields `None`, no read attempt (extraction is skipped)

---

### TASK-05: `core/renamer.py`
**Refs:** FR-19–FR-26, design §3.4  
**Deliverables:** `expand(pattern, photo, sequence)`, `validate_pattern(pattern)`  
**Tests:**
- All tokens expand correctly with full metadata
- Missing capture_dt → date/time tokens → `"unknown"`
- Missing camera_model → `{camera}` → `"unknown"`
- `{sequence}` → zero-padded 4 digits
- Pattern with `/` produces relative Path with sub-directories
- Extension NOT included in output
- `validate_pattern` catches unknown token names
- `validate_pattern` returns `[]` for valid pattern

---

### TASK-06: `settings.py`
**Refs:** FR-43, design §3.7  
**Deliverables:** `AppSettings`, `load()`, `save()`  
**Tests:**
- Round-trip: save then load returns same values
- Missing file returns defaults
- Corrupt JSON returns defaults (no raise)
- Atomic write: simulate crash mid-write (replace .tmp), verify original intact

---

### TASK-07: `core/ejector.py`
**Refs:** FR-40–FR-42, design §3.6  
**Deliverables:** `find_device(mount_point)`, `eject(mount_point)`  
**Tests:**
- `find_device` parses `/proc/mounts` fixture correctly
- `find_device` returns `None` for unknown mount point
- `eject` returns `(False, ...)` when `udisksctl` absent (mock subprocess)
- `eject` returns `(True, "")` when `udisksctl` succeeds (mock subprocess)

---

### TASK-08: `core/importer.py`
**Refs:** FR-28–FR-38, FR-53, NFR-05, design §3.5, §6  
**Deliverables:** `sha256(path)`, `run_import(plan, config, on_progress)`  
**Tests:**
- Copy with `OVERWRITE` resolution and no existing dest: file created, source untouched
- Copy with `OVERWRITE` resolution and existing dest: dest replaced atomically via `.part` + `os.replace`
- Copy with `KEEP_BOTH` resolution and existing dest: `_1` suffix used
- Copy with `SKIP` resolution: dest untouched, source untouched (even in Move mode), recorded in `result.skipped`
- `KEEP_BOTH` exhaustion: 999 collisions → recorded in `failed`, original dest untouched
- Copy: SHA-256 verified
- Move: source deleted only for transferred files (not Skip)
- I/O error on copy: `.part` deleted, pre-existing dest untouched, recorded in `failed`, import continues
- Checksum mismatch: `.part` deleted, pre-existing dest untouched, recorded in `failed`
- `on_progress` called once per plan entry (transferred + skipped) with correct `current` count
- Total bytes excludes skipped files

---

### TASK-08a: `core/conflicts.py`
**Refs:** FR-36, FR-47–FR-50, FR-53, design §3.5a, §6  
**Deliverables:** `build_plan(photos, config)`, `conflicts(plan)`, `apply_policy(plan, policy, per_file_decisions=None)`  
**Tests:**
- `build_plan`: every entry has a resolved `dest`; `exists` reflects filesystem state at call time
- `build_plan`: intra-batch collision (two sources → same dest) → second entry gets `_1` suffix regardless of any future policy
- `conflicts`: returns exactly the entries with `exists == True`
- `apply_policy(OVERWRITE_ALL)`: every conflict's resolution becomes `OVERWRITE`
- `apply_policy(SKIP_ALL)`: every conflict's resolution becomes `SKIP`
- `apply_policy(KEEP_BOTH)`: every conflict's resolution becomes `KEEP_BOTH`
- `apply_policy(DECIDE_EACH, per_file_decisions={...})`: each conflict picks up its mapped resolution
- `apply_policy(DECIDE_EACH, per_file_decisions=None)` or missing key → raises `ValueError`
- Non-conflicting entries are never mutated

---

## Phase 3 — UI Widgets

### TASK-09: `widgets/photo_tile.py`
**Refs:** ui §3, §3.1  
**Deliverables:** `PhotoTile` — a `Gtk.Overlay` with picture, checkbox, caption  
**Acceptance criteria:**
- Displays photo placeholder (`image-missing`) when `thumbnail` is `None` and `is_video` is False
- Displays pixbuf when set
- Displays video placeholder (`video-x-generic-symbolic`) when `is_video` is True, regardless of `thumbnail`
- Caption shows `"Video"` instead of date for video tiles
- Checkbox reflects `selected` property
- Clicking tile toggles checkbox (same for photo and video tiles)
- Caption shows filename and date (or "No date") for photo tiles

---

### TASK-10: `widgets/photo_grid.py`
**Refs:** FR-06, FR-07, FR-12–FR-16, ui §2  
**Deliverables:** `PhotoGrid` widget wrapping `Gtk.GridView` + `Gtk.MultiSelection` over `Gio.ListStore`  
**Acceptance criteria:**
- `load(photos: list[PhotoFile])` populates the grid
- Clicking tile toggles selection
- `select_all()` / `deselect_all()` methods work
- `selected_photos` property returns currently selected list
- `on_selection_changed` signal emitted when selection changes
- Grid reflows columns on window resize

---

### TASK-11: `core/thumbnailer.py`
**Refs:** FR-07, FR-09, FR-10, FR-45, NFR-02, design §3.3  
**Deliverables:** `Thumbnailer` class  
**Acceptance criteria:**
- Requesting thumbnail for a real JPEG produces a 200×200 pixbuf via callback
- Requesting thumbnail for a real RAW produces pixbuf via embedded thumb
- Requesting thumbnail for a video file submits no work, invokes no callback, and sets `photo.thumb_state = "skipped"`
- Callback called on GTK main loop (verifiable via `GLib.MainContext.default().is_owner()`)
- Shutdown cancels pending jobs cleanly

---

### TASK-12: Config/settings widgets
**Refs:** FR-01, FR-02, FR-17, FR-18, FR-19–FR-25, ui §2  
**Deliverables:** `source_bar.py`, `dest_bar.py`, `rename_bar.py`  
**Acceptance criteria:**
- Source "Choose" button opens `Gtk.FileDialog` (folder mode) and updates label
- Destination "Choose" button similarly
- Pattern entry updates live preview on each keystroke
- Preview shows `"unknown"` for missing metadata fields
- Invalid tokens shown in red in the pattern entry (add CSS class `error`)

---

### TASK-12a: Conflict dialogs
**Refs:** FR-49–FR-52, ui §6a, §6b  
**Deliverables:** `widgets/conflict_dialog.py` (`ConflictPolicyDialog`), `widgets/conflict_compare_dialog.py` (`ConflictCompareDialog`)  
**Acceptance criteria:**
- `ConflictPolicyDialog(conflict_count)` shows the count in its body text
- Four radio options present; `DECIDE_EACH` is selected by default on every construction
- Cancel returns `None`; Continue returns the selected `ConflictPolicy`
- `ConflictCompareDialog` shows source + destination thumbnails, size (`humanize.naturalsize`), mtime, and absolute path side by side
- Title shows `1 of N` progress and updates per invocation
- Video tiles use the video placeholder on either side
- Failed thumbnail generation falls back to `image-missing` placeholder without blocking
- Four action buttons emit one of `SKIP`, `OVERWRITE`, `SKIP_ALL_REMAINING`, `OVERWRITE_ALL_REMAINING`
- "Overwrite" buttons carry CSS class `destructive-action`
- Esc / window-close emits a cancel signal that the state machine treats as "return to READY_TO_IMPORT"

---

### TASK-13: `widgets/import_bar.py`
**Refs:** FR-27, FR-31–FR-35, ui §2, §4  
**Deliverables:** Mode toggle (Copy/Move), Import button, progress stack  
**Acceptance criteria:**
- Import button label shows "Import N Files" reflecting selection count
- Button disabled when selection = 0 or destination empty or pattern empty
- Clicking Import emits `import_requested` signal
- `start_progress(total)` switches stack to progress view
- `update_progress(event: ProgressEvent)` updates bar and label
- `end_progress()` switches stack back to mode view

---

## Phase 4 — Window & App Integration

### TASK-14: `window.py` — state machine + wiring
**Refs:** design §4, all FR  
**Deliverables:** `MainWindow` with all widgets composed and state machine implemented (`IDLE`, `SCANNED`, `READY_TO_IMPORT`, `CONFLICT_REVIEW`, `IMPORTING`, `COMPLETE`)  
**Acceptance criteria:**
- `_apply_state(state)` correctly enables/disables widgets for each state
- Source selection triggers scan → populates grid → starts thumbnail loading
- Selection changes update import bar count
- Import button flow: confirm dialog in move mode → `build_plan` → if conflicts: `CONFLICT_REVIEW`; else: `IMPORTING`
- `CONFLICT_REVIEW`: shows `ConflictPolicyDialog`. On Cancel returns to `READY_TO_IMPORT`. On non-`DECIDE_EACH` policy calls `apply_policy` and transitions to `IMPORTING`. On `DECIDE_EACH` opens `ConflictCompareDialog` once per conflict, collecting decisions into a dict; "All Remaining" buttons short-circuit the loop; any cancel returns to `READY_TO_IMPORT` and discards collected decisions
- `IMPORTING`: starts import thread → progress updates → completion dialog
- Completion dialog "Eject Drive" button calls ejector and shows result
- "Done" resets to IDLE state

---

### TASK-15: `app.py` and `main.py`
**Refs:** design §1  
**Deliverables:** `App(Adw.Application)` + entry point  
**Acceptance criteria:**
- `python -m photo_importer` launches the full application
- Settings loaded on start, saved on quit
- `app-id`: `io.github.photo_importer`

---

## Phase 5 — Polish

### TASK-16: CSS styling
**Refs:** ui §8  
**Deliverables:** `photo_importer/style.css` loaded at startup  
**Acceptance criteria:**
- Selected tile has 4 px accent border
- Tile caption has gradient overlay
- Placeholder tile shows correct icon
- Dark mode works without additional CSS (system theme respected)

---

### TASK-17: End-to-end manual test
**Refs:** ui §7 (all interaction flows)  
**Deliverables:** None (verification only)  
**Acceptance criteria:**
- Flow 7.1 (copy import) completes successfully with real files
- Flow 7.2 (move import) completes; source files deleted after checksum match
- Flow 7.3 (partial selection) works
- Flow 7.4 (no EXIF) shows `unknown` in preview and output filenames
- Flow 7.5 (mixed photo + video) imports both; videos show placeholder icon and resolve date tokens to `unknown`
- Flow 7.6 (re-import conflict resolution): pre-flight dialog appears with correct count; bulk policies apply correctly; Decide Each opens per-file dialogs sequentially; "All Remaining" shortcuts close the dialog and apply to all remaining; Skip in Move mode leaves source intact; completion summary shows separate skipped count
- Window resizing reflows the grid

---

## Task Status

| Task | Status | Notes |
|------|--------|-------|
| TASK-01 | completed | Verified 2026-06-13: `pip install -e .` and `python -m photo_importer` both pass |
| TASK-02 | completed | 10 tests pass |
| TASK-03 | completed | 16 tests pass |
| TASK-04 | completed | 18 tests pass; rawpy fallback later added for RAF/CR3 (see design §3.2) |
| TASK-05 | completed | 19 tests pass |
| TASK-06 | completed | 11 tests pass |
| TASK-07 | completed | 15 tests pass |
| TASK-08 | completed | 21 tests pass |
| TASK-08a | completed | 19 tests pass |
| TASK-09 | completed | 16 tests pass; visual verification pending grid integration |
| TASK-10 | completed | 15 tests pass; visual verification pending window integration |
| TASK-11 | completed | 10 tests pass; embedded RAW path verified via mocked rawpy |
| TASK-12 | completed | 31 tests pass; folder bars share private base, rename bar validates live |
| TASK-12a | completed | 26 tests pass (12 + 14); humanize added to deps |
| TASK-13 | completed | 23 tests pass |
| TASK-14 | completed | 31 tests pass; full flow incl. DECIDE_EACH, all-remaining short-circuit, completion text |
| TASK-15 | completed | 4 tests pass; `python -m photo_importer` launches the real MainWindow |
| TASK-16 | completed | 8 new tests pass; stylesheet parses cleanly via Gtk.CssProvider |
| TASK-17 | not started | |
| Stream routing (FR-55..FR-62) | completed | separate RAW/Video destinations; `widgets/stream_route_bar.py`; see `spec/stream-routing.md` |
