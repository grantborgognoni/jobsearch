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


def cmd_list(args: argparse.Namespace) -> int:
    ws = find_workspace()
    with open_tracker(ws) as conn:
        rows = [{"application_id": r.pop("id"), **r} for r in tracker.applications(conn)]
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

    command("list", cmd_list, "List applications")
    command("status", cmd_status, "Show where every application stands and what needs doing")
