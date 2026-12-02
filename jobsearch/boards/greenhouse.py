"""Greenhouse job boards, such as boards.greenhouse.io/initech.

API: https://developers.greenhouse.io/job-board.html. `content=true` adds each
posting's description, which Greenhouse sends as HTML escaped a second time
(`&lt;p&gt;`), so it's unescaped once before the usual HTML to text.

Greenhouse has no structured pay or workplace field on this API, so `pay` stays
empty, `workplace` stays None and pay comes only from the description lines.
"""

from __future__ import annotations

from typing import Any
from urllib.parse import quote

from jobsearch.boards import register
from jobsearch.boards.base import Adapter, Job, postings
from jobsearch.boards.text import (
    clean,
    escaped_html_to_text,
    https_url,
    iso_day,
    items,
    pay_lines,
    split_locations,
)


class Greenhouse(Adapter):
    name = "greenhouse"
    title = "Greenhouse"
    hosts = ("boards-api.greenhouse.io",)

    def api_url(self, token: str) -> str:
        board = quote(token, safe="")
        return f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs?content=true"

    def parse(self, payload: Any, token: str, company: str) -> list[Job]:
        items = postings(payload, "jobs")
        return [job for item in items if (job := self._job(item, token, company))]

    def _job(self, item: Any, token: str, company: str) -> Job | None:
        if not isinstance(item, dict):
            return None
        job_id, title = item.get("id"), clean(item.get("title"))
        url = https_url(item.get("absolute_url"))
        if job_id is None or not title or not url:
            return None
        description = escaped_html_to_text(item.get("content"))
        departments = [
            clean(d.get("name")) for d in items(item.get("departments")) if isinstance(d, dict)
        ]
        location = item.get("location")
        location = location.get("name") if isinstance(location, dict) else None
        return Job(
            board=self.name,
            board_token=token,
            external_id=f"{token}:{job_id}",
            company=company,
            title=title,
            url=url,
            locations=split_locations(clean(location)),
            description=description,
            pay_text=pay_lines(description),
            # Greenhouse lists every department a posting sits in. Use the first.
            department=next((name for name in departments if name), None),
            # first_published is when it went live; updated_at changes on any edit.
            posted_on=iso_day(item.get("first_published")) or iso_day(item.get("updated_at")),
        )


register(Greenhouse())
