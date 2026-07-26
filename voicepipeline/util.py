"""Small, dependency-free helpers shared across the pipeline."""

from __future__ import annotations

import hashlib
import re
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

_SLUG_STRIP = re.compile(r"[^a-z0-9]+")
_SLUG_TRIM = re.compile(r"(^-+)|(-+$)")


def expand_path(p: str | Path) -> Path:
    """Expand ``~`` and environment variables, return an absolute Path."""
    import os

    return Path(os.path.expandvars(os.path.expanduser(str(p)))).absolute()


def slugify(text: str, max_length: int = 60) -> str:
    """Turn an arbitrary title into a filesystem-safe kebab-case slug.

    Deterministic and ASCII-only. Falls back to ``untitled`` for empty input.
    """
    normalized = unicodedata.normalize("NFKD", text)
    ascii_text = normalized.encode("ascii", "ignore").decode("ascii").lower()
    slug = _SLUG_STRIP.sub("-", ascii_text)
    slug = _SLUG_TRIM.sub("", slug)
    if len(slug) > max_length:
        slug = slug[:max_length]
        slug = _SLUG_TRIM.sub("", slug)
    return slug or "untitled"


def sha256_file(path: str | Path, chunk_size: int = 1024 * 1024) -> str:
    """Stream a file through SHA-256 so 2-hour recordings don't blow up memory."""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(chunk_size), b""):
            h.update(block)
    return h.hexdigest()


def local_now(tz_name: str) -> datetime:
    return datetime.now(ZoneInfo(tz_name))


def to_local_iso(ts: float, tz_name: str) -> str:
    """Convert an epoch timestamp (e.g. an mtime) to a local-tz ISO 8601 string."""
    return datetime.fromtimestamp(ts, ZoneInfo(tz_name)).isoformat(timespec="seconds")


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")
