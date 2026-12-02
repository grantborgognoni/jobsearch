"""The profile files, rule scopes and `jobsearch context`."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from jobsearch import profile
from jobsearch.cli import main
from jobsearch.profile import Scope, parse_rules, parse_scope

FIXTURE = Path(__file__).parent / "fixtures" / "apply" / "profile"
TEMPLATES = Path(__file__).resolve().parent.parent / "templates" / "workspace" / "profile"


def rule_texts(rules):
    return [rule.text for rule in rules]


# --- Scopes ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "kinds", "companies"),
    [
        ("answers", ("answers",), ()),
        ("resume only", ("resume",), ()),
        ("Resume, answers", ("resume", "answers"), ()),
        ("cv", ("resume",), ()),
        ("company: Initech", (), ("Initech",)),
        ("employer: Initech only", (), ("Initech",)),
        ("answers, company: Initech, company: Globex", ("answers",), ("Initech", "Globex")),
        ("everywhere", (), ()),
        ("answers, answers", ("answers",), ()),
    ],
)
def test_parse_scope(raw, kinds, companies):
    scope = parse_scope(raw)
    assert (scope.kinds, scope.companies, scope.unknown) == (kinds, companies, ())


def test_unknown_scope_words_are_kept_and_the_rule_applies_everywhere():
    scope = parse_scope("emials, company:")
    assert scope.unknown == ("emials", "company:")
    assert scope.applies("resume", None)
    assert "not understood" in scope.describe()


def test_scope_applies_by_kind_and_company():
    initech_answers = Scope(("answers",), ("Initech",))
    assert initech_answers.applies("answers", "Initech")
    # Company names match the way the tracker matches them.
    assert initech_answers.applies("answers", "initech, inc.")
    assert not initech_answers.applies("answers", "Globex")
    assert not initech_answers.applies("answers", None)
    assert not initech_answers.applies("resume", "Initech")
    assert Scope().applies("answers", None)
    assert Scope(companies=("Globex",)).applies("resume", "Globex")


# --- Parsing rules.md --------------------------------------------------------------


def test_parse_rules_reads_items_continuations_and_paragraphs():
    rules = parse_rules((FIXTURE / "rules.md").read_text())
    texts = rule_texts(rules)
    assert texts[0] == "Use American spelling."
    # A wrapped item continues on the indented line.
    assert 'Under 150 words. Never open with "I am writing to express my interest".' in texts
    # A link at the start of a rule isn't a scope.
    assert texts[-2].startswith("[See the style guide](https://example.com/style)")
    assert rules[-2].scope == Scope()
    # A paragraph outside a list is a rule too, so nothing the user wrote is dropped.
    assert texts[-1] == "Write numbers as digits."
    # Commented-out rules aren't rules.
    assert not any("commented-out" in text for text in texts)


def test_parse_rules_records_line_numbers():
    rules = parse_rules("# Rules\n\n- one\n- [answers] two\n  continues\n")
    assert [(r.text, r.line) for r in rules] == [("one", 3), ("two continues", 4)]


def test_numbered_items_are_rules():
    rules = parse_rules("1. [resume] First\n2. Second\n")
    assert rule_texts(rules) == ["First", "Second"]
    assert rules[0].scope.kinds == ("resume",)


@pytest.mark.parametrize(
    ("kind", "company", "expected", "absent"),
    [
        (
            "answers",
            None,
            ["Use American spelling.", "Sign off with just my first name."],
            ["Keep it to one page.", "Don't mention the Globex acquisition talks."],
        ),
        (
            "answers",
            "Initech",
            ["Address the hiring manager as Dana.", "Don't mention the Globex acquisition talks."],
            ["Keep it to one page."],
        ),
        (
            "resume",
            "Initech",
            ["Keep it to one page.", 'Say "I", not "we", for my own work.'],
            ["Address the hiring manager as Dana.", "Sign off with just my first name."],
        ),
        (
            "answers",
            "Globex",
            ['Say "I", not "we", for my own work.', "No exclamation marks."],
            ["Don't mention the Globex acquisition talks.", "Keep it to one page."],
        ),
    ],
)
def test_rules_are_filtered_by_kind_and_company(kind, company, expected, absent):
    built = profile.context(FIXTURE, kind, company)
    texts = rule_texts(built.rules)
    for text in expected:
        assert text in texts
    for text in absent:
        assert text not in texts
    # Unscoped and misspelled rules apply everywhere.
    assert "Write numbers as digits." in texts
    assert "Keep cover letters to three paragraphs." in texts


# --- Assembling context ------------------------------------------------------------


def test_context_sections_by_kind():
    names = lambda kind: [p.name for p in profile.context(FIXTURE, kind).parts]  # noqa: E731
    assert names("resume") == ["resume", "facts", "voice"]
    assert names("answers") == ["answers", "resume", "facts", "voice"]


def test_context_text_states_precedence_and_strips_comments():
    text = profile.context(FIXTURE, "answers", "Initech").to_text()
    assert text.startswith("# Profile context: answers for Initech")
    assert "win over the plugin's defaults" in text
    assert "$165,000 base" in text
    # The template's example, left in a comment, isn't shown.
    assert "$999,000" not in text
    assert "applies to: answers, resume" in text
    assert text.index("## Rules that apply") < text.index("## Standard answers")


def test_context_warns_about_unknown_scopes_and_missing_files(tmp_path):
    (tmp_path / "rules.md").write_text("- [cover letters] Short.\n")
    (tmp_path / "resume.md").write_text("<!-- guidance -->\n# Your Name\n\n## Experience\n")
    built = profile.context(tmp_path, "resume")
    warnings = "\n".join(built.warnings)
    assert "line 1: scope 'cover letters' isn't understood" in warnings
    assert "profile/facts.md doesn't exist" in warnings
    assert "profile/resume.md isn't filled in yet" in warnings
    text = built.to_text()
    assert "(not filled in yet)" in text
    assert "(missing: profile/facts.md doesn't exist)" in text


def test_context_rejects_an_unknown_kind():
    with pytest.raises(ValueError, match="--for must be one of"):
        profile.context(FIXTURE, "cover_letter")


def test_strip_comments_keeps_line_numbers():
    text = "a\n<!-- one\ntwo -->\nb\n"
    assert profile.strip_comments(text).splitlines() == ["a", "", "", "b"]


# --- The templates -----------------------------------------------------------------


def test_templates_exist_and_read_as_empty_profiles():
    for name in profile.FILES.values():
        text = (TEMPLATES / name).read_text()
        assert "<!--" in text, f"{name} should explain itself in a comment"
        assert not profile.has_content(text), f"{name}'s example must stay inside the comment"
    assert parse_rules((TEMPLATES / "rules.md").read_text()) == []


def test_template_rules_example_parses_as_documented():
    raw = (TEMPLATES / "rules.md").read_text()
    example = raw[raw.index("- Use American spelling.") : raw.index("-->")]
    rules = parse_rules(example)
    assert [r.scope.kinds for r in rules] == [(), ("resume",), ("answers",), ("answers",), ()]
    assert rules[-1].scope.companies == ("Initech",)
    assert not any(r.scope.unknown for r in rules)


def test_templates_use_reserved_email_domains():
    for path in TEMPLATES.iterdir():
        for word in path.read_text().split():
            if "@" in word:
                assert word.strip(".,|()<>").endswith("@example.com"), word


def test_templates_have_no_em_dashes():
    for path in [*TEMPLATES.iterdir(), *(TEMPLATES.parent.parent / "resume").iterdir()]:
        assert "—" not in path.read_text(), path.name


# --- The command ------------------------------------------------------------------


@pytest.fixture
def filled(workspace):
    shutil.copytree(FIXTURE, workspace.profile_dir, dirs_exist_ok=True)
    return workspace


def test_context_command_prints_text(filled, capsys):
    assert main(["context", "--for", "answers", "--company", "Initech"]) == 0
    out = capsys.readouterr().out
    assert "# Profile context: answers for Initech" in out
    assert "Address the hiring manager as Dana." in out
    assert "## Base resume (profile/resume.md)" in out


def test_context_command_prints_json(filled, capsys):
    assert main(["context", "--for", "resume", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["for"] == "resume"
    assert "win over the plugin's defaults" in data["precedence"]
    assert [s["name"] for s in data["sections"]] == ["resume", "facts", "voice"]
    assert all(s["filled"] for s in data["sections"])
    rule = next(r for r in data["rules"] if r["text"] == "Keep it to one page.")
    assert rule["applies_to"] == "resume"
    assert rule["line"] == 8


def test_context_command_needs_a_valid_kind(filled, capsys):
    with pytest.raises(SystemExit):
        main(["context", "--for", "letters"])
