from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pytest

from photo_importer.core.conflicts import apply_policy, build_plan, conflicts
from photo_importer.models import (
    ConflictPolicy,
    FileResolution,
    ImportConfig,
    PhotoFile,
    PhotoMetadata,
)


def _photo(name: str, *, src_dir: str = "/src") -> PhotoFile:
    return PhotoFile(path=Path(src_dir) / name, metadata=PhotoMetadata())


def _config(dst: Path, pattern: str = "{original}") -> ImportConfig:
    return ImportConfig(destination=dst, pattern=pattern, move_mode=False)


# ----- build_plan -----

def test_build_plan_resolves_destination_for_each_photo(tmp_path):
    plan = build_plan([_photo("A.JPG"), _photo("B.CR2")], _config(tmp_path))
    assert plan[0].dest == tmp_path / "A.JPG"
    assert plan[1].dest == tmp_path / "B.CR2"


def test_build_plan_preserves_source_extension(tmp_path):
    plan = build_plan([_photo("IMG.CR2"), _photo("IMG.jpeg")], _config(tmp_path))
    assert plan[0].dest.suffix == ".CR2"
    assert plan[1].dest.suffix == ".jpeg"


def test_build_plan_exists_reflects_filesystem_state(tmp_path):
    (tmp_path / "A.JPG").write_bytes(b"x")
    plan = build_plan([_photo("A.JPG"), _photo("B.CR2")], _config(tmp_path))
    assert plan[0].exists is True
    assert plan[1].exists is False


def test_build_plan_initial_resolution_is_overwrite(tmp_path):
    (tmp_path / "A.JPG").write_bytes(b"x")
    plan = build_plan([_photo("A.JPG"), _photo("B.CR2")], _config(tmp_path))
    for entry in plan:
        assert entry.resolution is FileResolution.OVERWRITE


def test_build_plan_uses_renamer_pattern_with_subdirs(tmp_path):
    photo = PhotoFile(
        path=Path("/src/IMG.CR2"),
        metadata=PhotoMetadata(capture_dt=datetime(2024, 5, 31)),
    )
    plan = build_plan([photo], _config(tmp_path, "{year}/{month}-{day}/{original}"))
    assert plan[0].dest == tmp_path / "2024" / "05-31" / "IMG.CR2"


def test_build_plan_sequence_is_one_indexed(tmp_path):
    photos = [_photo(f"IMG_{i}.JPG") for i in range(3)]
    plan = build_plan(photos, _config(tmp_path, "{sequence}"))
    assert plan[0].dest.name == "0001.JPG"
    assert plan[1].dest.name == "0002.JPG"
    assert plan[2].dest.name == "0003.JPG"


def test_build_plan_intra_batch_collision_appends_suffix(tmp_path):
    # Two distinct source files (different parent dirs) that resolve to the same dest name
    p1 = _photo("IMG.JPG", src_dir="/srcA")
    p2 = _photo("IMG.JPG", src_dir="/srcB")
    plan = build_plan([p1, p2], _config(tmp_path))
    assert plan[0].dest == tmp_path / "IMG.JPG"
    assert plan[1].dest == tmp_path / "IMG_1.JPG"


def test_build_plan_intra_batch_collision_walks_through_suffixes(tmp_path):
    photos = [_photo("IMG.JPG", src_dir=f"/src{i}") for i in range(4)]
    plan = build_plan(photos, _config(tmp_path))
    assert [p.dest.name for p in plan] == ["IMG.JPG", "IMG_1.JPG", "IMG_2.JPG", "IMG_3.JPG"]


def test_build_plan_intra_batch_dedup_is_independent_of_filesystem(tmp_path):
    # Even if A.JPG and A_1.JPG already exist, intra-batch dedup just bumps within the batch.
    (tmp_path / "IMG.JPG").write_bytes(b"x")
    p1 = _photo("IMG.JPG", src_dir="/a")
    p2 = _photo("IMG.JPG", src_dir="/b")
    plan = build_plan([p1, p2], _config(tmp_path))
    # First entry's destination exists on disk -> marked conflicting
    assert plan[0].dest == tmp_path / "IMG.JPG"
    assert plan[0].exists is True
    # Second entry is intra-batch dedup'd to _1 (and that path doesn't exist)
    assert plan[1].dest == tmp_path / "IMG_1.JPG"
    assert plan[1].exists is False


# ----- per-stream routing (RAW / Video) -----

def _routed_config(
    dst: Path,
    *,
    raw_dst: Path | None = None,
    video_dst: Path | None = None,
    pattern: str = "{original}",
) -> ImportConfig:
    return ImportConfig(
        destination=dst,
        pattern=pattern,
        move_mode=False,
        raw_destination=raw_dst,
        video_destination=video_dst,
    )


def test_build_plan_routes_raw_to_raw_destination(tmp_path):
    main = tmp_path / "main"
    archive = tmp_path / "archive"
    plan = build_plan(
        [_photo("A.JPG"), _photo("B.CR2")],
        _routed_config(main, raw_dst=archive),
    )
    assert plan[0].dest == main / "A.JPG"       # standard → main
    assert plan[1].dest == archive / "B.CR2"    # raw → archive


def test_build_plan_routes_video_to_video_destination(tmp_path):
    main = tmp_path / "main"
    media = tmp_path / "media"
    plan = build_plan(
        [_photo("A.JPG"), _photo("C.MP4")],
        _routed_config(main, video_dst=media),
    )
    assert plan[0].dest == main / "A.JPG"
    assert plan[1].dest == media / "C.MP4"


def test_build_plan_raw_falls_back_to_main_when_no_raw_destination(tmp_path):
    plan = build_plan([_photo("B.CR2")], _routed_config(tmp_path))
    assert plan[0].dest == tmp_path / "B.CR2"


def test_build_plan_video_never_routed_as_raw(tmp_path):
    # Video separation off but RAW on: a video file must go to main, not raw.
    main = tmp_path / "main"
    archive = tmp_path / "archive"
    plan = build_plan([_photo("C.MP4")], _routed_config(main, raw_dst=archive))
    assert plan[0].dest == main / "C.MP4"


def test_build_plan_raw_uses_main_pattern_under_its_own_root(tmp_path):
    # RAW inherits the main rename pattern (incl. sub-folders); only the root
    # differs.
    photo = PhotoFile(
        path=Path("/src/B.CR2"),
        metadata=PhotoMetadata(capture_dt=datetime(2024, 5, 31)),
    )
    main = tmp_path / "main"
    archive = tmp_path / "archive"
    plan = build_plan(
        [photo],
        _routed_config(main, raw_dst=archive, pattern="{year}/{month}/{original}"),
    )
    assert plan[0].dest == archive / "2024" / "05" / "B.CR2"


def test_build_plan_sequence_is_per_stream_contiguous(tmp_path):
    main = tmp_path / "main"
    archive = tmp_path / "archive"
    photos = [
        _photo("A.JPG"), _photo("B.CR2"), _photo("C.JPG"), _photo("D.CR2")
    ]
    plan = build_plan(
        photos, _routed_config(main, raw_dst=archive, pattern="{sequence}")
    )
    # Standard stream: A, C → 0001, 0002 in main
    assert plan[0].dest == main / "0001.JPG"
    assert plan[2].dest == main / "0002.JPG"
    # RAW stream: B, D → 0001, 0002 in archive (independent counter)
    assert plan[1].dest == archive / "0001.CR2"
    assert plan[3].dest == archive / "0002.CR2"


def test_build_plan_video_shares_main_counter_when_not_separated(tmp_path):
    photos = [_photo("A.JPG"), _photo("C.MP4"), _photo("D.JPG")]
    plan = build_plan(photos, _routed_config(tmp_path, pattern="{sequence}"))
    # All land in main, so the counter is continuous across photo + video.
    assert plan[0].dest == tmp_path / "0001.JPG"
    assert plan[1].dest == tmp_path / "0002.MP4"
    assert plan[2].dest == tmp_path / "0003.JPG"


def test_build_plan_detects_conflicts_in_raw_destination(tmp_path):
    main = tmp_path / "main"
    archive = tmp_path / "archive"
    archive.mkdir()
    (archive / "B.CR2").write_bytes(b"x")
    plan = build_plan(
        [_photo("A.JPG"), _photo("B.CR2")],
        _routed_config(main, raw_dst=archive),
    )
    assert plan[0].exists is False   # main/A.JPG absent
    assert plan[1].exists is True    # archive/B.CR2 present


# ----- conflicts -----

def test_conflicts_returns_only_existing_entries(tmp_path):
    (tmp_path / "A.JPG").write_bytes(b"x")
    (tmp_path / "C.JPG").write_bytes(b"x")
    plan = build_plan([_photo("A.JPG"), _photo("B.JPG"), _photo("C.JPG")], _config(tmp_path))
    c = conflicts(plan)
    assert {e.dest.name for e in c} == {"A.JPG", "C.JPG"}


def test_conflicts_returns_empty_for_clean_plan(tmp_path):
    plan = build_plan([_photo("A.JPG"), _photo("B.JPG")], _config(tmp_path))
    assert conflicts(plan) == []


# ----- apply_policy -----

def test_apply_policy_overwrite_all_sets_conflicts_to_overwrite(tmp_path):
    (tmp_path / "A.JPG").write_bytes(b"x")
    plan = build_plan([_photo("A.JPG"), _photo("B.JPG")], _config(tmp_path))
    apply_policy(plan, ConflictPolicy.OVERWRITE_ALL)
    assert plan[0].resolution is FileResolution.OVERWRITE
    assert plan[1].resolution is FileResolution.OVERWRITE


def test_apply_policy_skip_all_sets_conflicts_to_skip(tmp_path):
    (tmp_path / "A.JPG").write_bytes(b"x")
    (tmp_path / "C.JPG").write_bytes(b"x")
    plan = build_plan(
        [_photo("A.JPG"), _photo("B.JPG"), _photo("C.JPG")], _config(tmp_path)
    )
    apply_policy(plan, ConflictPolicy.SKIP_ALL)
    assert plan[0].resolution is FileResolution.SKIP
    assert plan[1].resolution is FileResolution.OVERWRITE  # non-conflict untouched
    assert plan[2].resolution is FileResolution.SKIP


def test_apply_policy_keep_both_sets_conflicts_to_keep_both(tmp_path):
    (tmp_path / "A.JPG").write_bytes(b"x")
    plan = build_plan([_photo("A.JPG"), _photo("B.JPG")], _config(tmp_path))
    apply_policy(plan, ConflictPolicy.KEEP_BOTH)
    assert plan[0].resolution is FileResolution.KEEP_BOTH
    assert plan[1].resolution is FileResolution.OVERWRITE


def test_apply_policy_decide_each_uses_per_file_decisions(tmp_path):
    (tmp_path / "A.JPG").write_bytes(b"x")
    (tmp_path / "B.JPG").write_bytes(b"x")
    plan = build_plan([_photo("A.JPG"), _photo("B.JPG")], _config(tmp_path))
    decisions = {
        Path("/src/A.JPG"): FileResolution.SKIP,
        Path("/src/B.JPG"): FileResolution.KEEP_BOTH,
    }
    apply_policy(plan, ConflictPolicy.DECIDE_EACH, decisions)
    assert plan[0].resolution is FileResolution.SKIP
    assert plan[1].resolution is FileResolution.KEEP_BOTH


def test_apply_policy_decide_each_without_decisions_raises(tmp_path):
    (tmp_path / "A.JPG").write_bytes(b"x")
    plan = build_plan([_photo("A.JPG")], _config(tmp_path))
    with pytest.raises(ValueError):
        apply_policy(plan, ConflictPolicy.DECIDE_EACH)


def test_apply_policy_decide_each_with_missing_decision_raises(tmp_path):
    (tmp_path / "A.JPG").write_bytes(b"x")
    (tmp_path / "B.JPG").write_bytes(b"x")
    plan = build_plan([_photo("A.JPG"), _photo("B.JPG")], _config(tmp_path))
    decisions = {Path("/src/A.JPG"): FileResolution.SKIP}  # B missing
    with pytest.raises(ValueError):
        apply_policy(plan, ConflictPolicy.DECIDE_EACH, decisions)


def test_apply_policy_decide_each_only_requires_decisions_for_conflicts(tmp_path):
    (tmp_path / "A.JPG").write_bytes(b"x")
    plan = build_plan([_photo("A.JPG"), _photo("B.JPG")], _config(tmp_path))
    # No decision for B (non-conflict); should not raise
    decisions = {Path("/src/A.JPG"): FileResolution.SKIP}
    apply_policy(plan, ConflictPolicy.DECIDE_EACH, decisions)
    assert plan[0].resolution is FileResolution.SKIP
    assert plan[1].resolution is FileResolution.OVERWRITE


def test_apply_policy_never_mutates_non_conflicting_entries(tmp_path):
    plan = build_plan([_photo("A.JPG"), _photo("B.JPG")], _config(tmp_path))
    for policy in (
        ConflictPolicy.OVERWRITE_ALL,
        ConflictPolicy.SKIP_ALL,
        ConflictPolicy.KEEP_BOTH,
    ):
        for e in plan:
            e.resolution = FileResolution.OVERWRITE  # reset
        apply_policy(plan, policy)
        for e in plan:
            assert e.resolution is FileResolution.OVERWRITE
