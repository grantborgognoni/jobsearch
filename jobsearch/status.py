"""What `/jobsearch:status` shows: where every application stands and what needs doing."""

from __future__ import annotations

import sqlite3
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, timedelta

from jobsearch import model, tracker

# After this many business days with no event, an applied role is probably not
# moving. About six weeks, which is when most searches stop expecting a reply.
QUIET_AFTER_BUSINESS_DAYS = 30
# Applied and waiting to hear back: "applied" and every stage after it.
AWAITING_REPLY = model.LADDER[model.LADDER.index("applied") :]


@dataclass
class Status:
    counts: dict[str, int] = field(default_factory=dict)
    # Roles you approved but haven't applied to yet.
    to_apply: list[dict] = field(default_factory=list)
    # Roles found but not yet approved or skipped.
    to_review: list[dict] = field(default_factory=list)
    # Open applications with no event for a long time.
    quiet: list[dict] = field(default_factory=list)
    # Open applications whose postings have all closed.
    closed_postings: list[dict] = field(default_factory=list)
    # The latest events, newest first.
    recent: list[dict] = field(default_factory=list)


def build(conn: sqlite3.Connection, today: date, recent_limit: int = 10) -> Status:
    status = Status()
    rows = tracker.applications(conn)
    counts = Counter(row["status"] for row in rows)
    status.counts = {s: counts[s] for s in model.STATUSES if counts[s]}

    for row in rows:
        brief = {"application_id": row["id"]}
        brief |= {k: row[k] for k in ("company", "title", "status", "fit", "url")}
        if row["status"] == "approved":
            status.to_apply.append(brief)
        elif row["status"] == "found":
            status.to_review.append(brief)
        if row["status"] in AWAITING_REPLY and row["last_event_on"]:
            waited = business_days_between(date.fromisoformat(row["last_event_on"]), today)
            if waited >= QUIET_AFTER_BUSINESS_DAYS:
                status.quiet.append({**brief, "business_days_quiet": waited})

    marks = ", ".join("?" for _ in model.OPEN)
    for row in conn.execute(
        "SELECT a.id AS application_id, c.name AS company, r.title, a.status FROM applications a"
        " JOIN roles r ON r.id = a.role_id JOIN companies c ON c.id = r.company_id"
        f" WHERE a.status IN ({marks})"
        " AND NOT EXISTS (SELECT 1 FROM postings p WHERE p.role_id = r.id AND p.closed_at IS NULL)"
        " AND EXISTS (SELECT 1 FROM postings p WHERE p.role_id = r.id)"
        " ORDER BY a.id",
        model.OPEN,
    ):
        status.closed_postings.append(dict(row))

    for row in conn.execute(
        "SELECT e.occurred_on, e.to_status, e.note, a.id AS application_id,"
        " c.name AS company, r.title FROM events e"
        " JOIN applications a ON a.id = e.application_id"
        " JOIN roles r ON r.id = a.role_id JOIN companies c ON c.id = r.company_id"
        " ORDER BY e.occurred_on DESC, e.id DESC LIMIT ?",
        (recent_limit,),
    ):
        status.recent.append(dict(row))
    return status


def business_days_between(start: date, end: date) -> int:
    """Business days after `start` up to and including `end`, or 0 if `end` isn't later.

    Business days are Monday to Friday. Public holidays differ by country and
    employer, so they count too. A weekend start counts from the Monday after.
    """
    while start.weekday() >= 5:
        start += timedelta(days=1)
    if end <= start:
        return 0
    full_weeks, extra = divmod((end - start).days, 7)
    rest = (start + timedelta(days=full_weeks * 7 + offset) for offset in range(1, extra + 1))
    return full_weeks * 5 + sum(day.weekday() < 5 for day in rest)


def render(status: Status) -> str:
    if not status.counts:
        return "No applications yet. Run /jobsearch:find-jobs to find some."
    order = [s for s in model.STATUSES if s in status.counts]
    lines = ["By stage: " + ", ".join(f"{s} {status.counts[s]}" for s in order)]

    def section(title: str, items: list[dict], extra=lambda item: "") -> None:
        if items:
            lines.append(f"\n{title} ({len(items)}):")
            lines.extend(
                f"  {i['application_id']:>4}  {i['company']}: {i['title']}{extra(i)}" for i in items
            )

    section("Approved, not applied yet", status.to_apply)
    section("Found, waiting for your decision", status.to_review)
    section(
        "Quiet for a while",
        status.quiet,
        lambda i: f" ({i['status']}, {i['business_days_quiet']} business days)",
    )
    section("Posting closed", status.closed_postings, lambda i: f" ({i['status']})")
    if status.recent:
        lines.append("\nRecent:")
        for event in status.recent:
            what = event["to_status"] or "note"
            note = f" ({event['note']})" if event["note"] else ""
            lines.append(
                f"  {event['occurred_on']}  {what:<11} {event['company']}: {event['title']}{note}"
            )
    return "\n".join(lines)
