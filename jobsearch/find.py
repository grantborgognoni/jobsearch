"""Finding new roles: fetch every company's board, filter, and record what's kept.

This is the part of `/jobsearch:find-jobs` that must be the same every run.
Claude then reads the kept roles and gives each a fit level.

Some roles can't be settled by the rules: a title that matches only loosely,
a town the tables don't know, a remote role that doesn't say where it's open,
or a pay figure below the floor that the posting allows reading another way.
Those roles stay out of the shortlist and are reported as small questions,
grouped so each is asked once. Claude answers with `jobsearch learn`, and
`rejudge()` applies the answers to the roles held back, so they join the
shortlist or are dropped in the same search. Recorded answers apply to every
later search too.
"""

from __future__ import annotations

import json
import re
import sqlite3
from collections import Counter
from collections.abc import Iterable
from dataclasses import asdict, dataclass, field
from pathlib import Path

from jobsearch import filters, hn, learned, location, model, pay, tracker
from jobsearch.boards import ADAPTERS
from jobsearch.boards.base import Job
from jobsearch.errors import JobsearchError
from jobsearch.files import write_atomic
from jobsearch.http import BrowserCheck, HttpClient, NotFound
from jobsearch.prefs import Prefs

# Roles held back for answers, between `find` and `find --rejudge`.
PENDING = Path(".cache") / "find-pending.json"
# How much of a posting's pay lines a pay question shows.
PAY_LINES_LIMIT = 400


@dataclass(frozen=True)
class Source:
    """One company board to search."""

    company: str
    board: str
    token: str


@dataclass(frozen=True)
class Shortlisted:
    role_id: int
    posting_id: int
    company: str
    title: str
    url: str
    yearly_pay: int | None
    pay_note: str
    location_note: str
    department: str | None
    posted_on: str | None
    # The posting's full text, saved so later steps don't refetch it.
    description_path: str


@dataclass
class Report:
    searched: int = 0
    jobs_seen: int = 0
    shortlist: list[Shortlisted] = field(default_factory=list)
    dropped: dict[str, int] = field(default_factory=dict)  # kind -> count
    # A few roles dropped on title that come closest to a wanted title, for
    # Claude or the user to look over. See `filters.near_misses()`.
    near_misses: list[dict[str, str]] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    stale: list[str] = field(default_factory=list)  # companies served from an old cache
    unknown_targets: list[str] = field(default_factory=list)
    # Shortlisted roles whose location the rules couldn't judge and no learned
    # fact would settle, such as "Multiple Locations", grouped by the exact
    # location text, so each distinct one is judged once.
    locations_to_check: list[dict] = field(default_factory=list)
    closed: int = 0
    # Questions about roles held back from the shortlist. Each is asked once,
    # and the answer is recorded with `jobsearch learn`. See the module docs.
    # Titles that match an entry of `search.titles` only loosely, by entry.
    title_checks: list[dict] = field(default_factory=list)
    # Place names the tables don't know, one per name and the place given with it.
    unknown_places: list[dict] = field(default_factory=list)
    # Remote roles that don't say where they're open, by company, with the
    # countries of the company's other postings in this search as evidence.
    unstated_scope: list[dict] = field(default_factory=list)
    # Roles whose pay figure is below the floor but not certain, with their pay lines.
    uncertain_pay: list[dict] = field(default_factory=list)
    # Roles held back until the questions about them are answered. A role's
    # location and pay are asked about once its title is settled.
    pending: int = 0
    # The Hacker News thread read, when `sources.hacker_news` is on: its
    # title, link, how many posts it has and how many gave a role.
    hacker_news: dict | None = None


def sources(
    prefs: Prefs,
    tracked: Iterable[tuple[str, str, str]],
    seed: Iterable[tuple[str, str, str]],
    only: Iterable[str] = (),
) -> tuple[list[Source], list[str]]:
    """The boards to search, targets first, and any target with no known board.

    `tracked` and `seed` hold `(name, board, token)`. Companies you added
    yourself win over the seed list when both name the same company.
    """
    known: dict[str, Source] = {}
    only = list(only)
    # Naming companies searches them wherever they're listed, even with the seed
    # list turned off.
    pools = [tracked, seed] if prefs.companies.use_seed_list or only else [tracked]
    for pool in pools:
        for name, board, token in pool:
            if board in ADAPTERS:
                known.setdefault(model.company_key(name), Source(name, board, token))

    wanted = [model.company_key(name) for name in only]
    if wanted:
        missing = [name for name in only if model.company_key(name) not in known]
        return [known[k] for k in dict.fromkeys(wanted) if k in known], missing

    targets = [model.company_key(name) for name in prefs.companies.targets]
    unknown = [name for name in prefs.companies.targets if model.company_key(name) not in known]
    ordered = [known[k] for k in dict.fromkeys(targets) if k in known]
    ordered += [s for k, s in known.items() if k not in set(targets)]
    return ordered, unknown


def slug(text: str, limit: int) -> str:
    """Lowercase letters and digits joined by hyphens, for file and folder names."""
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:limit].strip("-")


def save_description(root: Path, posting_id: int, job: Job) -> Path:
    """Write the posting's text to `postings/`, so later steps don't refetch it."""
    folder = root / "postings"
    folder.mkdir(exist_ok=True)
    name = f"{posting_id}-{slug(job.company, 60) or 'posting'}-{slug(job.title, 60) or 'posting'}"
    path = folder / f"{name}.md"
    header = [f"# {job.title}", "", f"- Company: {job.company}", f"- Link: {job.url}"]
    if job.locations:
        header.append(f"- Location: {'; '.join(job.locations)}")
    if job.department:
        header.append(f"- Team: {job.department}")
    if job.posted_on:
        header.append(f"- Posted: {job.posted_on}")
    path.write_text("\n".join([*header, "", job.description.strip(), ""]), encoding="utf-8")
    return path


def _not_found(source: Source) -> str:
    return (
        f"{source.company}: no {source.board} board named {source.token!r}. "
        "It may have moved; try `jobsearch add-company <careers page>`."
    )


def _fetch_paged(
    source: Source, client: HttpClient, prefs: Prefs, report: Report
) -> tuple[list[Job], bool]:
    """One company on a paged board, with details only for titles that could match,
    and whether the board's bot check stopped it.

    Its postings are never closed from this listing: it can be searched by title
    instead of listed whole, or mix fresh pages with cached ones, so a missing
    posting doesn't prove it's gone.
    """

    def keep(title: str) -> bool:
        if prefs.search.titles and not filters.title_matches(title, prefs.search.titles):
            return False
        return filters.excluded_word(title, prefs.search.exclude_title_words) is None

    try:
        found = ADAPTERS[source.board].fetch(
            client, source.token, source.company, keep, queries=prefs.search.titles
        )
    except NotFound:
        report.errors.append(_not_found(source))
        return [], False
    except Exception as error:  # one board's failure shouldn't stop the others
        report.errors.append(f"{source.company}: {error}")
        return [], isinstance(error, BrowserCheck)
    missing = [job for job in found if job.extra.get("detail_error")]
    if missing:
        report.errors.append(
            f"{source.company}: couldn't fetch details for {len(missing)} matching roles, so "
            f"they have no description ({missing[0].extra['detail_error']})"
        )
    return found, any(job.extra.get("bot_check") for job in found)


def _hacker_news(client: HttpClient, prefs: Prefs, report: Report) -> list[Job]:
    """Roles from the newest "Who is hiring?" thread. Its postings are never
    closed: each month's thread replaces the last, and a post stays up after
    the role is filled."""
    if not prefs.search.titles:
        report.errors.append(
            f"{hn.TITLE}: set search.titles first. Posts there are free text, so only "
            "roles with titles you want are picked out."
        )
        return []
    try:
        read = hn.fetch(client, prefs.search.titles, prefs.search.exclude_title_words)
    except Exception as error:  # the thread's failure shouldn't stop the boards
        report.errors.append(f"{hn.TITLE}: {error}")
        return []
    report.hacker_news = read.summary()
    return read.jobs


def find(
    conn: sqlite3.Connection,
    root: Path,
    prefs: Prefs,
    client: HttpClient,
    seed: Iterable[tuple[str, str, str]],
    clock: tracker.Clock,
    *,
    only: Iterable[str] = (),
) -> Report:
    """Search every board, filter the jobs, and record the ones kept."""
    report = Report()
    only = list(only)
    to_search, report.unknown_targets = sources(prefs, tracker.board_companies(conn), seed, only)
    report.searched = len(to_search)
    paged = [s for s in to_search if ADAPTERS[s.board].paged]
    whole = [s for s in to_search if not ADAPTERS[s.board].paged]
    urls = [ADAPTERS[s.board].api_url(s.token) for s in whole]
    results = client.fetch_many(urls)

    jobs: list[Job] = []
    # A board's bot check covers all its employers for a while, so after one,
    # the rest of that board's companies wait for the next search.
    checked: dict[str, list[str]] = {}
    for source in paged:
        if source.board in checked:
            checked[source.board].append(source.company)
            continue
        found, blocked = _fetch_paged(source, client, prefs, report)
        jobs.extend(found)
        if blocked:
            checked[source.board] = []
    for board, companies in checked.items():
        if companies:
            report.errors.append(
                f"{board}'s bot check stopped the search, so these weren't searched: "
                f"{', '.join(companies)}. Search again later, or read their career sites in "
                "the browser."
            )
    for source, result in zip(whole, results, strict=True):
        if not result.ok:
            if isinstance(result.error, NotFound):
                report.errors.append(_not_found(source))
            else:
                report.errors.append(f"{source.company}: {result.error}")
            continue
        response = result.response
        try:
            found = ADAPTERS[source.board].parse(response.json(), source.token, source.company)
        except Exception as error:  # a malformed board shouldn't stop the others
            report.errors.append(f"{source.company}: couldn't read the board ({error})")
            continue
        if response.stale:
            report.stale.append(source.company)
        else:
            # Only a fresh, complete listing proves a posting is gone.
            report.closed += tracker.close_missing_postings(
                conn, source.board, source.token, {j.external_id for j in found}, clock
            )
        jobs.extend(found)
    # Naming companies searches just them.
    if prefs.sources.hacker_news and not only:
        jobs.extend(_hacker_news(client, prefs, report))
    report.jobs_seen = len(jobs)

    facts = learned.load(root)
    seen_roles, seen_urls = tracker.seen_keys(conn)
    result = filters.apply(jobs, prefs, seen_roles, seen_urls, facts)
    report.dropped = dict(Counter(d.kind for d in result.dropped))
    title_drops = [
        {
            "company": d.job.company,
            "title": d.job.title,
            "url": d.job.url,
            "kind": d.kind,
            "reason": d.reason,
        }
        for d in result.dropped
        if d.kind == "title"
    ]
    picks = filters.near_misses(
        [entry["title"] for entry in title_drops], prefs.search.titles, [j.title for j in jobs]
    )
    report.near_misses = [title_drops[i] for i in picks]

    held: list[dict] = []
    for kept in result.kept:
        recorded, path = _record(conn, root, kept.job, clock)
        if kept.settled:
            report.shortlist.append(_shortlisted(kept, recorded, path))
        else:
            held.append(_held(kept, recorded, path))
    companies = {item["job"]["company"] for item in held}
    evidence = _countries([j for j in jobs if j.company in companies], facts)
    _ask(report, result.kept, held, evidence)
    report.locations_to_check = _locations_to_check(report.shortlist, result.kept)
    _save_pending(root, held, evidence)
    return report


def rejudge(conn: sqlite3.Connection, root: Path, prefs: Prefs) -> Report:
    """Apply recorded answers to the roles the last search held back.

    Roles whose questions are all answered join the shortlist or are dropped.
    Any still unanswered are asked again and stay held back.
    """
    pending = load_pending(root)
    held = pending["roles"]
    evidence = pending["evidence"]
    jobs = [_job(item["job"]) for item in held]
    accepted = {model.url_key(item["job"]["url"]) for item in held if item.get("accepted")}
    facts = learned.load(root)
    seen_roles, seen_urls = tracker.seen_keys(conn)
    result = filters.apply(jobs, prefs, seen_roles, seen_urls, facts, accepted)
    report = Report(jobs_seen=len(jobs), dropped=dict(Counter(d.kind for d in result.dropped)))
    by_url = {model.url_key(item["job"]["url"]): item for item in held}
    still: list[dict] = []
    for kept in result.kept:
        item = by_url[model.url_key(kept.job.url)]
        recorded = tracker.Recorded(item["role_id"], item["posting_id"], False, False)
        if kept.settled:
            report.shortlist.append(_shortlisted(kept, recorded, item["description_path"]))
        else:
            still.append(_held(kept, recorded, item["description_path"], item.get("accepted")))
    _ask(report, result.kept, still, evidence)
    report.locations_to_check = _locations_to_check(report.shortlist, result.kept)
    _save_pending(root, still, evidence)
    return report


def _record(
    conn: sqlite3.Connection, root: Path, job: Job, clock: tracker.Clock
) -> tuple[tracker.Recorded, str]:
    recorded = tracker.record_posting(conn, tracker.Posting.from_job(job), clock)
    path = save_description(root, recorded.posting_id, job)
    return recorded, str(path.relative_to(root))


def _shortlisted(kept: filters.Kept, recorded: tracker.Recorded, path: str) -> Shortlisted:
    job = kept.job
    return Shortlisted(
        role_id=recorded.role_id,
        posting_id=recorded.posting_id,
        company=job.company,
        title=job.title,
        url=job.url,
        yearly_pay=kept.yearly_pay,
        pay_note=kept.pay_note,
        location_note=kept.location_note,
        department=job.department,
        posted_on=job.posted_on,
        description_path=path,
    )


def _held(
    kept: filters.Kept, recorded: tracker.Recorded, path: str, accepted: bool = False
) -> dict:
    job = asdict(kept.job)
    job.pop("description")
    job.pop("extra")
    return {
        "role_id": recorded.role_id,
        "posting_id": recorded.posting_id,
        "description_path": path,
        "accepted": bool(accepted),
        "job": job,
    }


def _job(data: dict) -> Job:
    fields = dict(data)
    fields["locations"] = tuple(fields.get("locations", ()))
    fields["pay"] = tuple(pay.Pay(**p) for p in fields.get("pay", ()))
    return Job(**fields)


def _countries(jobs: Iterable[Job], facts: learned.Learned) -> dict[str, dict[str, int]]:
    """For each company, how many of its postings name each country.

    Where a company's other roles are is the best evidence for where its
    remote roles that don't say are open.
    """
    counts: dict[str, Counter[str]] = {}
    for job in jobs:
        named = set()
        for place in location.places(job, facts):
            named |= place.countries
        counts.setdefault(job.company, Counter()).update(named)
    return {company: dict(c.most_common(5)) for company, c in counts.items()}


def _ask(report: Report, kept: list[filters.Kept], held: list[dict], evidence: dict) -> None:
    """Group the questions about held roles, so each is asked once."""
    by_url = {model.url_key(k.job.url): k for k in kept}
    titles: dict[str, list[dict]] = {}
    places: dict[tuple[str, str], dict] = {}
    scopes: dict[str, dict] = {}
    for item in held:
        k = by_url[model.url_key(item["job"]["url"])]
        role = item["role_id"]
        if k.title_check:
            # Location and pay are asked about once the title is settled.
            titles.setdefault(k.title_check, []).append(
                {"role_id": role, "company": k.job.company, "title": k.job.title}
            )
            continue
        for name, given in k.unknown_places:
            group = places.setdefault(
                (name, given),
                {"place": name, "given": given, "role_ids": [], "examples": []},
            )
            group["role_ids"].append(role)
            example = "; ".join(k.job.locations)
            if example not in group["examples"] and len(group["examples"]) < 2:
                group["examples"].append(example)
        if k.unstated_scope:
            group = scopes.setdefault(
                k.job.company,
                {
                    "company": k.job.company,
                    "role_ids": [],
                    "other_postings_by_country": evidence.get(k.job.company, {}),
                },
            )
            group["role_ids"].append(role)
        if k.pay_uncertain:
            report.uncertain_pay.append(
                {
                    "role_id": role,
                    "company": k.job.company,
                    "title": k.job.title,
                    "pay_note": k.pay_note,
                    "pay_lines": _pay_lines(k.job),
                }
            )
    report.title_checks = [{"entry": e, "roles": roles} for e, roles in titles.items()]
    report.unknown_places = sorted(places.values(), key=lambda g: -len(g["role_ids"]))
    report.unstated_scope = sorted(scopes.values(), key=lambda g: -len(g["role_ids"]))
    report.pending = len(held)


def _pay_lines(job: Job) -> str:
    if job.pay_text:
        text = " / ".join(line.strip() for line in job.pay_text.splitlines() if line.strip())
        return text if len(text) <= PAY_LINES_LIMIT else text[: PAY_LINES_LIMIT - 3] + "..."
    return "; ".join(f"{p.label + ': ' if p.label else ''}{pay.describe(p)}" for p in job.pay)


def _locations_to_check(shortlist: list[Shortlisted], kept: list[filters.Kept]) -> list[dict]:
    """Group shortlisted roles whose location no learned fact would settle."""
    by_url = {model.url_key(k.job.url): k for k in kept}
    groups: dict[tuple[str, str | None], dict] = {}
    for item in shortlist:
        k = by_url[model.url_key(item.url)]
        if not k.location_uncertain:
            continue
        place = "; ".join(k.job.locations) or "(no location given)"
        group = groups.setdefault(
            (place, k.job.workplace),
            {
                "location": place,
                "workplace": k.job.workplace,
                "reason": k.location_note,
                "role_ids": [],
            },
        )
        group["role_ids"].append(item.role_id)
    return list(groups.values())


class PendingError(JobsearchError):
    pass


def _save_pending(root: Path, held: list[dict], evidence: dict) -> None:
    path = root / PENDING
    path.parent.mkdir(exist_ok=True)
    write_atomic(path, json.dumps({"evidence": evidence, "roles": held}, indent=1))


def load_pending(root: Path) -> dict:
    try:
        return json.loads((root / PENDING).read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise PendingError("no search to re-judge; run `jobsearch find` first") from None


def accept_titles(root: Path, role_ids: Iterable[int]) -> None:
    """Mark held roles whose loose title match Claude judged a fit."""
    pending = load_pending(root)
    wanted = set(role_ids)
    for item in pending["roles"]:
        if item["role_id"] in wanted:
            item["accepted"] = True
    missing = wanted - {item["role_id"] for item in pending["roles"]}
    if missing:
        raise PendingError(
            f"role {min(missing)} isn't held back by the last search; check the role IDs"
        )
    _save_pending(root, pending["roles"], pending["evidence"])


def held_titles(root: Path) -> dict[int, dict]:
    """Held roles by role ID, as saved by the last search."""
    return {item["role_id"]: item for item in load_pending(root)["roles"]}
