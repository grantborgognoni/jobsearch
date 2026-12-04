"""The tracker's vocabulary and the rules for moving between statuses.

These lists are checked here rather than in SQL so that adding a value, such as
a new job board, doesn't need a table rebuild.
"""

from __future__ import annotations

import re
import unicodedata
from functools import lru_cache
from itertools import groupby
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

BOARDS = ("greenhouse", "lever", "ashby", "workday")
FITS = ("strong", "good", "stretch")
WORKPLACES = ("remote", "hybrid", "onsite")
# How an application was sent, recorded as its `channel` so outcomes can be
# compared by channel. `hn_email` is an email to a poster in Hacker News'
# monthly "Who is hiring?" thread; `agency_inbound` is a recruiter at an agency
# who reached out first.
CHANNELS = (
    "company_form", "direct_email", "hn_email", "agency_inbound", "referral",
    "linkedin_easy_apply", "other",
)  # fmt: skip

# The path an application normally takes. Moving forward may skip stages,
# for example from applied straight to interview.
LADDER = ("found", "approved", "applied", "screen", "interview", "offer")
# Where an application can end up instead.
CLOSED = ("skipped", "rejected", "withdrawn", "no_response")
STATUSES = LADDER + CLOSED
# Statuses that count as an application in progress, for per-company caps.
OPEN = ("approved", "applied", "screen", "interview", "offer")


def allowed_moves(current: str) -> set[str]:
    """Statuses an application can move to from `current` without a correction."""
    moves: set[str] = set()
    if current in LADDER:
        moves |= set(LADDER[LADDER.index(current) + 1 :])
        moves |= {"rejected", "withdrawn"}
    if current in ("found", "approved"):
        moves.add("skipped")
    if current in ("applied", "screen", "interview"):
        moves.add("no_response")
    if current == "skipped":
        # Changed your mind about a role you passed on.
        moves |= {"approved", "applied"}
    if current == "no_response":
        # They replied after all.
        moves |= {"screen", "interview", "offer", "rejected", "withdrawn"}
    return moves


class InvalidMove(ValueError):
    pass


def check_move(current: str, target: str, correction: bool) -> None:
    if target not in STATUSES:
        raise InvalidMove(f"unknown status {target!r}; use one of {', '.join(STATUSES)}")
    if target == current:
        raise InvalidMove(f"the application is already {current}")
    if target in allowed_moves(current) or correction:
        return
    raise InvalidMove(
        f"can't move from {current} to {target}. If the record is wrong, "
        "pass --correct with a note saying why."
    )


def check_choice(name: str, value: str | None, choices: tuple[str, ...]) -> None:
    if value is not None and value not in choices:
        raise ValueError(f"{name} must be one of {', '.join(choices)}, not {value!r}")


#
# Keys decide when two postings are the same role, so a key that loses
# information hides real roles from the user. Letters and digits in every script
# survive: two Korean titles that differ only in their Korean words are
# different roles. Only accents on Latin letters are dropped, because in other
# scripts the marks are part of the letter (Japanese voicing marks, Devanagari
# vowel signs, the Cyrillic short i), so removing them would merge distinct words.

_COMPANY_SUFFIXES = {"inc", "incorporated", "llc", "ltd", "limited", "corp", "corporation"}
_COMPANY_SUFFIXES |= {"co", "company", "gmbh", "plc", "pbc", "sa", "ag", "bv"}
_TRACKING_PARAMS = re.compile(r"^(utm_.*|gclid|fbclid|ref|refid|source|src|lever-source.*)$")


def _fold(text: str) -> str:
    """Casefold, fold width and ligatures, and drop accents from Latin letters only."""
    if text.isascii():
        return text.lower()  # the same result, and most titles take this path
    text = unicodedata.normalize("NFKC", text).casefold()
    kept: list[str] = []
    latin = False
    for ch in unicodedata.normalize("NFD", text):
        if not unicodedata.combining(ch):
            latin = unicodedata.name(ch, "").startswith("LATIN")
        elif latin:
            continue
        kept.append(ch)
    return unicodedata.normalize("NFC", "".join(kept))


def _is_word_char(ch: str) -> bool:
    # Letters, marks and digits in any script. Marks count so that Indic vowel
    # signs don't split a word in two.
    return unicodedata.category(ch)[0] in "LMN"


def _words(text: str, plus: bool = False) -> list[str]:
    """Folded words in order. With `plus`, a "+" right after a word is a word too.

    "Staff+" is a level above "Staff", and "C++" is not "C", so titles keep the
    plus. A "+" standing alone, as in "Design + Research", only joins words.
    """
    text = _fold(text).replace("&", " and ")
    words: list[str] = []
    after_word = False
    for is_word, run in groupby(text, _is_word_char):
        chunk = "".join(run)
        if is_word:
            words.append(chunk)
        elif plus and after_word and chunk.startswith("+"):
            words.append("+" * (len(chunk) - len(chunk.lstrip("+"))))
        after_word = is_word
    return words


def _plain(text: str) -> str:
    """Folded words separated by single spaces."""
    return " ".join(_words(text))


def _fallback(text: str) -> str:
    # A name made only of symbols still needs a key, or every such name would
    # share the empty one.
    return " ".join(_fold(text).split())


def company_key(name: str) -> str:
    words = _words(name)
    kept = [w for w in words if w not in _COMPANY_SUFFIXES]
    return " ".join(kept or words) or _fallback(name)


# Shortened spellings of a single word, so "Sr. Engineer" and "Senior Engineer"
# are one role and "Sr." matches "Senior". Each one stands for only that word in
# a job title, which makes it spelling rather than knowledge of a field: "Sr."
# is "Senior" in every job. Clippings that could mean two words are left out,
# such as "Eng" (engineer or engineering), "Dev" (developer or development),
# "Tech" (technical or technician) and "Admin" (administrator or administrative).
# Initialisms of phrases ("SWE", "SRE", "TPM", "VP") are left out too: knowing
# that "SRE" means site reliability engineering is domain knowledge. Setup has
# Claude propose such variants, and the user approves them into `search.titles`.
_SPELLINGS = {
    "sr": "senior",
    "snr": "senior",
    "jr": "junior",
    "mgr": "manager",
    "mngr": "manager",
    "dir": "director",
    "engr": "engineer",
    "engg": "engineer",
    "assoc": "associate",
    "asst": "assistant",
    "exec": "executive",
    "mgmt": "management",
    "ops": "operations",
    "rep": "representative",
}
# One word written apart, hyphenated or joined: "Front-End", "Full Stack".
_COMPOUNDS = {
    ("front", "end"): "frontend",
    ("back", "end"): "backend",
    ("full", "stack"): "fullstack",
    ("dev", "ops"): "devops",
    ("e", "commerce"): "ecommerce",
    ("co", "founder"): "cofounder",
}
_STOP_WORDS = {"a", "an", "and", "at", "for", "in", "of", "on", "the", "to", "with"}


def _stem(word: str) -> str:
    # Plurals only, the same on both sides: "Solutions" matches "Solution".
    if len(word) > 3 and word.endswith("s") and not word.endswith(("ss", "us", "is")):
        return word[:-1]
    return word


def title_words(title: str) -> list[str]:
    """A title as normalized words, in order, for matching.

    The tracker's duplicate check and the title filter both use this, so they
    always agree on whether two titles are the same.
    """
    return list(_title_words(title))


# The filter compares every posting with every wanted title, so the wanted
# titles are normalized again and again.
@lru_cache(maxsize=4096)
def _title_words(title: str) -> tuple[str, ...]:
    words = _words(title, plus=True)
    merged: list[str] = []
    i = 0
    while i < len(words):
        pair = tuple(words[i : i + 2])
        if pair in _COMPOUNDS:
            merged.append(_COMPOUNDS[pair])
            i += 2
            continue
        merged.append(_SPELLINGS.get(words[i], words[i]))
        i += 1
    return tuple(_stem(w) for w in merged if w not in _STOP_WORDS)


def title_key(title: str) -> str:
    # A title of only stop words or symbols still gets its own key.
    return " ".join(title_words(title)) or " ".join(_words(title, plus=True)) or _fallback(title)


def name_key(name: str) -> str:
    return _plain(name) or _fallback(name)


def url_key(url: str) -> str:
    """Normalize a URL for matching, keeping parameters that identify a job.

    Some boards put the job ID in the query string, so only tracking parameters
    are dropped.
    """
    parts = urlsplit(url.strip())
    query = sorted(
        (k, v) for k, v in parse_qsl(parts.query) if not _TRACKING_PARAMS.match(k.lower())
    )
    host = parts.netloc.lower().removeprefix("www.")
    path = parts.path.rstrip("/")
    return urlunsplit(("https", host, path, urlencode(query), ""))
