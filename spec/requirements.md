# Requirements Specification

## 1. Functional Requirements

### 1.1 Source Selection
- **FR-01** The application SHALL allow the user to select a source directory (typically the mount point of an SSD or memory card).
- **FR-02** The application SHALL display the selected source path prominently in the UI.
- **FR-03** The application SHALL scan the selected source directory recursively for supported media files.
- **FR-04** Supported file extensions SHALL be: `.jpg .jpeg .tif .tiff .png .cr2 .cr3 .nef .nrw .arw .srf .sr2 .dng .orf .rw2 .pef .raf .rwl .mrw .3fr .fff .x3f .erf`
- **FR-05** Extension matching SHALL be case-insensitive.

### 1.2 Thumbnail Grid
- **FR-06** The application SHALL display a scrollable grid of thumbnails for all discovered media files.
- **FR-07** Thumbnails SHALL be generated asynchronously so the UI remains responsive during loading.
- **FR-08** Each thumbnail tile SHALL display: the thumbnail image, the original filename, and the capture date (if available from EXIF).
- **FR-09** For RAW files, thumbnails SHALL be extracted from the embedded JPEG preview; a full demosaic SHALL NOT be performed for thumbnail generation.
- **FR-10** Files for which no EXIF thumbnail can be extracted SHALL display a generic placeholder icon.
- **FR-11** Thumbnail size SHALL be 200×200 pixels (cropped/scaled to fill, preserving aspect ratio).

### 1.3 File Selection
- **FR-12** The user SHALL be able to select individual files by clicking their thumbnail tile.
- **FR-13** The user SHALL be able to select all files via a "Select All" action.
- **FR-14** The user SHALL be able to deselect all files via a "Select None" action.
- **FR-15** Selected tiles SHALL have a clearly visible visual indicator (checkbox overlay or highlight border).
- **FR-16** A status label SHALL display the count of selected files out of total discovered files (e.g. "12 of 47 selected").

### 1.4 Destination Selection
- **FR-17** The user SHALL be able to select a destination root directory using a folder picker dialog.
- **FR-18** The selected destination path SHALL be persisted between application sessions.

### 1.5 Rename Pattern
- **FR-19** The user SHALL be able to define a rename/folder pattern using a text entry field.
- **FR-20** The pattern SHALL support the following tokens:

  | Token        | Expands to                               |
  |--------------|------------------------------------------|
  | `{year}`     | 4-digit capture year (EXIF), e.g. `2024` |
  | `{month}`    | 2-digit capture month, e.g. `05`         |
  | `{day}`      | 2-digit capture day, e.g. `31`           |
  | `{hour}`     | 2-digit capture hour (24h), e.g. `14`    |
  | `{minute}`   | 2-digit capture minute, e.g. `07`        |
  | `{second}`   | 2-digit capture second, e.g. `22`        |
  | `{camera}`   | Camera model string from EXIF, spaces replaced with `_` |
  | `{original}` | Original filename stem (no extension)    |
  | `{sequence}` | Zero-padded 4-digit counter, unique per import session, e.g. `0001` |

- **FR-21** A `/` in the pattern SHALL create a sub-folder hierarchy under the destination root.
- **FR-22** The file extension SHALL always be preserved from the original file (appended automatically; not part of the pattern).
- **FR-23** If a token cannot be resolved (e.g. no EXIF date), it SHALL be replaced with the string `unknown`.
- **FR-24** A live preview SHALL show how the first selected file (or first discovered file) would be renamed given the current pattern.
- **FR-25** The pattern SHALL be persisted between application sessions.
- **FR-26** The default pattern SHALL be `{year}/{month}-{day}/{year}{month}{day}_{hour}{minute}{second}_{original}`.

### 1.6 Transfer Mode
- **FR-27** The user SHALL be able to choose between **Copy** mode and **Move** mode via a toggle (e.g. segmented button).
- **FR-28** In Copy mode, source files SHALL remain untouched after transfer.
- **FR-29** In Move mode, the source file SHALL be deleted ONLY after a successful SHA-256 checksum verification confirms the destination file is identical.
- **FR-30** Before beginning a Move operation, the application SHALL display a confirmation dialog stating the number of files that will be deleted from the source.

### 1.7 Import Execution
- **FR-31** The user SHALL initiate an import via an "Import" button.
- **FR-32** The "Import" button SHALL be disabled unless: at least one file is selected AND a destination path is set AND the pattern field is non-empty.
- **FR-33** During import, the application SHALL display a progress bar showing overall completion (files transferred / total selected).
- **FR-34** During import, the application SHALL display the filename currently being transferred.
- **FR-35** The UI SHALL remain responsive (non-blocking) during import.
- **FR-36** If a destination file already exists with the same resolved name, the application SHALL append `_1`, `_2`, etc. to avoid silent overwrites.
- **FR-37** On import completion, the application SHALL display a summary: number of files transferred, total bytes transferred, and any errors.
- **FR-38** Individual file errors SHALL NOT abort the entire import; failed files SHALL be listed in the completion summary.

### 1.8 Eject
- **FR-39** After import completes, the application SHALL offer an "Eject" button.
- **FR-40** The "Eject" action SHALL call `udisksctl power-off -b <device>` on the block device corresponding to the source mount point.
- **FR-41** If `udisksctl` is not available or ejection fails, the application SHALL display an informative error message rather than crashing.
- **FR-42** The block device SHALL be resolved from the source mount point by parsing `/proc/mounts`.

### 1.9 Settings Persistence
- **FR-43** The following settings SHALL be persisted to `~/.config/photo-importer/settings.json` between sessions:
  - Last used destination directory
  - Last used rename pattern
  - Last used transfer mode (copy/move)

---

## 2. Non-Functional Requirements

- **NFR-01** The UI SHALL remain responsive (frame rate ≥ 30 fps, no GTK main loop blocking) at all times, including during scanning, thumbnail generation, and file transfer.
- **NFR-02** Thumbnail generation SHALL use a thread pool of at most 4 concurrent workers to avoid saturating I/O.
- **NFR-03** The application SHALL handle a source directory containing up to 5,000 files without crashing or running out of memory. Thumbnails SHALL be generated lazily (only for visible tiles + a buffer).
- **NFR-04** The application SHALL NOT require root/sudo privileges.
- **NFR-05** All file operations SHALL be atomic from the user's perspective: a partially written destination file from a failed copy SHALL be deleted.
- **NFR-06** The application window SHALL be resizable and the thumbnail grid SHALL reflow columns to fill available width.

---

## 3. Out of Scope

- Video file support
- Cloud/network destination support
- Editing, rating, or tagging photos
- Duplicate detection across the destination library
- Watching for hot-plug events (user manually selects source each session)
