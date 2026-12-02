"""Commands that start from a link someone pasted, such as a LinkedIn job.

`from-link` never requests LinkedIn. It reads the link's text and fetches the
company's own job board instead. See `jobsearch.linkedin`.
"""

from __future__ import annotations

import argparse
from typing import Any

from jobsearch import linkedin, tracker
from jobsearch.boards import ADAPTERS
from jobsearch.commands.common import emit, http_client, open_tracker, seed_companies
from jobsearch.workspace import find as find_workspace


def _candidate(candidate: linkedin.Candidate) -> dict[str, Any]:
    job = candidate.job
    return {
        "title": job.title,
        "url": job.url,
        "locations": list(job.locations),
        "score": round(candidate.score, 2),
        "exact": candidate.exact,
    }


def cmd_from_link(args: argparse.Namespace) -> int:
    link = linkedin.parse_link(args.url)
    ws = find_workspace()
    client = http_client(ws)

    def fetch(company: linkedin.Company, keep, title: str):
        adapter = ADAPTERS[company.board]
        return adapter.fetch(client, company.token, company.name, keep, queries=[title])

    with open_tracker(ws) as conn:
        tracked = tracker.board_companies(conn)
    result = linkedin.resolve(
        link,
        company=args.company,
        title=args.title,
        tracked=tracked,
        seed=seed_companies(),
        fetch=fetch,
    )
    recorded = None
    if result.match:
        with open_tracker(ws) as conn:
            recorded = linkedin.record(conn, ws.root, link, result.match.job, tracker.Clock())

    data: dict[str, Any] = {
        "status": result.status,
        "linkedin": {
            "job_id": link.job_id,
            "url": link.url,
            "title_guess": link.title_guess,
            "company_guess": link.company_guess,
        },
        "company": result.company,
        "title": result.title,
        "guessed": list(result.guessed),
        "board": result.board.board if result.board else None,
        "token": result.board.token if result.board else None,
        "listed": result.listed,
        "confidence": result.confidence,
        "candidates": [_candidate(c) for c in result.candidates],
        "message": result.message,
    }
    if recorded:
        data.update(
            role_id=recorded.role_id,
            new_role=recorded.new_role,
            posting_id=recorded.board_posting_id,
            linkedin_posting_id=recorded.linkedin_posting_id,
            url=result.match.job.url,
            description_path=recorded.description_path,
        )
    emit(data, args.json, _text(result, recorded))
    return 0


def _text(result: linkedin.Resolution, recorded: linkedin.Recorded | None) -> str:
    link = result.link
    lines = [f"LinkedIn job {link.job_id}. jobsearch reads the link only, never LinkedIn itself."]
    if result.guessed:
        said = [f"{name} {getattr(result, name)!r}" for name in result.guessed]
        lines.append(
            f"Guessed from the link's text: {', '.join(said)}. These are guesses; "
            "pass --company or --title to correct them."
        )
    if result.match and recorded:
        job = result.match.job
        lines.append(
            f"Found it on {result.company}'s {job.board} board ({result.confidence} confidence): "
            f"{job.title}"
        )
        lines.append(f"  {job.url}")
        state = "new role" if recorded.new_role else "already tracked"
        lines.append(f"Recorded as role {recorded.role_id} ({state}).")
        return "\n".join(lines)
    if result.message:
        lines.append(result.message)
    for candidate in result.candidates:
        places = "; ".join(candidate.job.locations)
        where = f" ({places})" if places else ""
        lines.append(f"  {candidate.score:.2f}  {candidate.job.title}{where}")
        lines.append(f"        {candidate.job.url}")
    return "\n".join(lines)


def register(command) -> None:
    p = command(
        "from-link",
        cmd_from_link,
        "Find a LinkedIn job on the company's own board and track it (never contacts LinkedIn)",
    )
    p.add_argument("url", help="a LinkedIn job link, such as linkedin.com/jobs/view/<id>")
    p.add_argument("--company", help="the company's name, if the link doesn't show it")
    p.add_argument("--title", help="the job title as posted, if the link doesn't show it")
