import json

from jobsearch import doctor
from jobsearch.cli import main


def fake_run(outputs):
    """Answer commands from `outputs`, keyed without git's `-C <folder>`."""

    def run(command):
        if command[:2] == ["git", "-C"]:
            command = ["git", *command[3:]]
        return outputs.get(" ".join(command))

    return run


def levels(checks):
    return {c.name: c.level for c in checks}


def run(ws, outputs=None, is_public=None):
    return doctor.run_checks(ws, run=fake_run(outputs or {}), is_public=is_public)


def test_fresh_workspace_is_healthy(workspace):
    checks = run(workspace)
    assert all(c.level == "ok" for c in checks), checks


def test_drift_is_reported_as_fixable(workspace):
    workspace.claude_md_path.write_text("# replaced by hand\n")
    checks = run(workspace)
    drift = [c for c in checks if c.name == "workspace-files"]
    assert drift and all(c.fixable and c.level == "warn" for c in drift)


def test_bad_preferences_fail(workspace):
    workspace.prefs_path.write_text('[linkedin]\nbrowsing = "yes"\n')
    assert levels(run(workspace))["preferences"] == "fail"


def test_missing_database_is_fixable(workspace):
    workspace.db_path.unlink()
    checks = run(workspace)
    assert [c.fixable for c in checks if c.name == "database"] == [True]


def test_doctor_does_not_create_or_migrate_the_database(workspace):
    workspace.db_path.unlink()
    run(workspace)
    assert not workspace.db_path.exists()


def remote(url):
    return {"git remote -v": f"origin\t{url} (fetch)\n"}


def test_public_github_remote_fails(workspace):
    checks = run(workspace, remote("git@github.com:someone/search.git"), lambda o, r: True)
    assert levels(checks)["git-remote"] == "fail"


def test_private_github_remote_passes(workspace):
    seen = []

    def is_public(owner, repo):
        seen.append((owner, repo))
        return False

    checks = run(workspace, remote("https://github.com/someone/search.git"), is_public)
    assert levels(checks)["git-remote"] == "ok"
    assert seen == [("someone", "search")]


def test_unknown_remote_or_offline_warns(workspace):
    assert (
        levels(run(workspace, remote("https://git.example.com/me/search.git")))["git-remote"]
        == "warn"
    )
    offline = run(workspace, remote("git@github.com:someone/search.git"), None)
    assert levels(offline)["git-remote"] == "warn"


def test_json_output(workspace, capsys):
    assert main(["doctor", "--offline", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["ok"] is True
    assert {c["name"] for c in data["checks"]} >= {"database", "preferences"}
