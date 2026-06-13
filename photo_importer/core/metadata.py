from __future__ import annotations

import logging
from datetime import datetime
from pathlib import Path

import exifread

from photo_importer.core.scanner import is_video
from photo_importer.models import PhotoMetadata

logger = logging.getLogger(__name__)

_EXIF_DATETIME_FORMAT = "%Y:%m:%d %H:%M:%S"
_DATETIME_TAGS = ("EXIF DateTimeOriginal", "Image DateTime")
_MODEL_TAG = "Image Model"


def extract(path: Path) -> PhotoMetadata:
    if is_video(path):
        return PhotoMetadata()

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
