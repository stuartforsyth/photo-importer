from __future__ import annotations

import hashlib
import logging
import os
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from photo_importer.models import (
    FileResolution,
    ImportConfig,
    ImportResult,
    PlannedFile,
)

logger = logging.getLogger(__name__)

_PART_SUFFIX = ".part"
_MAX_KEEP_BOTH_SUFFIX = 999
_HASH_CHUNK_SIZE = 64 * 1024


@dataclass
class ProgressEvent:
    current: int
    total: int
    current_file: str


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(_HASH_CHUNK_SIZE):
            h.update(chunk)
    return h.hexdigest()


def run_import(
    plan: list[PlannedFile],
    config: ImportConfig,
    on_progress: Callable[[ProgressEvent], None],
) -> ImportResult:
    result = ImportResult()
    total = len(plan)

    for i, entry in enumerate(plan, start=1):
        source = entry.photo.path
        event = ProgressEvent(current=i, total=total, current_file=source.name)

        if entry.resolution is FileResolution.SKIP:
            result.skipped.append(source)
            on_progress(event)
            continue

        if entry.resolution is FileResolution.KEEP_BOTH:
            final_dest = _next_free_path(entry.dest)
            if final_dest is None:
                result.failed.append(
                    (source, f"could not find free path within {_MAX_KEEP_BOTH_SUFFIX} attempts")
                )
                on_progress(event)
                continue
        else:  # OVERWRITE
            final_dest = entry.dest

        try:
            _transfer_one(source, final_dest, move=config.move_mode)
        except Exception as err:
            logger.warning("import: %s failed: %s", source, err)
            result.failed.append((source, str(err)))
            on_progress(event)
            continue

        result.succeeded.append(source)
        result.total_bytes += final_dest.stat().st_size
        on_progress(event)

    return result


def _next_free_path(dest: Path) -> Path | None:
    if not dest.exists():
        return dest
    stem = dest.stem
    suffix = dest.suffix
    parent = dest.parent
    for i in range(1, _MAX_KEEP_BOTH_SUFFIX + 1):
        candidate = parent / f"{stem}_{i}{suffix}"
        if not candidate.exists():
            return candidate
    return None


def _transfer_one(source: Path, dest: Path, *, move: bool) -> None:
    # Importing a file onto itself (destination inside the source tree) would
    # replace it with a copy and, in move mode, then delete the only copy.
    if dest.exists() and os.path.samefile(source, dest):
        raise OSError("source and destination are the same file")

    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.parent / (dest.name + _PART_SUFFIX)

    try:
        shutil.copy2(source, tmp)
        if sha256(source) != sha256(tmp):
            raise OSError("SHA-256 checksum mismatch after copy")
        os.replace(tmp, dest)
    except Exception:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError as cleanup_err:
                logger.warning("import: could not remove %s: %s", tmp, cleanup_err)
        raise

    if move:
        try:
            source.unlink()
        except OSError as err:
            raise OSError(f"failed to delete source after move: {err}") from err
