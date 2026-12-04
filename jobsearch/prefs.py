"""Preferences from `jobsearch.toml`: loading, defaults and validation.

The defaults here are the plugin's general ones. A user's file overrides any of
them. Unknown keys are reported as warnings, since they're usually typos.
"""

from __future__ import annotations

import dataclasses
import tomllib
import typing
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from jobsearch import location
from jobsearch.errors import JobsearchError

PREFS_VERSION = 1


class PrefsError(JobsearchError):
    """Raised when preferences can't be read or break a rule."""

    def __init__(self, problems: list[str]):
        self.problems = problems
        super().__init__("; ".join(problems))


@dataclass(frozen=True)
class Search:
    titles: list[str] = field(default_factory=list)
    exclude_title_words: list[str] = field(default_factory=list)
    pay_floor: int = 0
    currency: str = "USD"
    keep_unlisted_pay: bool = True


@dataclass(frozen=True)
class Location:
    country: str = "US"
    # Where the user lives. Decides remote roles limited to some states, and
    # remote roles that mean living near a city.
    home_region: str = ""
    home_metro: str = ""
    # Where the user would work on-site or hybrid: metro areas, and whole
    # states or provinces they'd commute anywhere within.
    metros: list[str] = field(default_factory=list)
    regions: list[str] = field(default_factory=list)
    remote: str = "country"


@dataclass(frozen=True)
class Companies:
    targets: list[str] = field(default_factory=list)
    skip: list[str] = field(default_factory=list)
    use_seed_list: bool = True


@dataclass(frozen=True)
class Sources:
    # Also read the newest "Ask HN: Who is hiring?" thread on Hacker News.
    # Off by default: its posts are free text from strangers, not a company's
    # own board, and reading it sends requests to one more service.
    hacker_news: bool = False


@dataclass(frozen=True)
class Limits:
    applications_per_company: int = 2


@dataclass(frozen=True)
class LinkedIn:
    browsing: bool = False


@dataclass(frozen=True)
class Apply:
    # Claude fills application forms in the user's own browser, and submits
    # only the applications the user names.
    form_filling: bool = True
    # Whether Claude also ticks agreements, authorizations and opt-ins, such as
    # arbitration or a background check. Acknowledgments are always ticked.
    tick_agreements: bool = False


@dataclass(frozen=True)
class Prefs:
    version: int = PREFS_VERSION
    search: Search = field(default_factory=Search)
    location: Location = field(default_factory=Location)
    companies: Companies = field(default_factory=Companies)
    sources: Sources = field(default_factory=Sources)
    limits: Limits = field(default_factory=Limits)
    linkedin: LinkedIn = field(default_factory=LinkedIn)
    apply: Apply = field(default_factory=Apply)
    # Unknown keys found while loading, as dotted paths.
    warnings: tuple[str, ...] = field(default=(), compare=False)


CHOICES: dict[str, tuple[str, ...]] = {
    "location.remote": ("anywhere", "country", "none"),
}
# A cap of zero would silently stop every application.
POSITIVE = {"limits.applications_per_company"}


def _check_value(path: str, value: Any, kind: Any, problems: list[str]) -> Any:
    origin = typing.get_origin(kind)
    if origin is list:
        if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
            problems.append(f"{path} must be a list of strings")
            return None
        return [v.strip() for v in value if v.strip()]
    # bool is a subclass of int, so check it explicitly both ways.
    if kind is int and (isinstance(value, bool) or not isinstance(value, int)):
        problems.append(f"{path} must be a whole number")
        return None
    if kind is not int and not isinstance(value, kind):
        problems.append(f"{path} must be a {kind.__name__}")
        return None
    if path in CHOICES and value not in CHOICES[path]:
        problems.append(f"{path} must be one of {', '.join(CHOICES[path])}, not {value!r}")
        return None
    if kind is int and value < 0:
        problems.append(f"{path} can't be negative")
        return None
    if path in POSITIVE and value == 0:
        problems.append(f"{path} must be at least 1")
        return None
    return value


def _build(cls: type, data: dict[str, Any], prefix: str, problems: list[str], warnings: list[str]):
    hints = typing.get_type_hints(cls)
    known = {f.name for f in dataclasses.fields(cls) if f.name != "warnings"}
    for key in data:
        if key not in known:
            warnings.append(f"{prefix}{key}")
    values = {}
    for name in known:
        if name not in data:
            continue
        kind, value, path = hints[name], data[name], f"{prefix}{name}"
        if dataclasses.is_dataclass(kind):
            if not isinstance(value, dict):
                problems.append(f"[{path}] must be a table")
                continue
            values[name] = _build(kind, value, f"{path}.", problems, warnings)
        else:
            checked = _check_value(path, value, kind, problems)
            if checked is not None:
                values[name] = checked
    return cls(**values)


def _location_problems(where: Location) -> list[str]:
    problems = []
    country = location.country_code(where.country)
    if where.home_region.strip():
        code = location.resolve_region(where.home_region)
        if code and location.REGION_COUNTRY[code] != country:
            problems.append(
                f"location.home_region {where.home_region!r} isn't in "
                f"{location.country_name(country)}, your location.country"
            )
        elif code is None and country in set(location.REGION_COUNTRY.values()):
            problems.append(
                f"location.home_region {where.home_region!r} isn't a state or province of "
                f"{location.country_name(country)}"
            )
    return problems


def from_dict(data: dict[str, Any]) -> Prefs:
    problems: list[str] = []
    warnings: list[str] = []
    prefs = _build(Prefs, data, "", problems, warnings)
    if prefs.version > PREFS_VERSION:
        problems.append(
            f"version {prefs.version} is newer than this plugin understands ({PREFS_VERSION}). "
            "Update the plugin."
        )
    problems += _location_problems(prefs.location)
    if problems:
        raise PrefsError(problems)
    return dataclasses.replace(prefs, warnings=tuple(sorted(warnings)))


def load(path: Path) -> Prefs:
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise PrefsError([f"{path} doesn't exist"]) from None
    except tomllib.TOMLDecodeError as error:
        raise PrefsError([f"{path.name} isn't valid TOML: {error}"]) from None
    return from_dict(data)


def to_dict(prefs: Prefs) -> dict[str, Any]:
    data = dataclasses.asdict(prefs)
    data.pop("warnings")
    return data
