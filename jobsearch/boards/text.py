"""Helpers the board adapters share: HTML to plain text, pay lines, dates and pay.

Everything here is pure, so adapters stay testable against recorded fixtures.
"""

from __future__ import annotations

import html
import re
from datetime import UTC, date, datetime
from html.parser import HTMLParser
from typing import Any

from jobsearch.pay import Pay

# Tags that start a new line. Everything else (span, strong, a, em) is inline, so
# a pay range split across spans, such as Greenhouse's
# `<span>$168,000</span><span>&mdash;</span><span>$203,000 USD</span>`, stays on
# one line for the pay parser.
# fmt: off
_BLOCK_TAGS = frozenset({
    "address", "article", "aside", "blockquote", "br", "dd", "div", "dl", "dt", "figcaption",
    "figure", "footer", "form", "h1", "h2", "h3", "h4", "h5", "h6", "header", "hr", "li",
    "main", "nav", "ol", "p", "pre", "section", "table", "tbody", "thead", "tfoot", "tr", "ul",
})
# fmt: on
_SKIP_TAGS = frozenset({"script", "style", "template"})


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skipping = 0
        # True between an <li> and its first text, so a <p> nested in the item
        # doesn't push the text off the bullet's line.
        self._in_bullet = False

    def _break(self) -> None:
        if not self._in_bullet:
            self.parts.append("\n")

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in _SKIP_TAGS:
            self._skipping += 1
        elif tag == "li":
            # Keep list items readable as a list.
            self.parts.append("\n- ")
            self._in_bullet = True
        elif tag in _BLOCK_TAGS:
            self._break()
        elif tag in ("td", "th"):
            self.parts.append(" ")

    def handle_endtag(self, tag: str) -> None:
        if tag in _SKIP_TAGS:
            self._skipping = max(0, self._skipping - 1)
        elif tag in _BLOCK_TAGS:
            self._break()

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in _BLOCK_TAGS:
            self._break()

    def handle_data(self, data: str) -> None:
        if not self._skipping:
            # In HTML a line break in the source is just a space. Only tags
            # break lines.
            self.parts.append(data.replace("\r", " ").replace("\n", " "))
            if data.strip():
                self._in_bullet = False


def html_to_text(raw: str | None) -> str:
    """Plain text from an HTML fragment: one line per block, entities decoded.

    Whitespace inside a line, including non-breaking spaces, collapses to one
    space, and empty lines are dropped.
    """
    if not raw:
        return ""
    parser = _TextExtractor()
    parser.feed(raw)
    parser.close()
    lines = (" ".join(line.split()) for line in "".join(parser.parts).splitlines())
    # An empty list item leaves a bare "-" behind.
    return "\n".join(line for line in lines if line and line != "-")


def escaped_html_to_text(raw: Any) -> str:
    """Plain text from HTML escaped a second time (`&lt;p&gt;`), as Greenhouse sends it."""
    return html_to_text(html.unescape(raw)) if isinstance(raw, str) else ""


def join_text(*parts: str) -> str:
    return "\n".join(part for part in parts if part)


# What a pay amount looks like: a currency symbol or a common ISO code next to a
# number, such as "$120,000", "€85.000", "CA$166.6K", "SGD 171K" or "90,000 GBP".
# Recognizing an amount is not parsing it: jobsearch.pay turns the lines into
# figures.
_CODES = (
    "USD|EUR|GBP|CAD|AUD|NZD|SGD|CHF|JPY|INR|MXN|BRL|SEK|NOK|DKK|PLN|ILS|HKD|CNY|KRW|ZAR|AED|CZK"
)
_SYMBOL_AMOUNT = re.compile(r"[$€\u00a3¥₹₩]\s?\d")
_CODE_AMOUNT = re.compile(rf"\b(?:{_CODES})\s?\d|\d[\d,.]*\s?[kKmM]?\s(?:{_CODES})\b")
# A hyphen, en dash or em dash, or "to", between two numbers.
_RANGE = re.compile(r"\d[\d,.]*\s?[kK]?\s*(?:[-\u2013\u2014]|to)\s*\S{0,4}\s?\d")
# Words that mark an amount as pay. "Per year" and "annual" aren't among them,
# because they describe revenue targets just as often ("$1M per year").
_PAY_WORDS = re.compile(
    r"salary|compensation|\bpay\b|\bwages?\b|\bOTE\b|on.target|\bbase\b|\brange\b|"
    r"hourly|per hour|stipend|/\s?(?:hr|hour)\b",
    re.IGNORECASE,
)
# A short line just above a pay line, such as "Hourly Pay Range", often carries
# the period or the region, so it's kept with the amounts.
_LABEL_MAX = 80


def _has_amount(line: str) -> bool:
    return bool(_SYMBOL_AMOUNT.search(line) or _CODE_AMOUNT.search(line))


def _states_pay(line: str) -> bool:
    return _has_amount(line) and bool(_RANGE.search(line) or _PAY_WORDS.search(line))


def pay_lines(text: str) -> str:
    """The lines of a description that state a pay amount, with their labels.

    A line qualifies when it has an amount and either a range or a pay word, so
    "We raised $5M" and "a $1,500 learning budget" are left out.
    """
    lines = text.splitlines()
    keep: list[str] = []
    for index, line in enumerate(lines):
        if not _states_pay(line):
            continue
        label = lines[index - 1] if index else ""
        if (
            label
            and len(label) <= _LABEL_MAX
            and _PAY_WORDS.search(label)
            and not _has_amount(label)
            and (not keep or keep[-1] != label)
        ):
            keep.append(label)
        keep.append(line)
    return "\n".join(keep)


def clean(value: Any) -> str:
    """A display string with whitespace collapsed. Empty for anything else."""
    return " ".join(value.split()) if isinstance(value, str) else ""


def items(value: Any) -> list:
    """`value` if it's a list, else empty. Board JSON is untrusted, so a field
    that should hold a list may hold anything."""
    return value if isinstance(value, list) else []


def https_url(value: Any) -> str:
    """`value` cleaned if it's an https URL, else empty. Personal data is typed
    into the pages these lead to, so nothing else is kept."""
    url = clean(value)
    return url if url.lower().startswith("https://") else ""


def unique(values: Any) -> tuple[str, ...]:
    """Cleaned, non-empty strings in their first-seen order."""
    seen: dict[str, None] = {}
    for value in values:
        text = clean(value)
        if text:
            seen.setdefault(text, None)
    return tuple(seen)


def iso_day(value: Any) -> str | None:
    """YYYY-MM-DD from an ISO 8601 timestamp or date, keeping the posted local day."""
    if not isinstance(value, str) or len(value) < 10:
        return None
    try:
        return date.fromisoformat(value[:10]).isoformat()
    except ValueError:
        return None


def epoch_ms_day(value: Any) -> str | None:
    """YYYY-MM-DD in UTC from epoch milliseconds, as Lever sends dates."""
    if isinstance(value, bool) or not isinstance(value, int | float) or value <= 0:
        return None
    try:
        return datetime.fromtimestamp(value / 1000, tz=UTC).date().isoformat()
    except (OverflowError, OSError, ValueError):
        return None


def _amount(value: Any) -> int | float | None:
    if isinstance(value, bool) or not isinstance(value, int | float) or value <= 0:
        return None
    # Whole numbers become ints. Hourly rates such as 30.25 keep their cents,
    # because rounding them would post a figure the employer didn't.
    return int(value) if float(value).is_integer() else value


def make_pay(low: Any, high: Any, currency: Any, period: str, *, ote: bool = False) -> Pay | None:
    """A `Pay` from a board's structured fields, or None if they don't make one.

    One missing bound means a single figure was posted. A missing currency is
    never guessed.
    """
    low, high = _amount(low), _amount(high)
    if low is None and high is None:
        return None
    if not isinstance(currency, str) or not re.fullmatch(r"[A-Za-z]{3}", currency.strip()):
        return None
    low = high if low is None else low
    high = low if high is None else high
    try:
        return Pay(low, high, currency.strip().upper(), period, ote=ote)
    except ValueError:
        return None


def split_locations(name: str) -> tuple[str, ...]:
    """Split a free-text location on unambiguous separators.

    Greenhouse posts a single location string that sometimes lists several,
    such as "New York, NY; San Francisco, CA". Semicolons, pipes and spaced
    slashes separate locations. Commas don't, because "San Francisco, CA" is one.
    Separators inside parentheses are left alone.
    """
    parts: list[str] = []
    depth, current = 0, []
    index = 0
    while index < len(name):
        char = name[index]
        if char == "(":
            depth += 1
        elif char == ")":
            depth = max(0, depth - 1)
        if depth == 0 and (char in ";|" or name.startswith(" / ", index)):
            parts.append("".join(current))
            current = []
            index += 3 if char == " " else 1
            continue
        current.append(char)
        index += 1
    parts.append("".join(current))
    return unique(parts)
