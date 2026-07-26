"""Archive processed audio. Processed recordings are copied, never deleted."""

from __future__ import annotations

import logging
import shutil
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

log = logging.getLogger("voicepipeline.archive")


def archive_relpath(sha256: str, mtime: float, tz: str) -> Path:
    """Return the ``archive/YYYY/MM/<sha8>.m4a`` relative path for a recording."""
    dt = datetime.fromtimestamp(mtime, ZoneInfo(tz))
    return Path("archive") / f"{dt.year:04d}" / f"{dt.month:02d}" / f"{sha256[:8]}.m4a"


def archive_audio(source: Path, state_dir: Path, rel: Path) -> Path:
    """Copy ``source`` to ``state_dir/rel``, creating parents. Returns the dest."""
    dest = state_dir / rel
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, dest)
    log.info("archived audio -> %s", dest)
    return dest
