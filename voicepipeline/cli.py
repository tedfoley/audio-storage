"""Command-line entrypoint. launchd invokes ``voicepipeline run`` every 5 min."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .config import load_config
from .lock import AlreadyRunning, single_instance
from .logging_setup import setup_logging

DEFAULT_CONFIG = "~/VoicePipeline/config.toml"


def _resolve_config(path: str) -> Path:
    import os

    return Path(os.path.expanduser(path))


def cmd_run(args) -> int:
    config = load_config(_resolve_config(args.config))
    logger = setup_logging(config.log_path)
    try:
        with single_instance(config.poll_lock):
            from .pipeline import run_once

            run_once(config)
    except AlreadyRunning:
        logger.info("another instance is running; exiting")
        return 0
    except Exception:  # noqa: BLE001
        logger.exception("run aborted with an unhandled error")
        from .notify import notify

        notify("Voice pipeline: aborted", "Unhandled error — see pipeline.log")
        return 1
    return 0


def cmd_status(args) -> int:
    config = load_config(_resolve_config(args.config))
    from .manifest import Manifest

    manifest = Manifest(config.manifest_path)
    counts: dict[str, int] = {}
    for rec in manifest.all_records():
        counts[rec.status] = counts.get(rec.status, 0) + 1
    print(f"manifest: {config.manifest_path}")
    for status, n in sorted(counts.items()):
        print(f"  {status}: {n}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="voicepipeline", description=__doc__)
    parser.add_argument("--config", default=DEFAULT_CONFIG, help="path to config.toml")
    sub = parser.add_subparsers(dest="command")

    run = sub.add_parser("run", help="run a single poll cycle (default)")
    run.set_defaults(func=cmd_run)

    status = sub.add_parser("status", help="print manifest status counts")
    status.set_defaults(func=cmd_status)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "func", None):
        args.func = cmd_run  # default subcommand
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
