from __future__ import annotations

import logging
import os
from pathlib import Path

logger = logging.getLogger(__name__)


RAW_EXTENSIONS: frozenset[str] = frozenset({
    ".cr2", ".cr3", ".nef", ".nrw", ".arw", ".srf", ".sr2", ".dng",
    ".orf", ".rw2", ".pef", ".raf", ".rwl", ".mrw",
    ".3fr", ".fff", ".x3f", ".erf",
})

STANDARD_EXTENSIONS: frozenset[str] = frozenset({
    ".jpg", ".jpeg", ".tif", ".tiff", ".png",
})

PHOTO_EXTENSIONS: frozenset[str] = RAW_EXTENSIONS | STANDARD_EXTENSIONS

VIDEO_EXTENSIONS: frozenset[str] = frozenset({
    ".mp4", ".mov", ".mts", ".m2ts", ".avi", ".mxf",
})

SUPPORTED_EXTENSIONS: frozenset[str] = PHOTO_EXTENSIONS | VIDEO_EXTENSIONS


def is_video(path: Path) -> bool:
    return path.suffix.lower() in VIDEO_EXTENSIONS


def is_raw(path: Path) -> bool:
    return path.suffix.lower() in RAW_EXTENSIONS


def scan(source: Path) -> list[Path]:
    if not source.is_dir():
        return []

    def on_error(err: OSError) -> None:
        logger.warning("scan: skipping %s: %s", err.filename, err)

    results: list[Path] = []
    for dirpath, _dirnames, filenames in os.walk(source, onerror=on_error):
        for name in filenames:
            p = Path(dirpath) / name
            if p.suffix.lower() in SUPPORTED_EXTENSIONS:
                results.append(p.absolute())

    return sorted(results)
