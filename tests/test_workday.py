"""The Workday adapter, on fictional recorded responses. No network."""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from jobsearch import find, prefs
from jobsearch.boards import ADAPTERS, slow_hosts, workday
from jobsearch.boards.base import BoardFormatError
from jobsearch.http import BrowserCheck, FetchError, NotFound

FIXTURES = Path(__file__).parent / "fixtures" / "workday"
TOKEN = "initech.wd5/External"
API = "https://initech.wd5.myworkdayjobs.com/wday/cxs/initech/External/jobs"
DETAIL = (
    "https://initech.wd5.myworkdayjobs.com/wday/cxs/initech/External"
    "/job/Austin-TX/Senior-Software-Engineer-Payments_R10001"
)
ADAPTER = ADAPTERS["workday"]


def load(name: str):
    return json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))


class FakeClient:
    """Serves the recorded pages by offset and details by URL.

    `searches` maps a search text to its pages; the listing is `pages`.
    """

    def __init__(self, pages=None, details=None, detail_error=None, searches=None):
        self.pages = pages if pages is not None else [load("page1"), load("page2")]
        self.details = details if details is not None else {DETAIL: load("detail")}
        self.detail_error = detail_error
        self.searches = searches or {}
        self.posts: list[tuple[str, dict]] = []
        self.gets: list[str] = []

    def post_json(self, url, payload):
        self.posts.append((url, payload))
        pages = (
            self.searches.get(payload["searchText"], []) if payload["searchText"] else self.pages
        )
        index = payload["offset"] // workday.PAGE_SIZE
        return pages[index] if index < len(pages) else {"total": 0, "jobPostings": []}

    def get_json(self, url):
        self.gets.append(url)
        if self.detail_error:
            raise self.detail_error
        return self.details.get(url, {"jobPostingInfo": {"jobDescription": "<p>Details.</p>"}})


# --- The adapter's shape ----------------------------------------------------------


def test_workday_is_registered_and_paged():
    assert ADAPTERS["workday"] is ADAPTER
    assert ADAPTER.paged
    assert ADAPTER.hosts == ("*.myworkdayjobs.com",)


def test_urls_come_from_the_token():
    assert ADAPTER.api_url(TOKEN) == API
    path = "/job/Austin-TX/Senior-Software-Engineer-Payments_R10001"
    assert ADAPTER.detail_url(TOKEN, path) == DETAIL
    with pytest.raises(ValueError, match="expected tenant"):
        ADAPTER.api_url("initech")


@pytest.mark.parametrize(
    "path", ["", "/jobs", "/job/../../admin", "/job/x?y=1", "https://evil.example/job/x"]
)
def test_detail_paths_cant_leave_the_site_api(path):
    assert ADAPTER.detail_url(TOKEN, path) is None


def test_search_body_is_what_the_career_site_sends():
    assert workday.search_body(40) == {
        "appliedFacets": {},
        "limit": 20,
        "offset": 40,
        "searchText": "",
    }


# --- parse() and parse_detail() -----------------------------------------------------


def test_parse_reads_one_listing_page():
    payload = load("page1")
    original = copy.deepcopy(payload)
    jobs = ADAPTER.parse(payload, TOKEN, "Initech")
    assert payload == original
    assert ADAPTER.parse(payload, TOKEN, "Initech") == jobs
    assert len(jobs) == 20
    first = jobs[0]
    assert first.title == "Senior Software Engineer, Payments"
    assert first.external_id == f"{TOKEN}:Senior-Software-Engineer-Payments_R10001"
    assert first.url == (
        "https://initech.wd5.myworkdayjobs.com/External"
        "/job/Austin-TX/Senior-Software-Engineer-Payments_R10001"
    )
    assert first.locations == ("Austin, TX",)
    assert (first.board, first.board_token, first.company) == ("workday", TOKEN, "Initech")
    assert first.description == "" and first.posted_on is None
    # "3 Locations" is a count, not a place.
    assert by_title(jobs)["Site Reliability Engineer"].locations == ()


def test_parse_skips_malformed_postings():
    assert ADAPTER.parse({"jobPostings": [None, 3, {}]}, TOKEN, "Initech") == []


@pytest.mark.parametrize("payload", [None, {}, [], {"jobPostings": None}, [{}]])
def test_parse_refuses_a_response_in_another_format(payload):
    with pytest.raises(BoardFormatError):
        ADAPTER.parse(payload, TOKEN, "Initech")


def test_parse_skips_postings_without_a_job_path():
    payload = {"jobPostings": [{"title": "Engineer", "externalPath": "/elsewhere/1"}]}
    assert ADAPTER.parse(payload, TOKEN, "Initech") == []


def test_parse_detail_fills_in_the_posting():
    [listed] = [j for j in ADAPTER.parse(load("page1"), TOKEN, "Initech") if "Payments" in j.title]
    detail = load("detail")
    original = copy.deepcopy(detail)
    job = ADAPTER.parse_detail(detail, listed)
    assert detail == original
    assert job.external_id == listed.external_id
    assert job.locations == ("Austin, TX", "Remote - USA")
    assert job.workplace == "hybrid"
    assert job.posted_on == "2026-11-28"
    assert "200+ banks" in job.description and "<" not in job.description
    assert job.pay_text == "The base pay range for this role is $150,000 - $190,000 per year."
    assert job.extra["req_id"] == "R10001"
    assert ADAPTER.parse_detail({}, listed) == listed
    assert ADAPTER.parse_detail({"jobPostingInfo": "x"}, listed) == listed


# --- fetch() ------------------------------------------------------------------------


def by_title(jobs):
    return {job.title: job for job in jobs}


def wants_engineers(title: str) -> bool:
    return "Engineer" in title and "Intern" not in title


def test_fetch_pages_until_the_first_page_total():
    client = FakeClient()
    jobs = ADAPTER.fetch(client, TOKEN, "Initech", wants_engineers)
    assert [url for url, _ in client.posts] == [API, API]
    assert [body["offset"] for _, body in client.posts] == [0, 20]
    assert len(jobs) == 23


def test_fetch_gets_details_only_for_titles_that_pass_the_prefilter():
    client = FakeClient()
    jobs = by_title(ADAPTER.fetch(client, TOKEN, "Initech", wants_engineers))
    wanted = ["Senior Software Engineer, Payments", "Data Engineer", "Site Reliability Engineer"]
    assert len(client.gets) == len(wanted)
    assert client.gets[0] == DETAIL
    assert jobs["Senior Software Engineer, Payments"].pay_text
    assert jobs["Data Engineer"].description == "Details."
    assert jobs["Software Engineer Intern"].description == ""
    assert jobs["Warehouse Associate 1"].description == ""


def test_fetch_without_a_prefilter_details_every_job_up_to_the_cap(monkeypatch):
    monkeypatch.setattr(workday, "MAX_DETAILS", 5)
    client = FakeClient()
    jobs = ADAPTER.fetch(client, TOKEN, "Initech")
    assert len(client.gets) == 5
    capped = [job for job in jobs if job.extra.get("detail_error")]
    assert len(capped) == 23 - 5
    assert "5 detail requests" in capped[0].extra["detail_error"]


def test_a_short_page_ends_the_listing_even_without_a_total():
    page = load("page2")
    client = FakeClient(pages=[page])
    jobs = ADAPTER.fetch(client, TOKEN, "Initech", lambda title: False)
    assert len(client.posts) == 1 and len(jobs) == 3


def capped_listing():
    page = load("page1")
    page["total"] = workday.LISTING_CAP
    return page


def full_page(title, prefix):
    return {
        "jobPostings": [
            {"title": title, "externalPath": f"/job/Austin-TX/{prefix}_R{n}", "locationsText": "X"}
            for n in range(workday.PAGE_SIZE)
        ]
    }


def test_a_listing_at_the_cap_is_searched_by_title():
    client = FakeClient(
        pages=[capped_listing()],
        searches={"Data Engineer": [load("page2")], "Site Reliability": [load("page1")]},
    )
    jobs = ADAPTER.fetch(
        client, TOKEN, "Initech", lambda t: False, queries=["Data Engineer", "=Site Reliability"]
    )
    searched = [body["searchText"] for _, body in client.posts]
    assert searched == ["", "Data Engineer", "Site Reliability"]
    assert len(jobs) == 23  # both searches' jobs, each once


def test_a_search_stops_after_a_page_with_no_wanted_titles():
    pages = [
        full_page("Data Engineer", "a"),
        full_page("Barista", "b"),
        full_page("Data Engineer", "c"),
    ]
    client = FakeClient(pages=[capped_listing()], searches={"Data Engineer": pages})
    ADAPTER.fetch(
        client, TOKEN, "Initech", lambda t: t == "Data Engineer", queries=["Data Engineer"]
    )
    offsets = [body["offset"] for _, body in client.posts if body["searchText"]]
    assert offsets == [0, workday.PAGE_SIZE]


def test_a_listing_under_the_cap_is_read_whole_without_searching():
    client = FakeClient()
    ADAPTER.fetch(client, TOKEN, "Initech", lambda t: False, queries=["Data Engineer"])
    assert {body["searchText"] for _, body in client.posts} == {""}


def test_workday_is_paced_across_all_its_employers():
    assert slow_hosts() == {"myworkdayjobs.com": ADAPTER.request_interval}
    assert ADAPTER.request_interval >= 10


def test_a_posting_seen_on_two_pages_is_kept_once():
    first, second = load("page1"), load("page2")
    second["jobPostings"].insert(0, first["jobPostings"][-1])
    client = FakeClient(pages=[first, second])
    jobs = ADAPTER.fetch(client, TOKEN, "Initech", lambda title: False)
    assert len(jobs) == 23
    assert len({job.external_id for job in jobs}) == 23


def test_a_failed_detail_stops_further_detail_requests():
    client = FakeClient(detail_error=FetchError(DETAIL, "HTTP 429"))
    jobs = ADAPTER.fetch(client, TOKEN, "Initech", wants_engineers)
    assert len(client.gets) == 1
    failed = [job for job in jobs if job.extra.get("detail_error")]
    assert [job.title for job in failed] == [
        "Senior Software Engineer, Payments",
        "Data Engineer",
        "Site Reliability Engineer",
    ]
    assert all("HTTP 429" in job.extra["detail_error"] for job in failed)


def test_a_removed_posting_loses_only_its_own_details():
    class Gone(FakeClient):
        def get_json(self, url):
            if url == DETAIL:
                self.gets.append(url)
                raise NotFound(url)
            return super().get_json(url)

    client = Gone()
    jobs = ADAPTER.fetch(client, TOKEN, "Initech", wants_engineers)
    # Every wanted job's details were still requested.
    assert len(client.gets) == sum(wants_engineers(job.title) for job in jobs)
    assert [job.title for job in jobs if job.extra.get("detail_error")] == [
        "Senior Software Engineer, Payments"
    ]


def test_a_failed_listing_page_raises():
    class Broken(FakeClient):
        def post_json(self, url, payload):
            if payload["offset"]:
                raise FetchError(url, "HTTP 503")
            return super().post_json(url, payload)

    with pytest.raises(FetchError):
        ADAPTER.fetch(Broken(), TOKEN, "Initech", wants_engineers)


# --- In a search -------------------------------------------------------------------

TRACKED = [("Initech", "workday", TOKEN), ("Globex", "lever", "globex")]


def search_prefs(**search):
    return prefs.from_dict(
        {
            "search": {
                "titles": ["Software Engineer"],
                "exclude_title_words": ["Intern"],
                **search,
            },
            "location": {"country": "US", "remote": "country", "metros": ["Austin"]},
            "companies": {"use_seed_list": False, "targets": ["Initech"]},
        }
    )


def test_workday_companies_are_searched_like_any_other():
    ordered, unknown = find.sources(search_prefs(), TRACKED, [], ())
    assert [s.board for s in ordered] == ["workday", "lever"]
    assert unknown == []


class FindClient(FakeClient):
    def fetch_many(self, urls):
        assert list(urls) == []  # the Lever company isn't tracked in these tests
        return []


def test_find_searches_workday_with_the_title_prefilter(conn, tmp_path, clock):
    client = FindClient()
    wanted = search_prefs()
    report = find.find(conn, tmp_path, wanted, client, TRACKED[:1], clock, only=["Initech"])
    assert report.searched == 1 and report.jobs_seen == 23
    titles = [item.title for item in report.shortlist]
    assert titles == ["Senior Software Engineer, Payments"]
    # Only titles that could match, and aren't excluded, cost a detail request.
    assert client.gets == [DETAIL]
    assert report.errors == [] and report.closed == 0


def test_find_searches_a_capped_workday_listing_by_the_users_titles(conn, tmp_path, clock):
    client = FindClient(pages=[capped_listing()])
    find.find(conn, tmp_path, search_prefs(), client, TRACKED[:1], clock, only=["Initech"])
    assert {body["searchText"] for _, body in client.posts} == {"", "Software Engineer"}


def test_find_reports_workday_problems(conn, tmp_path, clock):
    wanted = search_prefs()

    class Missing(FindClient):
        def post_json(self, url, payload):
            raise NotFound(url)

    report = find.find(conn, tmp_path, wanted, Missing(), TRACKED[:1], clock, only=["Initech"])
    assert "no workday board named" in report.errors[0]

    blocked = FindClient(detail_error=FetchError(DETAIL, "HTTP 429"))
    report = find.find(conn, tmp_path, wanted, blocked, TRACKED[:1], clock, only=["Initech"])
    assert "couldn't fetch details for 1 matching roles" in report.errors[0]
    assert [item.title for item in report.shortlist] == ["Senior Software Engineer, Payments"]


SAME_BOARD = [
    ("Initech", "workday", TOKEN),
    ("Initrode", "workday", "initrode.wd1/Careers"),
    ("Umbrella", "workday", "umbrella.wd3/Jobs"),
]
EMPLOYERS = [name for name, _, _ in SAME_BOARD]


def test_a_bot_check_stops_the_board_for_the_rest_of_the_search(conn, tmp_path, clock):
    class Checked(FindClient):
        def post_json(self, url, payload):
            self.posts.append((url, payload))
            raise BrowserCheck(url, 429, "HTTP 429: the site asked for a browser check")

    client = Checked()
    report = find.find(conn, tmp_path, search_prefs(), client, SAME_BOARD, clock, only=EMPLOYERS)
    assert len(client.posts) == 1
    assert "browser check" in report.errors[0]
    assert "these weren't searched: Initrode, Umbrella." in report.errors[1]


def test_a_bot_check_on_details_stops_the_board_too(conn, tmp_path, clock):
    check = BrowserCheck(DETAIL, 429, "HTTP 429: the site asked for a browser check")
    client = FindClient(detail_error=check)
    report = find.find(conn, tmp_path, search_prefs(), client, SAME_BOARD, clock, only=EMPLOYERS)
    assert {url for url, _ in client.posts} == {API}
    assert "these weren't searched: Initrode, Umbrella." in report.errors[-1]


def test_a_missing_workday_site_doesnt_stop_its_other_employers(conn, tmp_path, clock):
    class MissingInitech(FindClient):
        def post_json(self, url, payload):
            if url == API:
                raise NotFound(url)
            return super().post_json(url, payload)

    client = MissingInitech()
    report = find.find(conn, tmp_path, search_prefs(), client, SAME_BOARD, clock, only=EMPLOYERS)
    assert len(report.errors) == 1 and "no workday board named" in report.errors[0]
    assert report.jobs_seen == 2 * 23
