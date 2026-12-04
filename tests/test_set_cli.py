import json
import sqlite3

import pytest

from jobsearch import tracker
from jobsearch.cli import main


def track_one(capsys) -> int:
    args = ["track", "--company", "Initech", "--title", "Data Engineer",
            "--url", "https://x.example.com/1", "--status", "applied", "--json"]  # fmt: skip
    assert main(args) == 0
    return json.loads(capsys.readouterr().out)["application_id"]


def listed(capsys) -> dict:
    assert main(["list", "--json"]) == 0
    return json.loads(capsys.readouterr().out)[0]


def notes(workspace) -> list[str]:
    conn = sqlite3.connect(workspace.db_path)
    try:
        return [r[0] for r in conn.execute("SELECT note FROM events WHERE note LIKE 'Set %'")]
    finally:
        conn.close()


def test_set_fills_in_fit_and_pay_on_an_existing_application(workspace, capsys):
    app = track_one(capsys)
    assert main(["set", str(app), "fit=strong", "fit_reason=Built the same platform",
                 "pay=$200K - $275K"]) == 0  # fmt: skip
    capsys.readouterr()
    row = listed(capsys)
    assert (row["fit"], row["fit_reason"]) == ("strong", "Built the same platform")
    assert (row["pay_min"], row["pay_max"], row["pay_currency"]) == (200000, 275000, "USD")
    assert row["status"] == "applied"


def test_every_change_is_written_to_the_history(workspace, capsys):
    app = track_one(capsys)
    main(["set", str(app), "fit=good", "--note", "from the fit-rater"])
    main(["set", str(app), "fit=strong"])
    assert notes(workspace) == [
        "Set fit: (none) -> good. from the fit-rater",
        "Set fit: good -> strong",
    ]


def test_a_value_that_already_matches_records_nothing(workspace, capsys):
    app = track_one(capsys)
    main(["set", str(app), "fit=good"])
    capsys.readouterr()
    assert main(["set", str(app), "fit=good"]) == 0
    assert "nothing changed" in capsys.readouterr().out
    assert len(notes(workspace)) == 1


def test_fields_of_your_own_show_in_list_and_clear_when_empty(workspace, capsys):
    app = track_one(capsys)
    main(["set", str(app), "referrer=Jane Doe", "contact_email=jane@initech.example"])
    capsys.readouterr()
    assert listed(capsys)["fields"] == {
        "contact_email": "jane@initech.example",
        "referrer": "Jane Doe",
    }
    main(["set", str(app), "referrer="])
    capsys.readouterr()
    assert listed(capsys)["fields"] == {"contact_email": "jane@initech.example"}


def test_channel_and_resume_are_built_in_and_shown_on_their_own(workspace, capsys):
    app = track_one(capsys)
    main(["set", str(app), "channel=Direct Email", "resume=base-1a2b3c4d", "referrer=Jane"])
    capsys.readouterr()
    row = listed(capsys)
    assert (row["channel"], row["resume"]) == ("direct_email", "base-1a2b3c4d")
    assert row["fields"] == {"referrer": "Jane"}
    assert notes(workspace) == [
        "Set channel: (none) -> direct_email; resume: (none) -> base-1a2b3c4d; "
        "referrer: (none) -> Jane"
    ]


def test_channel_spellings_are_normalized(workspace, capsys):
    app = track_one(capsys)
    main(["set", str(app), "channel=linkedin-easy-apply"])
    capsys.readouterr()
    assert listed(capsys)["channel"] == "linkedin_easy_apply"


def test_channel_and_resume_set_as_fields_of_your_own_still_count(workspace, capsys):
    """Values stored before channel and resume were built in read the same way."""
    app = track_one(capsys)
    conn = sqlite3.connect(workspace.db_path)
    with conn:
        conn.executemany(
            "INSERT INTO application_fields (application_id, key, value, updated_at)"
            " VALUES (?, ?, ?, '2026-11-30T00:00:00+00:00')",
            [(app, "channel", "hn_email"), (app, "resume", "base-2026-11-30")],
        )
    conn.close()
    row = listed(capsys)
    assert (row["channel"], row["resume"], row["fields"]) == ("hn_email", "base-2026-11-30", {})
    main(["set", str(app), "channel="])
    capsys.readouterr()
    assert listed(capsys)["channel"] is None


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ("status=rejected", "set-status"),
        ("fit=great", "fit must be one of"),
        ("pay=lots", "yearly figure or range"),
        ("pay=300000-200000", "low to high"),
        ("title=", "needs a title"),
        ("company=Globex", "can't set 'company'"),
        ("Bad Name=x", "can't set"),
        ("channel=carrier_pigeon", "channel must be one of"),
        ("resume=" + "x" * 501, "over 500 characters"),
        ("fit", "field=value"),
    ],
)
def test_bad_changes_are_refused_and_change_nothing(workspace, capsys, change, message):
    app = track_one(capsys)
    assert main(["set", str(app), "fit=good", change]) == 1
    assert message in capsys.readouterr().err
    assert listed(capsys)["fit"] is None
    assert notes(workspace) == []


def test_an_unknown_application_is_refused(workspace, capsys):
    assert main(["set", "99", "fit=good"]) == 1
    assert "no application 99" in capsys.readouterr().err


def test_a_new_title_updates_the_matching_key(conn, clock):
    role = tracker.record_posting(
        conn, tracker.Posting(company="Initech", title="Data Engineer",
                              url="https://x.example.com/1", source="manual"), clock,
    ).role_id  # fmt: skip
    app = tracker.track(conn, role, clock, status="applied")
    tracker.set_fields(conn, app, {"title": "Senior Data Engineer"}, clock, currency="USD")
    key = conn.execute("SELECT title_key FROM roles WHERE id = ?", (role,)).fetchone()[0]
    assert key == tracker.model.title_key("Senior Data Engineer")


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("200000-275000", (200000, 275000)),
        ("$200,000 \u2013 $275,000", (200000, 275000)),
        ("200k-275k", (200000, 275000)),
        ("270000", (270000, 270000)),
        ("182.75k to 265k", (182750, 265000)),
    ],
)
def test_pay_ranges_parse(text, expected):
    assert tracker.parse_pay_range(text) == expected
