from datetime import datetime
from pathlib import Path

from photo_importer.models import (
    ConflictPolicy,
    FileResolution,
    ImportConfig,
    ImportResult,
    PhotoFile,
    PhotoMetadata,
    PlannedFile,
)


def test_photo_metadata_defaults_to_none():
    meta = PhotoMetadata()
    assert meta.capture_dt is None
    assert meta.camera_model is None


def test_photo_metadata_accepts_values():
    dt = datetime(2024, 5, 31, 14, 30, 22)
    meta = PhotoMetadata(capture_dt=dt, camera_model="Canon EOS R5")
    assert meta.capture_dt == dt
    assert meta.camera_model == "Canon EOS R5"


def test_photo_file_defaults():
    photo = PhotoFile(path=Path("/x/IMG_0001.CR2"), metadata=PhotoMetadata())
    assert photo.is_video is False
    assert photo.thumbnail is None
    assert photo.thumb_state == "pending"


def test_photo_file_video_flag():
    photo = PhotoFile(
        path=Path("/x/MVI_0001.MP4"),
        metadata=PhotoMetadata(),
        is_video=True,
    )
    assert photo.is_video is True


def test_import_config_fields():
    config = ImportConfig(
        destination=Path("/home/u/Photos"),
        pattern="{year}/{original}",
        move_mode=True,
    )
    assert config.destination == Path("/home/u/Photos")
    assert config.pattern == "{year}/{original}"
    assert config.move_mode is True


def test_import_result_defaults_are_empty():
    result = ImportResult()
    assert result.succeeded == []
    assert result.skipped == []
    assert result.failed == []
    assert result.total_bytes == 0


def test_import_result_accepts_values():
    result = ImportResult(
        succeeded=[Path("/a.jpg")],
        skipped=[Path("/b.jpg")],
        failed=[(Path("/c.jpg"), "permission denied")],
        total_bytes=1024,
    )
    assert result.succeeded == [Path("/a.jpg")]
    assert result.skipped == [Path("/b.jpg")]
    assert result.failed == [(Path("/c.jpg"), "permission denied")]
    assert result.total_bytes == 1024


def test_conflict_policy_members():
    assert ConflictPolicy.OVERWRITE_ALL.value == "overwrite_all"
    assert ConflictPolicy.SKIP_ALL.value == "skip_all"
    assert ConflictPolicy.KEEP_BOTH.value == "keep_both"
    assert ConflictPolicy.DECIDE_EACH.value == "decide_each"
    assert len(ConflictPolicy) == 4


def test_file_resolution_members():
    assert FileResolution.OVERWRITE.value == "overwrite"
    assert FileResolution.SKIP.value == "skip"
    assert FileResolution.KEEP_BOTH.value == "keep_both"
    assert len(FileResolution) == 3


def test_planned_file_construction():
    photo = PhotoFile(path=Path("/src/IMG.CR2"), metadata=PhotoMetadata())
    planned = PlannedFile(
        photo=photo,
        dest=Path("/dst/2024/IMG.CR2"),
        exists=True,
        resolution=FileResolution.OVERWRITE,
    )
    assert planned.photo is photo
    assert planned.dest == Path("/dst/2024/IMG.CR2")
    assert planned.exists is True
    assert planned.resolution is FileResolution.OVERWRITE
