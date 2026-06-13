# Technical Design Specification

## 1. Project Layout

```
photo-importer/
├── pyproject.toml           # Build metadata and dependencies
├── photo_importer/
│   ├── __init__.py
│   ├── main.py              # Entry point: creates App, calls app.run()
│   ├── app.py               # Adw.Application subclass
│   ├── window.py            # Adw.ApplicationWindow — top-level layout
│   ├── settings.py          # Read/write ~/.config/photo-importer/settings.json
│   ├── widgets/
│   │   ├── __init__.py
│   │   ├── photo_grid.py    # Gtk.GridView + Gtk.MultiSelection
│   │   ├── photo_tile.py    # Factory widget for a single thumbnail tile
│   │   ├── source_bar.py    # Source directory row (path label + Choose button)
│   │   ├── dest_bar.py      # Destination directory row
│   │   ├── rename_bar.py    # Pattern entry + live preview label
│   │   ├── import_bar.py    # Mode toggle + Import button + progress area
│   │   ├── conflict_dialog.py        # Pre-flight conflict policy dialog
│   │   └── conflict_compare_dialog.py # Per-file comparison dialog (Decide Each)
│   └── core/
│       ├── __init__.py
│       ├── scanner.py       # File discovery
│       ├── metadata.py      # EXIF extraction
│       ├── thumbnailer.py   # Async thumbnail pool
│       ├── importer.py      # Copy/move + verify
│       ├── renamer.py       # Pattern expansion
│       ├── conflicts.py     # Pre-flight conflict detection + ImportPlan
│       └── ejector.py       # udisksctl wrapper
├── spec/                    # This directory
└── tests/
    ├── test_scanner.py
    ├── test_metadata.py
    ├── test_renamer.py
    ├── test_importer.py
    ├── test_conflicts.py
    └── test_ejector.py
```

---

## 2. Data Models

### 2.1 `PhotoFile` (`photo_importer/models.py`)

```python
from dataclasses import dataclass, field
from pathlib import Path
from datetime import datetime
from typing import Optional

@dataclass
class PhotoMetadata:
    capture_dt: Optional[datetime]   # None if EXIF date absent
    camera_model: Optional[str]      # None if EXIF model absent

@dataclass
class PhotoFile:
    path: Path                        # Absolute path on source
    metadata: PhotoMetadata
    is_video: bool = False            # True for video extensions; suppresses metadata + thumbnail work
    # Populated asynchronously after thumbnail generation:
    thumbnail: Optional[GdkPixbuf.Pixbuf] = field(default=None, repr=False)
    thumb_state: str = "pending"      # "pending" | "loading" | "ready" | "error" | "skipped"
```

### 2.2 `ImportConfig` (`photo_importer/models.py`)

```python
from enum import Enum

class ConflictPolicy(Enum):
    OVERWRITE_ALL = "overwrite_all"
    SKIP_ALL     = "skip_all"
    KEEP_BOTH    = "keep_both"     # Append _1, _2, ... before extension
    DECIDE_EACH  = "decide_each"   # Triggers per-file comparison dialog

class FileResolution(Enum):
    OVERWRITE = "overwrite"
    SKIP      = "skip"
    KEEP_BOTH = "keep_both"
    # No "decide each" at the per-file level: the dialog produces concrete resolutions.

@dataclass
class ImportConfig:
    destination: Path
    pattern: str          # e.g. "{year}/{month}-{day}/{year}{month}{day}_{original}"
    move_mode: bool       # False = copy, True = move

@dataclass
class PlannedFile:
    """One source file with its resolved destination and conflict resolution."""
    photo: PhotoFile
    dest: Path                          # Final destination (post-rename, post-suffix)
    exists: bool                        # True if dest already existed at plan time
    resolution: FileResolution          # How this file will be handled
```

### 2.3 `ImportResult` (`photo_importer/models.py`)

```python
@dataclass
class ImportResult:
    succeeded: list[Path]           # Source paths successfully transferred (incl. overwrites)
    skipped: list[Path]             # Source paths skipped due to conflict resolution
    failed: list[tuple[Path, str]]  # (source_path, error_message)
    total_bytes: int                # Bytes transferred (excludes skipped)
```

---

## 3. Module Interfaces

### 3.1 `core/scanner.py`

```python
PHOTO_EXTENSIONS: frozenset[str]
# Lowercase extensions including dot: {".jpg", ".jpeg", ".tif", ".tiff", ".png",
# ".cr2", ".cr3", ".nef", ".nrw", ".arw", ".srf", ".sr2", ".dng", ".orf", ".rw2",
# ".pef", ".raf", ".rwl", ".mrw", ".3fr", ".fff", ".x3f", ".erf"}

VIDEO_EXTENSIONS: frozenset[str]
# Lowercase extensions including dot: {".mp4", ".mov", ".mts", ".m2ts", ".avi", ".mxf"}

SUPPORTED_EXTENSIONS: frozenset[str]  # PHOTO_EXTENSIONS | VIDEO_EXTENSIONS

def is_video(path: Path) -> bool:
    """Return True if path.suffix.lower() is in VIDEO_EXTENSIONS."""

def scan(source: Path) -> list[Path]:
    """
    Recursively walk `source` and return sorted list of absolute Paths
    whose suffix (case-insensitive) is in SUPPORTED_EXTENSIONS.
    Returns [] if source does not exist or is not a directory.
    Does NOT raise; logs warnings for permission errors.
    """
```

### 3.2 `core/metadata.py`

```python
def extract(path: Path) -> PhotoMetadata:
    """
    Extract capture datetime and camera model from EXIF.
    For JPEG/TIFF and TIFF-based RAW formats (CR2, NEF, ARW, DNG, ...): use exifread.
    For video extensions: skip entirely; return PhotoMetadata(None, None).

    Datetime resolution order: EXIF DateTimeOriginal → Image DateTime.
    Camera model: Image Model tag.

    For non-TIFF RAW formats that exifread cannot parse (e.g. Canon CR3, which is
    BMFF-based), the function returns PhotoMetadata(None, None); the rename
    pattern falls back to "unknown" per FR-23. A rawpy-based fallback was
    considered (rawpy.other.timestamp is available, camera model is not) but
    the cost of loading the RAW image header for just the timestamp was not
    worth the partial coverage; revisit if real-world CR3 usage demands it.

    Does NOT raise; returns PhotoMetadata with None fields on any error.
    """
```

### 3.3 `core/thumbnailer.py`

```python
THUMB_SIZE: tuple[int, int] = (200, 200)

class Thumbnailer:
    """
    Manages a ThreadPoolExecutor (max_workers=4) for async thumbnail generation.
    """

    def request(
        self,
        photo: PhotoFile,
        callback: Callable[[PhotoFile, GdkPixbuf.Pixbuf | None], None],
    ) -> None:
        """
        Submit thumbnail generation for `photo` to the pool.
        When complete, invokes `callback(photo, pixbuf)` on the GTK main loop
        via GLib.idle_add. pixbuf is None on error.
        Sets photo.thumb_state = "loading" immediately.

        If `photo.is_video` is True, no work is submitted: the tile keeps the
        video placeholder icon and photo.thumb_state is set to "skipped".
        """

    def shutdown(self) -> None:
        """Cancel pending jobs and shut down the pool. Call on app exit."""
```

**Thumbnail generation algorithm** (runs in worker thread; photo files only):
1. If extension is a RAW type: `rawpy.imread(path)` → `extract_thumb()` → decode bytes with Pillow.
2. Otherwise: `Image.open(path)`.
3. Apply EXIF orientation (tag 0x0112) to Pillow image.
4. `ImageOps.fit(img, THUMB_SIZE)` to crop-scale to exactly 200×200.
5. Convert to `GdkPixbuf.Pixbuf` via pixel bytes.

Video files never reach the worker thread — see `Thumbnailer.request` above.

### 3.4 `core/renamer.py`

```python
def expand(pattern: str, photo: PhotoFile, sequence: int) -> Path:
    """
    Expand pattern tokens using photo.metadata and sequence number.
    Returns a relative Path (may contain sub-directories from '/' in pattern).
    Extension is NOT included; caller appends photo.path.suffix.
    Raises ValueError if pattern is empty.

    Token resolution:
    - {year}, {month}, {day}, {hour}, {minute}, {second}: from capture_dt
      (zero-padded to fixed width). Falls back to "unknown" if capture_dt is None.
    - {camera}: camera_model with spaces→'_'. Falls back to "unknown".
    - {original}: photo.path.stem.
    - {sequence}: f"{sequence:04d}".
    """

def validate_pattern(pattern: str) -> list[str]:
    """
    Return a list of error strings for any unrecognised tokens in the pattern.
    Returns [] if the pattern is valid.
    """
```

### 3.5 `core/importer.py`

```python
@dataclass
class ProgressEvent:
    current: int        # Files completed so far (transferred + skipped)
    total: int          # Total files in the plan
    current_file: str   # Filename currently being processed

def run_import(
    plan: list[PlannedFile],
    config: ImportConfig,
    on_progress: Callable[[ProgressEvent], None],
) -> ImportResult:
    """
    Transfers files according to `plan`. Runs synchronously —
    caller is responsible for running this in a thread.

    For each PlannedFile:
    1. If resolution == SKIP: record in result.skipped; call on_progress; continue.
       The source file is NOT touched, even in Move mode (per FR-53).
    2. If resolution == KEEP_BOTH: append _1, _2, ... before the extension
       until a free path is found (max 999; record failure if exhausted).
    3. If resolution == OVERWRITE: use the planned dest path; existing file
       will be replaced atomically after checksum verification.
    4. Create destination directories.
    5. Copy file to a temporary sibling (e.g. dest.with_suffix(dest.suffix + ".part")).
    6. Verify SHA-256 of source == SHA-256 of temp file.
    7. On success: os.replace(temp, dest). For OVERWRITE this replaces the existing
       destination atomically. For move_mode, delete source after replace.
    8. On copy/verification failure: delete temp file, record in result.failed.
       Do NOT delete source; do NOT touch the pre-existing destination.
    9. Call on_progress after each file.

    on_progress is called via GLib.idle_add by the caller's thread wrapper.
    """

def sha256(path: Path) -> str:
    """Return hex digest of file. Reads in 64 KiB chunks."""
```

### 3.5a `core/conflicts.py`

```python
def build_plan(
    photos: list[PhotoFile],
    config: ImportConfig,
) -> list[PlannedFile]:
    """
    Resolve destination paths for every photo using renamer.expand().
    Mark each entry with exists = dest.exists().
    Initial resolution is set to OVERWRITE if not exists, else left as a
    sentinel that the caller (window state machine) resolves via the
    conflict policy dialog.

    Within a single plan, two source files SHALL never share the same
    destination path: if rename pattern collisions occur within the batch,
    the second and subsequent entries get _1, _2 suffixes regardless of
    policy (intra-batch collisions are not destination conflicts).
    """

def conflicts(plan: list[PlannedFile]) -> list[PlannedFile]:
    """Return the subset of plan entries with exists == True."""

def apply_policy(
    plan: list[PlannedFile],
    policy: ConflictPolicy,
    per_file_decisions: dict[Path, FileResolution] | None = None,
) -> None:
    """
    Mutate plan in place, setting resolution on each conflicting entry:
    - OVERWRITE_ALL → every conflict's resolution = OVERWRITE
    - SKIP_ALL     → every conflict's resolution = SKIP
    - KEEP_BOTH    → every conflict's resolution = KEEP_BOTH
    - DECIDE_EACH  → look up per-file decision by source path; raise if missing
    Non-conflicting entries are left with resolution = OVERWRITE (no-op write).
    """
```

### 3.5b `widgets/conflict_dialog.py` + `widgets/conflict_compare_dialog.py`

```python
class ConflictPolicyDialog(Adw.MessageDialog):
    """
    Pre-flight conflict dialog (FR-49). Constructed with conflict_count.
    Presents four radio options (default: DECIDE_EACH) plus Cancel/Continue.
    Emits `response(policy: ConflictPolicy | None)` — None means cancelled.
    """

class ConflictCompareDialog(Adw.Window):
    """
    Per-file comparison dialog (FR-51, FR-52). Shown sequentially for each
    conflict when policy is DECIDE_EACH.

    Inputs per invocation:
    - source: PhotoFile (with thumbnail; video files use the video placeholder)
    - dest: Path to existing destination file
    - dest_thumb: GdkPixbuf.Pixbuf | None (generated on demand using the same
      thumbnailer logic; video destination → placeholder; missing → image-missing)
    - remaining_count: int (drives "All Remaining" button labels)

    Shows side-by-side: thumbnail, size (humanize.naturalsize), mtime, path.
    Buttons emit one of:
        SKIP, OVERWRITE, SKIP_ALL_REMAINING, OVERWRITE_ALL_REMAINING

    The window state machine collects each response into a dict[Path, FileResolution]
    that is fed to apply_policy().
    """
```

### 3.6 `core/ejector.py`

```python
def find_device(mount_point: Path) -> Optional[str]:
    """
    Parse /proc/mounts to find the block device mounted at `mount_point`.
    Returns device path string (e.g. '/dev/sdb1') or None if not found.
    """

def eject(mount_point: Path) -> tuple[bool, str]:
    """
    Resolve device from mount_point, then run:
        udisksctl power-off -b <device>
    Returns (success: bool, message: str).
    message is empty on success, or an error description on failure.
    Never raises.
    """
```

### 3.7 `settings.py`

```python
CONFIG_PATH: Path = Path.home() / ".config" / "photo-importer" / "settings.json"

@dataclass
class AppSettings:
    destination: str = ""
    pattern: str = "{year}/{month}-{day}/{year}{month}{day}_{hour}{minute}{second}_{original}"
    move_mode: bool = False

def load() -> AppSettings:
    """Load from CONFIG_PATH. Returns defaults if file absent or malformed."""

def save(settings: AppSettings) -> None:
    """Atomically write to CONFIG_PATH (write to .tmp, then rename)."""
```

---

## 4. Application State Machine

The window moves through these states, which govern which widgets are enabled:

```
IDLE
  │  user selects source → scan completes
  ▼
SCANNED          (thumbnails loading in background)
  │  user selects ≥1 file AND destination set AND pattern valid
  ▼
READY_TO_IMPORT
  │  user clicks Import (+ confirms if move mode)
  │  build_plan() runs; if conflicts() is non-empty → CONFLICT_REVIEW
  │                              else → IMPORTING
  ▼
CONFLICT_REVIEW  (pre-flight conflict dialog; if Decide Each: per-file dialogs)
  │  user picks policy and (optionally) resolves each conflict
  │  user cancels → back to READY_TO_IMPORT
  ▼
IMPORTING        (progress bar active, most controls disabled)
  │  all files processed
  ▼
COMPLETE         (summary shown, Eject button enabled)
  │  user clicks "Import Again" or changes source
  ▼
IDLE / SCANNED
```

State is managed as an enum in `window.py` and applied via a single `_apply_state()` method that enables/disables widgets, so state transitions are never scattered.

---

## 5. Threading Model

- **Main thread**: GTK event loop only. Never block.
- **Scan thread**: One `threading.Thread` per scan. Posts results via `GLib.idle_add`.
- **Thumb pool**: `concurrent.futures.ThreadPoolExecutor(max_workers=4)`. Each completed thumb posts to main via `GLib.idle_add`.
- **Import thread**: One `threading.Thread`. Progress events posted via `GLib.idle_add(on_progress, event)`.

Rule: **No GTK or GObject API is called from any worker thread.** Only `GLib.idle_add` is used to cross the thread boundary.

---

## 6. Destination Conflict Handling

Conflicts are detected in a pre-flight pass (`conflicts.build_plan`) before any file is transferred. The window state machine drives the user through the policy dialog and (optionally) per-file comparison dialogs, then hands the fully-resolved `list[PlannedFile]` to `importer.run_import`.

**Four policies (FR-49):**

| Policy | Per-conflict resolution |
|--------|-------------------------|
| `OVERWRITE_ALL` | Replace each existing destination file (atomic rename from `.part`) |
| `SKIP_ALL` | Leave destination untouched; do not delete source in Move mode (FR-53) |
| `KEEP_BOTH` | Append `_1`, `_2`, … before the extension (max 999) |
| `DECIDE_EACH` | Open per-file comparison dialog; user picks per file |

**Keep Both suffix example:**

```
2024/05-31/20240531_143022_IMG_001.CR2   → exists
2024/05-31/20240531_143022_IMG_001_1.CR2 → try
2024/05-31/20240531_143022_IMG_001_2.CR2 → try
...
```

**Intra-batch collisions** (two source files resolving to the same destination within one import) are always handled with the `_N` suffix regardless of policy — they are not destination-state conflicts.

**Per-file dialog short-circuits (FR-52):** "Skip All Remaining" and "Overwrite All Remaining" are recorded as `FileResolution.SKIP` / `OVERWRITE` for every remaining unresolved conflict in the plan, and the dialog loop exits.

**Atomicity (NFR-05):** Writes go to `dest.with_suffix(dest.suffix + ".part")`, are SHA-256-verified, and then `os.replace()`'d onto the target. A failed transfer never corrupts a pre-existing destination file.

---

## 7. Settings Persistence

Settings are stored as JSON at `~/.config/photo-importer/settings.json`:

```json
{
  "destination": "/home/user/Photos",
  "pattern": "{year}/{month}-{day}/{year}{month}{day}_{hour}{minute}{second}_{original}",
  "move_mode": false
}
```

Atomic write: write to `settings.json.tmp`, then `os.replace()` to ensure no partial writes.

---

## 8. Error Handling Contract

| Situation | Behaviour |
|-----------|-----------|
| Source path does not exist | `scanner.scan()` returns `[]`; UI shows "No files found" |
| EXIF unreadable | `metadata.extract()` returns `PhotoMetadata(None, None)`; tokens expand to `"unknown"` |
| Video file encountered | Metadata + thumbnail extraction skipped; video placeholder shown; import proceeds normally |
| RAW thumb extraction fails | Placeholder pixbuf shown; import still proceeds |
| Destination already exists | Pre-flight conflict dialog presented; per-file resolution drives `OVERWRITE` / `SKIP` / `KEEP_BOTH` |
| Skip resolution in Move mode | Source file NOT deleted; reported in `ImportResult.skipped` |
| Copy I/O error | `.part` file deleted; pre-existing destination untouched; file recorded in `ImportResult.failed`; import continues |
| Checksum mismatch | `.part` file deleted; pre-existing destination untouched; file recorded as failed |
| `KEEP_BOTH` exhausts 999 suffixes | File recorded as failed; pre-existing destination untouched |
| `udisksctl` not found | `eject()` returns `(False, "udisksctl not available")` |
| Settings file corrupt | `load()` returns defaults; logs warning |
