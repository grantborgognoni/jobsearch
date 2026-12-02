import sqlite3

from jobsearch import prefs_edit
from jobsearch.cli import main


def rows(workspace, sql):
    conn = sqlite3.connect(workspace.db_path)
    try:
        return conn.execute(sql).fetchall()
    finally:
        conn.close()


def track(*args):
    return main(["track", "--company", "Initech", *args])


def test_a_refused_track_records_no_role_or_posting(workspace, capsys):
    prefs_edit.update(workspace.prefs_path, "limits.applications_per_company", 1)
    assert track("--title", "Data Engineer", "--url", "https://x.example.com/1",
                 "--status", "approved") == 0  # fmt: skip
    assert track("--title", "Platform Engineer", "--url", "https://x.example.com/2",
                 "--status", "approved") == 1  # fmt: skip
    assert "cap of 1" in capsys.readouterr().err
    assert rows(workspace, "SELECT title FROM roles") == [("Data Engineer",)]
    assert rows(workspace, "SELECT url FROM postings") == [("https://x.example.com/1",)]


def test_a_failed_track_adds_no_posting_to_a_tracked_role(workspace, capsys):
    assert track("--title", "Data Engineer", "--url", "https://x.example.com/1") == 0
    assert track("--title", "Data Engineer", "--url", "https://x.example.com/other") == 1
    assert "already application" in capsys.readouterr().err
    assert rows(workspace, "SELECT url FROM postings") == [("https://x.example.com/1",)]
