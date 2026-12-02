"""The curated list of companies a new workspace starts with.

The list ships in the package as `jobsearch/data/seed_companies.csv`, so a new
user gets results on the first search without naming any companies. Each row is
a company and the public job board it posts on. Only boards with a stable public
API are included: Greenhouse, Lever and Ashby.

`scripts/verify_seed.py` checks every token against the boards' APIs. Run it
before changing the list, because companies move between boards often.
"""

from __future__ import annotations

import csv
import io
from dataclasses import dataclass
from importlib import resources

COLUMNS = ("name", "board", "token")
_RESOURCE = "seed_companies.csv"


@dataclass(frozen=True)
class SeedCompany:
    name: str
    board: str
    # The company's identifier on the board, such as "initech" in
    # boards.greenhouse.io/initech.
    token: str


def read_text() -> str:
    """The seed list file as text."""
    return resources.files("jobsearch.data").joinpath(_RESOURCE).read_text(encoding="utf-8")


def parse(text: str) -> list[SeedCompany]:
    """Parse the seed CSV. Raises ValueError if the header isn't the expected one."""
    reader = csv.reader(io.StringIO(text))
    header = tuple(next(reader, ()))
    if header != COLUMNS:
        raise ValueError(f"seed list header is {header!r}, expected {COLUMNS!r}")
    companies = []
    for line, row in enumerate(reader, start=2):
        if not row:
            continue
        if len(row) != len(COLUMNS):
            raise ValueError(
                f"seed list line {line} has {len(row)} fields, expected {len(COLUMNS)}"
            )
        companies.append(SeedCompany(*(field.strip() for field in row)))
    return companies


def load() -> list[SeedCompany]:
    """Every company in the shipped seed list, in file order (sorted by name)."""
    return parse(read_text())
