"""Facts Claude recorded where the rules lacked knowledge, kept in `learned.toml`.

The filters must answer keep or drop for every role, and some answers need
knowledge no table in code has: where a small town is, where a company hires
when its remote roles don't say, or which of a posting's figures is base pay.
`jobsearch find` reports those as questions. Claude answers each once with
`jobsearch learn`, and the answer applies to every later search, so the same
question isn't asked twice and a dropped role never depends on a judgment
that was forgotten.

Answers are facts, not verdicts: a town's country, state and metro area, not
whether a role there suits the user. The rules then judge with the facts, so
an answer stays right when the user's preferences change. Every fact is
checked against the tables in `jobsearch.location` before it's saved, and
again when the file is read, since the user can edit it.
"""

from __future__ import annotations

import re
import tomllib
from collections.abc import Iterable
from dataclasses import dataclass, replace
from functools import cached_property
from pathlib import Path

from jobsearch import location, model
from jobsearch.errors import JobsearchError
from jobsearch.files import write_atomic
from jobsearch.prefs_edit import to_toml

FILE = "learned.toml"

_HEADER = """\
# Facts Claude recorded during searches, where the rules couldn't decide.
# `jobsearch learn` writes this file and `jobsearch find` reads it. Correct or
# delete any entry you disagree with; the CLI checks the file before using it.
# The CLI rewrites the file, so comments other than these aren't kept.
"""
_SECTIONS = {
    "place": (
        "# Places the location tables don't know. `given` is the state or country the\n"
        '# postings named with the place, such as "region:TX" or "country:DE", or ""\n'
        '# when none. `metro` is the metro area the place is part of, or "" for none.\n'
        "# `not_a_place` marks words that looked like a place but aren't, such as a\n"
        "# building or team name."
    ),
    "remote": (
        "# Where a company hires for remote roles whose postings don't say, from\n"
        "# where its other postings are. `anywhere` means any country."
    ),
    "pay": (
        "# Yearly base pay read from postings whose figure the parser wasn't sure\n"
        "# of, in `currency`. No `yearly` means the posting states no base pay."
    ),
}


class LearnedError(JobsearchError):
    """A fact that doesn't fit the tables, or a learned.toml that can't be read."""


# --- Facts --------------------------------------------------------------------


@dataclass(frozen=True)
class Place:
    """A place the tables don't know, as the postings name it."""

    name: str  # as written; matched by its plain words
    # The state, province or country the postings named with it, such as
    # "region:TX" in "Bastrop, TX" or "country:CA" in "Smallville, Canada", or
    # "" when they named none. A town of the same name elsewhere is another place.
    given: str = ""
    countries: tuple[str, ...] = ()  # ISO codes; several for an area such as "ANZ"
    region: str = ""  # a state or province code
    # The metro area it's part of: a key of `location.METROS`, or the name of
    # one of the user's own metros that the tables don't have. "" for none.
    metro: str = ""
    not_a_place: bool = False

    @property
    def key(self) -> tuple[str, str]:
        return (location.place_key(self.name), self.given)


@dataclass(frozen=True)
class Remote:
    """Where a company's remote roles are open when a posting doesn't say."""

    company: str
    countries: tuple[str, ...] = ()
    anywhere: bool = False


@dataclass(frozen=True)
class PayFigure:
    """A posting's yearly base pay, read by Claude when the parser wasn't sure."""

    url: str
    company: str
    title: str
    yearly: int | None  # None when the posting states no base pay
    currency: str


@dataclass(frozen=True)
class Learned:
    places: tuple[Place, ...] = ()
    remote: tuple[Remote, ...] = ()
    pay: tuple[PayFigure, ...] = ()

    @cached_property
    def _places(self) -> dict[tuple[str, str], Place]:
        return {p.key: p for p in self.places}

    @cached_property
    def place_pattern(self) -> re.Pattern | None:
        """Finds learned names in the words the location tables left over."""
        names = sorted({key for key, _ in self._places if key}, key=len, reverse=True)
        if not names:
            return None
        return re.compile(r"\b(?:" + "|".join(re.escape(n) for n in names) + r")\b")

    def place(self, name: str, given: str) -> Place | None:
        """The fact for a name and the region or country named with it.

        A fact recorded without a `given` also serves text that names a
        region or country, when it agrees: "Bastrop" learned as a Texas town
        covers "Bastrop, TX" but not "Bastrop, LA".
        """
        key = location.place_key(name)
        exact = self._places.get((key, given))
        if exact or not given:
            return exact
        bare = self._places.get((key, ""))
        if bare is None:
            return None
        kind, _, code = given.partition(":")
        agrees = code == bare.region if kind == "region" else code in bare.countries
        return bare if bare.not_a_place or agrees else None

    @cached_property
    def _remote(self) -> dict[str, Remote]:
        return {model.company_key(r.company): r for r in self.remote}

    def remote_scope(self, company: str) -> Remote | None:
        return self._remote.get(model.company_key(company))

    @cached_property
    def _pay(self) -> dict[str, PayFigure]:
        return {model.url_key(p.url): p for p in self.pay}

    def pay_figure(self, url: str, currency: str) -> PayFigure | None:
        """The recorded figure for a posting, if it was recorded in this currency."""
        found = self._pay.get(model.url_key(url))
        return found if found and found.currency == currency else None


EMPTY = Learned()


# --- Checking facts against the tables -----------------------------------------


def _country(code: str) -> str:
    resolved = location.country_code(code)
    if resolved not in location.KNOWN_COUNTRIES:
        raise LearnedError(f"{code!r} isn't a country the tables know; use an ISO code such as US")
    return resolved


def _region(code: str) -> str:
    resolved = location.resolve_region(code)
    if resolved is None:
        raise LearnedError(f"{code!r} isn't a US state or Canadian province")
    return resolved


def _given(text: str) -> str:
    """`given` as "region:XX" or "country:XX".

    A bare state or province code is the region, so "CA" alone is California
    and Canada is "country:CA".
    """
    text = text.strip()
    if not text:
        return ""
    kind, colon, code = text.partition(":")
    if not colon:
        kind = "region" if text.upper() in location.REGION_COUNTRY else "country"
        code = text
    if kind == "region":
        return f"region:{_region(code)}"
    if kind == "country":
        return f"country:{_country(code)}"
    raise LearnedError(f"given {text!r} must start with region: or country:")


def check_place(
    name: str,
    *,
    given: str = "",
    countries: Iterable[str] = (),
    region: str = "",
    metro: str = "",
    not_a_place: bool = False,
    own_metros: Iterable[str] = (),
) -> Place:
    """A place fact checked against the tables, with what follows filled in.

    A metro implies its state and country, and a state implies its country.
    `own_metros` are the user's `location.metros`, so a metro the tables don't
    have can still be named when it's one of theirs.
    """
    if not location.place_key(name):
        raise LearnedError(f"{name!r} has no words that could name a place")
    given = _given(given)
    kind, _, given_code = given.partition(":")
    metro = "" if model.name_key(metro) == "none" else metro.strip()
    if not_a_place:
        if countries or region or metro:
            raise LearnedError("a place that isn't a place has no country, region or metro")
        return Place(name.strip(), given, not_a_place=True)

    codes = list(dict.fromkeys(_country(c) for c in countries))
    if not region.strip() and kind == "region":
        region = given_code  # "Bastrop, TX" is in Texas
    if not codes and kind == "country":
        codes = [given_code]
    region_code = _region(region) if region.strip() else ""
    metro_name = ""
    if metro:
        metro_name = location.resolve_metro(metro) or ""
        if not metro_name:
            own = {model.name_key(m): m.strip() for m in own_metros}
            if model.name_key(metro) not in own:
                known = ", ".join(sorted(location.METROS))
                raise LearnedError(
                    f"{metro!r} isn't a metro the tables know or one of your location.metros. "
                    f"Known metros: {known}. Use --metro none when it's part of none."
                )
            metro_name = own[model.name_key(metro)]
    if metro_name in location.METROS:
        states = location.METROS[metro_name][0]
        if region_code and region_code not in states:
            raise LearnedError(f"{metro_name} isn't in {region_code}")
        region_code = region_code or states[0]
    if region_code:
        country = location.REGION_COUNTRY[region_code]
        if codes and codes != [country]:
            raise LearnedError(f"{region_code} is in {country}, not {', '.join(codes)}")
        codes = [country]
    if not codes:
        raise LearnedError("say which country the place is in, or that it isn't a place")
    if len(codes) > 1 and metro_name:
        raise LearnedError("an area spanning several countries can't be part of a metro")
    if kind == "region" and region_code != given_code:
        raise LearnedError(
            f"the postings place it in {given_code}, so its region must be {given_code}"
        )
    if kind == "country" and given_code not in codes:
        raise LearnedError(f"the postings place it in {given_code}, so its country must include it")
    return Place(name.strip(), given, tuple(codes), region_code, metro_name)


def check_remote(company: str, countries: Iterable[str] = (), anywhere: bool = False) -> Remote:
    codes = tuple(dict.fromkeys(_country(c) for c in countries))
    if anywhere and codes:
        raise LearnedError("give countries or anywhere, not both")
    if not (anywhere or codes):
        raise LearnedError("say which countries the company hires remotely in, or anywhere")
    if not company.strip():
        raise LearnedError("a company needs a name")
    return Remote(company.strip(), codes, anywhere)


# --- Reading and writing ---------------------------------------------------------


def _strings(entry: dict, key: str, where: str) -> tuple[str, ...]:
    value = entry.get(key, [])
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise LearnedError(f"{where}: {key} must be a list of strings")
    return tuple(value)


def _string(entry: dict, key: str, where: str) -> str:
    value = entry.get(key, "")
    if not isinstance(value, str):
        raise LearnedError(f"{where}: {key} must be a string")
    return value


def _known_keys(entry: dict, keys: set[str], where: str) -> None:
    unknown = sorted(set(entry) - keys)
    if unknown:
        raise LearnedError(f"{where}: unknown key {unknown[0]!r}")


def from_dict(data: dict) -> Learned:
    places: list[Place] = []
    for index, entry in enumerate(data.get("place", [])):
        where = f"{FILE} place {index + 1}"
        _known_keys(entry, {"name", "given", "countries", "region", "metro", "not_a_place"}, where)
        metro = _string(entry, "metro", where)
        try:
            place = check_place(
                _string(entry, "name", where),
                given=_string(entry, "given", where),
                countries=_strings(entry, "countries", where),
                region=_string(entry, "region", where),
                metro=metro,
                not_a_place=bool(entry.get("not_a_place", False)),
                own_metros=[metro] if metro else (),
            )
        except LearnedError as error:
            raise LearnedError(f"{where}: {error}") from None
        places.append(place)
    remote: list[Remote] = []
    for index, entry in enumerate(data.get("remote", [])):
        where = f"{FILE} remote {index + 1}"
        _known_keys(entry, {"company", "countries", "anywhere"}, where)
        try:
            remote.append(
                check_remote(
                    _string(entry, "company", where),
                    _strings(entry, "countries", where),
                    bool(entry.get("anywhere", False)),
                )
            )
        except LearnedError as error:
            raise LearnedError(f"{where}: {error}") from None
    pay: list[PayFigure] = []
    for index, entry in enumerate(data.get("pay", [])):
        where = f"{FILE} pay {index + 1}"
        _known_keys(entry, {"url", "company", "title", "yearly", "currency"}, where)
        yearly = entry.get("yearly")
        if yearly is not None and (isinstance(yearly, bool) or not isinstance(yearly, int)):
            raise LearnedError(f"{where}: yearly must be a whole number")
        if yearly is not None and yearly <= 0:
            raise LearnedError(f"{where}: yearly must be above 0; leave it out for no pay")
        url = _string(entry, "url", where)
        currency = _string(entry, "currency", where).upper()
        if not url or not currency:
            raise LearnedError(f"{where}: url and currency are required")
        pay.append(
            PayFigure(
                url,
                _string(entry, "company", where),
                _string(entry, "title", where),
                yearly,
                currency,
            )
        )
    unknown = sorted(set(data) - set(_SECTIONS))
    if unknown:
        raise LearnedError(f"{FILE}: unknown section {unknown[0]!r}")
    return Learned(tuple(places), tuple(remote), tuple(pay))


def load(root: Path) -> Learned:
    """The workspace's learned facts, or none when the file doesn't exist yet."""
    try:
        text = (root / FILE).read_text(encoding="utf-8")
    except FileNotFoundError:
        return EMPTY
    try:
        return from_dict(tomllib.loads(text))
    except tomllib.TOMLDecodeError as error:
        raise LearnedError(f"{FILE} isn't valid TOML: {error}") from None


def to_text(learned: Learned) -> str:
    parts = [_HEADER]
    rows: dict[str, list[dict]] = {
        "place": [
            {"name": p.name, "given": p.given, "not_a_place": True}
            if p.not_a_place
            else {
                "name": p.name,
                "given": p.given,
                "countries": list(p.countries),
                "region": p.region,
                "metro": p.metro,
            }
            for p in sorted(learned.places, key=lambda p: p.key)
        ],
        "remote": [
            {"company": r.company, "anywhere": True}
            if r.anywhere
            else {"company": r.company, "countries": list(r.countries)}
            for r in sorted(learned.remote, key=lambda r: model.company_key(r.company))
        ],
        "pay": [
            {"url": p.url, "company": p.company, "title": p.title, "currency": p.currency}
            | ({"yearly": p.yearly} if p.yearly is not None else {})
            for p in learned.pay
        ],
    }
    for section, entries in rows.items():
        if not entries:
            continue
        parts.append("\n" + _SECTIONS[section] + "\n")
        for entry in entries:
            lines = [f"[[{section}]]"] + [f"{k} = {to_toml(v)}" for k, v in entry.items()]
            parts.append("\n" + "\n".join(lines) + "\n")
    return "".join(parts)


def save(root: Path, learned: Learned) -> None:
    write_atomic(root / FILE, to_text(learned))


def with_place(learned: Learned, place: Place) -> Learned:
    """Add a place fact, replacing one for the same name and given place."""
    kept = tuple(p for p in learned.places if p.key != place.key)
    return replace(learned, places=(*kept, place))


def with_remote(learned: Learned, remote: Remote) -> Learned:
    key = model.company_key(remote.company)
    kept = tuple(r for r in learned.remote if model.company_key(r.company) != key)
    return replace(learned, remote=(*kept, remote))


def with_pay(learned: Learned, figures: Iterable[PayFigure]) -> Learned:
    figures = list(figures)
    urls = {model.url_key(f.url) for f in figures}
    kept = tuple(p for p in learned.pay if model.url_key(p.url) not in urls)
    return replace(learned, pay=(*kept, *figures))
