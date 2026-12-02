"""`jobsearch prepare`: the application folder, the posting and its questions."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from jobsearch import questions, tracker
from jobsearch.cli import main
from jobsearch.commands import apply as apply_commands
from jobsearch.db import open_workspace_db
from jobsearch.find import save_description
from jobsearch.http import FetchError, NotFound
from jobsearch.prepare import PrepareError, folder_name, prepare

FIXTURES = Path(__file__).parent / "fixtures"
GREENHOUSE = json.loads((FIXTURES / "apply" / "greenhouse_job.json").read_text())
LEVER = json.loads((FIXTURES / "apply" / "lever_posting.json").read_text())
ASHBY_BOARD = json.loads((FIXTURES / "boards" / "ashby.json").read_text())

GH_API = "https://boards-api.greenhouse.io/v1/boards/initech/jobs/4012345?questions=true"
LEVER_ID = LEVER["id"]
LEVER_API = f"https://api.lever.co/v0/postings/globex/{LEVER_ID}?mode=json"
ASHBY_ID = ASHBY_BOARD["jobs"][0]["id"]
ASHBY_API = "https://api.ashbyhq.com/posting-api/job-board/hooli?includeCompensation=true"


class FakeClient:
    """Answers from a dict of URL to payload, or raises the exception stored there."""

    def __init__(self, responses=None):
        self.responses = responses or {}
        self.calls: list[str] = []

    def get_json(self, url):
        self.calls.append(url)
        answer = self.responses.get(url)
        if answer is None:
            raise AssertionError(f"unexpected fetch: {url}")
        if isinstance(answer, Exception):
            raise answer
        return answer


@pytest.fixture
def db(workspace):
    conn = open_workspace_db(workspace.db_path, workspace.backups_dir)
    yield conn
    conn.close()


def add_application(conn, clock, *, company, title, url, source, external_id=None):
    recorded = tracker.record_posting(
        conn,
        tracker.Posting(
            company=company, title=title, url=url, source=source, external_id=external_id
        ),
        clock,
    )
    return tracker.track(conn, recorded.role_id, clock), recorded.posting_id


@pytest.fixture
def greenhouse_app(workspace, db, clock):
    app_id, posting_id = add_application(
        db,
        clock,
        company="Initech",
        title="Senior Software Engineer, Payments",
        url=GREENHOUSE["absolute_url"],
        source="greenhouse",
        external_id="initech:4012345",
    )
    # find saves the posting text when it shortlists a role.
    job = questions.ADAPTERS["greenhouse"].parse({"jobs": [GREENHOUSE]}, "initech", "Initech")[0]
    save_description(workspace.root, posting_id, job)
    return app_id


def run(db, workspace, app_id, client, **kwargs):
    return prepare(db, workspace.root, app_id, client, today="2026-12-01", **kwargs)


# --- Greenhouse questions ---------------------------------------------------------------


def test_parse_greenhouse_keeps_label_required_type_and_options():
    found = questions.parse_greenhouse(GREENHOUSE)
    by_label = {q.label: q for q in found}
    assert len(found) == 15
    assert [q.section for q in found].count("application") == 11
    assert by_label["First Name"].required is True
    assert by_label["First Name"].type == "text"
    assert by_label["Resume/CV"].type == "file or long_text"
    assert by_label["Cover Letter"].required is False
    work = by_label["Are you legally authorized to work in the United States?"]
    assert (work.type, work.options) == ("single_select", ("Yes", "No"))
    tools = by_label["Which of these have you used in production?"]
    assert (tools.type, tools.options) == ("multi_select", ("Kafka", "PostgreSQL", "Go"))
    why = by_label["Why do you want to work on payments at Initech?"]
    assert why.description == "A few sentences is plenty."
    # Hidden latitude and longitude fields aren't questions.
    assert by_label["Location (City)"].type == "text"
    assert by_label["Location (City)"].section == "location"
    assert by_label["Veteran Status"].section == "compliance"
    gender = by_label["How would you describe your gender identity?"]
    assert gender.section == "demographic"
    assert "Prefer to self-describe (free text)" in gender.options


@pytest.mark.parametrize("payload", [None, [], {"questions": "nope"}, {"questions": [{}]}])
def test_parse_greenhouse_tolerates_odd_payloads(payload):
    assert questions.parse_greenhouse(payload) == []


# --- Finding the board posting -----------------------------------------------------------


@pytest.mark.parametrize(
    ("posting", "board", "expected"),
    [
        (
            {"source": "greenhouse", "external_id": "initech:4012345", "url": "u"},
            (None, None),
            ("greenhouse", "initech", "4012345"),
        ),
        (
            {"source": "lever", "external_id": f"eu:globex:{LEVER_ID}", "url": "u"},
            (None, None),
            ("lever", "eu:globex", LEVER_ID),
        ),
        (
            {"source": "manual", "external_id": "x", "url": GREENHOUSE["absolute_url"]},
            (None, None),
            ("greenhouse", "initech", "4012345"),
        ),
        (
            {
                "source": "manual",
                "external_id": "x",
                "url": f"https://jobs.lever.co/globex/{LEVER_ID}",
            },
            (None, None),
            ("lever", "globex", LEVER_ID),
        ),
        (
            {
                "source": "manual",
                "external_id": "x",
                "url": f"https://jobs.eu.lever.co/globex/{LEVER_ID}/apply",
            },
            (None, None),
            ("lever", "eu:globex", LEVER_ID),
        ),
        (
            {
                "source": "manual",
                "external_id": "x",
                "url": f"https://jobs.ashbyhq.com/hooli/{ASHBY_ID}",
            },
            (None, None),
            ("ashby", "hooli", ASHBY_ID),
        ),
        (
            {
                "source": "manual",
                "external_id": "x",
                "url": "https://initech.example.com/careers?gh_jid=4012345",
            },
            ("greenhouse", "initech"),
            ("greenhouse", "initech", "4012345"),
        ),
    ],
)
def test_board_ref(posting, board, expected):
    ref = questions.board_ref([posting], *board)
    assert (ref.board, ref.token, ref.job_id) == expected


def test_board_ref_none_for_other_sites():
    posting = {"source": "manual", "external_id": "x", "url": "https://example.com/jobs/1?gh_jid=2"}
    assert questions.board_ref([posting]) is None


def test_apply_links():
    lever = questions.BoardRef("lever", "eu:globex", LEVER_ID, "u")
    assert questions.apply_link(lever) == f"https://jobs.eu.lever.co/globex/{LEVER_ID}/apply"
    ashby = questions.BoardRef("ashby", "hooli", ASHBY_ID, "u")
    assert questions.apply_link(ashby) == f"https://jobs.ashbyhq.com/hooli/{ASHBY_ID}/application"


# --- prepare ----------------------------------------------------------------------------


def test_folder_name():
    assert folder_name(12, "Initech, Inc.", "Sr. Engineer (Payments) / Remote") == (
        "12-initech-inc-sr-engineer-payments-remote"
    )
    assert folder_name(3, "!!!", "???") == "3-company-role"


def test_prepare_greenhouse(workspace, db, greenhouse_app):
    client = FakeClient({GH_API: GREENHOUSE})
    done = run(db, workspace, greenhouse_app, client)
    folder = workspace.root / "applications" / "1-initech-senior-software-engineer-payments"
    assert done.folder == "applications/1-initech-senior-software-engineer-payments"
    assert folder.is_dir()
    assert db.execute("SELECT folder FROM applications").fetchone()[0] == done.folder
    assert done.files == {"posting.md": "created", "questions.md": "created"}
    assert done.posting_from.startswith("postings/")
    posting = (folder / "posting.md").read_text()
    assert posting.startswith("# Senior Software Engineer, Payments")
    assert "settlement pipeline" in posting

    text = (folder / "questions.md").read_text()
    assert "Senior Software Engineer, Payments at Initech (application 1)" in text
    assert "Source: Greenhouse job board API, read 2026-12-01." in text
    assert "15 questions, 9 required." in text
    assert "### 7. Why do you want to work on payments at Initech?" in text
    assert "- Note: A few sentences is plenty." in text
    assert "- Type: file upload or long text" in text
    assert "- Options:\n  - Kafka\n  - PostgreSQL\n  - Go" in text
    assert "## Compliance (EEOC" in text
    assert "## Demographic" in text

    data = done.to_dict()
    assert data["questions"]["status"] == "fetched"
    assert data["questions"]["count"] == 15
    assert data["questions"]["required"] == 9
    assert data["questions"]["items"][3]["type"] == "file or long_text"


def test_prepare_is_idempotent_and_keeps_edits(workspace, db, greenhouse_app):
    run(db, workspace, greenhouse_app, FakeClient({GH_API: GREENHOUSE}))
    folder = workspace.root / "applications" / "1-initech-senior-software-engineer-payments"
    (folder / "questions.md").write_text("my notes\n")
    again = FakeClient({GH_API: GREENHOUSE})
    done = run(db, workspace, greenhouse_app, again)
    assert again.calls == []  # nothing to fetch
    assert done.files == {"posting.md": "kept", "questions.md": "kept"}
    assert (folder / "questions.md").read_text() == "my notes\n"
    assert len(list((workspace.root / "applications").iterdir())) == 1

    done = run(db, workspace, greenhouse_app, again, refresh=True)
    assert again.calls == [GH_API]
    assert done.files["questions.md"] == "updated"
    assert done.files["posting.md"] == "kept"  # the same text
    assert "15 questions" in (folder / "questions.md").read_text()


def test_prepare_uses_the_recorded_folder(workspace, db, greenhouse_app):
    db.execute("UPDATE applications SET folder = 'applications/initech' WHERE id = 1")
    db.commit()
    done = run(db, workspace, greenhouse_app, FakeClient({GH_API: GREENHOUSE}))
    assert done.folder == "applications/initech"
    assert (workspace.root / "applications" / "initech" / "questions.md").is_file()


def test_prepare_lever_says_the_board_has_no_questions(workspace, db, clock):
    app_id, _ = add_application(
        db,
        clock,
        company="Globex",
        title=LEVER["text"],
        url=LEVER["hostedUrl"],
        source="lever",
        external_id=f"globex:{LEVER_ID}",
    )
    client = FakeClient({LEVER_API: LEVER})
    done = run(db, workspace, app_id, client)
    # No copy was saved, so the posting comes from the board.
    assert client.calls == [LEVER_API]
    assert done.posting_from == "lever job board"
    assert list((workspace.root / "postings").glob("*.md"))
    folder = workspace.root / done.folder
    assert "About Globex" in (folder / "posting.md").read_text()
    text = (folder / "questions.md").read_text()
    assert "doesn't expose a posting's application questions" in text
    assert f"<https://jobs.lever.co/globex/{LEVER_ID}/apply>" in text
    assert done.to_dict()["questions"]["status"] == "not_exposed"


def test_prepare_ashby_reads_the_posting_from_the_board(workspace, db, clock):
    app_id, _ = add_application(
        db,
        clock,
        company="Hooli",
        title="Software Engineer, Security",
        url=f"https://jobs.ashbyhq.com/hooli/{ASHBY_ID}",
        source="ashby",
        external_id=f"hooli:{ASHBY_ID}",
    )
    done = run(db, workspace, app_id, FakeClient({ASHBY_API: ASHBY_BOARD}))
    folder = workspace.root / done.folder
    assert done.files == {"posting.md": "created", "questions.md": "created"}
    assert "Ashby's public job posting API doesn't include" in (folder / "questions.md").read_text()
    assert (folder / "posting.md").read_text().startswith("# Software Engineer, Security")


def test_prepare_a_posting_on_another_site(workspace, db, clock):
    app_id, _ = add_application(
        db,
        clock,
        company="Vandelay",
        title="Data Engineer",
        url="https://vandelay.example.com/careers/data-engineer",
        source="manual",
    )
    client = FakeClient()
    done = run(db, workspace, app_id, client)
    assert client.calls == []
    assert done.files == {"posting.md": "missing", "questions.md": "created"}
    assert any("Paste the posting" in note for note in done.notes)
    text = (workspace.root / done.folder / "questions.md").read_text()
    assert "isn't on a job board the plugin reads" in text
    assert "<https://vandelay.example.com/careers/data-engineer>" in text


def test_prepare_a_manual_greenhouse_link(workspace, db, clock):
    app_id, _ = add_application(
        db,
        clock,
        company="Initech",
        title="Senior Software Engineer, Payments",
        url=GREENHOUSE["absolute_url"],
        source="manual",
    )
    done = run(db, workspace, app_id, FakeClient({GH_API: GREENHOUSE}))
    assert done.questions.status == "fetched"
    assert done.posting_from == "greenhouse job board"


def test_prepare_a_closed_posting(workspace, db, greenhouse_app):
    done = run(db, workspace, greenhouse_app, FakeClient({GH_API: NotFound(GH_API)}))
    assert done.questions.status == "closed"
    text = (workspace.root / done.folder / "questions.md").read_text()
    assert "no longer lists this posting" in text
    assert done.files["posting.md"] == "created"  # the saved copy still works


def test_a_failed_fetch_writes_no_questions_and_a_rerun_fills_them(workspace, db, greenhouse_app):
    broken = FakeClient({GH_API: FetchError(GH_API, "network error: timed out")})
    done = run(db, workspace, greenhouse_app, broken)
    assert done.questions.status == "failed"
    assert done.files["questions.md"] == "missing"
    assert any("Run prepare again later" in note for note in done.notes)
    done = run(db, workspace, greenhouse_app, FakeClient({GH_API: GREENHOUSE}))
    assert done.files == {"posting.md": "kept", "questions.md": "created"}


def test_a_failed_refresh_keeps_the_old_questions(workspace, db, greenhouse_app):
    run(db, workspace, greenhouse_app, FakeClient({GH_API: GREENHOUSE}))
    broken = FakeClient({GH_API: FetchError(GH_API, "HTTP 503")})
    done = run(db, workspace, greenhouse_app, broken, refresh=True)
    assert done.files["questions.md"] == "kept"
    assert "15 questions" in (workspace.root / done.folder / "questions.md").read_text()


def test_prepare_an_unknown_application(workspace, db):
    with pytest.raises(PrepareError, match="no application 9"):
        run(db, workspace, 9, FakeClient())


# --- The command --------------------------------------------------------------------------


def test_command_prints_json(workspace, db, greenhouse_app, monkeypatch, capsys):
    client = FakeClient({GH_API: GREENHOUSE})
    seen = []

    def fake_client(root, refresh):
        seen.append(refresh)
        return client

    monkeypatch.setattr(apply_commands, "http_client", fake_client)
    assert main(["prepare", "1", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["folder"] == "applications/1-initech-senior-software-engineer-payments"
    assert data["questions"]["count"] == 15
    assert main(["prepare", "1", "--refresh"]) == 0
    out = capsys.readouterr().out
    assert "Folder: applications/1-initech-senior-software-engineer-payments/" in out
    assert "questions.md: updated" in out or "questions.md: kept" in out
    assert "Questions: 15, 9 required." in out
    assert seen == [False, True]


def test_command_reports_an_unknown_application(workspace, monkeypatch, capsys):
    monkeypatch.setattr(apply_commands, "http_client", lambda ws, refresh: FakeClient())
    assert main(["prepare", "42"]) == 1
    assert "no application 42" in capsys.readouterr().err


def test_greenhouse_questions_in_another_shape_are_ignored():
    from jobsearch import questions

    assert questions.parse_greenhouse({"questions": 5, "compliance": 5}) == []
    assert questions.parse_greenhouse({"questions": [{"label": "Why?", "fields": 5}]}) == []
