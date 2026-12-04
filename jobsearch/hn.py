"""Hacker News' monthly "Ask HN: Who is hiring?" thread, as a source of roles.

On the first weekday of each month the `whoishiring` account posts the thread,
and employers reply with one top-level comment each. By convention a post's
first line is a header of fields split by "|":

    Initech (YC W20) | Senior Backend Engineer | Remote (US) | $170k-$200k

followed by free text about the company and the roles. Posts are written by
strangers, so they're read as data and parsed conservatively:

- The company is the header's first field, without anything in parentheses.
- A role is a header field that matches one of the user's titles, or, for
  posts that list roles in their text, a short line that starts with a title
  matching one as a whole phrase. Nothing else becomes a title.
- Places and pay come only from header fields (or the role's own line) that
  name a place or a workplace, or state an amount.
- A post without a "|" header, or with no matching title, gives no role.

Each post gives at most one role, the first title that matches, with its link
`https://news.ycombinator.com/item?id=<comment id>`. A post often names several
roles, and one email to the poster covers them, so the others are listed at
the top of the saved text instead of becoming separate roles.

The thread is read from the public HN Search API by Algolia, which needs no key.
https://hn.algolia.com/api
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlencode

from jobsearch import filters, location, model
from jobsearch.boards.base import BoardFormatError, Job, JsonClient
from jobsearch.boards.text import clean, html_to_text, iso_day, pay_lines
from jobsearch.location.tables import HYBRID_RE, ONSITE_RE, REMOTE_RE

NAME = "hn"
TITLE = "Hacker News"
HOSTS = ("hn.algolia.com",)
API = "https://hn.algolia.com/api/v1"
AUTHOR = "whoishiring"
THREAD_PREFIX = "Ask HN: Who is hiring?"
# The account posts three threads a month; the newest few always hold this one.
STORIES_URL = f"{API}/search_by_date?" + urlencode(
    {"tags": f"story,author_{AUTHOR}", "hitsPerPage": 10}
)
ITEM_URL = "https://news.ycombinator.com/item?id={id}"

# Longer than any real company name or title, so a sentence isn't taken for one.
MAX_COMPANY = 80
MAX_TITLE = 100
# A line in a post's text is read as a role only when it looks like a heading:
# short, or a short title followed by "|" or ":" and the role's details.
MAX_ROLE_LINE = 100
MAX_LINE_TITLE_WORDS = 8

_URL = re.compile(r"https?://|www\.|^[\w-]+(?:\.[\w-]+)+(?:/\S*)?$", re.IGNORECASE)
_AMOUNT = re.compile(r"\d")
_MONEY = re.compile(
    r"[$\u20ac\u00a3\u00a5\u20b9]|\b\d+(?:\.\d+)?\s?k\b|\b(?:usd|eur|gbp|cad|aud|salary)\b",
    re.IGNORECASE,
)
_PARENTHESES = re.compile(r"\s*[(\[][^)\]]*[)\]]")
# Where a role's own line moves from the title to its details.
_TITLE_END = re.compile(r"\s*\|\s*|:\s+|\s+[-\u2013\u2014]\s+|\s+\(")
_HEADING_END = re.compile(r"^[^|:]*?(?:\s*\|\s*|:\s+)")
# Several titles in one header field: "Backend Engineer & ML Engineer".
_TITLE_LIST = re.compile(r"\s*(?:,|;|&|\band\b|\bor\b|\s/\s)\s*", re.IGNORECASE)
# Words that make a line a sentence about a role rather than its title, as in
# "We're hiring a Software Engineer: ...".
_PROSE = re.compile(
    r"\b(?:we|we're|our|you|you'll|your|are|is|am|be|looking|hiring|join|seeking|need|want)\b",
    re.IGNORECASE,
)
_BULLET = re.compile(r"^\s*(?:[-*\u2022\u2013]|\d+[.)])\s+")


class ThreadNotFound(BoardFormatError):
    """The search returned no "Who is hiring?" thread."""


@dataclass(frozen=True)
class Thread:
    id: int
    title: str
    url: str


@dataclass
class Read:
    """What one search of the thread found."""

    thread: Thread
    posts: int = 0  # top-level posts in the thread
    jobs: list[Job] = field(default_factory=list)

    def summary(self) -> dict[str, Any]:
        return {
            "thread": self.thread.title,
            "url": self.thread.url,
            "posts": self.posts,
            "roles": len(self.jobs),
        }


def latest_thread(payload: Any) -> Thread:
    """The newest "Who is hiring?" story in a `search_by_date` response."""
    hits = payload.get("hits") if isinstance(payload, dict) else None
    if not isinstance(hits, list):
        raise BoardFormatError("the HN search response has no 'hits' list")
    found = [
        hit
        for hit in hits
        if isinstance(hit, dict)
        and hit.get("author") == AUTHOR
        and clean(hit.get("title")).startswith(THREAD_PREFIX)
        and str(hit.get("objectID", "")).isdigit()
    ]
    if not found:
        raise ThreadNotFound(f'no "{THREAD_PREFIX}" thread from {AUTHOR} in the search results')
    newest = max(found, key=lambda hit: hit.get("created_at_i") or 0)
    story = int(newest["objectID"])
    return Thread(story, clean(newest["title"]), ITEM_URL.format(id=story))


def parse(payload: Any, thread: Thread, titles: Sequence[str], exclude: Sequence[str]) -> Read:
    """Roles from the thread's top-level posts. Does no I/O.

    `titles` and `exclude` are the user's `search.titles` and
    `search.exclude_title_words`, which decide what counts as a title.
    """
    children = payload.get("children") if isinstance(payload, dict) else None
    if not isinstance(children, list):
        raise BoardFormatError("the HN item response has no 'children' list")
    read = Read(thread)
    for post in children:
        if not isinstance(post, dict) or not post.get("text"):
            continue  # deleted or flagged
        read.posts += 1
        job = post_job(post, thread, titles, exclude)
        if job:
            read.jobs.append(job)
    return read


def fetch(client: JsonClient, titles: Sequence[str], exclude: Sequence[str]) -> Read:
    """Read the newest thread. Only fixed URLs are requested, never the user's details."""
    thread = latest_thread(client.get_json(STORIES_URL))
    return parse(client.get_json(f"{API}/items/{thread.id}"), thread, titles, exclude)


def post_job(
    post: dict[str, Any], thread: Thread, titles: Sequence[str], exclude: Sequence[str]
) -> Job | None:
    """The role a post offers that matches the user's titles, or None."""
    post_id = post.get("id")
    if not isinstance(post_id, int) or not titles:
        return None
    # Posts sometimes break lines with a newline instead of a tag.
    text = html_to_text(str(post.get("text")).replace("\n", "<br>"))
    header, _, body = text.partition("\n")
    fields = [clean(f) for f in header.split("|")]
    fields = [f for f in fields if f]
    if len(fields) < 2:
        return None
    company = clean(_PARENTHESES.sub("", fields[0]))
    if not company or len(company) > MAX_COMPANY or _URL.search(company):
        return None

    def wanted(title: str) -> bool:
        return (
            len(title) <= MAX_TITLE
            and not _PROSE.search(title)
            and filters.title_matches(title, titles)
            and filters.excluded_word(title, exclude) is None
        )

    # A field that names a wanted title is a title, even one that also names a
    # place, as in "Software Engineer (US)".
    header_titles = [(value, _header_titles(value, wanted)) for value in fields[1:]]
    places_and_pay = [v for v, named in header_titles if not named and _kind(v) in ("place", "pay")]
    found: list[tuple[str, list[str]]] = []  # (title, the places and pay beside it)
    found += [(t, places_and_pay) for _, named in header_titles for t in named]
    for line in body.splitlines():
        title, rest = _role_line(line)
        if title and _strict(title, titles) and wanted(title):
            own = [f for f in rest if _kind(f) in ("place", "pay")]
            found.append((title, own or places_and_pay))
    titles_found = list(dict.fromkeys(t for t, _ in found))
    if not titles_found:
        return None
    title, beside = found[0]
    places = tuple(f for f in beside if _kind(f) == "place")
    pay_fields = [f for f in beside if _kind(f) == "pay"]
    url = ITEM_URL.format(id=post_id)
    also = titles_found[1:]
    lead = [f"Also listed in this post: {'; '.join(also)}.", ""] if also else []
    description = "\n".join([*lead, text])
    return Job(
        board=NAME,
        board_token=str(thread.id),
        external_id=f"{thread.id}:{post_id}",
        company=company,
        title=title,
        url=url,
        locations=places,
        description=description,
        pay_text="\n".join(dict.fromkeys([*pay_fields, *pay_lines(body).splitlines()])),
        posted_on=iso_day(post.get("created_at")),
        extra={"thread": thread.url, "poster": clean(post.get("author")) or None},
    )


def _kind(value: str) -> str:
    """What a header field holds: "link", "pay", "place" or "other"."""
    if _URL.search(value):
        return "link"
    if _MONEY.search(value) and _AMOUNT.search(value):
        return "pay"
    plain = model.name_key(value)
    if REMOTE_RE.search(plain) or HYBRID_RE.search(plain) or ONSITE_RE.search(plain):
        return "place"
    named = location.named(value)
    if named.metros or named.regions or named.countries:
        return "place"
    return "other"


def _header_titles(value: str, wanted) -> list[str]:
    """The titles in one header field.

    A field naming several wanted titles, as in "Backend Engineer & ML
    Engineer", gives each. Otherwise the whole field is the title, so
    "Platform Engineer, Payments" keeps its team.
    """
    parts = [clean(p) for p in _TITLE_LIST.split(value)]
    matching = [p for p in parts if p and wanted(p)]
    if len(matching) > 1:
        return matching
    return [value] if wanted(value) else matching


def _strict(title: str, titles: Sequence[str]) -> bool:
    """A line in a post's text needs a whole-phrase match, since most lines are prose."""
    return filters.title_match(title, titles)[0] == filters.MATCH


def _role_line(line: str) -> tuple[str, list[str]]:
    """A line of a post's text that reads as a role's heading, as (title, the
    fields after it), or ("", []) for prose.

    Headings are short lines, such as "- Senior Backend Engineer (Remote)",
    or a title followed by "|" or ":", such as "Staff Engineer | NYC | Hybrid".
    """
    line = _BULLET.sub("", line).strip()
    heading = len(line) <= MAX_ROLE_LINE and not line.endswith((".", "?", "!"))
    if not line or not (heading or _HEADING_END.match(line)):
        return "", []
    title = clean(_TITLE_END.split(line, maxsplit=1)[0])
    if len(title.split()) > MAX_LINE_TITLE_WORDS:
        return "", []
    rest = [clean(f) for f in line.split("|")[1:]]
    return title, [f for f in rest if f]
