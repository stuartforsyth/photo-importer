from __future__ import annotations

from pathlib import Path

from photo_importer.core import scanner
from photo_importer.core.renamer import expand
from photo_importer.models import (
    ConflictPolicy,
    FileResolution,
    ImportConfig,
    PhotoFile,
    PlannedFile,
)

_MAX_INTRA_BATCH_SUFFIX = 999

_POLICY_TO_RESOLUTION = {
    ConflictPolicy.OVERWRITE_ALL: FileResolution.OVERWRITE,
    ConflictPolicy.SKIP_ALL: FileResolution.SKIP,
    ConflictPolicy.KEEP_BOTH: FileResolution.KEEP_BOTH,
}

# Routing target keys. A file collapses into MAIN whenever its stream has no
# separate destination configured, so the main folder stays contiguous.
TARGET_MAIN = "main"
TARGET_RAW = "raw"
TARGET_VIDEO = "video"


def classify(path: Path, config: ImportConfig) -> str:
    """Which routing target a file lands in, given the active overrides.

    Video takes precedence over RAW so a file is never counted in both; a
    stream only claims its override when that override is actually configured.
    """
    if config.video_destination is not None and scanner.is_video(path):
        return TARGET_VIDEO
    if config.raw_destination is not None and scanner.is_raw(path):
        return TARGET_RAW
    return TARGET_MAIN


def target_root(target: str, config: ImportConfig) -> Path:
    """Resolve the destination root for a routing target.

    All targets share the main rename pattern; only the root folder differs.
    """
    if target == TARGET_VIDEO:
        return config.video_destination
    if target == TARGET_RAW:
        return config.raw_destination
    return config.destination


def build_plan(photos: list[PhotoFile], config: ImportConfig) -> list[PlannedFile]:
    plan: list[PlannedFile] = []
    used_dests: set[Path] = set()
    # Per-target sequence counters so each destination folder is numbered
    # contiguously from 0001 (FR-60).
    counters: dict[str, int] = {}

    for photo in photos:
        target = classify(photo.path, config)
        counters[target] = counters.get(target, 0) + 1
        sequence = counters[target]

        root = target_root(target, config)
        relative = expand(config.pattern, photo, sequence)
        dest = root / relative.parent / (relative.name + photo.path.suffix)

        if dest in used_dests:
            dest = _suffix_until_unique_in_batch(dest, used_dests)
        used_dests.add(dest)

        plan.append(PlannedFile(
            photo=photo,
            dest=dest,
            exists=dest.exists(),
            resolution=FileResolution.OVERWRITE,
        ))

    return plan


def conflicts(plan: list[PlannedFile]) -> list[PlannedFile]:
    return [entry for entry in plan if entry.exists]


def apply_policy(
    plan: list[PlannedFile],
    policy: ConflictPolicy,
    per_file_decisions: dict[Path, FileResolution] | None = None,
) -> None:
    if policy is ConflictPolicy.DECIDE_EACH:
        if per_file_decisions is None:
            raise ValueError("DECIDE_EACH requires a per_file_decisions mapping")
        for entry in plan:
            if not entry.exists:
                continue
            source = entry.photo.path
            if source not in per_file_decisions:
                raise ValueError(f"no decision provided for conflicting file {source}")
            entry.resolution = per_file_decisions[source]
        return

    resolution = _POLICY_TO_RESOLUTION[policy]
    for entry in plan:
        if entry.exists:
            entry.resolution = resolution


def _suffix_until_unique_in_batch(dest: Path, used: set[Path]) -> Path:
    stem = dest.stem
    suffix = dest.suffix
    parent = dest.parent
    for i in range(1, _MAX_INTRA_BATCH_SUFFIX + 1):
        candidate = parent / f"{stem}_{i}{suffix}"
        if candidate not in used:
            return candidate
    raise RuntimeError(
        f"intra-batch deduplication exhausted {_MAX_INTRA_BATCH_SUFFIX} suffixes for {dest}"
    )
