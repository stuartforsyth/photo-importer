from __future__ import annotations

import json
import logging
import os
from dataclasses import asdict, dataclass
from pathlib import Path

logger = logging.getLogger(__name__)

CONFIG_PATH: Path = Path.home() / ".config" / "photo-importer" / "settings.json"

_DEFAULT_PATTERN = "{year}/{month}-{day}/{year}{month}{day}_{hour}{minute}{second}_{original}"


@dataclass
class AppSettings:
    destination: str = ""
    pattern: str = _DEFAULT_PATTERN
    move_mode: bool = False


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
    )


def save(settings: AppSettings) -> None:
    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = CONFIG_PATH.parent / (CONFIG_PATH.name + ".tmp")
    with open(tmp, "w") as f:
        json.dump(asdict(settings), f, indent=2)
    os.replace(tmp, CONFIG_PATH)
