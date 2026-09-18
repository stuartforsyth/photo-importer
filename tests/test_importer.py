from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from photo_importer.core import importer
from photo_importer.core.importer import (
    ProgressEvent,
    _next_free_path,
    run_import,
    sha256,
)
from photo_importer.models import (
    FileResolution,
    ImportConfig,
    PhotoFile,
    PhotoMetadata,
    PlannedFile,
)


def _make_source(tmp_path: Path, name: str = "IMG.JPG", content: bytes = b"hello") -> Path:
    p = tmp_path / "src" / name
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(content)
    return p


def _planned(
    source: Path,
    dest: Path,
    *,
    resolution: FileResolution = FileResolution.OVERWRITE,
    exists: bool = False,
) -> PlannedFile:
    return PlannedFile(
        photo=PhotoFile(path=source, metadata=PhotoMetadata()),
        dest=dest,
        exists=exists,
        resolution=resolution,
    )


def _config(dest_root: Path, *, move: bool = False) -> ImportConfig:
    return ImportConfig(destination=dest_root, pattern="{original}", move_mode=move)


def _noop(_event: ProgressEvent) -> None:
    pass


# ----- sha256 -----

def test_sha256_known_content(tmp_path):
    p = tmp_path / "x.bin"
    p.write_bytes(b"hello")
    assert sha256(p) == hashlib.sha256(b"hello").hexdigest()


def test_sha256_large_file_chunked(tmp_path):
    p = tmp_path / "big.bin"
    data = b"A" * (200 * 1024)
    p.write_bytes(data)
    assert sha256(p) == hashlib.sha256(data).hexdigest()


def test_sha256_empty_file(tmp_path):
    p = tmp_path / "empty.bin"
    p.write_bytes(b"")
    assert sha256(p) == hashlib.sha256(b"").hexdigest()


# ----- _next_free_path -----

def test_next_free_path_returns_dest_when_not_exists(tmp_path):
    assert _next_free_path(tmp_path / "IMG.JPG") == tmp_path / "IMG.JPG"


def test_next_free_path_skips_existing_suffixes(tmp_path):
    (tmp_path / "IMG.JPG").write_bytes(b"")
    (tmp_path / "IMG_1.JPG").write_bytes(b"")
    (tmp_path / "IMG_2.JPG").write_bytes(b"")
    assert _next_free_path(tmp_path / "IMG.JPG") == tmp_path / "IMG_3.JPG"


# ----- OVERWRITE -----

def test_overwrite_no_existing_dest_creates_file(tmp_path):
    source = _make_source(tmp_path, content=b"abc")
    dest = tmp_path / "dst" / "IMG.JPG"
    result = run_import([_planned(source, dest)], _config(tmp_path / "dst"), _noop)

    assert dest.read_bytes() == b"abc"
    assert source.exists()  # copy mode keeps source
    assert result.succeeded == [source]
    assert result.skipped == []
    assert result.failed == []
    assert result.total_bytes == 3


def test_overwrite_existing_dest_replaces_via_part(tmp_path):
    source = _make_source(tmp_path, content=b"new content")
    dest = tmp_path / "dst" / "IMG.JPG"
    dest.parent.mkdir(parents=True)
    dest.write_bytes(b"old content")

    run_import([_planned(source, dest, exists=True)], _config(tmp_path / "dst"), _noop)

    assert dest.read_bytes() == b"new content"
    assert not (dest.parent / (dest.name + ".part")).exists()


def test_creates_nested_destination_directories(tmp_path):
    source = _make_source(tmp_path, content=b"x")
    dest = tmp_path / "dst" / "2024" / "05-31" / "IMG.JPG"

    run_import([_planned(source, dest)], _config(tmp_path / "dst"), _noop)

    assert dest.exists()


# ----- KEEP_BOTH -----

def test_keep_both_appends_underscore_one(tmp_path):
    source = _make_source(tmp_path, content=b"new")
    dest = tmp_path / "dst" / "IMG.JPG"
    dest.parent.mkdir(parents=True)
    dest.write_bytes(b"original")

    run_import(
        [_planned(source, dest, exists=True, resolution=FileResolution.KEEP_BOTH)],
        _config(tmp_path / "dst"),
        _noop,
    )

    assert dest.read_bytes() == b"original"
    suffixed = dest.parent / "IMG_1.JPG"
    assert suffixed.exists()
    assert suffixed.read_bytes() == b"new"


def test_keep_both_walks_through_existing_suffixes(tmp_path):
    source = _make_source(tmp_path, content=b"x")
    dest = tmp_path / "dst" / "IMG.JPG"
    dest.parent.mkdir(parents=True)
    dest.write_bytes(b"0")
    (dest.parent / "IMG_1.JPG").write_bytes(b"1")
    (dest.parent / "IMG_2.JPG").write_bytes(b"2")

    run_import(
        [_planned(source, dest, exists=True, resolution=FileResolution.KEEP_BOTH)],
        _config(tmp_path / "dst"),
        _noop,
    )

    assert (dest.parent / "IMG_3.JPG").read_bytes() == b"x"


def test_keep_both_exhaustion_records_failure(tmp_path, monkeypatch):
    source = _make_source(tmp_path, content=b"x")
    dest = tmp_path / "dst" / "IMG.JPG"
    dest.parent.mkdir(parents=True)
    dest.write_bytes(b"original")

    monkeypatch.setattr(importer, "_next_free_path", lambda _: None)

    result = run_import(
        [_planned(source, dest, exists=True, resolution=FileResolution.KEEP_BOTH)],
        _config(tmp_path / "dst"),
        _noop,
    )

    assert dest.read_bytes() == b"original"
    assert result.succeeded == []
    assert len(result.failed) == 1
    assert result.failed[0][0] == source


# ----- SKIP -----

def test_skip_preserves_both_source_and_dest(tmp_path):
    source = _make_source(tmp_path, content=b"src")
    dest = tmp_path / "dst" / "IMG.JPG"
    dest.parent.mkdir(parents=True)
    dest.write_bytes(b"existing")

    result = run_import(
        [_planned(source, dest, exists=True, resolution=FileResolution.SKIP)],
        _config(tmp_path / "dst"),
        _noop,
    )

    assert dest.read_bytes() == b"existing"
    assert source.exists()
    assert result.succeeded == []
    assert result.skipped == [source]
    assert result.failed == []
    assert result.total_bytes == 0


def test_skip_in_move_mode_does_not_delete_source(tmp_path):
    """FR-53: Skip resolution must leave source intact even in Move mode."""
    source = _make_source(tmp_path, content=b"src")
    dest = tmp_path / "dst" / "IMG.JPG"
    dest.parent.mkdir(parents=True)
    dest.write_bytes(b"existing")

    result = run_import(
        [_planned(source, dest, exists=True, resolution=FileResolution.SKIP)],
        _config(tmp_path / "dst", move=True),
        _noop,
    )

    assert source.exists()
    assert dest.read_bytes() == b"existing"
    assert result.skipped == [source]


# ----- Move mode -----

def test_move_mode_deletes_source_after_verified_copy(tmp_path):
    source = _make_source(tmp_path, content=b"data")
    dest = tmp_path / "dst" / "IMG.JPG"

    run_import([_planned(source, dest)], _config(tmp_path / "dst", move=True), _noop)

    assert dest.read_bytes() == b"data"
    assert not source.exists()


def test_move_onto_itself_fails_and_keeps_file(tmp_path):
    source = _make_source(tmp_path, content=b"data")

    result = run_import(
        [_planned(source, source, exists=True)],
        _config(source.parent, move=True),
        _noop,
    )

    assert source.read_bytes() == b"data"
    assert result.succeeded == []
    assert len(result.failed) == 1


def test_move_mode_mixed_plan_only_deletes_transferred_sources(tmp_path):
    src_a = _make_source(tmp_path, name="A.JPG", content=b"a")
    src_b = _make_source(tmp_path, name="B.JPG", content=b"b")
    dst_a = tmp_path / "dst" / "A.JPG"
    dst_b = tmp_path / "dst" / "B.JPG"
    dst_b.parent.mkdir(parents=True)
    dst_b.write_bytes(b"existing")

    plan = [
        _planned(src_a, dst_a),
        _planned(src_b, dst_b, exists=True, resolution=FileResolution.SKIP),
    ]
    result = run_import(plan, _config(tmp_path / "dst", move=True), _noop)

    assert not src_a.exists()  # transferred and deleted
    assert src_b.exists()  # skipped, preserved
    assert dst_b.read_bytes() == b"existing"
    assert result.succeeded == [src_a]
    assert result.skipped == [src_b]


# ----- Failure paths -----

def test_io_error_records_failure_and_continues(tmp_path, monkeypatch):
    src_a = _make_source(tmp_path, name="A.JPG", content=b"a")
    src_b = _make_source(tmp_path, name="B.JPG", content=b"b")
    dst_a = tmp_path / "dst" / "A.JPG"
    dst_b = tmp_path / "dst" / "B.JPG"

    real_copy = importer.shutil.copy2

    def fake_copy(src, dst, *args, **kwargs):
        if Path(src).name == "A.JPG":
            raise OSError("simulated I/O error")
        return real_copy(src, dst, *args, **kwargs)

    monkeypatch.setattr(importer.shutil, "copy2", fake_copy)

    plan = [_planned(src_a, dst_a), _planned(src_b, dst_b)]
    result = run_import(plan, _config(tmp_path / "dst"), _noop)

    assert len(result.failed) == 1
    assert result.failed[0][0] == src_a
    assert "simulated I/O error" in result.failed[0][1]
    assert result.succeeded == [src_b]
    assert not (dst_a.parent / (dst_a.name + ".part")).exists()
    assert dst_b.read_bytes() == b"b"


def test_io_error_does_not_disturb_pre_existing_dest(tmp_path, monkeypatch):
    source = _make_source(tmp_path, content=b"new")
    dest = tmp_path / "dst" / "IMG.JPG"
    dest.parent.mkdir(parents=True)
    dest.write_bytes(b"original")

    def fake_copy(src, dst, *args, **kwargs):
        Path(dst).write_bytes(b"partial garbage")
        raise OSError("mid-copy failure")

    monkeypatch.setattr(importer.shutil, "copy2", fake_copy)

    result = run_import([_planned(source, dest, exists=True)], _config(tmp_path / "dst"), _noop)

    assert dest.read_bytes() == b"original"
    assert not (dest.parent / (dest.name + ".part")).exists()
    assert len(result.failed) == 1


def test_checksum_mismatch_records_failure_and_cleans_up(tmp_path, monkeypatch):
    source = _make_source(tmp_path, content=b"original")
    dest = tmp_path / "dst" / "IMG.JPG"

    def fake_copy(src, dst, *args, **kwargs):
        Path(dst).write_bytes(b"corrupted bytes")  # different content

    monkeypatch.setattr(importer.shutil, "copy2", fake_copy)

    result = run_import([_planned(source, dest)], _config(tmp_path / "dst"), _noop)

    assert not dest.exists()
    assert not (dest.parent / (dest.name + ".part")).exists()
    assert len(result.failed) == 1
    assert "checksum" in result.failed[0][1].lower() or "sha-256" in result.failed[0][1].lower()


def test_move_source_unlink_failure_records_failure(tmp_path, monkeypatch):
    source = _make_source(tmp_path, content=b"data")
    dest = tmp_path / "dst" / "IMG.JPG"

    real_unlink = Path.unlink

    def fake_unlink(self, *args, **kwargs):
        if self == source:
            raise PermissionError("simulated unlink failure")
        return real_unlink(self, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", fake_unlink)

    result = run_import([_planned(source, dest)], _config(tmp_path / "dst", move=True), _noop)

    assert dest.read_bytes() == b"data"  # copy completed
    assert source.exists()  # unlink failed
    assert len(result.failed) == 1
    assert "source" in result.failed[0][1].lower() or "delete" in result.failed[0][1].lower()


# ----- Progress events -----

def test_on_progress_called_once_per_plan_entry(tmp_path):
    src_a = _make_source(tmp_path, name="A.JPG", content=b"a")
    src_b = _make_source(tmp_path, name="B.JPG", content=b"b")
    src_c = _make_source(tmp_path, name="C.JPG", content=b"c")
    dst_a = tmp_path / "dst" / "A.JPG"
    dst_b = tmp_path / "dst" / "B.JPG"
    dst_c = tmp_path / "dst" / "C.JPG"
    dst_b.parent.mkdir(parents=True, exist_ok=True)
    dst_b.write_bytes(b"existing")

    events: list[ProgressEvent] = []
    plan = [
        _planned(src_a, dst_a),
        _planned(src_b, dst_b, exists=True, resolution=FileResolution.SKIP),
        _planned(src_c, dst_c),
    ]
    run_import(plan, _config(tmp_path / "dst"), events.append)

    assert len(events) == 3
    assert [e.current for e in events] == [1, 2, 3]
    assert all(e.total == 3 for e in events)
    assert [e.current_file for e in events] == ["A.JPG", "B.JPG", "C.JPG"]


def test_total_bytes_excludes_skipped(tmp_path):
    src_a = _make_source(tmp_path, name="A.JPG", content=b"x" * 100)
    src_b = _make_source(tmp_path, name="B.JPG", content=b"x" * 200)
    dst_a = tmp_path / "dst" / "A.JPG"
    dst_b = tmp_path / "dst" / "B.JPG"
    dst_b.parent.mkdir(parents=True, exist_ok=True)
    dst_b.write_bytes(b"existing")

    plan = [
        _planned(src_a, dst_a),
        _planned(src_b, dst_b, exists=True, resolution=FileResolution.SKIP),
    ]
    result = run_import(plan, _config(tmp_path / "dst"), _noop)

    assert result.total_bytes == 100
