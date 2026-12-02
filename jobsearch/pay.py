"""Posted pay: reading it from text, and the yearly figure checked against the pay floor.

Boards with structured pay fill in `Pay` directly; for the rest, `parse()`
reads `Job.pay_text`. Parsing is built for US postings and is best effort
elsewhere, and skips amounts that aren't base pay, such as equity, bonuses and
revenue figures. `figure()` turns a job's pay into one full-time yearly number
(2,080 hours or 260 days a year) for the floor and for ranking.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING

from jobsearch import location

if TYPE_CHECKING:
    from jobsearch.boards.base import Job
    from jobsearch.prefs import Prefs

PERIODS = ("year", "month", "week", "day", "hour")
# How many of each period make a full-time year.
PER_YEAR = {"year": 1, "month": 12, "week": 52, "day": 260, "hour": 2080}


@dataclass(frozen=True)
class Pay:
    """A posted pay range. `max` equals `min` when a single figure is posted."""

    # Amounts as posted, so an hourly rate can keep its cents.
    min: int | float
    max: int | float
    currency: str  # ISO 4217 code, such as "USD"
    period: str  # one of PERIODS
    # On-target earnings: base plus expected commission, common in sales roles.
    ote: bool = False
    # Who the range applies to when a posting lists several, such as
    # "SF/NYC" or "all other US locations". Empty when there's one.
    label: str = ""

    def __post_init__(self) -> None:
        if self.period not in PERIODS:
            raise ValueError(f"period must be one of {', '.join(PERIODS)}, not {self.period!r}")
        if self.min < 0:
            raise ValueError(f"pay min {self.min} is negative")
        if self.min > self.max:
            raise ValueError(f"pay min {self.min} is above max {self.max}")

    @property
    def yearly_max(self) -> int:
        return annualize(self.max, self.period)


def annualize(amount: float, period: str) -> int:
    """A full-time yearly figure for an amount paid per `period`."""
    return round(amount * PER_YEAR[period])


# --- Parsing ------------------------------------------------------------------

# Letters written before "$" to say which dollar: "US$", "C$", "CA$", "NT$".
_DOLLARS = {
    "US": "USD", "C": "CAD", "CA": "CAD", "A": "AUD", "AU": "AUD", "NZ": "NZD", "S": "SGD",
    "SG": "SGD", "HK": "HKD", "MX": "MXN", "R": "BRL", "NT": "TWD",
}  # fmt: skip
_SYMBOLS = {"\u20ac": "EUR", "\u00a3": "GBP", "\u20b9": "INR", "\u00a5": "JPY"}
# Symbols that several currencies share: what each means in a country, for
# when the label names one ("Canada: $X"), and what it means otherwise. Yen
# and yuan are both written with "\u00a5".
_SHARED = {
    "$": {"US": "USD", "CA": "CAD", "AU": "AUD", "NZ": "NZD", "SG": "SGD", "HK": "HKD",
          "MX": "MXN", "TW": "TWD"},
    "\u00a5": {"JP": "JPY", "CN": "CNY"},
}  # fmt: skip
_SHARED_DEFAULT = {"$": "USD", "\u00a5": "JPY"}
# Names written where a code belongs that aren't ISO 4217 codes: "CAN" is
# Canada's ISO 3166 code, and "RMB" is the yuan's other name.
_ALIASES = {"CAN": "CAD", "RMB": "CNY"}
# Currencies whose unit is worth about a US dollar or more, where a yearly
# figure over MAX_YEARLY is a misreading: a typo, or a yearly salary posted
# with a shorter period. In others, such as yen, won or rupees, salaries in the
# millions are normal, and the posting alone can't show how big a unit is
# ("145,000 a week" is a mistake in dollars and a fair wage in yen), so a
# currency not listed here gets no upper bound.
_DOLLAR_SCALE = frozenset({"USD", "CAD", "AUD", "NZD", "SGD", "EUR", "GBP", "CHF"})
MIN_YEARLY = 10_000
MAX_YEARLY = 5_000_000

# Words before or after an amount that say it isn't base pay. Revenue figures,
# such as "$500K ARR", appear in sales postings next to the pay.
_EXTRAS = (
    r"sign[- ]?on|signing|joining|relocation|stipends?|allowances?|budgets?|bonus(?:es)?|equity|"
    r"rsus?|stock|shares|options|grants?|reimbursements?|commissions?|referral|gift|credits?|"
    r"vouchers?|401\s?\(?k\)?|arr|acv|mrr"
)
# Any three capitals can be an ISO 4217 code, so codes aren't listed. Words the
# grammar reads otherwise are left out: "OTE", revenue figures, and period
# words in postings written in capitals ("$150,000 PER YEAR"). Places such as
# "NYC" are set aside later, by `_code()`.
_CODE = (
    rf"(?<![A-Za-z])(?!OTE\b|(?i:{_EXTRAS})\b|(?i:per|and|annual|yearly|hourly)\b)"
    r"[A-Z]{3}(?![A-Za-z])"
)
_DOLLAR = rf"(?:(?<![A-Za-z])(?:{'|'.join(sorted(_DOLLARS, key=len, reverse=True))}))?\$"
_SYMBOL = rf"{_DOLLAR}|[{''.join(_SYMBOLS)}]"
_NUM = (
    r"\d{1,2}(?:,\d{2})+,\d{3}(?!\d)"  # 15,00,000 (Indian lakhs)
    r"|"
    r"\d{1,3}(?:,\d{3})+(?:\.\d{1,2})?(?!\d)"  # 150,000 and 150,000.00
    r"|\d{1,3}(?:\.\d{3})+(?:,\d{1,2})?(?![\d,])"  # 150.000 and 150.000,00
    r"|\d{1,3}(?:['\u2019\u00a0\u202f ]\d{3})+(?![\d,.])"  # 150 000 and 150'000
    r"|\d+(?:\.\d{1,2})?(?![\d,])"  # 150000, 72.50
)


def _amount(i: int) -> str:
    # A code can come before a symbol, as in "CAD $30" or "USD $150,000".
    return (
        rf"(?:(?P<pre{i}>(?:{_CODE}[ \t]?)?(?:{_SYMBOL})|{_CODE})\s?)?"
        rf"(?P<n{i}>{_NUM})"
        rf"(?:\s?(?P<k{i}>[kK])(?![A-Za-z]))?"
        rf"(?:[ \t]?(?P<post{i}>[{''.join(_SYMBOLS)}]|{_CODE}))?"
    )


_SEPARATOR = r"[-\u2010\u2011\u2012\u2013\u2014\u2015\u2212~]|\bto\b|\band\b|\bthrough\b"
# "Gross" or "net" can stand between an amount and its period, as in "14 650 PLN
# gross monthly".
_QUALIFIER = r"(?:(?i:gross|net|brutto|netto)\s+)?"
_PERIOD = (
    rf"(?:\s*{_QUALIFIER}(?:/\s*|(?:per|an?|each)\s+)"
    r"(?P<unit>hour|hr|h|year|yr|annum|month|mo|week|wk|day)s?\b"
    rf"|\s*,?\s*{_QUALIFIER}"
    r"(?P<adverb>hourly|annually|yearly|monthly|weekly|daily|p\.a\.|annual)(?![A-Za-z]))?"
)
# A trailing code stays on the amount's line, so the start of the next line,
# such as "NYC: $X", isn't read as one.
# A period can follow each amount of a range, as in "$45/hr - $55/hr", and a
# comma can come before the separator, as in "$159,000, to $230,000".
_RANGE = re.compile(
    _amount(1)
    + r"(?:(?:\s*/\s*(?P<unit1>hour|hr|year|yr|month|mo|week|wk|day)s?\b)?"
    + rf"\s*,?\s*(?P<sep>{_SEPARATOR})\s*{_amount(2)})?"
    + rf"(?:[ \t]*\(?[ \t]*(?P<code>{_CODE})[ \t]*\)?)?"
    + _PERIOD
    + rf"(?:[ \t]*\(?[ \t]*(?P<code2>{_CODE})[ \t]*\)?)?"
)
_UNITS = {
    "hour": "hour", "hr": "hour", "h": "hour", "hourly": "hour",
    "day": "day", "daily": "day", "week": "week", "wk": "week", "weekly": "week",
    "month": "month", "mo": "month", "monthly": "month",
    "year": "year", "yr": "year", "annum": "year", "annually": "year", "yearly": "year",
    "annual": "year", "p.a.": "year",
}  # fmt: skip
# Period words in the label before an amount: "Hourly rate: $45 - $55".
_LABEL_PERIODS = (
    ("hour", re.compile(r"(?i)\b(?:hourly|per hour|an hour)\b")),
    ("day", re.compile(r"(?i)\b(?:daily|day rate|per day)\b")),
    ("week", re.compile(r"(?i)\b(?:weekly|per week)\b")),
    ("month", re.compile(r"(?i)\b(?:monthly|per month)\b")),
)
_BIG = re.compile(r"(?i)\s?(?:m|mm|b|bn|million|billion)\b")
# "+ $50,000 equity", "plus a $20k", "sign-on bonus of $20,000", "Relocation: up to $10,000"
_EXTRA_BEFORE = re.compile(
    rf"(?i)(?:\+|\bplus\b|\b(?:{_EXTRAS})(?:\s+(?:bonus|assistance|package|support|award|of|"
    r"up to|worth|valued at|totaling|totalling|is))*\s*[:=]?)"
    r"\s*(?:(?:an?|up to|approximately|about|~)\s*)*$"
)
# "$60,000 signing bonus", "$75,000 in RSUs", "$1,500 annual stipend", and with
# a few words saying what it's for: "$500 home office stipend". Words that
# name pay or join another clause end the search, so "$150,000 base salary and
# equity" and "$150,000 excluding bonus" are pay. It stays on the amount's
# line: the next line is about something else.
_EXTRA_AFTER = re.compile(
    r"(?i)^[ \t]*(?:(?:in|of|worth of|one[- ]time|total)[ \t]+)?(?:an?[ \t]+)?"
    r"(?:(?!(?:base|salary|salaries|pay|wages?|compensation|cash|rate|range|ote|plus|and|or|"
    r"with|without|to|per|in|for|not|no|depending|including|includes?|excluding|excludes?|"
    r"exclusive|inclusive|before|after|also|eligible|but|as|is|are)\b)"
    r"[a-z][a-z'-]*[ \t]+){0,3}"
    rf"(?:{_EXTRAS})\b"
)
# Between two amounts that state one figure in two currencies, as in
# "$75/£75" or "$75 (£60)", so the second shares the first's verdict.
_ALTERNATIVE = re.compile(r"(?i)^\s*(?:/|\bor\b|\()\s*$")
_OTE = re.compile(r"\bOTE\b|(?i:\bon[- ]target\b|\btarget earnings\b|\btotal target\b)")
_OTE_AFTER = re.compile(r"^\s*\(?\s*OTE\b(?!\s*[:=])")
# "Base + Commission" describes what OTE is made of, so it doesn't mark base pay.
_BASE = re.compile(r"(?i)\bbase\b(?!\s*(?:\+|plus\b))")
_CAPITALS = re.compile(r"(?<![A-Za-z])[A-Z]{3}(?![A-Za-z])")


def _number(text: str) -> float:
    text = re.sub(r"['\u2019\u00a0\u202f ]", "", text)
    if re.fullmatch(r"\d{1,3}(?:\.\d{3})+(?:,\d{1,2})?", text):
        return float(text.replace(".", "").replace(",", "."))
    return float(text.replace(",", ""))


def _whole(amount: float) -> int | float:
    """Whole amounts as int, so "$150,000" isn't 150000.0; cents are kept."""
    return int(amount) if amount == int(amount) else round(amount, 2)


def _code(word: str) -> str | None:
    """The currency three capitals stand for, or None for a place such as "NYC" or "USA"."""
    if word in _ALIASES:
        return _ALIASES[word]
    named = location.named(word)
    if named.metros or named.regions or named.countries:
        return None
    return word


def _currency(markers: list[str | None], label: str) -> str | None:
    """The currency the markers name, or None when none of them is money.

    A code wins over a symbol, since several currencies share "$" and
    "¥": "$X TWD" is in Taiwan dollars. A shared symbol alone takes the
    currency the label names, as a code or a country, so "Canada: $X" is in
    Canadian dollars. Otherwise "$" is US dollars and "¥" is yen.
    """
    codes: list[str] = []
    symbols: list[str] = []
    for marker in markers:
        if not marker:
            continue
        word, symbol = re.fullmatch(r"(?:([A-Z]{3})[ \t]?)?(.*)", marker).groups()
        if word and (code := _code(word)):
            codes.append(code)
        if symbol:
            symbols.append(symbol)
    if codes:
        return codes[0]
    if not symbols:
        return None
    symbol = symbols[0]
    if symbol not in _SHARED:
        return _SYMBOLS[symbol] if symbol in _SYMBOLS else _DOLLARS[symbol[:-1]]
    shared = _SHARED[symbol]
    # "CAN base pay: $X", "Salary (RMB): ¥X"
    for word in _CAPITALS.findall(label):
        if _ALIASES.get(word, word) in shared.values():
            return _ALIASES.get(word, word)
    countries = {c for c in location.named(label).countries if c in shared} if label else set()
    return shared[countries.pop()] if len(countries) == 1 else _SHARED_DEFAULT[symbol]


def _label(between: str) -> str:
    """The label for a range: the text since the last range, on its own line if it has one."""
    lines = [line.strip(" \t:;,|-()*.\u2022\u2013\u2014") for line in between.split("\n")]
    lines = [line for line in lines if line]
    label = lines[-1] if lines else ""
    if label.count("(") > label.count(")"):
        label += ")"  # the strip above took it: "Zone A (CA, NY)"
    return label if len(label) <= 80 else label[:77].rstrip() + "..."


def _is_ote(label: str, after: str) -> bool:
    if _OTE_AFTER.match(after):
        return True
    ote = [m.start() for m in _OTE.finditer(label)]
    base = [m.start() for m in _BASE.finditer(label)]
    # Whichever is mentioned last decides: "Base: $X, OTE: $Y".
    return bool(ote) and (not base or ote[-1] > base[-1])


def parse(text: str) -> list[Pay]:
    """Every base pay or OTE range stated in the text, in order."""
    found: list[Pay] = []
    pos = prev_end = 0
    skipped_end = -1  # where the last amount that isn't base pay ended
    while match := _RANGE.search(text, pos):
        pos = match.end()
        n1_end = match.end("k1") if match["k1"] else match.end("n1")
        between = text[prev_end : match.start()]
        label = _label(between)
        # Money needs a marker on the first amount or after the range.
        trailing = [match["pre1"], match["post1"], match["code"], match["code2"], match["post2"]]
        currency = _currency([*trailing, match["pre2"]], label) if any(trailing) else None
        if currency is None:
            # Not money, or money only in the second half ("Level 3 - $150,000").
            pos = match.end("n1")
            continue
        if _BIG.match(text, n1_end):
            pos = n1_end
            continue
        has_second = match["n2"] is not None
        if has_second and match["sep"].lower() == "and":
            # "and" joins a range only after "between".
            has_second = bool(re.search(r"(?i)\bbetween\s*$", between))
        if has_second and _BIG.match(text, match.end("k2") if match["k2"] else match.end("n2")):
            has_second = False
        # The period and trailing code belong to the second amount, so a single
        # amount cut from a longer match has neither.
        cut = match["n2"] is not None and not has_second
        if cut:
            pos = match.end("post1") if match["post1"] else n1_end
            pos = match.end("unit1") if match["unit1"] else pos
        line_before = between.split("\n")[-1]
        after = text[pos : pos + 60]
        if (
            _EXTRA_BEFORE.search(line_before)
            or _EXTRA_AFTER.match(after)
            # The words before an amount only reach back to the previous amount,
            # so "a stipend of $75/£75" needs the first amount's verdict.
            or (skipped_end == prev_end and _ALTERNATIVE.match(between))
        ):
            prev_end = skipped_end = pos
            continue

        low = _number(match["n1"])
        high = _number(match["n2"]) if has_second else None
        k1, k2 = match["k1"], match["k2"] if has_second else None
        # "$150-180K": a lone k applies to both sides.
        if k1 or (k2 and low < 1000):
            low *= 1000
        if k2 or (has_second and k1 and high < 1000):
            high *= 1000
        low, high = sorted((low, low if high is None else high))

        unit = match["unit1"] if cut else match["unit"] or match["adverb"] or match["unit1"]
        unit = (unit or "").lower()
        period = _UNITS.get(unit)
        if period is None:
            period = next((p for p, rx in _LABEL_PERIODS if rx.search(label)), None)
        if period is None:
            period = "hour" if high < 1000 else "year"
        prev_end = pos
        if not _plausible_yearly(high * PER_YEAR[period], currency):
            continue
        found.append(
            Pay(
                min=_whole(low),
                max=_whole(high),
                currency=currency,
                period=period,
                ote=_is_ote(label, after),
                label=label,
            )
        )
    return found


# --- Judging against the floor -------------------------------------------------


@dataclass(frozen=True)
class Figure:
    """A job's pay as one yearly number, for the floor and for ranking."""

    yearly: int | None  # None when unknown
    note: str  # such as "$150,000-$180,000/yr" or "pay not listed"
    # False when the text allows another reading, see `figure()`. A doubtful
    # figure below the floor is kept and handed to Claude, not dropped.
    certain: bool = True


# Period words shorter than a year. Text that has one while the figure was read
# as yearly may state a monthly or hourly rate the grammar didn't attach.
_SHORTER_PERIOD = re.compile(r"(?i)\b(?:hour|hourly|month|monthly|week|weekly|daily)\b")


def _doubtful(usable: list[Pay], chosen: Pay, from_text: str) -> bool:
    """Whether the posting allows a reading other than the figure chosen.

    That's when the ranges in the user's currency give more than one yearly
    figure, or when a yearly figure comes from text with a shorter period word,
    such as "monthly", that the grammar may have failed to attach.
    """
    yearly = [p.yearly_max for p in usable]
    if max(yearly) > min(yearly) * 1.02:
        return True
    return chosen.period == "year" and bool(from_text and _SHORTER_PERIOD.search(from_text))


_CATCH_ALL = re.compile(
    r"(?i)\b(?:all other|other (?:us |u\.s\. )?(?:locations|states|cities|areas|regions|markets)|"
    r"rest of|elsewhere|remote|national|nationwide|all (?:us |u\.s\. )?locations)\b"
)


# Labels that tell tiers apart by what the person brings, not where they live:
# a level, grade or seniority, or a degree. The role can be filled at any of them.
# "Based on level of experience" says how one range is applied, not which tier.
_LEVEL = re.compile(
    r"(?i)\b(?:levels?(?!\s+of\b)|lvl|grades?|bands?|steps?|[LP]\d{1,2}|IC\s?\d{1,2}|"
    r"junior|jr|mid|senior|sr|staff|principal|lead|distinguished|associate|entry|"
    r"intern|apprentice|trainee|new grad|i{1,3}|iv|v|"
    r"bachelor'?s?|masters?|master's|ph\.?\s?d|doctor(?:ate|al)?|mba|degree|"
    r"years? of experience)\b"
)
# Words that mark a tier as geographic even when no place in it is recognized:
# "Zone 2", "Tier B", "Geo 3".
_GEO = re.compile(
    r"(?i)\b(?:zones?|tiers?|geos?|geographic|regions?|regional|markets?|areas?|locations?|"
    r"cities|city|metros?|states?|cost of (?:labor|living))\b"
)


def _tier_score(label: str, user: location.Home) -> int:
    """How well a tier's label fits the user's location. Higher is better."""
    if not label:
        return 0
    named = location.named(label)
    # Pay tiers follow where the person works: their commute area for on-site
    # roles, and where they live for remote ones. Either fits.
    metros = user.metros | ({user.home_metro} if user.home_metro else set())
    regions = user.regions | user.home_regions
    others = (*user.other_metros, *user.other_regions, *user.other_home)
    if named.metros & metros or location.mentions(user.other_metros, label):
        return 4
    if named.regions & regions or location.mentions(others, label):
        return 3
    if _CATCH_ALL.search(label):
        return 2
    if named.metros or named.regions:
        return -1  # a tier for somewhere else
    if named.countries:
        return 1 if user.country in named.countries else -1
    return 0


def money(amount: float, currency: str) -> str:
    symbol = {"USD": "$", "EUR": "\u20ac", "GBP": "\u00a3"}.get(currency, f"{currency} ")
    return f"{symbol}{amount:,.0f}" if amount == int(amount) else f"{symbol}{amount:,.2f}"


_PER = {"year": "yr", "month": "mo", "week": "wk", "day": "day", "hour": "hr"}


def describe(pay: Pay) -> str:
    """A short form such as "$150,000-$180,000/yr" or "$75/hr, about $156,000/yr"."""
    span = money(pay.min, pay.currency)
    if pay.max != pay.min:
        span += f"-{money(pay.max, pay.currency)}"
    text = f"{'OTE ' if pay.ote else ''}{span}/{_PER[pay.period]}"
    if pay.period != "year":
        text += f", about {money(pay.yearly_max, pay.currency)}/yr"
    return text


def _plausible_yearly(yearly: float, currency: str) -> bool:
    return yearly >= MIN_YEARLY and (yearly <= MAX_YEARLY or currency not in _DOLLAR_SCALE)


def plausible(pay: Pay) -> bool:
    """Whether a range could be real base pay once annualized.

    Amounts outside these bounds are stipends or perks, or a range posted with
    the wrong period. The upper bound applies only to currencies whose unit is
    worth about a dollar or more, see `_DOLLAR_SCALE`.
    """
    return _plausible_yearly(pay.max * PER_YEAR[pay.period], pay.currency)


def figure(job: Job, prefs: Prefs) -> Figure:
    """The yearly figure the filters compare with `search.pay_floor` and sort by.

    It's the top of the range, annualized: pay is set within the posted range,
    so a range that reaches the floor can pay it. Base pay wins over OTE.
    Nothing is converted: pay listed only in other currencies gives no figure.

    With several ranges, the tier whose label best fits the user's location
    wins, see `_tier_score()`. Among equal fits the highest counts when the
    labels name levels or degrees, since which applies depends on the
    candidate, and otherwise the lowest, so a role isn't kept on a tier that
    may not apply.
    """
    structured = [p for p in job.pay if plausible(p)]
    ranges = structured or parse(job.pay_text)
    if not ranges:
        if job.pay:
            # Boards let employers pick the period, and some pick the wrong one,
            # such as a yearly salary posted as weekly.
            return Figure(None, "posted pay looks mislabeled")
        return Figure(None, "pay not listed")
    want = prefs.search.currency.upper()
    usable = [p for p in ranges if p.currency == want]
    if not usable:
        others = ", ".join(sorted({p.currency for p in ranges}))
        return Figure(None, f"pay listed in {others}, not {want}")
    base = [p for p in usable if not p.ote]
    pool = list(dict.fromkeys(base or usable))
    user = location.home(prefs.location)
    scored = [(_tier_score(p.label, user), p) for p in pool]
    best = max(score for score, _ in scored)
    fits = [p for score, p in scored if score == best]
    # Two labels naming levels, so a title above one unlabeled range isn't enough.
    by_level = sum(bool(_LEVEL.search(p.label)) for p in fits) >= 2 and (
        # When the user's place picked these tiers, what's left between them
        # isn't where they live. Otherwise a zone or an unrecognized place may
        # be one they're outside, and a tier for somewhere else doesn't apply.
        best > 0 or (best == 0 and not any(_GEO.search(p.label) for p in fits))
    )
    pick = max if by_level else min
    chosen = pick(fits, key=lambda p: p.yearly_max)
    note = describe(chosen)
    if chosen.ote:
        note += ", base not listed"
    if len(pool) > 1:
        if by_level:
            note += f" (highest of {len(fits)} levels: {chosen.label})"
        elif best > 0:
            note += f" ({chosen.label})"
        else:
            note += f" (lowest of {len(pool)} ranges)"
    doubtful = _doubtful(usable, chosen, "" if structured else job.pay_text)
    return Figure(chosen.yearly_max, note, certain=not doubtful)
