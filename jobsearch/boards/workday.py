"""Workday career sites, such as initech.wd5.myworkdayjobs.com/External.

Workday has no documented public API. Its career sites call a JSON API of
their own, which this adapter uses:

- `POST https://<tenant>.wdN.myworkdayjobs.com/wday/cxs/<tenant>/<site>/jobs`
  with `{"appliedFacets": {}, "limit": 20, "offset": 0, "searchText": ""}`
  lists one page of jobs: title, a path to the job, a short location and a
  relative date ("Posted 3 Days Ago"). `total` is sent with the first page
  only; later pages say 0. `searchText` narrows the list, best matches first.
- `GET .../wday/cxs/<tenant>/<site>/job/<path>` gives one job's full posting.

Two limits shape the adapter:

- The listing stops at 2,000 jobs: a larger employer reports a `total` of
  exactly 2,000 and refuses offsets past it. For those, the adapter searches
  for each of the caller's `queries` (the user's titles) instead, and pages
  each search only while its pages still hold jobs `keep` accepts, since the
  best matches come first.
- Clients faster than about six requests a minute get a bot check (HTTP
  429) across all of Workday's subdomains, so `request_interval` paces the
  whole domain.

A listing has no description, so a job's details take one request each. They
are fetched only for jobs whose title passes `keep`, and only up to
`MAX_DETAILS` per company. The rest come back with what the listing gives,
which is enough for the title filter to drop them. A posting that's gone
(404) loses only its own details. Any other failure, such as the bot check,
stops further detail requests for that company, and the jobs keep their
listing data with the error in `extra["detail_error"]`.

Tokens are `tenant.wdN/site`, as `jobsearch.boards.detect` writes them.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from dataclasses import replace
from typing import Any, Protocol
from urllib.parse import quote

from jobsearch.boards import register
from jobsearch.boards.base import Adapter, Job, postings
from jobsearch.boards.detect import workday_parts
from jobsearch.boards.text import clean, html_to_text, iso_day, pay_lines, unique
from jobsearch.http import BrowserCheck, NotFound

# Workday's own career sites ask for 20 at a time, and larger pages are refused
# by some tenants.
PAGE_SIZE = 20
# The most jobs Workday's listing returns, with or without a search.
LISTING_CAP = 2000
# Each detail is a request, so even a broad title list can't turn one company
# into hundreds of them.
MAX_DETAILS = 100

# "7 Locations": a count, not a place.
_LOCATION_COUNT = re.compile(r"^\d+\s+locations?$", re.IGNORECASE)
_WORKPLACES = {
    "remote": "remote",
    "fully remote": "remote",
    "hybrid": "hybrid",
    "on-site": "onsite",
    "onsite": "onsite",
    "on site": "onsite",
}


class PostJsonClient(Protocol):
    """What the Workday adapter needs from the HTTP client."""

    def get_json(self, url: str) -> Any: ...

    def post_json(self, url: str, payload: Any) -> Any: ...


def search_body(offset: int, text: str = "") -> dict[str, Any]:
    """The JSON body for one page of the jobs listing, or of a search in it."""
    return {"appliedFacets": {}, "limit": PAGE_SIZE, "offset": offset, "searchText": text}


class Workday(Adapter):
    name = "workday"
    title = "Workday"
    # Every tenant has its own subdomain on a numbered data center (wd1, wd5...).
    hosts = ("*.myworkdayjobs.com",)
    paged = True
    request_interval = 10.0

    def api_url(self, token: str) -> str:
        """The jobs listing. It takes a POST with `search_body()`, not a GET."""
        host, tenant, site = workday_parts(token)
        return f"https://{host}/wday/cxs/{quote(tenant, safe='')}/{quote(site, safe='')}/jobs"

    def detail_url(self, token: str, path: str) -> str | None:
        """The API URL for one job, from the listing's `externalPath`."""
        if not _is_job_path(path):
            return None
        host, tenant, site = workday_parts(token)
        return f"https://{host}/wday/cxs/{quote(tenant, safe='')}/{quote(site, safe='')}{path}"

    def parse(self, payload: Any, token: str, company: str) -> list[Job]:
        """Jobs from one page of the listing, with only the listing's fields."""
        items = postings(payload, "jobPostings")
        return [job for item in items if (job := self._job(item, token, company))]

    def _job(self, item: Any, token: str, company: str) -> Job | None:
        if not isinstance(item, dict):
            return None
        title, path = clean(item.get("title")), clean(item.get("externalPath"))
        if not title or not _is_job_path(path):
            return None
        host, _, site = workday_parts(token)
        place = clean(item.get("locationsText"))
        return Job(
            board=self.name,
            board_token=token,
            # The path's last segment, such as "Data-Engineer_R1234", is the
            # posting's ID on the site and stays put when the title is edited.
            external_id=f"{token}:{path.rsplit('/', 1)[-1]}",
            company=company,
            title=title,
            url=f"https://{host}/{quote(site, safe='')}{path}",
            locations=() if _LOCATION_COUNT.match(place) else unique([place]),
            extra={"path": path},
        )

    def parse_detail(self, payload: Any, job: Job) -> Job:
        """`job` filled in from its detail response. Pure, like `parse`."""
        info = payload.get("jobPostingInfo") if isinstance(payload, dict) else None
        if not isinstance(info, dict):
            return job
        description = html_to_text(info.get("jobDescription"))
        additional = info.get("additionalLocations")
        additional = additional if isinstance(additional, list) else []
        locations = unique([info.get("location"), *additional]) or job.locations
        url = clean(info.get("externalUrl"))
        return replace(
            job,
            title=clean(info.get("title")) or job.title,
            url=url if url.startswith("https://") else job.url,
            locations=locations,
            workplace=_workplace(info.get("remoteType")),
            description=description,
            pay_text=pay_lines(description),
            # startDate is the day the posting went live. The listing only
            # says "Posted 3 Days Ago", which needs a clock to read.
            posted_on=iso_day(info.get("startDate")),
            extra={**job.extra, "req_id": clean(info.get("jobReqId")) or None},
        )

    def fetch(
        self,
        client: PostJsonClient,
        token: str,
        company: str,
        keep: Callable[[str], bool] | None = None,
        queries: Sequence[str] = (),
    ) -> list[Job]:
        """Every listed job, with details for those `keep` accepts.

        A listing at Workday's cap is searched for each of `queries` instead.
        Errors listing a page propagate, so a search never treats a half-read
        listing as whole.
        """
        url = self.api_url(token)
        jobs: dict[str, Job] = {}
        first = client.post_json(url, search_body(0))
        if _total(first) == LISTING_CAP and queries:
            for query in dict.fromkeys(q.lstrip("=").strip() for q in queries if q.strip("= ")):
                self._page(client, url, token, company, jobs, query, keep)
        else:
            self._page(client, url, token, company, jobs, "", None, first)
        return self._with_details(client, token, list(jobs.values()), keep)

    def _page(
        self,
        client: PostJsonClient,
        url: str,
        token: str,
        company: str,
        jobs: dict[str, Job],
        query: str,
        keep: Callable[[str], bool] | None,
        payload: Any = None,
    ) -> None:
        """Add one listing's or search's jobs to `jobs`, page by page.

        Stops at a short page, the first page's `total`, or the cap. With `keep`,
        it also stops after a page none of whose jobs `keep` accepts, since a
        search lists its best matches first.
        """
        total: int | None = None
        offset = 0
        while offset < LISTING_CAP:
            if payload is None:
                payload = client.post_json(url, search_body(offset, query))
            if total is None:
                total = _total(payload)
            page = self.parse(payload, token, company)
            count = len(payload["jobPostings"])
            payload = None
            # Postings can shift between pages while paging, so one may show
            # up twice. The first copy wins.
            for job in page:
                jobs.setdefault(job.external_id, job)
            offset += count
            if count < PAGE_SIZE or (total and offset >= total):
                return
            if keep is not None and not any(keep(job.title) for job in page):
                return

    def _with_details(
        self,
        client: PostJsonClient,
        token: str,
        jobs: list[Job],
        keep: Callable[[str], bool] | None,
    ) -> list[Job]:
        """`jobs`, with details for those `keep` accepts.

        A job whose details couldn't be fetched keeps its listing data, with the
        reason in `extra["detail_error"]`, and `extra["bot_check"]` when Workday's
        bot check was the reason.
        """
        done: list[Job] = []
        fetched = 0
        stopped: dict[str, Any] = {}
        for job in jobs:
            wanted = keep is None or keep(job.title)
            detail = self.detail_url(token, job.extra.get("path", ""))
            if not wanted or detail is None:
                done.append(job)
            elif stopped or fetched >= MAX_DETAILS:
                reason = stopped or {
                    "detail_error": f"over the {MAX_DETAILS} detail requests allowed per company"
                }
                done.append(replace(job, extra={**job.extra, **reason}))
            else:
                fetched += 1
                try:
                    done.append(self.parse_detail(client.get_json(detail), job))
                except NotFound as err:
                    done.append(replace(job, extra={**job.extra, "detail_error": str(err)}))
                except Exception as err:  # the client's errors aren't known here
                    stopped = {"detail_error": str(err)}
                    if isinstance(err, BrowserCheck):
                        stopped["bot_check"] = True
                    done.append(replace(job, extra={**job.extra, **stopped}))
        return done


def _is_job_path(path: str) -> bool:
    # Paths come from the server and become part of a URL on the same host, so
    # anything that could climb out of the site's API is refused.
    return path.startswith("/job/") and ".." not in path and "?" not in path and "#" not in path


def _total(payload: Any) -> int | None:
    value = payload.get("total") if isinstance(payload, dict) else None
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        return None
    return value


def _workplace(value: Any) -> str | None:
    # "Flexible" and the like don't say where the work happens, so they're None.
    return _WORKPLACES.get(clean(value).lower())


register(Workday())
