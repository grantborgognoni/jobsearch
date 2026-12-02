#!/usr/bin/env python3
"""Check that a commit subject follows Conventional Commits 1.0.

    <type>[(<scope>)][!]: <description>

Pull requests are squash merged, so CI checks each PR title, which becomes
the commit subject on main.

Usage:
    check_commits.py --subject TEXT

Exit status is 0 when the subject passes and 1 otherwise.
"""

from __future__ import annotations

import argparse
import re
import sys

TYPES = (
    "feat", "fix", "docs", "style", "refactor", "perf",
    "test", "build", "ci", "chore", "revert",
)  # fmt: skip
MAX_SUBJECT = 72
SUBJECT = re.compile(
    rf"^(?P<type>{'|'.join(TYPES)})"
    r"(?:\((?P<scope>[a-z0-9][a-z0-9-]*)\))?"
    r"(?P<breaking>!)?"
    r": (?P<description>\S.*)$"
)
# Subjects git writes itself, which are fine to merge.
EXEMPT = re.compile(r"^(Merge (branch|pull request|remote-tracking branch) |Revert \")")


def check_subject(subject: str) -> list[str]:
    """Return the problems with one commit subject line."""
    if EXEMPT.match(subject):
        return []
    problems = []
    if not SUBJECT.match(subject):
        problems.append(
            "expected '<type>(<scope>): <description>' with type one of " + ", ".join(TYPES)
        )
    if len(subject) > MAX_SUBJECT:
        problems.append(f"subject is {len(subject)} characters; keep it to {MAX_SUBJECT}")
    if subject.endswith("."):
        problems.append("drop the period at the end of the subject")
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--subject", required=True)
    args = parser.parse_args(argv)
    problems = check_subject(args.subject)
    for problem in problems:
        print(f"{args.subject!r}: {problem}")
    if problems:
        print("\nSee CONTRIBUTING.md#commit-messages", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
