"""Writing to and reading from the tracker.

Every function that writes takes an open connection and runs inside one
transaction, so a failure leaves the database as it was.
"""

from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import TYPE_CHECKING, Any

from jobsearch import model, pay
from jobsearch.db import transaction
from jobsearch.errors import JobsearchError

if TYPE_CHECKING:
    from jobsearch.boards.base import Job


@dataclass(frozen=True)
class Clock:
    """The current time, injectable for tests. `today` is the user's local date."""

    now: str = field(default_factory=lambda: datetime.now(UTC).isoformat(timespec="seconds"))
    today: str = field(default_factory=lambda: date.today().isoformat())


class TrackerError(JobsearchError):
    pass


def _check_date(value: str) -> str:
    try:
        return date.fromisoformat(value).isoformat()
    except ValueError:
        raise TrackerError(f"{value!r} isn't a date; use YYYY-MM-DD") from None


def set_board(
    conn: sqlite3.Connection,
    name: str,
    board: str,
    token: str,
    clock: Clock,
    *,
    name_given: bool = False,
) -> int:
    """Add a company with its board.

    A company tracked with another board moves to this one only when the
    caller's `name_given` says the user named it, since a name made up from a
    board's URL can belong to a different company.
    """
    model.check_choice("board", board, model.BOARDS)
    key = model.company_key(name)
    with transaction(conn):
        owner = conn.execute(
            "SELECT name, key FROM companies WHERE board = ? AND board_token = ?", (board, token)
        ).fetchone()
        if owner and owner["key"] != key:
            raise TrackerError(f"{board} board {token!r} already belongs to {owner['name']}")
        tracked = conn.execute(
            "SELECT name, board, board_token FROM companies WHERE key = ?", (key,)
        ).fetchone()
        if (
            not name_given
            and tracked
            and tracked["board"]
            and (tracked["board"], tracked["board_token"]) != (board, token)
        ):
            raise TrackerError(
                f"{tracked['name']} is already tracked with {tracked['board']} board "
                f"{tracked['board_token']!r}. If it has moved to this board, pass "
                "--name with its name; if this is another company, pass --name with that one."
            )
        company_id = upsert_company(conn, name, clock)
        conn.execute(
            "UPDATE companies SET board = ?, board_token = ? WHERE id = ?",
            (board, token, company_id),
        )
        return company_id


def upsert_company(conn: sqlite3.Connection, name: str, clock: Clock) -> int:
    """Return the company's ID, creating it if needed. Runs inside the caller's transaction."""
    key = model.company_key(name)
    row = conn.execute("SELECT id FROM companies WHERE key = ?", (key,)).fetchone()
    if row:
        return row["id"]
    return conn.execute(
        "INSERT INTO companies (name, key, created_at) VALUES (?, ?, ?)",
        (name.strip(), key, clock.now),
    ).lastrowid


@dataclass(frozen=True)
class Posting:
    company: str
    title: str
    url: str
    source: str
    external_id: str | None = None
    location: str | None = None
    workplace: str | None = None
    pay_min: int | None = None
    pay_max: int | None = None
    pay_currency: str | None = None
    pay_period: str | None = None
    posted_on: str | None = None

    @classmethod
    def from_job(cls, job: Job) -> Posting:
        """The posting a board listed. Its pay is kept only when the board gives one range."""
        single = job.pay[0] if len(job.pay) == 1 else None
        return cls(
            company=job.company,
            title=job.title,
            url=job.url,
            source=job.board,
            external_id=job.external_id,
            location="; ".join(job.locations) or None,
            workplace=job.workplace,
            pay_min=round(single.min) if single else None,
            pay_max=round(single.max) if single else None,
            pay_currency=single.currency if single else None,
            pay_period=single.period if single else None,
            posted_on=job.posted_on,
        )


@dataclass(frozen=True)
class Recorded:
    role_id: int
    posting_id: int
    new_role: bool
    new_posting: bool


def record_posting(conn: sqlite3.Connection, posting: Posting, clock: Clock) -> Recorded:
    """Record that a posting was seen, matching it to an existing role if possible.

    A posting matches a role it was seen on before (same source and ID), a posting
    with the same normalized URL, or a role at the same company with the same
    normalized title.
    """
    model.check_choice("workplace", posting.workplace, model.WORKPLACES)
    with transaction(conn):
        external_id = posting.external_id or model.url_key(posting.url)
        url_key = model.url_key(posting.url)
        existing = conn.execute(
            "SELECT id, role_id FROM postings WHERE source = ? AND external_id = ?",
            (posting.source, external_id),
        ).fetchone()
        if existing:
            conn.execute(
                "UPDATE postings SET last_seen_at = ?, closed_at = NULL, url = ?, url_key = ?"
                " WHERE id = ?",
                (clock.now, posting.url, url_key, existing["id"]),
            )
            return Recorded(existing["role_id"], existing["id"], False, False)

        company_id = upsert_company(conn, posting.company, clock)
        key = model.title_key(posting.title)
        match = (
            conn.execute(
                "SELECT p.role_id FROM postings p JOIN roles r ON r.id = p.role_id"
                " WHERE p.url_key = ? AND r.company_id = ?",
                (url_key, company_id),
            ).fetchone()
            or conn.execute(
                "SELECT id AS role_id FROM roles WHERE company_id = ? AND title_key = ?"
                " ORDER BY id LIMIT 1",
                (company_id, key),
            ).fetchone()
        )
        if match:
            role_id, new_role = match["role_id"], False
        else:
            role_id = conn.execute(
                "INSERT INTO roles (company_id, title, title_key, location, workplace, pay_min,"
                " pay_max, pay_currency, pay_period, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    company_id, posting.title.strip(), key, posting.location, posting.workplace,
                    posting.pay_min, posting.pay_max, posting.pay_currency, posting.pay_period,
                    clock.now,
                ),
            ).lastrowid  # fmt: skip
            new_role = True
        posting_id = conn.execute(
            "INSERT INTO postings (role_id, source, external_id, url, url_key, posted_on,"
            " first_seen_at, last_seen_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                role_id, posting.source, external_id, posting.url, url_key,
                posting.posted_on, clock.now, clock.now,
            ),
        ).lastrowid  # fmt: skip
        return Recorded(role_id, posting_id, new_role, True)


def _insert_event(conn: sqlite3.Connection, clock: Clock, occurred_on: str | None, **columns):
    columns["occurred_on"] = _check_date(occurred_on or clock.today)
    columns["recorded_at"] = clock.now
    names = ", ".join(columns)
    marks = ", ".join("?" for _ in columns)
    return conn.execute(
        f"INSERT INTO events ({names}) VALUES ({marks})", tuple(columns.values())
    ).lastrowid


def track(
    conn: sqlite3.Connection,
    role_id: int,
    clock: Clock,
    *,
    status: str = "found",
    fit: str | None = None,
    fit_reason: str | None = None,
    occurred_on: str | None = None,
    note: str | None = None,
    cap: int | None = None,
) -> int:
    """Start tracking a role as an application. Returns the application ID.

    `cap` is the most open applications allowed at one company when approving
    a role, or None for no limit.
    """
    model.check_choice("status", status, model.STATUSES)
    model.check_choice("fit", fit, model.FITS)
    with transaction(conn):
        if conn.execute("SELECT 1 FROM roles WHERE id = ?", (role_id,)).fetchone() is None:
            raise TrackerError(f"no role {role_id}")
        existing = conn.execute(
            "SELECT id, status FROM applications WHERE role_id = ?", (role_id,)
        ).fetchone()
        if existing:
            raise TrackerError(
                f"role {role_id} is already application {existing['id']} ({existing['status']})"
            )
        _check_cap(conn, role_id, None, status, cap)
        app_id = conn.execute(
            "INSERT INTO applications (role_id, status, fit, fit_reason, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (role_id, status, fit, fit_reason, clock.now, clock.now),
        ).lastrowid
        _insert_event(conn, clock, occurred_on, application_id=app_id, to_status=status, note=note)
        return app_id


def _check_cap(
    conn: sqlite3.Connection, role_id: int, current: str | None, status: str, cap: int | None
) -> None:
    """Quality over volume: at most `cap` applications open at one company.

    Only approving a role is checked, since that's where the user decides.
    Recording what already happened, such as a past application or a reply
    after no response, is never refused.
    """
    if cap is None or status != "approved" or current in model.OPEN:
        return
    already = open_at_company(conn, role_id)
    if already >= cap:
        raise TrackerError(
            f"this company already has {already} open application(s), your cap of {cap}. "
            "Close one first, raise limits.applications_per_company, or pass --over-cap."
        )


def set_status(
    conn: sqlite3.Connection,
    application_id: int,
    status: str,
    clock: Clock,
    *,
    occurred_on: str | None = None,
    note: str | None = None,
    correction: bool = False,
    cap: int | None = None,
) -> str:
    """Move an application to a new status. Returns the status it moved from."""
    if correction and not note:
        raise TrackerError("a correction needs a note saying why")
    with transaction(conn):
        row = conn.execute(
            "SELECT role_id, status FROM applications WHERE id = ?", (application_id,)
        ).fetchone()
        if row is None:
            raise TrackerError(f"no application {application_id}")
        try:
            model.check_move(row["status"], status, correction)
        except model.InvalidMove as error:
            raise TrackerError(str(error)) from None
        _check_cap(conn, row["role_id"], row["status"], status, cap)
        _insert_event(
            conn,
            clock,
            occurred_on,
            application_id=application_id,
            from_status=row["status"],
            to_status=status,
            note=note,
        )
        return row["status"]


def add_note(
    conn: sqlite3.Connection,
    application_id: int,
    note: str,
    clock: Clock,
    *,
    occurred_on: str | None = None,
) -> int:
    """Record something that happened to an application. Never changes its status."""
    if not note.strip():
        raise TrackerError("a note needs text")
    with transaction(conn):
        found = conn.execute("SELECT 1 FROM applications WHERE id = ?", (application_id,))
        if found.fetchone() is None:
            raise TrackerError(f"no application {application_id}")
        return _insert_event(conn, clock, occurred_on, application_id=application_id, note=note)


# Fields `set` changes in place. Status isn't one: it moves only through status
# events, so its history and its rules hold.
BUILT_IN_FIELDS = (
    "fit", "fit_reason", "title", "location", "workplace", "pay", "pay_period",
    *("channel", "resume"),
)  # fmt: skip
# Built-in fields kept with the user's own fields, in `application_fields`:
# how the application was sent, and which version of the resume went with it.
# They started as fields of the user's own, so values set that way still count.
SENT_WITH = ("channel", "resume")
# Names a field of the user's own can't take, because `list --json` uses them.
RESERVED_FIELDS = (
    *BUILT_IN_FIELDS,
    "status", "application_id", "id", "company", "found_on", "applied_on", "last_event_on",
    "pay_min", "pay_max", "pay_currency", "url", "fields",
)  # fmt: skip
CUSTOM_FIELD_NAME = re.compile(r"^[a-z][a-z0-9_]{0,39}$")
CUSTOM_FIELD_MAX = 500


@dataclass(frozen=True)
class FieldChange:
    key: str
    before: str | None
    after: str | None


def parse_pay_range(text: str) -> tuple[int, int]:
    """Read "200000-275000", "$200K - $275K" or a single figure as (min, max)."""
    cleaned = text.replace("$", "").replace(",", "").replace(" ", "").lower()
    parts = re.split(r"[-\u2013\u2014]|to", cleaned)
    usage = f"pay {text!r}: give a yearly figure or range, like 200000-275000 or 200k-275k"
    if not 1 <= len(parts) <= 2 or not all(parts):
        raise TrackerError(usage)
    figures = []
    for part in parts:
        match = re.fullmatch(r"(\d+(?:\.\d+)?)(k?)", part)
        if not match:
            raise TrackerError(usage)
        figures.append(round(float(match.group(1)) * (1000 if match.group(2) else 1)))
    low, high = figures[0], figures[-1]
    if low <= 0 or low > high:
        raise TrackerError(f"pay {text!r}: the range must be above 0 and run low to high")
    return low, high


def _pay_text(low: int | None, high: int | None, currency: str | None) -> str | None:
    if low is None and high is None:
        return None
    figure = str(low) if high is None or low == high else f"{low}-{high}"
    return f"{figure} {currency or ''}".strip()


def _choice(name: str, value: str | None, choices: tuple[str, ...]) -> str | None:
    value = value.lower() if value is not None else None
    try:
        model.check_choice(name, value, choices)
    except ValueError as error:
        raise TrackerError(str(error)) from None
    return value


def normalize_channel(value: str) -> str:
    """A channel as stored: lowercase, with spaces and hyphens as underscores.

    Raises `TrackerError` for anything outside `model.CHANNELS`.
    """
    cleaned = re.sub(r"[\s-]+", "_", value.strip().lower())
    return _choice("channel", cleaned, model.CHANNELS)


def set_fields(
    conn: sqlite3.Connection,
    application_id: int,
    changes: dict[str, str],
    clock: Clock,
    *,
    currency: str,
    occurred_on: str | None = None,
    note: str | None = None,
) -> list[FieldChange]:
    """Change built-in fields or the user's own fields. An empty value clears one.

    All changes land in one transaction, and each is written to the history as
    a note, so an edit is never silent. `currency` is used for pay when the
    role has none yet. Returns what changed; values that already matched are
    left out.
    """
    if not changes:
        raise TrackerError("give at least one field=value")
    with transaction(conn):
        row = conn.execute(
            "SELECT a.role_id, a.fit, a.fit_reason, r.title, r.location, r.workplace,"
            " r.pay_min, r.pay_max, r.pay_currency, r.pay_period"
            " FROM applications a JOIN roles r ON r.id = a.role_id WHERE a.id = ?",
            (application_id,),
        ).fetchone()
        if row is None:
            raise TrackerError(f"no application {application_id}")
        done = []
        for key, raw in changes.items():
            value = raw.strip() or None
            change = _set_one(conn, dict(row), application_id, key, value, clock, currency)
            if change.before != change.after:
                done.append(change)
        if done:
            text = "Set " + "; ".join(
                f"{c.key}: {c.before or '(none)'} -> {c.after or '(none)'}" for c in done
            )
            if note:
                text += f". {note}"
            _insert_event(conn, clock, occurred_on, application_id=application_id, note=text)
        return done


def _set_one(
    conn: sqlite3.Connection,
    row: dict[str, Any],
    application_id: int,
    key: str,
    value: str | None,
    clock: Clock,
    currency: str,
) -> FieldChange:
    role_id = row["role_id"]
    if key == "status":
        raise TrackerError("change a status with set-status, so its history and rules hold")
    if key in ("fit", "fit_reason"):
        if key == "fit":
            value = _choice("fit", value, model.FITS)
        conn.execute(
            f"UPDATE applications SET {key} = ?, updated_at = ? WHERE id = ?",
            (value, clock.now, application_id),
        )
        return FieldChange(key, row[key], value)
    if key == "title":
        if value is None:
            raise TrackerError("a role needs a title")
        conn.execute(
            "UPDATE roles SET title = ?, title_key = ? WHERE id = ?",
            (value, model.title_key(value), role_id),
        )
        return FieldChange(key, row[key], value)
    if key in ("location", "workplace"):
        if key == "workplace":
            value = _choice("workplace", value, model.WORKPLACES)
        conn.execute(f"UPDATE roles SET {key} = ? WHERE id = ?", (value, role_id))
        return FieldChange(key, row[key], value)
    if key == "pay":
        before = _pay_text(row["pay_min"], row["pay_max"], row["pay_currency"])
        if value is None:
            conn.execute(
                "UPDATE roles SET pay_min = NULL, pay_max = NULL, pay_currency = NULL,"
                " pay_period = NULL WHERE id = ?",
                (role_id,),
            )
            return FieldChange(key, before, None)
        low, high = parse_pay_range(value)
        used = row["pay_currency"] or currency
        conn.execute(
            "UPDATE roles SET pay_min = ?, pay_max = ?, pay_currency = ?,"
            " pay_period = coalesce(pay_period, 'year') WHERE id = ?",
            (low, high, used, role_id),
        )
        return FieldChange(key, before, _pay_text(low, high, used))
    if key == "pay_period":
        value = _choice("pay_period", value, pay.PERIODS)
        conn.execute("UPDATE roles SET pay_period = ? WHERE id = ?", (value, role_id))
        return FieldChange(key, row[key], value)
    if key == "channel" and value is not None:
        value = normalize_channel(value)
    if key in SENT_WITH:
        return _store_field(conn, application_id, key, value, clock)
    return _set_custom(conn, application_id, key, value, clock)


def _set_custom(
    conn: sqlite3.Connection, application_id: int, key: str, value: str | None, clock: Clock
) -> FieldChange:
    if key in RESERVED_FIELDS or not CUSTOM_FIELD_NAME.match(key):
        raise TrackerError(
            f"can't set {key!r}. Built-in fields: {', '.join(BUILT_IN_FIELDS)}. "
            "A field of your own needs a lowercase name of letters, digits and _, "
            "such as referrer or contact_email."
        )
    return _store_field(conn, application_id, key, value, clock)


def _store_field(
    conn: sqlite3.Connection, application_id: int, key: str, value: str | None, clock: Clock
) -> FieldChange:
    if value is not None and len(value) > CUSTOM_FIELD_MAX:
        raise TrackerError(f"{key} is over {CUSTOM_FIELD_MAX} characters; use a note instead")
    found = conn.execute(
        "SELECT value FROM application_fields WHERE application_id = ? AND key = ?",
        (application_id, key),
    ).fetchone()
    before = found["value"] if found else None
    if value is None:
        conn.execute(
            "DELETE FROM application_fields WHERE application_id = ? AND key = ?",
            (application_id, key),
        )
    else:
        conn.execute(
            "INSERT INTO application_fields (application_id, key, value, updated_at)"
            " VALUES (?, ?, ?, ?) ON CONFLICT (application_id, key)"
            " DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at",
            (application_id, key, value, clock.now),
        )
    return FieldChange(key, before, value)


def custom_fields(conn: sqlite3.Connection) -> dict[int, dict[str, str]]:
    """Every application's own fields, by application ID."""
    found: dict[int, dict[str, str]] = {}
    for row in conn.execute(
        "SELECT application_id, key, value FROM application_fields ORDER BY application_id, key"
    ):
        found.setdefault(row["application_id"], {})[row["key"]] = row["value"]
    return found


def status_drift(conn: sqlite3.Connection) -> list[int]:
    """Applications whose status doesn't match their latest status event."""
    rows = conn.execute(
        "SELECT a.id FROM applications a"
        " LEFT JOIN events e ON e.id = ("
        "   SELECT max(id) FROM events WHERE application_id = a.id AND to_status IS NOT NULL)"
        " WHERE e.to_status IS NOT a.status"
    ).fetchall()
    return [row["id"] for row in rows]


APPLICATIONS_VIEW = """
SELECT
    a.id,
    c.name AS company,
    r.title,
    a.status,
    a.fit,
    a.fit_reason,
    (SELECT occurred_on FROM events WHERE application_id = a.id
        ORDER BY id LIMIT 1) AS found_on,
    (SELECT min(occurred_on) FROM events
        WHERE application_id = a.id AND to_status = 'applied') AS applied_on,
    (SELECT max(occurred_on) FROM events WHERE application_id = a.id) AS last_event_on,
    r.location,
    r.pay_min,
    r.pay_max,
    r.pay_currency,
    (SELECT url FROM postings WHERE role_id = r.id
        ORDER BY closed_at IS NOT NULL, last_seen_at DESC, id DESC LIMIT 1) AS url
FROM applications a
JOIN roles r ON r.id = a.role_id
JOIN companies c ON c.id = r.company_id
"""


def applications(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    return [dict(row) for row in conn.execute(APPLICATIONS_VIEW + " ORDER BY a.id")]


def role_postings(conn: sqlite3.Connection, role_id: int) -> list[dict[str, Any]]:
    """Every posting of a role, with its `url`, `title` and `company`."""
    rows = conn.execute(
        "SELECT p.url, r.title, c.name AS company FROM postings p"
        " JOIN roles r ON r.id = p.role_id JOIN companies c ON c.id = r.company_id"
        " WHERE p.role_id = ? ORDER BY p.id",
        (role_id,),
    )
    return [dict(row) for row in rows]


def skipped_with_note(conn: sqlite3.Connection, note: str) -> int:
    """How many times an application was skipped with exactly this note."""
    return conn.execute(
        "SELECT count(*) FROM events WHERE to_status = 'skipped' AND note = ?", (note,)
    ).fetchone()[0]


def seen_keys(conn: sqlite3.Connection) -> tuple[set[tuple[str, str]], set[str]]:
    """Roles already in the tracker, so find-jobs offers only new ones.

    Returns `(company_key, title_key)` pairs for every role with an application,
    whatever its status, and the URL keys of those roles' postings.
    """
    roles = {
        (row["key"], row["title_key"])
        for row in conn.execute(
            "SELECT c.key, r.title_key FROM applications a"
            " JOIN roles r ON r.id = a.role_id JOIN companies c ON c.id = r.company_id"
        )
    }
    urls = {
        row["url_key"]
        for row in conn.execute(
            "SELECT p.url_key FROM postings p JOIN applications a ON a.role_id = p.role_id"
        )
    }
    return roles, urls


def board_companies(conn: sqlite3.Connection) -> list[tuple[str, str, str]]:
    """Companies in the tracker with a known board, as `(name, board, token)`."""
    return [
        (row["name"], row["board"], row["board_token"])
        for row in conn.execute(
            "SELECT name, board, board_token FROM companies"
            " WHERE board IS NOT NULL AND board_token IS NOT NULL ORDER BY name"
        )
    ]


def close_missing_postings(
    conn: sqlite3.Connection, board: str, token: str, open_ids: set[str], clock: Clock
) -> int:
    """Mark a company's postings closed when its board no longer lists them.

    Only call this after a successful fetch of that company's whole board.
    Returns how many postings were newly closed.
    """
    prefix = f"{token}:"
    with transaction(conn):
        rows = conn.execute(
            "SELECT id, external_id FROM postings"
            " WHERE source = ? AND substr(external_id, 1, ?) = ? AND closed_at IS NULL",
            (board, len(prefix), prefix),
        ).fetchall()
        gone = [row["id"] for row in rows if row["external_id"] not in open_ids]
        conn.executemany(
            "UPDATE postings SET closed_at = ? WHERE id = ?", [(clock.now, i) for i in gone]
        )
    return len(gone)


def open_at_company(conn: sqlite3.Connection, role_id: int) -> int:
    """Open applications at the company that posted `role_id`, not counting this role."""
    statuses = ", ".join("?" for _ in model.OPEN)
    return conn.execute(
        "SELECT count(*) FROM applications a JOIN roles r ON r.id = a.role_id"
        f" WHERE a.status IN ({statuses}) AND a.role_id != ?"
        " AND r.company_id = (SELECT company_id FROM roles WHERE id = ?)",
        (*model.OPEN, role_id, role_id),
    ).fetchone()[0]
