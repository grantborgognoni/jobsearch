"""Workspace files the plugin manages, and how they're written without losing user edits.

- `CLAUDE.md` and `.gitignore` get a marked block. Only the text between the
  markers is the plugin's; everything outside it is kept.
- `jobsearch.toml` is written once from the template and then belongs to the user.

`plan()` works out what would change without writing anything, so `init` and
`doctor` share it: `init` applies the plan and `doctor` reports it as drift.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from jobsearch.errors import JobsearchError
from jobsearch.files import write_atomic
from jobsearch.workspace import Workspace

TEMPLATES = Path(__file__).resolve().parent.parent / "templates" / "workspace"

CLAUDE_BEGIN = "<!-- jobsearch:begin. `jobsearch init` rewrites this section; add your own rules outside it. -->"  # noqa: E501
CLAUDE_END = "<!-- jobsearch:end -->"
GITIGNORE_BEGIN = "# >>> jobsearch: `jobsearch init` rewrites this block >>>"
GITIGNORE_END = "# <<< jobsearch <<<"


class ManagedFileError(JobsearchError):
    """A managed file is in a state `init` won't overwrite, such as broken markers."""


def apply_block(existing: str | None, begin: str, body: str, end: str, *, at_top: bool) -> str:
    """Return `existing` with the marked block set to `body`, adding it if absent."""
    block = f"{begin}\n{body.strip()}\n{end}\n"
    if not existing:
        return block
    starts, ends = existing.count(begin), existing.count(end)
    if starts == 0 and ends == 0:
        if at_top:
            return block + "\n" + existing
        return existing.rstrip("\n") + "\n\n" + block
    if starts != 1 or ends != 1 or existing.index(begin) > existing.index(end):
        raise ManagedFileError(
            f"the jobsearch markers are damaged (expected one {begin!r} and one end marker). "
            "Fix or remove them by hand, then run `jobsearch init` again."
        )
    before, rest = existing.split(begin, 1)
    _, after = rest.split(end, 1)
    return before + block + after.removeprefix("\n")


@dataclass(frozen=True)
class Change:
    path: Path
    action: str  # "create" or "update"
    text: str | None  # None for folders


def _read(path: Path) -> str | None:
    return path.read_text(encoding="utf-8") if path.is_file() else None


def template(name: str) -> str:
    return (TEMPLATES / name).read_text(encoding="utf-8")


def plan(ws: Workspace) -> list[Change]:
    """What `init` would write."""
    changes: list[Change] = []

    def want(path: Path, text: str) -> None:
        current = _read(path)
        if current != text:
            changes.append(Change(path, "create" if current is None else "update", text))

    if not ws.prefs_path.exists():
        want(ws.prefs_path, template("jobsearch.toml"))
    for folder in (ws.profile_dir, ws.applications_dir):
        if not folder.is_dir():
            changes.append(Change(folder, "create", None))
    # Starter profile files, written once. After that they're the user's.
    for starter in sorted((TEMPLATES / "profile").glob("*.md")):
        target = ws.profile_dir / starter.name
        if not target.exists():
            changes.append(Change(target, "create", starter.read_text(encoding="utf-8")))

    claude_md = _read(ws.claude_md_path)
    want(
        ws.claude_md_path,
        apply_block(claude_md, CLAUDE_BEGIN, template("CLAUDE.md"), CLAUDE_END, at_top=True),
    )
    gitignore = _read(ws.gitignore_path)
    want(
        ws.gitignore_path,
        apply_block(gitignore, GITIGNORE_BEGIN, template("gitignore"), GITIGNORE_END, at_top=False),
    )
    return changes


def apply(changes: list[Change]) -> None:
    for change in changes:
        if change.text is None:
            change.path.mkdir(parents=True, exist_ok=True)
        else:
            change.path.parent.mkdir(parents=True, exist_ok=True)
            write_atomic(change.path, change.text)
