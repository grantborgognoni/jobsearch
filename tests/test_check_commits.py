import importlib.util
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
        "docs: explain LinkedIn pacing",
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


def test_main_reports_a_bad_subject(capsys):
    assert check_commits.main(["--subject", "feat: add Lever board adapter"]) == 0
    assert check_commits.main(["--subject", "Add Lever board adapter"]) == 1
    assert "expected '<type>" in capsys.readouterr().out
