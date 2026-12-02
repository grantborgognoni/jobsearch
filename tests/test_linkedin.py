"""LinkedIn job links to the company's own board. No network, and never LinkedIn."""

from __future__ import annotations

import json
from pathlib import Path
from typing import ClassVar
from urllib.parse import urlsplit

import pytest

from jobsearch import linkedin, tracker
from jobsearch.boards import ADAPTERS
from jobsearch.cli import main
from jobsearch.commands import common, links
from jobsearch.commands.common import open_tracker

FIXTURES = Path(__file__).parent / "fixtures"
VANDELAY_API = "https://boards-api.greenhouse.io/v1/boards/vandelay/jobs?content=true"
INITECH_API = "https://boards-api.greenhouse.io/v1/boards/initech/jobs?content=true"
SEED = [("Initech", "greenhouse", "initech"), ("Globex", "lever", "globex")]
TRACKED = [("Vandelay Industries", "greenhouse", "vandelay")]


def board(name: str) -> dict:
    path = {
        "vandelay": FIXTURES / "linkedin" / "vandelay_greenhouse.json",
        "initech": FIXTURES / "boards" / "greenhouse.json",
    }[name]
    return json.loads(path.read_text(encoding="utf-8"))


def jobs(name: str, company: str):
    return ADAPTERS["greenhouse"].parse(board(name), name, company)


# --- Reading links -------------------------------------------------------------


@pytest.mark.parametrize(
    "url",
    [
        "https://www.linkedin.com/jobs/view/4012345678/",
        "https://www.linkedin.com/jobs/view/4012345678",
        "www.linkedin.com/jobs/view/4012345678/",
        "linkedin.com/jobs/view/4012345678",
        "<https://www.linkedin.com/jobs/view/4012345678/>",
        "https://uk.linkedin.com/jobs/view/4012345678",
        "https://m.linkedin.com/jobs/view/4012345678/",
        "https://www.linkedin.com/comm/jobs/view/4012345678/?trackingId=abc%3D%3D&refId=x",
        "https://www.linkedin.com/jobs/view/4012345678/?refId=abc&trackingId=def&trk=public",
        "https://www.linkedin.com/jobs/search/?currentJobId=4012345678&keywords=engineer",
        "https://www.linkedin.com/jobs/collections/recommended/?currentJobId=4012345678",
        "https://www.linkedin.com/jobs/view/?currentJobId=4012345678",
    ],
)
def test_link_forms_give_the_job_id_and_a_clean_url(url):
    link = linkedin.parse_link(url)
    assert link.job_id == "4012345678"
    assert link.url == "https://www.linkedin.com/jobs/view/4012345678/"
    assert link.external_id == "li:4012345678"
    assert (link.title_guess, link.company_guess) == (None, None)


def test_a_slug_gives_a_title_and_company_guess():
    link = linkedin.parse_link(
        "https://www.linkedin.com/jobs/view/"
        "senior-software-engineer-payments-at-initech-4012345678?trk=public_jobs"
    )
    assert link.job_id == "4012345678"
    assert link.title_guess == "Senior Software Engineer Payments"
    assert link.company_guess == "Initech"


def test_the_last_at_splits_a_slug():
    # A guess, and sometimes a wrong one: that's why it's labeled.
    link = linkedin.parse_link(
        "https://www.linkedin.com/jobs/view/engineer-at-large-at-vandelay-industries-4012345678"
    )
    assert link.title_guess == "Engineer At Large"
    assert link.company_guess == "Vandelay Industries"


def test_a_slug_without_at_gives_only_a_title():
    link = linkedin.parse_link("https://www.linkedin.com/jobs/view/data-engineer-4012345678/")
    assert (link.title_guess, link.company_guess) == ("Data Engineer", None)


@pytest.mark.parametrize(
    ("url", "problem"),
    [
        ("https://lnkd.in/eAbCdEf", "never requests LinkedIn"),
        ("https://boards.greenhouse.io/initech/jobs/1", "isn't a LinkedIn link"),
        ("https://www.linkedin.com.example.com/jobs/view/4012345678", "isn't a LinkedIn link"),
        ("https://www.linkedin.com/in/someone", "couldn't find a job ID"),
        ("https://www.linkedin.com/jobs/view/123/", "couldn't find a job ID"),
        ("  ", "no link given"),
    ],
)
def test_links_that_cant_be_read_say_why(url, problem):
    with pytest.raises(linkedin.LinkError, match=problem):
        linkedin.parse_link(url)


# --- Companies and titles -------------------------------------------------------


def test_tracked_companies_come_before_the_seed_list():
    tracked = [("Initech, Inc.", "ashby", "initech-inc")]
    found = linkedin.find_company("initech", tracked, SEED)
    assert found == linkedin.Company("Initech, Inc.", "ashby", "initech-inc", "tracked")
    assert linkedin.find_company("Globex", tracked, SEED).source == "seed"


def test_company_names_match_however_a_slug_splits_them():
    tracked = [("Vandelay Industries", "greenhouse", "vandelay")]
    assert linkedin.find_company("vandelayindustries", tracked, []).token == "vandelay"
    assert linkedin.find_company("Vandelay", tracked, []).name == "Vandelay Industries"
    assert linkedin.find_company("Hooli", tracked, SEED) is None


def test_a_shorter_name_matches_only_one_company():
    tracked = [("Vandelay Industries", "greenhouse", "vi"), ("Vandelay Imports", "lever", "vim")]
    assert linkedin.find_company("Vandelay", tracked, []) is None
    assert linkedin.find_company("Vandelay Imports", tracked, []).token == "vim"


def test_exact_titles_win_and_close_ones_are_ranked():
    found = linkedin.rank("Sr. Software Engineer - Payments", jobs("initech", "Initech"))
    assert found[0].exact and found[0].job.title == "Senior Software Engineer, Payments"
    assert linkedin.decide(found) == (found[0], "high")


def test_two_exact_matches_are_never_picked_silently():
    found = linkedin.rank("Backend Engineer Logistics", jobs("vandelay", "Vandelay"))
    assert [c.exact for c in found[:2]] == [True, True]
    assert linkedin.decide(found) == (None, "ambiguous")


def test_a_clear_close_match_is_picked_with_medium_confidence():
    found = linkedin.rank("Senior Data Analyst", jobs("vandelay", "Vandelay"))
    best, confidence = linkedin.decide(found)
    assert confidence == "medium" and best.job.title == "Senior Data Analyst, Imports"


def test_weak_and_missing_matches_pick_nothing():
    # "Data Analyst, Exports" leads, but at two words of three it isn't sure.
    found = linkedin.rank("Data Analyst", jobs("vandelay", "Vandelay"))
    assert linkedin.decide(found) == (None, "low")
    assert linkedin.decide(linkedin.rank("Pastry Chef", jobs("vandelay", "Vandelay"))) == (
        None,
        "none",
    )


# --- Resolving ------------------------------------------------------------------


class Fetch:
    def __init__(self, error: Exception | None = None):
        self.calls = []
        self.error = error

    def __call__(self, company, keep, title):
        self.calls.append(company)
        if self.error:
            raise self.error
        return jobs(company.token, company.name)


def resolve(url, fetch=None, **options):
    options.setdefault("company", None)
    options.setdefault("title", None)
    options.setdefault("tracked", TRACKED)
    options.setdefault("seed", SEED)
    return linkedin.resolve(linkedin.parse_link(url), fetch=fetch or Fetch(), **options)


SLUG = "https://www.linkedin.com/jobs/view/senior-software-engineer-payments-at-initech-4012345678"
BARE = "https://www.linkedin.com/jobs/view/4012345678/"


def test_a_slug_alone_finds_the_role_and_says_what_was_guessed():
    result = resolve(SLUG)
    assert result.status == "matched" and result.confidence == "high"
    assert result.guessed == ("company", "title")
    assert result.match.job.url == "https://job-boards.greenhouse.io/initech/jobs/4012345"


def test_given_values_override_the_guess():
    result = resolve(SLUG, title="Machine Learning Engineer, Fraud")
    assert result.guessed == ("company",)
    assert result.match.job.title == "Machine Learning Engineer, Fraud"


@pytest.mark.parametrize(
    ("options", "status", "says"),
    [
        ({}, "need_company", "--company"),
        ({"company": "Initech"}, "need_title", "--title"),
        ({"company": "Hooli", "title": "Engineer"}, "unknown_company", "add-company"),
        ({"company": "Vandelay", "title": "Backend Engineer, Logistics"}, "ambiguous", ""),
        ({"company": "Vandelay", "title": "Pastry Chef"}, "not_found", "5 open roles"),
    ],
)
def test_each_outcome_tells_the_caller_what_to_do(options, status, says):
    result = resolve(BARE, **options)
    assert result.status == status
    assert says in result.message
    assert result.match is None


def test_ambiguous_results_list_the_candidates():
    result = resolve(BARE, company="Vandelay Industries", title="Backend Engineer, Logistics")
    places = [c.job.locations for c in result.candidates[:2]]
    assert places == [("Newark, NJ",), ("Remote - USA",)]


def test_board_errors_are_reported():
    result = resolve(BARE, Fetch(RuntimeError("HTTP 503")), company="Initech", title="X")
    assert result.status == "board_error" and "HTTP 503" in result.message


def test_the_fetch_gets_a_title_prefilter():
    seen = {}

    def fetch(company, keep, title):
        seen["keep"], seen["title"] = keep, title
        return jobs("initech", company.name)

    resolve(SLUG, fetch)
    # A board too big to list searches for the title.
    assert seen["title"] == "Senior Software Engineer Payments"
    assert seen["keep"]("Senior Software Engineer, Payments")
    assert not seen["keep"]("Legal Intern, Tax")


# --- Recording ------------------------------------------------------------------


def test_record_puts_both_postings_on_one_role(conn, tmp_path, clock):
    link = linkedin.parse_link(SLUG)
    job = resolve(SLUG).match.job
    first = linkedin.record(conn, tmp_path, link, job, clock)
    rows = conn.execute(
        "SELECT role_id, source, external_id, url FROM postings ORDER BY id"
    ).fetchall()
    assert [tuple(r) for r in rows] == [
        (first.role_id, "greenhouse", "initech:4012345", job.url),
        (first.role_id, "linkedin", "li:4012345678", link.url),
    ]
    assert first.new_role
    assert (tmp_path / first.description_path).read_text().startswith(f"# {job.title}\n")

    # Pasting the link again, or a search finding the board posting, lands on
    # the same role.
    again = linkedin.record(conn, tmp_path, link, job, clock)
    assert (again.role_id, again.new_role) == (first.role_id, False)
    found = tracker.record_posting(
        conn,
        tracker.Posting("Initech", job.title, job.url, "greenhouse", job.external_id),
        clock,
    )
    assert found.role_id == first.role_id and not found.new_posting
    assert conn.execute("SELECT count(*) FROM postings").fetchone()[0] == 2


def test_record_writes_neither_posting_when_one_fails(conn, tmp_path, clock, monkeypatch):
    link = linkedin.parse_link(SLUG)
    job = resolve(SLUG).match.job
    record_posting = tracker.record_posting

    def fail_on_linkedin(conn, posting, clock):
        if posting.source == "linkedin":
            raise tracker.TrackerError("the disk is full")
        return record_posting(conn, posting, clock)

    monkeypatch.setattr(tracker, "record_posting", fail_on_linkedin)
    with pytest.raises(tracker.TrackerError):
        linkedin.record(conn, tmp_path, link, job, clock)
    assert conn.execute("SELECT count(*) FROM postings").fetchone()[0] == 0
    assert conn.execute("SELECT count(*) FROM roles").fetchone()[0] == 0


# --- The command ----------------------------------------------------------------


class FakeHttpClient:
    """Serves board fixtures by URL and fails the test on any LinkedIn request."""

    requested: ClassVar[list[str]] = []

    def __init__(self, *args, **kwargs):
        pass

    def get_json(self, url):
        host = urlsplit(url).hostname or ""
        assert "linkedin" not in host and host != "lnkd.in", url
        FakeHttpClient.requested.append(url)
        return {VANDELAY_API: board("vandelay"), INITECH_API: board("initech")}[url]

    def post_json(self, url, payload):
        raise AssertionError(f"unexpected POST {url}")


@pytest.fixture
def offline(monkeypatch):
    FakeHttpClient.requested = []
    monkeypatch.setattr(common, "HttpClient", FakeHttpClient)
    # The fictional seed list, so no real company's board is involved.
    monkeypatch.setattr(links, "seed_companies", lambda: SEED)
    return FakeHttpClient


def run(capsys, *args):
    code = main(["from-link", *args])
    return code, capsys.readouterr()


def test_from_link_records_a_confident_match(workspace, offline, capsys):
    code, out = run(capsys, SLUG, "--json")
    assert code == 0
    data = json.loads(out.out)
    assert data["status"] == "matched" and data["confidence"] == "high"
    assert data["guessed"] == ["company", "title"]
    assert data["linkedin"]["job_id"] == "4012345678"
    assert data["url"] == "https://job-boards.greenhouse.io/initech/jobs/4012345"
    assert isinstance(data["role_id"], int) and data["new_role"] is True
    assert offline.requested == [INITECH_API]
    with open_tracker(workspace) as conn:
        sources = conn.execute("SELECT role_id, source FROM postings ORDER BY id").fetchall()
    assert [tuple(r) for r in sources] == [
        (data["role_id"], "greenhouse"),
        (data["role_id"], "linkedin"),
    ]


def test_from_link_text_says_the_guess_is_a_guess(workspace, offline, capsys):
    code, out = run(capsys, SLUG)
    assert code == 0
    assert "Guessed from the link's text" in out.out and "These are guesses" in out.out
    assert "Recorded as role" in out.out


def test_from_link_lists_candidates_without_recording(workspace, offline, capsys):
    with tracker_conn(workspace) as conn:
        tracker.set_board(conn, "Vandelay Industries", "greenhouse", "vandelay", tracker.Clock())
    code, out = run(
        capsys, BARE, "--company", "Vandelay", "--title", "Backend Engineer, Logistics", "--json"
    )
    data = json.loads(out.out)
    assert code == 0 and data["status"] == "ambiguous"
    assert len(data["candidates"]) == 2 and "role_id" not in data
    with tracker_conn(workspace) as conn:
        assert conn.execute("SELECT count(*) FROM postings").fetchone()[0] == 0


def test_from_link_points_unknown_companies_to_add_company(workspace, offline, capsys):
    code, out = run(capsys, BARE, "--company", "Hooli", "--title", "Engineer")
    assert code == 0 and "jobsearch add-company <careers url>" in out.out
    assert offline.requested == []


def test_from_link_refuses_short_links_without_requesting_them(workspace, offline, capsys):
    code, out = run(capsys, "https://lnkd.in/eAbCdEf")
    assert code == 1 and "never requests LinkedIn" in out.err
    assert offline.requested == []


def tracker_conn(workspace):
    return open_tracker(workspace)
