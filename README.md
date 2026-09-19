# photo-importer

A GTK4/libadwaita desktop application for Linux (Fedora) that imports photos, RAW files, and video files from an SSD or memory card to a destination folder on the hard drive.

## Features

- Thumbnail grid with multi-select (photos + RAW; video files show a placeholder). Big imports stay responsive: the grid appears at once, a status bar shows files found / details / thumbnails progress, and thumbnails appear instantly as low-res previews before sharpening
- EXIF-driven rename patterns with live preview (`{year}`, `{month}`, `{day}`, `{hour}`, `{minute}`, `{second}`, `{camera}`, `{original}`, `{sequence}`); `/` in the pattern creates sub-folders
- RAW dates/camera model recovered through LibRaw for formats exifread can't read (Fujifilm RAF, Canon CR3)
- Optional separate destination folders for RAW and for video, each using the main rename pattern and its own `{sequence}` counter
- Copy or Move mode (user toggle, with a confirmation before any delete)
- Destination conflict handling: Overwrite All / Skip All / Keep Both / Decide Each with a per-file comparison dialog
- Atomic transfers (`.part` + SHA-256 verify + `os.replace`); a failed write never corrupts a pre-existing destination, and a file is never imported onto itself
- Optional SSD ejection via `udisksctl power-off`
- Settings persisted to `~/.config/photo-importer/settings.json`

## Screenshots

Ready to import: thumbnail grid with a selection, destination, rename pattern with live preview, and Copy/Move.

![Photo Importer main window with 23 of 30 photos selected](docs/screenshots/main.png)

Large imports stay responsive: the grid appears immediately while a status bar tracks files found, details read, and thumbnails generated. Import unlocks once details have loaded.

![Photo Importer loading a large import, with a live progress bar](docs/screenshots/loading.png)

*The sample photos are generated images, not real shots.*

## Requirements

- Python 3.12+
- GTK 4, libadwaita
- Fedora system packages:
  ```
  sudo dnf install python3-gobject gtk4 libadwaita gobject-introspection-devel \
                   cairo-gobject-devel libraw-devel libjpeg-turbo-devel
  ```

## Install

```bash
git clone <repo-url> photo-importer
cd photo-importer
python3 -m venv --system-site-packages .venv
.venv/bin/pip install -e ".[dev]"
```

## Run

```bash
.venv/bin/python -m photo_importer
```

To add a clickable GNOME launcher (per-user, no sudo):

```bash
./install.sh              # install / update; repairs the Exec path if the folder moved
./install.sh --uninstall  # remove it
```

## Test

```bash
.venv/bin/python -m pytest
```

## Architecture

```
photo_importer/
├── __main__.py, main.py     # entry points
├── app.py                   # Adw.Application subclass
├── window.py                # MainWindow: layout + state machine
├── models.py                # dataclasses + enums
├── settings.py              # atomic JSON config (incl. RAW/Video stream routes)
├── style.css
├── core/
│   ├── scanner.py           # file discovery; RAW / standard / video classification
│   ├── metadata.py          # EXIF via exifread, rawpy fallback for RAW
│   ├── thumbnailer.py       # async thumbnail pool -> GLib.idle_add
│   ├── renamer.py           # pattern token expansion
│   ├── conflicts.py         # stream routing, pre-flight plan, conflict policies
│   ├── importer.py          # atomic .part + SHA-256 + policy-aware transfer
│   └── ejector.py           # /proc/mounts + udisksctl
└── widgets/
    ├── source_bar.py, dest_bar.py, _folder_picker_bar.py
    ├── rename_bar.py, stream_route_bar.py, import_bar.py
    ├── photo_grid.py, photo_tile.py
    └── conflict_dialog.py, conflict_compare_dialog.py
```

## Specification

- `spec/requirements.md`: functional and non-functional requirements
- `spec/design.md`: module interfaces, state machine, conflict policy
- `spec/ui.md`: window layout and interaction flows
- `spec/stream-routing.md`: RAW/Video routing feature
- `spec/tasks.md`: implementation tasks and status
- `CLAUDE.md`: guidance for AI-assisted development

## Status

All implementation tasks are complete and the automated suite passes (339 tests). Remaining: TASK-17, the end-to-end manual test with real media.

## Supported file extensions

- **Photo (RAW):** `.cr2 .cr3 .nef .nrw .arw .srf .sr2 .dng .orf .rw2 .pef .raf .rwl .mrw .3fr .fff .x3f .erf`
- **Photo (standard):** `.jpg .jpeg .tif .tiff .png`
- **Video:** `.mp4 .mov .mts .m2ts .avi .mxf`: copy/move only, no thumbnail or metadata extraction
