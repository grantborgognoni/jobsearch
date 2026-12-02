#!/usr/bin/env python3
"""Build each eval case's prompt.md from a template and the example candidate.

Eval runs start in an empty folder, so the candidate's files travel inside the
prompt. Templates live in scripts/eval_prompts/<case>.md and include files with
`{{file:<path under examples/candidate>}}`. Run this after changing the
candidate or a template; a test fails when a prompt is stale.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TEMPLATES = ROOT / "scripts" / "eval_prompts"
CANDIDATE = ROOT / "examples" / "candidate"
EVALS = ROOT / "evals"
INCLUDE = re.compile(r"\{\{file:([^}]+)\}\}")


def render(template: str) -> str:
    def include(match: re.Match[str]) -> str:
        path = CANDIDATE / match.group(1).strip()
        return path.read_text(encoding="utf-8").strip()

    return INCLUDE.sub(include, template)


def build() -> dict[Path, str]:
    return {
        EVALS / source.stem / "prompt.md": render(source.read_text(encoding="utf-8"))
        for source in sorted(TEMPLATES.glob("*.md"))
    }


def main() -> int:
    for path, text in build().items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        print(f"wrote {path.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
