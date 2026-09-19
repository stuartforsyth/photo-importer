from __future__ import annotations

import io
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
import rawpy
from PIL import Image

from photo_importer.core import metadata
from photo_importer.core.metadata import extract
from photo_importer.core.renamer import expand
from photo_importer.models import PhotoFile, PhotoMetadata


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


# ----- RAW fallback via LibRaw/rawpy (CR3, Fujifilm RAF, …) -----
#
# exifread cannot parse proprietary RAW containers (RAF/CR3), so the real cause
# of "unknown/unknown" folders was a dateless PhotoMetadata. These tests drive
# the rawpy fallback with a fake LibRaw handle so they run without a real RAW.

class _FakeRaw:
    def __init__(self, ts=None, thumb=None):
        self.other = SimpleNamespace(timestamp=ts)
        self._thumb = thumb

    def __enter__(self):
        return self

    def __exit__(self, *_a):
        return False

    def extract_thumb(self):
        if self._thumb is None:
            raise Exception("no embedded thumbnail")
        return self._thumb


def _jpeg_thumb_with_model(model: str) -> SimpleNamespace:
    buf = io.BytesIO()
    img = Image.new("RGB", (8, 8), "red")
    exif = img.getexif()
    exif[0x0110] = model  # Image Model
    img.save(buf, format="JPEG", exif=exif)
    return SimpleNamespace(format=rawpy.ThumbFormat.JPEG, data=buf.getvalue())


def test_raf_date_recovered_via_rawpy_when_exifread_empty(tmp_path, monkeypatch):
    p = tmp_path / "DSCF1755.raf"
    p.write_bytes(b"not a parseable raf")  # exifread yields nothing
    fake = _FakeRaw(ts=datetime(2026, 3, 5, 7, 34, 47))
    monkeypatch.setattr(metadata.rawpy, "imread", lambda _p: fake)
    meta = extract(p)
    assert meta.capture_dt == datetime(2026, 3, 5, 7, 34, 47)


def test_rawpy_epoch_timestamp_treated_as_unknown(tmp_path, monkeypatch):
    p = tmp_path / "IMG.raf"
    p.write_bytes(b"x")
    monkeypatch.setattr(
        metadata.rawpy, "imread", lambda _p: _FakeRaw(ts=datetime(1970, 1, 1, 0, 0, 0))
    )
    assert extract(p).capture_dt is None


def test_raw_camera_model_from_embedded_thumb(tmp_path, monkeypatch):
    p = tmp_path / "DSCF1755.raf"
    p.write_bytes(b"x")
    fake = _FakeRaw(
        ts=datetime(2026, 3, 5, 7, 34, 47), thumb=_jpeg_thumb_with_model("X100F")
    )
    monkeypatch.setattr(metadata.rawpy, "imread", lambda _p: fake)
    meta = extract(p)
    assert meta.camera_model == "X100F"


def test_rawpy_not_called_when_exifread_is_complete(tmp_path, monkeypatch):
    # TIFF-based RAW that exifread reads fully must not trigger the rawpy path.
    p = tmp_path / "IMG.cr2"
    _make_image(p, fmt="JPEG", dt="2025:01:15 09:00:00", model="Canon EOS R5")

    def _boom(_p):
        raise AssertionError("rawpy should not be called")

    monkeypatch.setattr(metadata.rawpy, "imread", _boom)
    meta = extract(p)
    assert meta.capture_dt == datetime(2025, 1, 15, 9, 0, 0)
    assert meta.camera_model == "Canon EOS R5"


def test_rawpy_not_called_for_non_raw(tmp_path, monkeypatch):
    p = tmp_path / "IMG.jpg"
    Image.new("RGB", (10, 10), "red").save(p)

    def _boom(_p):
        raise AssertionError("rawpy should not be called for a JPEG")

    monkeypatch.setattr(metadata.rawpy, "imread", _boom)
    assert extract(p) == PhotoMetadata()


def test_raw_rawpy_failure_is_graceful(tmp_path, monkeypatch):
    p = tmp_path / "IMG.raf"
    p.write_bytes(b"x")

    def _boom(_p):
        raise Exception("libraw could not open file")

    monkeypatch.setattr(metadata.rawpy, "imread", _boom)
    assert extract(p) == PhotoMetadata()


def test_raw_metadata_feeds_rename_pattern_no_unknowns(tmp_path, monkeypatch):
    # Regression for the reported bug: the exact pattern that produced
    # unknown/unknown must now resolve fully for a RAF with a rawpy date.
    p = tmp_path / "DSCF1755.raf"
    p.write_bytes(b"x")
    fake = _FakeRaw(ts=datetime(2026, 3, 5, 7, 34, 47))
    monkeypatch.setattr(metadata.rawpy, "imread", lambda _p: fake)

    photo = PhotoFile(path=p, metadata=extract(p))
    pattern = "{year}/{month}/{year}{month}{day}_{hour}{minute}{second}_{original}"
    out = str(expand(pattern, photo, 1))
    assert "unknown" not in out
    assert out == "2026/03/20260305_073447_DSCF1755"


# ----- Fujifilm RAF fast path (read embedded JPEG EXIF, skip LibRaw) -----

def _make_raf(path: Path, *, dt: str, model: str, jpeg_offset: int = 512) -> None:
    import struct

    buf = io.BytesIO()
    img = Image.new("RGB", (8, 8), "red")
    exif = img.getexif()
    exif[0x0110] = model
    exif.get_ifd(0x8769)[0x9003] = dt  # DateTimeOriginal
    img.save(buf, format="JPEG", exif=exif)
    jpeg = buf.getvalue()

    header = bytearray(160)
    header[:15] = b"FUJIFILMCCD-RAW"
    header[84:92] = struct.pack(">II", jpeg_offset, len(jpeg))
    path.write_bytes(bytes(header).ljust(jpeg_offset, b"\0") + jpeg + b"\0" * 4096)


def test_raf_metadata_read_from_embedded_jpeg_without_rawpy(tmp_path, monkeypatch):
    p = tmp_path / "DSCF0001.RAF"
    _make_raf(p, dt="2026:09:19 10:41:57", model="X-T5")

    def _boom(_p):
        raise AssertionError("rawpy should not be needed for a readable RAF")

    monkeypatch.setattr(metadata.rawpy, "imread", _boom)
    meta = extract(p)
    assert meta.capture_dt == datetime(2026, 9, 19, 10, 41, 57)
    assert meta.camera_model == "X-T5"


def test_raf_with_bad_header_falls_back_to_rawpy(tmp_path, monkeypatch):
    p = tmp_path / "DSCF0002.raf"
    p.write_bytes(b"\0" * 400)  # no Fujifilm magic
    monkeypatch.setattr(
        metadata.rawpy, "imread", lambda _p: _FakeRaw(ts=datetime(2025, 1, 2, 3, 4, 5))
    )
    assert extract(p).capture_dt == datetime(2025, 1, 2, 3, 4, 5)


def test_raf_with_out_of_range_offset_is_graceful(tmp_path, monkeypatch):
    p = tmp_path / "DSCF0003.raf"
    _make_raf(p, dt="2026:09:19 10:41:57", model="X-T5")
    data = bytearray(p.read_bytes())
    data[84:88] = (10**9).to_bytes(4, "big")  # offset far past EOF
    p.write_bytes(bytes(data))

    def _boom(_p):
        raise Exception("libraw could not open file")

    monkeypatch.setattr(metadata.rawpy, "imread", _boom)
    assert extract(p) == PhotoMetadata()
