import json

from jobsearch import db
from jobsearch.cli import main
from jobsearch.commands.workspace import initialize

FIRST_MIGRATION = f"applied migration {db.migrations()[0].name}"


def test_init_reports_the_migrations_it_applies(tmp_path):
    assert FIRST_MIGRATION in initialize(tmp_path)
    assert initialize(tmp_path) == []


def test_doctor_fix_reports_what_it_fixed(workspace, capsys):
    workspace.db_path.unlink()
    assert main(["doctor", "--offline", "--fix", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert FIRST_MIGRATION in data["fixed"]
    assert [c["level"] for c in data["checks"] if c["name"] == "database"] == ["ok"]
