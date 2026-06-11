# UI Design Specification

## 1. Main Window

Single `Adw.ApplicationWindow` (not multi-page). Minimum size: 900×600.

```
┌─────────────────────────────────────────────────────────────────────┐
│ ╔═══════════════════════════════════════════════════════════════════╗ │
│ ║  Photo Importer                                    [─][□][×]    ║ │
│ ╚═══════════════════════════════════════════════════════════════════╝ │
│                                                                       │
│  ┌─ Source ────────────────────────────────────────────────────────┐  │
│  │  /run/media/stuart/EOS_DIGITAL           [Choose Source…]      │  │
│  └─────────────────────────────────────────────────────────────────┘  │
│                                                                       │
│  ┌─ Destination ───────────────────────────────────────────────────┐  │
│  │  /home/stuart/Photos                    [Choose Destination…]  │  │
│  └─────────────────────────────────────────────────────────────────┘  │
│                                                                       │
│  ┌─ Rename Pattern ────────────────────────────────────────────────┐  │
│  │  Pattern: [{year}/{month}-{day}/{year}{month}{day}_{original}]  │  │
│  │  Preview: 2024/05-31/20240531_143022_IMG_001                    │  │
│  └─────────────────────────────────────────────────────────────────┘  │
│                                                                       │
│  ┌─ Files ─────────────────────────────── 12 of 47 selected ──────┐  │
│  │  [Select All]  [Select None]                                    │  │
│  │                                                                 │  │
│  │  ┌──────┐ ┌──────┐ ┌──────┐ ┌──────┐ ┌──────┐ ┌──────┐       │  │
│  │  │ [✓]  │ │      │ │ [✓]  │ │      │ │ [✓]  │ │      │       │  │
│  │  │ img  │ │ img  │ │ img  │ │ img  │ │ img  │ │ img  │       │  │
│  │  │      │ │      │ │      │ │      │ │      │ │      │       │  │
│  │  │IMG001│ │IMG002│ │IMG003│ │IMG004│ │IMG005│ │IMG006│       │  │
│  │  │05-31 │ │05-31 │ │05-31 │ │05-31 │ │05-31 │ │05-31 │       │  │
│  │  └──────┘ └──────┘ └──────┘ └──────┘ └──────┘ └──────┘       │  │
│  │                                                                 │  │
│  │  (scrollable, reflows with window width)                       │  │
│  └─────────────────────────────────────────────────────────────────┘  │
│                                                                       │
│  ┌─ Import ────────────────────────────────────────────────────────┐  │
│  │  Mode: [  Copy  |  Move  ]          [     Import 12 Files    ]  │  │
│  └─────────────────────────────────────────────────────────────────┘  │
└─────────────────────────────────────────────────────────────────────┘
```

---

## 2. Widget Hierarchy

```
Adw.ApplicationWindow
└── Gtk.Box (orientation=VERTICAL, spacing=0)
    ├── Adw.HeaderBar
    │   └── title: "Photo Importer"
    └── Gtk.ScrolledWindow (vexpand=True for the whole content area? No — see below)
        └── Gtk.Box (orientation=VERTICAL, spacing=12, margin=12)
            ├── Adw.PreferencesGroup (title="Source")
            │   └── Adw.ActionRow
            │       ├── [title] source path label
            │       └── [suffix] Gtk.Button "Choose Source…"
            ├── Adw.PreferencesGroup (title="Destination")
            │   └── Adw.ActionRow
            │       ├── [title] destination path label
            │       └── [suffix] Gtk.Button "Choose Destination…"
            ├── Adw.PreferencesGroup (title="Rename Pattern")
            │   └── Adw.ActionRow
            │       ├── Gtk.Entry (pattern input, hexpand=True)
            │       └── Gtk.Label (preview text, secondary style)
            ├── Gtk.Box (orientation=VERTICAL)  ← "Files" section
            │   ├── Gtk.Box (orientation=HORIZONTAL)  ← toolbar
            │   │   ├── Gtk.Label "N of M selected"
            │   │   ├── (spacer)
            │   │   ├── Gtk.Button "Select All"
            │   │   └── Gtk.Button "Select None"
            │   └── Gtk.ScrolledWindow (vexpand=True)
            │       └── Gtk.GridView
            │           └── [factory → PhotoTile widgets]
            └── Adw.PreferencesGroup (title="Import")
                └── Adw.ActionRow
                    ├── [prefix] Gtk.StackedWidget
                    │     ├── page "mode": Gtk.ToggleButton pair (Copy / Move)
                    │     └── page "progress": Gtk.Box
                    │           ├── Gtk.ProgressBar
                    │           └── Gtk.Label (current filename)
                    └── [suffix] Gtk.Button "Import N Files"
```

---

## 3. PhotoTile Widget

Each tile in the `Gtk.GridView` is a `Gtk.Overlay` containing:

```
Gtk.Overlay (fixed size 200×200, css: "photo-tile")
├── Gtk.Picture (content_fit=COVER, size 200×200)   ← thumbnail or placeholder
├── Gtk.CheckButton (halign=START, valign=START)     ← top-left overlay
│   visible always; checked = selected
└── Gtk.Box (valign=END, css: "tile-caption")        ← bottom overlay
    ├── Gtk.Label (filename, ellipsize=END)
    └── Gtk.Label (date string or "No date", secondary)
```

Selection state drives `CheckButton.set_active()`. Clicking anywhere on the tile toggles selection.

---

## 4. Progress View

When import starts, the Import section transitions to show progress:

```
┌─ Import ────────────────────────────────────────────────────────────┐
│  ████████████████░░░░░░░░░░░░░░░░░░  8 / 12                        │
│  Copying: IMG_0042.CR2                                              │
└─────────────────────────────────────────────────────────────────────┘
```

The Import button is hidden; a "Cancel" button is shown (cancellation stops after the current file completes, never mid-file).

---

## 5. Completion View

After all files are processed, a modal `Adw.MessageDialog` appears:

```
┌──────────────────────────────────────┐
│  Import Complete                     │
│                                      │
│  12 files transferred (1.4 GB)       │
│                                      │
│  ⚠ 1 file failed:                   │
│    IMG_0099.CR2 — permission denied  │
│                                      │
│  [ Eject Drive ]    [ Done ]         │
└──────────────────────────────────────┘
```

- "Eject Drive" is shown only if the source was a mounted device (i.e. `ejector.find_device()` returned a device).
- After clicking "Eject Drive", it is replaced with a spinner, then either "Ejected" or an error message.
- "Done" closes the dialog and resets the window to IDLE state (source field cleared).

---

## 6. Confirmation Dialog (Move Mode)

Before starting a Move import, show:

```
┌──────────────────────────────────────┐
│  Move Files?                         │
│                                      │
│  This will delete 12 files from      │
│  the source after transfer.          │
│  This cannot be undone.              │
│                                      │
│  [ Cancel ]         [ Move Files ]   │
└──────────────────────────────────────┘
```

"Move Files" is the suggested (blue) action. "Cancel" returns to READY_TO_IMPORT state.

---

## 7. Interaction Flows

### 7.1 Normal copy import
1. User clicks "Choose Source…" → folder picker opens → source set.
2. App scans source → discovers N files → thumbnails begin loading.
3. User clicks "Select All".
4. User clicks "Choose Destination…" → folder picker opens → destination set.
5. User edits pattern if desired; live preview updates on each keystroke.
6. User verifies "Copy" mode is selected.
7. User clicks "Import N Files".
8. Progress view shown; thumbnails remain visible.
9. Completion dialog shown → user clicks "Eject Drive" → "Done".

### 7.2 Move import
Steps 1–6 as above, with "Move" selected.
7. User clicks "Import N Files" → confirmation dialog appears.
8. User clicks "Move Files" → import proceeds.

### 7.3 Partial selection
After scan, user clicks individual tiles to select/deselect. Selection counter updates in real time. Import button label reflects current selection count.

### 7.4 Pattern with no EXIF date
Live preview shows `unknown` in date token positions. User can see this before importing and adjust the pattern if desired.

---

## 8. Styling Notes

- Use standard libadwaita CSS classes: `heading`, `caption`, `dim-label`, `suggested-action`, `destructive-action`.
- Selected tile overlay: semi-transparent `accent` background tint on the tile border (4 px), checkbox uses `accent` colour.
- Placeholder thumbnail: `image-missing` icon from the icon theme, centred on a `dim-label` grey fill.
- The tile caption box uses a gradient from transparent to `rgba(0,0,0,0.55)` so text is legible over any image.
- No custom colours; rely on the system Adwaita theme so dark mode works automatically.
