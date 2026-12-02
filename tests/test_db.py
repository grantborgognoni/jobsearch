import sqlite3

import pytest

from jobsearch import db


def test_new_database_reaches_latest_version(conn):
    assert db.user_version(conn) == db.latest_version() >= 1
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert {"companies", "roles", "postings", "applications", "events"} <= tables


def test_foreign_keys_are_enforced(conn):
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO applications (role_id, status, created_at, updated_at)"
            " VALUES (999, 'found', 'x', 'x')"
        )


def test_migrating_again_does_nothing(tmp_path, conn):
    assert db.migrate(conn, tmp_path / "backups") == []
    assert not (tmp_path / "backups").exists()


def fake_migration(monkeypatch, sql):
    real = db.migrations()
    extra = db.Migration(len(real) + 1, f"{len(real) + 1:04d}_test.sql", sql)
    monkeypatch.setattr(db, "migrations", lambda: [*real, extra])
    return extra


def test_existing_database_is_backed_up_before_migrating(tmp_path, conn, monkeypatch):
    conn.execute("INSERT INTO companies (name, key, created_at) VALUES ('Initech', 'initech', 'x')")
    extra = fake_migration(monkeypatch, "ALTER TABLE companies ADD COLUMN size INTEGER;")
    assert db.migrate(conn, tmp_path / "backups") == [extra.name]
    assert db.user_version(conn) == extra.version

    [backup] = (tmp_path / "backups").iterdir()
    copy = sqlite3.connect(backup)
    assert copy.execute("PRAGMA user_version").fetchone()[0] == extra.version - 1
    assert copy.execute("SELECT name FROM companies").fetchall() == [("Initech",)]
    copy.close()


def test_a_migration_another_process_applied_is_skipped(tmp_path, conn, monkeypatch):
    extra = fake_migration(monkeypatch, "ALTER TABLE companies ADD COLUMN size INTEGER;")
    other = db.connect(tmp_path / "jobsearch.db")
    assert db.migrate(other, tmp_path / "backups") == [extra.name]
    other.close()
    # `conn` read the version just before the other process migrated.
    real = db.user_version
    reads = []

    def stale_first(connection):
        reads.append(connection)
        return extra.version - 1 if len(reads) == 1 else real(connection)

    monkeypatch.setattr(db, "user_version", stale_first)
    assert db.migrate(conn, tmp_path / "backups") == []
    assert len(list((tmp_path / "backups").iterdir())) == 1


def test_failed_migration_changes_nothing(tmp_path, conn, monkeypatch):
    before = db.user_version(conn)
    fake_migration(
        monkeypatch,
        "ALTER TABLE companies ADD COLUMN size INTEGER;\nINSERT INTO nowhere VALUES (1);",
    )
    with pytest.raises(db.DatabaseError, match=r"\d{4}_test\.sql failed"):
        db.migrate(conn, tmp_path / "backups")
    assert db.user_version(conn) == before
    columns = [row["name"] for row in conn.execute("PRAGMA table_info(companies)")]
    assert "size" not in columns


def test_refuses_a_database_from_a_newer_plugin(tmp_path, conn):
    conn.execute(f"PRAGMA user_version = {db.latest_version() + 1}")
    with pytest.raises(db.DatabaseError, match="Update the plugin"):
        db.migrate(conn, tmp_path / "backups")


def test_transaction_rolls_back_on_error(conn):
    with pytest.raises(RuntimeError), db.transaction(conn):
        conn.execute("INSERT INTO companies (name, key, created_at) VALUES ('A', 'a', 'x')")
        raise RuntimeError("boom")
    assert conn.execute("SELECT count(*) FROM companies").fetchone()[0] == 0


def test_statement_splitter_handles_triggers_and_comments():
    sql = """
    -- a comment; with a semicolon
    CREATE TABLE t (x);
    CREATE TRIGGER tr AFTER INSERT ON t BEGIN
        UPDATE t SET x = 1; -- inner semicolon
    END;
    """
    statements = db._statements(sql)
    assert len(statements) == 2
    assert statements[1].startswith("CREATE TRIGGER")


def test_incomplete_statement_is_an_error():
    with pytest.raises(db.DatabaseError, match="incomplete"):
        db._statements("CREATE TABLE t (x")
