from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pytest
from PIL import Image

from photo_importer.core import metadata
from photo_importer.core.metadata import extract
from photo_importer.models import PhotoMetadata


def _make_image(path: Path, *, fmt: str, dt: str | None = None, model: str | None = None) -> None:
    img = Image.new("RGB", (10, 10), "red")
    exif = img.getexif()
    if model is not None:
        exif[0x0110] = model  # Image Model
    if dt is not None:
        ifd = exif.get_ifd(0x8769)  # ExifIFD pointer
        ifd[0x9003] = dt  # DateTimeOriginal
    img.save(path, format=fmt, exif=exif)


def test_jpeg_with_full_exif(tmp_path):
    p = tmp_path / "IMG.jpg"
    _make_image(p, fmt="JPEG", dt="2024:05:31 14:30:22", model="Canon EOS R5")
    meta = extract(p)
    assert meta.capture_dt == datetime(2024, 5, 31, 14, 30, 22)
    assert meta.camera_model == "Canon EOS R5"


def test_jpeg_with_no_exif(tmp_path):
    p = tmp_path / "IMG.jpg"
    Image.new("RGB", (10, 10), "red").save(p)
    meta = extract(p)
    assert meta == PhotoMetadata()


def test_unreadable_file_returns_empty_without_raise(tmp_path):
    p = tmp_path / "bad.jpg"
    p.write_text("not an image")
    meta = extract(p)
    assert meta == PhotoMetadata()


def test_nonexistent_file_returns_empty_without_raise(tmp_path):
    meta = extract(tmp_path / "missing.jpg")
    assert meta == PhotoMetadata()


def test_raw_extension_with_exif(tmp_path):
    # extract() routes on is_video; non-video files go to exifread regardless of
    # whether the container is JPEG, TIFF, or a TIFF-based RAW (CR2/NEF/ARW/DNG).
    # We embed real EXIF in a JPEG-byte stream and name it .cr2 — that exercises
    # the same code path as a real RAW file with DateTimeOriginal.
    p = tmp_path / "IMG.cr2"
    _make_image(p, fmt="JPEG", dt="2025:01:15 09:00:00", model="Canon EOS R5")
    meta = extract(p)
    assert meta.capture_dt == datetime(2025, 1, 15, 9, 0, 0)
    assert meta.camera_model == "Canon EOS R5"


def test_video_does_not_touch_filesystem(tmp_path, monkeypatch):
    called = False

    def fake_process(*args, **kwargs):
        nonlocal called
        called = True
        return {}

    monkeypatch.setattr(metadata.exifread, "process_file", fake_process)
    meta = extract(tmp_path / "MVI_0001.MP4")
    assert meta == PhotoMetadata()
    assert called is False


@pytest.mark.parametrize("ext", [".mp4", ".mov", ".mts", ".m2ts", ".avi", ".mxf",
                                  ".MP4", ".MOV"])
def test_video_extensions_all_skipped(tmp_path, ext):
    meta = extract(tmp_path / f"clip{ext}")
    assert meta == PhotoMetadata()


def test_datetime_original_preferred_over_image_datetime(tmp_path):
    p = tmp_path / "IMG.jpg"
    img = Image.new("RGB", (10, 10), "red")
    exif = img.getexif()
    exif[0x0132] = "2020:01:01 00:00:00"  # Image DateTime
    ifd = exif.get_ifd(0x8769)
    ifd[0x9003] = "2024:05:31 14:30:22"  # DateTimeOriginal
    img.save(p, exif=exif)
    meta = extract(p)
    assert meta.capture_dt == datetime(2024, 5, 31, 14, 30, 22)


def test_falls_back_to_image_datetime_when_no_original(tmp_path):
    p = tmp_path / "IMG.jpg"
    img = Image.new("RGB", (10, 10), "red")
    exif = img.getexif()
    exif[0x0132] = "2020:01:01 12:00:00"  # only Image DateTime
    img.save(p, exif=exif)
    meta = extract(p)
    assert meta.capture_dt == datetime(2020, 1, 1, 12, 0, 0)


def test_camera_model_only(tmp_path):
    p = tmp_path / "IMG.jpg"
    _make_image(p, fmt="JPEG", model="Nikon Z9")
    meta = extract(p)
    assert meta.camera_model == "Nikon Z9"
    assert meta.capture_dt is None


def test_malformed_datetime_yields_none(tmp_path):
    p = tmp_path / "IMG.jpg"
    img = Image.new("RGB", (10, 10), "red")
    exif = img.getexif()
    ifd = exif.get_ifd(0x8769)
    ifd[0x9003] = "not-a-date"
    img.save(p, exif=exif)
    meta = extract(p)
    assert meta.capture_dt is None
