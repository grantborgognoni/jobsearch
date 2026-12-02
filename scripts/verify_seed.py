#!/usr/bin/env python3
"""Check that every company in the seed list still has a live job board.

Companies move between job boards often, so the seed list is checked against
each board's public API rather than trusted. Each row is reported as:

- dead: the board says the token doesn't exist, or the call failed
- empty: the token exists but lists no open jobs

It fetches with the plugin's own client, one request at a time with a delay
between requests. It needs the network, so CI never runs it.

Usage:
    python3 scripts/verify_seed.py [--delay SECONDS]

Exit status is 0 when every row passes and 1 otherwise.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from jobsearch import seed
from jobsearch.boards import ADAPTERS
from jobsearch.http import FetchError, HttpClient, NotFound


def check(client: HttpClient, board: str, token: str, name: str) -> tuple[str, str]:
    """(status, detail). Status is ok, empty or dead."""
    adapter = ADAPTERS[board]
    try:
        jobs = adapter.parse(client.get_json(adapter.api_url(token)), token, name)
    except NotFound:
        return "dead", "not found"
    except (FetchError, ValueError) as error:
        return "dead", str(error)
    return ("ok", f"{len(jobs)} jobs") if jobs else ("empty", "")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--delay", type=float, default=1.0, help="seconds between requests")
    args = parser.parse_args(argv)

    client = HttpClient(min_interval=args.delay)
    failures = []
    for company in seed.load():
        status, detail = check(client, company.board, company.token, company.name)
        line = f"{status:<6} {company.name:<32} {company.board}/{company.token:<32} {detail}"
        print(line.rstrip(), flush=True)
        if status != "ok":
            failures.append(line)
    if failures:
        print(f"\n{len(failures)} failing:")
        print("\n".join("  " + line for line in failures))
        return 1
    print("\nevery row passes")
    return 0


if __name__ == "__main__":
    sys.exit(main())
