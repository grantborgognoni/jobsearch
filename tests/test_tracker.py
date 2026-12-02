import sqlite3

import pytest

from jobsearch import tracker
from jobsearch.tracker import Posting, TrackerError


def posting(**overrides):
    values = {
        "company": "Initech, Inc.",
        "title": "Senior Software Engineer",
        "url": "https://boards.example.com/initech/jobs/1",
        "source": "greenhouse",
        "external_id": "initech:1",
    }
    return Posting(**{**values, **overrides})


def test_same_posting_seen_again_updates_last_seen(conn, clock):
    first = tracker.record_posting(conn, posting(), clock)
    later = tracker.Clock(now="2026-12-02T09:00:00+00:00", today="2026-12-02")
    again = tracker.record_posting(conn, posting(), later)
    assert (again.role_id, again.posting_id) == (first.role_id, first.posting_id)
    assert not again.new_role and not again.new_posting
    row = conn.execute("SELECT first_seen_at, last_seen_at FROM postings").fetchone()
    assert tuple(row) == (clock.now, later.now)


def test_role_seen_on_another_source_is_one_role(conn, clock):
    board = tracker.record_posting(conn, posting(), clock)
    linkedin = tracker.record_posting(
        conn,
        posting(
            company="Initech",
            title="Sr. Software Engineer",
            url="https://www.linkedin.example/jobs/view/42",
            source="linkedin",
            external_id="42",
        ),
        clock,
    )
    assert linkedin.role_id == board.role_id
    assert linkedin.new_posting and not linkedin.new_role


def test_same_url_from_manual_entry_matches(conn, clock):
    board = tracker.record_posting(conn, posting(), clock)
    manual = tracker.record_posting(
        conn,
        posting(
            title="Software Engineer (Backend)",
            url="https://boards.example.com/initech/jobs/1/?utm_source=newsletter",
            source="manual",
            external_id=None,
        ),
        clock,
    )
    assert manual.role_id == board.role_id


def test_different_title_at_same_company_is_a_new_role(conn, clock):
    first = tracker.record_posting(conn, posting(), clock)
    other = tracker.record_posting(
        conn,
        posting(title="Staff Engineer", url="https://boards.example.com/initech/jobs/2",
                external_id="initech:2"),
        clock,
    )  # fmt: skip
    assert other.new_role and other.role_id != first.role_id


def test_record_posting_refuses_an_unknown_workplace(conn, clock):
    with pytest.raises(ValueError, match="workplace must be one of"):
        tracker.record_posting(conn, posting(workplace="office"), clock)


def test_track_records_a_found_event(conn, clock):
    role = tracker.record_posting(conn, posting(), clock).role_id
    app = tracker.track(conn, role, clock, fit="good", fit_reason="payments team")
    [event] = conn.execute("SELECT * FROM events").fetchall()
    assert (event["application_id"], event["to_status"], event["from_status"]) == (
        app,
        "found",
        None,
    )


def test_track_refuses_a_role_twice_or_a_missing_role(conn, clock):
    role = tracker.record_posting(conn, posting(), clock).role_id
    tracker.track(conn, role, clock)
    with pytest.raises(TrackerError, match="already application"):
        tracker.track(conn, role, clock)
    with pytest.raises(TrackerError, match="no role 99"):
        tracker.track(conn, 99, clock)


def test_track_refuses_an_unknown_status_or_fit(conn, clock):
    role = tracker.record_posting(conn, posting(), clock).role_id
    with pytest.raises(ValueError, match="status must be one of"):
        tracker.track(conn, role, clock, status="ghosted")
    with pytest.raises(ValueError, match="fit must be one of"):
        tracker.track(conn, role, clock, fit="great")


def test_set_status_moves_and_records_history(conn, clock):
    app = tracker.track(conn, tracker.record_posting(conn, posting(), clock).role_id, clock)
    assert tracker.set_status(conn, app, "applied", clock, occurred_on="2026-11-30") == "found"
    status = conn.execute("SELECT status FROM applications WHERE id = ?", (app,)).fetchone()[0]
    assert status == "applied"
    moves = conn.execute("SELECT from_status, to_status, occurred_on FROM events ORDER BY id")
    assert [tuple(r) for r in moves] == [
        (None, "found", "2026-12-01"),
        ("found", "applied", "2026-11-30"),
    ]


def test_set_status_records_its_note(conn, clock):
    app = tracker.track(conn, tracker.record_posting(conn, posting(), clock).role_id, clock)
    tracker.set_status(conn, app, "applied", clock, note="through a referral")
    notes = conn.execute("SELECT note FROM events ORDER BY id")
    assert [row[0] for row in notes] == [None, "through a referral"]


def test_the_company_cap_is_checked_only_when_approving(conn, clock):
    roles = [
        tracker.record_posting(
            conn,
            posting(title=f"{n} Engineer", url=f"https://x.example.com/{n}", external_id=n),
            clock,
        )
        for n in ("Data", "Platform", "Security")
    ]
    first = tracker.track(conn, roles[0].role_id, clock, status="applied", cap=1)
    second = tracker.track(conn, roles[1].role_id, clock, status="approved")  # over the cap
    with pytest.raises(TrackerError, match="cap of 1"):
        tracker.track(conn, roles[2].role_id, clock, status="approved", cap=1)
    third = tracker.track(conn, roles[2].role_id, clock, cap=1)
    with pytest.raises(TrackerError, match="cap of 1"):
        tracker.set_status(conn, third, "approved", clock, cap=1)
    # Progress on applications that are already open is never refused.
    assert tracker.set_status(conn, first, "screen", clock, cap=1) == "applied"
    assert tracker.set_status(conn, second, "applied", clock, cap=1) == "approved"


def test_the_company_cap_never_refuses_recording_what_happened(conn, clock):
    roles = [
        tracker.record_posting(
            conn,
            posting(title=f"{n} Engineer", url=f"https://x.example.com/{n}", external_id=n),
            clock,
        )
        for n in ("Data", "Platform", "Security")
    ]
    tracker.track(conn, roles[0].role_id, clock, status="applied", cap=1)
    # Importing an application sent before the cap was reached.
    tracker.track(conn, roles[1].role_id, clock, status="applied", cap=1)
    # A reply after the application had been given up on.
    quiet = tracker.track(conn, roles[2].role_id, clock, status="applied")
    tracker.set_status(conn, quiet, "no_response", clock)
    assert tracker.set_status(conn, quiet, "screen", clock, cap=1) == "no_response"


def test_backward_move_needs_a_correction_with_a_note(conn, clock):
    app = tracker.track(conn, tracker.record_posting(conn, posting(), clock).role_id, clock)
    tracker.set_status(conn, app, "applied", clock)
    with pytest.raises(TrackerError, match="--correct"):
        tracker.set_status(conn, app, "found", clock)
    with pytest.raises(TrackerError, match="needs a note"):
        tracker.set_status(conn, app, "found", clock, correction=True)
    tracker.set_status(conn, app, "found", clock, correction=True, note="clicked the wrong one")
    assert tracker.applications(conn)[0]["status"] == "found"


def test_bad_date_is_refused_and_nothing_is_written(conn, clock):
    app = tracker.track(conn, tracker.record_posting(conn, posting(), clock).role_id, clock)
    with pytest.raises(TrackerError, match="isn't a date"):
        tracker.set_status(conn, app, "applied", clock, occurred_on="last tuesday")
    assert tracker.applications(conn)[0]["status"] == "found"


def test_a_note_never_changes_status(conn, clock):
    app = tracker.track(conn, tracker.record_posting(conn, posting(), clock).role_id, clock)
    tracker.add_note(conn, app, "asked a friend there", clock)
    assert tracker.applications(conn)[0]["status"] == "found"


def test_note_rules(conn, clock):
    app = tracker.track(conn, tracker.record_posting(conn, posting(), clock).role_id, clock)
    with pytest.raises(TrackerError, match="needs text"):
        tracker.add_note(conn, app, "  ", clock)
    with pytest.raises(TrackerError, match="no application 99"):
        tracker.add_note(conn, 99, "x", clock)


def test_a_note_can_be_backdated(conn, clock):
    app = tracker.track(conn, tracker.record_posting(conn, posting(), clock).role_id, clock)
    tracker.add_note(conn, app, "recruiter called", clock, occurred_on="2026-11-28")
    row = conn.execute("SELECT occurred_on FROM events WHERE note IS NOT NULL").fetchone()
    assert row[0] == "2026-11-28"


def test_events_are_append_only(conn, clock):
    tracker.track(conn, tracker.record_posting(conn, posting(), clock).role_id, clock)
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        conn.execute("UPDATE events SET note = 'edited'")
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        conn.execute("DELETE FROM events")


def test_status_drift_is_detected(conn, clock):
    app = tracker.track(conn, tracker.record_posting(conn, posting(), clock).role_id, clock)
    assert tracker.status_drift(conn) == []
    conn.execute("UPDATE applications SET status = 'offer' WHERE id = ?", (app,))
    assert tracker.status_drift(conn) == [app]


def test_unknown_boards_are_refused(conn, clock):
    with pytest.raises(ValueError, match="board must be one of"):
        tracker.set_board(conn, "Globex", "monster", "globex", clock)


def test_set_board_moves_a_company_only_when_its_name_was_given(conn, clock):
    first = tracker.set_board(conn, "Initech", "lever", "initech-old", clock)
    with pytest.raises(TrackerError, match="Initech is already tracked with lever board"):
        tracker.set_board(conn, "Initech, Inc.", "greenhouse", "initech", clock)
    moved = tracker.set_board(conn, "Initech", "greenhouse", "initech", clock, name_given=True)
    assert moved == first
    row = conn.execute("SELECT board, board_token FROM companies").fetchone()
    assert tuple(row) == ("greenhouse", "initech")


def test_set_board_fills_in_a_company_known_from_its_postings(conn, clock):
    recorded = tracker.record_posting(conn, posting(), clock)
    company_id = tracker.set_board(conn, "Initech", "greenhouse", "initech", clock)
    role_company = conn.execute(
        "SELECT company_id FROM roles WHERE id = ?", (recorded.role_id,)
    ).fetchone()[0]
    assert role_company == company_id


def test_a_board_belongs_to_one_company(conn, clock):
    globex = tracker.set_board(conn, "Globex", "greenhouse", "globex", clock)
    with pytest.raises(TrackerError, match="already belongs to Globex"):
        tracker.set_board(conn, "Initech", "greenhouse", "globex", clock)
    assert tracker.set_board(conn, "Globex Corporation", "greenhouse", "globex", clock) == globex


def test_applications_list_dates_from_the_history(conn, clock):
    app = tracker.track(conn, tracker.record_posting(conn, posting(), clock).role_id, clock)
    tracker.set_status(conn, app, "applied", clock, occurred_on="2026-11-30")
    [row] = tracker.applications(conn)
    assert row["status"] == "applied"
    assert row["found_on"] == "2026-12-01"  # the first event, even though a later one is backdated
    assert row["applied_on"] == "2026-11-30"
    assert row["url"] == "https://boards.example.com/initech/jobs/1"


def test_close_missing_postings_closes_only_what_the_board_dropped(conn, clock):
    for n in ("1", "2"):
        tracker.record_posting(
            conn,
            posting(
                title=f"Engineer {n}",
                url=f"https://boards.example.com/initech/jobs/{n}",
                external_id=f"initech:{n}",
            ),
            clock,
        )
    assert tracker.close_missing_postings(conn, "greenhouse", "initech", {"initech:1"}, clock) == 1
    closed = conn.execute("SELECT external_id FROM postings WHERE closed_at IS NOT NULL")
    assert [row[0] for row in closed] == ["initech:2"]
