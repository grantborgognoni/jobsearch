"""Commands that record applications and show where they stand."""

from __future__ import annotations

import argparse
from dataclasses import asdict
from datetime import date

from jobsearch import db, model, prefs, status, tracker
from jobsearch.commands.common import CommandError, emit, open_tracker
from jobsearch.workspace import Workspace
from jobsearch.workspace import find as find_workspace


def _company_cap(ws: Workspace, over_cap: bool) -> int | None:
    return None if over_cap else prefs.load(ws.prefs_path).limits.applications_per_company


def cmd_track(args: argparse.Namespace) -> int:
    ws = find_workspace()
    clock = tracker.Clock()
    # One transaction, so a refused application leaves no role or posting behind.
    with open_tracker(ws) as conn, db.transaction(conn):
        role_id = args.role
        recorded = None
        if role_id is None:
            if not (args.company and args.title and args.url):
                raise CommandError("give a role ID, or --company, --title and --url")
            recorded = tracker.record_posting(
                conn,
                tracker.Posting(
                    company=args.company,
                    title=args.title,
                    url=args.url,
                    source=args.source,
                    location=args.location,
                ),
                clock,
            )
            role_id = recorded.role_id
        app_id = tracker.track(
            conn,
            role_id,
            clock,
            status=args.status,
            fit=args.fit,
            fit_reason=args.fit_reason,
            occurred_on=args.on,
            note=args.note,
            cap=_company_cap(ws, args.over_cap),
        )
    result = {"application_id": app_id, "role_id": role_id, "status": args.status}
    if recorded:
        result["new_role"] = recorded.new_role
    emit(result, args.json, f"Tracking application {app_id} (role {role_id}) as {args.status}")
    return 0


def cmd_set_status(args: argparse.Namespace) -> int:
    ws = find_workspace()
    with open_tracker(ws) as conn:
        previous = tracker.set_status(
            conn,
            args.application,
            args.status,
            tracker.Clock(),
            occurred_on=args.on,
            note=args.note,
            correction=args.correct,
            cap=_company_cap(ws, args.over_cap),
        )
    result = {"application_id": args.application, "from": previous, "to": args.status}
    emit(result, args.json, f"Application {args.application}: {previous} -> {args.status}")
    return 0


def cmd_note(args: argparse.Namespace) -> int:
    ws = find_workspace()
    with open_tracker(ws) as conn:
        event_id = tracker.add_note(
            conn, args.application, args.text, tracker.Clock(), occurred_on=args.on
        )
    emit({"event_id": event_id}, args.json, f"Noted on application {args.application}")
    return 0


def _field_pairs(pairs: list[str]) -> dict[str, str]:
    changes: dict[str, str] = {}
    for pair in pairs:
        key, sep, value = pair.partition("=")
        if not sep or not key.strip():
            raise CommandError(f"{pair!r}: write each change as field=value, such as fit=strong")
        changes[key.strip().lower()] = value
    return changes


def cmd_set(args: argparse.Namespace) -> int:
    ws = find_workspace()
    changes = _field_pairs(args.changes)
    currency = prefs.load(ws.prefs_path).search.currency
    with open_tracker(ws) as conn:
        done = tracker.set_fields(
            conn,
            args.application,
            changes,
            tracker.Clock(),
            currency=currency,
            occurred_on=args.on,
            note=args.note,
        )
    result = {"application_id": args.application, "changed": [asdict(c) for c in done]}
    lines = [f"  {c.key}: {c.before or '(none)'} -> {c.after or '(none)'}" for c in done]
    text = (
        f"Application {args.application}:\n" + "\n".join(lines)
        if lines
        else f"Application {args.application}: nothing changed"
    )
    emit(result, args.json, text)
    return 0


def cmd_list(args: argparse.Namespace) -> int:
    ws = find_workspace()
    with open_tracker(ws) as conn:
        own = tracker.custom_fields(conn)
        rows = []
        for r in tracker.applications(conn):
            fields = dict(own.get(r["id"], {}))
            sent_with = {key: fields.pop(key, None) for key in tracker.SENT_WITH}
            rows.append(
                {"application_id": r["id"], **{k: v for k, v in r.items() if k != "id"},
                 **sent_with, "fields": fields}
            )  # fmt: skip
    lines = [
        f"{r['application_id']:>4}  {r['status']:<11} {r['company']}: {r['title']}" for r in rows
    ]
    emit(rows, args.json, "\n".join(lines) or "No applications yet.")
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    ws = find_workspace()
    with open_tracker(ws) as conn:
        result = status.build(conn, date.today())
    emit(asdict(result), args.json, status.render(result))
    return 0


def _date_flags(p: argparse.ArgumentParser) -> None:
    p.add_argument("--on", metavar="YYYY-MM-DD", help="when it happened (default: today)")
    p.add_argument("--note", help="a short note")


def register(command) -> None:
    p = command("track", cmd_track, "Start tracking a role as an application")
    p.add_argument("role", nargs="?", type=int, help="an existing role ID")
    p.add_argument("--company")
    p.add_argument("--title")
    p.add_argument("--url")
    p.add_argument("--source", default="manual", help="where you found it (default: manual)")
    p.add_argument("--location")
    p.add_argument("--status", default="found", choices=model.STATUSES)
    p.add_argument("--fit", choices=model.FITS)
    p.add_argument("--fit-reason")
    p.add_argument("--over-cap", action="store_true", help="approve past the per-company cap")
    _date_flags(p)

    p = command("set-status", cmd_set_status, "Move an application to a new status")
    p.add_argument("application", type=int)
    p.add_argument("status", choices=model.STATUSES)
    p.add_argument("--correct", action="store_true", help="fix a wrong record (needs --note)")
    p.add_argument("--over-cap", action="store_true", help="approve past the per-company cap")
    _date_flags(p)

    p = command("note", cmd_note, "Record something that happened, without changing a status")
    p.add_argument("application", type=int)
    p.add_argument("text")
    p.add_argument("--on", metavar="YYYY-MM-DD", help="when it happened (default: today)")

    p = command("set", cmd_set, "Change an application's details, or a field of your own")
    p.add_argument("application", type=int)
    p.add_argument(
        "changes",
        nargs="+",
        metavar="field=value",
        help="fit, fit_reason, title, location, workplace, pay, pay_period, channel (how it"
        f" was sent: {', '.join(model.CHANNELS)}), resume (the resume version sent), or a name"
        " of your own such as referrer; an empty value clears it",
    )
    _date_flags(p)

    command("list", cmd_list, "List applications")
    command("status", cmd_status, "Show where every application stands and what needs doing")
