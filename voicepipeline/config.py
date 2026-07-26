"""Load and validate ``config.toml``.

All tunables live in one TOML file (see ``config.example.toml``). Paths are
expanded (``~``, env vars) at load time so the rest of the code deals only in
absolute :class:`pathlib.Path` objects.
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from .util import expand_path


@dataclass(frozen=True)
class Config:
    # Locations
    vault_path: Path
    inbox_subdir: str
    recordings_dir: Path
    state_dir: Path  # ~/VoicePipeline
    poll_lock: Path
    prompt_path: Path

    # Chunking / transcription
    chunk_seconds: int
    single_chunk_max_seconds: int
    single_chunk_max_bytes: int
    chunk_reencode_max_bytes: int
    min_duration_s: float
    transcribe_model: str
    vocab_prompt: str

    # Structuring
    structure_model: str
    structure_max_tokens: int

    # Behaviour
    timezone: str
    stability_seconds: int
    max_attempts: int

    # Secrets (Keychain service names; env vars are the fallback)
    openai_keychain_service: str
    openai_env_var: str
    anthropic_keychain_service: str
    anthropic_env_var: str

    # Cost estimation (best-effort, for observability only)
    transcribe_cost_per_min: float
    structure_input_cost_per_mtok: float
    structure_output_cost_per_mtok: float

    # Retry/backoff for transcription
    transcribe_max_retries: int
    transcribe_backoff_seconds: tuple[int, ...] = field(default=(2, 8, 30))

    @property
    def inbox_dir(self) -> Path:
        return self.vault_path / self.inbox_subdir

    @property
    def work_dir(self) -> Path:
        return self.state_dir / "work"

    @property
    def archive_dir(self) -> Path:
        return self.state_dir / "archive"

    @property
    def manifest_path(self) -> Path:
        return self.state_dir / "manifest.jsonl"

    @property
    def log_path(self) -> Path:
        return self.state_dir / "logs" / "pipeline.log"


_DEFAULTS: dict = {
    "inbox_subdir": "Inbox/Voice",
    "recordings_dir": "~/Library/Group Containers/group.com.apple.VoiceMemos.shared/Recordings",
    "state_dir": "~/VoicePipeline",
    "poll_lock": "~/VoicePipeline/.lock",
    "prompt_path": "~/VoicePipeline/prompts/structure.md",
    "chunk_seconds": 600,
    "single_chunk_max_seconds": 480,
    "single_chunk_max_bytes": 20 * 1024 * 1024,
    "chunk_reencode_max_bytes": 20 * 1024 * 1024,
    "min_duration_s": 3.0,
    "transcribe_model": "gpt-4o-mini-transcribe",
    "vocab_prompt": "Solo voice memo by Ted Foley.",
    "structure_model": "claude-sonnet-4-6",
    "structure_max_tokens": 2000,
    "timezone": "America/New_York",
    "stability_seconds": 60,
    "max_attempts": 5,
    "openai_keychain_service": "openai-api-key",
    "openai_env_var": "OPENAI_API_KEY",
    "anthropic_keychain_service": "anthropic-api-key",
    "anthropic_env_var": "ANTHROPIC_API_KEY",
    "transcribe_cost_per_min": 0.003,
    "structure_input_cost_per_mtok": 3.0,
    "structure_output_cost_per_mtok": 15.0,
    "transcribe_max_retries": 3,
    "transcribe_backoff_seconds": [2, 8, 30],
}

_PATH_KEYS = {
    "vault_path",
    "recordings_dir",
    "state_dir",
    "poll_lock",
    "prompt_path",
}


def load_config(path: str | Path) -> Config:
    """Read ``config.toml``, apply defaults, expand paths, and validate."""
    path = Path(path)
    with open(path, "rb") as f:
        raw = tomllib.load(f)

    merged = dict(_DEFAULTS)
    merged.update(raw)

    if "vault_path" not in raw:
        raise ValueError("config.toml must set `vault_path`")

    values: dict = {}
    for key in (
        "inbox_subdir",
        "chunk_seconds",
        "single_chunk_max_seconds",
        "single_chunk_max_bytes",
        "chunk_reencode_max_bytes",
        "min_duration_s",
        "transcribe_model",
        "vocab_prompt",
        "structure_model",
        "structure_max_tokens",
        "timezone",
        "stability_seconds",
        "max_attempts",
        "openai_keychain_service",
        "openai_env_var",
        "anthropic_keychain_service",
        "anthropic_env_var",
        "transcribe_cost_per_min",
        "structure_input_cost_per_mtok",
        "structure_output_cost_per_mtok",
        "transcribe_max_retries",
    ):
        values[key] = merged[key]

    for key in _PATH_KEYS:
        values[key] = expand_path(merged[key])

    values["state_dir"] = expand_path(merged["state_dir"])
    values["transcribe_backoff_seconds"] = tuple(merged["transcribe_backoff_seconds"])

    return Config(**values)
