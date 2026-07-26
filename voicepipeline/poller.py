"""Discover new, *stable* recordings in the Voice Memos Group Container.

The Recordings folder is treated as strictly read-only — we copy out, never
mutate. A file is a processing candidate when its ``(filename, size, mtime)``
triple has no terminal manifest record. A candidate is *stable* (safe to copy)
only once it has stopped changing and can be opened; iCloud stubs are nudged
with ``brctl download`` and retried next cycle.
"""

from __future__ import annotations

import logging
import shutil
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

from .config import Config
from .manifest import Manifest
from .util import to_local_iso

log = logging.getLogger("voicepipeline.poller")


@dataclass(frozen=True)
class Candidate:
    path: Path
    size: int
    mtime: float
    triple: tuple[str, int, str]


def _make_triple(path: Path, st, tz: str) -> tuple[str, int, str]:
    return (path.name, int(st.st_size), to_local_iso(st.st_mtime, tz))


def _looks_readable(path: Path) -> bool:
    """Cheap openability probe — reads one byte to smoke out iCloud stubs/EPERM."""
    try:
        with open(path, "rb") as f:
            f.read(1)
        return True
    except OSError as e:
        log.warning("cannot open %s yet (%s); will retry next cycle", path.name, e)
        return False


def _request_materialization(path: Path) -> None:
    """Ask iCloud to download a dataless stub. Best-effort; result checked next cycle."""
    if shutil.which("brctl") is None:
        return
    try:
        subprocess.run(["brctl", "download", str(path)], check=False, timeout=30)
        log.info("requested brctl download for %s", path.name)
    except (subprocess.SubprocessError, OSError) as e:
        log.warning("brctl download failed for %s: %s", path.name, e)


def scan(config: Config, manifest: Manifest, now: float | None = None) -> list[Candidate]:
    """Return the recordings that are new and stable enough to process."""
    now = time.time() if now is None else now
    recordings = config.recordings_dir
    if not recordings.exists():
        log.warning("recordings dir does not exist: %s", recordings)
        return []

    candidates: list[Candidate] = []
    scanned = 0
    for path in sorted(recordings.glob("*.m4a")):
        scanned += 1
        try:
            st = path.stat()
        except OSError as e:
            log.warning("stat failed for %s: %s", path.name, e)
            continue

        triple = _make_triple(path, st, config.timezone)
        if manifest.triple_is_terminal(triple):
            continue  # already done/skipped/permanently-failed — no hashing

        # Stability: skip files whose mtime is within the stability window
        # (iCloud may still be writing), or that we can't open yet.
        age = now - st.st_mtime
        if age < config.stability_seconds:
            log.info("skipping %s: only %.0fs old (< %ds)", path.name, age, config.stability_seconds)
            continue
        if not _looks_readable(path):
            _request_materialization(path)
            continue

        candidates.append(Candidate(path=path, size=int(st.st_size), mtime=st.st_mtime, triple=triple))

    log.info("scan: %d file(s) present, %d stable candidate(s)", scanned, len(candidates))
    return candidates
