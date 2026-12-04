"""Commands for applying: profile context, preparing an application, the numeric
claim check and rendering a resume to PDF.

The apply skill and the writing agents call these. Judgment, such as tailoring
and tracing non-numeric claims, stays with Claude.
"""

from __future__ import annotations

import argparse
from pathlib import Path

from jobsearch import claims, location, prefs, profile, resume, tracker
from jobsearch.commands.common import CommandError, emit, http_client, open_tracker
from jobsearch.prepare import prepare
from jobsearch.workspace import WorkspaceError
from jobsearch.workspace import find as find_workspace


def cmd_context(args: argparse.Namespace) -> int:
    ws = find_workspace()
    built = profile.context(ws.profile_dir, args.kind, args.company)
    emit(built.to_dict(), args.json, built.to_text().rstrip("\n"))
    return 0


def cmd_prepare(args: argparse.Namespace) -> int:
    ws = find_workspace()
    clock = tracker.Clock()
    with open_tracker(ws) as conn:
        done = prepare(
            conn,
            ws.root,
            args.application,
            http_client(ws, refresh=args.refresh),
            today=clock.today,
            refresh=args.refresh,
        )
    lines = [f"Application {done.application_id}: {done.title} at {done.company}"]
    lines.append(f"Folder: {done.folder}/")
    lines += [f"  {name}: {state}" for name, state in done.files.items()]
    if done.questions and done.questions.questions:
        required = sum(q.required for q in done.questions.questions)
        lines.append(f"Questions: {len(done.questions.questions)}, {required} required.")
    lines += done.notes
    emit(done.to_dict(), args.json, "\n".join(lines))
    return 0


def cmd_check_claims(args: argparse.Namespace) -> int:
    ws = find_workspace()
    draft = Path(args.draft)
    try:
        text = draft.read_text(encoding="utf-8")
    except FileNotFoundError:
        raise CommandError(f"{draft} doesn't exist") from None
    extra = [Path(p) for p in args.posting]
    for path in extra:
        if not path.is_file():
            raise CommandError(f"{path} doesn't exist")
    facts, missing = claims.load_facts(ws.profile_dir, extra)
    report = claims.check(text, facts, draft=str(draft), kind=args.kind)
    report.missing = missing
    emit(report.to_dict(), args.json, _claims_text(report))
    return 0


def _claims_text(report: claims.Report) -> str:
    lines = [
        f"{report.draft}: {report.checked} numbers, {len(report.traced)} traced, "
        f"{len(report.untraced)} untraced."
    ]
    for item in report.untraced:
        closest = ", ".join(f"{c['text']} ({c['file']}:{c['line']})" for c in item["closest"])
        lines.append(f"  line {item['line']}: {item['text']} in {item['context']!r}")
        lines.append(f"    closest: {closest or 'none'}")
    if report.missing:
        lines.append("Missing profile files: " + ", ".join(report.missing))
    return "\n".join(lines)


def _default_paper() -> str:
    """Letter in the US and Canada, A4 elsewhere, from the workspace's country."""
    try:
        ws = find_workspace()
        country = prefs.load(ws.prefs_path).location.country
    except (WorkspaceError, prefs.PrefsError):
        return "letter"
    return "letter" if location.country_code(country) in ("US", "CA") else "a4"


def _workspace_css() -> Path | None:
    """The workspace's own stylesheet, `profile/resume.css`, when it has one."""
    try:
        path = find_workspace().profile_dir / "resume.css"
    except WorkspaceError:
        return None
    return path if path.is_file() else None


def cmd_render_resume(args: argparse.Namespace) -> int:
    source = Path(args.resume)
    if not source.is_file():
        raise CommandError(f"{source} doesn't exist")
    out = Path(args.out)
    if out.suffix.lower() != ".pdf":
        raise CommandError("--out must be a .pdf file")
    css_path = Path(args.css) if args.css else _workspace_css()
    css = None
    if css_path:
        try:
            css = css_path.read_text(encoding="utf-8")
        except FileNotFoundError:
            raise CommandError(f"{css_path} doesn't exist") from None
        # The page is printed from a file: URL, so markup slipped in after the
        # stylesheet could pull other local files into the PDF.
        if "</style" in css.lower():
            raise CommandError(f"{css_path} contains </style, which a stylesheet never needs")
    try:
        done = resume.render(
            source,
            out,
            css=css,
            paper=args.paper or _default_paper(),
            browser=resume.find_browser(),
        )
    except resume.PrintError as error:
        html_path = out.with_suffix(".html")
        raise CommandError(
            f"{error} The HTML is at {html_path}; open it in a browser and print it to PDF."
        ) from None
    text = done.message + (f"\nWarning: {done.warning}" if done.warning else "")
    emit(done.to_dict(), args.json, text)
    return 0


def cmd_resume_version(args: argparse.Namespace) -> int:
    source = Path(args.resume) if args.resume else find_workspace().profile_dir / "resume.md"
    try:
        text = source.read_text(encoding="utf-8")
    except FileNotFoundError:
        raise CommandError(f"{source} doesn't exist") from None
    name = resume.version(text)
    emit({"resume": name, "source": str(source)}, args.json, name)
    return 0


def register(command) -> None:
    p = command(
        "context",
        cmd_context,
        "Assemble the profile and the rules that apply for one kind of writing",
    )
    p.add_argument("--for", dest="kind", required=True, choices=profile.KINDS)
    p.add_argument("--company", help="the employer, so rules scoped to it apply")

    p = command(
        "prepare",
        cmd_prepare,
        "Create an application's folder with the posting and its application questions",
    )
    p.add_argument("application", type=int, help="the application ID")
    p.add_argument("--refresh", action="store_true", help="fetch again and rewrite both files")

    p = command(
        "check-claims",
        cmd_check_claims,
        "Check that every number in a draft traces to the profile",
    )
    p.add_argument("draft", help="the draft file")
    p.add_argument("--for", dest="kind", choices=profile.KINDS, help="the kind of writing")
    p.add_argument(
        "--posting",
        action="append",
        default=[],
        metavar="FILE",
        help="also trace numbers to this file, such as the posting an answer cites",
    )

    p = command("render-resume", cmd_render_resume, "Render a resume in Markdown to a PDF")
    p.add_argument("resume", help="the resume in Markdown")
    p.add_argument("--out", required=True, help="the PDF to write; the HTML goes next to it")
    p.add_argument("--paper", choices=tuple(resume.PAPER), help="default: from your country")
    p.add_argument(
        "--css",
        help="a stylesheet to use instead of the plugin's (default: profile/resume.css, if any)",
    )

    p = command(
        "resume-version",
        cmd_resume_version,
        "Name the base resume's version, to record with each application as resume=<version>",
    )
    p.add_argument("resume", nargs="?", help="the base resume (default: profile/resume.md)")
