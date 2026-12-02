"""Lever job boards, such as jobs.lever.co/globex.

API: https://github.com/lever/postings-api. Lever also runs an EU instance at
api.eu.lever.co. Companies hosted there are stored with the token `eu:<name>`,
which `jobsearch add-company` sets when it detects jobs.eu.lever.co.
"""

from __future__ import annotations

from typing import Any
from urllib.parse import quote

from jobsearch.boards import register
from jobsearch.boards.base import Adapter, Job, postings
from jobsearch.boards.text import (
    clean,
    epoch_ms_day,
    html_to_text,
    https_url,
    items,
    join_text,
    make_pay,
    pay_lines,
    unique,
)
from jobsearch.pay import Pay

# Lever's salaryRange intervals that map onto a `Pay` period. Bi-weekly pay is
# halved into weekly pay, an exact conversion. Others, such as "one-time", are
# left out, so no figure is reported that the employer didn't post.
_PERIODS = {
    "per-year-salary": "year",
    "per-month-salary": "month",
    "per-week-salary": "week",
    "bi-week-salary": "week",
    "per-day-wage": "day",
    "per-hour-wage": "hour",
}
EU_PREFIX = "eu:"
_WORKPLACES = {"remote": "remote", "hybrid": "hybrid", "onsite": "onsite", "on-site": "onsite"}


def split_token(token: str) -> tuple[str, str]:
    """The Lever domain a company is on, such as "eu.lever.co", and its name there."""
    if token.startswith(EU_PREFIX):
        return "eu.lever.co", token.removeprefix(EU_PREFIX)
    return "lever.co", token


class Lever(Adapter):
    name = "lever"
    title = "Lever"
    hosts = ("api.lever.co", "api.eu.lever.co")

    def api_url(self, token: str) -> str:
        domain, name = split_token(token)
        return f"https://api.{domain}/v0/postings/{quote(name, safe='')}?mode=json"

    def parse(self, payload: Any, token: str, company: str) -> list[Job]:
        items = postings(payload)
        return [job for item in items if (job := self._job(item, token, company))]

    def _job(self, item: Any, token: str, company: str) -> Job | None:
        if not isinstance(item, dict):
            return None
        job_id, title = item.get("id"), clean(item.get("text"))
        url = https_url(item.get("hostedUrl"))
        if not job_id or not title or not url:
            return None
        categories = item.get("categories") if isinstance(item.get("categories"), dict) else {}
        description = _description(item)
        workplace = item.get("workplaceType")
        return Job(
            board=self.name,
            board_token=token,
            external_id=f"{token}:{job_id}",
            company=company,
            title=title,
            url=url,
            locations=unique(
                [*(items(categories.get("allLocations"))), categories.get("location")]
            ),
            workplace=_WORKPLACES.get(workplace.lower()) if isinstance(workplace, str) else None,
            description=description,
            pay=_pay(item.get("salaryRange")),
            pay_text=pay_lines(description),
            department=clean(categories.get("department")) or clean(categories.get("team")) or None,
            posted_on=epoch_ms_day(item.get("createdAt")),
        )


def _description(item: dict[str, Any]) -> str:
    """The whole posting: the description, each titled list, pay notes and closing."""
    parts = [html_to_text(item.get("description")) or clean(item.get("descriptionPlain"))]
    for section in items(item.get("lists")):
        if isinstance(section, dict):
            parts += [clean(section.get("text")), html_to_text(section.get("content"))]
    parts += [html_to_text(item.get("salaryDescription")), html_to_text(item.get("additional"))]
    return join_text(*parts)


def _pay(salary: Any) -> tuple[Pay, ...]:
    if not isinstance(salary, dict) or salary.get("interval") not in _PERIODS:
        return ()
    low, high = salary.get("min"), salary.get("max")
    if salary["interval"] == "bi-week-salary":
        low, high = _half(low), _half(high)
    pay = make_pay(low, high, salary.get("currency"), _PERIODS[salary["interval"]])
    return (pay,) if pay else ()


def _half(amount: Any) -> Any:
    if isinstance(amount, bool) or not isinstance(amount, int | float):
        return amount
    return amount / 2


register(Lever())
