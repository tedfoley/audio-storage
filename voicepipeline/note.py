"""Render and atomically write the Obsidian Markdown note.

The vault only ever receives finished notes: we render the full document in
memory, write it to a hidden temp file in the destination directory, then
``os.rename`` it into place. Obsidian Sync / iCloud therefore never observe a
partial file. Empty Fragments/Actions sections are omitted entirely.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from pathlib import Path

log = logging.getLogger("voicepipeline.note")


@dataclass
class NoteData:
    title: str
    created: str  # recording mtime, local ISO
    processed: str  # processing time, local ISO
    source_file: str
    audio_archive: str
    duration_min: float
    type: str
    tags: list[str]
    transcribe_model: str
    status: str  # "ok" | "needs-review"
    summary: str
    fragments: list[str]
    actions: list[str]
    transcript: str


def _yaml_quote(value: str) -> str:
    escaped = value.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def _yaml_tags(tags: list[str]) -> str:
    return "[" + ", ".join(tags) + "]"


def render_note(data: NoteData) -> str:
    lines: list[str] = ["---"]
    lines.append(f"created: {data.created}")
    lines.append(f"processed: {data.processed}")
    lines.append(f"source_file: {_yaml_quote(data.source_file)}")
    lines.append(f"audio_archive: {_yaml_quote(data.audio_archive)}")
    lines.append(f"duration_min: {data.duration_min:.1f}")
    lines.append(f"type: {data.type}")
    lines.append(f"tags: {_yaml_tags(data.tags)}")
    lines.append(f"transcribe_model: {data.transcribe_model}")
    lines.append(f"status: {data.status}")
    lines.append("---")
    lines.append("")
    lines.append(f"# {data.title}")

    if data.summary:
        lines.append("")
        lines.append("## Summary")
        lines.append(data.summary)

    if data.fragments:
        lines.append("")
        lines.append("## Fragments")
        for frag in data.fragments:
            lines.append(f"- {frag}")

    if data.actions:
        lines.append("")
        lines.append("## Actions")
        for action in data.actions:
            lines.append(f"- [ ] {action}")

    lines.append("")
    lines.append("---")
    lines.append("")
    lines.append("## Transcript (verbatim)")
    lines.append(data.transcript.rstrip())
    lines.append("")
    return "\n".join(lines)


def choose_path(inbox_dir: Path, date_str: str, slug: str) -> Path:
    """Return a non-colliding note path, appending -2, -3, … as needed."""
    base = f"{date_str}-{slug}"
    candidate = inbox_dir / f"{base}.md"
    n = 2
    while candidate.exists():
        candidate = inbox_dir / f"{base}-{n}.md"
        n += 1
    return candidate


def write_note(path: Path, content: str) -> Path:
    """Atomic write: temp file in the same dir, then rename into place."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.parent / f".{path.name}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(content)
        f.flush()
        os.fsync(f.fileno())
    os.rename(tmp, path)
    log.info("wrote note %s", path)
    return path
