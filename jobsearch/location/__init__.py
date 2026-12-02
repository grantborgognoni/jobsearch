"""Where a job is, and whether that suits the user.

`places()` reads a job's posted locations, such as "US-Remote, excluding CA",
into `Place` records. `judge()` checks them against `[location]` in the user's
preferences: the job is kept when any one place works, and kept as uncertain
when a place can't be judged.
"""

from jobsearch.location.judging import (
    Home,
    Verdict,
    country_code,
    home,
    judge,
    mentions,
    resolve_metro,
    resolve_region,
)
from jobsearch.location.parsing import Place, named, parse, place_key, places
from jobsearch.location.tables import (
    KNOWN_COUNTRIES,
    METROS,
    REGION_COUNTRY,
    STATES,
    country_name,
)

__all__ = [
    "KNOWN_COUNTRIES",
    "METROS",
    "REGION_COUNTRY",
    "STATES",
    "Home",
    "Place",
    "Verdict",
    "country_code",
    "country_name",
    "home",
    "judge",
    "mentions",
    "named",
    "parse",
    "place_key",
    "places",
    "resolve_metro",
    "resolve_region",
]
