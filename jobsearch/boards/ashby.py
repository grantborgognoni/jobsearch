"""Ashby job boards, such as jobs.ashbyhq.com/hooli.

API: https://developers.ashbyhq.com/docs/public-job-posting-api. With
`includeCompensation=true`, each posting carries compensation tiers, such as one
per region, and each tier has components: salary, commission, bonus or equity.

How tiers become `Pay`:

- Each tier's Salary component is one `Pay`. Equity and bonus are left out.
- A tier whose text says "OTE" or "on-target" posts on-target earnings in its
  Salary component, so that `Pay` has `ote=True`. A Commission component with no
  figures ("Offers Commission") doesn't make the salary OTE: it often sits next
  to a plain base salary.
- A Commission component with figures in the same currency and period as the
  salary adds a second `Pay` with `ote=True`: base plus commission, both posted.
"""

from __future__ import annotations

import re
from dataclasses import replace
from typing import Any
from urllib.parse import quote

from jobsearch.boards import register
from jobsearch.boards.base import Adapter, Job, postings
from jobsearch.boards.text import (
    clean,
    html_to_text,
    https_url,
    iso_day,
    items,
    make_pay,
    pay_lines,
    unique,
)
from jobsearch.model import WORKPLACES
from jobsearch.pay import Pay

# Ashby intervals that map onto a `Pay` period. Others, such as "1 WEEK" or
# "NONE", are left out instead of converted.
_PERIODS = {"1 YEAR": "year", "1 MONTH": "month", "1 HOUR": "hour"}
_OTE = re.compile(r"\bOTE\b|on.target", re.IGNORECASE)


class Ashby(Adapter):
    name = "ashby"
    title = "Ashby"
    hosts = ("api.ashbyhq.com",)

    def api_url(self, token: str) -> str:
        return (
            f"https://api.ashbyhq.com/posting-api/job-board/{quote(token, safe='')}"
            "?includeCompensation=true"
        )

    def parse(self, payload: Any, token: str, company: str) -> list[Job]:
        items = postings(payload, "jobs")
        return [job for item in items if (job := self._job(item, token, company))]

    def _job(self, item: Any, token: str, company: str) -> Job | None:
        # Unlisted postings are reachable by link only. The company hasn't
        # advertised them, so they aren't offered.
        if not isinstance(item, dict) or item.get("isListed") is False:
            return None
        job_id, title, url = item.get("id"), clean(item.get("title")), https_url(item.get("jobUrl"))
        if not job_id or not title or not url:
            return None
        description = (
            html_to_text(item.get("descriptionHtml"))
            or (item.get("descriptionPlain") or "").strip()
        )
        secondary = [s.get("location") for s in items(item.get("secondaryLocations")) if s]
        return Job(
            board=self.name,
            board_token=token,
            external_id=f"{token}:{job_id}",
            company=company,
            title=title,
            url=url,
            locations=unique([item.get("location"), *secondary]),
            workplace=_workplace(item),
            description=description,
            pay=_pay(item.get("compensation")),
            pay_text=pay_lines(description),
            department=clean(item.get("department")) or clean(item.get("team")) or None,
            posted_on=iso_day(item.get("publishedAt")),
        )


def _workplace(item: dict[str, Any]) -> str | None:
    kind = item.get("workplaceType")
    if isinstance(kind, str) and kind.lower() in WORKPLACES:
        return kind.lower()
    # Older postings set only isRemote. It's also true on hybrid postings, so
    # it's read only when workplaceType is missing.
    return "remote" if kind is None and item.get("isRemote") is True else None


def _pay(compensation: Any) -> tuple[Pay, ...]:
    if not isinstance(compensation, dict):
        return ()
    found: dict[Pay, None] = {}  # ordered and without repeats
    for tier in items(compensation.get("compensationTiers")):
        if not isinstance(tier, dict):
            continue
        components = [c for c in items(tier.get("components")) if isinstance(c, dict)]
        text = " ".join(clean(tier.get(key)) for key in ("title", "tierSummary"))
        says_ote = bool(_OTE.search(text))
        # The tier's title, such as "San Francisco" or "All other US", lets the
        # pay rules pick the tier for the user's location.
        label = clean(tier.get("title"))
        for salary in _of_type(components, "Salary"):
            base = _component_pay(salary, ote=says_ote)
            if base is None:
                continue
            found.setdefault(replace(base, label=label), None)
            for commission in _of_type(components, "Commission"):
                total = _with_commission(base, commission)
                if total:
                    found.setdefault(replace(total, label=label), None)
    return tuple(found)


def _of_type(components: list[dict[str, Any]], kind: str) -> list[dict[str, Any]]:
    return [c for c in components if c.get("compensationType") == kind]


def _component_pay(component: dict[str, Any], *, ote: bool = False) -> Pay | None:
    period = _PERIODS.get(component.get("interval"))
    if period is None:
        return None
    return make_pay(
        component.get("minValue"),
        component.get("maxValue"),
        component.get("currencyCode"),
        period,
        ote=ote,
    )


def _with_commission(base: Pay, commission: dict[str, Any]) -> Pay | None:
    """Base plus posted commission, when both are in the same currency and period."""
    if base.ote:
        return None  # already on-target earnings
    extra = _component_pay(commission)
    if extra is None or (extra.currency, extra.period) != (base.currency, base.period):
        return None
    return make_pay(
        base.min + extra.min, base.max + extra.max, base.currency, base.period, ote=True
    )


register(Ashby())
