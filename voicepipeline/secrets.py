"""Secret resolution: macOS Keychain first, environment variable fallback.

Secrets are never written to ``config.toml`` and never logged. On non-macOS
hosts (e.g. CI/dev containers) the ``security`` binary is absent, so resolution
falls straight through to the environment variable.
"""

from __future__ import annotations

import os
import shutil
import subprocess


class SecretNotFound(RuntimeError):
    pass


def _from_keychain(service: str) -> str | None:
    if shutil.which("security") is None:
        return None
    try:
        out = subprocess.run(
            ["security", "find-generic-password", "-s", service, "-w"],
            capture_output=True,
            text=True,
            check=True,
        )
    except subprocess.CalledProcessError:
        return None
    secret = out.stdout.strip()
    return secret or None


def get_secret(keychain_service: str, env_var: str) -> str:
    """Return the secret, trying Keychain then the environment variable.

    Raises :class:`SecretNotFound` if neither source has it.
    """
    secret = _from_keychain(keychain_service)
    if secret:
        return secret
    secret = os.environ.get(env_var)
    if secret:
        return secret
    raise SecretNotFound(
        f"secret not found: Keychain service '{keychain_service}' "
        f"and env var '{env_var}' both empty"
    )
