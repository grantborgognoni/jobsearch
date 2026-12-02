"""Reading a posted location string into places."""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING

from jobsearch.location.tables import (
    ALIAS_TO_METRO,
    AREA_RE,
    CAPS_RE,
    CITY_RE,
    CITY_REGIONS,
    CONTIGUOUS_RE,
    COUNTRIES,
    COUNTRY_ABBREVIATIONS,
    COUNTRY_RE,
    EXCLUSION_RE,
    FOREIGN_CITIES,
    FOREIGN_RE,
    GROUP_RE,
    GROUPS,
    HYBRID_RE,
    ISO_CODES,
    METRO_NICKNAMES,
    METRO_RE,
    METROS,
    NOISE,
    ONSITE_RE,
    REGION_COUNTRY,
    REGION_NAME_RE,
    REGION_NAMES,
    REMOTE_RE,
    SEGMENT_SPLIT,
    STATE_ALIASES,
    STATE_NAME_RE,
    TITLE_CODE_RE,
    US_AREAS,
    WORLDWIDE_RE,
    country_name,
)
from jobsearch.model import WORKPLACES, name_key

if TYPE_CHECKING:
    from jobsearch.boards.base import Job
    from jobsearch.learned import Learned


@dataclass(frozen=True)
class Place:
    """One place a job can be done from, parsed from a location string."""

    text: str  # the segment as posted
    # "remote", "hybrid" or "onsite". None when neither the board nor the text
    # says; such a place is judged as remote if it names only a country, and
    # as on-site otherwise.
    workplace: str | None
    remote: bool = False
    # ISO country codes. On-site: the country it's in. Remote: where it may be
    # done from. Empty when not stated.
    countries: frozenset[str] = frozenset()
    anywhere: bool = False  # remote from any country
    # On-site: the state or province. Remote: the only ones it's open in.
    regions: frozenset[str] = frozenset()
    excluded: frozenset[str] = frozenset()  # remote: regions or countries it isn't open in
    metro: str | None = None  # a key of METROS
    city: str | None = None  # a city named in the text, as plain words
    scope: str = ""  # how to describe a remote scope in notes, such as "EMEA"
    # Words that seem to name a place the tables don't know, such as a small
    # town. When nothing else in the text places the role, it can't be judged.
    unknown: str = ""
    # True when the workplace came from the board's flag, not from the text.
    from_board: bool = False
    area: str = ""  # a part of the US the role is limited to, such as "the Midwest"
    # The state or country the text named with an unknown place, such as
    # "region:TX" in "Bastrop, TX" or "country:CA" in "Smallville, Canada", so
    # a learned answer is about the right town.
    given: str = ""
    # One of the user's own metros that the tables don't have, which a learned
    # place is part of.
    near: str = ""

    @property
    def name(self) -> str:
        """A short name for notes: the metro, city, state or country."""
        if self.metro:
            return self.metro
        if self.city:
            foreign = sorted(self.countries - {"US"})
            return self.city.title() + (f", {country_name(foreign[0])}" if foreign else "")
        if self.regions:
            return ", ".join(sorted(self.regions))
        if self.countries:
            return ", ".join(country_name(c) for c in sorted(self.countries))
        return self.text

    @property
    def city_bound(self) -> bool:
        """Whether a remote place is tied to a known city, so means living near it."""
        return bool(self.metro or (self.city and not self.unknown))

    @property
    def unstated(self) -> bool:
        """Whether a remote place doesn't say where it's open."""
        return (
            self.remote
            and not self.city_bound
            and not (self.countries or self.anywhere or self.unknown)
        )


@dataclass
class Found:
    """Everything recognized in one segment of a location string."""

    metros: list[tuple[str, str | None]] = field(default_factory=list)  # (metro, explicit state)
    # (city, country, its state or province if known)
    cities: list[tuple[str, str, str | None]] = field(default_factory=list)
    regions: list[str] = field(default_factory=list)
    countries: list[str] = field(default_factory=list)
    groups: list[tuple[str, frozenset[str]]] = field(default_factory=list)
    areas: list[tuple[str, frozenset[str]]] = field(default_factory=list)
    worldwide: bool = False
    contiguous: bool = False
    unknown: str = ""  # words left over that may name an unknown place
    given: str = ""  # the first state, province or country named, for `Place.given`
    near: dict[str, str] = field(default_factory=dict)  # learned city -> the user's metro


def _title_code(match: re.Match) -> str:
    code = match.group(2).upper()
    return match.group(1) + (code if code in REGION_COUNTRY else match.group(2))


def _normalize(text: str) -> str:
    # "U.S." and "U.S.A." become "US" before punctuation is stripped.
    text = re.sub(r"\bU\.\s?S\.(?:\s?A\.?)?", "US", text)
    # "Novi, Mi, USA" or "Mountain View, Ca USA": a state code in title case,
    # last in its part or followed by a country, so "Remote, In office" isn't Indiana.
    return TITLE_CODE_RE.sub(_title_code, text)


def _code_context(raw: str, start: int, end: int) -> bool:
    """Whether a capitalized code stands alone between separators, as codes do."""
    before = raw[:start].rstrip()
    after = raw[end:].lstrip()
    return (not before or before[-1] in ",-(/|:\u2013") and (
        not after or after[0] in ",-)/|:\u2013"
    )


def recognize(raw: str, learned: Learned | None = None) -> Found:
    found = Found()
    raw = _normalize(raw)
    plain = name_key(raw)

    def take(pattern: re.Pattern, text: str) -> tuple[list[str], str]:
        hits = pattern.findall(text)
        return hits, pattern.sub(" ", text)

    groups, plain = take(GROUP_RE, plain)
    found.groups = [GROUPS[g] for g in dict.fromkeys(groups)]
    areas, plain = take(AREA_RE, plain)
    found.areas = [US_AREAS[a] for a in dict.fromkeys(areas)]
    found.worldwide = bool(WORLDWIDE_RE.search(plain))
    plain = WORLDWIDE_RE.sub(" ", plain)
    found.contiguous = bool(CONTIGUOUS_RE.search(plain))

    # Capitalized codes: states, provinces, countries and metro nicknames.
    codes: list[str] = []
    explicit_states: list[str] = []
    nickname_metros: list[str] = []
    ambiguous: list[tuple[str, str]] = []  # (region code, country code)
    for match in CAPS_RE.finditer(raw):
        code, start = match.group(), match.start()
        before = raw[:start]
        # "Remote OK" means remote is fine, not Oklahoma. "Remote - OK" is the state.
        if code == "OK" and re.search(r"(?i)\b(?:remote|hybrid)\s*$", before):
            continue
        codes.append(code)
        country = ISO_CODES.get(code) if _code_context(raw, start, match.end()) else None
        if code == "LA" and not before.rstrip().endswith(","):
            nickname_metros.append(METRO_NICKNAMES["LA"])
        elif code == "DC":
            nickname_metros.append(METRO_NICKNAMES["DC"])
            explicit_states.append("DC")
        elif code in COUNTRY_ABBREVIATIONS:
            found.countries.append(COUNTRY_ABBREVIATIONS[code])
        elif code in REGION_COUNTRY and country:
            ambiguous.append((code, country))
        elif code in REGION_COUNTRY:
            explicit_states.append(code)
        elif country:
            found.countries.append(country)
        elif code in METRO_NICKNAMES:
            nickname_metros.append(METRO_NICKNAMES[code])
        else:
            codes.pop()
    # Remove the codes from the plain text so "ca" or "in" can't match names.
    for code in codes:
        plain = re.sub(rf"\b{code.lower()}\b", " ", plain, count=1)

    metro_hits, plain = take(METRO_RE, plain)
    city_hits, plain = take(CITY_RE, plain)
    foreign_hits, plain = take(FOREIGN_RE, plain)
    country_hits, plain = take(COUNTRY_RE, plain)
    region_hits, plain = take(REGION_NAME_RE, plain)
    found.countries += [COUNTRIES[c] for c in country_hits]
    explicit_states += [REGION_NAMES[r] for r in region_hits]

    # A code that's both a state and a country, such as "CA" or "CO", is the
    # country when the text points there: "CA - Ottawa", "CO-Colombia-Remote".
    pointed = set(found.countries) | {FOREIGN_CITIES[c] for c in foreign_hits}
    pointed |= {REGION_COUNTRY[CITY_REGIONS[c]] for c in city_hits} - {"US"}
    for code, country in ambiguous:
        if country in pointed:
            found.countries.append(country)
        else:
            explicit_states.append(code)

    named_foreign = {c for c in found.countries if c != "US"} | {
        REGION_COUNTRY[r] for r in explicit_states if REGION_COUNTRY[r] != "US"
    }
    us_states = [s for s in explicit_states if REGION_COUNTRY[s] == "US"]
    # A US metro counts only if the text doesn't name another country, and any
    # state given agrees with the metro: "Portland, ME" isn't Portland, OR.
    # With another country named, the name is a city there: "Cambridge, UK".
    if named_foreign:
        foreign_hits = metro_hits + foreign_hits
    else:
        hits = [(ALIAS_TO_METRO[a], a) for a in metro_hits] + [(m, "") for m in nickname_metros]
        for metro, alias in hits:
            states = METROS[metro][0]
            given = next((s for s in us_states if s in states), None)
            if us_states and given is None and len(us_states) == 1:
                plain += f" {alias}"  # a town of the same name elsewhere
                continue
            if all(m != metro for m, _ in found.metros):
                found.metros.append((metro, given))
    for city in city_hits:
        region = CITY_REGIONS[city]
        country = REGION_COUNTRY[region]
        # A state or province that disagrees wins: "Rochester, MN" isn't the
        # one in New York, so it's a city the tables don't know.
        same_country = [r for r in explicit_states if REGION_COUNTRY[r] == country]
        if (same_country and region not in same_country) or (named_foreign - {country}):
            plain += f" {city}"
            continue
        found.cities.append((city, country, region))
    for city in foreign_hits:
        # An explicit state or country wins over the city table: "London, ON".
        country = FOREIGN_CITIES.get(city, "")
        if us_states and not named_foreign:
            plain += f" {city}"
            continue
        if named_foreign and country not in named_foreign:
            country = sorted(named_foreign)[0]
        found.cities.append((city, country, None))
    found.regions = list(dict.fromkeys(explicit_states))
    found.countries = list(dict.fromkeys(found.countries))
    words = name_key(REMOTE_RE.sub(" ", HYBRID_RE.sub(" ", ONSITE_RE.sub(" ", plain)))).split()
    found.unknown = " ".join(w for w in words if _place_word(w))
    if found.regions:
        found.given = f"region:{found.regions[0]}"
    elif found.countries:
        found.given = f"country:{found.countries[0]}"
    if learned and found.unknown:
        _apply_learned(found, learned)
    return found


def _apply_learned(found: Found, learned: Learned) -> None:
    """Read places Claude learned among the words the tables left over."""
    pattern = learned.place_pattern
    if pattern is None:
        return
    left = found.unknown
    for name in dict.fromkeys(pattern.findall(left)):
        fact = learned.place(name, found.given)
        if fact is None:
            continue
        left = re.sub(rf"\b{re.escape(name)}\b", " ", left)
        if fact.not_a_place:
            continue
        if fact.metro in METROS:
            if all(m != fact.metro for m, _ in found.metros):
                found.metros.append((fact.metro, fact.region or None))
        elif len(fact.countries) == 1:
            found.cities.append((name, fact.countries[0], fact.region or None))
            if fact.metro:
                found.near[name] = fact.metro
        else:
            found.groups.append((fact.name, frozenset(fact.countries)))
    found.unknown = " ".join(w for w in left.split() if _place_word(w))


def _place_word(word: str) -> bool:
    """Whether a leftover word could be part of a place name.

    Words in any script count, so "東京" is an unknown place rather than
    nothing. Lone Latin letters, numbers such as zip codes, and symbols such
    as "+" don't.
    """
    if word in NOISE or any(ch.isdigit() for ch in word):
        return False
    if not any(ch.isalpha() for ch in word):
        return False
    return len(word) > 1 or not word.isascii()


def place_key(text: str) -> str:
    """A place name as the words that can name a place, as `Place.unknown` has them."""
    return " ".join(w for w in name_key(text).split() if _place_word(w))


@dataclass(frozen=True)
class Named:
    """The places a piece of text names, such as a pay tier's label."""

    metros: frozenset[str]
    regions: frozenset[str]  # only those named outright, not implied by a metro
    countries: frozenset[str]


def named(text: str) -> Named:
    found = recognize(text)
    countries = set(found.countries) | {REGION_COUNTRY[r] for r in found.regions}
    countries |= {country for _, country, _ in found.cities}
    if found.metros:
        countries.add("US")
    return Named(
        metros=frozenset(m for m, _ in found.metros),
        regions=frozenset(found.regions),
        countries=frozenset(countries),
    )


def _workplace(plain: str) -> str | None:
    if HYBRID_RE.search(plain):
        return "hybrid"
    if ONSITE_RE.search(plain):
        return "onsite"
    if REMOTE_RE.search(plain):
        return "remote"
    return None


def _segments(text: str) -> list[str]:
    return [s.strip(" ,-\u2013\u2014") for s in SEGMENT_SPLIT.split(text) if s and s.strip()]


def _comma_places(segment: str, learned: Learned | None = None) -> list[str]:
    """Split a comma-separated list of places, keeping "Austin, TX" whole.

    Each part is a city, a place the tables don't know, a remote scope, or a
    qualifier such as a state, a country or the word "Remote". A qualifier
    belongs to the place before it. A new place starts at a known city, at a
    remote scope such as "US-Remote" after a city, or at an unknown name after
    a place that's already complete: "DC, SF, NYC" is three places, and
    "Chicago, US-Remote" is two.
    """
    parts = [p for p in segment.split(",") if p.strip()]
    if len(parts) < 2:
        return [segment]
    out: list[list[str]] = [[]]
    has_place = has_state = complete = False
    # The states the current place could be in; None when it's an unknown town.
    place_states: set[str] | None = None
    for index, part in enumerate(parts):
        # Read each part with the comma before it, so "New Orleans, LA" reads
        # "LA" as Louisiana, as it would in the whole text.
        found = recognize(part if index == 0 else f",{part}", learned)
        plain = name_key(part)
        if found.metros or found.cities:
            kind = "city"
        elif found.unknown:
            kind = "unknown"
        elif REMOTE_RE.search(plain) and (found.countries or found.groups or found.worldwide):
            kind = "scope"
        else:
            kind = "qualifier"
        state = STATE_ALIASES.get(plain)
        # "Buffalo, New York" or "New York, New York": the state, written out.
        in_state = place_states is None or state in place_states
        if kind == "city" and state and has_place and not has_state and in_state:
            kind, part = "qualifier", f" {state}"
            found = recognize(state)
        if has_place and (kind in ("city", "scope") or (kind == "unknown" and complete)):
            out.append([])
            has_place = has_state = complete = False
        out[-1].append(part)
        if kind == "city":
            has_place = True
            place_states = {s for m, _ in found.metros for s in METROS[m][0]}
            place_states |= {r for _, _, r in found.cities if r}
        elif kind == "unknown" and not has_place:
            has_place, place_states = True, None
        elif kind == "qualifier" and has_place:
            complete = True
        has_state = has_state or bool(found.regions)
    return [",".join(group).strip(" ,") for group in out]


def _split_exclusions(segment: str) -> tuple[str, str]:
    """Split "US, excluding CA and NY" into the main text and the excluded part."""
    match = EXCLUSION_RE.search(name_key(segment))
    if not match:
        return segment, ""
    # Find the same keyword in the original text to keep its capitals.
    raw = re.search(
        r"(?i)\b(?:except|exclud\w*|exclusions?|not (?:available|eligible|hiring|open)|"
        r"(?:unable|not able) to|cannot|can not|can.t|outside)\b",
        segment,
    )
    if raw is None:
        return segment, ""
    before, after = segment[: raw.start()], segment[raw.end() :]
    # Places left out of a remote role are states, so "New York" there is the state.
    after = STATE_NAME_RE.sub(lambda m: STATE_ALIASES[name_key(m.group())], after)
    after_found = recognize(after)
    if after_found.regions or after_found.countries or after_found.groups:
        return before, after
    # "Remote US, TN excluded": the excluded places come just before the keyword.
    clause = re.split(r"[,(\-\u2013\u2014:]", before)
    return ",".join(clause[:-1]), clause[-1]


def parse(text: str, workplace: str | None = None, learned: Learned | None = None) -> list[Place]:
    """Parse one posted location string into places.

    `workplace` is the board's own "remote", "hybrid" or "onsite". Words in a
    place's own text win over it, since a board flags the job as a whole: a
    hybrid job listed as "US/San Francisco | US/Remote" has a remote option.
    """
    if workplace is not None and workplace not in WORKPLACES:
        workplace = None
    places: list[Place] = []
    carried: str | None = None
    for segment in _segments(text):
        within: str | None = None  # carried along a comma list in this segment
        for part in _comma_places(segment, learned):
            main, excluded_text = _split_exclusions(part)
            found = recognize(main, learned)
            has_city = bool(found.metros or found.cities)
            stated = _workplace(name_key(part)) or within
            # "Remote - US or Canada": "Canada" inherits "remote" from before it.
            if stated is None and not has_city:
                stated = carried
            carried = stated or carried
            within = stated or within
            kind = stated or workplace
            made = _places(part, kind, found, recognize(excluded_text))
            if stated is None and workplace is not None:
                made = [replace(p, from_board=True) for p in made]
            places.extend(made)
    if not places and workplace == "remote":
        places.append(Place(text=text.strip(), workplace="remote", remote=True, from_board=True))
    return places


def _places(segment: str, kind: str | None, found: Found, excluded: Found) -> list[Place]:
    """Build places from what one segment names.

    `kind` is the workplace from the board or the text, or None when neither
    says. Without one, a segment naming only a country or a wider area is taken
    as remote, and one naming a city, a state or an unknown place as on-site.
    """
    has_city = bool(found.metros or found.cities)
    scoped = bool(found.countries or found.groups or found.worldwide)
    bare_scope = scoped and not (found.regions or found.areas or found.unknown)
    if not has_city and (kind == "remote" or (kind is None and bare_scope)):
        return [_remote_place(segment, kind, found, excluded)]
    if has_city:
        out = []
        for metro, state in found.metros:
            region = state or METROS[metro][0][0]
            out.append(
                Place(
                    segment,
                    kind,
                    kind == "remote",
                    frozenset({"US"}),
                    regions=frozenset({region}),
                    metro=metro,
                )
            )
        for city, country, region in found.cities:
            regions = {r for r in found.regions if REGION_COUNTRY[r] == country}
            if region and not regions:
                regions = {region}
            out.append(
                Place(
                    segment,
                    kind,
                    kind == "remote",
                    frozenset({country}),
                    regions=frozenset(regions),
                    city=city,
                    near=found.near.get(city, ""),
                )
            )
        return out
    city = found.unknown or None
    regions = list(found.regions)
    for _, states in found.areas:
        regions += sorted(states - set(regions))
    if regions:
        return [
            Place(
                segment,
                kind,
                countries=frozenset({REGION_COUNTRY[r]}),
                regions=frozenset({r}),
                city=city,
                unknown=found.unknown,
                given=found.given,
            )
            for r in regions
        ]
    countries = set(found.countries)
    for _, members in found.groups:
        countries |= members
    return [
        Place(
            segment,
            kind,
            countries=frozenset(countries),
            city=city,
            unknown=found.unknown,
            given=found.given,
        )
    ]


def _remote_place(segment: str, kind: str | None, found: Found, excluded: Found) -> Place:
    regions = set(found.regions)
    for _, states in found.areas:
        regions |= states
    countries = set(found.countries) | {REGION_COUNTRY[r] for r in regions}
    for _, members in found.groups:
        countries |= members
    countries -= set(excluded.countries)
    for _, members in excluded.groups:
        countries -= members
    left_out = set(excluded.regions)
    if found.contiguous and "US" in countries:
        # "Continental US + Hawaii": every state but the ones left off the
        # mainland, unless they're named.
        left_out |= {"AK", "HI"} - regions
        regions = set()
    named = sorted(set(found.countries) | {REGION_COUNTRY[r] for r in regions})
    scope = ", ".join([name for name, _ in found.groups] or [country_name(c) for c in named])
    return Place(
        segment,
        kind,
        remote=True,
        countries=frozenset(countries),
        anywhere=found.worldwide and not countries,
        regions=frozenset(regions),
        excluded=frozenset(left_out) | frozenset(excluded.countries),
        scope=scope or ("anywhere" if found.worldwide else ""),
        unknown=found.unknown,
        given=found.given,
        area=" and ".join(name for name, _ in found.areas) if not found.contiguous else "",
    )


def _wide_remote(place: Place) -> bool:
    """A remote place open across a whole country or more, not tied to a city or state."""
    wide = bool(place.countries or place.anywhere) and not place.regions
    return place.remote and not place.city_bound and wide


def _settle(found: list[Place]) -> list[Place]:
    """Read a job's places together, since each says something about the others."""
    # "Sunnyvale, CA | Remote": a remote option that doesn't say where is open
    # where the job's other places are.
    where = frozenset().union(*(p.countries for p in found))
    if where:
        found = [
            replace(
                p,
                countries=where,
                scope=", ".join(country_name(c) for c in sorted(where)),
            )
            if p.unstated
            else p
            for p in found
        ]
    # "United States | Denver | Chicago" on a remote job: the job is open
    # across the country, and the cities are offices, not places one must live
    # near. Each city then stands for remote work in its own country.
    wide = frozenset().union(*(p.countries for p in found if _wide_remote(p)))
    offices = [p for p in found if p.remote and p.city_bound and p.from_board]
    if offices and wide & frozenset().union(*(p.countries for p in offices)):
        found = [
            Place(
                p.text,
                "remote",
                remote=True,
                countries=p.countries,
                scope=", ".join(country_name(c) for c in sorted(p.countries)),
                from_board=True,
            )
            if p in offices
            else p
            for p in found
        ]
    # "San Francisco, CA | United States": with no workplace stated anywhere,
    # a bare country next to cities in it says where the cities are.
    local = frozenset().union(
        *(p.countries for p in found if not p.remote and (p.metro or p.city or p.regions))
    )
    return [
        p
        for p in found
        if not (
            p.remote
            and p.workplace is None
            and p.countries
            and not p.regions
            and p.countries <= local
        )
    ]


def places(job: Job, learned: Learned | None = None) -> list[Place]:
    """All places for a job, using the board's workplace when it gives one.

    A remote place that doesn't say where it's open, even after reading the
    job's other places, takes the countries `learned` has for the company.
    """
    out: list[Place] = []
    for text in job.locations:
        out.extend(parse(text, job.workplace, learned))
    if not out and job.workplace == "remote":
        out.append(Place(text="", workplace="remote", remote=True, from_board=True))
    out = _settle(out)
    scope = learned.remote_scope(job.company) if learned else None
    if scope:
        names = ", ".join(country_name(c) for c in sorted(scope.countries)) or "anywhere"
        out = [
            replace(
                p,
                countries=frozenset(scope.countries),
                anywhere=scope.anywhere,
                scope=f"{names}, where {job.company} hires",
            )
            if p.unstated
            else p
            for p in out
        ]
    return out
