"""Split long recordings into transcription-sized chunks with ffmpeg.

Key correctness requirement: ``-reset_timestamps 1`` on the segment muxer.
Without it, each chunk inherits the *parent* file's duration metadata and the
OpenAI endpoint rejects them with a spurious
"audio duration is longer than 1500 seconds" 400 error. Acceptance test 8
guards this by asserting every chunk's container duration ≤ ``chunk_seconds``.
"""

from __future__ import annotations

import json
import logging
import subprocess
from dataclasses import dataclass
from pathlib import Path

from .config import Config

log = logging.getLogger("voicepipeline.chunker")


class FfmpegError(RuntimeError):
    pass


@dataclass(frozen=True)
class Chunk:
    path: Path
    index: int


def probe_duration(path: Path) -> float:
    """Return container duration in seconds via ffprobe."""
    try:
        out = subprocess.run(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "json",
                str(path),
            ],
            capture_output=True,
            text=True,
            check=True,
        )
    except FileNotFoundError as e:
        raise FfmpegError("ffprobe not found on PATH") from e
    except subprocess.CalledProcessError as e:
        raise FfmpegError(f"ffprobe failed for {path.name}: {e.stderr.strip()}") from e
    try:
        return float(json.loads(out.stdout)["format"]["duration"])
    except (KeyError, ValueError, json.JSONDecodeError) as e:
        raise FfmpegError(f"could not read duration for {path.name}") from e


def needs_segmentation(duration_s: float, size_bytes: int, config: Config) -> bool:
    """Small recordings are transcribed whole; everything else is segmented."""
    return (
        duration_s > config.single_chunk_max_seconds
        or size_bytes > config.single_chunk_max_bytes
    )


def _segment(source: Path, out_dir: Path, config: Config) -> list[Path]:
    pattern = out_dir / "chunk_%03d.m4a"
    cmd = [
        "ffmpeg",
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        str(source),
        "-f",
        "segment",
        "-segment_time",
        str(config.chunk_seconds),
        "-c",
        "copy",
        "-reset_timestamps",
        "1",
        str(pattern),
    ]
    try:
        subprocess.run(cmd, capture_output=True, text=True, check=True)
    except FileNotFoundError as e:
        raise FfmpegError("ffmpeg not found on PATH") from e
    except subprocess.CalledProcessError as e:
        raise FfmpegError(f"ffmpeg segment failed: {e.stderr.strip()}") from e
    return sorted(out_dir.glob("chunk_*.m4a"))


def _reencode_if_oversized(path: Path, config: Config) -> Path:
    """Guard: a chunk over the API's size limit gets re-encoded to a smaller mp3."""
    if path.stat().st_size <= config.chunk_reencode_max_bytes:
        return path
    mp3 = path.with_suffix(".mp3")
    cmd = [
        "ffmpeg",
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        str(path),
        "-b:a",
        "64k",
        str(mp3),
    ]
    try:
        subprocess.run(cmd, capture_output=True, text=True, check=True)
    except subprocess.CalledProcessError as e:
        raise FfmpegError(f"ffmpeg re-encode failed for {path.name}: {e.stderr.strip()}") from e
    log.info("re-encoded oversized chunk %s -> %s", path.name, mp3.name)
    return mp3


def prepare_chunks(source: Path, out_dir: Path, config: Config) -> list[Chunk]:
    """Probe, segment if needed, and return the ordered chunks to transcribe."""
    out_dir.mkdir(parents=True, exist_ok=True)
    duration = probe_duration(source)
    size = source.stat().st_size

    if not needs_segmentation(duration, size, config):
        log.info("transcribing whole (%.1fs, %d bytes)", duration, size)
        return [Chunk(path=source, index=0)]

    log.info("segmenting %.1fs / %d bytes into %ds chunks", duration, size, config.chunk_seconds)
    parts = _segment(source, out_dir, config)
    if not parts:
        raise FfmpegError("segmentation produced no chunks")

    chunks: list[Chunk] = []
    for i, part in enumerate(parts):
        safe = _reencode_if_oversized(part, config)
        chunks.append(Chunk(path=safe, index=i))
    return chunks
