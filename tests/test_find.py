import html
import json
from pathlib import Path

import pytest

from jobsearch import find, learned, prefs, tracker
from jobsearch.boards import ADAPTERS
from jobsearch.boards.base import Job
from jobsearch.http import FetchError, NotFound, Response, Result

FIXTURES = Path(__file__).parent / "fixtures" / "boards"
GREENHOUSE = "https://boards-api.greenhouse.io/v1/boards/initech/jobs?content=true"
LEVER = "https://api.lever.co/v0/postings/globex?mode=json"


class FakeClient:
    """Serves recorded fixtures by URL, or an error, like HttpClient.fetch_many."""

    def __init__(self, bodies=None, errors=None, stale=()):
        self.bodies = bodies or {}
        self.errors = errors or {}
        self.stale = set(stale)
        self.urls = []

    def fetch_many(self, urls):
        results = []
        for url in urls:
            self.urls.append(url)
            if url in self.errors:
                results.append(Result(url, error=self.errors[url]))
            else:
                body = self.bodies[url]
                results.append(Result(url, Response(url, body, 0.0, stale=url in self.stale)))
        return results


def body(board):
    return (FIXTURES / f"{board}.json").read_bytes()


def engineer_prefs(**companies):
    return prefs.from_dict(
        {
            "search": {"titles": ["Software Engineer", "Machine Learning Engineer"]},
            "location": {"country": "US", "remote": "country", "metros": ["New York"]},
            "companies": {"use_seed_list": False, **companies},
        }
    )


SEED = [("Initech", "greenhouse", "initech"), ("Globex", "lever", "globex")]


def run(conn, tmp_path, client, clock, wanted=None, seed=SEED, only=()):
    wanted = wanted or engineer_prefs()
    return find.find(conn, tmp_path, wanted, client, seed, clock, only=only)


def test_sources_put_targets_first_and_report_unknown_ones():
    wanted = engineer_prefs(targets=["Globex", "Hooli"])
    ordered, unknown = find.sources(wanted, [], SEED, ())
    assert ordered == []  # the seed list is off and nothing is tracked
    wanted = prefs.from_dict({"companies": {"targets": ["Globex", "Hooli"]}})
    ordered, unknown = find.sources(wanted, [], SEED, ())
    assert [s.company for s in ordered] == ["Globex", "Initech"]
    assert unknown == ["Hooli"]


def test_tracked_companies_win_over_the_seed_list():
    wanted = prefs.Prefs()
    ordered, _ = find.sources(wanted, [("Initech, Inc.", "ashby", "initech-inc")], SEED, ())
    assert ordered[0] == find.Source("Initech, Inc.", "ashby", "initech-inc")


def test_naming_companies_searches_only_them_even_with_seed_off():
    ordered, missing = find.sources(engineer_prefs(), [], SEED, ["globex", "Nobody"])
    assert [s.company for s in ordered] == ["Globex"]
    assert missing == ["Nobody"]


def test_find_records_matches_and_saves_descriptions(conn, tmp_path, clock):
    client = FakeClient({GREENHOUSE: body("greenhouse")})
    report = run(conn, tmp_path, client, clock, only=["Initech"])
    titles = [s.title for s in report.shortlist]
    assert "Senior Software Engineer, Payments" in titles
    assert "Legal Intern, Tax" not in titles
    assert report.jobs_seen == 5 and sum(report.dropped.values()) == 5 - len(titles)
    first = report.shortlist[0]
    text = (tmp_path / first.description_path).read_text()
    assert text.startswith(f"# {first.title}\n")
    assert conn.execute("SELECT count(*) FROM postings").fetchone()[0] == len(titles)


GLOBEX_ML = prefs.from_dict(
    {
        "search": {"titles": ["Machine Learning Engineer"]},
        "location": {"country": "US", "metros": ["Austin"]},
        "companies": {"use_seed_list": False},
    }
)


def test_a_shortlisted_role_carries_its_postings_details(conn, tmp_path, clock):
    client = FakeClient({LEVER: body("lever")})
    report = run(conn, tmp_path, client, clock, wanted=GLOBEX_ML, only=["Globex"])
    assert report.shortlist == [
        find.Shortlisted(
            role_id=1,
            posting_id=1,
            company="Globex",
            title="Machine Learning Engineer - Perception",
            url="https://jobs.lever.co/globex/3f1c2a9e-8b4d-4e6f-9a01-2b3c4d5e6f70",
            yearly_pay=305000,
            pay_note="$254,000-$305,000/yr",
            location_note="hybrid in Austin, one of your metros",
            department="Software",
            posted_on="2026-10-21",
            description_path="postings/1-globex-machine-learning-engineer-perception.md",
        )
    ]


def test_the_tracker_records_the_postings_location_and_pay(conn, tmp_path, clock):
    client = FakeClient({LEVER: body("lever")})
    run(conn, tmp_path, client, clock, wanted=GLOBEX_ML, only=["Globex"])
    role = conn.execute(
        "SELECT location, workplace, pay_min, pay_max, pay_currency, pay_period FROM roles"
    ).fetchone()
    assert tuple(role) == (
        "Austin, TX; Boston, MA; Seattle, WA; Denver, CO",
        "hybrid",
        254000,
        305000,
        "USD",
        "year",
    )
    assert conn.execute("SELECT posted_on FROM postings").fetchone()[0] == "2026-10-21"


def posting(**fields):
    return Job(
        board="greenhouse",
        board_token="initech",
        external_id="1",
        url="https://example.com/jobs/1",
        **{"company": "Initech", "title": "Software Engineer", **fields},
    )


def test_a_saved_description_has_a_header_then_the_text(tmp_path):
    job = posting(
        locations=("Austin, TX", "Remote - US"),
        department="Payments",
        posted_on="2026-11-30",
        description="  About the role.\n",
    )
    path = find.save_description(tmp_path, 7, job)
    assert path.read_text(encoding="utf-8") == (
        "# Software Engineer\n\n"
        "- Company: Initech\n"
        "- Link: https://example.com/jobs/1\n"
        "- Location: Austin, TX; Remote - US\n"
        "- Team: Payments\n"
        "- Posted: 2026-11-30\n"
        "\n"
        "About the role.\n"
    )


@pytest.mark.parametrize(
    ("company", "title", "name"),
    [
        (
            "Initech, Inc.",
            "Frontend/Backend Engineer",
            "7-initech-inc-frontend-backend-engineer.md",
        ),
        ("Initech", "ソフトウェアエンジニア", "7-initech-posting.md"),
    ],
)
def test_description_files_are_named_with_plain_words(tmp_path, company, title, name):
    path = find.save_description(tmp_path, 7, posting(company=company, title=title))
    assert path == tmp_path / "postings" / name


def test_tracked_roles_are_not_offered_again(conn, tmp_path, clock):
    client = FakeClient({GREENHOUSE: body("greenhouse")})
    first = run(conn, tmp_path, client, clock, only=["Initech"])
    tracker.track(conn, first.shortlist[0].role_id, clock)
    again = run(conn, tmp_path, client, clock, only=["Initech"])
    assert first.shortlist[0].title not in [s.title for s in again.shortlist]
    assert len(again.shortlist) == len(first.shortlist) - 1


def test_postings_missing_from_a_fresh_listing_are_closed(conn, tmp_path, clock):
    full = json.loads(body("greenhouse"))
    client = FakeClient({GREENHOUSE: json.dumps(full).encode()})
    first = run(conn, tmp_path, client, clock, only=["Initech"])
    assert first.closed == 0

    # The same board, with the first kept posting taken down.
    gone = first.shortlist[0].url
    full["jobs"] = [j for j in full["jobs"] if j["absolute_url"] != gone]
    client = FakeClient({GREENHOUSE: json.dumps(full).encode()})
    assert run(conn, tmp_path, client, clock, only=["Initech"]).closed == 1

    # A stale copy proves nothing, so nothing more is closed.
    client = FakeClient({GREENHOUSE: b'{"jobs": []}'}, stale=[GREENHOUSE])
    report = run(conn, tmp_path, client, clock, only=["Initech"])
    assert report.closed == 0 and report.stale == ["Initech"]

    # Nor does a response that isn't the board's format, such as an error object.
    client = FakeClient({GREENHOUSE: b'{"message": "Service Unavailable"}'})
    report = run(conn, tmp_path, client, clock, only=["Initech"])
    assert report.closed == 0
    assert report.errors == [
        "Initech: couldn't read the board (the response isn't the board's format: "
        "it has no 'jobs' list)"
    ]


def test_postings_closed_on_every_board_are_counted(conn, tmp_path, clock):
    client = FakeClient({GREENHOUSE: body("greenhouse"), LEVER: body("lever")})
    wanted = prefs.from_dict({"companies": {"use_seed_list": False}})
    run(conn, tmp_path, client, clock, wanted=wanted, only=["Initech", "Globex"])
    recorded = conn.execute("SELECT count(*) FROM postings").fetchone()[0]

    client = FakeClient({GREENHOUSE: b'{"jobs": []}', LEVER: b"[]"})
    report = run(conn, tmp_path, client, clock, wanted=wanted, only=["Initech", "Globex"])
    assert report.closed == recorded


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (NotFound(GREENHOUSE), "no greenhouse board named 'initech'"),
        (FetchError(GREENHOUSE, "timed out"), "timed out"),
    ],
)
def test_one_failing_board_doesnt_stop_the_others(conn, tmp_path, clock, error, expected):
    client = FakeClient({LEVER: body("lever")}, errors={GREENHOUSE: error})
    report = run(conn, tmp_path, client, clock, only=["Initech", "Globex"])
    assert report.searched == 2
    assert len(report.errors) == 1 and expected in report.errors[0]
    assert report.jobs_seen > 0


def test_malformed_board_is_reported_not_raised(conn, tmp_path, clock):
    client = FakeClient({GREENHOUSE: b"not json"})
    report = run(conn, tmp_path, client, clock, only=["Initech"])
    assert "couldn't read the board" in report.errors[0] or "isn't valid JSON" in report.errors[0]


def test_a_malformed_board_doesnt_stop_the_boards_after_it(conn, tmp_path, clock):
    client = FakeClient({GREENHOUSE: b'{"message": "Service Unavailable"}', LEVER: body("lever")})
    report = run(conn, tmp_path, client, clock, only=["Initech", "Globex"])
    assert report.jobs_seen == len(json.loads(body("lever")))


def test_drops_are_counted_by_kind(conn, tmp_path, clock):
    client = FakeClient({GREENHOUSE: body("greenhouse")})
    report = run(conn, tmp_path, client, clock, only=["Initech"])
    kinds = {"seen", "skip", "title", "excluded", "location", "pay", "duplicate"}
    assert set(report.dropped) <= kinds


def test_near_misses_are_titles_like_the_ones_that_matched(conn, tmp_path, clock):
    client = FakeClient({GREENHOUSE: body("greenhouse"), LEVER: body("lever")})
    wanted = prefs.from_dict(
        {
            "search": {"titles": ["Fraud Machine Learning Engineer"]},
            "companies": {"use_seed_list": False},
        }
    )
    report = find.find(conn, tmp_path, wanted, client, SEED, clock, only=["Initech", "Globex"])
    # The same role on another team: each of its words is in the title that
    # matched. Other engineering titles share only the common "Engineer".
    assert [m["title"] for m in report.near_misses] == ["Machine Learning Engineer - Perception"]
    assert all(m["kind"] == "title" for m in report.near_misses)


def test_vague_locations_are_grouped_for_claude(conn, tmp_path, clock):
    full = json.loads(body("greenhouse"))
    for job in full["jobs"]:
        job["location"] = {"name": "Multiple Locations"}  # nothing a fact would settle
    client = FakeClient({GREENHOUSE: json.dumps(full).encode()})
    report = run(conn, tmp_path, client, clock, only=["Initech"])
    assert report.shortlist
    [group] = report.locations_to_check
    assert group["location"] == "Multiple Locations"
    assert sorted(group["role_ids"]) == sorted(item.role_id for item in report.shortlist)
    assert report.pending == 0 and report.unknown_places == []


# --- Questions and answers ---------------------------------------------------------

BOARD_JOB = json.loads(body("greenhouse"))["jobs"][0]


def listing(*jobs, token="initech", first=1):
    """A Greenhouse listing of fictional postings: (title, location, pay line)."""
    items = []
    for number, (title, where, pay_line) in enumerate(jobs, start=first):
        item = dict(BOARD_JOB)
        item.update(
            id=number,
            title=title,
            absolute_url=f"https://job-boards.greenhouse.io/{token}/jobs/{number}",
            location={"name": where},
            content=html.escape(f"<p>About the role.</p><p>{pay_line}</p>"),
        )
        items.append(item)
    return json.dumps({"jobs": items}).encode()


def board(*jobs):
    return FakeClient({GREENHOUSE: listing(*jobs)})


def austin_prefs(**search):
    return prefs.from_dict(
        {
            "search": {"titles": ["Software Engineer"], **search},
            "location": {"country": "US", "home_region": "TX", "metros": ["Austin"]},
            "companies": {"use_seed_list": False},
        }
    )


def by_title(report):
    return {item.title: item for item in report.shortlist}


def us_remote_prefs():
    return prefs.from_dict(
        {
            "search": {"titles": ["Software Engineer"]},
            "location": {"country": "US", "remote": "country"},
            "companies": {"use_seed_list": False},
        }
    )


def test_each_vague_location_is_grouped_for_claude(conn, tmp_path, clock):
    client = board(
        ("Software Engineer", "Austin, TX", ""),
        ("Senior Software Engineer", "Multiple Locations", ""),
        ("Staff Software Engineer", "", ""),
    )
    report = run(conn, tmp_path, client, clock, wanted=austin_prefs(), only=["Initech"])
    assert report.locations_to_check == [
        {
            "location": "Multiple Locations",
            "workplace": None,
            "reason": "location not recognized: Multiple Locations",
            "role_ids": [2],
        },
        {
            "location": "(no location given)",
            "workplace": None,
            "reason": "location not stated",
            "role_ids": [3],
        },
    ]


def test_loose_title_matches_are_held_back_as_title_checks(conn, tmp_path, clock):
    client = board(
        ("Senior Software Engineer", "Austin, TX", ""),
        ("Engineer, Software Quality", "Austin, TX", ""),
        ("Software Support Engineer", "Austin, TX", ""),
    )
    report = run(conn, tmp_path, client, clock, wanted=austin_prefs(), only=["Initech"])
    assert list(by_title(report)) == ["Senior Software Engineer"]
    [group] = report.title_checks
    assert group["entry"] == "Software Engineer"
    assert [r["title"] for r in group["roles"]] == [
        "Engineer, Software Quality",
        "Software Support Engineer",
    ]
    assert report.pending == 2
    # Held roles are recorded, so they have role IDs to answer about.
    assert conn.execute("SELECT count(*) FROM roles").fetchone()[0] == 3


def test_answered_title_checks_join_the_shortlist_or_stay_skipped(conn, tmp_path, clock):
    client = board(
        ("Engineer, Software Quality", "Austin, TX", ""),
        ("Software Support Engineer", "Austin, TX", ""),
    )
    report = run(conn, tmp_path, client, clock, wanted=austin_prefs(), only=["Initech"])
    keep, skip = (r["role_id"] for r in report.title_checks[0]["roles"])
    find.accept_titles(tmp_path, [keep])
    tracker.track(conn, skip, clock, status="skipped")
    again = find.rejudge(conn, tmp_path, austin_prefs())
    assert [item.role_id for item in again.shortlist] == [keep]
    assert again.dropped == {"seen": 1} and again.pending == 0
    # A later search asks about neither: one is skipped, and the answer for
    # the other applies only within the search that asked.
    later = run(conn, tmp_path, client, clock, wanted=austin_prefs(), only=["Initech"])
    assert [r["role_id"] for g in later.title_checks for r in g["roles"]] == [keep]


def test_unanswered_title_checks_stay_held_on_rejudge(conn, tmp_path, clock):
    client = board(("Engineer, Software Quality", "Austin, TX", ""))
    report = run(conn, tmp_path, client, clock, wanted=austin_prefs(), only=["Initech"])
    again = find.rejudge(conn, tmp_path, austin_prefs())
    assert again.shortlist == [] and again.title_checks == report.title_checks
    assert again.jobs_seen == 1 and again.pending == 1


def test_an_accepted_title_stays_accepted_while_its_place_is_asked(conn, tmp_path, clock):
    client = board(("Engineer, Software Quality", "Smallville, TX", ""))
    report = run(conn, tmp_path, client, clock, wanted=austin_prefs(), only=["Initech"])
    [role] = report.title_checks[0]["roles"]
    find.accept_titles(tmp_path, [role["role_id"]])
    asked = find.rejudge(conn, tmp_path, austin_prefs())
    assert asked.title_checks == []
    assert [g["place"] for g in asked.unknown_places] == ["smallville"]

    place = learned.check_place("smallville", given="TX", metro="Austin")
    learned.save(tmp_path, learned.with_place(learned.EMPTY, place))
    again = find.rejudge(conn, tmp_path, austin_prefs())
    [item] = again.shortlist
    assert (item.role_id, item.posting_id) == (role["role_id"], 1)
    text = (tmp_path / item.description_path).read_text(encoding="utf-8")
    assert text.startswith("# Engineer, Software Quality\n")


def test_a_phrase_only_entry_drops_loose_matches(conn, tmp_path, clock):
    client = board(("Engineer, Software Quality", "Austin, TX", ""))
    wanted = austin_prefs(titles=["=Software Engineer"])
    report = run(conn, tmp_path, client, clock, wanted=wanted, only=["Initech"])
    assert report.title_checks == [] and report.dropped == {"title": 1}


def test_unknown_places_are_asked_once_and_learned(conn, tmp_path, clock):
    client = board(
        ("Software Engineer", "Smallville, TX", ""),
        ("Senior Software Engineer", "Smallville, TX", ""),
        ("Staff Software Engineer", "Shelbyville, TX", ""),
    )
    report = run(conn, tmp_path, client, clock, wanted=austin_prefs(), only=["Initech"])
    assert report.shortlist == [] and report.pending == 3
    places = {(g["place"], g["given"]): len(g["role_ids"]) for g in report.unknown_places}
    assert places == {("smallville", "region:TX"): 2, ("shelbyville", "region:TX"): 1}

    found = learned.with_place(
        learned.EMPTY, learned.check_place("smallville", given="TX", metro="Austin")
    )
    found = learned.with_place(found, learned.check_place("shelbyville", given="TX", metro="none"))
    learned.save(tmp_path, found)
    again = find.rejudge(conn, tmp_path, austin_prefs())
    assert sorted(by_title(again)) == ["Senior Software Engineer", "Software Engineer"]
    assert again.locations_to_check == []
    assert again.dropped == {"location": 1} and again.unknown_places == []
    # The next search knows both towns, so it asks nothing.
    later = run(conn, tmp_path, client, clock, wanted=austin_prefs(), only=["Initech"])
    assert later.unknown_places == [] and later.pending == 0


def test_unknown_places_list_their_roles_and_an_example_most_roles_first(conn, tmp_path, clock):
    client = board(
        ("Staff Software Engineer", "Shelbyville, TX", ""),
        ("Software Engineer", "Smallville, TX", ""),
        ("Senior Software Engineer", "Smallville, TX", ""),
    )
    report = run(conn, tmp_path, client, clock, wanted=austin_prefs(), only=["Initech"])
    assert report.unknown_places == [
        {
            "place": "smallville",
            "given": "region:TX",
            "role_ids": [2, 3],
            "examples": ["Smallville, TX"],
        },
        {
            "place": "shelbyville",
            "given": "region:TX",
            "role_ids": [1],
            "examples": ["Shelbyville, TX"],
        },
    ]


def test_roles_dropped_on_rejudge_are_each_counted(conn, tmp_path, clock):
    client = board(
        ("Software Engineer", "Shelbyville, TX", ""),
        ("Senior Software Engineer", "Shelbyville, TX", ""),
    )
    run(conn, tmp_path, client, clock, wanted=austin_prefs(), only=["Initech"])
    place = learned.check_place("shelbyville", given="TX", metro="none")
    learned.save(tmp_path, learned.with_place(learned.EMPTY, place))
    again = find.rejudge(conn, tmp_path, austin_prefs())
    assert again.dropped == {"location": 2}


def test_unstated_remote_scope_is_asked_by_company_with_evidence(conn, tmp_path, clock):
    client = board(
        ("Software Engineer", "Remote", ""),
        ("Account Executive", "Chicago, IL", ""),
        ("Designer", "London, UK", ""),
        ("Recruiter", "Denver, CO", ""),
    )
    wanted = prefs.from_dict(
        {
            "search": {"titles": ["Software Engineer"]},
            "location": {"country": "US", "remote": "country"},
            "companies": {"use_seed_list": False},
        }
    )
    report = run(conn, tmp_path, client, clock, wanted=wanted, only=["Initech"])
    [group] = report.unstated_scope
    assert group["company"] == "Initech"
    assert group["other_postings_by_country"] == {"US": 2, "GB": 1}

    learned.save(
        tmp_path, learned.with_remote(learned.EMPTY, learned.check_remote("Initech", ["US"]))
    )
    again = find.rejudge(conn, tmp_path, wanted)
    [item] = again.shortlist
    assert item.location_note == "remote, US, where Initech hires"


GLOBEX_GREENHOUSE = "https://boards-api.greenhouse.io/v1/boards/globex/jobs?content=true"


def test_unstated_scope_is_asked_once_per_company_most_roles_first(conn, tmp_path, clock):
    client = FakeClient(
        {
            GLOBEX_GREENHOUSE: listing(("Software Engineer", "Remote", ""), token="globex"),
            GREENHOUSE: listing(
                ("Software Engineer", "Remote", ""),
                ("Senior Software Engineer", "Remote", ""),
                ("Recruiter", "Chicago, IL; London, UK", ""),
                first=2,
            ),
        }
    )
    seed = [("Initech", "greenhouse", "initech"), ("Globex", "greenhouse", "globex")]
    report = run(
        conn,
        tmp_path,
        client,
        clock,
        wanted=us_remote_prefs(),
        seed=seed,
        only=["Globex", "Initech"],
    )
    assert report.unstated_scope == [
        {"company": "Initech", "role_ids": [2, 3], "other_postings_by_country": {"US": 1, "GB": 1}},
        {"company": "Globex", "role_ids": [1], "other_postings_by_country": {}},
    ]


def test_scope_evidence_counts_places_already_learned(conn, tmp_path, clock):
    place = learned.check_place("smallville", countries=["US"])
    learned.save(tmp_path, learned.with_place(learned.EMPTY, place))
    client = board(("Software Engineer", "Remote", ""), ("Recruiter", "Smallville", ""))
    report = run(conn, tmp_path, client, clock, wanted=us_remote_prefs(), only=["Initech"])
    [group] = report.unstated_scope
    assert group["other_postings_by_country"] == {"US": 1}


def test_unanswered_scope_questions_keep_their_evidence(conn, tmp_path, clock):
    client = board(
        ("Engineer, Software", "Remote", ""),
        ("Account Executive", "Chicago, IL", ""),
        ("Designer", "London, UK", ""),
    )
    report = run(conn, tmp_path, client, clock, wanted=us_remote_prefs(), only=["Initech"])
    [role] = report.title_checks[0]["roles"]
    find.accept_titles(tmp_path, [role["role_id"]])
    asked = find.rejudge(conn, tmp_path, us_remote_prefs())
    again = find.rejudge(conn, tmp_path, us_remote_prefs())
    expected = [
        {
            "company": "Initech",
            "role_ids": [role["role_id"]],
            "other_postings_by_country": {"US": 1, "GB": 1},
        }
    ]
    assert asked.unstated_scope == expected and again.unstated_scope == expected


def test_doubtful_pay_below_the_floor_is_held_for_a_reading(conn, tmp_path, clock):
    client = board(
        (
            "Software Engineer",
            "Austin, TX",
            "Zone A: $160,000 - $190,000. Zone B: $120,000 - $140,000.",
        ),
        ("Senior Software Engineer", "Austin, TX", "Base pay: $100,000 - $120,000 per year."),
    )
    wanted = austin_prefs(pay_floor=150000)
    report = run(conn, tmp_path, client, clock, wanted=wanted, only=["Initech"])
    # One range below the floor is certain, so it's dropped. Two zones are not.
    assert report.dropped == {"pay": 1}
    [question] = report.uncertain_pay
    assert question["title"] == "Software Engineer"
    assert "Zone A" in question["pay_lines"]

    with_pay = learned.with_pay(
        learned.EMPTY,
        [learned.PayFigure(BOARD_URL.format(1), "Initech", "Software Engineer", 190000, "USD")],
    )
    learned.save(tmp_path, with_pay)
    again = find.rejudge(conn, tmp_path, wanted)
    [item] = again.shortlist
    assert item.yearly_pay == 190000 and "as you read it" in item.pay_note


def tiered_board(*tiers):
    """An Ashby board with one Austin posting paid by tiers: (label, low, high)."""
    item = json.loads(body("ashby"))["jobs"][0]
    tier = item["compensation"]["compensationTiers"][0]
    salary = next(c for c in tier["components"] if c["compensationType"] == "Salary")
    item.update(
        title="Software Engineer",
        location="Austin, TX",
        secondaryLocations=[],
        descriptionHtml="<p>About the role.</p>",
        descriptionPlain="About the role.",
    )
    item["compensation"]["compensationTiers"] = [
        dict(tier, title=label, components=[dict(salary, minValue=low, maxValue=high)])
        for label, low, high in tiers
    ]
    url = ADAPTERS["ashby"].api_url("hooli")
    return FakeClient({url: json.dumps({"jobs": [item]}).encode()})


def test_board_pay_tiers_stay_a_question_until_read(conn, tmp_path, clock):
    client = tiered_board(("Zone A", 160000, 190000), ("Zone B", 120000, 140000))
    wanted = austin_prefs(pay_floor=150000)
    seed = [("Hooli", "ashby", "hooli")]
    report = run(conn, tmp_path, client, clock, wanted=wanted, seed=seed, only=["Hooli"])
    [question] = report.uncertain_pay
    assert question["pay_lines"] == "Zone A: $160,000-$190,000/yr; Zone B: $120,000-$140,000/yr"
    again = find.rejudge(conn, tmp_path, wanted)
    assert again.shortlist == [] and again.uncertain_pay == report.uncertain_pay


BOARD_URL = "https://job-boards.greenhouse.io/initech/jobs/{}"


def test_rejudge_without_a_search_explains(conn, tmp_path):
    with pytest.raises(find.PendingError, match="run `jobsearch find` first"):
        find.rejudge(conn, tmp_path, austin_prefs())


def test_accepting_a_role_that_isnt_held_names_it(conn, tmp_path, clock):
    client = board(("Engineer, Software Quality", "Austin, TX", ""))
    run(conn, tmp_path, client, clock, wanted=austin_prefs(), only=["Initech"])
    with pytest.raises(find.PendingError, match="role 99 isn't held back"):
        find.accept_titles(tmp_path, [99])
