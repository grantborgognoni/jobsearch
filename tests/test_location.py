import pytest

from jobsearch import location
from jobsearch.boards.base import Job
from jobsearch.prefs import Location


def job(*locations, workplace=None):
    return Job(
        board="greenhouse",
        board_token="initech",
        external_id="1",
        company="Initech",
        title="Software Engineer",
        url="https://example.com/jobs/1",
        locations=locations,
        workplace=workplace,
    )


def summary(text, workplace=None):
    """Each place as (remote, countries, regions, excluded, metro or city)."""
    return [
        (
            p.remote,
            "".join(sorted(p.countries)) if len(p.countries) < 4 else "many",
            ",".join(sorted(p.regions)),
            ",".join(sorted(p.excluded)),
            p.metro or p.city,
        )
        for p in location.parse(text, workplace)
    ]


def test_all_states_and_dc():
    assert len(location.STATES) == 51
    assert location.STATES["DC"] == "District of Columbia"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Remote - US", [(True, "US", "", "", None)]),
        ("Remote, United States", [(True, "US", "", "", None)]),
        ("Remote (U.S.)", [(True, "US", "", "", None)]),
        ("US-Remote", [(True, "US", "", "", None)]),
        ("Remote (Canada)", [(True, "CA", "", "", None)]),
        ("US-Remote, excluding CA and NY", [(True, "US", "", "CA,NY", None)]),
        ("Remote, US (excluding Alaska and Hawaii)", [(True, "US", "", "AK,HI", None)]),
        ("Remote US, TN excluded", [(True, "US", "", "TN", None)]),
        ("Remote (US) - not hiring in TN, AK", [(True, "US", "", "AK,TN", None)]),
        ("Remote (TN, GA, TX)", [(True, "US", "GA,TN,TX", "", None)]),
        ("Remote - Tennessee", [(True, "US", "TN", "", None)]),
        ("Remote - North America", [(True, "CAMXUS", "", "", None)]),
        ("Remote, EMEA", [(True, "many", "", "", None)]),
        ("Ontario - Remote", [(True, "CA", "ON", "", None)]),
        ("Anywhere", [(True, "", "", "", None)]),
        ("Remote", [(True, "", "", "", None)]),
        ("Hybrid - San Francisco, CA", [(False, "US", "CA", "", "San Francisco Bay Area")]),
        ("New York, NY", [(False, "US", "NY", "", "New York City")]),
        ("Jersey City, NJ", [(False, "US", "NJ", "", "New York City")]),
        ("Washington, DC", [(False, "US", "DC", "", "Washington DC")]),
        ("Seattle, Washington", [(False, "US", "WA", "", "Seattle")]),
        ("Cambridge, MA", [(False, "US", "MA", "", "Boston")]),
        ("Kansas City, MO", [(False, "US", "MO", "", "Kansas City")]),
        ("Portland, ME", [(False, "US", "ME", "", "portland")]),
        ("Boise, ID", [(False, "US", "ID", "", "boise")]),
        ("New Orleans, LA", [(False, "US", "LA", "", "new orleans")]),
        ("London, UK", [(False, "GB", "", "", "london")]),
        ("Cambridge, UK", [(False, "GB", "", "", "cambridge")]),
        ("London, ON", [(False, "CA", "ON", "", "london")]),
        ("Toronto", [(False, "CA", "ON", "", "toronto")]),
        (
            "SF or NYC",
            [
                (False, "US", "CA", "", "San Francisco Bay Area"),
                (False, "US", "NY", "", "New York City"),
            ],
        ),
        (
            "LA or SF",
            [
                (False, "US", "CA", "", "Los Angeles"),
                (False, "US", "CA", "", "San Francisco Bay Area"),
            ],
        ),
        (
            "Remote - SF/NYC",
            [
                (True, "US", "CA", "", "San Francisco Bay Area"),
                (True, "US", "NY", "", "New York City"),
            ],
        ),
        (
            "San Francisco, CA | Remote (US)",
            [(False, "US", "CA", "", "San Francisco Bay Area"), (True, "US", "", "", None)],
        ),
        ("Remote - US or Canada", [(True, "US", "", "", None), (True, "CA", "", "", None)]),
        (
            "New York, NY; Austin, TX",
            [(False, "US", "NY", "", "New York City"), (False, "US", "TX", "", "Austin")],
        ),
        ("United States", [(True, "US", "", "", None)]),
    ],
)
def test_parse(text, expected):
    assert summary(text) == expected


@pytest.mark.parametrize(
    ("text", "workplace", "kinds"),
    [
        ("Remote - US", None, ["remote"]),
        ("Hybrid - Remote OK", None, ["hybrid"]),
        ("On-site - Austin, TX", None, ["onsite"]),
        ("Austin, TX", None, [None]),
        # Words in a place's own text win over the board's flag for the job.
        ("Remote - US", "hybrid", ["remote"]),
        ("Austin, TX", "remote", ["remote"]),
        ("Austin, TX | Remote - US", "onsite", ["onsite", "remote"]),
    ],
)
def test_workplace(text, workplace, kinds):
    assert [p.workplace for p in location.parse(text, workplace)] == kinds


def test_remote_ok_is_not_oklahoma():
    assert summary("Hybrid - Remote OK") == [(False, "", "", "", None)]


def test_home_resolves_names():
    user = location.home(
        Location(country="usa", regions=["California", "wa", "Bavaria"], metros=["SF", "Boise"])
    )
    assert user.country == "US"
    assert user.regions == {"CA", "WA"}
    assert user.other_regions == ("bavaria",)
    assert user.metros == {"San Francisco Bay Area"}
    assert user.other_metros == ("boise",)


DEFAULT = Location()  # remote roles in the US, no on-site
AUSTIN = Location(metros=["Austin"], regions=["TX"])
CA_HOME = Location(home_region="CA")  # lives in California, remote only
ANYWHERE = Location(remote="anywhere")
NO_REMOTE = Location(metros=["San Francisco Bay Area"], remote="none")


@pytest.mark.parametrize(
    ("locations", "workplace", "prefs", "keep", "reason"),
    [
        (["Remote - US"], None, DEFAULT, True, "remote, US"),
        (["Remote (Canada)"], None, DEFAULT, False, "remote, Canada, not open in US"),
        (["Remote (Canada)"], None, ANYWHERE, True, "remote, Canada"),
        (["Remote, EMEA"], None, DEFAULT, False, "remote, EMEA, not open in US"),
        (["Remote - North America"], None, DEFAULT, True, "remote, North America"),
        (["Anywhere"], None, DEFAULT, True, "remote, anywhere"),
        (["Remote"], None, DEFAULT, True, "remote, where not stated"),
        (["Remote - US"], None, NO_REMOTE, False, "remote, US, and remote is off"),
        (["United States"], None, DEFAULT, True, "US, workplace not stated"),
        ([], None, DEFAULT, True, "location not stated"),
        ([], "remote", DEFAULT, True, "remote, where not stated"),
        # State lists are notes without a home region, and enforced with one.
        (["US-Remote, excluding CA and NY"], None, DEFAULT, True, "remote, US (not CA, NY)"),
        (
            ["US-Remote, excluding CA and NY"],
            None,
            CA_HOME,
            False,
            "remote, US (not CA, NY), not open in CA where you live",
        ),
        (["Remote (TN, GA, TX)"], None, AUSTIN, True, "remote, US (only GA, TN, TX)"),
        (
            ["Remote (TN, GA, TX)"],
            None,
            CA_HOME,
            False,
            "remote, US (only GA, TN, TX), not open in CA where you live",
        ),
        (["Remote - California"], None, CA_HOME, True, "remote, US (only CA)"),
        (["Remote - US"], None, CA_HOME, True, "remote, US"),
        # On-site and hybrid: only in the user's metros or regions.
        (["Austin, TX"], None, AUSTIN, True, "on-site in Austin, one of your metros"),
        (["Round Rock, Texas"], None, AUSTIN, True, "on-site in Austin, one of your metros"),
        (["Dallas, TX"], "onsite", AUSTIN, True, "on-site in Dallas-Fort Worth, in your regions"),
        (["Austin, TX"], None, DEFAULT, False, "on-site in Austin, not one of your metros"),
        (
            ["Hybrid - San Francisco, CA"],
            None,
            NO_REMOTE,
            True,
            "hybrid in San Francisco Bay Area, one of your metros",
        ),
        (
            ["Hybrid - San Francisco, CA"],
            None,
            Location(regions=["CA"]),
            True,
            "hybrid in San Francisco Bay Area, in your regions",
        ),
        (["London, UK"], None, AUSTIN, False, "on-site in London, UK, not one of your metros"),
        (
            ["SF or NYC"],
            None,
            AUSTIN,
            False,
            "on-site in San Francisco Bay Area or New York City, not one of your metros",
        ),
        (["Hybrid - Remote OK"], None, DEFAULT, False, "hybrid, city not stated"),
        (["United States"], "hybrid", DEFAULT, False, "hybrid in US, city not stated"),
        # Remote tied to a city is judged like a hybrid role there.
        (
            ["Remote - SF/NYC"],
            None,
            DEFAULT,
            False,
            "remote near San Francisco Bay Area or New York City, not one of your metros",
        ),
        # "none" means no remote work at all, even near one of the user's metros.
        (
            ["Remote - SF/NYC"],
            None,
            NO_REMOTE,
            False,
            "remote near San Francisco Bay Area, and remote is off (and 1 other location)",
        ),
        (
            ["New York, NY"],
            "remote",
            DEFAULT,
            False,
            "remote near New York City, not one of your metros",
        ),
        # Any acceptable place keeps the role.
        (["San Francisco, CA | Remote (US)"], None, DEFAULT, True, "remote, US"),
        (["Seattle, WA", "Remote - US"], None, DEFAULT, True, "remote, US"),
        (
            ["Staff; Remote-Friendly, United States; San Francisco, CA | Seattle, WA"],
            None,
            DEFAULT,
            True,
            "remote, US",
        ),
        (["Remote - US or Canada"], None, DEFAULT, True, "remote, US"),
        (
            ["Toronto | Canada"],
            None,
            DEFAULT,
            False,
            "on-site in Toronto, Canada, not one of your metros",
        ),
        # Unreadable text is kept, unless the user names it.
        (
            ["Multiple Locations"],
            None,
            DEFAULT,
            True,
            "location not recognized: Multiple Locations",
        ),
        (["Boise"], None, Location(metros=["Boise"]), True, "on-site in Boise, one of your metros"),
        (
            ["Pocatello"],
            None,
            Location(metros=["Pocatello"]),
            True,
            "in Pocatello, one of your places",
        ),
        (
            ["Boise, ID"],
            None,
            Location(metros=["Boise"]),
            True,
            "on-site in Boise, one of your metros",
        ),
        (["Boise, ID"], None, DEFAULT, False, "on-site in Boise, not one of your metros"),
    ],
)
def test_judge(locations, workplace, prefs, keep, reason):
    verdict = location.judge(job(*locations, workplace=workplace), prefs)
    assert (verdict.keep, verdict.reason) == (keep, reason)


def test_named_for_pay_tiers():
    named = location.named("SF/NYC")
    assert named.metros == {"San Francisco Bay Area", "New York City"}
    assert named.regions == frozenset()
    assert location.named("Zone B (TN, TX, FL)").regions == {"TN", "TX", "FL"}
    assert location.named("Canada").countries == {"CA"}


def verdict(locations, prefs, workplace=None):
    v = location.judge(job(*locations, workplace=workplace), prefs)
    return v.keep, v.uncertain


# --- Where the user lives is separate from where they'd work --------------------

OHIO_REMOTE = Location(home_region="OH")  # lives in Ohio, wants remote roles only
BROOKLYN = Location(home_region="NY", home_metro="New York", metros=["New York"])
ONTARIO = Location(country="CA", home_region="ON")


def test_living_in_a_state_doesnt_accept_office_jobs_there():
    assert verdict(["Cleveland, OH"], OHIO_REMOTE) == (False, False)
    assert verdict(["Hybrid - Columbus, Ohio"], OHIO_REMOTE) == (False, False)
    assert verdict(["Remote - Ohio"], OHIO_REMOTE) == (True, False)


def test_regions_are_whole_states_to_commute_within():
    commuter = Location(home_region="NJ", regions=["NJ"])
    assert verdict(["Princeton, NJ"], commuter, "hybrid") == (True, False)
    assert verdict(["Princeton, NJ"], Location(home_region="NJ")) == (False, False)


def test_home_metro_alone_implies_its_states():
    user = location.home(Location(home_metro="Chicago"))
    assert user.home_metro == "Chicago"
    assert user.home_regions == {"IL"}
    assert location.home(Location(home_region="Texas")).home_regions == {"TX"}


# --- Remote roles limited to some states -----------------------------------------


@pytest.mark.parametrize(
    ("posted", "keep"),
    [
        ("Vermont - Remote", False),
        ("Remote (NY, PA)", True),
        ("Remote, US (excluding New York)", False),
        ("Remote - Pacific Northwest", False),
        ("Remote - Mid-Atlantic", True),
        ("Remote (Contiguous US)", True),
    ],
)
def test_state_limited_remote_needs_the_users_state(posted, keep):
    assert verdict([posted], BROOKLYN) == (keep, False)


def test_state_limited_remote_without_a_home_region_is_kept_with_a_note():
    v = location.judge(job("Vermont - Remote"), DEFAULT)
    assert (v.keep, v.uncertain, v.reason) == (True, False, "remote, US (only VT)")


# --- Parsing ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        # A state code after "Remote -" is the state; "Remote OK" means remote is fine.
        ("Remote - AZ", [(True, "US", "AZ", "", None)]),
        ("Remote OK", [(True, "", "", "", None)]),
        # Codes that are both a state and a country follow the rest of the text.
        ("CA - Vancouver", [(False, "CA", "BC", "", "vancouver")]),
        ("DE - Berlin", [(False, "DE", "", "", "berlin")]),
        ("IN - Pune", [(False, "IN", "", "", "pune")]),
        ("AR-Argentina-Remote", [(True, "AR", "", "", None)]),
        ("Fishers, IN", [(False, "US", "IN", "", "fishers")]),
        ("CA - Remote", [(True, "US", "CA", "", None)]),
        ("Toronto, CAN", [(False, "CA", "ON", "", "toronto")]),
        ("PL - Gdansk", [(False, "PL", "", "", "gdansk")]),
        # Lists of places separated by commas.
        (
            "ATL, BOS, PHX",
            [
                (False, "US", "GA", "", "Atlanta"),
                (False, "US", "MA", "", "Boston"),
                (False, "US", "AZ", "", "Phoenix"),
            ],
        ),
        ("Denver, US-Remote", [(False, "US", "CO", "", "Denver"), (True, "US", "", "", None)]),
        ("Madrid, Lisbon", [(False, "ES", "", "", "madrid"), (False, "PT", "", "", "lisbon")]),
        ("Austin, Texas, United States", [(False, "US", "TX", "", "Austin")]),
        ("Rochester, New York", [(False, "US", "NY", "", "rochester")]),
        ("Brooklyn, New York", [(False, "US", "NY", "", "New York City")]),
        ("Novi, Mi, USA", [(False, "US", "MI", "", "novi")]),
    ],
)
def test_parse_codes_and_lists(text, expected):
    assert summary(text) == expected


def test_a_city_and_a_country_wide_remote_option_are_two_places():
    assert verdict(["Denver, US-Remote"], OHIO_REMOTE) == (True, False)
    assert verdict(["Denver, US-Remote"], NO_REMOTE) == (False, False)


# --- Each listed option is judged on its own ------------------------------------


@pytest.mark.parametrize("board", ["onsite", "hybrid"])
def test_a_remote_option_counts_whatever_the_board_says(board):
    assert verdict(["Boulder, CO", "US / Remote"], OHIO_REMOTE, board) == (True, False)
    assert verdict(["Boulder, CO or Remote"], OHIO_REMOTE, board) == (True, False)
    assert verdict(["Boulder, CO"], OHIO_REMOTE, board) == (False, False)


def test_unscoped_remote_is_open_where_the_other_places_are():
    assert verdict(["Raleigh, NC | Remote"], ONTARIO) == (False, False)
    assert verdict(["Raleigh, NC | Remote"], OHIO_REMOTE) == (True, False)


def test_bare_country_next_to_its_cities_isnt_a_remote_option():
    assert verdict(["Houston, TX", "United States"], OHIO_REMOTE) == (False, False)
    assert verdict(["United States"], OHIO_REMOTE) == (True, False)


# --- Remote roles that list many cities ------------------------------------------


def test_remote_job_listing_offices_and_a_country_is_country_wide():
    posted = ["United States", "Seattle", "Miami", "Austin", "Toronto"]
    assert verdict(posted, OHIO_REMOTE, "remote") == (True, False)
    assert verdict(posted, ONTARIO, "remote") == (True, False)
    # It's remote work, so someone who wants none doesn't get it via Austin.
    assert verdict(posted, Location(metros=["Austin"], remote="none"), "remote") == (False, False)


def test_remote_job_listing_only_cities_means_living_near_one():
    assert verdict(["Seattle", "Miami"], OHIO_REMOTE, "remote") == (False, False)
    assert verdict(["Seattle", "New York"], BROOKLYN, "remote") == (True, False)
    # A list of states isn't a country-wide option.
    assert verdict(["Seattle", "Remote - Oregon"], OHIO_REMOTE, "remote") == (False, False)


def test_remote_near_a_city_in_the_home_region_is_uncertain_without_a_home_metro():
    assert verdict(["Remote - Ottawa"], ONTARIO) == (True, True)
    assert verdict(["Remote - Calgary"], ONTARIO) == (False, False)
    with_metro = Location(country="CA", home_region="ON", home_metro="Toronto")
    assert verdict(["Remote - Toronto"], with_metro) == (True, False)
    assert verdict(["Remote - Ottawa"], with_metro) == (False, False)


# --- Places the tables don't know ------------------------------------------------


@pytest.mark.parametrize(
    ("posted", "prefs", "expected"),
    [
        # A user with metros can't be told whether an unknown town is near them.
        (["Pemberton"], BROOKLYN, (True, True)),
        # A user who wants remote only doesn't want it, whatever it is: it isn't remote.
        (["Pemberton"], OHIO_REMOTE, (False, False)),
        # An unknown town in a state one of the user's metros spans might be in it.
        (["Pemberton, NJ"], BROOKLYN, (True, True)),
        (["Pemberton, WY"], BROOKLYN, (False, False)),
        # In a known foreign country, it's not near a US metro.
        (["KR - Pemberton"], BROOKLYN, (False, False)),
        # Vague text, or no location at all, says nothing either way.
        (["Various Locations"], OHIO_REMOTE, (True, True)),
        ([], OHIO_REMOTE, (True, True)),
        # A remote role that doesn't say where it's open.
        (["Remote"], OHIO_REMOTE, (True, True)),
        (["Remote - Pemberton"], OHIO_REMOTE, (True, True)),
        (["Remote"], ANYWHERE, (True, False)),
        # Something that fits outweighs something that can't be judged.
        (["Pemberton", "Remote - US"], BROOKLYN, (True, False)),
        # Unknown text beside a place that can be judged is ignored.
        (["Pemberton", "Dallas, TX"], BROOKLYN, (False, False)),
    ],
)
def test_unknown_places_are_uncertain(posted, prefs, expected):
    assert verdict(posted, prefs) == expected


def test_text_in_other_scripts_is_an_unknown_place():
    assert location.parsing._place_word("東京")
    assert location.parsing._place_word("서울")
    assert not location.parsing._place_word("+")
    assert not location.parsing._place_word("94105")
    # Whether the normalizer keeps such text or drops it, the verdict is uncertain.
    assert verdict(["東京"], BROOKLYN) == (True, True)
    assert verdict(["東京"], OHIO_REMOTE) == (True, True)
    assert verdict(["Remote - 東京"], OHIO_REMOTE) == (True, True)
