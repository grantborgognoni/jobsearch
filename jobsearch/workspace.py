"""Finding the workspace: the folder that holds `jobsearch.toml`."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from jobsearch.errors import JobsearchError

MARKER = "jobsearch.toml"
ENV_VAR = "JOBSEARCH_WORKSPACE"


class WorkspaceError(JobsearchError):
    """Raised when no workspace can be found."""


@dataclass(frozen=True)
class Workspace:
    root: Path

    @property
    def prefs_path(self) -> Path:
        return self.root / MARKER

    @property
    def db_path(self) -> Path:
        return self.root / "jobsearch.db"

    @property
    def backups_dir(self) -> Path:
        return self.root / "backups"

    @property
    def profile_dir(self) -> Path:
        return self.root / "profile"

    @property
    def applications_dir(self) -> Path:
        return self.root / "applications"

    @property
    def claude_md_path(self) -> Path:
        return self.root / "CLAUDE.md"

    @property
    def gitignore_path(self) -> Path:
        return self.root / ".gitignore"


def find(start: Path | None = None, environ: dict[str, str] | None = None) -> Workspace:
    """Return the workspace for `start`, which defaults to the current folder.

    The environment variable wins when set. Otherwise the nearest folder at or
    above `start` that holds `jobsearch.toml` is the workspace.
    """
    environ = os.environ if environ is None else environ
    override = environ.get(ENV_VAR)
    if override:
        root = Path(override).expanduser().resolve()
        if not (root / MARKER).is_file():
            raise WorkspaceError(f"{ENV_VAR} is set to {root}, which has no {MARKER}")
        return Workspace(root)

    here = (start or Path.cwd()).resolve()
    for folder in (here, *here.parents):
        if (folder / MARKER).is_file():
            return Workspace(folder)
    raise WorkspaceError(
        f"no {MARKER} in {here} or any folder above it. "
        "Run /jobsearch:setup, or `jobsearch init` in the folder for your search."
    )
