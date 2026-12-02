"""Command-line entry point for `jobsearch`.

Skills call these commands rather than touching files or the database, so
every change goes through the same checks. Commands that read take `--json`.
"""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Sequence
from functools import partial

from jobsearch import __version__
from jobsearch.commands import apply, find, learn, links, tracker, workspace
from jobsearch.commands.common import add_command
from jobsearch.errors import JobsearchError


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="jobsearch",
        description="Find, rank and track job applications from your Claude Code workspace.",
    )
    parser.add_argument("--version", action="version", version=f"jobsearch {__version__}")
    sub = parser.add_subparsers(dest="command", metavar="<command>")
    for module in (workspace, tracker, find, apply, links, learn):
        module.register(partial(add_command, sub))
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command is None:
        parser.print_help()
        return 0
    # The workspace holds a job search's personal data: keep new files private.
    os.umask(0o077)
    try:
        return args.handler(args)
    # Problems the user can cause and fix get one line; anything else is a bug
    # and keeps its traceback.
    except JobsearchError as error:
        print(f"jobsearch: {error}", file=sys.stderr)
        return 1
