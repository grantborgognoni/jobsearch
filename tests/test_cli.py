import ast
import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path
from typing import ClassVar

import pytest

from jobsearch import __version__
from jobsearch.cli import main
from jobsearch.commands import common

REPO = Path(__file__).resolve().parent.parent
BIN = REPO / "bin" / "jobsearch"


def test_version_flag_prints_version(capsys):
    with pytest.raises(SystemExit) as exit_info:
        main(["--version"])
    assert exit_info.value.code == 0
    assert capsys.readouterr().out.strip() == f"jobsearch {__version__}"


def test_no_command_prints_help(capsys):
    assert main([]) == 0
    assert "usage: jobsearch" in capsys.readouterr().out


# Under mutation testing the package imports the mutation tool, which isn't
# standard library, so the two checks for that skip there.
@pytest.mark.skipif("MUTANT_UNDER_TEST" in os.environ, reason="runs under mutmut")
def test_bin_runs_without_site_packages():
    # -I ignores the environment and user site; -S skips site-packages entirely,
    # so this fails if the CLI imports anything outside the standard library.
    result = subprocess.run(
        [sys.executable, "-I", "-S", str(BIN), "--version"],
        capture_output=True,
        text=True,
        check=False,
        cwd="/",
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == f"jobsearch {__version__}"


@pytest.mark.skipif("MUTANT_UNDER_TEST" in os.environ, reason="runs under mutmut")
def test_package_imports_only_standard_library():
    allowed = set(sys.stdlib_module_names) | {"jobsearch", "__future__"}
    for path in (REPO / "jobsearch").rglob("*.py"):
        tree = ast.parse(path.read_text(), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                names = [node.module]
            else:
                continue
            for name in names:
                top = name.split(".")[0]
                assert top in allowed, f"{path.relative_to(REPO)} imports {name}"


def run_cli(*args, capsys):
    code = main(list(args))
    out = capsys.readouterr()
    return code, out.out, out.err


def test_commands_outside_a_workspace_explain_what_to_do(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("JOBSEARCH_WORKSPACE", raising=False)
    code, _, err = run_cli("list", capsys=capsys)
    assert code == 1
    assert "jobsearch init" in err


def test_track_flow(workspace, capsys):
    code, out, _ = run_cli(
        "track", "--company", "Initech", "--title", "Backend Engineer",
        "--url", "https://boards.example.com/initech/1", "--fit", "strong",
        "--fit-reason", "builds billing", "--json", capsys=capsys,
    )  # fmt: skip
    assert code == 0
    tracked = json.loads(out)
    app = tracked["application_id"]
    assert tracked["role_id"] and tracked["new_role"]
    code, out, _ = run_cli("set-status", str(app), "applied", "--json", capsys=capsys)
    assert json.loads(out) == {"application_id": app, "from": "found", "to": "applied"}
    code, out, _ = run_cli("note", str(app), "hi", "--json", capsys=capsys)
    assert code == 0 and json.loads(out)["event_id"]

    code, out, _ = run_cli("list", "--json", capsys=capsys)
    [row] = json.loads(out)
    assert (row["application_id"], row["status"]) == (app, "applied")
    assert row["fit_reason"] == "builds billing"


def test_errors_are_one_line_with_exit_code_1(workspace, capsys):
    code, _, err = run_cli("set-status", "42", "applied", capsys=capsys)
    assert code == 1
    assert err.strip() == "jobsearch: no application 42"


def test_doctor_fix_repairs_drift(workspace, capsys, monkeypatch):
    workspace.gitignore_path.unlink()
    code, out, _ = run_cli("doctor", "--offline", capsys=capsys)
    assert "needs to be created" in out
    code, out, _ = run_cli("doctor", "--offline", "--fix", capsys=capsys)
    assert code == 0
    assert workspace.gitignore_path.exists()
    assert "needs to be" not in out


def test_init_reports_changes_then_nothing(tmp_path, capsys):
    code, out, _ = run_cli("init", str(tmp_path), "--json", capsys=capsys)
    assert code == 0 and "created jobsearch.toml" in json.loads(out)["changes"]
    code, out, _ = run_cli("init", str(tmp_path), "--json", capsys=capsys)
    assert json.loads(out)["changes"] == []


def test_seed_companies_load_for_find():
    from jobsearch.commands.common import seed_companies

    companies = seed_companies()
    assert len(companies) > 100
    assert all(board in {"greenhouse", "lever", "ashby"} for _, board, _ in companies)


class FakeBoardClient:
    """Answers board API calls the way HttpClient does, without the network."""

    known: ClassVar[dict[str, object]] = {
        "https://api.lever.co/v0/postings/globex?mode=json&limit=1": [],
        "https://api.eu.lever.co/v0/postings/globex?mode=json&limit=1": [],
        "https://boards-api.greenhouse.io/v1/boards/initech": {"name": "Initech, Inc."},
    }

    def __init__(self, *args, **kwargs):
        pass

    def get_json(self, url):
        from jobsearch.http import NotFound

        if url in self.known:
            return self.known[url]
        raise NotFound(url)

    def post_json(self, url, payload):
        return self.get_json(url)

    def get(self, url):
        raise AssertionError(f"no page fetches expected, got {url}")


@pytest.fixture
def fake_boards(monkeypatch):

    monkeypatch.setattr(common, "HttpClient", FakeBoardClient)


def test_add_company_from_a_board_link(workspace, capsys, fake_boards):
    code, out, _ = run_cli(
        "add-company", "https://boards.greenhouse.io/initech/jobs/123", "--json", capsys=capsys
    )
    assert code == 0
    data = json.loads(out)
    assert (data["name"], data["board"], data["token"]) == (
        "Initech, Inc.",
        "greenhouse",
        "initech",
    )


def test_add_company_names_boards_without_a_name_and_keeps_eu_lever(workspace, capsys, fake_boards):
    code, out, _ = run_cli("add-company", "https://jobs.eu.lever.co/globex", capsys=capsys)
    assert code == 0
    assert "Added Globex: lever board 'eu:globex'" in out
    assert "Fix it with --name" in out


def test_add_company_moves_a_company_to_its_new_board(workspace, capsys, fake_boards):
    run_cli("add-company", "https://jobs.lever.co/globex", capsys=capsys)
    run_cli("add-company", "https://jobs.eu.lever.co/globex", "--name", "Globex", capsys=capsys)
    conn = sqlite3.connect(workspace.db_path)
    try:
        assert conn.execute("SELECT board_token FROM companies").fetchall() == [("eu:globex",)]
    finally:
        conn.close()


def test_add_company_refuses_an_unconfirmed_board(workspace, capsys, fake_boards):
    code, _, err = run_cli("add-company", "https://jobs.lever.co/nobody", capsys=capsys)
    assert code == 1
    assert "couldn't find a job board" in err or "couldn't confirm" in err


def test_company_cap_applies_to_approvals(workspace, capsys):
    from jobsearch import prefs_edit

    prefs_edit.update(workspace.prefs_path, "limits.applications_per_company", 1)
    base = ["--company", "Initech", "--status", "approved"]
    assert main(["track", "--title", "A Engineer", "--url", "https://x.example.com/1", *base]) == 0
    assert main(["track", "--title", "B Engineer", "--url", "https://x.example.com/2", *base]) == 1
    assert "cap of 1" in capsys.readouterr().err
    # Finding a role is fine; approving it is what counts against the cap.
    found = ["--company", "Initech", "--title", "B Engineer", "--url", "https://x.example.com/2"]
    assert main(["track", *found, "--json"]) == 0
    app = json.loads(capsys.readouterr().out)["application_id"]
    assert main(["set-status", str(app), "approved"]) == 1
    assert main(["set-status", str(app), "approved", "--over-cap"]) == 0
    # Both are open now, over the cap, and moving one along is still fine.
    assert main(["set-status", str(app), "applied"]) == 0


def test_plugin_and_cli_versions_match():
    manifest = json.loads((REPO / ".claude-plugin" / "plugin.json").read_text())
    assert manifest["version"] == __version__


def test_workspace_files_are_private(tmp_path):
    previous = os.umask(0o022)
    try:
        assert main(["init", str(tmp_path)]) == 0
    finally:
        os.umask(previous)
    for path in (tmp_path / "jobsearch.db", tmp_path / "profile" / "resume.md"):
        assert path.stat().st_mode & 0o077 == 0, path
