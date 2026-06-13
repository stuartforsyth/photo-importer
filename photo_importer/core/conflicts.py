from __future__ import annotations

from pathlib import Path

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


def build_plan(photos: list[PhotoFile], config: ImportConfig) -> list[PlannedFile]:
    plan: list[PlannedFile] = []
    used_dests: set[Path] = set()

    for sequence, photo in enumerate(photos, start=1):
        relative = expand(config.pattern, photo, sequence)
        dest = config.destination / relative.parent / (relative.name + photo.path.suffix)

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
