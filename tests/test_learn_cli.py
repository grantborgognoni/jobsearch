import json

import pytest

from jobsearch import db, find, learned, prefs, tracker
from jobsearch.cli import main
from tests.test_find import GREENHOUSE, board


def run(*args, capsys):
    code = main(list(args))
    out = capsys.readouterr()
    return code, out.out, out.err


@pytest.fixture
def ws(workspace):
    text = workspace.prefs_path.read_text()
    text = text.replace("titles = []", 'titles = ["Software Engineer"]', 1)
    text = text.replace("pay_floor = 0", "pay_floor = 150000", 1)
    text = text.replace("metros = []", 'metros = ["Austin"]', 1)
    text = text.replace('home_region = ""', 'home_region = "TX"', 1)
    workspace.prefs_path.write_text(text)
    return workspace


def search(ws, client):
    conn = db.open_workspace_db(ws.db_path, ws.backups_dir)
    try:
        wanted = prefs.load(ws.prefs_path)
        return find.find(conn, ws.root, wanted, client, [("Initech", "greenhouse", "initech")],
                         tracker.Clock(), only=["Initech"])  # fmt: skip
    finally:
        conn.close()


def test_learn_place_checks_and_saves_the_fact(ws, capsys):
    code, out, _ = run("learn", "place", "smallville", "--given", "region:TX", "--metro", "Austin",
                       capsys=capsys)  # fmt: skip
    assert code == 0 and out.strip() == "Learned: smallville is in TX, part of Austin."
    assert learned.load(ws.root).place("smallville", "region:TX").metro == "Austin"
    code, _, err = run("learn", "place", "smallville", "--given", "TX", capsys=capsys)
    assert code == 1 and "--metro" in err
    code, _, err = run("learn", "place", "smallville", "--region", "TX", "--metro", "Gotham",
                       capsys=capsys)  # fmt: skip
    assert code == 1 and "isn't a metro" in err


def test_learn_remote_and_not_a_place(ws, capsys):
    assert run("learn", "remote", "Initech", "--country", "US", capsys=capsys)[0] == 0
    assert run("learn", "place", "Main Campus Lab", "--not-a-place", capsys=capsys)[0] == 0
    found = learned.load(ws.root)
    assert found.remote_scope("Initech, Inc.").countries == ("US",)
    assert found.place("main campus lab", "").not_a_place


def test_learn_pay_applies_the_floor(ws, capsys):
    run("track", "--company", "Initech", "--title", "Engineer", "--url",
        "https://example.com/jobs/7", capsys=capsys)  # fmt: skip
    code, out, _ = run("learn", "pay", "1", "--yearly", "140000", capsys=capsys)
    assert code == 0 and "dropped (floor $150,000)" in out
    [figure] = learned.load(ws.root).pay
    assert (figure.url, figure.yearly, figure.currency) == (
        "https://example.com/jobs/7",
        140000,
        "USD",
    )
    code, out, _ = run("learn", "pay", "1", "--none", capsys=capsys)
    assert code == 0 and "no base pay stated, so it's kept" in out
    code, out, _ = run("learn", "pay", "1", "--none", "--json", capsys=capsys)
    assert json.loads(out)["role_id"] == 1
    assert learned.load(ws.root).pay[0].yearly is None
    assert run("learn", "pay", "9", "--yearly", "1", capsys=capsys)[0] == 1


def test_learn_titles_keeps_and_skips_then_rejudge_settles(ws, capsys):
    client = board(
        ("Engineer, Software Quality", "Austin, TX", ""),
        ("Software Support Engineer", "Austin, TX", ""),
    )
    report = search(ws, client)
    keep, skip = (r["role_id"] for r in report.title_checks[0]["roles"])
    code, out, _ = run("learn", "titles", "--keep", str(keep), "--skip", str(skip), "--json",
                       capsys=capsys)  # fmt: skip
    assert code == 0
    assert json.loads(out)["by_entry"]["Software Engineer"]["skipped"] == 1
    code, out, _ = run("find", "--rejudge", "--json", capsys=capsys)
    data = json.loads(out)
    assert [item["role_id"] for item in data["shortlist"]] == [keep]
    assert data["dropped"] == {"seen": 1} and data["pending"] == 0
    conn = db.open_workspace_db(ws.db_path, ws.backups_dir)
    [app] = [a for a in tracker.applications(conn) if a["status"] == "skipped"]
    conn.close()
    assert app["title"] == "Software Support Engineer"
    # A role the search didn't hold back can't be judged here.
    assert run("learn", "titles", "--keep", "999", capsys=capsys)[0] == 1


def test_learn_titles_skips_all_or_none(ws, capsys):
    client = board(
        ("Engineer, Software Quality", "Austin, TX", ""),
        ("Software Support Engineer", "Austin, TX", ""),
    )
    report = search(ws, client)
    first, second = (str(r["role_id"]) for r in report.title_checks[0]["roles"])
    assert run("track", second, capsys=capsys)[0] == 0
    code, _, err = run("learn", "titles", "--skip", first, second, capsys=capsys)
    assert code == 1 and "already application" in err
    conn = db.open_workspace_db(ws.db_path, ws.backups_dir)
    assert [a["status"] for a in tracker.applications(conn)] == ["found"]
    conn.close()
    assert run("learn", "titles", "--skip", first, capsys=capsys)[0] == 0
    conn = db.open_workspace_db(ws.db_path, ws.backups_dir)
    assert sorted(a["status"] for a in tracker.applications(conn)) == ["found", "skipped"]
    conn.close()


def test_many_rejections_under_one_entry_suggest_phrase_only(ws, capsys):
    titles = [f"Engineer, Software Team {n}" for n in range(6)]
    report = search(ws, board(*((t, "Austin, TX", "") for t in titles)))
    roles = [str(r["role_id"]) for r in report.title_checks[0]["roles"]]
    code, out, _ = run("learn", "titles", "--skip", *roles, capsys=capsys)
    assert code == 0 and '"=Software Engineer"' in out


def test_find_text_lists_the_questions(ws, capsys, monkeypatch):
    client = board(
        ("Engineer, Software Quality", "Austin, TX", ""),
        ("Software Engineer", "Smallville, TX", ""),
        (
            "Staff Software Engineer",
            "Austin, TX",
            "Zone A: $160,000 - $190,000. Zone B: $120,000 - $140,000.",
        ),
    )
    monkeypatch.setattr("jobsearch.commands.common.HttpClient", lambda *a, **k: client)
    monkeypatch.setattr(
        "jobsearch.commands.find.seed_companies", lambda: [("Initech", "greenhouse", "initech")]
    )
    code, out, _ = run("find", "--company", "Initech", capsys=capsys)
    assert code == 0
    assert "3 more are held back" in out
    assert "Titles that match loosely (1)" in out
    assert "smallville (region:TX): 1 roles" in out
    assert "Pay to read (1)" in out
    assert client.urls == [GREENHOUSE]


def test_rejudge_before_any_search_explains(ws, capsys):
    code, _, err = run("find", "--rejudge", capsys=capsys)
    assert code == 1 and "run `jobsearch find` first" in err
