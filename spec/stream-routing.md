# Spec: Per-Stream Destination & Naming (RAW / Video)

## 1. Motivation

Photographers often want RAW files (and video) filed away from their working
JPEGs — e.g. RAW to a bulk archive volume, video to a media drive — while still
applying the same folder/naming conventions. This feature lets the user route
RAW and Video files to their own destination folders. **All streams use the
main rename pattern** — a separate folder only relocates the files. When nothing
is enabled the app behaves exactly as before.

## 2. Concept: three media streams

Every discovered file belongs to exactly one stream, resolved in this
precedence (a file is never in two streams):

1. **Video** — `scanner.is_video(path)`
2. **RAW** — `scanner.is_raw(path)`
3. **Standard** — everything else (`.jpg .jpeg .tif .tiff .png`)

**Standard** always uses the main destination. **RAW** and **Video** each
*optionally* override the destination root only. Every stream uses the main
rename pattern — separate folders relocate files, they do not rename them
differently.

`scanner.py` splits `PHOTO_EXTENSIONS` into `RAW_EXTENSIONS` +
`STANDARD_EXTENSIONS` (union preserved) and adds `is_raw(path)`.

## 3. Data model

A small reusable route object avoids duplicated per-stream fields
(`photo_importer/settings.py`):

```python
@dataclass
class StreamRoute:
    enabled: bool = False   # send this stream to its own folder
    destination: str = ""   # required when enabled
```

`AppSettings` gains `raw: StreamRoute` and `video: StreamRoute`, serialized as
nested JSON objects. The loader defends against missing/!dict keys so old flat
settings files still load (backward compatible).

`ImportConfig` (`photo_importer/models.py`) gains resolved optionals — `None`
means "fall back to the main destination":

```python
raw_destination: Optional[Path] = None
video_destination: Optional[Path] = None
```

The window populates these from a `StreamRoute` only when `enabled`. Every
stream always uses the main `pattern`.

## 4. Routing + per-stream sequence (`core/conflicts.py`)

`build_plan` classifies each file, picks its destination **root** (all streams
share the main pattern), and maintains a **separate `{sequence}` counter per
target** so each folder is numbered contiguously from `0001`:

```python
counters: dict[str, int] = {}
for photo in photos:
    target = classify(photo.path, config)       # "video" | "raw" | "main"
    counters[target] = counters.get(target, 0) + 1
    sequence = counters[target]
    root = target_root(target, config)
    relative = expand(config.pattern, photo, sequence)
    dest = root / relative.parent / (relative.name + photo.path.suffix)
    # …existing intra-batch dedup + PlannedFile append, unchanged
```

- `classify` returns a stream's override target only if that stream is enabled;
  otherwise the file collapses into `"main"`. So when video routing is off,
  videos share the **main** counter and the main folder stays contiguous — the
  counter keys on where files actually land.
- `renamer.expand` is reused verbatim; the single main pattern applies to all.
- Conflicts, checksum verify, `.part`/atomic replace, and Move-mode source
  deletion are unchanged — they operate on `PlannedFile.dest` regardless of how
  many roots exist. The pre-flight conflict scan spans all roots.

## 5. UI: reusable `StreamRouteBar`

One widget (`widgets/stream_route_bar.py`) — an `Adw.PreferencesGroup` card —
instantiated twice ("RAW Files", "Video Files"), placed in the settings sidebar
after the main Rename bar:

- A switch — **"Send [RAW/Video] files to a separate folder"** (off by default
  → today's behaviour).
- When on, a destination row (path label + "Choose Folder…" chooser) is
  revealed.

The bar emits `route-changed` on any interaction; the window reads current
state via `to_route()` and validity via `is_valid()`.

## 6. Readiness

For **each** enabled stream, its destination must be set. The main destination +
pattern remain required. The Import button is disabled until all active gates
pass. `raw_destination == destination` (or equal to video's) is harmless and
allowed.

## 7. Persistence

`raw`/`video` routes are saved to `~/.config/photo-importer/settings.json` on
change (consistent with how `move_mode` / `pattern` already persist
immediately) and restored on startup.

## 8. Layout

The window uses a two-pane body: a fixed-width (360px) scrolling **settings
sidebar** (source, destination, rename, RAW/Video route cards) and a
**dominant photo grid** that fills the remaining space with its own scrollbar.
The Copy/Move + Import bar is pinned full-width at the bottom. This keeps the
thumbnails as the focus regardless of how many settings are shown.

## 9. Completion summary

When a stream override was used, the completion dialog appends a per-target
breakdown (count → root), e.g.:

```
64 files transferred (1.2 GB)

40 standard → /photos/2026
18 RAW      → /archive/raw/2026
6 video     → /media/video/2026
```

## 10. Out of scope

- Streams beyond RAW / Video.
- A different rename pattern per stream (separate folders relocate only).
- Retroactive re-sorting of prior imports.

## 11. Compatibility

Default `enabled=False` on both streams reproduces current behaviour
byte-for-byte. All model/settings changes are additive; `ImportConfig` gains
only optional fields.
