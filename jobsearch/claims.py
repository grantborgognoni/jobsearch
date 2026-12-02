"""The numeric claim check: every number in a draft must trace to the profile.

This is the mechanical half of claim checking. The claim tracer agent does the
judgment half (employers, titles, tools, wording). Here a number traces when the
profile states the same number, or a draft rounds a profile number down:

- "12K+" traces to 12,480 (rounded down to the thousand), "15K" doesn't.
- Rounding goes to a multiple of a power of ten, or of 5 or 25 times one, and
  stays within 25% of the fact, so 47 can become "45+" or "40+", but 3 can't
  become 2 and 820 can't become 500.
- "nearly", "almost", "close to" and "just under" allow rounding up by less than
  10%: "nearly 13K" traces to 12,480.
- Percentages match percentages and multiples match multiples, so "3x" traces
  to "tripled" or "3 times", and "40%" doesn't trace to a count of 40.
- Years must match exactly. A month and year ("Mar 2021", "03/2021") needs that
  month and year in the profile. A year alone traces to any date in that year.

Numbers that are structure, not claims, are ignored and listed with a reason:
list numbering, links and email addresses, phone numbers, names with digits
(S3, K8s, Q3), idioms such as 24/7 and 1:1, and scheduling: times of day and
dates without a year ("Tuesday, Dec 9").
"""

from __future__ import annotations

import math
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path

from jobsearch.profile import FACT_FILES, FILES, strip_comments

# --- What a number is ------------------------------------------------------------


@dataclass(frozen=True)
class Number:
    text: str  # as written
    kind: str  # "amount", "percent", "multiple", "year" or "month"
    value: float  # the year, for "year" and "month"
    line: int
    source: str = ""  # the file it came from
    month: int | None = None
    approx_up: bool = False  # "nearly 13K": may round up a little
    column: int = 0


@dataclass(frozen=True)
class Ignored:
    text: str
    line: int
    reason: str


_MONTHS = {
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
    "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12,
}  # fmt: skip
_MONTH = (
    r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|June?|July?|Aug(?:ust)?"
    r"|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
)
_YEAR = r"(?:19|20)\d{2}"

_SMALL = {
    "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
    "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14,
    "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19,
}  # fmt: skip
_TENS = {
    "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50,
    "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90,
}  # fmt: skip
_ONES = {"one": 1, **{k: v for k, v in _SMALL.items() if v < 10}}
_SCALES = {"hundred": 1e2, "thousand": 1e3, "million": 1e6, "billion": 1e9, "trillion": 1e12}
# "One" is left out of the number words: "one of the first" is rarely a claim.
_WORD_NUMBER = re.compile(
    rf"\b(?:(?P<tens>{'|'.join(_TENS)})(?:[- ](?P<ones>{'|'.join(_ONES)}))?"
    rf"|(?P<small>{'|'.join(_SMALL)}))"
    rf"(?:\s+(?P<scale>{'|'.join(_SCALES)}))?"
    r"(?P<times>\s+times\b|-?fold\b)?\b",
    re.IGNORECASE,
)
_MULTIPLE_WORDS = re.compile(
    r"\b(?:(?P<two>doubl(?:ed|ing))|(?P<three>tripl(?:ed|ing))|(?P<four>quadrupl(?:ed|ing))"
    r"|(?P<five>quintupl(?:ed|ing))|(?P<ten>tenfold)|(?P<half>halv(?:ed|ing)|cut in half))\b",
    re.IGNORECASE,
)

# Units that may follow a number directly, such as "10ms" or "50GB". Any other
# letters make the number part of a name, such as "2FA" or "5G".
_UNITS = {
    "ms", "s", "sec", "secs", "min", "mins", "h", "hr", "hrs", "d", "w", "mo", "yr",
    "yrs", "kb", "mb", "gb", "tb", "pb", "st", "nd", "rd", "th", "m", "rps", "qps", "am", "pm",
}  # fmt: skip
_NUMERAL = re.compile(
    r"(?P<currency>[$€£¥₹])?\s?"
    r"(?<![\w.,])(?P<num>\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)"
    r"(?P<scale>\s?(?:thousand|million|billion|trillion)\b|(?:MM|bn|BN|[kKMbB])(?![A-Za-z]))?"
    r"(?P<plus>\+)?"
    r"(?P<unit>\s?%|\s(?:percent|per cent|pct)\b|[xX\u00d7](?![A-Za-z])|\s?times\b|-?fold\b"
    r"|[A-Za-z]+)?"
)
_SCALE_LETTERS = {"k": 1e3, "m": 1e6, "mm": 1e6, "b": 1e9, "bn": 1e9}
# Words that say a number is a little above the fact. "About" and "around"
# don't say which way, so they're held to rounding down.
_APPROX_UP = re.compile(
    r"\b(?:nearly|almost|close to|just under|approaching)\s*\W{0,2}$", re.IGNORECASE
)

# Structure and idioms, checked before numbers so their digits aren't read.
_LINK_TARGET = re.compile(r"\]\(([^)\s]*)\)")
_URL = re.compile(r"\b(?:https?://|www\.)\S+|\b[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_PHONE = re.compile(
    r"(?<![\w+])(?:"
    # International, starting with "+": "+44 20 7946 0000", "+44 (0)20 7946 0000".
    r"\+\d{1,3}(?:[ .-]?\(\d{1,4}\))?(?:[ .-]?\d{1,4}){2,6}"
    # North American: "(555) 010-0199", "555.010.0199", "1-555-010-0199".
    r"|(?:1[ .-]?)?(?:\(\d{3}\) ?|\d{3}[ .-])\d{3}[ .-]\d{4}"
    r")(?!\w)"
)
_LIST_MARKER = re.compile(r"^\s*(?:#{1,6}\s*)?(\d+)[.)](?=\s)")
_IDIOMS = re.compile(
    r"\b24/7\b|\b24x7\b|\b1:1s?\b|\b1-on-1s?\b|\b401\(k\)|\b360-degree\b"
    r"|\b(?:two|three|four|multi)-(?:way|factor|tier|phase|step|sided|pronged)\b",
    re.IGNORECASE,
)
_NAME_WITH_DIGITS = re.compile(r"\b[A-Za-z][A-Za-z.]*\d[\w.]*|\b\d+[A-Za-z]+\d[\w]*")
_TIME = re.compile(
    r"\b\d{1,2}(?::\d{2})?\s?(?:am|pm|a\.m\.|p\.m\.)(?![A-Za-z])|\b\d{1,2}:\d{2}\b",
    re.IGNORECASE,
)
_MONTH_DAY = re.compile(
    rf"\b{_MONTH}\.?\s+\d{{1,2}}(?:st|nd|rd|th)?\b(?!,?\s*{_YEAR})"
    r"|\b\d{1,2}(?:st|nd|rd|th)?\s+(?:of\s+)?" + _MONTH + rf"\b(?!,?\s*{_YEAR})"
    r"|\bthe\s+\d{1,2}(?:st|nd|rd|th)\b",
    re.IGNORECASE,
)
_MONTH_YEAR = re.compile(
    rf"\b(?P<name>{_MONTH})\.?\s+(?:\d{{1,2}}(?:st|nd|rd|th)?,?\s+)?(?P<year>{_YEAR})\b"
    rf"|\b(?P<mm>0?[1-9]|1[0-2])/(?P<year2>{_YEAR})\b"
    rf"|\b(?P<year3>{_YEAR})-(?P<mm3>0[1-9]|1[0-2])(?:-\d{{2}})?\b(?!-?\d)",
    re.IGNORECASE,
)
_SHORT_RANGE = re.compile(
    rf"\b(?P<start>{_YEAR})\s*[-\u2013\u2014/]\s*(?P<end>\d{{2}})\b(?![\d%]|[.,]\d)"
)
_APOSTROPHE_YEAR = re.compile(r"(?<!\w)['\u2019](?P<yy>\d{2})\b(?!['\u2019\w])")


def _mask(chars: list[str], start: int, end: int) -> None:
    for i in range(start, end):
        chars[i] = " "


def _scan_line(line: str, number: int, source: str) -> tuple[list[Number], list[Ignored]]:
    """Numbers and ignored numbers in one line, in a fixed order of passes.

    Each pass blanks out what it took, so a later pass can't read it again.
    """
    chars = list(line)
    found: list[Number] = []
    ignored: list[Ignored] = []

    def text() -> str:
        return "".join(chars)

    def ignore(pattern: re.Pattern, reason: str, group: int = 0, *, words: bool = False) -> None:
        for match in pattern.finditer(text()):
            span = match.span(group)
            raw = line[span[0] : span[1]]
            if words or any(c.isdigit() for c in raw):
                ignored.append(Ignored(raw.strip(), number, reason))
            _mask(chars, *span)

    def add(match: re.Match, kind: str, value: float, month: int | None = None) -> None:
        start, end = match.span()
        before = text()[max(0, start - 20) : start]
        up = bool(_APPROX_UP.search(before))
        raw = line[start:end].strip()
        found.append(Number(raw, kind, value, number, source, month, up, start))
        _mask(chars, start, end)

    ignore(_LINK_TARGET, "in a link", 1)
    ignore(_URL, "in a link or address")
    _phones(chars, number, ignored)
    ignore(_LIST_MARKER, "list numbering", 1)
    ignore(_IDIOMS, "an idiom, not a count", words=True)
    ignore(_TIME, "a time of day, for scheduling")
    ignore(_MONTH_DAY, "a date without a year, for scheduling")

    for match in _MONTH_YEAR.finditer(text()):
        if match.group("name"):
            month = _MONTHS[match.group("name")[:3].lower()]
            year = int(match.group("year"))
        elif match.group("mm"):
            month, year = int(match.group("mm")), int(match.group("year2"))
        else:
            month, year = int(match.group("mm3")), int(match.group("year3"))
        add(match, "month", year, month)
    for match in _SHORT_RANGE.finditer(text()):
        start = int(match.group("start"))
        end = start // 100 * 100 + int(match.group("end"))
        if end <= start:
            continue
        column = match.start()
        found.append(Number(match.group("start"), "year", start, number, source, column=column))
        found.append(Number(match.group("end"), "year", end, number, source, column=column + 1))
        _mask(chars, *match.span())
    for match in _APOSTROPHE_YEAR.finditer(text()):
        yy = int(match.group("yy"))
        add(match, "year", (2000 if yy < 70 else 1900) + yy)

    ignore(_NAME_WITH_DIGITS, "part of a name, such as S3 or K8s")

    for match in _NUMERAL.finditer(text()):
        parsed = _numeral(match)
        if parsed is None:
            raw = line[match.start("num") : match.end()].strip()
            ignored.append(Ignored(raw, number, "part of a name, such as 2FA or 5G"))
            _mask(chars, *match.span())
            continue
        add(match, *parsed)
    for match in _MULTIPLE_WORDS.finditer(text()):
        if match.group("half"):
            add(match, "percent", 50)
        else:
            value = {"two": 2, "three": 3, "four": 4, "five": 5, "ten": 10}[match.lastgroup]
            add(match, "multiple", value)
    for match in _WORD_NUMBER.finditer(text()):
        if match.group("tens"):
            value = _TENS[match.group("tens").lower()]
            value += _ONES.get((match.group("ones") or "").lower(), 0)
        else:
            value = _SMALL[match.group("small").lower()]
        if match.group("scale"):
            value *= _SCALES[match.group("scale").lower()]
        add(match, "multiple" if match.group("times") else "amount", value)
    found.sort(key=lambda n: n.column)
    return found, ignored


def _phones(chars: list[str], number: int, ignored: list[Ignored]) -> None:
    """Ignore phone numbers: the shapes `_PHONE` knows, with ten or more digits.

    Year ranges and team sizes, such as "(2016-2019)" or "(12)", are left to
    the other passes.
    """
    for match in _PHONE.finditer("".join(chars)):
        if sum(c.isdigit() for c in match.group(0)) >= 10:
            ignored.append(Ignored(match.group(0).strip(), number, "a phone number"))
            _mask(chars, *match.span())


def _numeral(match: re.Match) -> tuple[str, float] | None:
    """(kind, value) for a written number, or None when it's part of a name."""
    raw = match.group("num")
    value = float(raw.replace(",", ""))
    unit = (match.group("unit") or "").strip().lower()
    scale = (match.group("scale") or "").strip()
    currency = bool(match.group("currency"))
    if scale:
        value *= _SCALES.get(scale.lower()) or _SCALE_LETTERS[scale.lower()]
    elif unit == "m" and currency:
        value *= 1e6  # "$5m" is millions; a bare "5m" is a unit, such as minutes
    if unit in ("%", "percent", "per cent", "pct"):
        return "percent", value
    if unit in ("x", "\u00d7", "times", "fold", "-fold"):
        return "multiple", value
    if unit and unit not in _UNITS:
        return None
    is_plain = not (currency or scale or unit or match.group("plus") or "," in raw or "." in raw)
    if is_plain and len(raw) == 4 and 1900 <= value <= 2099:
        return "year", value
    return "amount", value


def extract(text: str, *, source: str = "") -> tuple[list[Number], list[Ignored]]:
    """Every number in a Markdown text, and the numbers ignored as structure."""
    numbers: list[Number] = []
    ignored: list[Ignored] = []
    for index, line in enumerate(strip_comments(text).splitlines(), start=1):
        found, skipped = _scan_line(line, index, source)
        numbers += found
        ignored += skipped
    return numbers, ignored


# --- Matching --------------------------------------------------------------------

# Rounding steps: every power of ten, and 5 and 25 times one. Steps of 1 and 2
# alone aren't rounding for whole numbers: 3 users is never "2 users".
# A rounded number also stays within a quarter of the fact, so "10K+" traces to
# 12,480 but "500" doesn't trace to 820.
_MAX_ROUNDING = 0.25
_STEPS = sorted(
    {10.0**k for k in range(-3, 13)}
    | {5 * 10.0**k for k in range(-2, 12)}
    | {25 * 10.0**k for k in range(0, 11)}
)


def _close(a: float, b: float) -> bool:
    return math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-9)


def rounds_to(claim: float, fact: float, *, up: bool = False) -> bool:
    """True when `claim` is `fact`, or `fact` rounded down to a round step.

    With `up`, as after "nearly", rounding up by less than 10% also counts.
    """
    if _close(claim, fact):
        return True
    if claim <= 0 or fact <= 0:
        return False
    if claim < fact:
        if (fact - claim) / fact > _MAX_ROUNDING:
            return False
        steps = (s for s in _STEPS if s <= fact)
        return any(_close(math.floor(fact / s + 1e-9) * s, claim) for s in steps)
    if up and (claim - fact) / claim < 0.1:
        return any(_close(math.ceil(fact / s - 1e-9) * s, claim) for s in _STEPS)
    return False


def traces(claim: Number, fact: Number) -> bool:
    if claim.kind == "month":
        return fact.kind == "month" and (fact.value, fact.month) == (claim.value, claim.month)
    if claim.kind == "year":
        # A year traces to any date in that year, or to the same whole number.
        return fact.kind in ("year", "month", "amount") and _close(fact.value, claim.value)
    if claim.kind == "amount" and fact.kind == "year":
        return _close(fact.value, claim.value)
    if claim.kind != fact.kind:
        return False
    return rounds_to(claim.value, fact.value, up=claim.approx_up)


def _distance(claim: Number, fact: Number) -> float:
    if claim.kind in ("year", "month"):
        months = lambda n: n.value * 12 + (n.month or 6)  # noqa: E731
        return abs(months(claim) - months(fact))
    if claim.value <= 0 or fact.value <= 0:
        return abs(claim.value - fact.value)
    return abs(math.log(claim.value / fact.value))


def _family(kind: str) -> set[str]:
    return {"year", "month"} if kind in ("year", "month") else {kind}


def closest(claim: Number, facts: list[Number], limit: int = 3) -> list[Number]:
    """The profile numbers nearest a claim, among numbers of the same kind."""
    same = [f for f in facts if f.kind in _family(claim.kind)]
    ranked = sorted(same, key=lambda f: (_distance(claim, f), f.source, f.line))
    seen: set[tuple[str, str]] = set()
    picked = []
    for fact in ranked:
        key = (fact.text, fact.source)
        if key not in seen:
            seen.add(key)
            picked.append(fact)
        if len(picked) == limit:
            break
    return picked


# --- The check -------------------------------------------------------------------


@dataclass
class Report:
    draft: str
    kind: str | None
    checked: int = 0
    traced: list[dict] = field(default_factory=list)
    untraced: list[dict] = field(default_factory=list)
    ignored: list[dict] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)  # profile files that aren't there

    def to_dict(self) -> dict:
        return {**asdict(self), "ok": not self.untraced}


def _where(n: Number) -> dict:
    return {"text": n.text, "file": n.source, "line": n.line}


def load_facts(profile_dir: Path, extra: list[Path] = ()) -> tuple[list[Number], list[str]]:
    """Numbers from the profile's fact files, plus any extra sources, and missing files."""
    facts: list[Number] = []
    missing: list[str] = []
    sources = [(profile_dir / FILES[name], f"profile/{FILES[name]}") for name in FACT_FILES]
    sources += [(path, str(path)) for path in extra]
    for path, label in sources:
        try:
            text = path.read_text(encoding="utf-8")
        except FileNotFoundError:
            missing.append(label)
            continue
        facts += extract(text, source=label)[0]
    return facts, missing


def check(
    draft_text: str,
    facts: list[Number],
    *,
    draft: str = "draft",
    kind: str | None = None,
) -> Report:
    numbers, ignored = extract(draft_text)
    report = Report(draft, kind, checked=len(numbers))
    lines = strip_comments(draft_text).splitlines()
    for claim in numbers:
        match = next((fact for fact in facts if traces(claim, fact)), None)
        entry = {"text": claim.text, "line": claim.line, "kind": claim.kind}
        if match:
            report.traced.append({**entry, "matches": _where(match)})
        else:
            report.untraced.append(
                {
                    **entry,
                    "context": lines[claim.line - 1].strip(),
                    "closest": [_where(f) for f in closest(claim, facts)],
                }
            )
    report.ignored = [asdict(item) for item in ignored]
    return report
