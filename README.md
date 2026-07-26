# Voice Memos → Obsidian Transcription Pipeline

A zero-touch background pipeline for macOS: record on your iPhone, and within
~10 minutes of your Mac being awake and iCloud-synced, a structured Markdown
note appears in your Obsidian vault. Voice Memos stays the only capture surface;
nothing changes on the phone.

Record on iPhone → iCloud sync → `launchd` poller → OpenAI transcription →
Claude structuring → Markdown note in `<vault>/Inbox/Voice/`. Processed audio is
**archived, never deleted**. The raw transcript is the canonical artifact; the
LLM output only annotates it.

## How it works

```
iPhone Voice Memos
      │  iCloud sync (outside our control)
      ▼
~/Library/Group Containers/group.com.apple.VoiceMemos.shared/Recordings/*.m4a
      │
launchd (every 5 min) ──► poller: diff folder vs manifest, stability check
      │  new + stable
      ▼
copy → ~/VoicePipeline/work/<id>/source.m4a   (source folder never mutated)
      │
ffmpeg segment (≤600s, -reset_timestamps 1)  →  OpenAI transcription per chunk
      │
concatenate → transcript.txt  →  Claude structuring (title/summary/tags/…)
      │
atomic write → <vault>/Inbox/Voice/YYYY-MM-DD-<slug>.md
      │
archive audio → ~/VoicePipeline/archive/YYYY/MM/<sha8>.m4a  →  update manifest
```

All state lives under `~/VoicePipeline/`. The vault only ever receives a
finished note, written via temp-file + `os.rename` so Obsidian Sync / iCloud
never sees a partial file.

### Design guarantees

- **Idempotent & self-healing** — safe to re-run any time; catches up after
  sleep/reboot; the append-only `manifest.jsonl` prevents double-processing.
- **Crash-safe** — per-recording `work/<id>/state.json` + on-disk artifacts mean
  a crash mid-run resumes from the last completed stage (no re-transcription, no
  duplicate note). The manifest append is the commit point.
- **Long-form safe** — recordings are chunked to ≤600s. `-reset_timestamps 1` is
  mandatory: without it the OpenAI endpoint spuriously rejects chunks with
  "audio duration is longer than 1500 seconds".
- **Transcript-preserving** — the verbatim transcript is written unmodified. If
  structuring fails, a degraded `status: needs-review` note is written with the
  transcript intact rather than stranding it.
- **Observable & loud** — every run logs to a rotating `pipeline.log`; any
  failure fires a macOS notification.

## Layout

```
~/VoicePipeline/
├── config.toml            # your settings (copied from config.example.toml)
├── manifest.jsonl         # append-only ledger of processed files
├── logs/pipeline.log      # rotating, 10 MB × 5
├── work/                  # per-recording scratch, deleted on success
├── archive/YYYY/MM/       # processed .m4a copies (sha8-named)
└── prompts/structure.md   # Claude structuring prompt (edit without touching code)
```

## Install

Prerequisites: macOS (Apple Silicon), Python 3.11+, and `ffmpeg`
(`brew install ffmpeg`).

```sh
git clone <this repo> && cd voice-pipeline
./install.sh
```

`install.sh` creates `~/VoicePipeline/`, a venv, installs the package, renders
and loads the launchd LaunchAgent (`StartInterval=300`, `RunAtLoad=true`), and
copies the default config + prompt. Then complete the manual steps it prints:

1. **Edit `~/VoicePipeline/config.toml`** — set `vault_path` and `vocab_prompt`.

2. **Store secrets** (Keychain preferred; env vars are the fallback — never in
   `config.toml`, never logged):
   ```sh
   security add-generic-password -s openai-api-key    -a "$USER" -w
   security add-generic-password -s anthropic-api-key -a "$USER" -w
   ```

3. **Grant Full Disk Access** — *required.* The launchd job runs the venv
   Python interpreter (`~/VoicePipeline/venv/bin/python`). Add **that exact
   binary** to **System Settings → Privacy & Security → Full Disk Access**, or
   reads of the Voice Memos Group Container fail with `EPERM` and nothing is
   ever processed. (In Finder, `Cmd-Shift-G` and paste the path to locate it.)

### Watch it work

```sh
tail -f ~/VoicePipeline/logs/pipeline.log
~/VoicePipeline/venv/bin/python -m voicepipeline status
```

Run one cycle by hand (respects the singleton lock):

```sh
~/VoicePipeline/venv/bin/python -m voicepipeline run
```

## Note format

```markdown
---
created: 2026-07-14T09:32:00-04:00      # recording mtime, local tz
processed: 2026-07-14T09:41:12-04:00
source_file: "20260714 093200-1A2B3C.m4a"
audio_archive: "archive/2026/07/1a2b3c4d.m4a"
duration_min: 47.3
type: essay-draft                        # essay-draft|idea|journal|task-dump|reading-note|other
tags: [ai-policy, compute-governance]
transcribe_model: gpt-4o-mini-transcribe
status: ok                               # ok | needs-review
---

# {title}

## Summary
{summary}

## Fragments
- {verbatim fragment}

## Actions
- [ ] {explicit action item}

---

## Transcript (verbatim)
{full transcript, untouched}
```

Empty Fragments/Actions sections are omitted entirely. The `type` and
`fragments` fields exist so a future weekly-digest job (phase 2) can consume
these notes.

## Configuration

All tunables live in `config.toml` — see `config.example.toml` for the full,
commented set. Notable ones: `chunk_seconds` (default 600), `min_duration_s`
(pocket-recording filter), `transcribe_model`, `structure_model`,
`vocab_prompt` (bias prompt of recurring proper nouns), `stability_seconds`,
and `max_attempts` (failed recordings retried this many times, then marked
`failed_permanent` and surfaced via notification).

The structuring prompt is a plain file (`prompts/structure.md`) so it can be
edited without touching code — mirror it into your vault via symlink if you
like.

## Development / tests

```sh
python -m pytest -q
```

The suite runs on any host: pure-logic tests plus a mocked end-to-end pipeline
run (ffprobe and the OpenAI/Anthropic clients are stubbed). These cover
acceptance tests 1 (short memo), 3 (idempotency), 4 (mid-sync file), 5 (API
failure + retry), and 6 (degraded structuring). `tests/test_chunker_ffmpeg.py`
implements acceptance test 8 (the `-reset_timestamps` regression) and runs only
where `ffmpeg` is installed — i.e. on the target Mac. Acceptance tests 2 (long
memo across chunk seams) and 7 (sleep/wake) are validated on-device.

## Milestones

- **M1 — Core path:** poller + manifest + single-file transcription + note.
- **M2 — Long-form:** ffmpeg chunker + concatenation (acceptance tests 2, 8).
- **M3 — Structuring:** Claude pass + template + degraded fallback.
- **M4 — Hardening:** launchd install, Keychain secrets, notifications, log
  rotation, this README.

All four are implemented in this repo.

## Non-goals (v1)

No real-time/streaming transcription, no speaker diarization (solo-speaker
assumption), no semantic search / embeddings, no weekly digest job, no
iOS-side components. The note format is designed to be digest-compatible for
phase 2.
