"""A posting's application questions, read from its job board where the board lists them.

What each board exposes publicly, without an API key:

- Greenhouse: `GET /v1/boards/<token>/jobs/<id>?questions=true` returns the
  whole form: custom questions, location questions, EEOC compliance questions
  and demographic questions, each with its label, required flag, field types and
  options. It also returns the posting text.
  https://docs.greenhouse.io/job-board.html
- Lever: the postings API returns the posting but not its form. Its docs list
  "expose custom questions built into your job postings" among what it doesn't
  do. https://github.com/lever/postings-api
- Ashby: the public job posting API returns postings and pay, with no form
  fields. https://developers.ashbyhq.com/docs/public-job-posting-api

For Lever and Ashby, `fetch()` says so and gives the application link, rather
than guessing at the questions.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import parse_qs, quote, urlsplit

from jobsearch.boards import ADAPTERS
from jobsearch.boards.base import Job, JsonClient
from jobsearch.boards.lever import EU_PREFIX, split_token
from jobsearch.boards.text import clean, escaped_html_to_text, items
from jobsearch.http import FetchError, NotFound

# The boards whose postings this module reads.
BOARDS = ("greenhouse", "lever", "ashby")
NOT_EXPOSED = {
    "lever": (
        "Lever's public postings API doesn't expose a posting's application questions "
        "(its documentation says so), so none were read."
    ),
    "ashby": (
        "Ashby's public job posting API doesn't include application questions, so none were read."
    ),
}

# Greenhouse field types, as plain names. Hidden fields, such as a location's
# latitude, aren't questions.
_GREENHOUSE_TYPES = {
    "input_text": "text",
    "textarea": "long_text",
    "input_file": "file",
    "multi_value_single_select": "single_select",
    "multi_value_multi_select": "multi_select",
}
_HIDDEN = "input_hidden"


@dataclass(frozen=True)
class Question:
    label: str
    required: bool
    type: str  # text, long_text, file, single_select or multi_select; "file or long_text"
    options: tuple[str, ...] = ()
    section: str = "application"
    description: str = ""


@dataclass(frozen=True)
class BoardRef:
    """Where a posting lives on a board the plugin reads."""

    board: str
    token: str
    job_id: str
    url: str


@dataclass
class Fetched:
    # "fetched", "not_exposed", "closed", "failed" or "unknown_board"
    status: str
    board: str | None
    message: str
    questions: list[Question] = field(default_factory=list)
    # The posting, when the fetch returned it, for when no copy was saved.
    job: Job | None = None
    apply_url: str | None = None


# --- Finding the posting on its board ----------------------------------------------

_GREENHOUSE_PATH = re.compile(r"^/([^/]+)/jobs/(\d+)")
_LEVER_PATH = re.compile(r"^/([^/]+)/([0-9a-fA-F-]{36})")
_ASHBY_PATH = re.compile(r"^/([^/]+)/([0-9a-fA-F-]{36})")


def board_ref(
    postings: list[dict], company_board: str | None = None, company_token: str | None = None
) -> BoardRef | None:
    """The first posting that's on a board the plugin reads.

    `postings` are rows with `source`, `external_id` and `url`, best first. Board
    postings carry `<token>:<id>` as their ID. A posting added by hand is read
    from its URL, and a `gh_jid` link on a company's own site uses the company's
    Greenhouse token.
    """
    for posting in postings:
        source, external, url = posting["source"], posting["external_id"] or "", posting["url"]
        if source in BOARDS and ":" in external:
            token, job_id = external.rsplit(":", 1)
            return BoardRef(source, token, job_id, url)
        ref = _ref_from_url(url, company_board, company_token)
        if ref:
            return ref
    return None


def _ref_from_url(url: str, company_board: str | None, company_token: str | None):
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    if host.endswith("greenhouse.io"):
        match = _GREENHOUSE_PATH.match(parts.path)
        if match:
            return BoardRef("greenhouse", match.group(1), match.group(2), url)
    if host in ("jobs.lever.co", "jobs.eu.lever.co"):
        match = _LEVER_PATH.match(parts.path)
        if match:
            prefix = EU_PREFIX if host == "jobs.eu.lever.co" else ""
            return BoardRef("lever", prefix + match.group(1), match.group(2), url)
    if host == "jobs.ashbyhq.com":
        match = _ASHBY_PATH.match(parts.path)
        if match:
            return BoardRef("ashby", match.group(1), match.group(2), url)
    job_id = parse_qs(parts.query).get("gh_jid", [None])[0]
    if job_id and job_id.isdigit() and company_board == "greenhouse" and company_token:
        return BoardRef("greenhouse", company_token, job_id, url)
    return None


def greenhouse_url(token: str, job_id: str) -> str:
    return (
        f"https://boards-api.greenhouse.io/v1/boards/{quote(token, safe='')}"
        f"/jobs/{quote(job_id, safe='')}?questions=true"
    )


def lever_url(token: str, job_id: str) -> str:
    domain, name = split_token(token)
    path = f"{quote(name, safe='')}/{quote(job_id, safe='')}"
    return f"https://api.{domain}/v0/postings/{path}?mode=json"


def apply_link(ref: BoardRef) -> str:
    """The board's hosted application form for a posting."""
    if ref.board == "lever":
        domain, name = split_token(ref.token)
        return f"https://jobs.{domain}/{name}/{ref.job_id}/apply"
    if ref.board == "ashby":
        return f"https://jobs.ashbyhq.com/{ref.token}/{ref.job_id}/application"
    return ref.url


# --- Greenhouse --------------------------------------------------------------------


def _labels(values: Any) -> list[str]:
    return [clean(v.get("label")) for v in items(values) if isinstance(v, dict) and v.get("label")]


def _from_fields(item: dict, section: str) -> Question | None:
    fields = [f for f in items(item.get("fields")) if isinstance(f, dict)]
    fields = [f for f in fields if f.get("type") != _HIDDEN]
    label = clean(item.get("label"))
    if not fields or not label:
        return None
    types = list(dict.fromkeys(_GREENHOUSE_TYPES.get(f.get("type"), f.get("type")) for f in fields))
    options = [label for f in fields for label in _labels(f.get("values"))]
    return Question(
        label=label,
        required=bool(item.get("required")),
        type=" or ".join(str(t) for t in types),
        options=tuple(dict.fromkeys(options)),
        section=section,
        description=escaped_html_to_text(item.get("description")),
    )


def parse_greenhouse(payload: Any) -> list[Question]:
    """Every question on a Greenhouse form, in the order the form shows them."""
    if not isinstance(payload, dict):
        return []
    found: list[Question] = []
    for key, section in (("questions", "application"), ("location_questions", "location")):
        for item in items(payload.get(key)):
            if isinstance(item, dict) and (question := _from_fields(item, section)):
                found.append(question)
    for block in items(payload.get("compliance")):
        if not isinstance(block, dict):
            continue
        for item in items(block.get("questions")):
            if isinstance(item, dict) and (question := _from_fields(item, "compliance")):
                found.append(question)
    demographic = payload.get("demographic_questions")
    if isinstance(demographic, dict):
        for item in items(demographic.get("questions")):
            if not isinstance(item, dict) or not clean(item.get("label")):
                continue
            options = [
                clean(o.get("label")) + (" (free text)" if o.get("free_form") else "")
                for o in items(item.get("answer_options"))
                if isinstance(o, dict) and o.get("label")
            ]
            kind = item.get("type")
            found.append(
                Question(
                    label=clean(item.get("label")),
                    required=bool(item.get("required")),
                    type=_GREENHOUSE_TYPES.get(kind, kind or "unknown"),
                    options=tuple(options),
                    section="demographic",
                    description=escaped_html_to_text(item.get("description")),
                )
            )
    return found


# --- Fetching ----------------------------------------------------------------------


def fetch(
    client: JsonClient, ref: BoardRef | None, company: str, *, need_text: bool = True
) -> Fetched:
    """The posting's questions, or why there are none. Never raises on a fetch error.

    With `need_text`, boards that don't list questions are still fetched for the
    posting text, for when no copy was saved under `postings/`.
    """
    if ref is None:
        return Fetched(
            "unknown_board",
            None,
            "This posting isn't on a job board the plugin reads (Greenhouse, Lever or Ashby), "
            "so its questions weren't read.",
        )
    name = ADAPTERS[ref.board].title
    try:
        if ref.board == "greenhouse":
            payload = client.get_json(greenhouse_url(ref.token, ref.job_id))
            questions = parse_greenhouse(payload)
            jobs = ADAPTERS["greenhouse"].parse({"jobs": [payload]}, ref.token, company)
            message = f"Read {len(questions)} questions from the Greenhouse job board API."
            return Fetched(
                "fetched", ref.board, message, questions, jobs[0] if jobs else None, ref.url
            )
        job = None
        if need_text:
            job = _posting(client, ref, company)
        return Fetched("not_exposed", ref.board, NOT_EXPOSED[ref.board], [], job, apply_link(ref))
    except NotFound:
        return Fetched(
            "closed",
            ref.board,
            f"{name} no longer lists this posting (404), so it has likely closed.",
            apply_url=apply_link(ref),
        )
    except (FetchError, ValueError) as error:
        return Fetched(
            "failed",
            ref.board,
            f"Couldn't read the posting from {name}: {error}. Run prepare again later.",
            apply_url=apply_link(ref),
        )


def _posting(client: JsonClient, ref: BoardRef, company: str) -> Job | None:
    if ref.board == "lever":
        payload = client.get_json(lever_url(ref.token, ref.job_id))
        jobs = ADAPTERS["lever"].parse([payload], ref.token, company)
    else:
        payload = client.get_json(ADAPTERS["ashby"].api_url(ref.token))
        jobs = ADAPTERS["ashby"].parse(payload, ref.token, company)
    wanted = f"{ref.token}:{ref.job_id}"
    return next((job for job in jobs if job.external_id == wanted), None)


# --- Writing questions.md ------------------------------------------------------------

SECTION_TITLES = {
    "application": "Application",
    "location": "Location",
    "compliance": "Compliance (EEOC, voluntary unless marked required)",
    "demographic": "Demographic (voluntary unless marked required)",
}
TYPE_NAMES = {
    "text": "short text",
    "long_text": "long text",
    "file": "file upload",
    "single_select": "pick one",
    "multi_select": "pick any",
}


def _type_name(kind: str) -> str:
    return " or ".join(TYPE_NAMES.get(part, part) for part in kind.split(" or "))


def render(fetched: Fetched, *, heading: str, link: str, today: str) -> str:
    """questions.md: each question's label, required flag, type and options."""
    lines = ["# Application questions", "", heading, ""]
    if fetched.status != "fetched":
        lines.append(fetched.message)
        target = fetched.apply_url or link
        lines += [
            "",
            "Open the application form and copy its questions here before answering them:",
            f"<{target}>",
            "",
        ]
        return "\n".join(lines)
    required = sum(q.required for q in fetched.questions)
    lines += [
        f"Source: {ADAPTERS[fetched.board].title} job board API, read {today}.",
        f"Link: <{link}>",
        "",
        f"{len(fetched.questions)} questions, {required} required.",
    ]
    section = None
    for number, question in enumerate(fetched.questions, start=1):
        if question.section != section:
            section = question.section
            lines += ["", f"## {SECTION_TITLES.get(section, section.title())}"]
        lines += [
            "",
            f"### {number}. {question.label}",
            "",
            f"- Required: {'yes' if question.required else 'no'}",
            f"- Type: {_type_name(question.type)}",
        ]
        if question.description:
            lines.append(f"- Note: {' '.join(question.description.split())}")
        if question.options:
            lines.append("- Options:")
            lines += [f"  - {option}" for option in question.options]
    return "\n".join(lines) + "\n"


def to_dicts(questions: list[Question]) -> list[dict]:
    return [
        {
            "label": q.label,
            "required": q.required,
            "type": q.type,
            "options": list(q.options),
            "section": q.section,
            "description": q.description,
        }
        for q in questions
    ]
