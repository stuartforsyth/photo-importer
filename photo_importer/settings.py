from __future__ import annotations

import json
import logging
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path

logger = logging.getLogger(__name__)

CONFIG_PATH: Path = Path.home() / ".config" / "photo-importer" / "settings.json"

_DEFAULT_PATTERN = "{year}/{month}-{day}/{year}{month}{day}_{hour}{minute}{second}_{original}"


@dataclass
class StreamRoute:
    """Optional separate destination folder for one media stream (RAW / Video).

    When enabled, files of this stream are relocated to ``destination`` instead
    of the main destination; they still use the main rename pattern.
    """

    enabled: bool = False
    destination: str = ""


@dataclass
class AppSettings:
    destination: str = ""
    pattern: str = _DEFAULT_PATTERN
    move_mode: bool = False
    raw: StreamRoute = field(default_factory=StreamRoute)
    video: StreamRoute = field(default_factory=StreamRoute)


def _load_route(data: dict, key: str) -> StreamRoute:
    raw = data.get(key)
    if not isinstance(raw, dict):
        return StreamRoute()
    defaults = StreamRoute()
    return StreamRoute(
        enabled=bool(raw.get("enabled", defaults.enabled)),
        destination=str(raw.get("destination", defaults.destination)),
    )


def load() -> AppSettings:
    try:
        with open(CONFIG_PATH) as f:
            data = json.load(f)
    except FileNotFoundError:
        return AppSettings()
    except (json.JSONDecodeError, OSError) as err:
        logger.warning("settings: failed to load %s, using defaults: %s", CONFIG_PATH, err)
        return AppSettings()

    if not isinstance(data, dict):
        logger.warning("settings: %s is not a JSON object, using defaults", CONFIG_PATH)
        return AppSettings()

    defaults = AppSettings()
    return AppSettings(
        destination=str(data.get("destination", defaults.destination)),
        pattern=str(data.get("pattern", defaults.pattern)),
        move_mode=bool(data.get("move_mode", defaults.move_mode)),
        raw=_load_route(data, "raw"),
        video=_load_route(data, "video"),
    )


def save(settings: AppSettings) -> None:
    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = CONFIG_PATH.parent / (CONFIG_PATH.name + ".tmp")
    with open(tmp, "w") as f:
        json.dump(asdict(settings), f, indent=2)
    os.replace(tmp, CONFIG_PATH)
