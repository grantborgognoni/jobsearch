"""Commands that find roles: searching the boards, and adding a company's board."""

from __future__ import annotations

import argparse
import re
from dataclasses import asdict
from urllib.parse import urlsplit

from jobsearch import find as finder
from jobsearch import prefs, tracker
from jobsearch.boards import detect
from jobsearch.boards.lever import EU_PREFIX
from jobsearch.commands.common import CommandError, emit, http_client, open_tracker, seed_companies
from jobsearch.workspace import find as find_workspace

BOARD_HOSTS = ("greenhouse.io", "lever.co", "ashbyhq.com", "myworkdayjobs.com")
# Labels that end a domain without naming anyone, as in initech.co.uk.
PUBLIC_SUFFIX_PIECES = {"ac", "co", "com", "edu", "gov", "net", "org"}


def _site_domain(url: str | None) -> str | None:
    """The company's own domain from a careers URL, or None for a board's URL."""
    if not url:
        return None
    host = (urlsplit(url).hostname or "").lower().removeprefix("www.")
    if not host or host.endswith(BOARD_HOSTS):
        return None
    return host


def _name_for(detection: detect.Detection, domain: str | None) -> str:
    """A display name when the board's API gives none, as Lever's, Ashby's and Workday's don't.

    It comes from what identifies the board, such as a Workday tenant, so two
    companies don't end up under one made-up name.
    """
    if detection.company:
        return detection.company
    if detection.board == "workday":
        label = detect.workday_parts(detection.token)[1]
    elif detection.board in ("lever", "ashby"):
        label = detection.token
    else:
        label = _domain_label(domain) or detection.token
    return " ".join(part.capitalize() for part in re.split(r"[-_ ]+", label) if part)


def _domain_label(domain: str | None) -> str | None:
    """The company's part of a domain: initech for careers.initech.co.uk."""
    labels = domain.split(".")[:-1] if domain else []
    while labels and labels[-1] in PUBLIC_SUFFIX_PIECES:
        labels.pop()
    return labels[-1] if labels else None


def cmd_add_company(args: argparse.Namespace) -> int:
    ws = find_workspace()
    client = http_client(ws)
    detection = detect.detect(
        args.url,
        fetch_text=lambda url: client.get(url).body.decode("utf-8", "replace"),
        fetch_json=client.get_json,
        post_json=client.post_json,
    )
    if not detection.found:
        tried = "\n".join(f"  - {step}" for step in detection.tried)
        raise CommandError(f"couldn't find a job board for {args.url}. Tried:\n{tried}")
    if not detection.confirmed and not args.force:
        raise CommandError(
            f"found {detection.board} board {detection.token!r} ({detection.found_by}), but "
            "couldn't confirm it exists. Check the link, or pass --force to add it anyway."
        )
    token = detection.token
    if detection.board == "lever" and detection.region == "eu":
        token = EU_PREFIX + token
    domain = _site_domain(detection.careers_url) or _site_domain(args.url)
    name = args.name or _name_for(detection, domain)
    with open_tracker(ws) as conn:
        company_id = tracker.set_board(
            conn, name, detection.board, token, tracker.Clock(), name_given=bool(args.name)
        )
    result = {
        "company_id": company_id,
        "name": name,
        "board": detection.board,
        "token": token,
        "confirmed": detection.confirmed,
        "found_by": detection.found_by,
    }
    lines = [f"Added {name}: {detection.board} board {token!r}, found by {detection.found_by}."]
    if not args.name and not detection.company:
        lines.append(f"The board doesn't give a name, so it's {name!r}. Fix it with --name.")
    emit(result, args.json, "\n".join(lines))
    return 0


def cmd_find(args: argparse.Namespace) -> int:
    ws = find_workspace()
    loaded = prefs.load(ws.prefs_path)
    client = http_client(ws, refresh=args.refresh)
    with open_tracker(ws) as conn:
        if args.rejudge:
            report = finder.rejudge(conn, ws.root, loaded)
        else:
            report = finder.find(
                conn,
                ws.root,
                loaded,
                client,
                seed_companies(),
                tracker.Clock(),
                only=args.company,
            )
    # Re-judging returns only the held roles now settled, so it shows them all.
    limit = 0 if args.rejudge else args.limit
    shortlist = report.shortlist[:limit] if limit else report.shortlist
    data = asdict(report)
    data["shortlist"] = [asdict(s) for s in shortlist]
    data["more"] = len(report.shortlist) - len(shortlist)
    emit(data, args.json, _render(report, shortlist, args.rejudge))
    return 0


def _render(report: finder.Report, shortlist: list[finder.Shortlisted], rejudge: bool) -> str:
    """The report for people, listing `shortlist`, the part of the shortlist to show."""
    if rejudge:
        lines = [
            f"Re-judged {report.jobs_seen} roles held back: {len(report.shortlist)} now match, "
            f"{sum(report.dropped.values())} left out, {report.pending} still held back."
        ]
    else:
        lines = [
            f"Searched {report.searched} companies, {report.jobs_seen} open roles, "
            f"{len(report.shortlist)} new ones match."
        ]
        if report.pending:
            lines.append(
                f"{report.pending} more are held back until the questions below are answered."
            )
        if report.hacker_news:
            thread = report.hacker_news
            lines.append(
                f"Also read {thread['thread']}: {thread['posts']} posts, "
                f"{thread['roles']} with a title you want."
            )
    for item in shortlist:
        lines.append(f"  role {item.role_id:>4}  {item.company}: {item.title}")
        lines.append(f"             {item.pay_note}; {item.location_note}")
    if len(shortlist) < len(report.shortlist):
        lines.append(f"  ...and {len(report.shortlist) - len(shortlist)} more (use --limit 0)")
    if report.dropped:
        counts = sorted(report.dropped.items(), key=lambda kv: -kv[1])
        lines.append("Left out, by reason: " + ", ".join(f"{kind} {n}" for kind, n in counts))
    if report.near_misses:
        lines.append(f"Near misses on title ({len(report.near_misses)}), worth a look:")
        lines += [f"  {m['company']}: {m['title']}" for m in report.near_misses[:15]]
    if report.locations_to_check:
        lines.append(f"Locations to check ({len(report.locations_to_check)}):")
        for group in report.locations_to_check[:10]:
            roles = ", ".join(map(str, group["role_ids"]))
            lines.append(f"  {group['location']} (roles {roles}): {group['reason']}")
    lines += _question_lines(report)
    if report.closed:
        lines.append(f"{report.closed} tracked postings have closed.")
    for name in report.unknown_targets:
        lines.append(f"No board known for {name}. Add it with `jobsearch add-company <url>`.")
    if report.stale:
        lines.append("Using cached results for: " + ", ".join(report.stale))
    lines += [f"Problem: {error}" for error in report.errors]
    return "\n".join(lines)


def _question_lines(report: finder.Report) -> list[str]:
    """The questions a search asks, answered with `jobsearch learn`."""
    lines = []
    if report.title_checks:
        count = sum(len(group["roles"]) for group in report.title_checks)
        lines.append(f"Titles that match loosely ({count}), to keep or skip:")
        for group in report.title_checks:
            lines.append(f"  {group['entry']}:")
            lines += [
                f"    role {r['role_id']:>4}  {r['company']}: {r['title']}" for r in group["roles"]
            ]
    if report.unknown_places:
        lines.append(f"Places to look up ({len(report.unknown_places)}):")
        for group in report.unknown_places:
            given = f" ({group['given']})" if group["given"] else ""
            lines.append(
                f"  {group['place']}{given}: {len(group['role_ids'])} roles, "
                f"such as {group['examples'][0]!r}"
            )
    if report.unstated_scope:
        lines.append(f"Remote roles that don't say where ({len(report.unstated_scope)} companies):")
        for group in report.unstated_scope:
            where = ", ".join(f"{c} {n}" for c, n in group["other_postings_by_country"].items())
            lines.append(
                f"  {group['company']}: {len(group['role_ids'])} roles; other postings: "
                f"{where or 'none placed'}"
            )
    if report.uncertain_pay:
        lines.append(f"Pay to read ({len(report.uncertain_pay)}):")
        for item in report.uncertain_pay:
            lines.append(f"  role {item['role_id']:>4}  {item['company']}: {item['title']}")
            lines.append(f"             {item['pay_note']}: {item['pay_lines']}")
    return lines


def register(command) -> None:
    p = command("find", cmd_find, "Search job boards for new roles that match your preferences")
    p.add_argument("--company", action="append", default=[], help="search only this company")
    p.add_argument("--refresh", action="store_true", help="ignore cached board responses")
    p.add_argument("--limit", type=int, default=25, help="roles to show (0 for all)")
    p.add_argument(
        "--rejudge",
        action="store_true",
        help="apply answers recorded with `jobsearch learn` to the roles the last search held back",
    )

    p = command("add-company", cmd_add_company, "Add a company from its careers page or a job link")
    p.add_argument("url")
    p.add_argument("--name", help="the company's name, when the board doesn't give one")
    p.add_argument("--force", action="store_true", help="add a board that couldn't be confirmed")
