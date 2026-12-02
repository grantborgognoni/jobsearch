"""Every `jobsearch ...` command the skills, agents and docs show must parse.

A skill that calls a flag the CLI doesn't have fails only when Claude runs it,
so this reads each command line out of the Markdown and parses it with the real
parser, with placeholders such as `<id>` replaced by sample values.
"""

from __future__ import annotations

import argparse
import re
import shlex
from pathlib import Path

import pytest

from jobsearch.cli import build_parser

REPO = Path(__file__).resolve().parents[1]
FILES = sorted(
    [*REPO.glob("skills/*/SKILL.md"), *REPO.glob("agents/*.md"), *REPO.glob("docs/*.md")]
)

INLINE = re.compile(r"`(jobsearch [^`]+)`")
# A command on its own line in a code block, continued by a trailing backslash.
BLOCK = re.compile(r"^\s*(jobsearch (?:[^\n]*\\\n)*[^\n]*)", re.MULTILINE)

SAMPLES = [
    (re.compile(r"<[^>]*(?:\bids?\b|_id)>|\$ARGUMENTS"), "1"),
    (re.compile(r"<status>"), "applied"),
    (re.compile(r"<level>"), "good"),
    (re.compile(r"<amount>"), "150000"),
    (re.compile(r"<[^>]+>"), "sample"),
    # Usage lines: the first of several choices, and optional parts included.
    (re.compile(r"(?<![\w-])([\w.-]+)(?:\|[\w.-]+)+"), r"\1"),
    (re.compile(r"(?<!')\[(--[^\]]*)\]"), r"\1"),
]


def commands() -> list[tuple[str, str]]:
    found = []
    for path in FILES:
        text = path.read_text(encoding="utf-8")
        where = path.relative_to(REPO).as_posix()
        for pattern in (INLINE, BLOCK):
            found += [(where, match.group(1)) for match in pattern.finditer(text)]
    return sorted(set(found))


def tokens(command: str) -> list[str]:
    for pattern, sample in SAMPLES:
        command = pattern.sub(sample, command)
    words = shlex.split(command.replace("\\\n", " "), comments=True)[1:]
    # A bare "..." stands for arguments left out, unless it's an option's value.
    return [w for i, w in enumerate(words) if w != "..." or words[i - 1].startswith("--")]


def walk(words: list[str]) -> tuple[argparse.ArgumentParser, list[str]]:
    """The parser for the command's subcommand path, and the words after the path."""
    parser = build_parser()
    while words:
        sub = next((a for a in parser._actions if isinstance(a, argparse._SubParsersAction)), None)
        if sub is None or words[0].startswith("-"):
            break
        assert words[0] in sub.choices, f"no command {words[0]!r}"
        parser, words = sub.choices[words[0]], words[1:]
    return parser, words


def test_the_scan_finds_the_commands_skills_rely_on():
    found = {command for _, command in commands()}
    assert "jobsearch check-claims <file> --json" in found
    assert any(c.startswith("jobsearch set-status <id> <status> --on") for c in found)


@pytest.mark.parametrize(("where", "command"), commands())
def test_documented_command_parses(where, command, capsys):
    words = tokens(command)
    parser, rest = walk(words)
    for word in rest:
        option = word.split("=", 1)[0]
        if option.startswith("--"):
            assert option in parser._option_string_actions, f"{where}: no {option} in {command!r}"
    try:
        build_parser().parse_args(words)
    except SystemExit:
        error = capsys.readouterr().err
        # A mention in prose may leave out what the command needs, such as
        # `jobsearch learn` or `jobsearch track --status`. Anything else
        # is a real mistake: an unknown choice, an extra argument or a bad number.
        incomplete = "the following arguments are required" in error or (
            "expected one argument" in error and words[-1].startswith("--")
        )
        assert incomplete, f"{where}: {command!r} doesn't parse: {error.strip()}"
