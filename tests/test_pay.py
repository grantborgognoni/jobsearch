import dataclasses

import pytest

from jobsearch import pay, prefs
from jobsearch.boards.base import Job
from jobsearch.pay import Pay


def ranges(text):
    return [(p.min, p.max, p.currency, p.period) for p in pay.parse(text)]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        # Separators: hyphen, en dash, em dash, "to", "between ... and"
        ("$150,000 - $180,000", [(150000, 180000, "USD", "year")]),
        ("$250K\u2013$320K", [(250000, 320000, "USD", "year")]),
        ("$185k \u2014 $230k a year", [(185000, 230000, "USD", "year")]),
        ("$150K to $175K", [(150000, 175000, "USD", "year")]),
        ("between $120,000 and $150,000 per year.", [(120000, 150000, "USD", "year")]),
        # A lone k applies to both sides
        ("$250-320K", [(250000, 320000, "USD", "year")]),
        ("$250,000.00 - $320,000.00", [(250000, 320000, "USD", "year")]),
        # Single amounts
        ("$150,000+", [(150000, 150000, "USD", "year")]),
        ("Up to $200,000", [(200000, 200000, "USD", "year")]),
        # Currencies
        ("$250,000 - $320,000 USD", [(250000, 320000, "USD", "year")]),
        ("US$260,000 - US$300,000", [(260000, 300000, "USD", "year")]),
        ("CA$300,000 - CA$350,000", [(300000, 350000, "CAD", "year")]),
        ("C$300K - C$350K", [(300000, 350000, "CAD", "year")]),
        ("A$300,000 - A$350,000", [(300000, 350000, "AUD", "year")]),
        ("$300,000 - $350,000 (CAD)", [(300000, 350000, "CAD", "year")]),
        ("£60,000 - £75,000 per annum", [(60000, 75000, "GBP", "year")]),
        ("EUR 70,000 - 90,000", [(70000, 90000, "EUR", "year")]),
        ("Compensation: 150,000 - 180,000 USD", [(150000, 180000, "USD", "year")]),
        ("Salary: USD 120,000 \u2013 140,000 per year", [(120000, 140000, "USD", "year")]),
        ("CHF 120'000 - 140'000", [(120000, 140000, "CHF", "year")]),
        # European separators
        ("€200.000 - €260.000", [(200000, 260000, "EUR", "year")]),
        ("85.000,00 € - 95.000,00 €", [(85000, 95000, "EUR", "year")]),
        ("60 000 € \u2013 80 000 €", [(60000, 80000, "EUR", "year")]),
        # Periods
        ("$150/hr", [(150, 150, "USD", "hour")]),
        ("$45/hour", [(45, 45, "USD", "hour")]),
        ("$95-$110 an hour", [(95, 110, "USD", "hour")]),
        ("$72.50/hr", [(72.5, 72.5, "USD", "hour")]),
        ("Hourly rate: $45 - $55", [(45, 55, "USD", "hour")]),
        ("$45 - $65", [(45, 65, "USD", "hour")]),
        ("$22k/month", [(22000, 22000, "USD", "month")]),
        ("$9,500 - $12,000 monthly", [(9500, 12000, "USD", "month")]),
        ("Monthly salary: $9,500 - $12,000", [(9500, 12000, "USD", "month")]),
        # "Gross" or "net" between the amount and its period
        ("13 500 - 14 650 PLN gross monthly", [(13500, 14650, "PLN", "month")]),
        ("$9,500 net per month", [(9500, 9500, "USD", "month")]),
        # A period after each amount, and a comma before "to"
        ("$24.50/hr - $33/hr", [(24.5, 33, "USD", "hour")]),
        ("from $152,000/year to $261,000/year", [(152000, 261000, "USD", "year")]),
        ("a salary range of $159,000, to $230,000.", [(159000, 230000, "USD", "year")]),
        ("$50/hr and $60/hr", [(50, 50, "USD", "hour"), (60, 60, "USD", "hour")]),
        ("$150k and $180k", [(150000, 150000, "USD", "year"), (180000, 180000, "USD", "year")]),
        # The period after "and" belongs to the second amount only
        (
            "$120,000 and $1,500 per month",
            [(120000, 120000, "USD", "year"), (1500, 1500, "USD", "month")],
        ),
        ("£550 per day", [(550, 550, "GBP", "day")]),
        ("$3,000/week", [(3000, 3000, "USD", "week")]),
        # Not money, or money in the second half only
        ("Level 3 - $150,000", [(150000, 150000, "USD", "year")]),
        ("401(k) with 4% match", []),
        ("Founded in 2015 with 250 employees", []),
        ("", []),
    ],
)
def test_parse_ranges(text, expected):
    assert ranges(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "$260,000 - $300,000 + $50,000 equity",
        "$260,000 - $300,000 base, $60,000 signing bonus",
        "$260,000 - $300,000 plus $75,000 in RSUs",
        "We offer a sign-on bonus of $20,000 and a salary of $260,000-$300,000",
        "Relocation assistance up to $10,000. Salary $260k\u2013$300k",
        "Base: $260,000 - $300,000\nLearning stipend: $1,500 per year",
        "$260,000 - $300,000. Home office budget: $2,000",
        "$260,000 - $300,000 and a $500/month wellness stipend",
        "Backed by $10B in funding. $260,000 - $300,000",
        "Raised a $1.5 billion round and $5M ARR. $260,000 - $300,000",
        "The base pay range (excluding bonus): $260k-$300k",
        "Home office: up to $1,000. Salary: $260,000 - $300,000",
    ],
)
def test_amounts_that_arent_base_pay_are_skipped(text):
    assert ranges(text) == [(260000, 300000, "USD", "year")]


@pytest.mark.parametrize(
    "text",
    [
        "$152,405\u2014$179,300,152 USD",  # a typo, too large to be pay
        "$2,000 annual learning budget",
        "$50 gift card",
        # Perks without a period read as hourly rates unless they're recognized.
        "- A weekly lunch stipend of $60/\u00a350 or the same in your currency",
        "- A monthly phone stipend of $60 or \u20ac55",
        "- A phone stipend of $60/\u00a350 or the same in your currency",
        # 1,000 and up without a period is yearly, so too small to be pay
        "Up to $1,000 for your home office setup",
        "- Everyone gets a $800 home office stipend",
        "- $350 Quarterly Fitness Stipend",
        "- $1,200 a month housing stipend",
        # Revenue figures in sales postings
        "Close deals of $40k\u2013$120k ARR",
        "Accounts above $250k ACV",
    ],
)
def test_amounts_that_arent_pay_give_nothing(text):
    assert pay.parse(text) == []


@pytest.mark.parametrize(
    "text",
    [
        "$150,000 - $180,000 excluding annual bonus",
        "$150,000 - $180,000 base salary and equity",
        "$150,000 - $180,000 per year, plus stock options",
        "$150,000 - $180,000\nAnnual learning stipend",
        "Salary, bonus and equity\n$150,000 - $180,000",
    ],
)
def test_pay_next_to_words_about_extras_is_kept(text):
    assert ranges(text) == [(150000, 180000, "USD", "year")]


@pytest.mark.parametrize("text", ["$185,000 - $2M equity grant", "$185,000 USD - $2M equity grant"])
def test_a_second_amount_in_millions_isnt_the_top_of_a_range(text):
    assert ranges(text) == [(185000, 185000, "USD", "year")]


@pytest.mark.parametrize(
    ("yearly", "currency", "plausible"),
    [
        (9_999, "USD", False),
        (10_000, "USD", True),
        (5_000_000, "USD", True),
        (5_000_001, "USD", False),
        (5_000_001, "JPY", True),
    ],
)
def test_plausible_bounds(yearly, currency, plausible):
    assert pay.plausible(Pay(yearly, yearly, currency, "year")) is plausible


def test_large_unit_currencies_keep_millions():
    assert ranges("¥8,000,000 - ¥12,000,000") == [(8000000, 12000000, "JPY", "year")]
    assert ranges("₹15,00,000 - ₹25,00,000") == [(1500000, 2500000, "INR", "year")]
    # A currency the parser has no table entry for gets no upper bound either.
    assert ranges("KRW 85,000,000 - 110,000,000") == [(85000000, 110000000, "KRW", "year")]
    assert pay.plausible(Pay(1_600_000, 1_900_000, "HUF", "month"))
    assert not pay.plausible(Pay(1_600_000, 1_900_000, "USD", "month"))


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        # Any three-letter code, without a list of them.
        ("$2,100,000—$2,600,000 TWD", [(2100000, 2600000, "TWD", "year")]),
        ("NT$1,800,000 - NT$2,200,000", [(1800000, 2200000, "TWD", "year")]),
        ("RON 18,000 - 22,000 per month", [(18000, 22000, "RON", "month")]),
        # A code before a symbol
        ("Pay: CAD $40-55/hour", [(40, 55, "CAD", "hour")]),
        ("USD $150,000 - $180,000", [(150000, 180000, "USD", "year")]),
        # "¥" is yen unless a code says yuan.
        ("¥650,000—¥900,000 CNY", [(650000, 900000, "CNY", "year")]),
        ("¥650,000 to ¥900,000 RMB per year", [(650000, 900000, "CNY", "year")]),
        ("¥7,000,000 - ¥9,000,000", [(7000000, 9000000, "JPY", "year")]),
        # A bare "$" takes the dollar of the country its label names.
        ("CAN base salary range: $150,000 - $180,000", [(150000, 180000, "CAD", "year")]),
        ("Canada: $150,000 - $180,000", [(150000, 180000, "CAD", "year")]),
        ("CAD base salary: $150,000 - $180,000", [(150000, 180000, "CAD", "year")]),
        ("Australia: $150,000 - $180,000", [(150000, 180000, "AUD", "year")]),
        ("California: $150,000 - $180,000", [(150000, 180000, "USD", "year")]),
        ("US and Canada: $150,000 - $180,000", [(150000, 180000, "USD", "year")]),
        # Capitals that aren't currencies
        ("$150,000 - $180,000 USA", [(150000, 180000, "USD", "year")]),
        ("$150,000 - $180,000 PER YEAR", [(150000, 180000, "USD", "year")]),
        ("Founded by 3 graduates in 2011", []),
    ],
)
def test_currencies(text, expected):
    assert ranges(text) == expected


def test_a_code_doesnt_take_the_next_lines_label():
    text = "Remote: $150,000 - $180,000\nNYC: $170,000 - $200,000"
    assert [(p.label, p.currency) for p in pay.parse(text)] == [
        ("Remote", "USD"),
        ("NYC", "USD"),
    ]


@pytest.mark.parametrize(
    ("text", "ote"),
    [
        ("OTE $280,000 - $340,000", [True]),
        ("$200k OTE", [True]),
        ("On-target earnings: $200,000 - $240,000", [True]),
        ("Base salary: $100k-$120k (OTE: $200k-$240k)", [False, True]),
        (
            "The expected annual base salary range for this role is $164,500 - $210,000. "
            "This role is also eligible for sales commissions, with an annual on-target "
            "earnings (OTE) range of $235,000 - $300,000.",
            [False, True],
        ),
        ("$150,000 - $180,000", [False]),
        # Whichever of OTE and base the label mentions last decides.
        ("OTE details below; base salary: $100,000 - $120,000", [False]),
        ("Base pay sits below OTE: $200,000 - $240,000", [True]),
        # "Base + Commission" says what OTE is made of.
        (
            "On-target earnings (Base + Commission)\n$180,000 - $220,000\n"
            "Base salary\n$100,000 - $120,000",
            [True, False],
        ),
    ],
)
def test_ote(text, ote):
    assert [p.ote for p in pay.parse(text)] == ote


def test_tier_labels():
    text = "SF/NYC: $220,000-$300,000; all other US locations: $185,000 to $255,000"
    assert [p.label for p in pay.parse(text)] == ["SF/NYC", "all other US locations"]
    text = "Zone 1\n$200,000\u2014$250,000 USD\nZone 2\n$180,000\u2014$220,000 USD"
    assert [p.label for p in pay.parse(text)] == ["Zone 1", "Zone 2"]
    text = "Zone A (CA, NY): $260,000-$320,000\nZone B (TN, TX): $200,000-$240,000"
    assert [p.label for p in pay.parse(text)] == ["Zone A (CA, NY)", "Zone B (TN, TX)"]


@pytest.mark.parametrize(
    ("amount", "period", "yearly"),
    [
        (100, "hour", 208000),  # 40 hours x 52 weeks
        (500, "day", 130000),  # 260 working days
        (2000, "week", 104000),
        (10000, "month", 120000),
        (150000, "year", 150000),
        (30.25, "hour", 62920),
    ],
)
def test_annualize(amount, period, yearly):
    assert pay.annualize(amount, period) == yearly


def test_pay_validation():
    with pytest.raises(ValueError, match="period"):
        Pay(1, 2, "USD", "fortnight")
    with pytest.raises(ValueError, match="above max"):
        Pay(3, 2, "USD", "year")
    with pytest.raises(ValueError, match="negative"):
        Pay(-1, 2, "USD", "year")
    assert Pay(30.25, 35.5, "USD", "hour").yearly_max == 73840


def test_pay_min_can_be_zero():
    assert Pay(0, 150000, "USD", "year").yearly_max == 150000


@pytest.mark.parametrize(
    ("currency", "note"),
    [
        ("USD", "$150,000-$180,000/yr"),
        ("EUR", "\u20ac150,000-\u20ac180,000/yr"),
        ("GBP", "\u00a3150,000-\u00a3180,000/yr"),
        ("CAD", "CAD 150,000-CAD 180,000/yr"),
    ],
)
def test_describe_writes_the_currency(currency, note):
    assert pay.describe(Pay(150000, 180000, currency, "year")) == note


# --- figure() -----------------------------------------------------------------


def job(pay_text="", structured=()):
    return Job(
        board="greenhouse",
        board_token="initech",
        external_id="1",
        company="Initech",
        title="Software Engineer",
        url="https://example.com/jobs/1",
        pay=tuple(structured),
        pay_text=pay_text,
    )


def make_prefs(currency="USD", metros=(), regions=(), country="US"):
    base = prefs.Prefs()
    return dataclasses.replace(
        base,
        search=dataclasses.replace(base.search, currency=currency),
        location=dataclasses.replace(
            base.location, metros=list(metros), regions=list(regions), country=country
        ),
    )


@pytest.mark.parametrize(
    ("text", "yearly", "note"),
    [
        ("$150,000 - $180,000", 180000, "$150,000-$180,000/yr"),
        ("$75/hr", 156000, "$75/hr, about $156,000/yr"),
        ("$72.50/hr", 150800, "$72.50/hr, about $150,800/yr"),
        ("$12,000/month", 144000, "$12,000/mo, about $144,000/yr"),
        ("", None, "pay not listed"),
        ("Competitive salary and equity", None, "pay not listed"),
        ("€80.000 - €95.000", None, "pay listed in EUR, not USD"),
        # Base counts when both are listed; OTE alone counts and says so.
        ("Base: $100k-$120k\nOTE: $200k-$240k", 120000, "$100,000-$120,000/yr"),
        ("OTE $200,000 - $240,000", 240000, "OTE $200,000-$240,000/yr, base not listed"),
        # Ranges in the user's currency win when several are listed.
        (
            "US: $160,000 - $200,000\nCanada: $180,000 - $220,000 CAD",
            200000,
            "$160,000-$200,000/yr",
        ),
    ],
)
def test_figure(text, yearly, note):
    figure = pay.figure(job(text), make_prefs())
    assert (figure.yearly, figure.note) == (yearly, note)


TIERS = (
    "San Francisco Bay Area, New York City: $200,000 - $250,000\n"
    "Austin, Denver, Chicago: $180,000 - $225,000\n"
    "Zone C (TX, GA, NC): $170,000 - $210,000\n"
    "All other US locations: $160,000 - $200,000"
)


@pytest.mark.parametrize(
    ("metros", "regions", "yearly"),
    [
        (["SF Bay Area"], [], 250000),  # the user's metro
        (["NYC"], ["NY"], 250000),
        (["Austin"], ["TX"], 225000),  # metro beats region
        ([], ["GA"], 210000),  # the user's region
        ([], ["WA"], 200000),  # catch-all
        ([], [], 200000),
    ],
)
def test_figure_picks_the_users_tier(metros, regions, yearly):
    assert pay.figure(job(TIERS), make_prefs(metros=metros, regions=regions)).yearly == yearly


def test_unknown_tiers_use_the_lowest():
    text = "Zone 1: $230,000-$290,000\nZone 2: $195,000-$245,000"
    figure = pay.figure(job(text), make_prefs())
    assert (figure.yearly, figure.note) == (245000, "$195,000-$245,000/yr (lowest of 2 ranges)")


def test_unlabeled_ranges_use_the_lowest():
    text = "$180,000—$230,000 USD\n$160,000—$205,000 USD"
    assert pay.figure(job(text), make_prefs()).yearly == 205000


@pytest.mark.parametrize(
    ("text", "yearly"),
    [
        ("Level 1: $95,000 - $125,000\nLevel 2: $115,000 - $150,000", 150000),
        (
            "Analyst/Level I: $90,000 - $120,000 per year\n"
            "Analyst/Level II: $110,000 - $140,000 per year",
            140000,
        ),
        ("Grade 3: $28.00 - $34.00\nGrade 4: $33.00 - $41.00", 85280),
        (
            "Hourly Bachelor's Pay\n$52 USD\nHourly Master's Pay\n$61 USD\nHourly PhD Pay\n$73 USD",
            151840,
        ),
        (
            "Senior Engineer: $170,000 - $205,000\nStaff Engineer: $200,000 - $245,000",
            245000,
        ),
        # A range for the role that spans the levels listed below it
        (
            "The starting cash range for this role is $140,000 - $230,000.\n"
            "- Engineer II: $140,000 - $170,000\n"
            "- Senior Engineer: $170,000 - $200,000\n"
            "- Staff Engineer: $200,000 - $230,000",
            230000,
        ),
    ],
)
def test_level_tiers_use_the_highest(text, yearly):
    assert pay.figure(job(text), make_prefs()).yearly == yearly


@pytest.mark.parametrize(
    ("text", "yearly"),
    [
        # Zones are places, even unrecognized ones.
        ("Zone 1, Level 2: $150,000 - $190,000\nZone 2, Level 2: $135,000 - $170,000", 170000),
        # "Based on level of experience" says how a range is applied, not which tier.
        (
            "Base salary based on level of experience\n$100,000 - $125,000\n"
            "Base salary in our second region based on level of experience\n$90,000 - $115,000",
            115000,
        ),
    ],
)
def test_tiers_that_arent_levels_use_the_lowest(text, yearly):
    assert pay.figure(job(text), make_prefs()).yearly == yearly


def test_levels_within_the_users_location_tier():
    structured = [
        Pay(170000, 210000, "USD", "year", label="Senior - San Francisco"),
        Pay(210000, 260000, "USD", "year", label="Staff - San Francisco"),
        Pay(150000, 185000, "USD", "year", label="Senior - all other US locations"),
        Pay(185000, 230000, "USD", "year", label="Staff - all other US locations"),
    ]
    figure = pay.figure(job("", structured), make_prefs(regions=["OH"]))
    assert figure.yearly == 230000
    assert figure.note == (
        "$185,000-$230,000/yr (highest of 2 levels: Staff - all other US locations)"
    )
    assert pay.figure(job("", structured), make_prefs(metros=["SF Bay Area"])).yearly == 260000


def test_levels_within_the_users_country_tier():
    structured = [
        Pay(150000, 185000, "USD", "year", label="Senior - United States"),
        Pay(185000, 230000, "USD", "year", label="Staff - United States"),
    ]
    assert pay.figure(job("", structured), make_prefs()).yearly == 230000


def test_figure_note_names_the_users_tier():
    figure = pay.figure(job(TIERS), make_prefs(metros=["Austin"]))
    assert figure.note == "$180,000-$225,000/yr (Austin, Denver, Chicago)"


def test_tier_for_the_users_country_beats_unlabeled():
    structured = [
        Pay(150000, 180000, "USD", "year", label="United States"),
        Pay(120000, 140000, "USD", "year"),
    ]
    assert pay.figure(job("", structured), make_prefs()).yearly == 180000


def test_tier_for_another_country_ranks_below_unlabeled():
    structured = [
        Pay(200000, 250000, "USD", "year", label="United Kingdom"),
        Pay(150000, 180000, "USD", "year"),
    ]
    assert pay.figure(job("", structured), make_prefs()).yearly == 180000


def test_tier_for_somewhere_else_ranks_below_unlabeled():
    text = "SF/NYC: $220,000-$300,000; Standard: $150,000-$190,000"
    assert pay.figure(job(text), make_prefs()).yearly == 190000


def test_metro_not_in_table_matches_by_name():
    text = "Boise: $140,000 - $170,000\nAll other locations: $120,000 - $150,000"
    assert pay.figure(job(text), make_prefs(metros=["Boise"])).yearly == 170000


def test_structured_pay_comes_first():
    structured = [Pay(140000, 160000, "USD", "year")]
    figure = pay.figure(job("$300,000 - $400,000", structured), make_prefs())
    assert figure.yearly == 160000
    assert figure.note == "$140,000-$160,000/yr"


def test_structured_tiers_use_labels():
    structured = [
        Pay(200000, 240000, "USD", "year", label="Tier 1: San Francisco, Seattle"),
        Pay(170000, 205000, "USD", "year", label="Tier 2: everywhere else in the US"),
    ]
    assert pay.figure(job("", structured), make_prefs(metros=["Seattle"])).yearly == 240000


def test_user_currency_other_than_usd():
    text = "£60,000 - £75,000 per annum"
    figure = pay.figure(job(text), make_prefs(currency="GBP", country="GB"))
    assert (figure.yearly, figure.note) == (75000, "£60,000-£75,000/yr")


def test_structured_pay_with_the_wrong_period_is_set_aside():
    from jobsearch.boards.base import Job
    from jobsearch.prefs import Prefs

    job = Job(
        board="lever", board_token="initech", external_id="initech:1", company="Initech",
        title="Engineer", url="https://jobs.example.com/1",
        pay=(Pay(145000, 161000, "USD", "week"),),
    )  # fmt: skip
    assert pay.figure(job, Prefs()).yearly is None
    assert "mislabeled" in pay.figure(job, Prefs()).note

    with_text = Job(**{**job.__dict__, "pay_text": "$145,000 - $161,000 a year"})
    assert pay.figure(with_text, Prefs()).yearly == 161000


def test_remote_worker_gets_their_home_states_pay_tier():
    from jobsearch.boards.base import Job
    from jobsearch.prefs import Prefs, from_dict

    tiers = (
        Pay(150000, 180000, "USD", "year", label="Washington"),
        Pay(130000, 160000, "USD", "year", label="Colorado"),
    )
    job = Job(
        board="ashby", board_token="initech", external_id="initech:1", company="Initech",
        title="Engineer", url="https://jobs.example.com/1", pay=tiers,
    )  # fmt: skip
    in_washington = from_dict({"location": {"home_region": "WA", "remote": "country"}})
    assert pay.figure(job, in_washington).yearly == 180000
    # With no home given, the lowest tier counts, since another may not apply.
    assert pay.figure(job, Prefs()).yearly == 160000


def test_home_metros_tier_beats_its_regions():
    from jobsearch.prefs import from_dict

    structured = [
        Pay(200000, 250000, "USD", "year", label="Seattle"),
        Pay(170000, 210000, "USD", "year", label="Rest of Washington"),
    ]
    in_seattle = from_dict({"location": {"home_metro": "Seattle", "remote": "country"}})
    assert pay.figure(job("", structured), in_seattle).yearly == 250000


@pytest.mark.parametrize(
    ("text", "certain"),
    [
        ("$150,000 - $180,000", True),
        ("Base: $100k-$120k\nOTE: $200k-$240k", False),  # two figures: which is base?
        ("Zone 1: $230,000-$290,000\nZone 2: $195,000-$245,000", False),
        ("Level 1: $95,000 - $125,000\nLevel 2: $115,000 - $150,000", False),
        ("$150,000 - $180,000 USD\n$150,000 - $180,000 CAD", True),  # one in your currency
        ("$150,000 - $180,000\nSan Francisco: $150,000 - $180,000", True),  # the same figure
        ("Zone 1: $90,000 - $102,000\nZone 2: $90,000 - $100,000", True),  # within 2%
        # A yearly reading beside a shorter period word may be a monthly rate.
        ("Salary 9 500 - 12 000 USD, paid monthly", False),
        ("$72.50/hr", True),  # read as hourly already
    ],
)
def test_figure_says_when_another_reading_is_possible(text, certain):
    assert pay.figure(job(text), make_prefs()).certain is certain


def test_structured_pay_isnt_doubted_for_a_period_word():
    structured = (Pay(150000, 180000, "USD", "year"),)
    figure = pay.figure(job("Paid monthly", structured), make_prefs())
    assert figure.certain
