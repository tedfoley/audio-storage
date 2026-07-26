"""Structuring pass via the Claude API.

The structurer *annotates* the transcript — it produces a title, summary, tags,
type, and extracted fragments/actions. It never rewrites the transcript; the
verbatim text is written to the note unmodified. If Claude's output can't be
parsed into the required shape after two attempts, the caller falls back to a
degraded ``needs-review`` note so a transcript is never stranded.
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from pathlib import Path

from .config import Config
from .util import slugify

log = logging.getLogger("voicepipeline.structure")

_FENCE = re.compile(r"^\s*```(?:json)?\s*|\s*```\s*$", re.IGNORECASE)

VALID_TYPES = {"essay-draft", "idea", "journal", "task-dump", "reading-note", "other"}


class StructureError(RuntimeError):
    pass


@dataclass
class Structured:
    title: str
    slug: str
    summary: str
    tags: list[str]
    type: str
    fragments: list[str]
    actions: list[str]
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0


def strip_fences(text: str) -> str:
    """Remove a leading/trailing ```json fence defensively before parsing."""
    text = text.strip()
    if text.startswith("```"):
        # Drop the first line (fence) and a trailing fence if present.
        lines = text.splitlines()
        if lines and lines[0].lstrip().startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip().startswith("```"):
            lines = lines[:-1]
        text = "\n".join(lines)
    return text.strip()


def _clean_str_list(value, limit: int) -> list[str]:
    if not isinstance(value, list):
        return []
    out: list[str] = []
    for item in value:
        if isinstance(item, str) and item.strip():
            out.append(item.strip())
        if len(out) >= limit:
            break
    return out


def parse_structured(raw: str) -> Structured:
    """Parse and normalise the model's JSON. Raises StructureError on bad shape."""
    cleaned = strip_fences(raw)
    try:
        data = json.loads(cleaned)
    except json.JSONDecodeError as e:
        raise StructureError(f"invalid JSON: {e}") from e
    if not isinstance(data, dict):
        raise StructureError("top-level JSON is not an object")

    title = str(data.get("title", "")).strip()
    if not title:
        raise StructureError("missing title")
    title = title[:60]

    slug = str(data.get("slug", "")).strip()
    slug = slugify(slug) if slug else slugify(title)

    summary = str(data.get("summary", "")).strip()

    tags = _clean_str_list(data.get("tags", []), limit=8)
    tags = [slugify(t) for t in tags]
    tags = [t for t in tags if t and t != "untitled"]

    rtype = str(data.get("type", "other")).strip()
    if rtype not in VALID_TYPES:
        rtype = "other"

    fragments = _clean_str_list(data.get("fragments", []), limit=50)
    actions = _clean_str_list(data.get("actions", []), limit=50)

    return Structured(
        title=title,
        slug=slug,
        summary=summary,
        tags=tags,
        type=rtype,
        fragments=fragments,
        actions=actions,
    )


def load_prompt(prompt_path: Path) -> str:
    return prompt_path.read_text(encoding="utf-8")


def make_anthropic_client(api_key: str):
    import anthropic

    return anthropic.Anthropic(api_key=api_key)


def _extract_text(response) -> str:
    parts = [b.text for b in response.content if getattr(b, "type", None) == "text"]
    return "".join(parts)


def structure_transcript(client, transcript: str, config: Config) -> Structured:
    """Call Claude and return a Structured result. Retries parsing once.

    Raises StructureError if both attempts fail to yield valid JSON — the caller
    then writes the degraded note.
    """
    system = load_prompt(config.prompt_path)
    user = (
        "Structure the following verbatim transcript. Respond with a single JSON "
        "object only — no prose, no code fences.\n\n<transcript>\n"
        f"{transcript}\n</transcript>"
    )

    last_err: Exception | None = None
    total_in = total_out = 0
    for attempt in range(2):
        response = client.messages.create(
            model=config.structure_model,
            max_tokens=config.structure_max_tokens,
            system=system,
            messages=[{"role": "user", "content": user}],
        )
        usage = getattr(response, "usage", None)
        if usage is not None:
            total_in += getattr(usage, "input_tokens", 0)
            total_out += getattr(usage, "output_tokens", 0)
        raw = _extract_text(response)
        try:
            result = parse_structured(raw)
            result.input_tokens = total_in
            result.output_tokens = total_out
            result.cost_usd = (
                total_in / 1_000_000 * config.structure_input_cost_per_mtok
                + total_out / 1_000_000 * config.structure_output_cost_per_mtok
            )
            return result
        except StructureError as e:
            last_err = e
            log.warning("structuring parse attempt %d/2 failed: %s", attempt + 1, e)

    raise StructureError(f"structuring failed after 2 attempts: {last_err}")
