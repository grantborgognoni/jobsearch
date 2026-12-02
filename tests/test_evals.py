import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("build_evals", ROOT / "scripts" / "build_evals.py")
build_evals = importlib.util.module_from_spec(spec)
sys.modules["build_evals"] = build_evals
spec.loader.exec_module(build_evals)


def test_eval_prompts_match_their_templates_and_the_candidate():
    for path, text in build_evals.build().items():
        assert path.read_text(encoding="utf-8") == text, (
            f"{path.relative_to(ROOT)} is stale; run scripts/build_evals.py"
        )


def test_every_case_has_a_grader():
    for case in (ROOT / "evals").iterdir():
        if (case / "prompt.md").exists():
            assert list((case / "graders").glob("*.md")), f"{case.name} has no grader"


def test_the_candidate_is_a_valid_workspace():
    from jobsearch import prefs

    loaded = prefs.load(ROOT / "examples" / "candidate" / "jobsearch.toml")
    assert loaded.warnings == ()
    assert loaded.search.titles
