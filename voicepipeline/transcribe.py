"""Per-chunk transcription via the OpenAI transcription API.

Chunks are transcribed sequentially and joined with a blank line. Each chunk
gets up to ``transcribe_max_retries`` attempts with exponential backoff on
transient failures (429 / 5xx / timeouts). A chunk that exhausts its retries
fails the whole recording (see the pipeline's error handling) — a partial
transcript is never written.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from pathlib import Path

from .chunker import Chunk, probe_duration
from .config import Config

log = logging.getLogger("voicepipeline.transcribe")


class TranscriptionError(RuntimeError):
    pass


@dataclass
class TranscriptResult:
    text: str
    duration_s: float
    cost_usd: float


def _is_retryable(exc: Exception) -> bool:
    # Import lazily so the module imports fine on hosts without the SDK.
    status = getattr(exc, "status_code", None)
    if status is not None and (status == 429 or status >= 500):
        return True
    name = type(exc).__name__
    return name in {"APITimeoutError", "APIConnectionError", "RateLimitError", "InternalServerError"}


def _transcribe_one(client, chunk: Chunk, config: Config) -> str:
    backoff = config.transcribe_backoff_seconds
    attempts = config.transcribe_max_retries
    last_exc: Exception | None = None
    for attempt in range(attempts):
        try:
            with open(chunk.path, "rb") as fh:
                resp = client.audio.transcriptions.create(
                    model=config.transcribe_model,
                    file=fh,
                    prompt=config.vocab_prompt,
                    response_format="text",
                )
            # response_format="text" yields a plain string in the SDK.
            return resp if isinstance(resp, str) else getattr(resp, "text", str(resp))
        except Exception as e:  # noqa: BLE001 - re-raised below if not retryable
            last_exc = e
            if not _is_retryable(e) or attempt == attempts - 1:
                break
            delay = backoff[min(attempt, len(backoff) - 1)]
            log.warning(
                "chunk %03d attempt %d/%d failed (%s); retrying in %ds",
                chunk.index, attempt + 1, attempts, type(e).__name__, delay,
            )
            time.sleep(delay)
    raise TranscriptionError(
        f"chunk {chunk.index:03d} failed after {attempts} attempts: {last_exc}"
    ) from last_exc


def make_openai_client(api_key: str):
    from openai import OpenAI

    return OpenAI(api_key=api_key)


def transcribe_chunks(client, chunks: list[Chunk], config: Config) -> TranscriptResult:
    parts: list[str] = []
    total_duration = 0.0
    for chunk in chunks:
        try:
            dur = probe_duration(chunk.path)
        except Exception:  # noqa: BLE001 - duration is for cost logging only
            dur = 0.0
        total_duration += dur
        text = _transcribe_one(client, chunk, config).strip()
        parts.append(text)
        est = (dur / 60.0) * config.transcribe_cost_per_min
        log.info("chunk %03d: %.1fs audio, ~$%.4f", chunk.index, dur, est)

    transcript = "\n\n".join(parts).strip()
    cost = (total_duration / 60.0) * config.transcribe_cost_per_min
    log.info("transcribed %d chunk(s): %.1fs audio, ~$%.4f", len(chunks), total_duration, cost)
    return TranscriptResult(text=transcript, duration_s=total_duration, cost_usd=cost)
