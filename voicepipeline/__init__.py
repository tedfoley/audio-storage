"""Voice Memos → Obsidian transcription pipeline.

A background pipeline that watches the iCloud-synced Apple Voice Memos folder,
transcribes new recordings via the OpenAI transcription API, structures each
transcript with the Claude API, and writes a Markdown note into an Obsidian
vault. See README.md for the full design.
"""

__version__ = "1.0.0"
