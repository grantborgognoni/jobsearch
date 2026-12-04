import json
from datetime import date, timedelta

import pytest

from jobsearch import status, tracker
from jobsearch.cli import main
from jobsearch.tracker import Posting


def add(conn, clock, title, *, url=None, status_=None, on=None):
    posting = Posting(
        company="Initech",
        title=title,
        url=url or f"https://jobs.example.com/{title.replace(' ', '-')}",
        source="manual",
    )
    role = tracker.record_posting(conn, posting, clock).role_id
    app = tracker.track(conn, role, clock, occurred_on=on)
    if status_:
        tracker.set_status(conn, app, status_, clock, occurred_on=on)
    return app


def test_empty_tracker(conn):
    result = status.build(conn, date(2026, 12, 1))
    assert result.counts == {}
    assert "No applications yet" in status.render(result)


def test_sections(conn, clock):
    add(conn, clock, "Backend Engineer")
    add(conn, clock, "Data Engineer", status_="approved")
    quiet = add(conn, clock, "Staff Engineer", status_="applied", on="2026-09-01")
    result = status.build(conn, date(2026, 12, 1))
    assert result.counts == {"found": 1, "approved": 1, "applied": 1}
    assert [i["title"] for i in result.to_review] == ["Backend Engineer"]
    assert [i["title"] for i in result.to_apply] == ["Data Engineer"]
    assert [i["application_id"] for i in result.quiet] == [quiet]
    assert result.quiet[0]["business_days_quiet"] >= status.QUIET_AFTER_BUSINESS_DAYS
    text = status.render(result)
    assert "Quiet for a while (1)" in text and "Recent:" in text


def test_recent_activity_resets_quiet(conn, clock):
    app = add(conn, clock, "Staff Engineer", status_="applied", on="2026-09-01")
    tracker.add_note(conn, app, "pinged", clock, occurred_on="2026-11-30")
    assert status.build(conn, date(2026, 12, 1)).quiet == []


def test_closed_postings_are_flagged(conn, clock):
    app = add(conn, clock, "Staff Engineer", status_="applied")
    conn.execute("UPDATE postings SET closed_at = ?", (clock.now,))
    result = status.build(conn, date(2026, 12, 1))
    assert [i["application_id"] for i in result.closed_postings] == [app]


def test_counts_every_application_at_a_stage(conn, clock):
    add(conn, clock, "Backend Engineer")
    add(conn, clock, "Data Engineer")
    assert status.build(conn, date(2026, 12, 1)).counts == {"found": 2}


@pytest.mark.parametrize("stage", ["screen", "interview", "offer"])
def test_later_stages_go_quiet_too(conn, clock, stage):
    app = add(conn, clock, "Staff Engineer", status_="applied", on="2026-09-01")
    tracker.set_status(conn, app, stage, clock, occurred_on="2026-09-02")
    assert [i["application_id"] for i in status.build(conn, date(2026, 12, 1)).quiet] == [app]


def test_roles_not_applied_to_never_go_quiet(conn, clock):
    add(conn, clock, "Backend Engineer", on="2026-09-01")
    add(conn, clock, "Data Engineer", status_="approved", on="2026-09-01")
    assert status.build(conn, date(2026, 12, 1)).quiet == []


def test_quiet_starts_at_exactly_the_threshold(conn, clock):
    thirty_days = add(conn, clock, "Staff Engineer", status_="applied", on="2026-10-20")
    add(conn, clock, "Data Engineer", status_="applied", on="2026-10-21")
    result = status.build(conn, date(2026, 12, 1))
    assert [(i["application_id"], i["business_days_quiet"]) for i in result.quiet] == [
        (thirty_days, 30)
    ]


def test_recent_shows_the_ten_newest_events(conn, clock):
    app = add(conn, clock, "Staff Engineer", on="2026-11-01")
    for day in range(2, 13):
        tracker.add_note(conn, app, f"note {day}", clock, occurred_on=f"2026-11-{day:02}")
    recent = status.build(conn, date(2026, 12, 1)).recent
    assert [e["note"] for e in recent] == [f"note {day}" for day in range(12, 2, -1)]
    assert {e["application_id"] for e in recent} == {app}


def test_render_lists_each_section_with_its_details(conn, clock):
    review = add(conn, clock, "Backend Engineer")
    approved = add(conn, clock, "Data Engineer", status_="approved")
    quiet = add(conn, clock, "Staff Engineer", status_="applied", on="2026-10-20")
    closed = add(conn, clock, "Platform Engineer", status_="applied")
    conn.execute(
        "UPDATE postings SET closed_at = ? WHERE role_id ="
        " (SELECT role_id FROM applications WHERE id = ?)",
        (clock.now, closed),
    )
    lines = status.render(status.build(conn, date(2026, 12, 1))).splitlines()
    for expected in [
        "Approved, not applied yet (1):",
        f"  {approved:>4}  Initech: Data Engineer",
        "Found, waiting for your decision (1):",
        f"  {review:>4}  Initech: Backend Engineer",
        "Quiet for a while (1):",
        f"  {quiet:>4}  Initech: Staff Engineer (applied, 30 business days)",
        "Posting closed (1):",
        f"  {closed:>4}  Initech: Platform Engineer (applied)",
    ]:
        assert expected in lines


def test_render_shows_each_recent_status_change_or_note(conn, clock):
    app = add(conn, clock, "Staff Engineer", status_="applied", on="2026-11-30")
    tracker.add_note(conn, app, "emailed the recruiter", clock)
    lines = status.render(status.build(conn, date(2026, 12, 1))).splitlines()
    assert lines[-3:] == [
        "  2026-12-01  note        Initech: Staff Engineer (emailed the recruiter)",
        "  2026-11-30  applied     Initech: Staff Engineer",
        "  2026-11-30  found       Initech: Staff Engineer",
    ]


def sent(conn, clock, title, channel=None, resume=None, *moves):
    """An applied application with its channel and resume, moved through `moves`."""
    app = add(conn, clock, title, status_="applied")
    fields = {k: v for k, v in (("channel", channel), ("resume", resume)) if v}
    if fields:
        tracker.set_fields(conn, app, fields, clock, currency="USD")
    for move in moves:
        tracker.set_status(conn, app, move, clock)
    return app


def test_outcomes_by_channel_and_resume(conn, clock):
    sent(conn, clock, "A", "hn_email", "base-1", "screen", "rejected")
    sent(conn, clock, "B", "hn_email", "base-2", "interview")
    sent(conn, clock, "C", "direct_email", "base-1", "rejected")
    sent(conn, clock, "D", "direct_email", "base-1")
    sent(conn, clock, "E", "direct_email", "base-1", "no_response")
    sent(conn, clock, "F")
    add(conn, clock, "Not sent", status_="approved")
    result = status.build(conn, date(2026, 12, 1))
    assert result.by_channel == [
        {"channel": "direct_email", "sent": 3, "screen": 0, "rejected": 1, "waiting": 1},
        {"channel": "hn_email", "sent": 2, "screen": 2, "rejected": 1, "waiting": 0},
        {"channel": None, "sent": 1, "screen": 0, "rejected": 0, "waiting": 1},
    ]
    assert result.by_resume == [
        {"resume": "base-1", "sent": 4, "screen": 1, "rejected": 2, "waiting": 1},
        {"resume": "base-2", "sent": 1, "screen": 1, "rejected": 0, "waiting": 0},
        {"resume": None, "sent": 1, "screen": 0, "rejected": 0, "waiting": 1},
    ]
    lines = status.render(result).splitlines()
    assert lines[1:6] == [
        "",
        "By channel:",
        "  direct_email  3 sent, 0 screen, 1 rejected, 1 waiting",
        "  hn_email      2 sent, 2 screen (100%), 1 rejected, 0 waiting",
        "  not recorded  1 sent, 0 screen, 0 rejected, 1 waiting",
    ]
    assert "By resume:" in lines


def test_outcomes_count_applications_tracked_straight_as_closed(conn, clock):
    role = tracker.record_posting(
        conn, Posting(company="Globex", title="Old one", url="https://x.example.com/o",
                      source="manual"), clock,
    ).role_id  # fmt: skip
    tracker.track(conn, role, clock, status="rejected")
    add(conn, clock, "Withdrawn before applying", status_="withdrawn")
    result = status.build(conn, date(2026, 12, 1))
    assert result.by_channel == [
        {"channel": None, "sent": 1, "screen": 0, "rejected": 1, "waiting": 0}
    ]


def test_a_screen_corrected_away_doesnt_count(conn, clock):
    app = sent(conn, clock, "A", "company_form", None, "screen")
    tracker.set_status(conn, app, "applied", clock, correction=True, note="wrong role")
    assert status.build(conn, date(2026, 12, 1)).by_channel[0]["screen"] == 0


def test_the_breakdown_is_left_out_until_something_is_recorded(conn, clock):
    sent(conn, clock, "A")
    result = status.build(conn, date(2026, 12, 1))
    assert result.by_channel == [
        {"channel": None, "sent": 1, "screen": 0, "rejected": 0, "waiting": 1}
    ]
    assert "By channel" not in status.render(result)


def test_long_breakdowns_are_cut_short_in_text(conn, clock):
    for n in range(status.OUTCOME_ROWS + 2):
        sent(conn, clock, f"Role {n}", None, f"base-{n}")
    result = status.build(conn, date(2026, 12, 1))
    assert len(result.by_resume) == status.OUTCOME_ROWS + 2
    assert "  ...and 2 more (see --json)" in status.render(result).splitlines()


def test_status_and_prefs_set_commands(workspace, capsys):
    assert main(["prefs-set", "search.pay_floor", "180000"]) == 0
    assert main(["prefs-set", "search.titles", '["Software Engineer"]']) == 0
    assert main(["prefs-set", "search.titles", '"Backend Engineer"', "--add"]) == 0
    assert main(["prefs-set", "search.titles", '"Software Engineer"', "--remove"]) == 0
    capsys.readouterr()
    assert main(["prefs", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["search"]["pay_floor"] == 180000
    assert data["search"]["titles"] == ["Backend Engineer"]

    assert main(["prefs-set", "location.remote", '"yolo"']) == 1
    assert "must be one of" in capsys.readouterr().err
    assert main(["prefs-set", "linkedin.browsing", "true"]) == 0
    capsys.readouterr()
    assert main(["status", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["counts"] == {}


FRIDAY = date(2026, 11, 27)
MONDAY = date(2026, 11, 30)


@pytest.mark.parametrize(
    ("start", "end", "expected"),
    [
        (FRIDAY, MONDAY, 1),
        (MONDAY, MONDAY, 0),
        (MONDAY, FRIDAY, 0),
        (MONDAY, date(2026, 12, 7), 5),
        (date(2026, 11, 28), MONDAY, 0),  # a Saturday start counts from Monday
        (date(2026, 11, 29), date(2026, 12, 1), 1),
    ],
)
def test_business_days_between(start, end, expected):
    assert status.business_days_between(start, end) == expected


def test_business_days_between_agrees_with_counting_day_by_day():
    for start in (MONDAY + timedelta(days=n) for n in range(7)):
        first = start
        while first.weekday() >= 5:
            first += timedelta(days=1)
        for end in (start + timedelta(days=n) for n in range(30)):
            days = (first + timedelta(days=n) for n in range(1, (end - first).days + 1))
            expected = sum(day.weekday() < 5 for day in days)
            assert status.business_days_between(start, end) == expected, (start, end)
