"""End-to-end pipeline test with mocked ffmpeg + API clients (runs on Linux).

Exercises the real orchestration path — copy → gate → transcribe → structure →
note → archive → manifest — with the two external boundaries (ffprobe and the
OpenAI/Anthropic clients) stubbed. Covers acceptance tests 1, 3, and 6.
"""

import os

import pytest

from voicepipeline import chunker, pipeline, structure, transcribe
from voicepipeline.chunker import Chunk
from voicepipeline.config import load_config


# -- fakes -------------------------------------------------------------------

class _Transcriptions:
    def create(self, **kwargs):
        return "This is the transcribed text of the memo."


class _Audio:
    transcriptions = _Transcriptions()


class FakeOpenAI:
    audio = _Audio()


class _TextBlock:
    type = "text"

    def __init__(self, text):
        self.text = text


class _Usage:
    input_tokens = 100
    output_tokens = 50


class _Response:
    def __init__(self, text):
        self.content = [_TextBlock(text)]
        self.usage = _Usage()


class _Messages:
    def __init__(self, payload):
        self._payload = payload

    def create(self, **kwargs):
        return _Response(self._payload)


class FakeAnthropic:
    def __init__(self, payload):
        self.messages = _Messages(payload)


GOOD_JSON = (
    '{"title": "Compute governance memo", "slug": "compute-governance-memo",'
    ' "summary": "A short faithful summary.", "tags": ["ai-policy", "compute"],'
    ' "type": "idea", "fragments": ["a notable line"], "actions": ["email Jane"]}'
)


# -- fixtures ----------------------------------------------------------------

@pytest.fixture
def env(tmp_path, monkeypatch):
    vault = tmp_path / "vault"
    recordings = tmp_path / "recordings"
    state = tmp_path / "state"
    recordings.mkdir()
    prompt = state / "prompts"
    prompt.mkdir(parents=True)
    (prompt / "structure.md").write_text("You structure memos.")

    cfg_path = tmp_path / "config.toml"
    cfg_path.write_text(
        f'vault_path = "{vault}"\n'
        f'recordings_dir = "{recordings}"\n'
        f'state_dir = "{state}"\n'
        f'poll_lock = "{state}/.lock"\n'
        f'prompt_path = "{prompt / "structure.md"}"\n'
        'stability_seconds = 60\n'
        'min_duration_s = 3\n'
    )
    config = load_config(cfg_path)

    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")
    monkeypatch.setattr(transcribe, "make_openai_client", lambda key: FakeOpenAI())

    # ffprobe: no ffmpeg on Linux — stub duration everywhere it's read.
    monkeypatch.setattr(chunker, "probe_duration", lambda p: 120.0)
    monkeypatch.setattr(transcribe, "probe_duration", lambda p: 120.0)

    return config, recordings


def _make_recording(recordings, name="20260714 093200-test.m4a", age=120):
    path = recordings / name
    path.write_bytes(b"fake audio bytes" * 100)
    old = os.path.getmtime(path) - age
    os.utime(path, (old, old))
    return path


# -- tests -------------------------------------------------------------------

def test_happy_path_and_idempotency(env, monkeypatch):
    config, recordings = env
    monkeypatch.setattr(structure, "make_anthropic_client", lambda key: FakeAnthropic(GOOD_JSON))
    _make_recording(recordings)

    stats = pipeline.run_once(config)
    assert stats.processed == 1
    assert stats.failed == 0

    notes = list(config.inbox_dir.glob("*.md"))
    assert len(notes) == 1
    text = notes[0].read_text()
    assert "status: ok" in text
    assert "# Compute governance memo" in text
    assert "This is the transcribed text of the memo." in text

    # Archive written; work dir cleaned.
    archives = list(config.archive_dir.rglob("*.m4a"))
    assert len(archives) == 1
    assert not any(config.work_dir.glob("*"))

    # Manifest committed a `done` record.
    from voicepipeline.manifest import Manifest

    statuses = [r.status for r in Manifest(config.manifest_path).all_records()]
    assert statuses == ["done"]

    # Acceptance test 3: re-running does nothing (no dup note, no re-transcribe).
    stats2 = pipeline.run_once(config)
    assert stats2.processed == 0
    assert len(list(config.inbox_dir.glob("*.md"))) == 1


def test_degraded_note_on_bad_structuring(env, monkeypatch):
    """Acceptance test 6: malformed Claude output → needs-review note, transcript intact."""
    config, recordings = env
    monkeypatch.setattr(structure, "make_anthropic_client", lambda key: FakeAnthropic("not json"))
    _make_recording(recordings)

    stats = pipeline.run_once(config)
    assert stats.processed == 1

    note_text = next(config.inbox_dir.glob("*.md")).read_text()
    assert "status: needs-review" in note_text
    assert "## Summary" not in note_text  # degraded: no summary
    assert "This is the transcribed text of the memo." in note_text  # transcript preserved


def test_skipped_short(env, monkeypatch):
    config, recordings = env
    monkeypatch.setattr(structure, "make_anthropic_client", lambda key: FakeAnthropic(GOOD_JSON))
    monkeypatch.setattr(chunker, "probe_duration", lambda p: 1.0)  # under min_duration_s
    _make_recording(recordings)

    stats = pipeline.run_once(config)
    assert stats.skipped_short == 1
    assert stats.processed == 0
    assert not list(config.inbox_dir.glob("*.md"))

    from voicepipeline.manifest import Manifest

    assert [r.status for r in Manifest(config.manifest_path).all_records()] == ["skipped_short"]


def test_unstable_file_skipped(env, monkeypatch):
    """A file newer than the stability window is left for the next cycle."""
    config, recordings = env
    monkeypatch.setattr(structure, "make_anthropic_client", lambda key: FakeAnthropic(GOOD_JSON))
    _make_recording(recordings, age=5)  # only 5s old

    stats = pipeline.run_once(config)
    assert stats.scanned == 0
    assert stats.processed == 0


def test_transcription_failure_then_retry(env, monkeypatch):
    """Acceptance test 5: a transient failure is retried and completes next run."""
    config, recordings = env
    monkeypatch.setattr(structure, "make_anthropic_client", lambda key: FakeAnthropic(GOOD_JSON))
    _make_recording(recordings)

    class _BoomTranscriptions:
        def create(self, **kw):
            raise RuntimeError("network down")

    class _BoomAudio:
        transcriptions = _BoomTranscriptions()

    class Boom:
        audio = _BoomAudio()

    monkeypatch.setattr(transcribe, "make_openai_client", lambda key: Boom())
    stats = pipeline.run_once(config)
    assert stats.failed == 1
    assert not list(config.inbox_dir.glob("*.md"))  # no partial note in the vault

    # Recover: next run uses a working client and completes.
    monkeypatch.setattr(transcribe, "make_openai_client", lambda key: FakeOpenAI())
    stats2 = pipeline.run_once(config)
    assert stats2.processed == 1
    assert len(list(config.inbox_dir.glob("*.md"))) == 1
