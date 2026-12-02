"""`jobsearch doctor`: checks that a workspace is healthy and up to date.

Every skill runs it first. Checks report `ok`, `warn` or `fail`. A fixable
problem is one `doctor --fix` (the same code as `init`) can repair.
"""

from __future__ import annotations

import re
import shutil
import sqlite3
import subprocess
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass

from jobsearch import db, managed, prefs, tracker
from jobsearch.http import USER_AGENT, FetchError, TlsSetupError, make_ssl_context, public_opener
from jobsearch.workspace import Workspace


@dataclass(frozen=True)
class Check:
    name: str
    level: str  # "ok", "warn" or "fail"
    message: str
    fixable: bool = False


def check_prefs(ws: Workspace) -> Check:
    try:
        loaded = prefs.load(ws.prefs_path)
    except prefs.PrefsError as error:
        return Check("preferences", "fail", "; ".join(error.problems))
    if loaded.warnings:
        keys = ", ".join(loaded.warnings)
        return Check("preferences", "warn", f"unknown keys, maybe typos: {keys}")
    return Check("preferences", "ok", "jobsearch.toml is valid")


def check_managed_files(ws: Workspace) -> list[Check]:
    try:
        changes = managed.plan(ws)
    except managed.ManagedFileError as error:
        return [Check("workspace-files", "fail", str(error))]
    if not changes:
        return [Check("workspace-files", "ok", "CLAUDE.md and .gitignore are current")]
    return [
        Check(
            "workspace-files",
            "warn",
            f"{change.path.relative_to(ws.root)} needs to be {change.action}d",
            fixable=True,
        )
        for change in changes
    ]


def check_database(ws: Workspace) -> list[Check]:
    if not ws.db_path.exists():
        return [Check("database", "warn", "jobsearch.db doesn't exist yet", fixable=True)]
    # Open read-only, so checking never changes anything.
    conn = sqlite3.connect(f"{ws.db_path.as_uri()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        current, latest = db.user_version(conn), db.latest_version()
        if current > latest:
            return [
                Check(
                    "database",
                    "fail",
                    f"schema version {current} is newer than this plugin's {latest}. "
                    "Update the plugin.",
                )
            ]
        if current < latest:
            return [
                Check(
                    "database",
                    "warn",
                    f"schema version {current} needs migrating to {latest} (backed up first)",
                    fixable=True,
                )
            ]
        checks = [Check("database", "ok", f"schema version {current}")]
        drift = tracker.status_drift(conn)
        if drift:
            ids = ", ".join(map(str, drift))
            checks.append(
                Check(
                    "status-history",
                    "fail",
                    f"applications {ids} have a status that doesn't match their history. "
                    "Was the database edited outside the CLI?",
                )
            )
        return checks
    finally:
        conn.close()


GITHUB_REMOTE = re.compile(r"github\.com[:/](?P<owner>[\w.-]+)/(?P<repo>[\w.-]+?)(?:\.git)?/?$")


def github_is_public(owner: str, repo: str) -> bool | None:
    """True if GitHub serves the repo without signing in. None if it couldn't tell."""
    request = urllib.request.Request(
        f"https://api.github.com/repos/{owner}/{repo}", headers={"User-Agent": USER_AGENT}
    )
    try:
        with public_opener(make_ssl_context()).open(request, timeout=3):
            return True
    except urllib.error.HTTPError as error:
        return False if error.code == 404 else None
    except (FetchError, TlsSetupError, OSError):
        return None


def check_git_remote(
    ws: Workspace,
    run: Callable[[list[str]], str | None],
    is_public: Callable[[str, str], bool | None] | None,
) -> Check:
    """Your workspace holds personal data, so its git repo should stay private."""
    output = run(["git", "-C", str(ws.root), "remote", "-v"])
    urls = sorted({line.split()[1] for line in (output or "").splitlines() if line.split()})
    if not urls:
        return Check("git-remote", "ok", "no git remote")
    for url in urls:
        match = GITHUB_REMOTE.search(url)
        if match and is_public is not None:
            public = is_public(match["owner"], match["repo"])
            if public:
                return Check(
                    "git-remote",
                    "fail",
                    f"{url} is a public repository, and this workspace holds personal data. "
                    "Make it private.",
                )
            if public is False:
                continue
        return Check("git-remote", "warn", f"couldn't confirm {url} is private. Check it is.")
    return Check("git-remote", "ok", "git remote is private")


def _run(command: list[str]) -> str | None:
    if shutil.which(command[0]) is None:
        return None
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=10, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return result.stdout if result.returncode == 0 else None


def run_checks(
    ws: Workspace,
    *,
    run: Callable[[list[str]], str | None] = _run,
    is_public: Callable[[str, str], bool | None] | None = github_is_public,
) -> list[Check]:
    """Run every check. Pass `is_public=None` to skip the network check."""
    return [
        check_prefs(ws),
        *check_managed_files(ws),
        *check_database(ws),
        check_git_remote(ws, run, is_public),
    ]
