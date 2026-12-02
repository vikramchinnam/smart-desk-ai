"""Command-line entry point for SmartDesk AI.

Thin by design: it parses arguments and delegates. For now it exposes ``check`` (validate
configuration) and ``version``; later slices add ``ingest``, ``ask``, and ``eval``.
"""

import argparse
import sys

from smartdesk import __version__
from smartdesk.config import ConfigError, get_settings


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="smartdesk",
        description="SmartDesk AI — first-line IT/HR help desk agent.",
    )
    sub = parser.add_subparsers(dest="command")
    sub.add_parser("check", help="Validate configuration (.env / environment).")
    sub.add_parser("version", help="Print the installed version.")
    return parser


def _check() -> int:
    try:
        settings = get_settings()
    except ConfigError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    print(f"OK — configuration valid (model={settings.openai_model}).")
    return 0


def main(argv: list[str] | None = None) -> int:
    """Run the CLI. Returns a process exit code."""
    parser = _build_parser()
    args = parser.parse_args(argv)

    if args.command == "check":
        return _check()
    if args.command == "version":
        print(__version__)
        return 0

    parser.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
