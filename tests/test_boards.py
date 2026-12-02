"""Job board adapters, tested against recorded responses rewritten as fictional companies.

The contract test runs over every registered adapter, so a new board is covered
by adding `tests/fixtures/boards/<board>.json`.
"""

from __future__ import annotations

import copy
import json
import re
from datetime import date
from pathlib import Path
from urllib.parse import urlsplit

import pytest

from jobsearch.boards import ADAPTERS
from jobsearch.boards.base import BoardFormatError, Job
from jobsearch.boards.text import (
    epoch_ms_day,
    html_to_text,
    iso_day,
    make_pay,
    pay_lines,
    split_locations,
)
from jobsearch.pay import PERIODS, Pay

FIXTURES = Path(__file__).parent / "fixtures" / "boards"
TAG = re.compile(r"<[A-Za-z/!][^>]*>")
ENTITY = re.compile(r"&(?:[A-Za-z]+|#\d+|#x[0-9A-Fa-f]+);")


def load(board: str):
    return json.loads((FIXTURES / f"{board}.json").read_text(encoding="utf-8"))


def parse(board: str, token: str, company: str) -> list[Job]:
    return ADAPTERS[board].parse(load(board), token, company)


def by_title(jobs: list[Job]) -> dict[str, Job]:
    return {job.title: job for job in jobs}


# Boards whose one API response holds every job in full. Paged boards, such as
# Workday, need several requests and have their own tests in test_workday.py.
WHOLE = sorted(name for name, adapter in ADAPTERS.items() if not adapter.paged)


# The contract every adapter meets ------------------------------------------------


def test_the_three_public_boards_are_registered():
    assert {"greenhouse", "lever", "ashby"} <= set(ADAPTERS)
    for name, adapter in ADAPTERS.items():
        assert adapter.name == name


@pytest.mark.parametrize("board", WHOLE)
def test_adapter_contract(board):
    adapter = ADAPTERS[board]
    path = FIXTURES / f"{board}.json"
    assert path.exists(), f"add a recorded, anonymized response at {path}"
    payload = load(board)
    original = copy.deepcopy(payload)

    jobs = adapter.parse(payload, "testco", "TestCo")

    assert jobs, "the fixture should hold jobs"
    assert payload == original, "parse() must not change its input"
    assert adapter.parse(payload, "testco", "TestCo") == jobs, "parse() must be repeatable"
    ids = [job.external_id for job in jobs]
    assert len(set(ids)) == len(ids)
    for job in jobs:
        assert isinstance(job, Job)
        assert (job.board, job.board_token, job.company) == (board, "testco", "TestCo")
        assert job.external_id.startswith("testco:") and len(job.external_id) > len("testco:")
        assert isinstance(job.title, str) and job.title == job.title.strip() and job.title
        url = urlsplit(job.url)
        assert url.scheme == "https" and url.netloc, job.url
        assert isinstance(job.locations, tuple)
        assert all(isinstance(loc, str) and loc and loc == loc.strip() for loc in job.locations)
        assert job.workplace in (None, "remote", "hybrid", "onsite")
        assert isinstance(job.description, str) and job.description
        assert not TAG.search(job.description), TAG.search(job.description)
        assert not ENTITY.search(job.description), ENTITY.search(job.description)
        assert isinstance(job.pay, tuple)
        for pay in job.pay:
            assert isinstance(pay, Pay)
            assert isinstance(pay.min, int | float) and not isinstance(pay.min, bool)
            assert isinstance(pay.max, int | float) and not isinstance(pay.max, bool)
            assert 0 < pay.min <= pay.max
            assert re.fullmatch(r"[A-Z]{3}", pay.currency)
            assert pay.period in PERIODS
            assert isinstance(pay.ote, bool)
        assert isinstance(job.pay_text, str)
        description_lines = set(job.description.splitlines())
        assert all(line in description_lines for line in job.pay_text.splitlines() if line)
        assert job.department is None or (isinstance(job.department, str) and job.department)
        if job.posted_on is not None:
            assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", job.posted_on)
            date.fromisoformat(job.posted_on)


# Where each board's response holds its postings: under a key, or the whole response.
LISTING_KEY = {"greenhouse": "jobs", "ashby": "jobs", "lever": None, "workday": "jobPostings"}


@pytest.mark.parametrize("board", sorted(ADAPTERS))
@pytest.mark.parametrize("items", [[], [None, 3, {}, {"id": None}]])
def test_adapters_skip_malformed_postings(board, items):
    key = LISTING_KEY[board]
    payload = items if key is None else {key: items}
    assert ADAPTERS[board].parse(payload, "testco", "TestCo") == []


@pytest.mark.parametrize("board", sorted(ADAPTERS))
@pytest.mark.parametrize(
    "payload", [None, "<html>", {"message": "Too many requests"}, {"jobs": None, "jobPostings": 3}]
)
def test_a_response_in_another_format_is_an_error_not_an_empty_listing(board, payload):
    with pytest.raises(BoardFormatError):
        ADAPTERS[board].parse(payload, "testco", "TestCo")


@pytest.mark.parametrize("board", WHOLE)
def test_api_url_is_https_on_a_declared_host(board):
    adapter = ADAPTERS[board]
    url = urlsplit(adapter.api_url("initech"))
    assert url.scheme == "https"
    assert url.hostname in adapter.hosts
    assert "initech" in url.path
    # A token can't escape its path segment.
    assert "/../" not in adapter.api_url("../admin")


def test_fetch_gets_the_api_url_and_parses_it():
    class Client:
        def __init__(self):
            self.urls = []

        def get_json(self, url):
            self.urls.append(url)
            return load("greenhouse")

    client = Client()
    jobs = ADAPTERS["greenhouse"].fetch(client, "initech", "Initech")
    assert client.urls == ["https://boards-api.greenhouse.io/v1/boards/initech/jobs?content=true"]
    assert len(jobs) == 5


# Greenhouse -----------------------------------------------------------------------


@pytest.fixture
def greenhouse():
    return by_title(parse("greenhouse", "initech", "Initech"))


def test_greenhouse_unescapes_double_escaped_html(greenhouse):
    job = greenhouse["Senior Software Engineer, Payments"]
    assert job.external_id == "initech:4012345"
    assert job.url == "https://job-boards.greenhouse.io/initech/jobs/4012345"
    assert "settle & reconcile" in job.description
    assert '"submitted" to "cleared"' in job.description
    assert "- Keep p99 latency on the ledger API < 50 ms." in job.description.splitlines()
    assert "accommodations@example.com" in job.description


def test_greenhouse_splits_several_locations(greenhouse):
    job = greenhouse["Senior Software Engineer, Payments"]
    assert job.locations == ("New York, NY", "San Francisco, CA")
    assert greenhouse["Machine Learning Engineer, Fraud"].locations == ("Remote - USA",)


def test_greenhouse_has_no_structured_pay_or_workplace(greenhouse):
    assert all(job.pay == () and job.workplace is None for job in greenhouse.values())


def test_greenhouse_pay_text_keeps_the_range_and_its_label(greenhouse):
    payments = greenhouse["Senior Software Engineer, Payments"]
    assert payments.pay_text == "Pay Range\n$168,000\u2014$203,000 USD"
    # Funding isn't pay.
    assert "$50M" not in payments.pay_text
    assert greenhouse["Legal Intern, Tax"].pay_text == "Currency: USD Pay rate: $48.00 per hour"
    assert greenhouse["Engineering Manager, Platform"].pay_text == (
        "UK Annual Pay Range\n\u00a3120,000\u2014\u00a3150,000 GBP"
    )
    assert greenhouse["Machine Learning Engineer, Fraud"].pay_text == (
        "The base salary range for this role is $162,000 to $186,000 per year."
    )
    assert greenhouse["Support Operations Lead"].pay_text == ""


def test_greenhouse_dates_and_departments(greenhouse):
    payments = greenhouse["Senior Software Engineer, Payments"]
    assert payments.posted_on == "2026-11-12"  # first_published, as posted locally
    assert payments.department == "Research & Development"
    # No first_published: fall back to updated_at.
    assert greenhouse["Machine Learning Engineer, Fraud"].posted_on == "2026-10-20"


# Lever ----------------------------------------------------------------------------


@pytest.fixture
def lever():
    return by_title(parse("lever", "globex", "Globex"))


def test_lever_locations_workplace_and_ids(lever):
    job = lever["Machine Learning Engineer - Perception"]
    assert job.external_id == "globex:3f1c2a9e-8b4d-4e6f-9a01-2b3c4d5e6f70"
    assert job.locations == ("Austin, TX", "Boston, MA", "Seattle, WA", "Denver, CO")
    assert job.workplace == "hybrid"
    assert lever["Warehouse Associate"].workplace == "onsite"
    assert lever["Developer Advocate"].workplace == "remote"
    assert job.department == "Software"
    assert job.posted_on == "2026-10-21"  # createdAt 1792604051949 ms, in UTC


def test_lever_structured_pay_keeps_currency_and_period(lever):
    assert lever["Machine Learning Engineer - Perception"].pay == (
        Pay(254000, 305000, "USD", "year"),
    )
    assert lever["Warehouse Associate"].pay == (Pay(30.25, 45.75, "USD", "hour"),)
    assert lever["Staff Mechanical Engineer, Grippers"].pay == (Pay(111000, 153000, "GBP", "year"),)


def test_lever_reports_pay_as_posted_even_when_the_period_looks_wrong(lever):
    # The employer posted a yearly-sized range as weekly. The adapter reports what
    # was posted; jobsearch.pay sets implausible ranges aside.
    assert lever["Staff Software Engineer - GPU Runtime"].pay == (
        Pay(145000, 161000, "USD", "week"),
    )


def test_lever_description_has_lists_pay_notes_and_closing(lever):
    lines = lever["Machine Learning Engineer - Perception"].description.splitlines()
    assert "In this role, you will..." in lines
    assert "- Profile inference on the robot\u2019s onboard GPU" in lines
    assert "Base Salary Range" in lines
    assert "About Globex" in lines


def test_lever_pay_text_comes_from_the_description(lever):
    student = lever["Firmware Engineer, Student Worker"]
    assert student.pay == ()
    assert student.pay_text == "$30 per hour."
    assert lever["Developer Advocate"].pay_text == ""


# Ashby ----------------------------------------------------------------------------


@pytest.fixture
def ashby():
    return by_title(parse("ashby", "hooli", "Hooli"))


def test_ashby_skips_unlisted_jobs(ashby):
    assert any(job.get("isListed") is False for job in load("ashby")["jobs"])
    assert "Internal Tools Engineer" not in ashby
    assert len(ashby) == len(load("ashby")["jobs"]) - 1


def test_ashby_locations_title_and_workplace(ashby):
    job = ashby["Software Engineer, Security"]  # posted with a leading space
    assert job.external_id == "hooli:c1a2b3c4-d5e6-4f70-8192-a3b4c5d6e7f8"
    assert job.locations == ("New York, NY (HQ)", "Remote (Canada)", "Remote (US)", "Miami, FL")
    assert job.workplace == "hybrid"
    assert ashby["Research Engineer, Ranking"].workplace == "onsite"
    # No workplaceType: isRemote decides, and nothing is guessed without it.
    assert ashby["Product Designer"].workplace == "remote"
    assert ashby["Account Director, Enterprise"].workplace is None
    assert job.department == "Engineering"
    assert job.posted_on == "2026-04-07"


def test_ashby_salary_tiers(ashby):
    assert ashby["Software Engineer, Security"].pay == (Pay(211400, 290600, "USD", "year"),)
    assert ashby["Research Engineer, Ranking"].pay == (
        Pay(194000, 280000, "GBP", "year", label="London"),
    )
    assert ashby["Recruiting Coordinator (Contract)"].pay == (Pay(57.5, 70, "USD", "hour"),)
    assert ashby["Product Designer"].pay == ()


def test_ashby_tiers_that_say_ote_are_ote(ashby):
    assert ashby["Account Executive, Strategic"].pay == (
        Pay(425000, 425000, "USD", "year", ote=True, label="SF/NY"),
        Pay(383000, 383000, "USD", "year", ote=True, label="Nationwide"),
    )


def test_ashby_posted_commission_adds_an_ote_figure(ashby):
    assert ashby["Account Director, Enterprise"].pay == (
        Pay(200000, 200000, "USD", "year", label="San Francisco, New York, Seattle"),
        Pay(400000, 400000, "USD", "year", ote=True, label="San Francisco, New York, Seattle"),
        # "Offers Commission" without figures leaves the base as it is.
        Pay(176000, 350000, "USD", "year", label="Remote - US"),
    )


def test_ashby_pay_text(ashby):
    assert ashby["Software Engineer, Security"].pay_text == (
        "The salary range for this role is $211,400 \u2013 $290,600, plus equity."
    )
    # A revenue target isn't pay.
    assert ashby["Account Director, Enterprise"].pay_text == ""


def test_ashby_commission_in_another_currency_is_not_added():
    item = load("ashby")["jobs"][2]
    item["compensation"]["compensationTiers"][0]["components"][2]["currencyCode"] = "CAD"
    [job] = ADAPTERS["ashby"].parse({"jobs": [item]}, "hooli", "Hooli")
    assert all(not pay.ote for pay in job.pay)


# Text helpers ---------------------------------------------------------------------


def test_html_to_text_keeps_inline_pay_ranges_on_one_line():
    raw = (
        "<div><span>$190,000</span><span>&mdash;</span><span>$230,000 USD</span></div>"
        "<p>Next&nbsp;line<br>after a break</p><script>ignored()</script><style>p{}</style>"
    )
    assert html_to_text(raw) == "$190,000\u2014$230,000 USD\nNext line\nafter a break"


def test_html_to_text_lists_and_source_newlines():
    raw = "<ul>\n<li>\n<p>One\nitem</p>\n</li>\n<li>Two</li><li></li></ul>"
    assert html_to_text(raw) == "- One item\n- Two"
    assert html_to_text(None) == ""
    assert html_to_text("a &lt; b &amp;&amp; c") == "a < b && c"


def test_pay_lines_picks_amounts_that_are_pay():
    text = "\n".join(
        [
            "We raised $5M last year.",
            "Annual Salary:",
            "$190,000\u2014$230,000 USD",
            "Learning budget $1,500",
            "Revenue targets >$1M per year",
            "Hourly rate: $25 per hour",
            "SGD 171K \u2013 SGD 345K",
            "Base pay: 85.000 EUR",
        ]
    )
    assert pay_lines(text) == "\n".join(
        [
            "Annual Salary:",
            "$190,000\u2014$230,000 USD",
            "Hourly rate: $25 per hour",
            "SGD 171K \u2013 SGD 345K",
            "Base pay: 85.000 EUR",
        ]
    )
    assert pay_lines("") == ""


def test_split_locations():
    assert split_locations("New York, NY; Chicago, IL | Austin, TX / Remote") == (
        "New York, NY",
        "Chicago, IL",
        "Austin, TX",
        "Remote",
    )
    # Commas, unspaced slashes and anything in parentheses stay together.
    assert split_locations("San Francisco, CA") == ("San Francisco, CA",)
    assert split_locations("Dublin/London") == ("Dublin/London",)
    assert split_locations("Remote (US; Canada)") == ("Remote (US; Canada)",)
    assert split_locations("") == ()
    assert split_locations("Paris;  ; Paris") == ("Paris",)


def test_make_pay_never_invents_figures():
    assert make_pay(100000, 120000, "usd", "year") == Pay(100000, 120000, "USD", "year")
    assert make_pay(100000.0, 120000.0, "USD", "year") == Pay(100000, 120000, "USD", "year")
    assert isinstance(make_pay(100000.0, 120000.0, "USD", "year").min, int)
    assert make_pay(30.25, 45.75, "USD", "hour").min == 30.25
    # A single posted figure is both ends.
    assert make_pay(None, 90000, "EUR", "year") == Pay(90000, 90000, "EUR", "year")
    assert make_pay(None, None, "USD", "year") is None
    assert make_pay(0, 0, "USD", "year") is None
    assert make_pay(100, 200, None, "year") is None  # no currency is guessed
    assert make_pay(100, 200, "US Dollars", "year") is None
    assert make_pay(200, 100, "USD", "year") is None
    assert make_pay(True, 100, "USD", "year") == Pay(100, 100, "USD", "year")
    assert make_pay("100", "200", "USD", "year") is None
    assert make_pay(100, 200, "USD", "fortnight") is None


def test_dates():
    assert iso_day("2026-11-03T10:00:00-05:00") == "2026-11-03"
    assert iso_day("2026-10-20T18:31:00.000+00:00") == "2026-10-20"
    assert iso_day("2026-13-40T00:00:00Z") is None
    assert iso_day(None) is None
    assert iso_day("soon") is None
    assert epoch_ms_day(1762171200000) == "2025-11-03"
    assert epoch_ms_day(0) is None
    assert epoch_ms_day(True) is None
    assert epoch_ms_day("1762171200000") is None


@pytest.mark.parametrize(
    ("interval", "expected"),
    [
        ("per-week-salary", Pay(2000, 2400, "USD", "week")),
        ("bi-week-salary", Pay(2000, 2400, "USD", "week")),
        ("per-day-wage", Pay(400, 480, "USD", "day")),
    ],
)
def test_lever_maps_weekly_biweekly_and_daily_pay(interval, expected):
    from jobsearch.boards import lever

    low, high = (4000, 4800) if interval == "bi-week-salary" else (expected.min, expected.max)
    salary = {"min": low, "max": high, "currency": "USD", "interval": interval}
    assert lever._pay(salary) == (expected,)


def test_lever_skips_one_time_pay():
    from jobsearch.boards import lever

    assert lever._pay({"min": 5000, "max": 5000, "currency": "USD", "interval": "one-time"}) == ()


def test_lever_eu_tokens_use_the_eu_api():
    lever = ADAPTERS["lever"]
    assert lever.api_url("globex") == "https://api.lever.co/v0/postings/globex?mode=json"
    assert lever.api_url("eu:globex") == "https://api.eu.lever.co/v0/postings/globex?mode=json"


URL_FIELD = {"greenhouse": "absolute_url", "lever": "hostedUrl", "ashby": "jobUrl"}


@pytest.mark.parametrize("board", WHOLE)
@pytest.mark.parametrize("url", ["http://initech.example/apply", "javascript:alert(1)", ""])
def test_postings_without_an_https_link_are_skipped(board, url):
    payload = load(board)
    listing = payload if LISTING_KEY[board] is None else payload[LISTING_KEY[board]]
    for item in listing:
        item[URL_FIELD[board]] = url
    assert ADAPTERS[board].parse(payload, "testco", "TestCo") == []


@pytest.mark.parametrize("board", WHOLE)
def test_list_fields_holding_something_else_are_ignored(board):
    payload = load(board)
    listing = payload if LISTING_KEY[board] is None else payload[LISTING_KEY[board]]
    for item in listing:
        for key in ("departments", "lists", "secondaryLocations", "compensationTiers"):
            if key in item:
                item[key] = 5
        if isinstance(item.get("categories"), dict):
            item["categories"]["allLocations"] = 5
    assert ADAPTERS[board].parse(payload, "testco", "TestCo")
