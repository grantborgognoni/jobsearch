"""Whether a job's places suit the user's `[location]` preferences."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING

from jobsearch.location.parsing import Place, places, recognize
from jobsearch.location.tables import (
    COUNTRIES,
    COUNTRY_ABBREVIATIONS,
    METROS,
    REGION_COUNTRY,
    REGION_NAMES,
    country_name,
)
from jobsearch.model import name_key

if TYPE_CHECKING:
    from jobsearch.boards.base import Job
    from jobsearch.learned import Learned
    from jobsearch.prefs import Location as LocationPrefs


@dataclass(frozen=True)
class Home:
    """`[location]` preferences, resolved against the tables.

    Where the user lives and where they'd commute are kept apart: living
    somewhere doesn't mean wanting an office job there.
    """

    country: str
    regions: frozenset[str]  # state and province codes the user would commute within
    metros: frozenset[str]  # keys of METROS the user would commute to
    # Names not found in the tables, as plain words, matched by name instead.
    other_regions: tuple[str, ...]
    other_metros: tuple[str, ...]
    remote: str
    # Where the user lives: their home region's code, or when only a home
    # metro is given, the states it spans. Empty when unknown.
    home_regions: frozenset[str] = frozenset()
    home_metro: str | None = None  # a key of METROS
    other_home: tuple[str, ...] = ()  # home metro or region not in the tables

    @property
    def local(self) -> bool:
        """Whether the user wants any on-site or hybrid roles."""
        return bool(self.metros or self.regions or self.other_metros or self.other_regions)


def country_code(name: str) -> str:
    """An ISO code for a country name or code, such as "UK" or "Canada"."""
    name = name.strip()
    if name.upper() in COUNTRY_ABBREVIATIONS:
        return COUNTRY_ABBREVIATIONS[name.upper()]
    return COUNTRIES.get(name_key(name), name.upper())


def resolve_metro(name: str) -> str | None:
    """The METROS key for a metro or city name, such as "SF Bay Area"."""
    for metro in METROS:
        if name_key(metro) == name_key(name):
            return metro
    found = recognize(name)
    return found.metros[0][0] if found.metros else None


def resolve_region(name: str) -> str | None:
    """The code for a state or province given as a code or a name."""
    if name.strip().upper() in REGION_COUNTRY:
        return name.strip().upper()
    return REGION_NAMES.get(name_key(name))


def home(prefs: LocationPrefs) -> Home:
    regions, other_regions, metros, other_metros = set(), [], set(), []
    for name in prefs.regions:
        code = resolve_region(name)
        if code:
            regions.add(code)
        else:
            other_regions.append(name_key(name))
    for name in prefs.metros:
        metro = resolve_metro(name)
        if metro:
            metros.add(metro)
        else:
            other_metros.append(name_key(name))
    home_regions: set[str] = set()
    other_home: list[str] = []
    if prefs.home_region.strip():
        code = resolve_region(prefs.home_region)
        if code:
            home_regions.add(code)
        else:
            other_home.append(name_key(prefs.home_region))
    home_metro = resolve_metro(prefs.home_metro) if prefs.home_metro.strip() else None
    if prefs.home_metro.strip() and home_metro is None:
        other_home.append(name_key(prefs.home_metro))
    if home_metro and not home_regions:
        home_regions = set(METROS[home_metro][0])
    return Home(
        country=country_code(prefs.country),
        regions=frozenset(regions),
        metros=frozenset(metros),
        other_regions=tuple(other_regions),
        other_metros=tuple(other_metros),
        remote=prefs.remote,
        home_regions=frozenset(home_regions),
        home_metro=home_metro,
        other_home=tuple(other_home),
    )


@dataclass(frozen=True)
class Verdict:
    keep: bool
    reason: str  # such as "remote, US" or "on-site in Austin, not one of your metros"
    # True when the job is kept only because its location couldn't be judged:
    # a place the tables don't know, or a remote role that doesn't say where
    # it's open. Such a job deserves a look at the posting before it's shown
    # as a match. `keep` is always True when this is.
    uncertain: bool = False
    # What would settle an uncertain verdict. Places the tables don't know, as
    # `(name, given)` pairs from `Place`, which a learned place answers.
    unknown: tuple[tuple[str, str], ...] = ()
    # A remote place that doesn't say where it's open, which the countries the
    # company hires in answer.
    unstated: bool = False


# How well a place suits the user. The best place decides the verdict.
_FITS = 3  # kept, nothing to check
_NOTED = 2  # kept, with something in the reason worth knowing
_UNSURE = 1  # can't tell: kept, and the verdict says it's uncertain
_DROP = 0


def mentions(words: tuple[str, ...], text: str) -> bool:
    """Whether the text names any of the words, matched as whole words."""
    plain = name_key(text)
    return any(w and re.search(rf"\b{re.escape(w)}\b", plain) for w in words)


def _own(names: tuple[str, ...], place: Place) -> bool:
    """Whether a place is in one of the user's places the tables don't have.

    By name in the text, or through a learned place that's part of one.
    """
    return mentions(names, place.text) or (bool(place.near) and name_key(place.near) in names)


def _word(place: Place) -> str:
    return place.workplace if place.workplace in ("remote", "hybrid") else "on-site"


def _kind(place: Place) -> str:
    """How a local place is described: "on-site in", "hybrid in" or "remote near"."""
    word = _word(place)
    return "remote near" if word == "remote" else f"{word} in"


def _near_states(user: Home) -> set[str]:
    """States the user's metros span, where an unknown town might be one of them."""
    return {s for metro in user.metros for s in METROS[metro][0]}


def _local(place: Place, user: Home) -> tuple[int, str]:
    """Judge an on-site or hybrid place."""
    word, kind = _word(place), _kind(place)
    if place.metro in user.metros or _own(user.other_metros, place):
        return _FITS, f"{kind} {place.name}, one of your metros"
    if place.regions & user.regions or mentions(user.other_regions, place.text):
        return _FITS, f"{kind} {place.name}, in your regions"
    if not _recognized(place):
        # Text in another script may say "remote" in words these rules can't
        # read, so it's never taken as on-site.
        if place.unknown and (user.local or not place.unknown.isascii()):
            return _UNSURE, f"location not recognized: {place.text}"
        if place.unknown:
            # Whatever the place is, it isn't marked remote, and the user wants
            # remote roles only.
            return _DROP, f"{kind} {place.name}, not one of your metros"
        if place.workplace is None:
            # Vague text such as "Multiple Locations": nothing to go on either way.
            return _UNSURE, f"location not recognized: {place.text}"
        return _DROP, f"{word}, city not stated"
    town = place.city if place.unknown else None
    if not (place.metro or place.city or place.regions):
        where = f" in {place.name}" if place.countries else ""
        if user.local and user.country in place.countries:
            return _UNSURE, f"{word}{where}, city not stated"
        return _DROP, f"{word}{where}, city not stated"
    if user.local and (town or not (place.metro or place.city)):
        # A town the tables don't know, or a whole state: it may be near one
        # of the user's metros when it's in one of their states.
        near = place.regions & _near_states(user)
        loose = user.other_metros and user.country in place.countries
        if near or loose or (town and not place.regions and user.country in place.countries):
            what = "town not recognized" if town else "city not stated"
            return _UNSURE, f"{kind} {place.name}, {what}; may be near one of your metros"
    return _DROP, f"{kind} {place.name}, not one of your metros"


def _near(place: Place, user: Home) -> tuple[int, str]:
    """Judge a remote place tied to a city, which means living near it."""
    kind = _kind(place)
    if user.remote == "none":
        return _DROP, f"{kind} {place.name}, and remote is off"
    if (place.metro and place.metro == user.home_metro) or _own(user.other_home, place):
        return _FITS, f"{kind} {place.name}, where you live"
    if place.metro in user.metros or _own(user.other_metros, place):
        return _FITS, f"{kind} {place.name}, one of your metros"
    if place.regions & user.regions or mentions(user.other_regions, place.text):
        return _FITS, f"{kind} {place.name}, in your regions"
    if place.regions & user.home_regions and not (user.home_metro or user.other_home):
        return _UNSURE, f"{kind} {place.name}, in your home region; distance unknown"
    return _DROP, f"{kind} {place.name}, not one of your metros"


def _remote(place: Place, user: Home) -> tuple[int, str]:
    """Judge a remote place with a country or wider scope, or none stated."""
    # A bare country with no workplace stated is taken as remote, but says so.
    stated = place.workplace == "remote"
    lead = "remote, " if stated else ""
    tail = "" if stated else ", workplace not stated"
    fits = _FITS if stated else _NOTED
    if user.remote == "none":
        return _DROP, f"{lead}{place.scope or 'where not stated'}{tail}, and remote is off"
    if place.anywhere:
        return fits, f"{lead}anywhere{tail}"
    if not place.countries:
        if user.remote == "anywhere":
            return _FITS, "remote, where not stated"
        if place.unknown:
            return _UNSURE, f"remote, {place.unknown.title()} not recognized"
        return _UNSURE, "remote, where not stated"
    if user.remote == "anywhere":
        return fits, f"{lead}{place.scope}{tail}"
    if user.country not in place.countries:
        return _DROP, f"{lead}{place.scope}{tail}, not open in {country_name(user.country)}"
    allowed = {r for r in place.regions if REGION_COUNTRY[r] == user.country}
    excluded = {r for r in place.excluded if r in REGION_COUNTRY}
    label = f"{lead}{place.scope}"
    if allowed:
        label += f" (only {place.area or ', '.join(sorted(allowed))})"
    elif excluded:
        label += f" (not {', '.join(sorted(excluded))})"
    label += tail
    if not (allowed or excluded):
        return fits, label
    homes = {r for r in user.home_regions if REGION_COUNTRY[r] == user.country}
    if not homes:
        # Where the user lives isn't known, so the state list is a note to check.
        return _NOTED, label
    where = ", ".join(sorted(homes))
    if allowed and not allowed & homes:
        return _DROP, f"{label}, not open in {where} where you live"
    if excluded and homes <= excluded:
        return _DROP, f"{label}, not open in {where} where you live"
    return fits, label


def judge_place(place: Place, user: Home) -> tuple[int, str]:
    """Judge one place. Returns (fit, reason); see _FITS and the others."""
    if place.remote and place.city_bound:
        return _near(place, user)
    if place.remote:
        return _remote(place, user)
    if not _recognized(place) and mentions(user.other_metros + user.other_regions, place.text):
        return _FITS, f"in {place.text}, one of your places"
    return _local(place, user)


def _recognized(place: Place) -> bool:
    """Whether the tables placed it somewhere, beyond words they don't know."""
    known_city = place.city and not place.unknown
    return bool(place.metro or known_city or place.regions or place.countries)


def judge(job: Job, prefs: LocationPrefs, learned: Learned | None = None) -> Verdict:
    """Whether a job's location suits the user, with a short reason.

    The role is kept when any of its places is acceptable. The reason comes
    from the best place, or from the first place when none is acceptable.
    When the best place can't be judged, the role is kept and the verdict is
    marked uncertain, with what would settle it when that's a fact to learn.
    """
    found = places(job, learned)
    if not found:
        return Verdict(True, "location not stated", uncertain=True)
    user = home(prefs)
    # A segment we can't read, such as "Staff", says nothing when others can be
    # read. One that states its own workplace, such as "Hybrid", still counts.
    readable = [
        p for p in found if p.remote or _recognized(p) or (p.workplace and not p.from_board)
    ]
    judged = readable or found
    results = [judge_place(p, user) for p in judged]
    fit, reason = max(results, key=lambda r: r[0])
    if fit >= _NOTED:
        return Verdict(True, reason)
    if fit == _UNSURE:
        unsure = [p for p, r in zip(judged, results, strict=True) if r[0] == _UNSURE]
        unknown = tuple(dict.fromkeys((p.unknown, p.given) for p in unsure if p.unknown))
        unstated = any(p.unstated for p in unsure)
        return Verdict(True, reason, uncertain=True, unknown=unknown, unstated=unstated)
    reason = results[0][1]
    suffix = ", not one of your metros"
    if len(results) > 1 and all(r[1].endswith(suffix) for r in results):
        # One reason for them all: "on-site in Austin or Denver, not one of your metros".
        kinds = {_kind(p) for p in judged}
        names = list(dict.fromkeys(p.name for p in judged))
        listed = " or ".join(names[:3]) + (" or elsewhere" if len(names) > 3 else "")
        reason = f"{kinds.pop() if len(kinds) == 1 else 'in'} {listed}{suffix}"
    elif len(results) > 1:
        others = len(results) - 1
        reason += f" (and {others} other location{'s' if others > 1 else ''})"
    return Verdict(False, reason)
