"""Acceptance test 8 (the -reset_timestamps regression) — requires ffmpeg.

Auto-skips where ffmpeg/ffprobe are unavailable (e.g. CI/dev containers) and
runs on the target Mac. Generates a synthetic 30-minute tone, segments it, and
asserts every chunk's *container duration metadata* is <= chunk_seconds — which
is exactly the property that breaks if `-reset_timestamps 1` is dropped.
"""

import shutil
import subprocess

import pytest

from voicepipeline.chunker import prepare_chunks, probe_duration

pytestmark = pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
    reason="ffmpeg/ffprobe not installed",
)


class _Cfg:
    chunk_seconds = 600
    single_chunk_max_seconds = 480
    single_chunk_max_bytes = 20 * 1024 * 1024
    chunk_reencode_max_bytes = 20 * 1024 * 1024


def _make_tone(path, seconds=1800):
    subprocess.run(
        [
            "ffmpeg", "-hide_banner", "-loglevel", "error",
            "-f", "lavfi", "-i", f"sine=frequency=440:duration={seconds}",
            "-c:a", "aac", str(path),
        ],
        check=True,
    )


def test_chunks_have_reset_durations(tmp_path):
    source = tmp_path / "long.m4a"
    _make_tone(source, seconds=1800)  # 30 minutes

    out = tmp_path / "work"
    chunks = prepare_chunks(source, out, _Cfg())

    assert len(chunks) >= 3  # ~30min / 10min
    for chunk in chunks:
        dur = probe_duration(chunk.path)
        # The guarded property: no chunk inherits the parent's 1800s duration.
        assert dur <= _Cfg.chunk_seconds + 1, f"{chunk.path.name} duration {dur}s"
