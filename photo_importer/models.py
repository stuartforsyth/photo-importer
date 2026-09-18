from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from pathlib import Path
from typing import TYPE_CHECKING, Optional

if TYPE_CHECKING:
    from gi.repository import GdkPixbuf


@dataclass
class PhotoMetadata:
    capture_dt: Optional[datetime] = None
    camera_model: Optional[str] = None


@dataclass
class PhotoFile:
    path: Path
    metadata: PhotoMetadata
    is_video: bool = False
    thumbnail: Optional["GdkPixbuf.Pixbuf"] = field(default=None, repr=False)
    thumb_state: str = "pending"


@dataclass
class ImportConfig:
    destination: Path
    pattern: str
    move_mode: bool
    # Optional separate destination folders for RAW / Video. None means "route
    # this stream to the main destination" (see core/conflicts.build_plan). All
    # streams always use the main ``pattern``.
    raw_destination: Optional[Path] = None
    video_destination: Optional[Path] = None


@dataclass
class ImportResult:
    succeeded: list[Path] = field(default_factory=list)
    skipped: list[Path] = field(default_factory=list)
    failed: list[tuple[Path, str]] = field(default_factory=list)
    total_bytes: int = 0


class ConflictPolicy(Enum):
    OVERWRITE_ALL = "overwrite_all"
    SKIP_ALL = "skip_all"
    KEEP_BOTH = "keep_both"
    DECIDE_EACH = "decide_each"


class FileResolution(Enum):
    OVERWRITE = "overwrite"
    SKIP = "skip"
    KEEP_BOTH = "keep_both"


@dataclass
class PlannedFile:
    photo: PhotoFile
    dest: Path
    exists: bool
    resolution: FileResolution
