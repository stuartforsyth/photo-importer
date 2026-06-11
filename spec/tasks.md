# Implementation Task List

Tasks are ordered by dependency. Each task must be complete (implementation + tests passing) before the next begins. No task may be started until the spec sections it references are approved.

Spec sign-off required before any coding begins: `requirements.md`, `design.md`, `ui.md`.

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

### TASK-02: `models.py` — data classes
**Refs:** design §2  
**Deliverables:** `PhotoMetadata`, `PhotoFile`, `ImportConfig`, `ImportResult` dataclasses  
**Tests:** instantiation, field defaults  
**Acceptance criteria:** all fields match spec; `thumb_state` defaults to `"pending"`

---

### TASK-03: `core/scanner.py`
**Refs:** FR-03, FR-04, FR-05, design §3.1  
**Deliverables:** `SUPPORTED_EXTENSIONS`, `scan(source)`  
**Tests:**
- Returns sorted list of matching files
- Case-insensitive extension matching
- Ignores non-media files
- Returns `[]` for non-existent path
- Handles permission errors without raising

---

### TASK-04: `core/metadata.py`
**Refs:** FR-08, FR-20, design §3.2  
**Deliverables:** `extract(path) -> PhotoMetadata`  
**Tests:**
- JPEG with full EXIF → correct datetime and camera model
- JPEG with no EXIF → both fields `None`
- Unreadable file → both fields `None`, no raise
- RAW file with EXIF → correct datetime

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
**Refs:** FR-28–FR-38, NFR-05, design §3.5, §6  
**Deliverables:** `sha256(path)`, `run_import(photos, config, on_progress)`  
**Tests:**
- Copy: destination file created, source untouched
- Copy: SHA-256 verified
- Move: source deleted after verified copy
- Collision: `_1` suffix appended when dest exists
- I/O error on copy: partial dest deleted, recorded in `failed`, import continues
- Checksum mismatch: dest deleted, recorded in `failed`
- `on_progress` called once per file with correct `current` count
- Total bytes correctly summed in `ImportResult`

---

## Phase 3 — UI Widgets

### TASK-09: `widgets/photo_tile.py`
**Refs:** ui §3  
**Deliverables:** `PhotoTile` — a `Gtk.Overlay` with picture, checkbox, caption  
**Acceptance criteria:**
- Displays placeholder when `thumbnail` is `None`
- Displays pixbuf when set
- Checkbox reflects `selected` property
- Clicking tile toggles checkbox
- Caption shows filename and date (or "No date")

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
**Refs:** FR-07, FR-09, FR-10, NFR-02, design §3.3  
**Deliverables:** `Thumbnailer` class  
**Acceptance criteria:**
- Requesting thumbnail for a real JPEG produces a 200×200 pixbuf via callback
- Requesting thumbnail for a real RAW produces pixbuf via embedded thumb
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
**Deliverables:** `MainWindow` with all widgets composed and state machine implemented  
**Acceptance criteria:**
- `_apply_state(state)` correctly enables/disables widgets for each state
- Source selection triggers scan → populates grid → starts thumbnail loading
- Selection changes update import bar count
- Import button flow: confirm dialog in move mode → starts import thread → progress updates → completion dialog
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
- Window resizing reflows the grid

---

## Task Status

| Task | Status | Notes |
|------|--------|-------|
| TASK-01 | not started | |
| TASK-02 | not started | |
| TASK-03 | not started | |
| TASK-04 | not started | |
| TASK-05 | not started | |
| TASK-06 | not started | |
| TASK-07 | not started | |
| TASK-08 | not started | |
| TASK-09 | not started | |
| TASK-10 | not started | |
| TASK-11 | not started | |
| TASK-12 | not started | |
| TASK-13 | not started | |
| TASK-14 | not started | |
| TASK-15 | not started | |
| TASK-16 | not started | |
| TASK-17 | not started | |
