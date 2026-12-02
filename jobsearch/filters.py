"""Filter and rank jobs against the user's preferences.

`apply()` is the one entry point. It takes jobs from the boards, the user's
preferences and the roles already applied to or skipped, and returns the jobs
to keep, sorted by pay, and the jobs dropped, each with one reason. It does no
I/O, so the CLI decides where jobs come from and where results go.

Checks run in this order, and a dropped job gets the reason of the first one
it fails:

1. Already seen: the same URL, or the same company and title, as a role the
   user applied to or skipped.
2. `companies.skip`: the company's name, or its name followed by more words,
   so skipping "Initech" also skips "Initech Labs".
3. `search.titles`: see `title_match()`. An empty list keeps every title.
   A title that matches only loosely is kept with `title_check` set, for
   Claude to judge.
4. `search.exclude_title_words`.
5. Location, from `jobsearch.location.judge()`.
6. The pay floor, from `jobsearch.pay.figure()`. A floor of 0 turns it off.
   Roles without a usable figure are kept only if `keep_unlisted_pay` is on.
   A figure below the floor that isn't certain keeps the role, with
   `pay_uncertain` set, so Claude can read the posting. A figure Claude
   recorded for the posting wins over the parsed one.
7. Duplicates in the same batch: when two kept postings are the same company
   and title, the one with the higher pay figure stays, matching how the
   tracker merges postings into one role.
"""

from __future__ import annotations

import math
from collections import Counter
from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass

from jobsearch import location, pay
from jobsearch.boards.base import Job
from jobsearch.learned import EMPTY, Learned
from jobsearch.model import company_key, title_key, title_words, url_key
from jobsearch.prefs import Prefs

# --- Titles -------------------------------------------------------------------


# How a posted title compares with the user's titles. See `title_match()`.
MATCH, CHECK, NO = "match", "check", "no"
# A leading "=" marks an entry that matches only as a phrase, never as loose words.
PHRASE_ONLY = "="


def _has_phrase(have: list[str], words: list[str]) -> bool:
    n = len(words)
    return any(have[i : i + n] == words for i in range(len(have) - n + 1))


def title_match(title: str, wanted: Iterable[str]) -> tuple[str, str | None]:
    """How a posted title compares with the user's titles, and the entry that decided.

    - `MATCH`: an entry appears in the title as a phrase, with any words
      around it. "Software Engineer" matches "Senior Software Engineer,
      Backend".
    - `CHECK`: every word of an entry is in the title, but not as a phrase:
      "Engineer, Software" or "Software Development Engineer". Most such
      titles are other roles, but some are wanted ones, so Claude judges them
      by title. `docs/evaluation.md` has the numbers.
    - `NO`: no entry's words are all there.

    Case, accents, punctuation, plurals and short spellings of one word ("Sr.",
    "Mgr") don't matter. Abbreviations of whole phrases, such as "SWE" or "VP",
    are not expanded: setup has Claude propose variants like those, and the
    user approves them into the list. An entry written with a leading "=", as
    in "=Platform Engineer", matches only as a phrase, for entries whose loose
    matches are mostly other roles. A more specific title asks for more:
    "Senior Software Engineer" doesn't match a plain "Software Engineer".
    """
    have = title_words(title)
    have_set = set(have)
    loose = None
    for want in wanted:
        entry = want.strip()
        phrase_only = entry.startswith(PHRASE_ONLY)
        words = title_words(entry.removeprefix(PHRASE_ONLY))
        if not words:
            continue
        if _has_phrase(have, words):
            return MATCH, want
        if loose is None and not phrase_only and set(words) <= have_set:
            loose = want
    return (CHECK, loose) if loose is not None else (NO, None)


def title_matches(title: str, wanted: Iterable[str]) -> bool:
    """Whether a posted title could match: a `MATCH` or a `CHECK`."""
    return title_match(title, wanted)[0] != NO


# The most near misses one search reports, few enough that someone reads them.
NEAR_MISS_LIMIT = 10
# How many postings a word must appear in before its own share of matches
# outweighs the batch's overall share.
_NEAR_MISS_PRIOR = 5


def near_misses(
    dropped: Sequence[str],
    wanted: Iterable[str],
    batch: Iterable[str],
    limit: int = NEAR_MISS_LIMIT,
) -> list[int]:
    """Which titles dropped on title look most like the titles that matched.

    Returns positions in `dropped`, best first: at most `limit`, and one per
    distinct title, since the question a near miss raises is whether that
    title belongs in `search.titles`.

    The titles that matched, loosely or not, show what the user's roles are
    called at these companies. Loose matches aren't dropped, so they're never
    near misses: `find` reports them as title checks. For each word, take the
    share of postings in `batch` (every title seen in the search) with that
    word whose titles matched, pulled toward the batch's overall share when the
    word is rare. A dropped title scores the geometric mean of its words'
    shares, and is a near miss only when that beats the overall share. So when
    "Software Engineer, iOS" matched, "Senior iOS Engineer" ranks high, while
    "Mechanical Engineer" scores low on "mechanical", though both share only
    "Engineer" with the wanted title. Ties go to titles more postings use.
    Everything comes from the batch, so there is no word list to keep up to
    date.
    """
    wanted = list(wanted)
    seen: Counter[str] = Counter()
    matched: Counter[str] = Counter()
    total = hits = 0
    for title in batch:
        words = set(title_words(title))
        seen.update(words)
        total += 1
        if title_matches(title, wanted):
            matched.update(words)
            hits += 1
    if not hits:
        return []
    overall = hits / total

    def share(word: str) -> float:
        return (matched[word] + _NEAR_MISS_PRIOR * overall) / (seen[word] + _NEAR_MISS_PRIOR)

    best: dict[str, list] = {}  # title key -> [score, postings, first position]
    for position, title in enumerate(dropped):
        key = title_key(title)
        if key in best:
            best[key][1] += 1
            continue
        words = set(title_words(title))
        score = math.exp(sum(math.log(share(w)) for w in words) / len(words)) if words else 0.0
        best[key] = [score, 1, position]
    ranked = sorted(
        (v for v in best.values() if v[0] > overall), key=lambda v: (-v[0], -v[1], v[2])
    )
    return [position for _, _, position in ranked[:limit]]


def excluded_word(title: str, exclude: Iterable[str]) -> str | None:
    """The first exclude entry found in the title as whole words, if any.

    Entries match as phrases of whole words, so "intern" catches "Software
    Engineer Intern" but not "Internal Tools Engineer" or "International".
    """
    have = title_words(title)
    for entry in exclude:
        words = title_words(entry)
        if words and _has_phrase(have, words):
            return entry
    return None


# --- Companies ----------------------------------------------------------------


def company_skipped(company: str, skip: Iterable[str]) -> str | None:
    """The skip entry that covers this company, if any."""
    key = company_key(company)
    for entry in skip:
        skip_key = company_key(entry)
        if skip_key and (key == skip_key or key.startswith(skip_key + " ")):
            return entry
    return None


# --- Results ------------------------------------------------------------------


@dataclass(frozen=True)
class Kept:
    job: Job
    yearly_pay: int | None  # the figure from `pay.figure()`, None when unknown
    pay_note: str  # such as "$150,000-$180,000/yr" or "pay not listed"
    location_note: str  # such as "remote, US"
    # The location couldn't be judged, such as a town the tables don't know.
    # Claude looks at these before they're shown as matches.
    location_uncertain: bool = False
    # The title matched only loosely: the entry of `search.titles` whose words
    # it has, not as a phrase. Claude judges the title before it's a match.
    title_check: str | None = None
    # What would settle an uncertain location, from `location.Verdict`.
    unknown_places: tuple[tuple[str, str], ...] = ()
    unstated_scope: bool = False
    # The pay figure is below the floor but not certain, so Claude reads it.
    pay_uncertain: bool = False

    @property
    def settled(self) -> bool:
        """Whether nothing is left that a recorded answer would decide."""
        return not (
            self.title_check or self.unknown_places or self.unstated_scope or self.pay_uncertain
        )


@dataclass(frozen=True)
class Dropped:
    job: Job
    reason: str
    # The check that dropped it, for counting: "seen", "skip", "title",
    # "excluded", "location", "pay" or "duplicate".
    kind: str


@dataclass(frozen=True)
class Result:
    kept: list[Kept]  # highest pay first, unknown pay last
    dropped: list[Dropped]  # in input order, then duplicates


def _figure(job: Job, prefs: Prefs, learned: Learned) -> pay.Figure:
    """The pay figure, from Claude's reading of the posting when there is one."""
    recorded = learned.pay_figure(job.url, prefs.search.currency.upper())
    if recorded is None:
        return pay.figure(job, prefs)
    if recorded.yearly is None:
        return pay.Figure(None, "no base pay stated, as you read it")
    note = f"{pay.money(recorded.yearly, recorded.currency)}/yr, as you read it"
    return pay.Figure(recorded.yearly, note)


def _check(
    job: Job,
    prefs: Prefs,
    seen_roles: Collection[tuple[str, str]],
    seen_urls: Collection[str],
    learned: Learned,
    accepted: Collection[str],
) -> Kept | tuple[str, str]:
    """The job as kept, or `(kind, reason)` for why it's dropped."""
    if url_key(job.url) in seen_urls or (company_key(job.company), title_key(job.title)) in (
        seen_roles
    ):
        return "seen", "already applied to or skipped"
    if entry := company_skipped(job.company, prefs.companies.skip):
        return "skip", f"company on your skip list ({entry})"
    check = None
    if prefs.search.titles:
        tier, entry = title_match(job.title, prefs.search.titles)
        if tier == NO:
            return "title", "title doesn't match your titles"
        if tier == CHECK and url_key(job.url) not in accepted:
            check = entry
    if word := excluded_word(job.title, prefs.search.exclude_title_words):
        return "excluded", f'title contains "{word}"'
    verdict = location.judge(job, prefs.location, learned)
    if not verdict.keep:
        return "location", verdict.reason
    figure = _figure(job, prefs, learned)
    floor = prefs.search.pay_floor
    doubtful = False
    if floor:
        if figure.yearly is None and not prefs.search.keep_unlisted_pay:
            return "pay", f"{figure.note}, and you drop roles without pay"
        if figure.yearly is not None and figure.yearly < floor:
            if figure.certain:
                return (
                    "pay",
                    f"pay {figure.note}, below your {pay.money(floor, prefs.search.currency)} "
                    "floor",
                )
            doubtful = True
    return Kept(
        job,
        figure.yearly,
        figure.note,
        verdict.reason,
        verdict.uncertain,
        title_check=check,
        unknown_places=verdict.unknown,
        unstated_scope=verdict.unstated,
        pay_uncertain=doubtful,
    )


def apply(
    jobs: Iterable[Job],
    prefs: Prefs,
    seen_roles: Collection[tuple[str, str]] = frozenset(),
    seen_urls: Collection[str] = frozenset(),
    learned: Learned = EMPTY,
    accepted: Collection[str] = frozenset(),
) -> Result:
    """Filter and rank jobs.

    `seen_roles` holds `(company_key, title_key)` pairs and `seen_urls` holds
    `url_key` values for roles the user applied to or skipped, both from
    `jobsearch.model`. `learned` holds Claude's recorded answers, and
    `accepted` the `url_key` values of postings whose loosely matching title
    Claude judged a fit in this search.
    """
    kept: list[Kept] = []
    dropped: list[Dropped] = []
    for job in jobs:
        outcome = _check(job, prefs, seen_roles, seen_urls, learned, accepted)
        if isinstance(outcome, Kept):
            kept.append(outcome)
        else:
            kind, reason = outcome
            dropped.append(Dropped(job, reason, kind))
    # Stable sort: equal pay keeps the boards' order.
    kept.sort(key=lambda k: (k.yearly_pay is None, -(k.yearly_pay or 0)))
    unique: list[Kept] = []
    roles: set[tuple[str, str]] = set()
    for item in kept:
        role = (company_key(item.job.company), title_key(item.job.title))
        if role in roles:
            dropped.append(Dropped(item.job, "same role as another posting kept", "duplicate"))
            continue
        roles.add(role)
        unique.append(item)
    return Result(unique, dropped)
