"""The tracker database: connections, migrations and backups.

Each migration in `jobsearch/migrations/` runs in its own transaction and then
sets `PRAGMA user_version` to its number. Before migrating a database that
already has data, the CLI copies it into the workspace's `backups/` folder.
"""

from __future__ import annotations

import re
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from importlib import resources
from pathlib import Path

from jobsearch.errors import JobsearchError

MIGRATION_NAME = re.compile(r"^(\d{4})_[a-z0-9_]+\.sql$")


class DatabaseError(JobsearchError):
    """Raised when the database can't be used safely."""


@dataclass(frozen=True)
class Migration:
    version: int
    name: str
    sql: str


def migrations() -> list[Migration]:
    found = []
    for entry in resources.files("jobsearch.migrations").iterdir():
        match = MIGRATION_NAME.match(entry.name)
        if match:
            found.append(Migration(int(match.group(1)), entry.name, entry.read_text("utf-8")))
    found.sort(key=lambda m: m.version)
    expected = list(range(1, len(found) + 1))
    if [m.version for m in found] != expected:
        raise DatabaseError(f"migration numbers must run 1 to {len(found)} with no gaps")
    return found


def latest_version() -> int:
    return len(migrations())


def connect(path: Path) -> sqlite3.Connection:
    """Open the database with foreign keys on. Doesn't migrate.

    Transactions are explicit: every write goes through `transaction()`.
    """
    conn = sqlite3.connect(path, timeout=10, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


@contextmanager
def transaction(conn: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    """Run a block as one transaction: all of it is saved, or none of it.

    Inside another transaction, the block becomes part of it.
    """
    if conn.in_transaction:
        yield conn
        return
    # IMMEDIATE takes the write lock up front, so two sessions can't interleave.
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")


def user_version(conn: sqlite3.Connection) -> int:
    return conn.execute("PRAGMA user_version").fetchone()[0]


def backup(conn: sqlite3.Connection, backups_dir: Path, version: int) -> Path:
    """Copy the database as last committed, even while `conn` holds the write lock.

    SQLite won't back up from a connection that's writing, so this reads
    through a second one.
    """
    backups_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    target_path = backups_dir / f"jobsearch-v{version}-{stamp}.db"
    source = sqlite3.connect(conn.execute("PRAGMA database_list").fetchone()[2])
    target = sqlite3.connect(target_path)
    try:
        source.backup(target)
    finally:
        target.close()
        source.close()
    return target_path


def migrate(conn: sqlite3.Connection, backups_dir: Path) -> list[str]:
    """Bring the database up to the latest schema. Returns what was applied."""
    current = user_version(conn)
    known = migrations()
    pending = [m for m in known if m.version > current]
    latest = len(known)
    if current > latest:
        raise DatabaseError(
            f"the database is at schema version {current}, newer than this plugin's {latest}. "
            "Update the plugin before using this workspace."
        )
    applied = []
    for migration in pending:
        try:
            # executescript would commit on its own, so run statements one by one
            # inside a single transaction that either fully applies or doesn't.
            with transaction(conn):
                # Another process may have migrated since `current` was read.
                version = user_version(conn)
                if version >= migration.version:
                    continue
                if version > 0 and not applied:
                    backup(conn, backups_dir, version)
                for statement in _statements(migration.sql):
                    conn.execute(statement)
                conn.execute(f"PRAGMA user_version = {migration.version}")
        except sqlite3.Error as error:
            raise DatabaseError(f"migration {migration.name} failed: {error}") from error
        applied.append(migration.name)
    return applied


def _statements(sql: str) -> list[str]:
    """Split a migration into statements, using sqlite3's own completeness check."""
    statements, buffer = [], ""
    for line in sql.splitlines(keepends=True):
        if not buffer and line.strip().startswith("--"):
            continue
        buffer += line
        if sqlite3.complete_statement(buffer):
            if buffer.strip():
                statements.append(buffer.strip())
            buffer = ""
    if buffer.strip():
        raise DatabaseError("migration ends with an incomplete statement")
    return statements


def open_workspace_db(db_path: Path, backups_dir: Path) -> sqlite3.Connection:
    """Open a workspace's database, migrating it first if needed."""
    conn = connect(db_path)
    try:
        migrate(conn, backups_dir)
    except Exception:
        conn.close()
        raise
    return conn
