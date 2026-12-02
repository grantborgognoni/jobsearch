"""The user's profile: the files in `profile/` and the rules that scope them.

The profile is the user's personal layer. Writing agents read it through
`jobsearch context`, and the numeric claim check traces numbers to it. See
docs/profile.md for each file's format.

Rules in `profile/rules.md` are list items. A rule can start with a scope in
square brackets, such as `[resume]`, `[resume, answers]` or
`[answers, company: Initech]`. A rule with no scope applies everywhere.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from jobsearch import model

# The kinds of writing a rule can be scoped to, with the words a person might
# write for each.
KINDS = ("resume", "answers")
_KIND_WORDS = {
    "resume": "resume",
    "resumes": "resume",
    "cv": "resume",
    "answers": "answers",
    "answer": "answers",
    "application": "answers",
    "applications": "answers",
    "questions": "answers",
    "forms": "answers",
}
_EVERYWHERE = {"all", "everywhere", "any", "always"}
_COMPANY_WORDS = ("company", "employer")

FILES = {
    "resume": "resume.md",
    "facts": "facts.md",
    "answers": "answers.md",
    "voice": "voice.md",
    "rules": "rules.md",
}
TITLES = {
    "resume": "Base resume",
    "facts": "Facts",
    "answers": "Standard answers",
    "voice": "Voice",
    "rules": "Rules",
}
# Which profile files each kind of writing needs, in the order they're shown.
# Rules come first in the output, separately, because they're filtered.
SECTIONS = {
    "resume": ("resume", "facts", "voice"),
    "answers": ("answers", "resume", "facts", "voice"),
}
# Files whose numbers the claim check traces against.
FACT_FILES = ("resume", "facts", "answers")

PRECEDENCE = (
    "The user's profile and rules below win over the plugin's defaults. Where they "
    "conflict with general writing guidance, follow them. Facts (employers, titles, "
    "dates, numbers, degrees, tools, team sizes and user counts) must trace to this "
    "profile; framing and wording are yours to choose. When a fact you need isn't "
    "here, ask the user instead of writing it."
)

_COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)
_ITEM = re.compile(r"^(\s*)(?:[-*+]|\d+[.)])\s+(.*)$")
# A rule that opens with a Markdown link, "[text](url)", has no scope.
_SCOPE = re.compile(r"^\[([^\]]*)\](?!\()\s*(.*)$", re.DOTALL)


def strip_comments(text: str) -> str:
    """The text without HTML comments, which hold the templates' guidance.

    Line breaks inside a comment are kept, so line numbers still match the file.
    """
    return _COMMENT.sub(lambda m: "\n" * m.group(0).count("\n"), text)


def has_content(text: str) -> bool:
    """True when the text says something beyond headings and comments."""
    for line in strip_comments(text).splitlines():
        stripped = line.strip()
        if stripped and not stripped.startswith("#"):
            return True
    return False


@dataclass(frozen=True)
class Scope:
    """Where a rule applies. Empty `kinds` means every kind; empty `companies` every employer."""

    kinds: tuple[str, ...] = ()
    companies: tuple[str, ...] = ()
    # Words in the brackets that weren't understood. The rule is then shown
    # everywhere, because applying a rule too widely is safer than dropping it.
    unknown: tuple[str, ...] = ()

    def describe(self) -> str:
        if self.unknown:
            return f"everywhere (scope not understood: {', '.join(self.unknown)})"
        parts = list(self.kinds) or ["all writing"]
        if self.companies:
            parts.append("company: " + " or ".join(self.companies))
        return ", ".join(parts)

    def applies(self, kind: str | None, company: str | None) -> bool:
        if self.unknown:
            return True
        if self.kinds and kind not in self.kinds:
            return False
        if self.companies:
            if not company:
                return False
            wanted = model.company_key(company)
            return any(model.company_key(name) == wanted for name in self.companies)
        return True


@dataclass(frozen=True)
class Rule:
    text: str
    scope: Scope
    line: int  # where the rule starts in rules.md, counting from 1


def parse_scope(raw: str) -> Scope:
    """A scope from the text inside the brackets, such as `answers, company: Initech`."""
    kinds: list[str] = []
    companies: list[str] = []
    unknown: list[str] = []
    for part in raw.split(","):
        token = " ".join(part.split())
        word = token.lower().removesuffix(" only").strip()
        if not word:
            continue
        name, colon, value = token.partition(":")
        if colon and name.strip().lower() in _COMPANY_WORDS:
            value = value.strip().removesuffix(" only").strip()
            if value:
                companies.append(value)
            else:
                unknown.append(token)
        elif word in _KIND_WORDS:
            if _KIND_WORDS[word] not in kinds:
                kinds.append(_KIND_WORDS[word])
        elif word in _EVERYWHERE:
            continue
        else:
            unknown.append(token)
    return Scope(tuple(kinds), tuple(companies), tuple(unknown))


def parse_rules(text: str) -> list[Rule]:
    """Every rule in rules.md: one per list item, or per paragraph outside a list.

    Indented lines under a list item continue it. Headings and comments aren't rules.
    """
    rules: list[Rule] = []
    current: list[str] = []
    start = 0
    indent = 0
    in_item = False

    def finish() -> None:
        nonlocal current
        body = " ".join(" ".join(line.split()) for line in current).strip()
        current = []
        if not body:
            return
        match = _SCOPE.match(body)
        if match:
            scope, body = parse_scope(match.group(1)), match.group(2).strip()
        else:
            scope = Scope()
        if body:
            rules.append(Rule(body, scope, start))

    for number, line in enumerate(strip_comments(text).splitlines(), start=1):
        stripped = line.strip()
        item = _ITEM.match(line)
        if not stripped or stripped.startswith("#"):
            finish()
            in_item = False
        elif item:
            finish()
            current, start = [item.group(2)], number
            indent, in_item = len(item.group(1)), True
        elif in_item and len(line) - len(line.lstrip()) > indent:
            current.append(stripped)
        elif current and not in_item:
            current.append(stripped)  # a paragraph continues
        else:
            finish()
            current, start, in_item = [stripped], number, False
    finish()
    return rules


@dataclass(frozen=True)
class Part:
    """One profile file as the writing agents see it."""

    name: str
    path: str  # relative to the workspace, such as "profile/facts.md"
    text: str  # without comments
    exists: bool

    @property
    def filled(self) -> bool:
        return self.exists and has_content(self.text)


def load_part(profile_dir: Path, name: str) -> Part:
    path = profile_dir / FILES[name]
    relative = f"profile/{FILES[name]}"
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return Part(name, relative, "", False)
    return Part(name, relative, strip_comments(raw).strip(), True)


@dataclass
class Context:
    kind: str
    company: str | None
    rules: list[Rule]
    parts: list[Part]
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "for": self.kind,
            "company": self.company,
            "precedence": PRECEDENCE,
            "rules": [
                {"text": r.text, "applies_to": r.scope.describe(), "line": r.line}
                for r in self.rules
            ],
            "sections": [
                {"name": p.name, "path": p.path, "filled": p.filled, "text": p.text}
                for p in self.parts
            ],
            "warnings": self.warnings,
        }

    def to_text(self) -> str:
        target = self.kind + (f" for {self.company}" if self.company else "")
        lines = [
            f"# Profile context: {target}",
            "",
            f"**Precedence.** {PRECEDENCE}",
            "",
            f"## Rules that apply ({len(self.rules)}, from profile/rules.md)",
            "",
        ]
        if self.rules:
            lines += [f"- {r.text} _(applies to: {r.scope.describe()})_" for r in self.rules]
        else:
            lines.append("(none)")
        for part in self.parts:
            lines += ["", f"## {TITLES[part.name]} ({part.path})", ""]
            if not part.exists:
                lines.append(f"(missing: {part.path} doesn't exist)")
            elif not part.filled:
                lines.append("(not filled in yet)")
            else:
                lines.append(part.text)
        if self.warnings:
            lines += ["", "## Warnings", ""] + [f"- {w}" for w in self.warnings]
        return "\n".join(lines) + "\n"


def context(profile_dir: Path, kind: str, company: str | None = None) -> Context:
    """The profile parts and rules a writing agent needs for one kind of writing."""
    if kind not in KINDS:
        raise ValueError(f"--for must be one of {', '.join(KINDS)}, not {kind!r}")
    warnings: list[str] = []
    rules_part = load_part(profile_dir, "rules")
    # Parsed from the file as written, so line numbers match what the user sees.
    rules_path = profile_dir / FILES["rules"]
    rules = parse_rules(rules_path.read_text(encoding="utf-8")) if rules_part.exists else []
    for rule in rules:
        if rule.scope.unknown:
            warnings.append(
                f"profile/rules.md line {rule.line}: scope "
                f"{', '.join(rule.scope.unknown)!r} isn't understood, so the rule is shown "
                f"everywhere. Use {', '.join(KINDS)} or company: NAME."
            )
    parts = [load_part(profile_dir, name) for name in SECTIONS[kind]]
    for part in [*parts, rules_part]:
        if not part.exists:
            warnings.append(f"{part.path} doesn't exist. `jobsearch init` creates it.")
        elif not part.filled and part.name != "rules":
            warnings.append(f"{part.path} isn't filled in yet.")
    applicable = [rule for rule in rules if rule.scope.applies(kind, company)]
    return Context(kind, company, applicable, parts, warnings)
