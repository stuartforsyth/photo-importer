from __future__ import annotations

import os
from pathlib import Path

import pytest

from photo_importer.core import scanner
from photo_importer.core.scanner import (
    PHOTO_EXTENSIONS,
    RAW_EXTENSIONS,
    STANDARD_EXTENSIONS,
    SUPPORTED_EXTENSIONS,
    VIDEO_EXTENSIONS,
    is_raw,
    is_video,
    scan,
)


def _touch(p: Path) -> Path:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(b"")
    return p


def test_supported_extensions_is_union():
    assert SUPPORTED_EXTENSIONS == PHOTO_EXTENSIONS | VIDEO_EXTENSIONS
    assert PHOTO_EXTENSIONS.isdisjoint(VIDEO_EXTENSIONS)


def test_photo_extensions_include_raw_and_standard():
    for ext in (".jpg", ".jpeg", ".png", ".tif", ".tiff", ".cr2", ".cr3",
                ".nef", ".arw", ".dng", ".orf", ".rw2", ".raf"):
        assert ext in PHOTO_EXTENSIONS


def test_video_extensions_are_correct_set():
    assert VIDEO_EXTENSIONS == {".mp4", ".mov", ".mts", ".m2ts", ".avi", ".mxf"}


def test_is_video_true_for_all_video_extensions():
    for ext in VIDEO_EXTENSIONS:
        assert is_video(Path(f"/x/clip{ext}")) is True


def test_is_video_false_for_all_photo_extensions():
    for ext in PHOTO_EXTENSIONS:
        assert is_video(Path(f"/x/img{ext}")) is False


def test_is_video_case_insensitive():
    assert is_video(Path("/x/CLIP.MP4")) is True
    assert is_video(Path("/x/CLIP.MoV")) is True
    assert is_video(Path("/x/IMG.JPG")) is False


def test_is_video_false_for_unknown_extension():
    assert is_video(Path("/x/notes.txt")) is False
    assert is_video(Path("/x/no_extension")) is False


# ----- RAW classification -----

def test_photo_extensions_split_into_raw_and_standard():
    assert PHOTO_EXTENSIONS == RAW_EXTENSIONS | STANDARD_EXTENSIONS
    assert RAW_EXTENSIONS.isdisjoint(STANDARD_EXTENSIONS)


def test_standard_extensions_are_correct_set():
    assert STANDARD_EXTENSIONS == {".jpg", ".jpeg", ".tif", ".tiff", ".png"}


def test_is_raw_true_for_all_raw_extensions():
    for ext in RAW_EXTENSIONS:
        assert is_raw(Path(f"/x/img{ext}")) is True


def test_is_raw_false_for_standard_and_video():
    for ext in STANDARD_EXTENSIONS | VIDEO_EXTENSIONS:
        assert is_raw(Path(f"/x/img{ext}")) is False


def test_is_raw_case_insensitive():
    assert is_raw(Path("/x/IMG.CR2")) is True
    assert is_raw(Path("/x/IMG.NeF")) is True
    assert is_raw(Path("/x/IMG.JPG")) is False


def test_is_raw_false_for_unknown_extension():
    assert is_raw(Path("/x/notes.txt")) is False
    assert is_raw(Path("/x/no_extension")) is False


def test_scan_returns_empty_for_nonexistent(tmp_path):
    assert scan(tmp_path / "does-not-exist") == []


def test_scan_returns_empty_for_file_path(tmp_path):
    f = _touch(tmp_path / "IMG.jpg")
    assert scan(f) == []


def test_scan_returns_sorted_absolute_paths(tmp_path):
    _touch(tmp_path / "b.jpg")
    _touch(tmp_path / "a.jpg")
    _touch(tmp_path / "c.jpg")
    result = scan(tmp_path)
    assert [p.name for p in result] == ["a.jpg", "b.jpg", "c.jpg"]
    assert all(p.is_absolute() for p in result)


def test_scan_is_case_insensitive_on_extensions(tmp_path):
    _touch(tmp_path / "lower.jpg")
    _touch(tmp_path / "UPPER.JPG")
    _touch(tmp_path / "Mixed.CR2")
    names = {p.name for p in scan(tmp_path)}
    assert names == {"lower.jpg", "UPPER.JPG", "Mixed.CR2"}


def test_scan_finds_mixed_photo_and_video(tmp_path):
    _touch(tmp_path / "IMG_0001.CR2")
    _touch(tmp_path / "IMG_0002.jpg")
    _touch(tmp_path / "MVI_0001.MP4")
    _touch(tmp_path / "MVI_0002.mov")
    names = {p.name for p in scan(tmp_path)}
    assert names == {"IMG_0001.CR2", "IMG_0002.jpg", "MVI_0001.MP4", "MVI_0002.mov"}


def test_scan_ignores_non_media_files(tmp_path):
    _touch(tmp_path / "IMG.jpg")
    _touch(tmp_path / "notes.txt")
    _touch(tmp_path / "thumbs.db")
    _touch(tmp_path / "no_extension")
    _touch(tmp_path / "archive.zip")
    names = {p.name for p in scan(tmp_path)}
    assert names == {"IMG.jpg"}


def test_scan_recurses_into_subdirectories(tmp_path):
    _touch(tmp_path / "DCIM" / "100CANON" / "IMG_0001.CR2")
    _touch(tmp_path / "DCIM" / "100CANON" / "IMG_0002.JPG")
    _touch(tmp_path / "DCIM" / "101CANON" / "IMG_0003.cr2")
    _touch(tmp_path / "DCIM" / "MISC" / "notes.txt")
    result = scan(tmp_path)
    assert [p.name for p in result] == ["IMG_0001.CR2", "IMG_0002.JPG", "IMG_0003.cr2"]


@pytest.mark.skipif(os.geteuid() == 0, reason="root bypasses permission checks")
def test_scan_handles_permission_errors(tmp_path, caplog):
    _touch(tmp_path / "ok.jpg")
    locked = tmp_path / "locked"
    _touch(locked / "hidden.jpg")
    locked.chmod(0o000)
    try:
        result = scan(tmp_path)
        # Outer file still discovered; locked dir contents skipped, no raise.
        assert any(p.name == "ok.jpg" for p in result)
        assert all(p.name != "hidden.jpg" for p in result)
    finally:
        locked.chmod(0o755)


def test_scan_logs_warning_on_permission_error(tmp_path, caplog):
    if os.geteuid() == 0:
        pytest.skip("root bypasses permission checks")
    _touch(tmp_path / "locked" / "hidden.jpg")
    (tmp_path / "locked").chmod(0o000)
    try:
        with caplog.at_level("WARNING", logger=scanner.__name__):
            scan(tmp_path)
        assert any("skipping" in r.message for r in caplog.records)
    finally:
        (tmp_path / "locked").chmod(0o755)


# ----- live progress -----

def test_scan_reports_found_counts(tmp_path):
    for i in range(60):
        (tmp_path / f"IMG_{i:03d}.jpg").write_bytes(b"x")
    (tmp_path / "notes.txt").write_bytes(b"x")
    seen: list[int] = []

    results = scan(tmp_path, seen.append)

    assert len(results) == 60
    assert seen == sorted(seen)          # monotonic
    assert seen[-1] == 60                # always ends on the final total
    assert len(seen) >= 3                # periodic, not just at the end


def test_scan_without_callback_still_works(tmp_path):
    (tmp_path / "a.jpg").write_bytes(b"x")
    assert scan(tmp_path) == [tmp_path / "a.jpg"]
