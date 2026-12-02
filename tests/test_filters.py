import dataclasses
import itertools

import pytest

from jobsearch import filters, learned, prefs
from jobsearch.boards.base import Job
from jobsearch.model import company_key, title_key, url_key
from jobsearch.pay import Pay

_ids = itertools.count(1)


def job(title="Software Engineer", company="Initech", locations=("Remote - US",), **fields):
    n = next(_ids)
    return Job(
        board="greenhouse",
        board_token="initech",
        external_id=str(n),
        company=company,
        title=title,
        url=fields.pop("url", f"https://example.com/jobs/{n}"),
        locations=tuple(locations),
        **fields,
    )


def make_prefs(**search):
    companies = search.pop("companies", prefs.Companies())
    location = search.pop("location", prefs.Location())
    base = prefs.Prefs()
    return dataclasses.replace(
        base,
        search=dataclasses.replace(base.search, **search),
        companies=companies,
        location=location,
    )


# --- Titles -------------------------------------------------------------------


@pytest.mark.parametrize(
    ("posted", "wanted", "match"),
    [
        ("Software Engineer", "Software Engineer", True),
        ("Senior Software Engineer, Backend", "Software Engineer", True),
        ("Sr. Software Engineer", "Senior Software Engineer", True),
        ("Engineer, Software", "Software Engineer", True),
        ("Software Engineer II (Payments)", "software engineer", True),
        ("Software Development Engineer", "Software Engineer", True),
        ("Staff Software Engineer", "Staff Engineer", True),
        ("Software Engineer", "Senior Software Engineer", False),
        ("Software Engineering Manager", "Software Engineer", False),
        ("Software Engineer, Machine Learning", "Machine Learning Engineer", True),
        ("Front-End Engineer", "Frontend Engineer", True),
        ("Senior Full Stack Developer", "Fullstack Developer", True),
        ("Sr. Full-Stack Developer", "Full Stack Developer", True),
        ("Snr Engineering Mngr", "Senior Engineering Manager", True),
        ("Sales Ops Lead", "Sales Operations Lead", True),
        ("Manager, Software Engineering", "Engineering Manager", True),
        ("Eng Manager, Platform", "Engineering Manager", False),  # "Eng" is "engineer"
        ("Engineering Mgr", "Engineering Manager", True),
        ("Head of Engineering", "Head of Engineering", True),
        ("Solution Engineer", "Solutions Engineer", True),
        ("Enterprise Account Executive", "Account Executive", True),
        ("Account Manager", "Account Executive", False),
        ("Senior Product Manager, Growth", "Product Manager", True),
        ("Product Marketing Manager", "Product Manager", True),  # loose on purpose
        ("Data Scientist", "Data Engineer", False),
        ("Développeur Logiciel Senior", "Developpeur logiciel", True),
        ("Staff+ Software Engineer", "Staff Software Engineer", True),
        ("Staff Software Engineer", "Staff+ Software Engineer", False),
        ("Senior C++ Engineer", "C++ Engineer", True),
        ("Senior C Engineer", "C++ Engineer", False),
        ("シニア ソフトウェアエンジニア", "ソフトウェアエンジニア", True),
        ("シニア データサイエンティスト", "ソフトウェアエンジニア", False),
        ("Forward Deployed Engineer", "Forward Deployed Engineer", True),
        ("Customer Success Manager", "Customer Success", True),
    ],
)
def test_title_matches(posted, wanted, match):
    assert filters.title_matches(posted, [wanted]) is match


def test_title_matches_any_of_several():
    wanted = ["Product Manager", "Solutions Engineer"]
    assert filters.title_matches("Solutions Engineer, East", wanted)
    assert not filters.title_matches("Sales Engineer", wanted)


@pytest.mark.parametrize(
    ("posted", "wanted", "tier"),
    [
        ("Senior Software Engineer, Backend", "Software Engineer", filters.MATCH),
        ("Sr. Software Engineer", "Senior Software Engineer", filters.MATCH),
        ("Head of Engineering", "Head of Engineering", filters.MATCH),
        # Every word, but not as a phrase: Claude judges these by title.
        ("Engineer, Software", "Software Engineer", filters.CHECK),
        ("Software Development Engineer", "Software Engineer", filters.CHECK),
        ("Product Marketing Manager", "Product Manager", filters.CHECK),
        ("Platform Security Engineer", "Platform Engineer", filters.CHECK),
        ("Data Scientist", "Data Engineer", filters.NO),
        # A leading "=" asks for the phrase only.
        ("Platform Security Engineer", "=Platform Engineer", filters.NO),
        ("Senior Platform Engineer", "=Platform Engineer", filters.MATCH),
    ],
)
def test_title_match_tiers(posted, wanted, tier):
    assert filters.title_match(posted, [wanted])[0] == tier


def test_a_phrase_match_wins_over_an_earlier_loose_one():
    wanted = ["Product Manager", "Product Marketing Manager"]
    assert filters.title_match("Product Marketing Manager", wanted) == (
        filters.MATCH,
        "Product Marketing Manager",
    )
    assert filters.title_match("Manager, Product", wanted) == (filters.CHECK, "Product Manager")


def test_an_entry_without_words_doesnt_stop_the_entries_after_it():
    wanted = ["", "Software Engineer"]
    assert filters.title_match("Senior Software Engineer", wanted) == (
        filters.MATCH,
        "Software Engineer",
    )


def test_loose_titles_are_kept_for_a_check_until_accepted():
    loose = job("Engineer, Software")
    wanted = make_prefs(titles=["Software Engineer"])
    [kept] = filters.apply([loose], wanted).kept
    assert kept.title_check == "Software Engineer" and not kept.settled
    [kept] = filters.apply([loose], wanted, accepted={url_key(loose.url)}).kept
    assert kept.title_check is None and kept.settled


def test_doubtful_pay_below_the_floor_is_kept_and_marked():
    zones = job(pay_text="Zone A: $160,000 - $190,000\nZone B: $120,000 - $140,000")
    sure = job(pay_text="$120,000 - $140,000")
    result = filters.apply([zones, sure], make_prefs(pay_floor=150000))
    [kept] = result.kept
    assert kept.job is zones and kept.pay_uncertain and kept.yearly_pay == 140000
    assert [d.kind for d in result.dropped] == ["pay"]


def test_a_recorded_figure_wins_over_the_parsed_one():
    zones = job(pay_text="Zone A: $160,000 - $190,000\nZone B: $120,000 - $140,000")
    figure = learned.PayFigure(zones.url, "Initech", zones.title, 120000, "USD")
    found = learned.with_pay(learned.EMPTY, [figure])
    result = filters.apply([zones], make_prefs(pay_floor=150000), learned=found)
    assert [d.reason for d in result.dropped] == [
        "pay $120,000/yr, as you read it, below your $150,000 floor"
    ]
    # A figure recorded in another currency doesn't count: the posting's own is read.
    other = make_prefs(pay_floor=150000, currency="CAD")
    [kept] = filters.apply([zones], other, learned=found).kept
    assert kept.pay_note == "pay listed in USD, not CAD"


def test_a_recorded_reading_of_no_base_pay_counts_as_unlisted_pay():
    zones = job(pay_text="Zone A: $160,000 - $190,000\nZone B: $120,000 - $140,000")
    figure = learned.PayFigure(zones.url, "Initech", zones.title, None, "USD")
    found = learned.with_pay(learned.EMPTY, [figure])
    [kept] = filters.apply([zones], make_prefs(pay_floor=150000), learned=found).kept
    assert kept.yearly_pay is None and not kept.pay_uncertain
    assert kept.pay_note == "no base pay stated, as you read it"


@pytest.mark.parametrize(
    ("posted", "phrase", "spelled_out"),
    [
        ("SWE, Infrastructure", "SWE", "Software Engineer"),
        ("Senior SRE", "SRE", "Site Reliability Engineer"),
        ("ML Engineer", "ML Engineer", "Machine Learning Engineer"),
        ("VP, Engineering", "VP Engineering", "Vice President, Engineering"),
        ("Technical Program Manager", "Technical Program Manager", "TPM"),
    ],
)
def test_abbreviated_phrases_match_only_through_the_users_variants(posted, phrase, spelled_out):
    # Knowing that "SRE" means site reliability engineering is domain knowledge,
    # so it comes from the variants setup proposes, not from the code.
    assert not filters.title_matches(posted, [spelled_out])
    assert filters.title_matches(posted, [spelled_out, phrase])


@pytest.mark.parametrize(
    ("posted", "exclude", "hit"),
    [
        ("Software Engineer Intern", ["intern"], "intern"),
        ("Internal Tools Engineer", ["intern"], None),
        ("International Sales Lead", ["intern"], None),
        ("Software Engineering Internship", ["intern", "internship"], "internship"),
        ("Engineering Manager", ["manager"], "manager"),
        ("Senior Account Executive", ["account executive"], "account executive"),
        ("Account Manager, Executive Accounts", ["account executive"], None),
        ("Sr. Software Engineer", ["senior"], "senior"),
        ("Principal Engineer", [], None),
    ],
)
def test_excluded_word(posted, exclude, hit):
    assert filters.excluded_word(posted, exclude) == hit


@pytest.mark.parametrize(
    ("company", "skip", "hit"),
    [
        ("Initech", ["Initech"], "Initech"),
        ("Initech, Inc.", ["initech"], "initech"),
        ("Initech Labs", ["Initech"], "Initech"),
        ("Initechnology", ["Initech"], None),
        ("Globex", ["Initech", "Globex Corporation"], "Globex Corporation"),
        ("Umbrella", [], None),
    ],
)
def test_company_skipped(company, skip, hit):
    assert filters.company_skipped(company, skip) == hit


# --- apply() ------------------------------------------------------------------


def reasons(result):
    return {d.job.title: d.reason for d in result.dropped}


def test_each_drop_has_one_reason():
    applied = job("Backend Engineer", company="Globex")
    jobs = [
        applied,
        job(
            "Data Engineer",
            company="Umbrella",
            url="https://www.example.com/jobs/seen/?utm_source=x",
        ),
        job("Platform Engineer", company="Initech Labs"),
        job("Account Executive"),
        job("Engineer Intern"),
        job("Frontend Engineer", locations=["Remote (Canada)"]),
        job("Staff Engineer", pay_text="$120,000 - $140,000"),
        job("Senior Engineer", pay_text="$180,000 - $220,000"),
    ]
    result = filters.apply(
        jobs,
        make_prefs(
            titles=["Engineer"],
            exclude_title_words=["intern"],
            pay_floor=150000,
            companies=prefs.Companies(skip=["Initech Labs"]),
        ),
        seen_roles={(company_key("Globex"), title_key("Backend Engineer"))},
        seen_urls={url_key("https://example.com/jobs/seen")},
    )
    assert reasons(result) == {
        "Backend Engineer": "already applied to or skipped",
        "Data Engineer": "already applied to or skipped",
        "Platform Engineer": "company on your skip list (Initech Labs)",
        "Account Executive": "title doesn't match your titles",
        "Engineer Intern": 'title contains "intern"',
        "Frontend Engineer": "remote, Canada, not open in US",
        "Staff Engineer": "pay $120,000-$140,000/yr, below your $150,000 floor",
    }
    [kept] = result.kept
    assert kept.job.title == "Senior Engineer"
    assert kept.yearly_pay == 220000
    assert (kept.pay_note, kept.location_note) == ("$180,000-$220,000/yr", "remote, US")


def test_each_drop_is_counted_under_the_check_it_failed():
    jobs = [
        job(url="https://example.com/jobs/seen"),
        job(company="Globex"),
        job("Account Executive"),
        job("Software Engineer Intern"),
        job(locations=["Remote (Canada)"]),
        job(),
        job(company="Umbrella", pay_text="$180,000"),
        job(company="Umbrella", pay_text="$160,000"),
    ]
    result = filters.apply(
        jobs,
        make_prefs(
            titles=["Software Engineer"],
            exclude_title_words=["intern"],
            pay_floor=150000,
            keep_unlisted_pay=False,
            companies=prefs.Companies(skip=["Globex"]),
        ),
        seen_urls={url_key("https://example.com/jobs/seen")},
    )
    assert tuple(d.kind for d in result.dropped) == (
        "seen", "skip", "title", "excluded", "location", "pay", "duplicate",
    )  # fmt: skip


def test_sorted_by_pay_with_unknown_last():
    jobs = [
        job("A", pay_text=""),
        job("B", pay_text="$100/hr"),
        job("C", pay=(Pay(150000, 250000, "USD", "year"),)),
        job("D", pay_text="€90.000 - €110.000"),
        job("E", pay_text="$150,000 - $180,000"),
    ]
    result = filters.apply(jobs, make_prefs())
    assert [k.job.title for k in result.kept] == ["C", "B", "E", "A", "D"]
    assert [k.yearly_pay for k in result.kept] == [250000, 208000, 180000, None, None]
    assert result.kept[-1].pay_note == "pay listed in EUR, not USD"


def test_floor_respects_keep_unlisted_pay():
    jobs = [job("A"), job("B", pay_text="£100,000"), job("C", pay_text="$200,000")]
    kept = filters.apply(jobs, make_prefs(pay_floor=150000))
    assert [k.job.title for k in kept.kept] == ["C", "A", "B"]
    strict = filters.apply(jobs, make_prefs(pay_floor=150000, keep_unlisted_pay=False))
    assert [k.job.title for k in strict.kept] == ["C"]
    assert reasons(strict) == {
        "A": "pay not listed, and you drop roles without pay",
        "B": "pay listed in GBP, not USD, and you drop roles without pay",
    }


def test_floor_of_zero_keeps_everything():
    jobs = [job("A", pay_text="$40,000"), job("B")]
    assert len(filters.apply(jobs, make_prefs(pay_floor=0, keep_unlisted_pay=False)).kept) == 2


def test_floor_compares_the_top_of_the_range():
    result = filters.apply([job("A", pay_text="$120,000 - $150,000")], make_prefs(pay_floor=150000))
    assert len(result.kept) == 1


def test_no_titles_keeps_every_title():
    assert len(filters.apply([job("Anything At All")], make_prefs()).kept) == 1


def test_on_site_in_users_metro():
    location = prefs.Location(metros=["Austin"])
    jobs = [job("A", locations=["Austin, TX"]), job("B", locations=["Denver, CO"])]
    result = filters.apply(jobs, make_prefs(location=location))
    assert [k.job.title for k in result.kept] == ["A"]
    assert reasons(result) == {"B": "on-site in Denver, not one of your metros"}


def test_duplicates_keep_the_best_paid_posting():
    jobs = [
        job("Senior Engineer", pay_text="$150,000"),
        job("Sr. Engineer", pay_text="$170,000"),
        job("Senior Engineer", company="Globex"),
    ]
    result = filters.apply(jobs, make_prefs())
    assert [(k.job.company, k.yearly_pay) for k in result.kept] == [
        ("Initech", 170000),
        ("Globex", None),
    ]
    assert [d.reason for d in result.dropped] == ["same role as another posting kept"]


def test_the_lower_paid_duplicate_is_the_one_dropped():
    lower = job("Senior Engineer", pay_text="$150,000")
    higher = job("Sr. Engineer", pay_text="$170,000")
    result = filters.apply([lower, higher], make_prefs())
    assert [k.job for k in result.kept] == [higher]
    assert [d.job for d in result.dropped] == [lower]


def test_an_ineligible_copy_doesnt_hide_the_eligible_one():
    jobs = [job("Engineer", locations=["Brazil"]), job("Engineer", locations=["Remote - USA"])]
    result = filters.apply(jobs, make_prefs())
    assert [k.job.locations for k in result.kept] == [("Remote - USA",)]


# --- Near misses --------------------------------------------------------------

BATCH = [
    "Software Engineer, iOS",
    "Software Engineer, Android",
    "Senior Software Engineer",
    "Senior iOS Engineer",
    "Mechanical Engineer",
    "Mechanical Engineer II",
    "Account Executive",
    "Recruiter",
]


def near(wanted, batch=BATCH, limit=filters.NEAR_MISS_LIMIT):
    dropped = [t for t in batch if not filters.title_matches(t, wanted)]
    return [dropped[i] for i in filters.near_misses(dropped, wanted, batch, limit)]


def test_near_misses_follow_the_words_of_titles_that_matched():
    # "iOS" shows up in a title that matched, "Mechanical" only in ones that
    # didn't, though both titles share just "Engineer" with the wanted one.
    assert near(["Software Engineer"]) == ["Senior iOS Engineer"]


def test_near_misses_without_any_match_are_empty():
    assert near(["Product Designer"]) == []
    assert filters.near_misses([], ["Software Engineer"], []) == []


def test_near_misses_show_each_title_once_and_stop_at_the_limit():
    batch = [
        *["Software Engineer, iOS"] * 3,
        *["Senior iOS Engineer"] * 4,
        "iOS Lead",
        "Software Lead",
        *["Office Manager"] * 6,
    ]
    shown = ["Software Lead", "Senior iOS Engineer", "iOS Lead"]  # not "Office Manager"
    assert near(["Software Engineer"], batch) == shown
    assert near(["Software Engineer"], batch, limit=1) == ["Software Lead"]


def test_near_misses_break_ties_by_how_many_postings_use_the_title():
    # The same words in another order score the same but are another title.
    batch = ["Software Engineer, iOS", "Software Engineer, iOS Platform", "iOS Platform"]
    batch += ["Platform, iOS", "Platform, iOS", "Office Manager", "Recruiter"]
    assert near(["Software Engineer"], batch) == ["Platform, iOS", "iOS Platform"]


def test_near_misses_with_tied_scores_and_counts_keep_their_order():
    batch = ["Software Engineer, iOS", "Software Engineer, iOS Platform", "iOS Platform"]
    batch += ["Platform, iOS", "Office Manager", "Recruiter"]
    assert near(["Software Engineer"], batch) == ["iOS Platform", "Platform, iOS"]


def test_a_title_no_likelier_than_the_batch_is_not_a_near_miss():
    # Postings with "iOS" match one time in two, the same as the whole batch.
    assert near(["Software Engineer"], ["Software Engineer, iOS", "iOS"]) == []


def test_a_title_without_words_is_never_a_near_miss():
    assert near(["Software Engineer"], [*BATCH, "***"]) == ["Senior iOS Engineer"]
