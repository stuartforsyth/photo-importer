# photo-importer

A GTK4/libadwaita desktop application for Linux (Fedora 44) that imports photos, RAW files, and video files from an SSD or memory card to a destination folder on the hard drive.

## Features

- Thumbnail grid with multi-select (photos + RAW; video files show a placeholder)
- EXIF-driven rename patterns with live preview (`{year}`, `{month}`, `{camera}`, `{original}`, `{sequence}`, …)
- Copy or Move mode (user toggle)
- Destination conflict handling: Overwrite All / Skip All / Keep Both / Decide Each with a per-file comparison dialog
- Atomic transfers (`.part` + SHA-256 verify + `os.replace`) — a failed write never corrupts a pre-existing destination
- Optional SSD ejection via `udisksctl power-off`
- Settings persisted to `~/.config/photo-importer/settings.json`

## Status

**In active development — UI not yet wired up. Core engine complete and tested.**

| Phase | Status | Notes |
|-------|--------|-------|
| Spec (requirements / design / UI / tasks) | ✅ Signed off 2026-06-13 |
| Phase 1 — Scaffold | ✅ Complete | runnable stub opens blank window |
| Phase 2 — Core logic (models, scanner, metadata, renamer, settings, ejector, importer, conflicts) | ✅ Complete | all 8 modules done |
| Phase 3 — UI widgets | ⬜ Not started |
| Phase 4 — Window + app integration | ⬜ Not started |
| Phase 5 — Polish | ⬜ Not started |

**Test suite: 145 passing.**

### Task status

| Task | Module | Tests | Status |
|------|--------|-------|--------|
| TASK-01 | project scaffold + stub | — | ✅ |
| TASK-02 | `models.py` (dataclasses + enums) | 10 | ✅ |
| TASK-03 | `core/scanner.py` | 16 | ✅ |
| TASK-04 | `core/metadata.py` | 18 | ✅ |
| TASK-05 | `core/renamer.py` | 19 | ✅ |
| TASK-06 | `settings.py` | 11 | ✅ |
| TASK-07 | `core/ejector.py` | 15 | ✅ |
| TASK-08 | `core/importer.py` | 21 | ✅ |
| TASK-08a | `core/conflicts.py` | 19 | ✅ |
| TASK-09 | `widgets/photo_tile.py` | 16 | ✅ |
| TASK-10 | `widgets/photo_grid.py` | — | ⬜ next |
| TASK-11 | `core/thumbnailer.py` | — | ⬜ |
| TASK-12 | source / dest / rename bars | — | ⬜ |
| TASK-12a | conflict dialogs | — | ⬜ |
| TASK-13 | `widgets/import_bar.py` | — | ⬜ |
| TASK-14 | `window.py` (state machine) | — | ⬜ |
| TASK-15 | `app.py` + `main.py` | — | ⬜ |
| TASK-16 | CSS styling | — | ⬜ |
| TASK-17 | End-to-end manual test | — | ⬜ |

## Requirements

- Python 3.12+
- GTK 4, libadwaita
- Fedora system packages (for `pip install` from a clean venv):
  ```
  sudo dnf install gobject-introspection-devel cairo-gobject-devel \
                   libraw-devel libjpeg-turbo-devel
  ```
- Or rely on the system `python3-gobject` package and create the venv with `--system-site-packages` (no sudo required for the build deps).

## Install

```bash
git clone <repo-url> photo-importer
cd photo-importer
python3 -m venv --system-site-packages .venv
.venv/bin/pip install -e ".[dev]"
```

## Run

The application stub launches today but only displays a blank window — UI widgets land in Phase 3.

```bash
.venv/bin/python -m photo_importer
```

## Test

```bash
.venv/bin/python -m pytest
```

## Architecture

```
photo_importer/
├── __main__.py              # python -m entrypoint
├── main.py                  # Adw.Application stub (Phase 1)
├── models.py                # ✅ Dataclasses + enums
├── settings.py              # ✅ Atomic JSON config
├── core/
│   ├── scanner.py           # ✅ Photo + video file discovery
│   ├── metadata.py          # ✅ EXIF via exifread
│   ├── renamer.py           # ✅ Pattern token expansion
│   ├── importer.py          # ✅ Atomic .part + SHA-256 + policy-aware transfer
│   ├── conflicts.py         # ✅ Pre-flight plan + apply_policy
│   ├── thumbnailer.py       # ⬜ Async pool, GLib.idle_add callbacks
│   └── ejector.py           # ✅ /proc/mounts + udisksctl
└── widgets/                 # ⬜ All Phase 3 widgets
```

See `spec/` for the full specification:

- `spec/requirements.md` — Functional + non-functional requirements (FR-01..FR-54, NFR-01..NFR-06)
- `spec/design.md` — Module interfaces, state machine, conflict policy
- `spec/ui.md` — Window layout, conflict dialogs, interaction flows
- `spec/tasks.md` — Implementation task list with sign-off tracking
- `CLAUDE.md` — Guidance for AI-assisted development sessions

## Supported file extensions

- **Photo (RAW):** `.cr2 .cr3 .nef .nrw .arw .srf .sr2 .dng .orf .rw2 .pef .raf .rwl .mrw .3fr .fff .x3f .erf`
- **Photo (standard):** `.jpg .jpeg .tif .tiff .png`
- **Video:** `.mp4 .mov .mts .m2ts .avi .mxf` — copy/move only, no thumbnail or metadata extraction
