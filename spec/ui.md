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

### 3.1 Video Tiles

When `photo.is_video` is True, the tile uses the **video placeholder** instead of a generated thumbnail:

- `Gtk.Picture` displays the `video-x-generic-symbolic` icon, centred on the same `dim-label` grey fill as the photo placeholder. The icon is never replaced — the thumbnailer skips video files entirely (`photo.thumb_state == "skipped"`).
- The bottom caption shows the filename and `"Video"` in place of the date (since no EXIF extraction is performed).
- Selection, checkbox overlay, and click-to-toggle behaviour are identical to photo tiles. Video tiles are first-class members of the grid and count toward the selection total.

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
│  9 files transferred (1.4 GB)        │
│  3 files skipped (existing kept)     │
│                                      │
│  ⚠ 1 file failed:                   │
│    IMG_0099.CR2 — permission denied  │
│                                      │
│  [ Eject Drive ]    [ Done ]         │
└──────────────────────────────────────┘
```

- "Skipped" line is shown only when `ImportResult.skipped` is non-empty.
- "Transferred" includes both new files and overwrites (per the resolved policy).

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

## 6a. Pre-flight Conflict Dialog

After the user clicks Import (and confirms move mode if applicable), the importer builds an `ImportPlan` and checks for destination conflicts. If any exist, this dialog appears before transfer begins:

```
┌──────────────────────────────────────────────────┐
│  Destination Conflicts                           │
│                                                  │
│  3 of 12 files already exist at the destination. │
│  How do you want to proceed?                     │
│                                                  │
│  ( ) Overwrite all                               │
│      Replace every conflicting file.             │
│  ( ) Skip all                                    │
│      Keep existing files; do not transfer        │
│      conflicting sources. (Move mode: sources    │
│      for skipped files are NOT deleted.)         │
│  ( ) Keep both                                   │
│      Append _1, _2 to new files to keep both     │
│      versions.                                   │
│  (•) Decide each                                 │
│      Review each conflict individually.          │
│                                                  │
│  [ Cancel ]                    [ Continue ]      │
└──────────────────────────────────────────────────┘
```

- Default selection: **Decide each** (FR-54). The dialog never persists the previous choice.
- "Continue" with **Decide each** opens the per-file dialog (§6b) once per conflict before any transfer begins.
- "Continue" with any other policy applies it to all conflicts and starts the transfer immediately.
- "Cancel" returns to READY_TO_IMPORT — no files are modified.
- The dialog is suppressed entirely when there are zero conflicts (FR-48).

---

## 6b. Per-file Comparison Dialog

Shown sequentially for each unresolved conflict when **Decide each** is the active policy. The dialog is modal and blocks the window state machine until the user picks an action.

```
┌─ File Exists: IMG_0042.CR2 ──────────────────────── 1 of 3 ┐
│                                                            │
│        SOURCE                       DESTINATION            │
│  ┌────────────────┐            ┌────────────────┐         │
│  │                │            │                │         │
│  │   200 × 200    │            │   200 × 200    │         │
│  │   thumbnail    │            │   thumbnail    │         │
│  │                │            │                │         │
│  └────────────────┘            └────────────────┘         │
│                                                            │
│  Size:  24.1 MB                Size:  23.8 MB              │
│  Date:  2026-06-13 14:30       Date:  2025-11-02 09:14     │
│  Path:  /run/media/EOS/        Path:  /home/stuart/Photos/ │
│         IMG_0042.CR2                  2025/11-02/IMG_0042.CR2│
│                                                            │
│  [ Skip ]                              [ Overwrite ]       │
│  [ Skip All Remaining ]      [ Overwrite All Remaining ]   │
└────────────────────────────────────────────────────────────┘
```

- Title bar shows progress through the conflict queue (e.g. `1 of 3`).
- Thumbnails use the same 200×200 generator as the grid. Video sources display the video placeholder (`video-x-generic-symbolic`); video destinations do the same. If thumbnail generation for either side fails, the standard `image-missing` placeholder is shown — the dialog never blocks waiting for a thumbnail (NFR-01).
- File size formatted with `humanize.naturalsize` (e.g. `24.1 MB`, `780 KB`). Date is the file's `mtime` formatted `YYYY-MM-DD HH:MM`.
- **Skip** / **Overwrite** apply only to the current file and advance to the next conflict.
- **Skip All Remaining** / **Overwrite All Remaining** apply the chosen action to the current file *and* every remaining unresolved conflict in the queue, then close the dialog and start the transfer.
- "Overwrite" is the destructive action and is styled with libadwaita's `destructive-action` CSS class. "Skip" is the default action (Enter key).
- Closing the dialog via Esc or window-close is equivalent to **Cancel** — returns to READY_TO_IMPORT and discards any per-file decisions already made.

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

### 7.5 Mixed photo and video import
Source contains both photos and videos. The grid shows photo thumbnails alongside video placeholder tiles (film icon). User can select any mix; the import bar count and Import button label include both. Date tokens for video files resolve to `unknown` in the live preview and final filename, while `{original}` and `{sequence}` work as normal. Copy/move and SHA-256 verification apply to videos identically to photos.

### 7.6 Re-importing the same card (conflict resolution)
1. User has imported once. They click Import again with the same selection and destination.
2. After move-mode confirmation (if applicable), the pre-flight conflict dialog appears: `3 of 12 files already exist at the destination`.
3. **Path A — bulk policy:** User picks **Overwrite all** (or **Skip all**, or **Keep both**) and clicks Continue. Transfer starts immediately with that policy applied to all 3 conflicts.
4. **Path B — per-file review:** User leaves **Decide each** selected and clicks Continue. The comparison dialog appears for the first conflict (titled `1 of 3`). User clicks **Skip**; the dialog redraws with the second conflict (`2 of 3`). User clicks **Overwrite All Remaining**; the dialog closes and transfer begins with conflicts 2 and 3 both marked Overwrite.
5. Completion dialog summary distinguishes transferred (incl. overwrites), skipped, and failed counts.

---

## 8. Styling Notes

- Use standard libadwaita CSS classes: `heading`, `caption`, `dim-label`, `suggested-action`, `destructive-action`.
- Selected tile overlay: semi-transparent `accent` background tint on the tile border (4 px), checkbox uses `accent` colour.
- Placeholder thumbnail (photo): `image-missing` icon from the icon theme, centred on a `dim-label` grey fill.
- Placeholder thumbnail (video): `video-x-generic-symbolic` icon from the icon theme, centred on the same `dim-label` grey fill.
- The tile caption box uses a gradient from transparent to `rgba(0,0,0,0.55)` so text is legible over any image.
- No custom colours; rely on the system Adwaita theme so dark mode works automatically.
