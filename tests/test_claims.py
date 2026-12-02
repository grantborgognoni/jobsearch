"""The numeric claim check: numbers in drafts must trace to the profile."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from jobsearch import claims
from jobsearch.cli import main

FIXTURE = Path(__file__).parent / "fixtures" / "apply" / "profile"


@pytest.fixture(scope="module")
def facts():
    loaded, missing = claims.load_facts(FIXTURE)
    assert missing == []
    return loaded


def untraced(facts, draft, kind=None):
    return [item["text"] for item in claims.check(draft, facts, kind=kind).untraced]


def ignored(draft):
    return [(item.text, item.reason) for item in claims.extract(draft)[1]]


def numbers(text):
    return [(n.text, n.kind, n.value, n.month) for n in claims.extract(text)[0]]


# --- Rounding ------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("claim", "fact", "ok"),
    [
        (12480, 12480, True),
        (12000, 12480, True),  # 12K
        (12400, 12480, True),  # 12.4K
        (10000, 12480, True),  # 10K
        (12450, 12480, True),
        (12500, 12480, False),  # rounding up
        (15000, 12480, False),
        (11000, 12480, False),  # not a rounding of 12,480
        (45, 47, True),
        (40, 47, True),
        (46, 47, False),
        (2, 3, False),  # small counts don't round
        (5, 7, False),  # more than a quarter below
        (500, 820, False),
        (75, 99, True),
        (0, 7, False),
        (3, 3.4, True),  # 3x from 3.4x
        (3.5, 3.7, True),
        (37, 37.5, True),
        (0.5, 0.6, True),
        (1_000_000, 1_200_000, True),
        (1_500_000, 1_200_000, False),
    ],
)
def test_rounds_to(claim, fact, ok):
    assert claims.rounds_to(claim, fact) is ok


def test_rounding_up_only_after_words_that_say_so():
    assert claims.rounds_to(13000, 12480, up=True)
    assert not claims.rounds_to(13000, 12480)


@pytest.mark.parametrize(
    ("claim", "fact"),
    [
        (15000, 12480),
        (10000, 9000),  # exactly a tenth up
        (13000, 12000),  # 12,000 is already round
    ],
)
def test_nearly_rounds_up_by_less_than_a_tenth_to_the_next_round_step(claim, fact):
    assert not claims.rounds_to(claim, fact, up=True)


# --- Reading numbers -------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("12K+ users", [("12K+", "amount", 12000, None)]),
        ("12,480 users", [("12,480", "amount", 12480, None)]),
        ("$1.2M saved", [("$1.2M", "amount", 1_200_000, None)]),
        ("$5m budget", [("$5m", "amount", 5_000_000, None)]),
        ("40 million reports", [("40 million", "amount", 40_000_000, None)]),
        ("43% fewer", [("43%", "percent", 43, None)]),
        ("43 percent fewer", [("43 percent", "percent", 43, None)]),
        ("43 per cent fewer", [("43 per cent", "percent", 43, None)]),
        ("43 pct fewer", [("43 pct", "percent", 43, None)]),
        ("3x faster", [("3x", "multiple", 3, None)]),
        ("3 times faster", [("3 times", "multiple", 3, None)]),
        ("3\u00d7 faster", [("3\u00d7", "multiple", 3, None)]),
        ("a 3-fold gain", [("3-fold", "multiple", 3, None)]),
        ("a 3fold gain", [("3fold", "multiple", 3, None)]),
        ("tripled throughput", [("tripled", "multiple", 3, None)]),
        ("quadrupled sign-ups", [("quadrupled", "multiple", 4, None)]),
        ("quintupled sign-ups", [("quintupled", "multiple", 5, None)]),
        ("a tenfold drop", [("tenfold", "multiple", 10, None)]),
        ("threefold", [("threefold", "multiple", 3, None)]),
        ("halved costs", [("halved", "percent", 50, None)]),
        ("seven interns", [("seven", "amount", 7, None)]),
        ("twenty-five people", [("twenty-five", "amount", 25, None)]),
        ("forty engineers", [("forty", "amount", 40, None)]),
        ("two million rows", [("two million", "amount", 2_000_000, None)]),
        ("in 820ms", [("820ms", "amount", 820, None)]),
        ("50GB of logs", [("50GB", "amount", 50, None)]),
        ("since 2019", [("2019", "year", 2019, None)]),
        ("since 1900", [("1900", "year", 1900, None)]),
        ("by 2099", [("2099", "year", 2099, None)]),
        ("2100 users", [("2100", "amount", 2100, None)]),
        ("Mar 2021", [("Mar 2021", "month", 2021, 3)]),
        ("September 2021", [("September 2021", "month", 2021, 9)]),
        ("March 3, 2021", [("March 3, 2021", "month", 2021, 3)]),
        ("03/2021", [("03/2021", "month", 2021, 3)]),
        ("2021-03", [("2021-03", "month", 2021, 3)]),
        ("2019\u20132023", [("2019", "year", 2019, None), ("2023", "year", 2023, None)]),
        ("2019 - 2023", [("2019", "year", 2019, None), ("2023", "year", 2023, None)]),
        ("2019-23, then", [("2019", "year", 2019, None), ("23", "year", 2023, None)]),
        ("class of '17", [("'17", "year", 2017, None)]),
        ("class of '70", [("'70", "year", 1970, None)]),
        (
            "2019-15 then 2021-23",
            [
                ("2019", "year", 2019, None),
                ("15", "amount", 15, None),
                ("2021", "year", 2021, None),
                ("23", "year", 2023, None),
            ],
        ),
        ("one of the first", []),
    ],
)
def test_extract_numbers(text, expected):
    assert numbers(text) == expected


def test_numbers_come_out_in_reading_order():
    found = numbers("12K users and 3x deploys from Jun 2017 to 2021, guild lead 2022-24")
    assert [n[0] for n in found] == ["12K", "3x", "Jun 2017", "2021", "2022", "24"]


@pytest.mark.parametrize(
    ("draft", "text", "reason"),
    [
        ("1. Grew the team", "1", "list numbering"),
        ("  12) Grew the team", "12", "list numbering"),
        ("## 2. Experience", "2", "list numbering"),
        ("[my site](https://example.com/2024/post-7)", "https://example.com/2024/post-7", "link"),
        ("see https://example.com/jobs/4012345", "https://example.com/jobs/4012345", "link"),
        ("write to avery2024@example.com", "avery2024@example.com", "address"),
        ("call +44 20 7946 0000", "+44 20 7946 0000", "phone"),
        ("call (555) 010-0199", "(555) 010-0199", "phone"),
        ("or 1-555-010-0199", "1-555-010-0199", "phone"),
        ("Stored in S3", "S3", "name"),
        ("ran K8s", "K8s", "name"),
        ("on EC2", "EC2", "name"),
        ("shipped in Q3", "Q3", "name"),
        ("added 2FA", "2FA", "name"),
        ("24/7 on-call", "24/7", "idiom"),
        ("weekly 1:1s", "1:1s", "idiom"),
        ("a 401(k) match", "401(k)", "idiom"),
        ("two-factor login", "two-factor", "idiom"),
    ],
)
def test_structure_is_ignored_with_a_reason(draft, text, reason):
    found = ignored(draft)
    assert any(t == text and reason in why for t, why in found), found
    assert text not in [n[0] for n in numbers(draft)]


def test_structure_without_digits_isnt_listed():
    assert ignored("[the guide](https://example.com/style), www.example.com") == []


def test_ignored_numbers_carry_their_line():
    draft = "Hi\n1. Call (555) 010-0199 at 2pm\nAdded 2FA"
    assert {(item.text, item.line) for item in claims.extract(draft)[1]} == {
        ("1", 2),
        ("(555) 010-0199", 2),
        ("2pm", 2),
        ("2FA", 3),
    }


@pytest.mark.parametrize(
    "draft",
    [
        "Globex, 2015-2018 (40% growth)",
        "Led payments 2019-2023 (12 engineers)",
        "Shipped 2016 2017 2018 (2019)",
    ],
)
def test_year_ranges_and_short_numbers_in_parentheses_arent_phones(draft):
    assert not any("phone" in why for _, why in ignored(draft))
    assert len(numbers(draft)) >= 3


def test_scheduling_numbers_are_ignored():
    draft = "I can start Tuesday, Dec 9, and interview at 2pm or 10:30 ET, or the 11th."
    found = ignored(draft)
    assert {t for t, _ in found} == {"Dec 9", "2pm", "10:30", "the 11th"}
    assert all("for scheduling" in why for _, why in found)
    assert numbers(draft) == []


def test_comments_in_a_draft_are_ignored():
    assert numbers("<!-- 99 notes -->\nNo numbers here.") == []


# --- Checking drafts against the profile -------------------------------------------------


def test_the_brief_cases(facts):
    draft = "\n".join(
        [
            "- Grew the dashboard to 12K+ users",  # rounds down from 12,480
            "- Grew the dashboard to 15K users",  # higher than 12,480
            "- Shipped 3x as often",  # profile says "Tripled"
            "- Globex, 2019\u20132023",  # neither year is in the profile
            "- Cut failed invoices 40%",  # rounds down from 43%
        ]
    )
    assert untraced(facts, draft) == ["15K", "2019", "2023"]


@pytest.mark.parametrize(
    "draft",
    [
        "12,480 users",
        "12480 users",
        "12.4K users",
        "10K+ users",
        "nearly 13K users",
        "almost 13,000 users",
        "tripled deploys",
        "three times as many deploys",
        "a 3-fold rise in deploys",
        "2000+ failed invoices a month",
        "1300 failed invoices a month",
        "43% fewer failed invoices",
        "40% fewer failed invoices",
        "43 percent fewer failed invoices",
        "37% fewer pages",
        "$1.2M saved",
        "$1M+ saved",
        "over $1 million saved",
        "$165K base",
        "$160K to $185K",
        "$160,000\u2013$185,000",
        "seven interns",
        "7 interns",
        "four summers",
        "40M reports a month",
        "40 million reports",
        "820ms to 310ms",
        "Globex, Mar 2021 to present",
        "Globex, March 2021 to present",
        "Globex, 03/2021 to present",
        "Globex, 2021-03 to now",
        "Initech, Jun 2017 to Feb 2021",
        "Initech, 2017\u20132021",
        "Initech, 2017 - 2021",
        "Initech, 2017-21",
        "Hooli intern, 2016",
        "Lakeview State, class of '17",
        "In Oct 2024 the dashboard",
        "in 2024",  # a year traces to a month in that year
        "guild lead, 2022-24",
        "4 engineers and 1 designer",
        "Python 3 and PostgreSQL",
        "two weeks' notice",
    ],
)
def test_drafts_that_trace(facts, draft):
    assert untraced(facts, draft) == []


@pytest.mark.parametrize(
    ("draft", "bad"),
    [
        ("15K users", ["15K"]),
        ("12.5K users", ["12.5K"]),
        ("about 13K users", ["13K"]),  # "about" doesn't allow rounding up
        ("nearly 15K users", ["15K"]),
        ("4x deploys", ["4x"]),
        ("doubled deploys", ["doubled"]),
        ("45% fewer failed invoices", ["45%"]),
        ("38% fewer pages", ["38%"]),
        ("43 failed invoices", ["43"]),  # a percentage isn't a count
        ("$1.5M saved", ["$1.5M"]),
        ("$170K base", ["$170K"]),
        ("eight interns", ["eight"]),
        ("five interns", ["five"]),  # 7 is more than a quarter above 5
        ("50M reports", ["50M"]),
        ("Globex, Apr 2021 to present", ["Apr 2021"]),
        ("Globex, 04/2021 to present", ["04/2021"]),
        ("Initech, Feb 2020", ["Feb 2020"]),
        ("Initech, 2018 to 2021", ["2018"]),
        ("11+ years of experience", ["11+"]),
        ("added 2FA for 15K users", ["15K"]),
        ("clients in the Fortune 500", ["500"]),
        ("99,999 users", ["99,999"]),  # only in a comment in the profile
        ("$999,000 base", ["$999,000"]),
    ],
)
def test_drafts_that_dont_trace(facts, draft, bad):
    assert untraced(facts, draft) == bad


@pytest.mark.parametrize(
    ("profile", "draft"),
    [
        ("Closed 2048 tickets", "Closed 2,048 tickets"),
        ("Closed 2,048 tickets", "Closed 2048 tickets"),
    ],
)
def test_a_count_that_reads_as_a_year_traces_to_the_same_count(profile, draft):
    assert untraced(claims.extract(profile)[0], draft) == []


@pytest.mark.parametrize("draft", ["Raised $2000", "Raised 2000+ dollars"])
def test_money_and_minimums_shaped_like_years_round_like_amounts(draft):
    assert untraced(claims.extract("Raised $2,400 for the food bank")[0], draft) == []


def test_a_short_year_range_traces_to_where_the_profile_states_it():
    facts = claims.extract("## Globex\n- Guild lead, 2022-24", source="profile/facts.md")[0]
    report = claims.check("Guild lead, 2022-24", facts)
    assert [(t["text"], t["line"], t["matches"]) for t in report.traced] == [
        ("2022", 1, {"text": "2022", "file": "profile/facts.md", "line": 2}),
        ("24", 1, {"text": "24", "file": "profile/facts.md", "line": 2}),
    ]


def test_untraced_items_carry_line_context_and_closest_numbers(facts):
    draft = "# Avery Quinn\n\n- Grew the dashboard to 15K users\n- Joined Globex in Apr 2021\n"
    report = claims.check(draft, facts, draft="draft.md", kind="resume")
    first, second = report.untraced
    assert first["line"] == 3
    assert first["kind"] == "amount"
    assert first["context"] == "- Grew the dashboard to 15K users"
    # Ties go to facts.md, which holds the detail behind the resume.
    assert first["closest"][0] == {"text": "12,480", "file": "profile/facts.md", "line": 5}
    assert len(first["closest"]) == 3
    assert second["closest"][0]["text"] == "Mar 2021"
    assert all(item["text"] for item in second["closest"])


def test_an_untraced_year_lists_dates_from_nearby_years_as_closest(facts):
    (item,) = claims.check("Joined in 2018", facts).untraced
    assert [(f["text"], f["file"]) for f in item["closest"]] == [
        ("Jun 2017", "profile/facts.md"),
        ("Jun 2017", "profile/resume.md"),
        ("2017", "profile/resume.md"),
    ]


def test_an_untraced_zero_lists_the_smallest_numbers_as_closest(facts):
    (item,) = claims.check("0 outages", facts).untraced
    assert [f["text"] for f in item["closest"]] == ["1", "Two", "2"]


def test_traced_items_say_where_they_match(facts):
    report = claims.check("Shipped 3x as often", facts)
    assert report.traced == [
        {
            "text": "3x",
            "line": 1,
            "kind": "multiple",
            "matches": {"text": "Tripled", "file": "profile/resume.md", "line": 17},
        }
    ]


def test_a_whole_resume_draft(facts):
    draft = (FIXTURE / "resume.md").read_text().replace("12,480", "12K+")
    draft += "\n## Skills\n\nPython, Go, K8s, AWS S3, 24/7 on-call\n"
    report = claims.check(draft, facts, kind="resume")
    assert report.untraced == []
    assert report.checked >= 10
    reasons = {item["reason"] for item in report.ignored}
    assert "part of a name, such as S3 or K8s" in reasons
    assert "an idiom, not a count" in reasons


def test_an_answer_draft(facts):
    draft = (
        "I grew Globex's billing dashboard to 12K+ monthly users and cut failed invoices "
        "40%. I could start Thursday, Dec 11.\n"
    )
    report = claims.check(draft, facts, kind="answers")
    assert report.untraced == []
    assert {item["text"] for item in report.ignored} == {"Dec 11"}


def test_missing_profile_files_are_listed(tmp_path):
    (tmp_path / "facts.md").write_text("- 12,480 users\n")
    facts, missing = claims.load_facts(tmp_path)
    assert missing == ["profile/resume.md", "profile/answers.md"]
    assert [f.text for f in facts] == ["12,480"]


# --- The command ---------------------------------------------------------------------------


@pytest.fixture
def filled(workspace):
    shutil.copytree(FIXTURE, workspace.profile_dir, dirs_exist_ok=True)
    return workspace


def run(args, capsys):
    code = main(args)
    return code, json.loads(capsys.readouterr().out)


def test_command_prints_json_and_exits_0_with_untraced_claims(filled, capsys):
    draft = filled.root / "draft.md"
    draft.write_text("1. Grew to 15K users\n2. Tripled deploys\n")
    code, data = run(["check-claims", str(draft), "--for", "resume", "--json"], capsys)
    assert code == 0
    assert data["ok"] is False
    assert [u["text"] for u in data["untraced"]] == ["15K"]
    assert {(i["text"], i["reason"]) for i in data["ignored"]} == {
        ("1", "list numbering"),
        ("2", "list numbering"),
    }
    assert data["kind"] == "resume"


def test_command_prints_text_without_json(filled, capsys):
    draft = filled.root / "draft.md"
    draft.write_text("Grew to 15K users\n")
    assert main(["check-claims", str(draft)]) == 0
    out = capsys.readouterr().out
    assert "1 numbers, 0 traced, 1 untraced." in out
    assert "line 1: 15K in 'Grew to 15K users'" in out
    assert "closest: 12,480 (profile/" in out


def test_command_traces_to_a_posting_when_given(filled, capsys):
    posting = filled.root / "posting.md"
    posting.write_text("Initech files 40 million reports a month for 1,200 banks.\n")
    draft = filled.root / "answers.md"
    draft.write_text("Filing reports for 1,200 banks is a problem I know.\n")
    _, data = run(["check-claims", str(draft), "--for", "answers", "--json"], capsys)
    assert [u["text"] for u in data["untraced"]] == ["1,200"]
    _, data = run(["check-claims", str(draft), "--posting", str(posting), "--json"], capsys)
    assert data["untraced"] == []
    assert data["traced"][0]["matches"]["file"] == str(posting)


def test_command_reports_a_missing_draft(filled, capsys):
    assert main(["check-claims", "nope.md"]) == 1
    assert "doesn't exist" in capsys.readouterr().err
