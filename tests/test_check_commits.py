import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "check_commits.py"
spec = importlib.util.spec_from_file_location("check_commits", SCRIPT)
check_commits = importlib.util.module_from_spec(spec)
sys.modules["check_commits"] = check_commits
spec.loader.exec_module(check_commits)


@pytest.mark.parametrize(
    "subject",
    [
        "feat: add Lever board adapter",
        "fix(tracker): keep status and events in step",
        "feat(cli)!: rename track to add-role",
        "docs: explain the outbox",
        "Merge pull request #12 from someone/branch",
        'Revert "feat: add Lever board adapter"',
    ],
)
def test_good_subjects(subject):
    assert check_commits.check_subject(subject) == []


@pytest.mark.parametrize(
    "subject",
    [
        "Add Lever board adapter",
        "feature: add Lever",
        "feat:add Lever",
        "feat(CLI): uppercase scope",
        "feat: ",
        "fix: trailing period.",
        "feat: " + "x" * 80,
    ],
)
def test_bad_subjects(subject):
    assert check_commits.check_subject(subject) != []


def test_message_needs_blank_line_after_subject():
    assert check_commits.check_message("feat: a\nbody right away") != []
    assert check_commits.check_message("feat: a\n\nbody\n") == []


def test_message_ignores_git_comment_lines():
    assert check_commits.check_message("# Please enter a message\nfix: b\n# comment\n") == []


def test_empty_message_fails():
    assert check_commits.check_message("# only comments\n\n") == ["empty commit message"]


def test_range_mode_checks_every_commit(tmp_path, monkeypatch, capsys):
    def git(*args):
        subprocess.run(
            ["git", "-c", "user.name=T", "-c", "user.email=t@example.com", *args],
            cwd=tmp_path,
            check=True,
            capture_output=True,
        )

    git("init", "-q")
    git("commit", "-q", "--allow-empty", "-m", "chore: start")
    git("commit", "-q", "--allow-empty", "-m", "feat: good one")
    monkeypatch.chdir(tmp_path)
    assert check_commits.main(["--range", "HEAD~1..HEAD"]) == 0

    git("commit", "-q", "--allow-empty", "-m", "bad one")
    assert check_commits.main(["--range", "HEAD~2..HEAD"]) == 1
    assert "expected '<type>" in capsys.readouterr().out
