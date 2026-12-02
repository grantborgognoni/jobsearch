"""From a LinkedIn job link to the same role on the company's own job board.

This module never requests anything from linkedin.com or lnkd.in. LinkedIn's
terms prohibit automated access, so everything here works from the link's text
plus what the user or Claude supplies:

1. `parse_link()` reads the job ID from the URL and, when the URL has a
   readable slug such as `senior-engineer-at-initech-4012345678`, guesses the
   title and company from it. A guess is labeled as one, because slugs drop
   punctuation and case and can split a name in the wrong place.
2. `find_company()` looks the company up among tracked companies and the seed
   list. A company in neither needs `jobsearch add-company <careers url>`.
3. `rank()` scores the board's listings against the title: an exact match of
   normalized titles first, then the most words in common. `decide()` picks
   one only when nothing else comes close, so two similar roles, such as the
   same title in two cities, go back to the caller to choose.
4. `record()` writes the board posting and the LinkedIn posting to the same
   role, so a later search recognizes the role instead of offering it again.
"""

from __future__ import annotations

import re
import sqlite3
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

from jobsearch import find, model, tracker
from jobsearch.boards import ADAPTERS
from jobsearch.boards.base import Job
from jobsearch.db import transaction
from jobsearch.errors import JobsearchError

# LinkedIn job IDs are long numbers, 10 digits today. Shorter ones are allowed
# for older postings, but a run of a few digits is more likely part of a slug.
_JOB_ID = re.compile(r"^\d{6,}$")
_SLUG_ID = re.compile(r"^(?P<slug>.+?)-(?P<id>\d{6,})$")
# Hosts that are LinkedIn but not a job link anyone can read offline.
_SHORT_HOSTS = ("lnkd.in",)

# Word overlap, from 0 to 1, below which a listing isn't a candidate at all.
MIN_SCORE = 0.5
# A non-exact best match is picked only when it scores at least this...
CONFIDENT_SCORE = 0.75
# ...and beats the next candidate by at least this much.
CONFIDENT_GAP = 0.15
MAX_CANDIDATES = 5


class LinkError(JobsearchError):
    """The text isn't a LinkedIn job link this module can read."""


@dataclass(frozen=True)
class Link:
    job_id: str
    # The canonical job page, without tracking parameters.
    url: str
    # Read from the URL's slug, when it has one. Guesses, never facts.
    title_guess: str | None = None
    company_guess: str | None = None

    @property
    def external_id(self) -> str:
        return f"li:{self.job_id}"


def parse_link(text: str) -> Link:
    """Read a LinkedIn job link. Raises `LinkError` if it isn't one.

    Handles `/jobs/view/<id>`, `/jobs/view/<slug>-at-<company>-<id>`, links
    from LinkedIn's emails (`/comm/jobs/view/<id>`), search and collection
    pages with `currentJobId=<id>`, country and mobile subdomains, a missing
    scheme, and any tracking parameters.
    """
    raw = text.strip().strip("<>\"'")
    if not raw:
        raise LinkError("no link given")
    if "://" not in raw:
        raw = "https://" + raw.removeprefix("//")
    parts = urlsplit(raw)
    host = (parts.hostname or "").lower()
    if host in _SHORT_HOSTS:
        raise LinkError(
            "lnkd.in short links can only be read by opening them, and jobsearch never "
            "requests LinkedIn. Open the link in your browser and paste the full "
            "linkedin.com/jobs/view/... address."
        )
    if host != "linkedin.com" and not host.endswith(".linkedin.com"):
        raise LinkError(f"{text.strip()!r} isn't a LinkedIn link")

    segments = [unquote(s) for s in parts.path.split("/") if s]
    query = parse_qs(parts.query)
    job_id, slug = None, None
    if "view" in segments:
        after = segments[segments.index("view") + 1 :]
        if after:
            last = after[0]
            if _JOB_ID.match(last):
                job_id = last
            elif match := _SLUG_ID.match(last):
                job_id, slug = match["id"], match["slug"]
    if job_id is None:
        for name in ("currentJobId", "jobId"):
            value = (query.get(name) or [""])[0].strip()
            if _JOB_ID.match(value):
                job_id = value
                break
    if job_id is None:
        raise LinkError(
            "couldn't find a job ID in that LinkedIn link. Open the job on LinkedIn and "
            "copy the link from the address bar or the Share menu."
        )
    title, company = _guess(slug) if slug else (None, None)
    return Link(job_id, f"https://www.linkedin.com/jobs/view/{job_id}/", title, company)


def _guess(slug: str) -> tuple[str | None, str | None]:
    """Title and company from `senior-engineer-at-initech`.

    The last "-at-" splits them, so a company named with "at" in it, or a title
    such as "Engineer at Large", is split wrongly. That's why these are guesses.
    """
    title_part, sep, company_part = slug.lower().rpartition("-at-")
    if not sep:
        title_part, company_part = slug.lower(), ""
    return _words(title_part), _words(company_part)


def _words(part: str) -> str | None:
    words = [w for w in re.split(r"[-_]+", part) if w]
    # Capitalized for display only. Matching ignores case anyway.
    return " ".join(w[:1].upper() + w[1:] for w in words) or None


# --- Finding the company -------------------------------------------------------


@dataclass(frozen=True)
class Company:
    name: str
    board: str
    token: str
    # "tracked" or "seed": where the board came from.
    source: str


def _compact(name: str) -> str:
    # Slugs and display names split words differently: "Open Door" and
    # "opendoor" are the same company.
    return model.company_key(name).replace(" ", "")


def find_company(
    name: str,
    tracked: Iterable[tuple[str, str, str]],
    seed: Iterable[tuple[str, str, str]],
) -> Company | None:
    """The company's board from tracked companies first, then the seed list.

    Names match exactly after normalizing, then with spaces ignored. Last, one
    name may be the other plus more words, "Vandelay" for "Vandelay Industries",
    but only when a single company in the pool fits that way.
    """
    key, compact = model.company_key(name), _compact(name)
    if not key:
        return None
    pools = [("tracked", list(tracked)), ("seed", list(seed))]

    def longer(other: str) -> bool:
        other = model.company_key(other)
        return other.startswith(key + " ") or key.startswith(other + " ")

    for wanted in (lambda n: model.company_key(n) == key, lambda n: _compact(n) == compact):
        for source, pool in pools:
            for row_name, board, token in pool:
                if board in ADAPTERS and wanted(row_name):
                    return Company(row_name, board, token, source)
    for source, pool in pools:
        fits = [row for row in pool if row[1] in ADAPTERS and longer(row[0])]
        if len(fits) == 1:
            return Company(*fits[0], source)
    return None


# --- Matching the title --------------------------------------------------------


@dataclass(frozen=True)
class Candidate:
    job: Job
    # 1.0 for an exact match of normalized titles, otherwise word overlap.
    score: float
    exact: bool


def score(wanted: str, posted: str) -> tuple[float, bool]:
    """How alike two titles are: (score from 0 to 1, whether they're the same).

    Titles are compared as `model.title_words`, the same normalization the
    tracker uses to tell whether two postings are one role. The overlap is
    Jaccard similarity, so extra words on either side lower it.
    """
    if model.title_key(wanted) == model.title_key(posted):
        return 1.0, True
    a, b = set(model.title_words(wanted)), set(model.title_words(posted))
    if not a or not b:
        return 0.0, False
    return len(a & b) / len(a | b), False


def rank(title: str, jobs: Iterable[Job]) -> list[Candidate]:
    """Listings that could be the role, best first. Ties keep the board's order."""
    found = []
    for job in jobs:
        value, exact = score(title, job.title)
        if exact or value >= MIN_SCORE:
            found.append(Candidate(job, value, exact))
    found.sort(key=lambda c: (not c.exact, -c.score))
    return found


def decide(candidates: list[Candidate]) -> tuple[Candidate | None, str]:
    """The one candidate to use, if it's clear, and the confidence in words.

    Confidence is "high" for a single exact match, "medium" for a close match
    well ahead of the rest, "ambiguous" when two or more are close, "low" when
    the best is a weak match, and "none" when nothing matched.
    """
    if not candidates:
        return None, "none"
    best, rest = candidates[0], candidates[1:]
    runner_up = rest[0].score if rest else 0.0
    if best.exact:
        if rest and rest[0].exact:
            return None, "ambiguous"
        return best, "high"
    if best.score - runner_up < CONFIDENT_GAP:
        return None, "ambiguous"
    if best.score >= CONFIDENT_SCORE:
        return best, "medium"
    return None, "low"


# --- Putting it together -------------------------------------------------------


@dataclass
class Resolution:
    """What `resolve()` found. `status` says what happened:

    - "matched": one listing is clearly the role; `match` is set.
    - "ambiguous" or "low": `candidates` are worth showing; nothing was picked.
    - "not_found": the board has no listing like the title.
    - "need_company" / "need_title": neither was given nor read from the link.
    - "unknown_company": the company isn't tracked or in the seed list.
    - "board_error": the board couldn't be fetched; `message` says why.
    """

    status: str
    link: Link
    company: str | None = None
    title: str | None = None
    # Which of company and title were read from the link rather than given.
    guessed: tuple[str, ...] = ()
    board: Company | None = None
    candidates: list[Candidate] = field(default_factory=list)
    match: Candidate | None = None
    confidence: str | None = None
    message: str = ""
    listed: int = 0  # jobs on the board


Fetch = Callable[[Company, Callable[[str], bool], str], list[Job]]


def resolve(
    link: Link,
    *,
    company: str | None,
    title: str | None,
    tracked: Iterable[tuple[str, str, str]],
    seed: Iterable[tuple[str, str, str]],
    fetch: Fetch,
) -> Resolution:
    """Find the role behind `link` on the company's board. Writes nothing.

    `fetch(company, keep, title)` returns the board's jobs; `keep` is a cheap
    title check that paged boards use to skip detail requests for unrelated
    jobs, and a board too big to list can search for `title`.
    """
    guessed = []
    if not company and link.company_guess:
        company, guessed = link.company_guess, [*guessed, "company"]
    if not title and link.title_guess:
        title, guessed = link.title_guess, [*guessed, "title"]
    result = Resolution("need_company", link, company, title, tuple(guessed))
    if not company:
        result.message = (
            "The link doesn't name the company. Pass --company with the name shown on "
            "the LinkedIn posting."
        )
        return result
    board = find_company(company, tracked, seed)
    if board is None:
        result.status = "unknown_company"
        result.message = (
            f"No job board is known for {company!r}. Find its careers page and run "
            "`jobsearch add-company <careers url>`, then try this link again."
        )
        return result
    result.board, result.company = board, board.name
    if not title:
        result.status = "need_title"
        result.message = (
            "The link doesn't include the job title. Pass --title with the title shown on "
            "the LinkedIn posting."
        )
        return result
    try:
        jobs = fetch(board, lambda posted: score(title, posted)[0] >= MIN_SCORE, title)
    except Exception as error:  # the client's errors are reported, not hidden
        result.status = "board_error"
        result.message = f"Couldn't read {board.name}'s {board.board} board: {error}"
        return result
    result.listed = len(jobs)
    result.candidates = rank(title, jobs)[:MAX_CANDIDATES]
    result.match, result.confidence = decide(result.candidates)
    if result.match:
        result.status = "matched"
    elif result.confidence == "none":
        result.status = "not_found"
        result.message = (
            f"None of {board.name}'s {len(jobs)} open roles looks like {title!r}. It may have "
            "closed, or be posted under another title; check with --title."
        )
    else:
        result.status = result.confidence or "low"
        result.message = (
            "More than one role is close, so none was picked. Rerun with --title set to "
            "the exact title you want."
            if result.status == "ambiguous"
            else "The closest role isn't a clear match. Rerun with --title set to its title "
            "if it's the one."
        )
    return result


@dataclass(frozen=True)
class Recorded:
    role_id: int
    board_posting_id: int
    linkedin_posting_id: int
    new_role: bool
    description_path: str


def record(
    conn: sqlite3.Connection, root: Path, link: Link, job: Job, clock: tracker.Clock
) -> Recorded:
    """Record the board posting, then the LinkedIn posting on the same role, together.

    The board posting goes first, under its board's source and ID, so a later
    search sees it as already known. The LinkedIn posting carries the board's
    title, which ties it to the same role, and the ID "li:<job id>", so pasting
    the link again finds the same role.
    """
    with transaction(conn):
        board = tracker.record_posting(conn, tracker.Posting.from_job(job), clock)
        linkedin = tracker.record_posting(
            conn,
            tracker.Posting(
                company=job.company,
                title=job.title,
                url=link.url,
                source="linkedin",
                external_id=link.external_id,
                location="; ".join(job.locations) or None,
                workplace=job.workplace,
            ),
            clock,
        )
    path = find.save_description(root, board.posting_id, job)
    return Recorded(
        board.role_id,
        board.posting_id,
        linkedin.posting_id,
        board.new_role,
        str(path.relative_to(root)),
    )
