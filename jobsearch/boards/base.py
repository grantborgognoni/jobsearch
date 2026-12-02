"""The shape every job board adapter fills in.

An adapter turns one company's public job board into `Job` records. `parse()`
is pure, taking the decoded API response, so it's tested against recorded
fixtures without the network. `fetch()` adds the HTTP call.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any, ClassVar, Protocol

from jobsearch.pay import Pay


class JsonClient(Protocol):
    """What an adapter needs from the HTTP client."""

    def get_json(self, url: str) -> Any: ...


class BoardFormatError(ValueError):
    """A response that isn't in the board's format, such as an error page served as JSON."""


def postings(payload: Any, key: str | None = None) -> list[Any]:
    """The list of postings in a response: `payload[key]`, or the payload itself.

    Anything else is a `BoardFormatError`, never an empty listing, because an
    empty listing would close every posting the company had.
    """
    found = payload
    if key is not None:
        found = payload.get(key) if isinstance(payload, dict) else None
    if not isinstance(found, list):
        where = f"{key!r} list" if key else "list of postings"
        raise BoardFormatError(f"the response isn't the board's format: it has no {where}")
    return found


@dataclass(frozen=True)
class Job:
    """One posting from a job board, normalized across boards."""

    board: str
    # The company's identifier on the board, such as "initech" in
    # boards.greenhouse.io/initech.
    board_token: str
    # Unique within the board. Adapters prefix it with the token when the board's
    # own IDs are only unique per company.
    external_id: str
    company: str
    title: str
    # The public page for the posting, where a person would apply.
    url: str
    # Location strings as posted. Several when the posting lists several.
    locations: tuple[str, ...] = ()
    # "remote", "hybrid" or "onsite" when the board says so. None when it doesn't;
    # the location model then reads the location text.
    workplace: str | None = None
    # The posting text as plain text, with HTML removed.
    description: str = ""
    # Pay the board publishes as structured data, one entry per tier or component.
    pay: tuple[Pay, ...] = ()
    # Lines of the description that state pay, for the pay parser.
    pay_text: str = ""
    department: str | None = None
    posted_on: str | None = None  # YYYY-MM-DD
    # Anything else a later step may want, such as application questions.
    extra: dict[str, Any] = field(default_factory=dict, compare=False)


class Adapter(ABC):
    """One job board."""

    # The board's name in `companies.board`, such as "greenhouse".
    name: ClassVar[str]
    title: ClassVar[str]  # its name for people, such as "Greenhouse"
    # Hosts the adapter calls, declared in the plugin manifest.
    hosts: ClassVar[tuple[str, ...]]
    # A paged board needs several requests per company, so the search calls
    # `fetch()` for it instead of one GET of `api_url()`.
    paged: ClassVar[bool] = False
    # Seconds between requests to the board, across all its hosts, for a board
    # that rate-limits more than the client's default spacing allows.
    request_interval: ClassVar[float | None] = None

    @abstractmethod
    def api_url(self, token: str) -> str:
        """The public API URL that lists a company's open jobs."""

    @abstractmethod
    def parse(self, payload: Any, token: str, company: str) -> list[Job]:
        """Turn a decoded API response into jobs. Must not do I/O.

        A response that isn't the board's format raises `BoardFormatError`.
        Malformed postings within a good response are skipped.
        """

    def fetch(
        self,
        client: JsonClient,
        token: str,
        company: str,
        keep: Callable[[str], bool] | None = None,
        queries: Sequence[str] = (),
    ) -> list[Job]:
        """Every open job. `keep` takes a title and says whether the job is wanted.

        Boards that list every job in full in one response ignore `keep` and
        `queries`. A board that needs a request per job for its details fetches
        them only for jobs `keep` accepts, and returns the rest with just what the
        listing gives. A board whose listing is cut off can search for each of
        `queries`, such as the user's titles, instead.
        """
        return self.parse(client.get_json(self.api_url(token)), token, company)
