# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

A GTK4/libadwaita desktop application for Linux (Fedora 44) that imports photos, RAW files, and video files from an SSD to a destination folder on the hard drive. Key features: thumbnail grid with multi-select, EXIF-based rename patterns, copy or move mode (user toggle), and optional SSD ejection on completion. Video files are imported alongside photos but skip thumbnail generation and metadata extraction — they display a placeholder icon and resolve date/camera rename tokens to `unknown`.

## Tech Stack

- **Language**: Python 3.12+
- **GUI**: GTK4 + libadwaita via `PyGObject`
- **RAW decoding**: `rawpy` (LibRaw bindings) — use `extract_thumb()` for fast embedded JPEG thumbnails
- **Image processing**: `Pillow` for JPEG/PNG thumbnails
- **EXIF metadata**: `exifread` (handles both JPEG and RAW)
- **Device ejection**: `udisksctl power-off` via `subprocess`

## System Dependencies (Fedora)

```bash
sudo dnf install python3-gobject gtk4 libadwaita python3-pip libraw-devel libjpeg-turbo-devel
pip install rawpy Pillow exifread
```

### NixOS

The repo is on the `/data` disk shared with the Fedora install, so `.venv` is Fedora's and cannot run on NixOS. On NixOS the deps come from `flake.nix` (direnv `use flake`): `nix develop -c python -m photo_importer`, `nix develop -c python -m pytest`. The flake pins nixpkgs to the system's own revision (`nixos-version --revision`), not a channel: with a mismatched pin GTK cannot find the GPU (Vulkan) and fontconfig complains. After a NixOS upgrade, update the rev and `nix flake update`. `launch.sh` is the one place that chooses between the two; run `./install.sh` once on each OS (launchers live in each OS's home).

## Running the App

```bash
./launch.sh        # NixOS: flake dev shell; Fedora: .venv
```

### Desktop launcher

To install a clickable GNOME launcher (per-user, no sudo):

```bash
./install.sh              # install / update — repairs Exec path if the folder moved
./install.sh --uninstall  # remove it
```

The script derives all paths from its own location, points the launcher at
`launch.sh` (which picks the environment per OS), installs `data/io.github.photo_importer.svg` into the icon
theme, and generates `~/.local/share/applications/io.github.photo_importer.desktop`.
Search "Photo Importer" in the app grid to launch. Re-run `./install.sh` after
moving the project folder to fix the launcher's `Exec` path.

## Rust port (in progress, branch `rust-port`)

A Rust rewrite (gtk4-rs + libadwaita) lives in `src/` beside the Python package and will replace it once it reaches parity. `src/core/` mirrors `photo_importer/core/` (GTK-free, unit tested); `src/ui/` is the front end, with GTK-free decisions in `ui/logic.rs`. Metadata uses `kamadak-exif` + `rawler` (no LibRaw); thumbnails use `jpeg-decoder` DCT scaling and rawler previews.

```bash
nix develop -c cargo test                       # unit + GTK end-to-end test (needs a display)
PHOTO_SAMPLES=/path/to/samples nix develop -c cargo test   # also checks real camera files (expected.tsv)
nix develop -c cargo run --release -- [SOURCE]  # optional folder to scan on launch
```

`PHOTO_IMPORTER_SNAPSHOT=/tmp/shot.png[:SECS]` saves a PNG of the window (dev aid). Test runs that start the app must use a throwaway `HOME`: settings live in `~/.config/photo-importer/settings.json`, shared with the Python version. Workers post results to the main loop through one `async_channel` (`ui/workers.rs::Msg`), tagged with the scan generation; never hold a `RefCell` borrow of window state across a GTK call (signals re-enter synchronously).

## Architecture

```
photo_importer/
├── main.py, __main__.py     # Entry points
├── app.py                   # Adw.Application subclass
├── window.py                # MainWindow: layout + state machine
├── models.py, settings.py   # Dataclasses/enums; JSON settings incl. StreamRoute
├── core/                    # scanner, metadata, thumbnailer, renamer, conflicts, importer, ejector
└── widgets/                 # source/dest/rename/stream_route/import bars, photo_grid/tile, conflict dialogs
```

## Key Design Patterns

**Async thumbnails**: Thumbnail generation runs in a `concurrent.futures.ThreadPoolExecutor`. Results are posted back to the GTK main loop via `GLib.idle_add(callback, pixbuf)`. Never update `Gio.ListStore` or GTK widgets directly from a worker thread.

**Streaming scan** (`window._start_scan`): the walk reports live counts, then the grid is shown immediately with empty metadata. EXIF is read in a parallel worker pool posted back in batches (`_on_metadata_batch`) and thumbnails start at once; the import button is gated until details finish. Every result carries a `_scan_gen` token so a superseded scan is ignored. Thumbnails show an instant EXIF-thumbnail preview (`_quick_preview`, ~100KB read) then upgrade to a full JPEG-draft decode; pending work is cancelled on a new scan and when an import starts. Fujifilm RAF metadata is read straight from its embedded JPEG (~60x faster than LibRaw).

**RAW thumbnails**: Prefer `rawpy.imread(path).extract_thumb()` which extracts the camera-embedded JPEG — far faster than full demosaic. Fall back to a scaled full decode only if no embedded thumb exists.

**GridView model**: Use `Gtk.MultiSelection` wrapping a `Gio.ListStore` of `PhotoFile` objects. The `Gtk.GridView` factory binds `GdkPixbuf` thumbnails to `Gtk.Picture` widgets. This gives virtual scrolling for free.

**Pattern engine** (`renamer.py`): Supported tokens — `{year}`, `{month}`, `{day}`, `{hour}`, `{minute}`, `{second}`, `{camera}`, `{original}` (stem of original filename), `{sequence}` (zero-padded counter). Pattern can include `/` to create sub-folder hierarchy under the destination root.

**Copy vs Move**: After a successful copy, verify with SHA-256 checksum comparison. Only delete the source file (move mode) after the hash matches. Show a warning dialog before any destructive delete. A transfer whose destination is the source file itself is rejected (would delete the only copy in Move mode). Writes go to `<dest>.part` first and are atomically renamed via `os.replace` after verification, so a failed transfer never corrupts a pre-existing destination file.

**Stream routing** (`core/conflicts.py`): `classify` puts each file in one target — Video, then RAW, then main — and `target_root` gives its root. RAW/Video may have separate destination folders (`ImportConfig.raw_destination` / `video_destination`, persisted as `StreamRoute`); all streams use the main pattern and keep an independent `{sequence}` counter per target. RAW metadata falls back to rawpy when exifread finds no date/model (RAF, CR3).

**Conflict policy** (`core/conflicts.py`): A pre-flight pass (`build_plan`) resolves every destination path and flags existing files. If any conflicts exist, the user picks one of four policies — `OVERWRITE_ALL`, `SKIP_ALL`, `KEEP_BOTH` (legacy `_1`/`_2` suffix), `DECIDE_EACH` (per-file comparison dialog). Decisions are recorded on each `PlannedFile` before the import thread starts. In Move mode, source files are deleted only for entries actually transferred — never for entries resolved as Skip.

**Testing**: `humanize` must be installed in the venv or the window/app tests fail to collect.

**Ejection**: Resolve the block device from the mount point by parsing `/proc/mounts`, then call `udisksctl power-off -b /dev/sdX`. Handle `udisksctl` not being available gracefully.

## Supported File Extensions

RAW: `.cr2 .cr3 .nef .nrw .arw .srf .sr2 .dng .orf .rw2 .pef .raf .rwl .mrw .3fr .fff .x3f .erf`
Standard: `.jpg .jpeg .tif .tiff .png`
Video: `.mp4 .mov .mts .m2ts .avi .mxf` (no thumbnail/metadata processing — copy/move only)
