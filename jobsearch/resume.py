"""Turning a resume in Markdown into a one-page PDF.

The Markdown subset is what a resume needs: headings, paragraphs, bullets (one
level of nesting), bold, italic, links and horizontal rules. The HTML uses the
print stylesheet in `templates/resume/`: one column, real text and standard
fonts, so applicant tracking systems read it as written.

A Chromium-based browser (Chrome, Chromium, Edge or Brave) prints the HTML to
PDF headlessly, without a header or footer. With none installed, the HTML is
left for the user to print. Page counting reads the PDF with the standard
library only.
"""

from __future__ import annotations

import hashlib
import html
import os
import re
import shutil
import subprocess
import sys
import tempfile
import zlib
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

TEMPLATES = Path(__file__).resolve().parent.parent / "templates" / "resume"
PAPER = {"letter": "Letter", "a4": "A4"}


_HEADING = re.compile(r"^(#{1,4})\s+(.*?)(?:\s+#+)?\s*$")
_BULLET = re.compile(r"^(\s*)[-*+]\s+(.*)$")
_RULE = re.compile(r"^\s*(?:-\s*){3,}$|^\s*(?:\*\s*){3,}$|^\s*(?:_\s*){3,}$")
_COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)
_LINK = re.compile(r"\[([^\]]+)\]\(\s*([^)\s]+)\s*\)")
_AUTOLINK = re.compile(r"<((?:https?://|mailto:)[^>\s]+)>")
_BOTH = re.compile(r"\*\*\*(?=\S)(.+?)(?<=\S)\*\*\*|___(?=\S)(.+?)(?<=\S)___")
_BOLD = re.compile(r"\*\*(?=\S)(.+?)(?<=\S)\*\*|__(?=\S)(.+?)(?<=\S)__")
_ITALIC = re.compile(r"(?<![\w*])\*(?=\S)(.+?)(?<=\S)\*(?![\w*])|(?<!\w)_(?=\S)(.+?)(?<=\S)_(?!\w)")
_SAFE_SCHEMES = ("http://", "https://", "mailto:", "tel:")


def _link(label: str, target: str) -> str:
    if not target.lower().startswith(_SAFE_SCHEMES):
        return label  # a link anywhere else is kept as text, not as a live link
    return f'<a href="{html.escape(target, quote=True)}">{label}</a>'


def inline(text: str) -> str:
    """Escape text and render bold, italic, links and hard line breaks."""
    links: list[str] = []

    def keep(rendered: str) -> str:
        links.append(rendered)
        return f"\x00{len(links) - 1}\x00"

    # Links come out first, so emphasis markers inside a URL aren't read.
    text = _LINK.sub(lambda m: keep(_link(_emphasis(html.escape(m.group(1))), m.group(2))), text)
    text = _AUTOLINK.sub(
        lambda m: keep(_link(html.escape(m.group(1).removeprefix("mailto:")), m.group(1))), text
    )
    text = _emphasis(html.escape(text, quote=False))
    return re.sub("\x00(\\d+)\x00", lambda m: links[int(m.group(1))], text)


def _emphasis(text: str) -> str:
    # Bold and italic together first, so the tags nest properly.
    text = _BOTH.sub(lambda m: f"<strong><em>{m.group(1) or m.group(2)}</em></strong>", text)
    text = _BOLD.sub(lambda m: f"<strong>{m.group(1) or m.group(2)}</strong>", text)
    return _ITALIC.sub(lambda m: f"<em>{m.group(1) or m.group(2)}</em>", text)


def _join(lines: list[str]) -> str:
    """Lines of one paragraph, keeping hard breaks: two trailing spaces or a backslash."""
    out = []
    for index, line in enumerate(lines):
        last = index == len(lines) - 1
        hard = not last and (line.endswith("  ") or line.rstrip().endswith("\\"))
        piece = inline(line.strip().removesuffix("\\").rstrip())
        out.append(piece + ("<br>" if hard else ("" if last else " ")))
    return "".join(out)


def markdown_to_html(text: str) -> str:
    """The body HTML for a resume written in the Markdown subset."""
    lines = _COMMENT.sub("", text).splitlines()
    out: list[str] = []
    paragraph: list[str] = []
    # Indents of the open lists: none, a top-level list, or one nested inside it.
    lists: list[int] = []

    def close_paragraph() -> None:
        if paragraph:
            out.append(f"<p>{_join(paragraph)}</p>")
            paragraph.clear()

    def close_lists(keep: int = 0) -> None:
        while len(lists) > keep:
            out.append("</li></ul>")
            lists.pop()

    for line in lines:
        if not line.strip():
            close_paragraph()
            continue
        heading = _HEADING.match(line)
        bullet = _BULLET.match(line)
        if _RULE.match(line) and not paragraph:
            close_lists()
            out.append("<hr>")
        elif heading:
            close_paragraph()
            close_lists()
            level = len(heading.group(1))
            out.append(f"<h{level}>{inline(heading.group(2))}</h{level}>")
        elif bullet:
            close_paragraph()
            indent = len(bullet.group(1).expandtabs(4))
            nested = bool(lists) and indent > lists[0]
            if not lists:
                out.append("<ul>")
                lists.append(indent)
            elif nested and len(lists) == 1:
                out.append("<ul>")  # inside the open item
                lists.append(indent)
            elif not nested and len(lists) == 2:
                close_lists(1)
                out.append("</li>")
            else:
                out.append("</li>")
            out.append(f"<li>{inline(bullet.group(2).strip())}")
        elif lists and line.startswith(" ") and not paragraph:
            out[-1] += " " + inline(line.strip())  # a wrapped bullet continues
        else:
            close_lists()
            paragraph.append(line)
    close_paragraph()
    close_lists()
    return "\n".join(out) + "\n"


def _title(text: str) -> str:
    for line in _COMMENT.sub("", text).splitlines():
        match = _HEADING.match(line)
        if match and len(match.group(1)) == 1:
            return re.sub(r"[*_\[\]]|\(.*?\)", "", match.group(2)).strip()
    return "Resume"


def render_html(text: str, *, css: str | None = None, paper: str = "letter") -> str:
    """A complete HTML page: the template, the print stylesheet and the resume."""
    template = (TEMPLATES / "resume.html").read_text(encoding="utf-8")
    style = css if css is not None else (TEMPLATES / "resume.css").read_text(encoding="utf-8")
    style = style.replace("{{paper}}", PAPER[paper])
    return (
        template.replace("{{title}}", html.escape(_title(text)))
        .replace("{{style}}", style)
        .replace("{{body}}", markdown_to_html(text))
    )


BROWSER_ENV = "JOBSEARCH_BROWSER"

_MAC_APPS = (
    "Google Chrome.app/Contents/MacOS/Google Chrome",
    "Chromium.app/Contents/MacOS/Chromium",
    "Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
    "Brave Browser.app/Contents/MacOS/Brave Browser",
)
_LINUX_COMMANDS = (
    "google-chrome",
    "google-chrome-stable",
    "chromium",
    "chromium-browser",
    "microsoft-edge",
    "microsoft-edge-stable",
    "brave-browser",
    "brave",
)
_LINUX_PATHS = ("/snap/bin/chromium", "/usr/bin/chromium", "/opt/google/chrome/chrome")
_WINDOWS_APPS = (
    r"Google\Chrome\Application\chrome.exe",
    r"Microsoft\Edge\Application\msedge.exe",
    r"BraveSoftware\Brave-Browser\Application\brave.exe",
    r"Chromium\Application\chrome.exe",
)
_WINDOWS_ROOTS = ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA")


def browser_candidates(
    platform: str, environ: Mapping[str, str], which: Callable[[str], str | None]
) -> list[str]:
    """Places to look for a browser, in order of preference."""
    found: list[str] = []
    override = environ.get(BROWSER_ENV)
    if override:
        found.append(override)
    if platform == "darwin":
        home = environ.get("HOME", "")
        for folder in ("/Applications", f"{home}/Applications" if home else None):
            if folder:
                found += [f"{folder}/{app}" for app in _MAC_APPS]
    elif platform.startswith("win"):
        for root in _WINDOWS_ROOTS:
            if environ.get(root):
                found += [f"{environ[root]}\\{app}" for app in _WINDOWS_APPS]
        found += [p for name in ("chrome", "msedge", "brave") if (p := which(name))]
    else:
        found += [p for name in _LINUX_COMMANDS if (p := which(name))]
        found += list(_LINUX_PATHS)
    return list(dict.fromkeys(found))


def find_browser(
    platform: str = sys.platform,
    environ: Mapping[str, str] | None = None,
    which: Callable[[str], str | None] = shutil.which,
    exists: Callable[[str], bool] = os.path.isfile,
) -> str | None:
    """The first Chromium-based browser installed, or None."""
    environ = os.environ if environ is None else environ
    for path in browser_candidates(platform, environ, which):
        if exists(path):
            return path
    return None


class PrintError(Exception):
    pass


def print_command(browser: str, html_path: Path, pdf_path: Path, profile_dir: str) -> list[str]:
    return [
        browser,
        "--headless=new",
        "--disable-gpu",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-extensions",
        f"--user-data-dir={profile_dir}",
        # Newer browsers read the first flag; older ones the second. Both are
        # ignored where unknown.
        "--no-pdf-header-footer",
        "--print-to-pdf-no-header",
        f"--print-to-pdf={pdf_path}",
        html_path.resolve().as_uri(),
    ]


def print_pdf(
    browser: str,
    html_path: Path,
    pdf_path: Path,
    run: Callable[..., subprocess.CompletedProcess] | None = None,
    timeout: float = 90,
) -> None:
    """Print a page to PDF headlessly, in a throwaway browser profile."""
    run = run or subprocess.run
    pdf_path = pdf_path.resolve()
    pdf_path.unlink(missing_ok=True)
    with tempfile.TemporaryDirectory(prefix="jobsearch-browser-") as profile:
        try:
            result = run(
                print_command(browser, html_path, pdf_path, profile),
                capture_output=True,
                text=True,
                timeout=timeout,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as error:
            raise PrintError(f"{browser} couldn't print the page: {error}") from None
    if not pdf_path.is_file() or pdf_path.stat().st_size == 0:
        detail = (result.stderr or "").strip().splitlines()[-3:]
        raise PrintError(
            f"{browser} exited with {result.returncode} and wrote no PDF. " + " ".join(detail)
        )


def version(text: str) -> str:
    """A short name for a base resume's content, such as `base-1a2b3c4d`.

    Applications record it as `resume`, so outcomes can be compared by the
    resume they were tailored from. Each application's tailored copy differs,
    so its own hash would put every application in a group of one. Comments
    and whitespace at line ends don't count, so the version changes only when
    the resume does.
    """
    lines = [line.rstrip() for line in _COMMENT.sub("", text).splitlines()]
    content = "\n".join(lines).strip("\n")
    return "base-" + hashlib.sha256(content.encode("utf-8")).hexdigest()[:8]


_PAGE = re.compile(rb"/Type\s*/Page(?![A-Za-z])")
_STREAM = re.compile(rb"<<(?:(?!>>\s*stream).)*?/Type\s*/ObjStm.*?>>\s*stream\r?\n", re.DOTALL)


def count_pages(data: bytes) -> int:
    """Pages in a PDF: its `/Type /Page` objects.

    PDFs that pack objects into compressed object streams hide those entries,
    so object streams are inflated and counted too.
    """
    count = len(_PAGE.findall(data))
    for match in _STREAM.finditer(data):
        end = data.find(b"endstream", match.end())
        if end == -1:
            continue
        try:
            inflated = zlib.decompressobj().decompress(data[match.end() : end])
        except zlib.error:
            continue
        count += len(_PAGE.findall(inflated))
    return count


@dataclass
class Rendered:
    html: str
    pdf: str | None
    pages: int | None
    browser: str | None
    message: str

    @property
    def warning(self) -> str | None:
        if self.pages and self.pages > 1:
            return (
                f"The resume is {self.pages} pages. It should fit on one: cut the oldest "
                "or least relevant bullets and render again."
            )
        return None

    def to_dict(self) -> dict:
        return {
            "html": self.html,
            "pdf": self.pdf,
            "pages": self.pages,
            "browser": self.browser,
            "message": self.message,
            "warning": self.warning,
        }


def render(
    source: Path,
    out: Path,
    *,
    css: str | None = None,
    paper: str = "letter",
    browser: str | None = None,
    run: Callable[..., subprocess.CompletedProcess] | None = None,
) -> Rendered:
    """Write the HTML next to the PDF, then print it if a browser was found."""
    text = source.read_text(encoding="utf-8")
    html_path = out.with_suffix(".html")
    out.parent.mkdir(parents=True, exist_ok=True)
    html_path.write_text(render_html(text, css=css, paper=paper), encoding="utf-8")
    if browser is None:
        return Rendered(
            str(html_path),
            None,
            None,
            None,
            "No Chrome, Chromium, Edge or Brave was found, so no PDF was made. Open "
            f"{html_path} in a browser and print it to PDF with headers and footers off, "
            f"or set {BROWSER_ENV} to a Chromium-based browser and run this again.",
        )
    print_pdf(browser, html_path, out, run=run)
    pages = count_pages(out.read_bytes())
    noun = "page" if pages == 1 else "pages"
    return Rendered(str(html_path), str(out), pages, browser, f"Wrote {out} ({pages} {noun}).")
