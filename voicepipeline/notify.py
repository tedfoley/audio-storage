"""macOS user notifications for loud failures (log + banner).

Uses ``osascript`` so failures are visible, not silent. A no-op on hosts
without ``osascript`` (dev/CI) — the failure is still logged.
"""

from __future__ import annotations

import logging
import shutil
import subprocess

log = logging.getLogger("voicepipeline.notify")


def _escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace('"', '\\"')


def notify(title: str, message: str) -> None:
    if shutil.which("osascript") is None:
        return
    script = f'display notification "{_escape(message)}" with title "{_escape(title)}"'
    try:
        subprocess.run(["osascript", "-e", script], check=False, timeout=10)
    except (subprocess.SubprocessError, OSError) as e:
        log.warning("notification failed: %s", e)
