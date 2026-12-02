#!/usr/bin/env python3
"""Check that commit messages follow Conventional Commits 1.0.

    <type>[(<scope>)][!]: <description>

Usage:
    check_commits.py --message-file PATH   # the commit-msg hook
    check_commits.py --range BASE..HEAD    # every commit in a range (CI)
    check_commits.py --subject TEXT        # one subject, such as a PR title

Exit status is 0 when every message passes and 1 otherwise.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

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
# Messages git writes itself, which are fine to merge.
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


def check_message(message: str) -> list[str]:
    lines = [line for line in message.splitlines() if not line.startswith("#")]
    while lines and not lines[0].strip():
        lines.pop(0)
    if not lines:
        return ["empty commit message"]
    problems = check_subject(lines[0].rstrip())
    if len(lines) > 1 and lines[1].strip():
        problems.append("leave a blank line between the subject and the body")
    return problems


def commits_in_range(revision_range: str) -> list[tuple[str, str]]:
    result = subprocess.run(
        ["git", "log", "--no-merges", "--format=%H%x00%B%x01", revision_range],
        capture_output=True,
        text=True,
        check=True,
    )
    commits = []
    for record in result.stdout.split("\x01"):
        record = record.strip("\n")
        if record:
            sha, _, message = record.partition("\0")
            commits.append((sha[:10], message))
    return commits


def report(label: str, problems: list[str]) -> bool:
    for problem in problems:
        print(f"{label}: {problem}")
    return not problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--message-file", type=Path)
    group.add_argument("--range", dest="revision_range")
    group.add_argument("--subject")
    args = parser.parse_args(argv)

    if args.message_file:
        ok = report("commit message", check_message(args.message_file.read_text()))
    elif args.subject is not None:
        ok = report(repr(args.subject), check_subject(args.subject))
    else:
        results = [
            report(sha, check_message(msg)) for sha, msg in commits_in_range(args.revision_range)
        ]
        ok = all(results)

    if not ok:
        print("\nSee CONTRIBUTING.md#commit-messages", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
