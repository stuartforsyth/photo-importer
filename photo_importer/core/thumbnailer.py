from __future__ import annotations

import io
import logging
import os
import struct
import threading
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path
from typing import Callable, Optional

import gi

gi.require_version("GdkPixbuf", "2.0")

from gi.repository import GdkPixbuf, GLib  # noqa: E402
import exifread  # noqa: E402
from PIL import Image, ImageOps  # noqa: E402

from photo_importer.models import PhotoFile

logger = logging.getLogger(__name__)

THUMB_SIZE: tuple[int, int] = (200, 200)

_RAW_EXTENSIONS: frozenset[str] = frozenset({
    ".cr2", ".cr3", ".nef", ".nrw", ".arw", ".srf", ".sr2", ".dng",
    ".orf", ".rw2", ".pef", ".raf", ".rwl", ".mrw",
    ".3fr", ".fff", ".x3f", ".erf",
})

# Thumbnailing is a mix of USB reads and decode work; more workers than cores
# still helps because reads block. Capped so we don't thrash a slow drive.
_MAX_WORKERS = min(8, os.cpu_count() or 4)

# JPEGs are decoded at a reduced size via libjpeg DCT scaling (1/2, 1/4, 1/8),
# which is several times faster than a full decode. Twice the target keeps the
# final downscale sharp.
_DRAFT_SIZE: tuple[int, int] = (THUMB_SIZE[0] * 2, THUMB_SIZE[1] * 2)

# Camera files embed a small EXIF thumbnail near the start of the file. Reading
# just this much gives an instant (low-res) preview while the full decode, which
# must read the whole 5-40MB image over USB, catches up in the background.
_PREVIEW_READ_BYTES = 128 * 1024
_PREVIEW_WORKERS = 4
_RAF_MAGIC = b"FUJIFILMCCD-RAW"

# EXIF Orientation value -> PIL transpose (same table Pillow uses internally).
_ORIENTATION_OPS = {
    2: Image.Transpose.FLIP_LEFT_RIGHT,
    3: Image.Transpose.ROTATE_180,
    4: Image.Transpose.FLIP_TOP_BOTTOM,
    5: Image.Transpose.TRANSPOSE,
    6: Image.Transpose.ROTATE_270,
    7: Image.Transpose.TRANSVERSE,
    8: Image.Transpose.ROTATE_90,
}

ThumbnailCallback = Callable[[PhotoFile, Optional["GdkPixbuf.Pixbuf"]], None]


class Thumbnailer:
    """Async thumbnail generator with a fixed-size worker pool.

    Results are delivered on the GTK main loop via ``GLib.idle_add``;
    callers can safely mutate widgets from inside the callback.
    """

    def __init__(self) -> None:
        self._executor = ThreadPoolExecutor(max_workers=_MAX_WORKERS)
        # Separate pool so cheap previews never queue behind slow full decodes.
        self._preview_executor = ThreadPoolExecutor(max_workers=_PREVIEW_WORKERS)
        self._shutdown = False
        self._futures: set[Future] = set()
        self._lock = threading.Lock()

    def request(
        self,
        photo: PhotoFile,
        callback: ThumbnailCallback,
        on_preview: Optional[ThumbnailCallback] = None,
    ) -> None:
        """Generate ``photo``'s thumbnail. ``callback`` fires once with the
        final thumbnail; ``on_preview`` (optional) may fire earlier with a
        quick low-res one, and never after the final result."""
        if photo.is_video:
            photo.thumb_state = "skipped"
            return
        if self._shutdown:
            return
        photo.thumb_state = "loading"
        if on_preview is not None:
            preview = self._preview_executor.submit(_quick_preview, photo.path)
            with self._lock:
                self._futures.add(preview)
            preview.add_done_callback(lambda f: self._deliver_preview(photo, f, on_preview))
        future = self._executor.submit(_generate, photo.path)
        with self._lock:
            self._futures.add(future)
        future.add_done_callback(lambda f: self._deliver(photo, f, callback))

    def cancel_pending(self) -> None:
        """Drop queued work (e.g. when a new source is chosen). Jobs already
        running finish but are ignored by their owner."""
        with self._lock:
            futures = list(self._futures)
            self._futures.clear()
        for future in futures:
            future.cancel()

    def shutdown(self) -> None:
        if self._shutdown:
            return
        self._shutdown = True
        self._executor.shutdown(wait=False, cancel_futures=True)
        self._preview_executor.shutdown(wait=False, cancel_futures=True)

    def _deliver_preview(
        self,
        photo: PhotoFile,
        future: Future,
        callback: ThumbnailCallback,
    ) -> None:
        with self._lock:
            self._futures.discard(future)
        if future.cancelled():
            return
        try:
            pixbuf = future.result()
        except Exception as err:  # noqa: BLE001 — previews are best-effort
            logger.debug("preview failed for %s: %s", photo.path, err)
            return
        if pixbuf is None:
            return

        def on_main() -> bool:
            # The full thumbnail may already have landed; never downgrade it.
            if photo.thumb_state == "loading":
                callback(photo, pixbuf)
            return False

        GLib.idle_add(on_main)

    def _deliver(
        self,
        photo: PhotoFile,
        future: Future,
        callback: ThumbnailCallback,
    ) -> None:
        with self._lock:
            self._futures.discard(future)
        if future.cancelled():
            return
        try:
            pixbuf = future.result()
        except Exception as err:  # noqa: BLE001 — any decode failure is logged + reported
            logger.warning("thumbnail failed for %s: %s", photo.path, err)
            pixbuf = None

        def on_main() -> bool:
            photo.thumb_state = "ready" if pixbuf is not None else "error"
            callback(photo, pixbuf)
            return False

        GLib.idle_add(on_main)


def _generate(path: Path) -> "GdkPixbuf.Pixbuf":
    if path.suffix.lower() in _RAW_EXTENSIONS:
        img = _open_raw(path)
    else:
        # Context-manage the open so the file descriptor is released promptly;
        # load() pulls all pixel data into memory first so the image stays usable.
        with Image.open(path) as opened:
            opened.draft("RGB", _DRAFT_SIZE)  # no-op for non-JPEG
            opened.load()
            img = opened

    oriented = ImageOps.exif_transpose(img)
    if oriented is not None:
        img = oriented
    return _to_pixbuf(img)


def _to_pixbuf(img: "Image.Image") -> "GdkPixbuf.Pixbuf":
    img = ImageOps.fit(img, THUMB_SIZE)
    if img.mode != "RGB":
        img = img.convert("RGB")

    width, height = img.size
    pixels = img.tobytes()
    return GdkPixbuf.Pixbuf.new_from_bytes(
        GLib.Bytes.new(pixels),
        GdkPixbuf.Colorspace.RGB,
        False,
        8,
        width,
        height,
        width * 3,
    )


def _open_raw(path: Path) -> "Image.Image":
    import rawpy

    with rawpy.imread(str(path)) as raw:
        try:
            thumb = raw.extract_thumb()
        except rawpy.LibRawError:
            # No usable embedded thumbnail — fall back to a full demosaic.
            return Image.fromarray(raw.postprocess()).copy()

        if thumb.format is rawpy.ThumbFormat.JPEG:
            img = Image.open(io.BytesIO(thumb.data))
            img.draft("RGB", _DRAFT_SIZE)
            img.load()
            return img
        # BITMAP: thumb.data is an already-decoded (H, W, 3) uint8 ndarray.
        # .copy() detaches the PIL image from LibRaw's buffer before the
        # rawpy context closes.
        return Image.fromarray(thumb.data).copy()


def _quick_preview(path: Path) -> Optional["GdkPixbuf.Pixbuf"]:
    """Thumbnail from the EXIF thumbnail near the start of the file, or None.

    Best-effort: reads at most ``_PREVIEW_READ_BYTES`` and returns None if the
    file has no usable embedded thumbnail in that window.
    """
    with open(path, "rb") as f:
        head = f.read(160)
        offset = 0
        if head.startswith(_RAF_MAGIC) and len(head) >= 92:
            # Fujifilm RAF: the EXIF lives in an embedded JPEG, not at offset 0.
            offset = struct.unpack(">I", head[84:88])[0]
        f.seek(offset)
        data = f.read(_PREVIEW_READ_BYTES)

    tags = exifread.process_file(io.BytesIO(data), details=True)
    raw_thumb = tags.get("JPEGThumbnail")
    if not raw_thumb:
        return None

    with Image.open(io.BytesIO(raw_thumb)) as opened:
        opened.load()
        img = opened
    orientation = tags.get("Image Orientation")
    op = _ORIENTATION_OPS.get(orientation.values[0]) if orientation else None
    if op is not None:
        img = img.transpose(op)
    return _to_pixbuf(img)
