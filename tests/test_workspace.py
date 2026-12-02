import pytest

from jobsearch.workspace import WorkspaceError, find


def test_finds_marker_in_a_parent_folder(tmp_path):
    (tmp_path / "jobsearch.toml").write_text("")
    nested = tmp_path / "applications" / "acme"
    nested.mkdir(parents=True)
    assert find(nested, environ={}).root == tmp_path.resolve()


def test_environment_variable_wins(tmp_path):
    other = tmp_path / "other"
    other.mkdir()
    (other / "jobsearch.toml").write_text("")
    (tmp_path / "jobsearch.toml").write_text("")
    found = find(tmp_path, environ={"JOBSEARCH_WORKSPACE": str(other)})
    assert found.root == other.resolve()


def test_environment_variable_must_point_at_a_workspace(tmp_path):
    with pytest.raises(WorkspaceError, match=r"has no jobsearch\.toml"):
        find(tmp_path, environ={"JOBSEARCH_WORKSPACE": str(tmp_path)})


def test_no_workspace_explains_what_to_do(tmp_path):
    with pytest.raises(WorkspaceError, match="jobsearch init"):
        find(tmp_path, environ={})
