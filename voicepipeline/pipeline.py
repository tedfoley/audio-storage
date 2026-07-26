"""Orchestration: discover → copy → chunk → transcribe → structure → write → archive.

State for an in-flight recording lives in ``work/<id>/state.json`` plus the
on-disk artifacts (``source.m4a``, ``transcript.txt``). A crash mid-run leaves
no corrupt state: the next run re-discovers the file and resumes from the last
completed stage rather than re-transcribing or writing a duplicate note. The
manifest append is the final commit point for a successful recording.
"""

from __future__ import annotations

import json
import logging
import shutil
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from . import archive as archive_mod
from . import chunker, note, structure, transcribe
from .config import Config
from .manifest import Manifest
from .notify import notify
from .poller import Candidate, scan
from .structure import StructureError, Structured
from .util import local_now, sha256_file, to_local_iso, utc_now_iso

log = logging.getLogger("voicepipeline.pipeline")


@dataclass
class RunStats:
    scanned: int = 0
    processed: int = 0
    skipped_short: int = 0
    failed: int = 0
    permanent: int = 0
    total_cost_usd: float = 0.0


class _State:
    """Tiny JSON state file for crash-safe stage resumption."""

    def __init__(self, path: Path):
        self.path = path
        self.data: dict = {"stage": "new"}
        if path.exists():
            try:
                self.data = json.loads(path.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                self.data = {"stage": "new"}

    def set(self, **kwargs) -> None:
        self.data.update(kwargs)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self.data), encoding="utf-8")

    def get(self, key, default=None):
        return self.data.get(key, default)


def _work_dir(config: Config, sha256: str) -> Path:
    return config.work_dir / sha256[:16]


def _manifest_common(candidate: Candidate, sha256: str, config: Config) -> dict:
    return {
        "sha256": sha256,
        "filename": candidate.path.name,
        "size": candidate.size,
        "mtime": to_local_iso(candidate.mtime, config.timezone),
    }


def _degraded(candidate: Candidate, config: Config, transcript: str) -> Structured:
    dt = datetime.fromtimestamp(candidate.mtime, ZoneInfo(config.timezone))
    stamp = dt.strftime("%Y-%m-%d %H:%M")
    return Structured(
        title=f"Voice memo {stamp}",
        slug=dt.strftime("%Y-%m-%d-%H%M-voice-memo"),
        summary="",
        tags=[],
        type="other",
        fragments=[],
        actions=[],
    )


def _process_one(
    candidate: Candidate,
    config: Config,
    manifest: Manifest,
    openai_client,
    anthropic_client,
    stats: RunStats,
) -> None:
    log.info("processing %s", candidate.path.name)
    sha256 = sha256_file(candidate.path)

    decision = manifest.decide(sha256, config.max_attempts)
    if decision == "skip":
        log.info("already terminal for %s; skipping", candidate.path.name)
        return
    if decision == "mark_permanent":
        rec = _manifest_common(candidate, sha256, config)
        rec.update({"status": "failed_permanent", "ts": utc_now_iso()})
        manifest.append(rec)
        stats.permanent += 1
        notify("Voice pipeline: gave up", f"{candidate.path.name} failed permanently")
        shutil.rmtree(_work_dir(config, sha256), ignore_errors=True)
        return

    work = _work_dir(config, sha256)
    work.mkdir(parents=True, exist_ok=True)
    state = _State(work / "state.json")
    source = work / "source.m4a"
    transcript_path = work / "transcript.txt"

    try:
        # -- copy (idempotent) --
        if not source.exists():
            shutil.copy2(candidate.path, source)
            state.set(stage="copied")

        # -- duration gate --
        duration = chunker.probe_duration(source)
        if duration < config.min_duration_s:
            rec = _manifest_common(candidate, sha256, config)
            rec.update(
                {"status": "skipped_short", "duration_s": duration, "ts": utc_now_iso()}
            )
            manifest.append(rec)
            stats.skipped_short += 1
            log.info("skipped_short: %s (%.1fs)", candidate.path.name, duration)
            shutil.rmtree(work, ignore_errors=True)
            return

        # -- transcribe (idempotent via transcript.txt) --
        if transcript_path.exists():
            transcript = transcript_path.read_text(encoding="utf-8")
            transcribe_cost = float(state.get("transcribe_cost", 0.0))
            chunk_count = int(state.get("chunks", 0))
            transcript_duration = float(state.get("transcript_duration", duration))
        else:
            chunks = chunker.prepare_chunks(source, work, config)
            result = transcribe.transcribe_chunks(openai_client, chunks, config)
            transcript = result.text
            transcribe_cost = result.cost_usd
            chunk_count = len(chunks)
            transcript_duration = result.duration_s or duration
            transcript_path.write_text(transcript, encoding="utf-8")
            state.set(
                stage="transcribed",
                transcribe_cost=transcribe_cost,
                chunks=chunk_count,
                transcript_duration=transcript_duration,
            )

        # -- structure (with degraded fallback) --
        status = "ok"
        structure_cost = 0.0
        try:
            structured = structure.structure_transcript(anthropic_client, transcript, config)
            structure_cost = structured.cost_usd
        except StructureError as e:
            log.warning("structuring failed; writing degraded note: %s", e)
            structured = _degraded(candidate, config, transcript)
            status = "needs-review"

        # -- write note (idempotent via recorded note_path) --
        existing = state.get("note_path")
        if existing and Path(existing).exists():
            note_path = Path(existing)
        else:
            created = to_local_iso(candidate.mtime, config.timezone)
            processed = local_now(config.timezone).isoformat(timespec="seconds")
            date_str = datetime.fromtimestamp(
                candidate.mtime, ZoneInfo(config.timezone)
            ).strftime("%Y-%m-%d")
            archive_rel = archive_mod.archive_relpath(sha256, candidate.mtime, config.timezone)
            note_data = note.NoteData(
                title=structured.title,
                created=created,
                processed=processed,
                source_file=candidate.path.name,
                audio_archive=str(archive_rel),
                duration_min=transcript_duration / 60.0,
                type=structured.type,
                tags=structured.tags,
                transcribe_model=config.transcribe_model,
                status=status,
                summary=structured.summary,
                fragments=structured.fragments,
                actions=structured.actions,
                transcript=transcript,
            )
            content = note.render_note(note_data)
            note_path = note.choose_path(config.inbox_dir, date_str, structured.slug)
            note.write_note(note_path, content)
            state.set(stage="written", note_path=str(note_path))

        # -- archive audio (idempotent copy) --
        archive_rel = archive_mod.archive_relpath(sha256, candidate.mtime, config.timezone)
        archive_mod.archive_audio(source, config.state_dir, archive_rel)
        state.set(stage="archived")

        # -- commit: manifest record + cleanup --
        total_cost = transcribe_cost + structure_cost
        rec = _manifest_common(candidate, sha256, config)
        rec.update(
            {
                "status": "done",
                "note_path": str(note_path),
                "chunks": chunk_count,
                "duration_s": round(transcript_duration, 1),
                "cost_usd": round(total_cost, 4),
                "note_status": status,
                "ts": utc_now_iso(),
            }
        )
        manifest.append(rec)
        stats.processed += 1
        stats.total_cost_usd += total_cost
        shutil.rmtree(work, ignore_errors=True)
        log.info("done %s -> %s (~$%.4f)", candidate.path.name, note_path.name, total_cost)

    except Exception as e:  # noqa: BLE001 - one bad recording must not sink the run
        rec = _manifest_common(candidate, sha256, config)
        rec.update({"status": "failed", "error": str(e), "ts": utc_now_iso()})
        manifest.append(rec)
        stats.failed += 1
        attempts = manifest.failed_attempts(sha256)
        log.exception("failed %s (attempt %d/%d)", candidate.path.name, attempts, config.max_attempts)
        notify("Voice pipeline: failure", f"{candidate.path.name}: {e}")
        # Keep work dir so the next run resumes from transcript.txt.


def run_once(config: Config) -> RunStats:
    """One poll cycle. Safe to call repeatedly; safe to crash and re-run."""
    config.state_dir.mkdir(parents=True, exist_ok=True)
    manifest = Manifest(config.manifest_path)
    candidates = scan(config, manifest)

    stats = RunStats(scanned=len(candidates))
    if not candidates:
        log.info("run: nothing to do")
        return stats

    # Lazily build API clients only when there is work.
    from .secrets import get_secret

    openai_client = transcribe.make_openai_client(
        get_secret(config.openai_keychain_service, config.openai_env_var)
    )
    anthropic_client = structure.make_anthropic_client(
        get_secret(config.anthropic_keychain_service, config.anthropic_env_var)
    )

    for candidate in candidates:
        _process_one(candidate, config, manifest, openai_client, anthropic_client, stats)

    log.info(
        "run complete: processed=%d skipped_short=%d failed=%d permanent=%d cost=~$%.4f",
        stats.processed, stats.skipped_short, stats.failed, stats.permanent, stats.total_cost_usd,
    )
    return stats
