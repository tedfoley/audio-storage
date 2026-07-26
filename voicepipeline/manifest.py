"""Append-only JSONL ledger of processed recordings.

The manifest is the source of truth for idempotency and self-healing:

* The cheap ``(filename, size, mtime)`` triple gates whether a discovered file
  needs any work at all — files with a *terminal* record for their triple are
  skipped without re-hashing (important for 2-hour recordings).
* The durable identity is the SHA-256, recomputed before processing. Decisions
  about "done vs retry vs give up" are keyed on the SHA.

Statuses: ``done | failed | failed_permanent | skipped_short``.
``done``, ``failed_permanent`` and ``skipped_short`` are terminal.
``failed`` is retried until ``max_attempts`` failed records exist, at which
point the file is marked ``failed_permanent``.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

TERMINAL = {"done", "failed_permanent", "skipped_short"}


@dataclass(frozen=True)
class Record:
    data: dict

    @property
    def sha256(self) -> str | None:
        return self.data.get("sha256")

    @property
    def status(self) -> str:
        return self.data.get("status", "")

    @property
    def triple(self) -> tuple[str, int, str]:
        return (
            self.data.get("filename", ""),
            int(self.data.get("size", -1)),
            str(self.data.get("mtime", "")),
        )


class Manifest:
    def __init__(self, path: Path):
        self.path = path
        self._records: list[Record] = []
        self._load()

    def _load(self) -> None:
        if not self.path.exists():
            return
        with open(self.path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    self._records.append(Record(json.loads(line)))
                except json.JSONDecodeError:
                    # A torn final line (crash mid-append) is ignored rather
                    # than aborting the whole run.
                    continue

    # -- queries ---------------------------------------------------------

    def _records_for_sha(self, sha256: str) -> list[Record]:
        return [r for r in self._records if r.sha256 == sha256]

    def _records_for_triple(self, triple: tuple[str, int, str]) -> list[Record]:
        return [r for r in self._records if r.triple == triple]

    def triple_is_terminal(self, triple: tuple[str, int, str]) -> bool:
        """True if this exact file already has a terminal record.

        Used as the cheap pre-hash gate. A ``failed`` (non-terminal) record for
        the triple returns False so the file is re-hashed and retried.
        """
        recs = self._records_for_triple(triple)
        if not recs:
            return False
        return all(r.status in TERMINAL for r in recs) and any(
            r.status in TERMINAL for r in recs
        )

    def failed_attempts(self, sha256: str) -> int:
        return sum(1 for r in self._records_for_sha(sha256) if r.status == "failed")

    def decide(self, sha256: str, max_attempts: int) -> str:
        """Given the SHA of a stable file, decide what to do.

        Returns one of: ``process`` | ``skip`` | ``mark_permanent``.
        """
        recs = self._records_for_sha(sha256)
        if not recs:
            return "process"
        if any(r.status in ("done", "skipped_short", "failed_permanent") for r in recs):
            return "skip"
        # Only failed records remain.
        if self.failed_attempts(sha256) >= max_attempts:
            return "mark_permanent"
        return "process"

    # -- mutation --------------------------------------------------------

    def append(self, record: dict) -> None:
        """Append a record and fsync so a crash never loses the ledger entry."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        line = json.dumps(record, ensure_ascii=False)
        with open(self.path, "a", encoding="utf-8") as f:
            f.write(line + "\n")
            f.flush()
            import os

            os.fsync(f.fileno())
        self._records.append(Record(record))

    def all_records(self) -> Iterable[Record]:
        return list(self._records)
