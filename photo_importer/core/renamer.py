from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path

from photo_importer.models import PhotoFile

_TOKEN_RE = re.compile(r"\{([a-zA-Z_][a-zA-Z0-9_]*)\}")

_DATETIME_TOKENS = frozenset({"year", "month", "day", "hour", "minute", "second"})
_VALID_TOKENS = _DATETIME_TOKENS | {"camera", "original", "sequence"}

_UNKNOWN = "unknown"


def expand(pattern: str, photo: PhotoFile, sequence: int) -> Path:
    if not pattern:
        raise ValueError("pattern must not be empty")

    capture_dt = photo.metadata.capture_dt
    camera_model = photo.metadata.camera_model

    def replace(match: re.Match) -> str:
        token = match.group(1)
        if token in _DATETIME_TOKENS:
            return _UNKNOWN if capture_dt is None else _format_dt_token(token, capture_dt)
        if token == "camera":
            return _UNKNOWN if not camera_model else camera_model.replace(" ", "_")
        if token == "original":
            return photo.path.stem
        if token == "sequence":
            return f"{sequence:04d}"
        return match.group(0)  # unrecognised token: leave literal

    return Path(_TOKEN_RE.sub(replace, pattern))


def _format_dt_token(token: str, dt: datetime) -> str:
    widths = {"year": 4, "month": 2, "day": 2, "hour": 2, "minute": 2, "second": 2}
    value = getattr(dt, token)
    return f"{value:0{widths[token]}d}"


def validate_pattern(pattern: str) -> list[str]:
    if not pattern:
        return ["pattern must not be empty"]
    errors: list[str] = []
    for match in _TOKEN_RE.finditer(pattern):
        token = match.group(1)
        if token not in _VALID_TOKENS:
            errors.append(f"unknown token: {{{token}}}")
    return errors
