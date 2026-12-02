"""`jobsearch prepare`: an application's folder, with the posting and its questions.

The folder is `applications/<id>-<company>-<title>/`, recorded in
`applications.folder`. It gets:

- `posting.md`, a copy of the posting text saved under `postings/` by find,
  or the text the board returns when no copy was saved;
- `questions.md`, the board's application questions, or a note saying the
  board doesn't list them and where the form is.

Running it again keeps files that are already there, because the user or the
apply skill may have edited them. `refresh` rewrites both from the board.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from pathlib import Path

from jobsearch import questions
from jobsearch.boards.base import Job
from jobsearch.db import transaction
from jobsearch.errors import JobsearchError
from jobsearch.find import save_description, slug


class PrepareError(JobsearchError):
    pass


def folder_name(application_id: int, company: str, title: str) -> str:
    parts = [str(application_id), slug(company, 30) or "company", slug(title, 50) or "role"]
    return "-".join(parts)


@dataclass
class Prepared:
    application_id: int
    company: str
    title: str
    folder: str  # relative to the workspace
    # What happened to each file: "created", "kept", "updated" or "missing".
    files: dict[str, str] = field(default_factory=dict)
    posting_from: str | None = None  # where posting.md came from
    questions: questions.Fetched | None = None
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        data = {
            "application_id": self.application_id,
            "company": self.company,
            "title": self.title,
            "folder": self.folder,
            "files": self.files,
            "posting_from": self.posting_from,
            "notes": self.notes,
        }
        if self.questions:
            data["questions"] = {
                "status": self.questions.status,
                "board": self.questions.board,
                "message": self.questions.message,
                "apply_url": self.questions.apply_url,
                "count": len(self.questions.questions),
                "required": sum(q.required for q in self.questions.questions),
                "items": questions.to_dicts(self.questions.questions),
            }
        return data


def _application(conn: sqlite3.Connection, application_id: int) -> sqlite3.Row:
    row = conn.execute(
        "SELECT a.id, a.role_id, a.folder, r.title, c.name AS company, c.board, c.board_token"
        " FROM applications a JOIN roles r ON r.id = a.role_id"
        " JOIN companies c ON c.id = r.company_id WHERE a.id = ?",
        (application_id,),
    ).fetchone()
    if row is None:
        raise PrepareError(f"no application {application_id}")
    return row


def _postings(conn: sqlite3.Connection, role_id: int) -> list[dict]:
    # Open postings first, then the most recently seen, as the tracker's view does.
    rows = conn.execute(
        "SELECT id, source, external_id, url FROM postings WHERE role_id = ?"
        " ORDER BY closed_at IS NOT NULL, last_seen_at DESC, id DESC",
        (role_id,),
    )
    return [dict(row) for row in rows]


def _saved_posting(root: Path, postings: list[dict]) -> Path | None:
    folder = root / "postings"
    for posting in postings:
        found = sorted(folder.glob(f"{posting['id']}-*.md")) if folder.is_dir() else []
        if found:
            return found[0]
    return None


def _write(path: Path, text: str, files: dict[str, str], name: str) -> None:
    existed = path.exists()
    if existed and path.read_text(encoding="utf-8") == text:
        files[name] = "kept"
        return
    path.write_text(text, encoding="utf-8")
    files[name] = "updated" if existed else "created"


def _posting_text(root: Path, saved: Path | None, job: Job | None, posting_id: int | None):
    """The posting text and where it came from, or (None, None)."""
    if saved:
        return saved.read_text(encoding="utf-8"), str(saved.relative_to(root))
    if job and job.description.strip() and posting_id is not None:
        # Save it where find would have, so other steps find it too.
        path = save_description(root, posting_id, job)
        return path.read_text(encoding="utf-8"), f"{job.board} job board"
    return None, None


def prepare(
    conn: sqlite3.Connection,
    root: Path,
    application_id: int,
    client: questions.JsonClient,
    *,
    today: str,
    refresh: bool = False,
) -> Prepared:
    app = _application(conn, application_id)
    default = "applications/" + folder_name(app["id"], app["company"], app["title"])
    relative = app["folder"] or default
    folder = root / relative
    result = Prepared(app["id"], app["company"], app["title"], relative)
    if not folder.is_dir():
        folder.mkdir(parents=True)
        result.notes.append(f"Created {relative}/.")
    if app["folder"] != relative:
        with transaction(conn):
            conn.execute("UPDATE applications SET folder = ? WHERE id = ?", (relative, app["id"]))

    postings = _postings(conn, app["role_id"])
    link = postings[0]["url"] if postings else ""
    posting_path, questions_path = folder / "posting.md", folder / "questions.md"
    need_posting = refresh or not posting_path.exists()
    need_questions = refresh or not questions_path.exists()

    saved = _saved_posting(root, postings)
    fetched = None
    if need_questions or (need_posting and saved is None):
        ref = questions.board_ref(postings, app["board"], app["board_token"])
        fetched = questions.fetch(client, ref, app["company"], need_text=saved is None)
        result.questions = fetched

    if need_posting:
        job = fetched.job if fetched else None
        if refresh and job and job.description.strip():
            saved = None  # a refresh prefers the board's current text to an older copy
        text, source = _posting_text(root, saved, job, postings[0]["id"] if postings else None)
        if text is None:
            result.files["posting.md"] = "missing"
            result.notes.append(
                "No posting text was saved and the board didn't return it. "
                f"Paste the posting into {relative}/posting.md."
            )
        else:
            _write(posting_path, text, result.files, "posting.md")
            result.posting_from = source
    else:
        result.files["posting.md"] = "kept"

    if need_questions and fetched is not None:
        if fetched.status == "failed" and questions_path.exists():
            result.files["questions.md"] = "kept"  # a failed refresh leaves the old copy
        elif fetched.status == "failed":
            result.files["questions.md"] = "missing"
        else:
            heading = f"{app['title']} at {app['company']} (application {app['id']})"
            text = questions.render(fetched, heading=heading, link=link, today=today)
            _write(questions_path, text, result.files, "questions.md")
        result.notes.append(fetched.message)
    else:
        result.files["questions.md"] = "kept"
    return result
