from __future__ import annotations

import io
import logging
import struct
from datetime import datetime
from pathlib import Path

import exifread
import rawpy

from photo_importer.core.scanner import is_raw, is_video
from photo_importer.models import PhotoMetadata

logger = logging.getLogger(__name__)

_EXIF_DATETIME_FORMAT = "%Y:%m:%d %H:%M:%S"
_DATETIME_TAGS = ("EXIF DateTimeOriginal", "Image DateTime")
_MODEL_TAG = "Image Model"

# Fujifilm RAF: a fixed header carries the offset/length of an embedded full
# JPEG whose EXIF holds the capture time and camera model. Reading just its
# first bytes is ~60x cheaper than opening the 40MB+ file through LibRaw.
_RAF_MAGIC = b"FUJIFILMCCD-RAW"
_RAF_HEADER_SIZE = 160
_RAF_JPEG_FIELD = slice(84, 92)  # big-endian uint32 offset, uint32 length
_RAF_EXIF_READ_BYTES = 64 * 1024


def extract(path: Path) -> PhotoMetadata:
    if is_video(path):
        return PhotoMetadata()

    if path.suffix.lower() == ".raf":
        meta = _extract_from_raf_preview(path)
    else:
        meta = _extract_with_exifread(path)

    # exifread reads TIFF-based RAW (CR2/NEF/ARW/DNG/ORF…) but NOT proprietary
    # containers like Fujifilm RAF or Canon CR3, so those come back dateless and
    # every date token resolves to "unknown". Fall back to LibRaw (rawpy), which
    # parses the capture time and embedded preview EXIF across all formats.
    if is_raw(path) and (meta.capture_dt is None or meta.camera_model is None):
        meta = _fill_from_rawpy(path, meta)

    return meta


def _extract_with_exifread(path: Path) -> PhotoMetadata:
    try:
        with open(path, "rb") as f:
            tags = exifread.process_file(f, details=False)
    except Exception as err:
        logger.warning("metadata: failed to read %s: %s", path, err)
        return PhotoMetadata()

    return PhotoMetadata(
        capture_dt=_parse_datetime(tags),
        camera_model=_parse_model(tags),
    )


def _extract_from_raf_preview(path: Path) -> PhotoMetadata:
    try:
        with open(path, "rb") as f:
            header = f.read(_RAF_HEADER_SIZE)
            if not header.startswith(_RAF_MAGIC) or len(header) < _RAF_JPEG_FIELD.stop:
                return PhotoMetadata()
            offset, length = struct.unpack(">II", header[_RAF_JPEG_FIELD])
            if offset <= 0 or length <= 0:
                return PhotoMetadata()
            f.seek(offset)
            data = f.read(min(length, _RAF_EXIF_READ_BYTES))
        tags = exifread.process_file(io.BytesIO(data), details=False)
    except Exception as err:
        logger.warning("metadata: failed to read RAF preview of %s: %s", path, err)
        return PhotoMetadata()

    return PhotoMetadata(
        capture_dt=_parse_datetime(tags),
        camera_model=_parse_model(tags),
    )


def _fill_from_rawpy(path: Path, meta: PhotoMetadata) -> PhotoMetadata:
    """Backfill missing date/camera for a RAW file using LibRaw."""
    capture_dt = meta.capture_dt
    camera_model = meta.camera_model
    try:
        with rawpy.imread(str(path)) as raw:
            if capture_dt is None:
                capture_dt = _raw_timestamp(raw)
            if camera_model is None:
                camera_model = _model_from_raw_thumb(raw)
    except Exception as err:
        logger.warning("metadata: rawpy could not read %s: %s", path, err)

    return PhotoMetadata(capture_dt=capture_dt, camera_model=camera_model)


def _raw_timestamp(raw: "rawpy.RawPy") -> datetime | None:
    try:
        ts = raw.other.timestamp
    except Exception:
        return None
    # LibRaw reports 0 (→ 1970-01-01) when the file carries no timestamp.
    if ts is None or ts.year <= 1970:
        return None
    return ts


def _model_from_raw_thumb(raw: "rawpy.RawPy") -> str | None:
    """Read the camera model from the embedded preview JPEG's EXIF.

    LibRaw does not expose the camera body model directly, but the embedded
    preview (which we already rely on for thumbnails) carries full EXIF.
    """
    try:
        thumb = raw.extract_thumb()
    except Exception:
        return None
    if thumb.format is not rawpy.ThumbFormat.JPEG:
        return None
    try:
        tags = exifread.process_file(io.BytesIO(thumb.data), details=False)
    except Exception:
        return None
    return _parse_model(tags)


def _parse_datetime(tags: dict) -> datetime | None:
    for tag in _DATETIME_TAGS:
        if tag in tags:
            try:
                return datetime.strptime(str(tags[tag]), _EXIF_DATETIME_FORMAT)
            except ValueError:
                continue
    return None


def _parse_model(tags: dict) -> str | None:
    if _MODEL_TAG not in tags:
        return None
    value = str(tags[_MODEL_TAG]).strip()
    return value or None
