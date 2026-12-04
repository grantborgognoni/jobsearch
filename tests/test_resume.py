"""Rendering a resume: Markdown to HTML, finding a browser, printing and counting pages.

No test runs a browser. Printing is checked with a fake runner that writes a PDF.
"""

from __future__ import annotations

import json
import subprocess
import zlib
from pathlib import Path

import pytest

from jobsearch import resume
from jobsearch.cli import main

FIXTURE = Path(__file__).parent / "fixtures" / "apply" / "profile" / "resume.md"


@pytest.mark.parametrize(
    ("markdown", "html"),
    [
        ("# Avery Quinn", "<h1>Avery Quinn</h1>"),
        ("## Experience ##", "<h2>Experience</h2>"),
        ("### Engineer, Globex", "<h3>Engineer, Globex</h3>"),
        ("#### Payments team", "<h4>Payments team</h4>"),
        ("### Senior C#", "<h3>Senior C#</h3>"),
        ("## F# and C# ##", "<h2>F# and C#</h2>"),
        ("Just a line.", "<p>Just a line.</p>"),
        ("Two lines\njoin into one.", "<p>Two lines join into one.</p>"),
        ("Hard  \nbreak", "<p>Hard<br>break</p>"),
        ("Hard\\\nbreak", "<p>Hard<br>break</p>"),
        ("**bold** and __bold__", "<p><strong>bold</strong> and <strong>bold</strong></p>"),
        ("*italic* and _italic_", "<p><em>italic</em> and <em>italic</em></p>"),
        ("***both***", "<p><strong><em>both</em></strong></p>"),
        ("snake_case_name stays", "<p>snake_case_name stays</p>"),
        ("2 * 3 * 4", "<p>2 * 3 * 4</p>"),
        ("a < b & c", "<p>a &lt; b &amp; c</p>"),
        (
            "[site](https://example.com/a_b_c)",
            '<p><a href="https://example.com/a_b_c">site</a></p>',
        ),
        (
            "[**bold link**](https://example.com)",
            '<p><a href="https://example.com"><strong>bold link</strong></a></p>',
        ),
        (
            "<mailto:avery@example.com>",
            '<p><a href="mailto:avery@example.com">avery@example.com</a></p>',
        ),
        ("[bad](javascript:alert(1))", "<p>bad)</p>"),
        (
            '[q](https://example.com/?a="x")',
            '<p><a href="https://example.com/?a=&quot;x&quot;">q</a></p>',
        ),
        ("---", "<hr>"),
        ("<!-- a note -->Kept", "<p>Kept</p>"),
        ("<script>x</script>", "<p>&lt;script&gt;x&lt;/script&gt;</p>"),
    ],
)
def test_inline_and_blocks(markdown, html):
    assert resume.markdown_to_html(markdown).strip() == html


def test_bullets_and_one_level_of_nesting():
    markdown = "- one\n- two\n  - two a\n  - two b\n- three\n  wrapped\n"
    assert resume.markdown_to_html(markdown).split("\n")[:-1] == [
        "<ul>",
        "<li>one",
        "</li>",
        "<li>two",
        "<ul>",
        "<li>two a",
        "</li>",
        "<li>two b",
        "</li></ul>",
        "</li>",
        "<li>three wrapped",
        "</li></ul>",
    ]


def test_deeper_nesting_joins_the_inner_list():
    html = resume.markdown_to_html("- a\n  - b\n    - c\n- d\n")
    assert html.count("<ul>") == 2
    assert html.count("</ul>") == 2
    assert "<li>c" in html


def test_lists_end_at_headings_paragraphs_and_rules():
    html = resume.markdown_to_html("- a\n## B\n- c\n\nText\n- d\n---\n")
    assert html.count("<ul>") == html.count("</ul>") == 3
    assert html.index("</ul>") < html.index("<h2>")
    assert html.rstrip().endswith("<hr>")


def test_asterisk_bullets_and_plus_bullets():
    assert resume.markdown_to_html("* a\n+ b\n").count("<li>") == 2


def test_a_whole_resume():
    html = resume.markdown_to_html(FIXTURE.read_text())
    assert "99,999" not in html  # comments are dropped
    assert html.startswith("<h1>Riley Park</h1>")
    assert '<a href="https://github.com/riley-example">github.com/riley-example</a>' in html
    assert html.count("<h3>") == 4
    assert html.count("<ul>") == html.count("</ul>") == 2


def test_render_html_fills_the_template():
    page = resume.render_html(FIXTURE.read_text(), paper="a4")
    assert "<title>Riley Park</title>" in page
    assert "size: A4;" in page
    assert "{{" not in page
    assert page.startswith("<!doctype html>")
    custom = resume.render_html("# A", css="body { color: red; }")
    assert "color: red" in custom
    assert "size:" not in custom


def test_the_stylesheet_is_ats_friendly():
    css = (resume.TEMPLATES / "resume.css").read_text()
    # One column of real text: no grids, floats, columns or generated content.
    for word in ("grid", "float", "column-count", "content:", "position: absolute"):
        assert word not in css
    assert "@page" in css


def no_which(name):
    return None


def test_mac_prefers_chrome_and_checks_user_applications():
    found = resume.browser_candidates("darwin", {"HOME": "/Users/avery"}, no_which)
    assert found[0] == "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
    assert "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser" in found
    assert "/Users/avery/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge" in found


def test_linux_uses_path_then_known_locations():
    which = {"chromium": "/usr/bin/chromium", "brave-browser": "/usr/bin/brave-browser"}.get
    found = resume.browser_candidates("linux", {}, which)
    assert found[:2] == ["/usr/bin/chromium", "/usr/bin/brave-browser"]
    assert "/snap/bin/chromium" in found
    assert found.count("/usr/bin/chromium") == 1


def test_windows_looks_in_program_folders():
    env = {"PROGRAMFILES": r"C:\Program Files", "LOCALAPPDATA": r"C:\Users\a\AppData\Local"}
    found = resume.browser_candidates("win32", env, {"msedge": r"C:\Edge\msedge.exe"}.get)
    assert found[0] == r"C:\Program Files\Google\Chrome\Application\chrome.exe"
    assert r"C:\Users\a\AppData\Local\BraveSoftware\Brave-Browser\Application\brave.exe" in found
    assert found[-1] == r"C:\Edge\msedge.exe"


def test_the_environment_variable_wins():
    found = resume.browser_candidates("linux", {resume.BROWSER_ENV: "/opt/x/chrome"}, no_which)
    assert found[0] == "/opt/x/chrome"


def test_find_browser_returns_the_first_that_exists():
    present = {"/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"}
    found = resume.find_browser("darwin", {}, no_which, exists=present.__contains__)
    assert found == "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"
    assert resume.find_browser("darwin", {}, no_which, exists=lambda p: False) is None


def pdf(pages: int, *, packed: bool = False) -> bytes:
    """A small PDF with `pages` page objects, optionally in a compressed object stream."""
    kids = " ".join(f"{3 + i} 0 R" for i in range(pages))
    objects = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        f"<< /Type /Pages /Kids [{kids}] /Count {pages} >>",
    ]
    page_objects = ["<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] >>" for _ in range(pages)]
    body = b"%PDF-1.5\n"
    for number, text in enumerate(objects, start=1):
        body += f"{number} 0 obj\n{text}\nendobj\n".encode()
    if packed:
        stream = zlib.compress("\n".join(page_objects).encode())
        body += (
            f"{3 + pages} 0 obj\n<< /Type /ObjStm /N {pages} /First 0 /Filter /FlateDecode "
            f"/Length {len(stream)} >>\nstream\n".encode()
            + stream
            + b"\nendstream\nendobj\n"
        )
    else:
        for index, text in enumerate(page_objects):
            body += f"{3 + index} 0 obj\n{text}\nendobj\n".encode()
    return body + b"trailer\n<< /Root 1 0 R >>\n%%EOF\n"


@pytest.mark.parametrize("pages", [1, 2, 5])
def test_count_pages(pages):
    assert resume.count_pages(pdf(pages)) == pages


@pytest.mark.parametrize("pages", [1, 3])
def test_count_pages_in_compressed_object_streams(pages):
    data = pdf(pages, packed=True)
    assert b"/Type /Page " not in data
    assert resume.count_pages(data) == pages


def test_count_pages_ignores_the_pages_tree_and_spacing():
    assert resume.count_pages(b"<</Type/Pages/Count 2>> <</Type/Page>> <</Type /Page/X 1>>") == 2


def test_count_pages_survives_a_broken_stream():
    data = b"<< /Type /ObjStm /Filter /FlateDecode >>\nstream\nnot zlib\nendstream\n"
    assert resume.count_pages(data + b"<< /Type /Page >>") == 1


class FakeBrowser:
    """Stands in for subprocess.run: writes a PDF where the command says to."""

    def __init__(self, pages=1, returncode=0, write=True):
        self.pages, self.returncode, self.write = pages, returncode, write
        self.commands = []

    def __call__(self, command, **kwargs):
        self.commands.append(command)
        assert kwargs["timeout"] > 0
        if self.write:
            target = next(a for a in command if a.startswith("--print-to-pdf="))
            Path(target.split("=", 1)[1]).write_bytes(pdf(self.pages))
        return subprocess.CompletedProcess(command, self.returncode, "", "crashed\nbadly")


def test_print_command_is_headless_without_header_or_footer(tmp_path):
    command = resume.print_command("chrome", tmp_path / "r.html", tmp_path / "r.pdf", "/tmp/p")
    assert command[0] == "chrome"
    assert "--headless=new" in command
    assert "--no-pdf-header-footer" in command
    assert "--user-data-dir=/tmp/p" in command
    assert f"--print-to-pdf={tmp_path / 'r.pdf'}" in command
    assert command[-1].startswith("file://")


def test_render_prints_and_counts_pages(tmp_path):
    source = tmp_path / "resume.md"
    source.write_text(FIXTURE.read_text())
    fake = FakeBrowser(pages=1)
    done = resume.render(source, tmp_path / "out" / "resume.pdf", browser="chrome", run=fake)
    assert done.pages == 1
    assert done.warning is None
    assert Path(done.html).read_text().startswith("<!doctype html>")
    assert done.html.endswith("resume.html")
    assert "(1 page)" in done.message
    assert fake.commands[0][-1] == (tmp_path / "out" / "resume.html").as_uri()


def test_render_warns_past_one_page(tmp_path):
    source = tmp_path / "resume.md"
    source.write_text("# A\n")
    done = resume.render(source, tmp_path / "r.pdf", browser="chrome", run=FakeBrowser(pages=2))
    assert done.pages == 2
    assert "2 pages" in done.warning


def test_render_without_a_browser_leaves_the_html(tmp_path):
    source = tmp_path / "resume.md"
    source.write_text("# A\n")
    done = resume.render(source, tmp_path / "r.pdf", browser=None)
    assert done.pdf is None and done.pages is None
    assert (tmp_path / "r.html").is_file()
    assert not (tmp_path / "r.pdf").exists()
    assert "print it to PDF" in done.message


def test_a_browser_that_writes_nothing_is_an_error(tmp_path):
    source = tmp_path / "resume.md"
    source.write_text("# A\n")
    with pytest.raises(resume.PrintError, match=r"exited with 1 and wrote no PDF\. crashed badly"):
        resume.render(
            source, tmp_path / "r.pdf", browser="chrome", run=FakeBrowser(returncode=1, write=False)
        )


def test_a_browser_that_cannot_start_is_an_error(tmp_path):
    def broken(command, **kwargs):
        raise FileNotFoundError(command[0])

    with pytest.raises(resume.PrintError, match="couldn't print"):
        resume.print_pdf("nope", tmp_path / "r.html", tmp_path / "r.pdf", run=broken)


def test_command_without_a_browser(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("JOBSEARCH_WORKSPACE", raising=False)
    monkeypatch.setattr(resume, "find_browser", lambda: None)
    (tmp_path / "resume.md").write_text("# Avery Quinn\n")
    assert main(["render-resume", "resume.md", "--out", "out/resume.pdf", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["pdf"] is None
    assert data["html"] == "out/resume.html"
    # Outside a workspace, the paper is Letter.
    assert "size: Letter;" in (tmp_path / "out" / "resume.html").read_text()


def test_command_prints_with_a_browser(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(resume, "find_browser", lambda: "chrome")
    fake = FakeBrowser(pages=2)
    monkeypatch.setattr(resume.subprocess, "run", fake)
    (tmp_path / "resume.md").write_text("# Avery Quinn\n")
    assert main(["render-resume", "resume.md", "--out", "r.pdf", "--paper", "a4"]) == 0
    out = capsys.readouterr().out
    assert "(2 pages)" in out
    assert "Warning: The resume is 2 pages" in out
    assert "size: A4;" in (tmp_path / "r.html").read_text()


def test_command_paper_follows_the_workspace_country(workspace, monkeypatch, capsys):
    text = workspace.prefs_path.read_text().replace('country = "US"', 'country = "Germany"')
    workspace.prefs_path.write_text(text)
    monkeypatch.setattr(resume, "find_browser", lambda: None)
    (workspace.root / "resume.md").write_text("# A\n")
    assert main(["render-resume", "resume.md", "--out", "r.pdf"]) == 0
    assert "size: A4;" in (workspace.root / "r.html").read_text()


def test_command_reports_a_failed_print(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(resume, "find_browser", lambda: "chrome")
    monkeypatch.setattr(resume.subprocess, "run", FakeBrowser(returncode=1, write=False))
    (tmp_path / "resume.md").write_text("# A\n")
    assert main(["render-resume", "resume.md", "--out", "r.pdf"]) == 1
    err = capsys.readouterr().err
    assert "wrote no PDF" in err
    assert "r.html" in err


EVIL_CSS = (
    'body{}</style><iframe src="file:///home/avery/secret.txt" width=600 height=200>'
    "</iframe><style>"
)


@pytest.mark.parametrize("css", [EVIL_CSS, EVIL_CSS.replace("</style", "</STYLE ")])
def test_command_refuses_a_stylesheet_that_closes_the_style_tag(tmp_path, monkeypatch, capsys, css):
    # Otherwise a stylesheet could close the style tag and pull a local file into the PDF.
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(resume, "find_browser", lambda: None)
    (tmp_path / "resume.md").write_text("# A\n")
    (tmp_path / "evil.css").write_text(css)
    assert main(["render-resume", "resume.md", "--out", "r.pdf", "--css", "evil.css"]) == 1
    assert "contains </style" in capsys.readouterr().err
    assert not (tmp_path / "r.html").exists()


def test_rendered_page_can_load_no_files(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(resume, "find_browser", lambda: None)
    (tmp_path / "resume.md").write_text("# A\n")
    (tmp_path / "plain.css").write_text("body { background: url(file:///etc/hosts); }")
    assert main(["render-resume", "resume.md", "--out", "r.pdf", "--css", "plain.css"]) == 0
    page = (tmp_path / "r.html").read_text()
    policy = (
        '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; '
        "style-src 'unsafe-inline'; img-src data:; font-src data:\">"
    )
    assert policy in page
    assert page.index(policy) < page.index("<style>")


@pytest.mark.parametrize(
    ("args", "message"),
    [
        (["missing.md", "--out", "r.pdf"], "doesn't exist"),
        (["resume.md", "--out", "r.html"], "must be a .pdf"),
        (["resume.md", "--out", "r.pdf", "--css", "none.css"], "none.css doesn't exist"),
    ],
)
def test_command_checks_its_arguments(tmp_path, monkeypatch, capsys, args, message):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "resume.md").write_text("# A\n")
    assert main(["render-resume", *args]) == 1
    assert message in capsys.readouterr().err


def test_command_uses_the_workspace_stylesheet(workspace, monkeypatch):
    monkeypatch.setattr(resume, "find_browser", lambda: None)
    (workspace.profile_dir / "resume.css").write_text("body { font-size: 9.8pt; }")
    (workspace.root / "resume.md").write_text("# A\n")
    assert main(["render-resume", "resume.md", "--out", "r.pdf"]) == 0
    assert "font-size: 9.8pt;" in (workspace.root / "r.html").read_text()


def test_command_css_flag_overrides_the_workspace_stylesheet(workspace, monkeypatch):
    monkeypatch.setattr(resume, "find_browser", lambda: None)
    (workspace.profile_dir / "resume.css").write_text("body { font-size: 9.8pt; }")
    (workspace.root / "other.css").write_text("body { color: red; }")
    (workspace.root / "resume.md").write_text("# A\n")
    assert main(["render-resume", "resume.md", "--out", "r.pdf", "--css", "other.css"]) == 0
    page = (workspace.root / "r.html").read_text()
    assert "color: red;" in page
    assert "9.8pt" not in page


def test_command_checks_the_workspace_stylesheet_too(workspace, monkeypatch, capsys):
    monkeypatch.setattr(resume, "find_browser", lambda: None)
    (workspace.profile_dir / "resume.css").write_text(EVIL_CSS)
    (workspace.root / "resume.md").write_text("# A\n")
    assert main(["render-resume", "resume.md", "--out", "r.pdf"]) == 1
    assert "contains </style" in capsys.readouterr().err


def test_the_version_changes_only_with_the_content():
    text = "# Avery Quinn\n\n- Grew the dashboard to 12,480 users\n"
    name = resume.version(text)
    assert name.startswith("base-") and len(name) == len("base-") + 8
    padded = "<!-- a note -->\n" + text.replace("\n", "  \r\n") + "\n\n"
    assert resume.version(padded) == name
    assert resume.version(text.replace("12,480", "12,481")) != name


def test_resume_version_reads_the_profile_resume(workspace, capsys):
    path = workspace.profile_dir / "resume.md"
    path.write_text("# Avery Quinn\n", encoding="utf-8")
    assert main(["resume-version", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data == {"resume": resume.version("# Avery Quinn\n"), "source": str(path)}
    assert main(["resume-version", str(workspace.root / "nope.md")]) == 1
    assert "doesn't exist" in capsys.readouterr().err
