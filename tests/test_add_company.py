import json
import sqlite3
from typing import ClassVar

import pytest

from jobsearch.boards import detect
from jobsearch.cli import main
from jobsearch.commands import common
from jobsearch.commands.find import _name_for
from jobsearch.http import NotFound

LISTING = {"total": 1, "jobPostings": []}


class FakeBoards:
    """Board APIs that answer like HttpClient, without the network."""

    known: ClassVar[dict[str, object]] = {
        "https://api.lever.co/v0/postings/initech?mode=json&limit=1": [],
        "https://initech.wd5.myworkdayjobs.com/wday/cxs/initech/External/jobs": LISTING,
        "https://hooli.wd1.myworkdayjobs.com/wday/cxs/hooli/External/jobs": LISTING,
    }

    def __init__(self, *args, **kwargs):
        pass

    def get_json(self, url):
        if url in self.known:
            return self.known[url]
        raise NotFound(url)

    def post_json(self, url, payload):
        return self.get_json(url)

    def get(self, url):
        raise AssertionError(f"no page fetches expected, got {url}")


@pytest.fixture(autouse=True)
def fake_boards(monkeypatch):
    monkeypatch.setattr(common, "HttpClient", FakeBoards)


def add(*args, capsys):
    code = main(["add-company", *args])
    out = capsys.readouterr()
    return code, out.out, out.err


def boards(workspace):
    conn = sqlite3.connect(workspace.db_path)
    try:
        return conn.execute("SELECT name, board, board_token FROM companies ORDER BY id").fetchall()
    finally:
        conn.close()


def test_a_workday_job_link_is_confirmed_and_named_by_tenant(workspace, capsys):
    link = "https://initech.wd5.myworkdayjobs.com/en-US/External/job/Austin-TX/Engineer_R1"
    code, out, err = add(link, "--json", capsys=capsys)
    assert code == 0, err
    data = json.loads(out)
    assert (data["name"], data["token"], data["confirmed"]) == (
        "Initech",
        "initech.wd5/External",
        True,
    )


def test_workday_sites_with_the_same_name_stay_separate_companies(workspace, capsys):
    assert add("https://initech.wd5.myworkdayjobs.com/External", capsys=capsys)[0] == 0
    assert add("https://hooli.wd1.myworkdayjobs.com/External", capsys=capsys)[0] == 0
    assert boards(workspace) == [
        ("Initech", "workday", "initech.wd5/External"),
        ("Hooli", "workday", "hooli.wd1/External"),
    ]


def test_a_made_up_name_never_moves_another_companys_board(workspace, capsys):
    assert add("https://jobs.lever.co/initech", capsys=capsys)[0] == 0
    code, _, err = add("https://initech.wd5.myworkdayjobs.com/External", capsys=capsys)
    assert code == 1
    assert "Initech is already tracked with lever board 'initech'" in err
    assert "--name" in err
    assert boards(workspace) == [("Initech", "lever", "initech")]


def test_a_given_name_moves_the_company_to_its_new_board(workspace, capsys):
    assert add("https://jobs.lever.co/initech", capsys=capsys)[0] == 0
    link = "https://initech.wd5.myworkdayjobs.com/External"
    assert add(link, "--name", "Initech", capsys=capsys)[0] == 0
    assert boards(workspace) == [("Initech", "workday", "initech.wd5/External")]


def detection(board, token, company=None):
    return detect.Detection(board, token, company, None, "the URL", True)


@pytest.mark.parametrize(
    ("domain", "name"),
    [
        ("careers.initech.co.uk", "Initech"),
        ("initech.com.au", "Initech"),
        ("jobs.initech-labs.ac.nz", "Initech Labs"),
        ("initech.com", "Initech"),
    ],
)
def test_names_from_a_domain_skip_public_suffixes(domain, name):
    assert _name_for(detection("greenhouse", "initech1"), domain) == name


def test_a_domain_of_only_public_suffixes_falls_back_to_the_token():
    assert _name_for(detection("greenhouse", "initech"), "co.uk") == "Initech"


def test_lever_and_ashby_are_named_by_their_token_not_the_domain():
    assert _name_for(detection("lever", "globex"), "careers.initech.co.uk") == "Globex"
    assert _name_for(detection("ashby", "Globex Labs"), "initech.com") == "Globex Labs"


def test_the_board_s_own_name_wins():
    assert _name_for(detection("workday", "initech.wd5/External", "Initech, Inc."), None) == (
        "Initech, Inc."
    )
