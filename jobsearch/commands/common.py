"""Helpers every command module shares."""

from __future__ import annotations

import argparse
import json
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any

from jobsearch import db, seed
from jobsearch.boards import slow_hosts
from jobsearch.errors import JobsearchError
from jobsearch.http import HttpClient
from jobsearch.workspace import Workspace


class CommandError(JobsearchError):
    """A problem with what the command was given."""


def add_command(
    sub: argparse._SubParsersAction,
    name: str,
    handler: Callable[[argparse.Namespace], int] | None,
    help_text: str,
    *,
    json_flag: bool = True,
) -> argparse.ArgumentParser:
    """Add a command that runs `handler`, taking `--json` unless `json_flag` is False."""
    p = sub.add_parser(name, help=help_text, description=help_text)
    p.set_defaults(handler=handler)
    if json_flag:
        p.add_argument("--json", action="store_true", help="print JSON")
    return p


def emit(data: Any, as_json: bool, text: str) -> None:
    """Print JSON for skills, or text for people."""
    print(json.dumps(data, indent=2, default=str) if as_json else text)


@contextmanager
def open_tracker(ws: Workspace) -> Iterator:
    """Open the workspace database, migrated to the current schema."""
    conn = db.open_workspace_db(ws.db_path, ws.backups_dir)
    try:
        yield conn
    finally:
        conn.close()


def http_client(ws: Workspace, *, refresh: bool = False) -> HttpClient:
    """The client every command fetches with: cached in the workspace, and paced
    for each board. `refresh` ignores cached responses."""
    kwargs = {"ttl": 0} if refresh else {}
    return HttpClient(ws.root / ".cache" / "http", slow_hosts=slow_hosts(), **kwargs)


def seed_companies() -> list[tuple[str, str, str]]:
    """The shipped seed list as `(name, board, token)`."""
    return [(c.name, c.board, c.token) for c in seed.load()]
