import pytest

from jobsearch import db, model, tracker
from jobsearch.commands.workspace import initialize
from jobsearch.workspace import Workspace


@pytest.fixture(autouse=True)
def _cold_title_cache():
    """Start every test with no cached titles, so mutation testing sees each mutant."""
    model._title_words.cache_clear()


@pytest.fixture
def clock():
    return tracker.Clock(now="2026-12-01T17:00:00+00:00", today="2026-12-01")


@pytest.fixture
def conn(tmp_path):
    connection = db.open_workspace_db(tmp_path / "jobsearch.db", tmp_path / "backups")
    yield connection
    connection.close()


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    """An initialized workspace, with the current folder set to it."""
    initialize(tmp_path)
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("JOBSEARCH_WORKSPACE", raising=False)
    return Workspace(tmp_path.resolve())
