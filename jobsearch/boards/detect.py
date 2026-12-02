"""Find a company's job board from a careers page or a job link.

This powers `jobsearch add-company <url>`. There are three steps:

1. Read the URL itself. A link to boards.greenhouse.io, jobs.lever.co,
   jobs.ashbyhq.com or a Workday site names the board and the company's token.
2. Otherwise fetch the page and look for an embedded board: Greenhouse's embed
   script or iframe, links to a hosted board, Ashby's embed script. If the page
   has none, follow one obvious "careers" or "jobs" link and look there.
3. Confirm the best candidate against the board's public API, so a stale embed or
   a mistyped token is caught here rather than at the first search.

Fetching is injected (`fetch_text`, `fetch_json` and `post_json`, which raise
`FetchError`), so this module does no I/O of its own and is tested against
recorded pages.
Nothing is guessed silently: every result says how it was found and whether the
board confirmed it, and when nothing is found the result lists what was tried.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace
from html import unescape
from html.parser import HTMLParser
from typing import Any
from urllib.parse import parse_qs, quote, unquote, urljoin, urlsplit

from jobsearch.http import FetchError, NotFound

FetchText = Callable[[str], str]
FetchJson = Callable[[str], Any]
PostJson = Callable[[str, Any], Any]

# How sure a piece of evidence makes us, highest first. An embed is the company
# wiring its own site to a board, so it beats a link, which could point anywhere.
EMBED = 3
LINK = 2
MENTION = 1  # a board URL in script text or anywhere else in the page
DOMAIN_GUESS = 0  # Greenhouse job IDs with no token; tried only if the API agrees

# Workday sites put a locale such as en-US before the site name.
_LOCALE = re.compile(r"^[a-z]{2}(-[A-Za-z]{2,4})?$")
_WORKDAY_HOST = re.compile(r"^(?P<tenant>[a-z0-9-]+)\.(?P<dc>wd\d+)\.myworkdayjobs\.com$")
# Path segments that are part of a board's URL scheme, never a company token.
_GREENHOUSE_RESERVED = {"embed", "v1", "boards", "api", "jobs", "favicon.ico"}
_LEVER_RESERVED = {"v0", "api", "favicon.ico"}
_ASHBY_RESERVED = {"api", "posting-api", "favicon.ico"}

_BOARD_URL = re.compile(
    r"""(?:https?:)?//(?:[a-z0-9-]+\.)*(?:greenhouse\.io|lever\.co|ashbyhq\.com|myworkdayjobs\.com)"""
    r"""[^\s"'<>\\)]*""",
    re.IGNORECASE,
)
_ASHBY_SETTING = re.compile(r"""organizationHostedJobsPageName["']?\s*[:=]\s*["']([^"']+)["']""")
# The widely copied Lever embed: window.leverJobsOptions = {accountName: "initech"}
_LEVER_SETTING = re.compile(r"""accountName["']?\s*:\s*["']([^"']+)["']""")
_CAREERS_WORDS = re.compile(
    r"\b(careers?|jobs|join (?:us|our team|the team)|open (?:roles|positions)|"
    r"work (?:with|at|for) us|we'?re hiring)\b",
    re.IGNORECASE,
)
_CAREERS_PATH = re.compile(r"/(careers?|jobs|join(?:-us)?|open-(?:roles|positions))(/|$)", re.I)


@dataclass(frozen=True)
class Candidate:
    """A board and token that some piece of evidence points to."""

    board: str
    token: str
    # How it was found, in words, such as "Greenhouse embed script".
    evidence: str
    confidence: int = LINK
    # "eu" for boards hosted in the EU, whose API lives on a different host.
    region: str | None = None


@dataclass(frozen=True)
class Detection:
    """What `detect()` found, or what it tried when it found nothing."""

    board: str | None
    token: str | None
    company: str | None
    # The careers page the board was found on, or None when the URL named the
    # board itself.
    careers_url: str | None
    # How the board was found, such as "the URL" or "Greenhouse embed script on
    # https://initech.example/careers".
    found_by: str | None
    # True when the board's public API said the token exists.
    confirmed: bool
    region: str | None = None
    # Every step taken, in order, so a miss can be explained and a hit checked.
    tried: tuple[str, ...] = ()
    # Everything found, most likely first, including candidates that failed.
    candidates: tuple[Candidate, ...] = ()

    @property
    def found(self) -> bool:
        return self.board is not None


# --- Reading URLs ---------------------------------------------------------------


def from_url(url: str) -> Candidate | None:
    """The board a URL points to, or None if it isn't a known board's URL."""
    url = unescape(url.strip())
    if url.startswith("//"):
        url = "https:" + url
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    segments = [unquote(s) for s in parts.path.split("/") if s]
    query = parse_qs(parts.query)

    if host.endswith("greenhouse.io"):
        return _greenhouse(host, segments, query)
    if host in ("jobs.lever.co", "jobs.eu.lever.co", "api.lever.co", "api.eu.lever.co"):
        return _lever(host, segments)
    if host in ("jobs.ashbyhq.com", "api.ashbyhq.com"):
        return _ashby(host, segments)
    match = _WORKDAY_HOST.match(host)
    if match:
        return _workday(match["tenant"], match["dc"], segments)
    return None


def _greenhouse(host: str, segments: list[str], query: dict[str, list[str]]) -> Candidate | None:
    region = "eu" if ".eu." in host else None
    token = None
    if "for" in query:
        # boards.greenhouse.io/embed/job_board?for=initech and the embed script.
        token = query["for"][0]
    elif host.startswith(("boards-api.", "api.")):
        # boards-api.greenhouse.io/v1/boards/initech/jobs
        if len(segments) >= 3 and segments[:2] == ["v1", "boards"]:
            token = segments[2]
    elif host.startswith(("boards.", "job-boards.")) and segments:
        token = segments[0]
    if not token or token.lower() in _GREENHOUSE_RESERVED:
        return None
    embedded = bool(segments) and segments[0] == "embed"
    return Candidate(
        board="greenhouse",
        token=token,
        evidence="Greenhouse embed URL" if embedded else "Greenhouse board URL",
        confidence=EMBED if embedded else LINK,
        region=region,
    )


def _lever(host: str, segments: list[str]) -> Candidate | None:
    region = "eu" if ".eu." in host else None
    if host.startswith("api."):
        # api.lever.co/v0/postings/initech
        segments = segments[2:] if segments[:2] == ["v0", "postings"] else []
    if not segments or segments[0].lower() in _LEVER_RESERVED:
        return None
    return Candidate(
        board="lever",
        token=segments[0],
        evidence=f"Lever {'EU ' if region else ''}board URL",
        region=region,
    )


def _ashby(host: str, segments: list[str]) -> Candidate | None:
    if host.startswith("api."):
        # api.ashbyhq.com/posting-api/job-board/initech
        segments = segments[2:] if segments[:2] == ["posting-api", "job-board"] else []
    if not segments or segments[0].lower() in _ASHBY_RESERVED:
        return None
    embedded = len(segments) > 1 and segments[1] == "embed"
    return Candidate(
        board="ashby",
        token=segments[0],
        evidence="Ashby embed script URL" if embedded else "Ashby board URL",
        confidence=EMBED if embedded else LINK,
    )


def _workday(tenant: str, dc: str, segments: list[str]) -> Candidate | None:
    # initech.wd5.myworkdayjobs.com/en-US/External/job/... The site name is the
    # first segment that isn't a locale.
    if segments[:2] == ["wday", "cxs"] and len(segments) >= 4:
        # The jobs API itself: /wday/cxs/<tenant>/<site>/jobs
        site = segments[3]
    else:
        segments = [s for s in segments[:2] if not _LOCALE.match(s)] + segments[2:]
        if not segments or segments[0] in ("wday", "job"):
            return None
        site = segments[0]
    return Candidate(
        board="workday",
        token=workday_token(tenant, dc, site),
        evidence="Workday site URL",
        confidence=LINK,
    )


def workday_token(tenant: str, dc: str, site: str) -> str:
    """Pack what a Workday fetch needs into one token: `tenant.wdN/site`.

    The host is `<tenant>.<wdN>.myworkdayjobs.com` and the jobs API is
    `https://<host>/wday/cxs/<tenant>/<site>/jobs`, so all three parts are needed.
    """
    return f"{tenant}.{dc}/{site}"


def workday_parts(token: str) -> tuple[str, str, str]:
    """Unpack a Workday token into (host, tenant, site)."""
    prefix, _, site = token.partition("/")
    tenant, _, dc = prefix.partition(".")
    if not (tenant and dc and site):
        raise ValueError(f"not a Workday token: {token!r}; expected tenant.wdN/site")
    return f"{tenant}.{dc}.myworkdayjobs.com", tenant, site


# --- Reading pages --------------------------------------------------------------


class _PageScan(HTMLParser):
    """Collects the parts of a page that can point to a job board."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.embeds: list[tuple[str, str]] = []  # (tag, src)
        self.links: list[tuple[str, str]] = []  # (href, text)
        self.scripts: list[str] = []
        self._in_script = False
        self._anchor: list[str] | None = None
        self._href = ""

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = {name: value or "" for name, value in attrs}
        if tag in ("script", "iframe") and values.get("src"):
            self.embeds.append((tag, values["src"]))
        if tag == "script":
            self._in_script = True
        if tag == "a" and values.get("href"):
            self._anchor, self._href = [], values["href"]

    def handle_endtag(self, tag: str) -> None:
        if tag == "script":
            self._in_script = False
        if tag == "a" and self._anchor is not None:
            self.links.append((self._href, " ".join("".join(self._anchor).split())))
            self._anchor = None

    def handle_data(self, data: str) -> None:
        if self._in_script:
            self.scripts.append(data)
        elif self._anchor is not None:
            self._anchor.append(data)


def from_html(html: str, page_url: str) -> list[Candidate]:
    """Boards a page embeds or links to, most likely first."""
    scan = _PageScan()
    scan.feed(html)
    scan.close()
    found: list[Candidate] = []

    for tag, src in scan.embeds:
        candidate = from_url(urljoin(page_url, src))
        if candidate:
            what = "embed script" if tag == "script" else "iframe"
            found.append(_restate(candidate, f"{_label(candidate)} {what}", EMBED))
    for script in scan.scripts:
        for token in _ASHBY_SETTING.findall(script):
            found.append(Candidate("ashby", token, "Ashby embed settings", EMBED))
        if "leverJobsOptions" in script:
            for token in _LEVER_SETTING.findall(script):
                found.append(Candidate("lever", token, "Lever embed settings", EMBED))
    for href, _ in scan.links:
        candidate = from_url(urljoin(page_url, href))
        if candidate:
            found.append(_restate(candidate, f"link to a {_label(candidate)} board", LINK))
    # Board URLs anywhere else, such as inside a script that builds the embed.
    for raw in _BOARD_URL.findall(html):
        candidate = from_url(raw)
        if candidate:
            found.append(_restate(candidate, f"{_label(candidate)} URL in the page", MENTION))
    # Links carrying gh_jid are Greenhouse jobs shown on the company's own site.
    # They don't name the token, so the domain is the best guess, and it is only
    # used if the Greenhouse API confirms it.
    if any("gh_jid=" in href for href, _ in scan.links):
        guess = _domain_token(page_url)
        if guess:
            found.append(
                Candidate(
                    board="greenhouse",
                    token=guess,
                    evidence="gh_jid job links, token guessed from the domain",
                    confidence=DOMAIN_GUESS,
                )
            )
    return rank(found)


def rank(candidates: Iterable[Candidate]) -> list[Candidate]:
    """Merge repeats of the same board and token and order by confidence.

    Each distinct board keeps its strongest evidence. Ties go to the one seen
    most often, then to the one seen first.
    """
    best: dict[tuple[str, str], Candidate] = {}
    seen: Counter[tuple[str, str]] = Counter()
    order: dict[tuple[str, str], int] = {}
    for candidate in candidates:
        key = _key(candidate)
        seen[key] += 1
        order.setdefault(key, len(order))
        if key not in best or candidate.confidence > best[key].confidence:
            best[key] = candidate
    return sorted(
        best.values(),
        key=lambda c: (-c.confidence, -seen[_key(c)], order[_key(c)]),
    )


def careers_links(html: str, page_url: str) -> list[str]:
    """Links on a page that obviously lead to its careers or jobs page.

    Only links on the same site count, since board links are read directly.
    """
    scan = _PageScan()
    scan.feed(html)
    scan.close()
    site = _site(page_url)
    current = page_url.rstrip("/")
    links: list[str] = []
    for href, text in scan.links:
        url = urljoin(page_url, href).split("#")[0]
        if not url.startswith(("http://", "https://")) or url.rstrip("/") == current:
            continue
        if _site(url) != site or url in links:
            continue
        if _CAREERS_WORDS.search(text) or _CAREERS_PATH.search(urlsplit(url).path):
            links.append(url)
    return links


def _key(candidate: Candidate) -> tuple[str, str]:
    return (candidate.board, candidate.token.lower())


def _label(candidate: Candidate) -> str:
    name = {"greenhouse": "Greenhouse", "lever": "Lever", "ashby": "Ashby"}.get(
        candidate.board, "Workday"
    )
    return f"{name} EU" if candidate.region == "eu" else name


def _restate(candidate: Candidate, evidence: str, confidence: int) -> Candidate:
    # An embed URL is an embed wherever it turns up, such as in a script that
    # builds the iframe, so it keeps its confidence.
    if candidate.confidence == EMBED:
        confidence = EMBED
    return replace(candidate, evidence=evidence, confidence=confidence)


def _site(url: str) -> str:
    """The registrable part of a host, roughly: initech.com for careers.initech.com.

    Good enough for deciding whether a link stays on the company's site. It
    doesn't know about two-part suffixes such as co.uk, which only makes it a
    little more permissive there.
    """
    host = (urlsplit(url).hostname or "").lower().removeprefix("www.")
    return ".".join(host.split(".")[-2:])


def _domain_token(url: str) -> str | None:
    label = _site(url).split(".")[0]
    return label or None


# --- Confirming with the board's API ---------------------------------------------


# The first page of a Workday listing, asked for as the Workday adapter's
# `search_body(0)` does, so the search that follows can reuse it from the cache.
WORKDAY_FIRST_PAGE = {"appliedFacets": {}, "limit": 20, "offset": 0, "searchText": ""}


def api_url(candidate: Candidate) -> str:
    """The public API URL used to confirm a candidate. Workday's takes a POST."""
    if candidate.board == "workday":
        host, tenant, site = workday_parts(candidate.token)
        return f"https://{host}/wday/cxs/{quote(tenant, safe='')}/{quote(site, safe='')}/jobs"
    token = quote(candidate.token, safe="")
    if candidate.board == "greenhouse":
        # The board endpoint carries the company's display name.
        return f"https://boards-api.greenhouse.io/v1/boards/{token}"
    if candidate.board == "lever":
        host = "api.eu.lever.co" if candidate.region == "eu" else "api.lever.co"
        return f"https://{host}/v0/postings/{token}?mode=json&limit=1"
    return f"https://api.ashbyhq.com/posting-api/job-board/{token}"


@dataclass(frozen=True)
class Confirmation:
    # "confirmed", "missing" (the board says the token doesn't exist) or
    # "unknown" (the call failed for another reason).
    status: str
    company: str | None
    note: str


def confirm(candidate: Candidate, fetch_json: FetchJson, post_json: PostJson) -> Confirmation:
    """Ask the board's public API whether the token exists.

    A `NotFound` error or a None body means the board doesn't exist.
    """
    url = api_url(candidate)
    try:
        if candidate.board == "workday":
            payload = post_json(url, WORKDAY_FIRST_PAGE)
        else:
            payload = fetch_json(url)
    except NotFound:
        return Confirmation("missing", None, f"{url} said not found")
    except FetchError as err:
        return Confirmation("unknown", None, f"{url} failed: {err}")
    if payload is None:
        return Confirmation("missing", None, f"{url} returned nothing")
    if candidate.board == "greenhouse" and isinstance(payload, dict) and "name" in payload:
        name = str(payload.get("name") or "").strip() or None
        return Confirmation("confirmed", name, f"{url} named the board {name!r}")
    if candidate.board == "lever" and isinstance(payload, list):
        return Confirmation("confirmed", None, f"{url} listed postings")
    if candidate.board == "ashby" and isinstance(payload, dict) and "jobs" in payload:
        return Confirmation("confirmed", None, f"{url} listed postings")
    if candidate.board == "workday" and isinstance(payload, dict) and "jobPostings" in payload:
        return Confirmation("confirmed", None, f"{url} listed postings")
    return Confirmation("unknown", None, f"{url} answered in an unexpected shape")


# --- The whole search -------------------------------------------------------------


def detect(
    url: str, fetch_text: FetchText, fetch_json: FetchJson, post_json: PostJson
) -> Detection:
    """Find and confirm the job board behind a careers page or job link.

    Tries the URL itself, then the page's HTML, then one obvious careers link on
    that page. Candidates are confirmed in order of confidence; the first the
    board's API recognizes wins. If no API could be reached, the best candidate is
    returned unconfirmed. A domain guess is never returned unconfirmed.
    """
    url = url.strip()
    if "://" not in url:
        url = "https://" + url
    tried: list[str] = []
    candidates: list[Candidate] = []
    page_url = url

    direct = from_url(url)
    if direct:
        tried.append(f"read the URL: {_label(direct)} token {direct.token!r}")
        candidates.append(_restate(direct, "the URL", EMBED))
    else:
        tried.append("read the URL: not a known job board's address")
        html = _fetch_page(url, fetch_text, tried)
        if html is not None:
            candidates = from_html(html, url)
            tried.append(f"scanned {url}: {_describe(candidates)}")
        if html is not None and not candidates:
            links = careers_links(html, url)[:2]
            if not links:
                tried.append("found no careers or jobs link to follow")
            for link in links:
                linked = _fetch_page(link, fetch_text, tried)
                if linked is None:
                    continue
                candidates = from_html(linked, link)
                tried.append(f"scanned {link}: {_describe(candidates)}")
                if candidates:
                    page_url = link
                    break

    fallback: tuple[Candidate, Confirmation] | None = None
    for candidate in candidates:
        result = confirm(candidate, fetch_json, post_json)
        tried.append(f"confirm {candidate.board} {candidate.token!r}: {result.note}")
        if result.status == "confirmed":
            return _result(candidate, direct, page_url, result.company, tried, candidates)
        if result.status == "unknown" and fallback is None and candidate.confidence > DOMAIN_GUESS:
            fallback = (candidate, result)
    if fallback:
        candidate, _ = fallback
        tried.append(f"could not confirm; returning {candidate.board} {candidate.token!r} as is")
        return _result(candidate, direct, page_url, None, tried, candidates, confirmed=False)
    return Detection(
        board=None,
        token=None,
        company=None,
        careers_url=None,
        found_by=None,
        confirmed=False,
        tried=tuple(tried),
        candidates=tuple(candidates),
    )


def _fetch_page(url: str, fetch_text: FetchText, tried: list[str]) -> str | None:
    try:
        return fetch_text(url)
    except FetchError as err:
        tried.append(f"fetch {url}: failed: {err}")
        return None


def _describe(candidates: list[Candidate]) -> str:
    if not candidates:
        return "no job board found"
    return "found " + ", ".join(f"{c.board} {c.token!r} ({c.evidence})" for c in candidates)


def _result(
    candidate: Candidate,
    direct: Candidate | None,
    page_url: str,
    company: str | None,
    tried: list[str],
    candidates: list[Candidate],
    confirmed: bool = True,
) -> Detection:
    return Detection(
        board=candidate.board,
        token=candidate.token,
        company=company,
        careers_url=None if direct else page_url,
        found_by="the URL" if direct else f"{candidate.evidence} on {page_url}",
        confirmed=confirmed,
        region=candidate.region,
        tried=tuple(tried),
        candidates=tuple(candidates),
    )
