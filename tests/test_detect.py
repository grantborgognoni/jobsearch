from pathlib import Path

import pytest

from jobsearch.boards import detect, workday
from jobsearch.boards.detect import Candidate
from jobsearch.http import FetchError, NotFound

FIXTURES = Path(__file__).parent / "fixtures" / "detect"
CAREERS = "https://www.initech.example/careers"
GREENHOUSE_API = "https://boards-api.greenhouse.io/v1/boards/initech"
LEVER_API = "https://api.lever.co/v0/postings/initech?mode=json&limit=1"
ASHBY_API = "https://api.ashbyhq.com/posting-api/job-board/initech"
WORKDAY_API = "https://initech.wd5.myworkdayjobs.com/wday/cxs/initech/External/jobs"


def page(name: str) -> str:
    return (FIXTURES / name).read_text()


class Fetcher:
    """Fake fetch functions. Unknown URLs raise like a 404, and calls are logged."""

    def __init__(self, pages=None, api=None, fail=()):
        self.pages = pages or {}
        self.api = api or {}
        self.fail = set(fail)
        self.calls: list[str] = []
        self.posted: list[object] = []

    def text(self, url):
        self.calls.append(url)
        if url in self.fail:
            raise FetchError(url, "connection reset")
        if url not in self.pages:
            raise NotFound(url)
        return self.pages[url]

    def json(self, url):
        self.calls.append(url)
        if url in self.fail:
            raise FetchError(url, "connection reset")
        if url not in self.api:
            raise NotFound(url)
        return self.api[url]

    def post(self, url, body):
        self.posted.append(body)
        return self.json(url)

    def run(self, url):
        return detect.detect(url, self.text, self.json, self.post)


# --- URLs ----------------------------------------------------------------------


@pytest.mark.parametrize(
    "url",
    [
        "https://boards.greenhouse.io/initech",
        "https://boards.greenhouse.io/initech/",
        "https://job-boards.greenhouse.io/initech",
        "https://boards.greenhouse.io/initech/jobs/4012345",
        "https://job-boards.greenhouse.io/initech/jobs/4012345?gh_src=abc",
        "https://boards.greenhouse.io/embed/job_board?for=initech",
        "https://boards.greenhouse.io/embed/job_board/js?for=initech",
        "https://boards.greenhouse.io/embed/job_app?for=initech&token=4012345",
        "https://boards-api.greenhouse.io/v1/boards/initech/jobs",
        "http://boards.greenhouse.io/initech",
        "//boards.greenhouse.io/initech",
    ],
)
def test_greenhouse_urls(url):
    found = detect.from_url(url)
    assert found is not None
    assert (found.board, found.token, found.region) == ("greenhouse", "initech", None)


def test_greenhouse_embed_urls_count_as_embeds():
    assert detect.from_url(
        "https://boards.greenhouse.io/embed/job_board?for=initech"
    ).confidence == (detect.EMBED)
    assert detect.from_url("https://boards.greenhouse.io/initech").confidence == detect.LINK


@pytest.mark.parametrize(
    "url",
    [
        "https://jobs.lever.co/initech",
        "https://jobs.lever.co/initech/1f2e3d4c-0000-4000-8000-00000000a001",
        "https://jobs.lever.co/initech/1f2e3d4c-0000-4000-8000-00000000a001/apply",
        "https://api.lever.co/v0/postings/initech?mode=json",
    ],
)
def test_lever_urls(url):
    found = detect.from_url(url)
    assert (found.board, found.token, found.region) == ("lever", "initech", None)


def test_lever_eu_is_flagged():
    found = detect.from_url("https://jobs.eu.lever.co/initech/1f2e3d4c-0000-4000-8000-00000000a001")
    assert (found.board, found.token, found.region) == ("lever", "initech", "eu")
    assert detect.api_url(found) == "https://api.eu.lever.co/v0/postings/initech?mode=json&limit=1"


@pytest.mark.parametrize(
    "url",
    [
        "https://jobs.ashbyhq.com/initech",
        "https://jobs.ashbyhq.com/initech/7b6a5c4d-0000-4000-8000-00000000b001",
        "https://jobs.ashbyhq.com/initech/7b6a5c4d-0000-4000-8000-00000000b001/application",
        "https://jobs.ashbyhq.com/initech/embed?version=2",
        "https://api.ashbyhq.com/posting-api/job-board/initech",
    ],
)
def test_ashby_urls(url):
    found = detect.from_url(url)
    assert (found.board, found.token) == ("ashby", "initech")


def test_ashby_tokens_may_have_spaces():
    found = detect.from_url("https://jobs.ashbyhq.com/Initech%20Labs")
    assert found.token == "Initech Labs"
    assert detect.api_url(found).endswith("/job-board/Initech%20Labs")


@pytest.mark.parametrize(
    "url",
    [
        "https://initech.wd5.myworkdayjobs.com/External",
        "https://initech.wd5.myworkdayjobs.com/en-US/External",
        "https://initech.wd5.myworkdayjobs.com/en-US/External/job/Austin-TX/Engineer_R1234",
        "https://initech.wd5.myworkdayjobs.com/External/job/Austin-TX/Engineer_R1234",
        "https://initech.wd5.myworkdayjobs.com/wday/cxs/initech/External/jobs",
    ],
)
def test_workday_urls_are_detected(url):
    found = detect.from_url(url)
    assert (found.board, found.token) == ("workday", "initech.wd5/External")
    assert detect.workday_parts(found.token) == (
        "initech.wd5.myworkdayjobs.com",
        "initech",
        "External",
    )


def test_workday_parts_rejects_other_tokens():
    with pytest.raises(ValueError, match=r"tenant\.wdN/site"):
        detect.workday_parts("initech")


@pytest.mark.parametrize(
    "url",
    [
        "https://www.initech.example/careers",
        "https://www.greenhouse.io/careers",
        "https://boards.greenhouse.io/",
        "https://boards.greenhouse.io/embed/job_board",
        "https://jobs.lever.co/",
        "https://jobs.ashbyhq.com",
        "https://initech.wd5.myworkdayjobs.com/",
        "https://initech.wd5.myworkdayjobs.com/en-US",
        "not a url",
    ],
)
def test_urls_that_name_no_board(url):
    assert detect.from_url(url) is None


# --- Pages -----------------------------------------------------------------------


def boards(candidates):
    return [(c.board, c.token) for c in candidates]


def test_greenhouse_embed_script():
    found = detect.from_html(page("greenhouse_embed.html"), CAREERS)
    assert boards(found)[0] == ("greenhouse", "initech")
    assert found[0].evidence == "Greenhouse embed script"
    assert found[0].confidence == detect.EMBED
    # The gh_jid domain guess names the same board, so it merges into the embed.
    assert len(found) == 1


def test_greenhouse_iframe():
    found = detect.from_html(page("greenhouse_iframe.html"), "https://initech.example/jobs")
    assert boards(found) == [("greenhouse", "initech")]
    assert found[0].evidence == "Greenhouse iframe"


def test_gh_jid_links_without_a_token_guess_from_the_domain():
    found = detect.from_html(page("gh_jid_only.html"), CAREERS)
    assert boards(found) == [("greenhouse", "initech")]
    assert found[0].confidence == detect.DOMAIN_GUESS
    assert "guessed from the domain" in found[0].evidence


def test_lever_links():
    found = detect.from_html(page("lever_links.html"), CAREERS)
    assert boards(found) == [("lever", "initech")]
    assert found[0].evidence == "link to a Lever board"


def test_lever_embed_settings():
    found = detect.from_html(page("lever_embed.html"), CAREERS)
    assert boards(found) == [("lever", "initech")]
    assert found[0].evidence == "Lever embed settings"


def test_ashby_embed_script():
    found = detect.from_html(page("ashby_embed.html"), CAREERS)
    assert boards(found) == [("ashby", "initech")]
    assert found[0].evidence == "Ashby embed script"


def test_ashby_iframe_and_settings_agree():
    found = detect.from_html(page("ashby_iframe.html"), CAREERS)
    assert boards(found) == [("ashby", "Initech Labs")]
    assert found[0].confidence == detect.EMBED


def test_embed_outranks_stray_links():
    found = detect.from_html(page("mixed.html"), CAREERS)
    assert boards(found) == [
        ("greenhouse", "initech"),
        ("lever", "initech-legacy"),
        ("ashby", "initrode"),
    ]


def test_page_without_a_board():
    assert detect.from_html(page("no_board.html"), CAREERS) == []


def test_rank_prefers_confidence_then_repeats_then_order():
    def candidate(token, confidence):
        return Candidate("lever", token, "test", confidence)

    ranked = detect.rank(
        [
            candidate("first", detect.LINK),
            candidate("second", detect.LINK),
            candidate("second", detect.MENTION),
            candidate("embedded", detect.MENTION),
            candidate("embedded", detect.EMBED),
        ]
    )
    assert [c.token for c in ranked] == ["embedded", "second", "first"]


def test_careers_links_stay_on_the_site():
    links = detect.careers_links(page("homepage.html"), "https://initech.example/")
    assert links == ["https://initech.example/company/careers/"]


# --- Confirming --------------------------------------------------------------------


def greenhouse(token="initech"):
    return detect.from_url(f"https://boards.greenhouse.io/{token}")


def test_confirm_greenhouse_reads_the_company_name():
    fetch = Fetcher(api={GREENHOUSE_API: {"name": "Initech", "content": ""}})
    result = detect.confirm(greenhouse(), fetch.json, fetch.post)
    assert (result.status, result.company) == ("confirmed", "Initech")


def test_confirm_lever_and_ashby_have_no_name():
    fetch = Fetcher(api={LEVER_API: [], ASHBY_API: {"jobs": [], "apiVersion": "1"}})
    lever = detect.from_url("https://jobs.lever.co/initech")
    ashby = detect.from_url("https://jobs.ashbyhq.com/initech")
    lever, ashby = (detect.confirm(c, fetch.json, fetch.post) for c in (lever, ashby))
    assert (lever.status, lever.company) == ("confirmed", None)
    assert (ashby.status, ashby.company) == ("confirmed", None)


def test_confirm_reports_a_missing_board():
    fetch = Fetcher()
    result = detect.confirm(greenhouse("initrode"), fetch.json, fetch.post)
    assert result.status == "missing"


def test_confirm_treats_other_failures_as_unknown():
    fetch = Fetcher(fail=[GREENHOUSE_API])
    result = detect.confirm(greenhouse(), fetch.json, fetch.post)
    assert result.status == "unknown"
    assert "connection reset" in result.note


def test_confirm_rejects_an_unexpected_answer():
    fetch = Fetcher(api={GREENHOUSE_API: ["not", "a", "board"]})
    result = detect.confirm(greenhouse(), fetch.json, fetch.post)
    assert result.status == "unknown"


def test_confirm_workday_posts_for_the_first_page_of_its_listing():
    site = detect.from_url("https://initech.wd5.myworkdayjobs.com/External")
    fetch = Fetcher(api={WORKDAY_API: {"total": 3, "jobPostings": []}})
    assert detect.confirm(site, fetch.json, fetch.post).status == "confirmed"
    assert fetch.calls == [WORKDAY_API]
    assert fetch.posted == [workday.search_body(0)]


def test_confirm_reports_a_missing_workday_site():
    site = detect.from_url("https://initech.wd5.myworkdayjobs.com/Gone")
    fetch = Fetcher()
    assert detect.confirm(site, fetch.json, fetch.post).status == "missing"


# --- The whole search ----------------------------------------------------------------


def test_job_link_is_read_without_fetching_the_page():
    fetch = Fetcher(api={GREENHOUSE_API: {"name": "Initech", "content": ""}})
    result = fetch.run("https://job-boards.greenhouse.io/initech/jobs/4012345")
    assert result.found and result.confirmed
    assert (result.board, result.token, result.company) == ("greenhouse", "initech", "Initech")
    assert result.found_by == "the URL"
    assert result.careers_url is None
    assert fetch.calls == [GREENHOUSE_API]


def test_careers_page_with_an_embed():
    fetch = Fetcher(
        pages={CAREERS: page("greenhouse_embed.html")},
        api={GREENHOUSE_API: {"name": "Initech", "content": ""}},
    )
    result = fetch.run(CAREERS)
    assert (result.board, result.token, result.company) == ("greenhouse", "initech", "Initech")
    assert result.confirmed
    assert result.careers_url == CAREERS
    assert result.found_by == f"Greenhouse embed script on {CAREERS}"


def test_scheme_is_added_when_missing():
    fetch = Fetcher(
        pages={"https://initech.example/jobs": page("ashby_embed.html")},
        api={ASHBY_API: {"jobs": []}},
    )
    result = fetch.run("initech.example/jobs")
    assert (result.board, result.token, result.confirmed) == ("ashby", "initech", True)
    assert result.company is None


def test_follows_one_careers_link():
    home = "https://initech.example/"
    careers = "https://initech.example/company/careers/"
    fetch = Fetcher(
        pages={home: page("homepage.html"), careers: page("lever_links.html")},
        api={LEVER_API: [{"id": "a001"}]},
    )
    result = fetch.run(home)
    assert (result.board, result.token, result.confirmed) == ("lever", "initech", True)
    assert result.careers_url == careers
    assert result.found_by == f"link to a Lever board on {careers}"


def test_does_not_follow_links_further_than_one_level():
    home = "https://initech.example/"
    careers = "https://initech.example/company/careers/"
    # The careers page only links to another careers page, which isn't fetched.
    fetch = Fetcher(
        pages={
            home: page("homepage.html"),
            careers: '<a href="/company/careers/openings">Open positions</a>',
            "https://initech.example/company/careers/openings": page("lever_links.html"),
        },
        api={LEVER_API: []},
    )
    result = fetch.run(home)
    assert not result.found
    assert "https://initech.example/company/careers/openings" not in fetch.calls


def test_falls_back_to_the_next_candidate_when_the_first_is_missing():
    lever_legacy = "https://api.lever.co/v0/postings/initech-legacy?mode=json&limit=1"
    fetch = Fetcher(pages={CAREERS: page("mixed.html")}, api={lever_legacy: []})
    result = fetch.run(CAREERS)
    assert (result.board, result.token, result.confirmed) == ("lever", "initech-legacy", True)
    assert any("greenhouse 'initech'" in step and "not found" in step for step in result.tried)


def test_domain_guess_is_used_when_the_api_agrees():
    fetch = Fetcher(
        pages={CAREERS: page("gh_jid_only.html")},
        api={GREENHOUSE_API: {"name": "Initech", "content": ""}},
    )
    result = fetch.run(CAREERS)
    assert (result.board, result.token, result.confirmed) == ("greenhouse", "initech", True)
    assert "guessed from the domain" in result.found_by


def test_domain_guess_is_never_returned_unconfirmed():
    fetch = Fetcher(pages={CAREERS: page("gh_jid_only.html")}, fail=[GREENHOUSE_API])
    result = fetch.run(CAREERS)
    assert not result.found
    assert not result.confirmed


def test_unreachable_api_returns_the_best_candidate_unconfirmed():
    fetch = Fetcher(pages={CAREERS: page("lever_embed.html")}, fail=[LEVER_API])
    result = fetch.run(CAREERS)
    assert (result.board, result.token) == ("lever", "initech")
    assert not result.confirmed
    assert any("could not confirm" in step for step in result.tried)


def test_a_workday_job_link_is_confirmed():
    fetch = Fetcher(api={WORKDAY_API: {"total": 3, "jobPostings": []}})
    result = fetch.run("https://initech.wd5.myworkdayjobs.com/en-US/External/job/X_R1")
    assert (result.token, result.confirmed) == ("initech.wd5/External", True)


def test_an_unreachable_workday_site_is_returned_unconfirmed():
    fetch = Fetcher(fail=[WORKDAY_API])
    result = fetch.run("https://initech.wd5.myworkdayjobs.com/en-US/External/job/X_R1")
    assert (result.token, result.confirmed) == ("initech.wd5/External", False)


def test_lever_eu_is_confirmed_on_the_eu_api():
    eu_api = "https://api.eu.lever.co/v0/postings/initech?mode=json&limit=1"
    fetch = Fetcher(api={eu_api: []})
    result = fetch.run("https://jobs.eu.lever.co/initech")
    assert (result.board, result.region, result.confirmed) == ("lever", "eu", True)
    assert fetch.calls == [eu_api]


def test_missing_board_from_a_url_is_not_returned():
    result = Fetcher().run("https://boards.greenhouse.io/initrode")
    assert not result.found
    assert result.candidates[0].token == "initrode"
    assert any("not found" in step for step in result.tried)


def test_nothing_found_says_what_was_tried():
    fetch = Fetcher(pages={CAREERS: page("no_board.html")})
    result = fetch.run(CAREERS)
    assert not result.found
    assert result.tried == (
        "read the URL: not a known job board's address",
        f"scanned {CAREERS}: no job board found",
        "found no careers or jobs link to follow",
    )


def test_page_that_cannot_be_fetched_says_so():
    result = Fetcher(fail=[CAREERS]).run(CAREERS)
    assert not result.found
    assert result.tried[-1] == f"fetch {CAREERS}: failed: {CAREERS}: connection reset"
