from __future__ import annotations

import io
import logging
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path
from typing import Callable, Optional

import gi

gi.require_version("GdkPixbuf", "2.0")

from gi.repository import GdkPixbuf, GLib  # noqa: E402
from PIL import Image, ImageOps  # noqa: E402

from photo_importer.models import PhotoFile

logger = logging.getLogger(__name__)

THUMB_SIZE: tuple[int, int] = (200, 200)

_RAW_EXTENSIONS: frozenset[str] = frozenset({
    ".cr2", ".cr3", ".nef", ".nrw", ".arw", ".srf", ".sr2", ".dng",
    ".orf", ".rw2", ".pef", ".raf", ".rwl", ".mrw",
    ".3fr", ".fff", ".x3f", ".erf",
})

_MAX_WORKERS = 4

ThumbnailCallback = Callable[[PhotoFile, Optional["GdkPixbuf.Pixbuf"]], None]


class Thumbnailer:
    """Async thumbnail generator with a fixed-size worker pool.

    Results are delivered on the GTK main loop via ``GLib.idle_add``;
    callers can safely mutate widgets from inside the callback.
    """

    def __init__(self) -> None:
        self._executor = ThreadPoolExecutor(max_workers=_MAX_WORKERS)
        self._shutdown = False

    def request(self, photo: PhotoFile, callback: ThumbnailCallback) -> None:
        if photo.is_video:
            photo.thumb_state = "skipped"
            return
        if self._shutdown:
            return
        photo.thumb_state = "loading"
        future = self._executor.submit(_generate, photo.path)
        future.add_done_callback(lambda f: self._deliver(photo, f, callback))

    def shutdown(self) -> None:
        if self._shutdown:
            return
        self._shutdown = True
        self._executor.shutdown(wait=False, cancel_futures=True)

    def _deliver(
        self,
        photo: PhotoFile,
        future: Future,
        callback: ThumbnailCallback,
    ) -> None:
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
            opened.load()
            img = opened

    oriented = ImageOps.exif_transpose(img)
    if oriented is not None:
        img = oriented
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
            img.load()
            return img
        # BITMAP: thumb.data is an already-decoded (H, W, 3) uint8 ndarray.
        # .copy() detaches the PIL image from LibRaw's buffer before the
        # rawpy context closes.
        return Image.fromarray(thumb.data).copy()
