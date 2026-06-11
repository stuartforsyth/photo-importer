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
│   │   └── import_bar.py    # Mode toggle + Import button + progress area
│   └── core/
│       ├── __init__.py
│       ├── scanner.py       # File discovery
│       ├── metadata.py      # EXIF extraction
│       ├── thumbnailer.py   # Async thumbnail pool
│       ├── importer.py      # Copy/move + verify
│       ├── renamer.py       # Pattern expansion
│       └── ejector.py       # udisksctl wrapper
├── spec/                    # This directory
└── tests/
    ├── test_scanner.py
    ├── test_metadata.py
    ├── test_renamer.py
    ├── test_importer.py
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
    # Populated asynchronously after thumbnail generation:
    thumbnail: Optional[GdkPixbuf.Pixbuf] = field(default=None, repr=False)
    thumb_state: str = "pending"      # "pending" | "loading" | "ready" | "error"
```

### 2.2 `ImportConfig` (`photo_importer/models.py`)

```python
@dataclass
class ImportConfig:
    destination: Path
    pattern: str          # e.g. "{year}/{month}-{day}/{year}{month}{day}_{original}"
    move_mode: bool       # False = copy, True = move
```

### 2.3 `ImportResult` (`photo_importer/models.py`)

```python
@dataclass
class ImportResult:
    succeeded: list[Path]           # Source paths successfully transferred
    failed: list[tuple[Path, str]]  # (source_path, error_message)
    total_bytes: int
```

---

## 3. Module Interfaces

### 3.1 `core/scanner.py`

```python
SUPPORTED_EXTENSIONS: frozenset[str]
# frozenset of lowercase extensions including the dot, e.g. {".jpg", ".cr2", ...}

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
    For JPEG/TIFF: use exifread.
    For RAW extensions: try exifread first; fall back to rawpy.
    capture_dt and camera_model are None if not found.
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
        """

    def shutdown(self) -> None:
        """Cancel pending jobs and shut down the pool. Call on app exit."""
```

**Thumbnail generation algorithm** (runs in worker thread):
1. If extension is a RAW type: `rawpy.imread(path)` → `extract_thumb()` → decode bytes with Pillow.
2. Otherwise: `Image.open(path)`.
3. Apply EXIF orientation (tag 0x0112) to Pillow image.
4. `ImageOps.fit(img, THUMB_SIZE)` to crop-scale to exactly 200×200.
5. Convert to `GdkPixbuf.Pixbuf` via pixel bytes.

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
    current: int        # Files completed so far
    total: int          # Total files to transfer
    current_file: str   # Filename currently being transferred

def run_import(
    photos: list[PhotoFile],
    config: ImportConfig,
    on_progress: Callable[[ProgressEvent], None],
) -> ImportResult:
    """
    Transfers `photos` according to `config`. Runs synchronously —
    caller is responsible for running this in a thread.

    For each photo:
    1. Expand destination path via renamer.expand().
    2. Create destination directories.
    3. Copy file (shutil.copy2 preserves timestamps).
    4. Verify SHA-256 of source == SHA-256 of destination.
    5. If move_mode and verification passed: delete source.
    6. If copy fails or verification fails: delete partial destination,
       record as failed. Do NOT delete source.
    7. Call on_progress after each file.

    on_progress is called via GLib.idle_add by the caller's thread wrapper.
    """

def sha256(path: Path) -> str:
    """Return hex digest of file. Reads in 64 KiB chunks."""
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

## 6. Collision Avoidance

When the resolved destination path already exists, `importer.py` appends a numeric suffix before the extension:

```
2024/05-31/20240531_143022_IMG_001.CR2   → exists
2024/05-31/20240531_143022_IMG_001_1.CR2 → try
2024/05-31/20240531_143022_IMG_001_2.CR2 → try
...
```

The suffix counter increments until a free path is found (max 999; failure logged as an error).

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
| RAW thumb extraction fails | Placeholder pixbuf shown; import still proceeds |
| Copy I/O error | Partial dest file deleted; file recorded in `ImportResult.failed`; import continues |
| Checksum mismatch | Dest file deleted; file recorded as failed |
| `udisksctl` not found | `eject()` returns `(False, "udisksctl not available")` |
| Settings file corrupt | `load()` returns defaults; logs warning |
