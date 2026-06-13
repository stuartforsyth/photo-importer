from __future__ import annotations

import logging
import re
import subprocess
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

_MOUNTS_PATH: Path = Path("/proc/mounts")
_OCTAL_ESCAPE_RE = re.compile(r"\\([0-3][0-7][0-7])")
_UDISKSCTL_TIMEOUT_SEC = 30


def _decode_octal_escapes(s: str) -> str:
    return _OCTAL_ESCAPE_RE.sub(lambda m: chr(int(m.group(1), 8)), s)


def _parse_mounts(content: str) -> dict[Path, str]:
    mounts: dict[Path, str] = {}
    for line in content.splitlines():
        parts = line.split()
        if len(parts) < 2:
            continue
        device = _decode_octal_escapes(parts[0])
        mountpoint = _decode_octal_escapes(parts[1])
        mounts[Path(mountpoint)] = device
    return mounts


def find_device(mount_point: Path) -> Optional[str]:
    try:
        content = _MOUNTS_PATH.read_text()
    except OSError as err:
        logger.warning("ejector: could not read %s: %s", _MOUNTS_PATH, err)
        return None
    return _parse_mounts(content).get(Path(mount_point))


def eject(mount_point: Path) -> tuple[bool, str]:
    device = find_device(mount_point)
    if device is None:
        return False, f"No device found for mount point {mount_point}"

    try:
        result = subprocess.run(
            ["udisksctl", "power-off", "-b", device],
            capture_output=True,
            text=True,
            timeout=_UDISKSCTL_TIMEOUT_SEC,
        )
    except FileNotFoundError:
        return False, "udisksctl not available"
    except subprocess.TimeoutExpired:
        return False, f"udisksctl timed out after {_UDISKSCTL_TIMEOUT_SEC}s"
    except OSError as err:
        return False, f"failed to invoke udisksctl: {err}"

    if result.returncode != 0:
        msg = (result.stderr or result.stdout or "").strip()
        return False, msg or f"udisksctl exited with status {result.returncode}"

    return True, ""
