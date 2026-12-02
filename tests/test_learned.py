import tomllib

import pytest

from jobsearch import learned, location, prefs
from jobsearch.boards.base import Job
from jobsearch.learned import LearnedError, check_place, check_remote

AUSTIN = prefs.from_dict(
    {"location": {"country": "US", "home_region": "TX", "metros": ["Austin"], "remote": "none"}}
).location
NEW_YORK = prefs.from_dict(
    {"location": {"country": "US", "home_region": "NY", "metros": ["New York"]}}
).location


def job(*places, workplace=None, company="Initech"):
    return Job(
        board="greenhouse",
        board_token="initech",
        external_id="1",
        company=company,
        title="Engineer",
        url="https://example.com/jobs/1",
        locations=places,
        workplace=workplace,
    )


def knowing(*facts):
    found = learned.EMPTY
    for fact in facts:
        if isinstance(fact, learned.Remote):
            found = learned.with_remote(found, fact)
        else:
            found = learned.with_place(found, fact)
    return found


# --- Checking facts -------------------------------------------------------------


def test_a_metro_fills_in_its_state_and_country():
    fact = check_place("Smallville", metro="Austin")
    assert (fact.countries, fact.region, fact.metro) == (("US",), "TX", "Austin")


def test_the_place_given_in_the_posting_fills_in_the_state():
    fact = check_place("Smallville", given="tx", metro="none")
    assert (fact.given, fact.countries, fact.region, fact.metro) == ("region:TX", ("US",), "TX", "")


@pytest.mark.parametrize(
    ("text", "given", "country"),
    [
        ("Smallville, Canada", "country:CA", "CA"),
        ("Walldorf, Germany", "country:DE", "DE"),
        ("Leiden Outskirts, Netherlands", "country:NL", "NL"),
    ],
)
def test_a_country_that_shares_a_state_code_stays_a_country(text, given, country):
    [found] = location.places(job(text))
    assert found.given == given
    fact = check_place(found.unknown, given=found.given, metro="none")
    assert (fact.given, fact.countries, fact.region) == (given, (country,), "")


def test_a_town_learned_in_canada_doesnt_answer_for_california():
    canada = knowing(check_place("Smallville", given="country:CA", metro="none"))
    california = prefs.from_dict(
        {"location": {"country": "US", "home_region": "CA", "regions": ["CA"]}}
    ).location
    verdict = location.judge(job("Smallville, Canada"), california, canada)
    assert not verdict.keep and not verdict.uncertain
    assert canada.place("smallville", "region:CA") is None


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"countries": ["Atlantis"], "metro": "none"}, "isn't a country"),
        ({"region": "ZZ", "metro": "none"}, "isn't a US state"),
        ({"region": "OK", "metro": "Austin"}, "Austin isn't in OK"),
        ({"countries": ["CA"], "region": "TX", "metro": "none"}, "TX is in US"),
        ({"countries": ["US"], "metro": "Gotham City"}, "isn't a metro the tables know"),
        ({"given": "TX", "region": "OK", "metro": "none"}, "its region must be TX"),
        ({"given": "GB", "countries": ["IE"], "metro": "none"}, "its country must include"),
        ({"metro": "none"}, "say which country"),
        ({"not_a_place": True, "countries": ["US"]}, "has no country"),
    ],
)
def test_facts_that_dont_fit_the_tables_are_refused(kwargs, message):
    with pytest.raises(LearnedError, match=message):
        check_place("Smallville", **kwargs)


def test_one_of_the_users_own_metros_can_be_named():
    fact = check_place("Oakdale", countries=["CA"], metro="Riverton", own_metros=["Riverton"])
    assert fact.metro == "Riverton"


def test_remote_scope_needs_countries_or_anywhere():
    assert check_remote("Initech", ["usa"]).countries == ("US",)
    assert check_remote("Initech", anywhere=True).anywhere
    with pytest.raises(LearnedError):
        check_remote("Initech")


# --- The file -----------------------------------------------------------------------


def test_the_file_round_trips_and_a_new_answer_replaces_the_old(tmp_path):
    found = knowing(
        check_place("Smallville", given="TX", metro="Austin"),
        check_place("Test Site", not_a_place=True),
        check_place("ANZ", countries=["AU", "NZ"], metro="none"),
        check_remote("Initech", ["US"]),
    )
    found = learned.with_pay(
        found, [learned.PayFigure("https://example.com/jobs/1", "Initech", "Engineer", None, "USD")]
    )
    found = learned.with_place(found, check_place("Smallville", given="TX", metro="none"))
    learned.save(tmp_path, found)
    again = learned.load(tmp_path)
    assert set(again.places) == set(found.places) and len(again.places) == 3
    assert again.remote == found.remote and again.pay == found.pay
    assert again.place("smallville", "region:TX").metro == ""


def test_no_file_means_nothing_learned(tmp_path):
    assert learned.load(tmp_path) == learned.EMPTY


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ('[[place]]\nname = "Smallville"\ncountries = ["XX"]\n', "place 1: 'XX' isn't a country"),
        ('[[place]]\nname = "Smallville"\ncity = "x"\n', "unknown key 'city'"),
        ('[[pay]]\nurl = "https://example.com"\ncurrency = "USD"\nyearly = -5\n', "above 0"),
        ("[[things]]\n", "unknown section 'things'"),
        ("[[place]\n", "isn't valid TOML"),
    ],
)
def test_a_broken_file_is_reported(tmp_path, text, message):
    (tmp_path / learned.FILE).write_text(text)
    with pytest.raises(LearnedError, match=message):
        learned.load(tmp_path)


def test_the_header_explains_the_file():
    text = learned.to_text(knowing(check_remote("Initech", anywhere=True)))
    assert text.startswith("# Facts Claude recorded")
    assert tomllib.loads(text) == {"remote": [{"company": "Initech", "anywhere": True}]}


# --- Reading learned places like the tables ---------------------------------------------


def test_an_unknown_town_is_uncertain_with_its_name_and_state():
    verdict = location.judge(job("Smallville, TX"), AUSTIN)
    assert verdict.uncertain and verdict.unknown == (("smallville", "region:TX"),)


@pytest.mark.parametrize(
    ("fact", "keep", "reason"),
    [
        (check_place("Smallville", given="TX", metro="Austin"), True, "one of your metros"),
        (check_place("Smallville", given="TX", metro="none"), False, "not one of your metros"),
    ],
)
def test_a_learned_town_is_judged_like_a_known_one(fact, keep, reason):
    verdict = location.judge(job("Smallville, TX"), AUSTIN, knowing(fact))
    assert (verdict.keep, verdict.uncertain) == (keep, False)
    assert reason in verdict.reason


def test_a_town_learned_without_a_state_serves_postings_that_name_its_state():
    found = knowing(check_place("Smallville", region="TX", metro="Austin"))
    assert location.judge(job("Smallville, TX"), AUSTIN, found).keep
    assert not location.judge(job("Smallville, TX"), AUSTIN, found).uncertain
    # A town of the same name in another state is another question.
    [other] = location.places(job("Smallville, OK"), found)
    assert (other.unknown, other.given, other.metro) == ("smallville", "region:OK", None)


def test_a_town_learned_with_its_state_doesnt_answer_the_bare_name():
    found = knowing(check_place("Smallville", given="TX", metro="Austin"))
    assert location.judge(job("Smallville"), AUSTIN, found).unknown == (("smallville", ""),)


def test_words_that_arent_a_place_leave_the_rest_to_judge():
    found = knowing(check_place("Travel", not_a_place=True))
    verdict = location.judge(job("Remote (Travel Required)"), NEW_YORK)
    assert verdict.unknown == (("travel", ""),)
    verdict = location.judge(job("Remote (Travel Required)"), NEW_YORK, found)
    assert verdict.unknown == () and verdict.unstated


def test_a_learned_area_is_a_remote_scope():
    found = knowing(check_place("NAMER", countries=["US", "CA", "MX"], metro="none"))
    verdict = location.judge(job("Remote-NAMER"), NEW_YORK, found)
    assert verdict.keep and not verdict.uncertain


def test_a_learned_place_near_one_of_the_users_own_metros():
    riverton = prefs.from_dict(
        {"location": {"country": "CA", "home_region": "ON", "metros": ["Riverton"]}}
    ).location
    fact = check_place("Oakdale", given="ON", metro="Riverton", own_metros=["Riverton"])
    verdict = location.judge(job("Oakdale, ON"), riverton, knowing(fact))
    assert verdict.keep and "one of your metros" in verdict.reason


@pytest.mark.parametrize("posting", [job("Remote"), job(workplace="remote")])
def test_unstated_remote_scope_takes_the_company_s_countries(posting):
    assert location.judge(posting, NEW_YORK).unstated
    us = knowing(check_remote("Initech", ["US"]))
    verdict = location.judge(posting, NEW_YORK, us)
    assert verdict.keep and not verdict.uncertain
    assert verdict.reason == "remote, US, where Initech hires"
    abroad = knowing(check_remote("Initech", ["GB"]))
    assert not location.judge(posting, NEW_YORK, abroad).keep


def test_a_stated_scope_wins_over_the_company_s():
    abroad = knowing(check_remote("Initech", ["GB"]))
    assert location.judge(job("Remote - US"), NEW_YORK, abroad).keep
