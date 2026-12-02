# Contributing

Thanks for helping. This guide covers setup, the checks every change must pass, and how commits and pull requests are written.

## Set up

You need Python 3.11 or newer, git and Claude Code.

```sh
python3 -m venv .venv
.venv/bin/pip install --group dev
```

The plugin itself uses only the Python standard library, because Claude Code plugins can't install packages. `ruff`, `pytest` and `mutmut` are development tools only. A test fails if code under `jobsearch/` imports anything else.

## Checks

CI runs all of these, and so should you before opening a pull request:

```sh
.venv/bin/ruff check . && .venv/bin/ruff format --check .
.venv/bin/pytest
claude plugin validate --strict .
```

Tests use recorded fixtures and never touch the network.

Run `python3 scripts/verify_seed.py` now and then to find seed companies whose boards have moved.

The rules whose mistakes nobody would notice, such as status moves, the per-company cap, the filters and the claim check, also get mutation testing: `mutmut` breaks the code in small ways and checks that a test fails each time. Point `paths_to_mutate` in `pyproject.toml` at the module you changed, then run `.venv/bin/mutmut run` and `.venv/bin/mutmut results`. A surviving change that would give a wrong answer needs a test. One that can't change behavior, such as a reworded message, doesn't.

The prompts have evals in `evals/`, run with your own Claude Code login. Run them after changing a skill or agent prompt. A full run costs about a dollar:

```sh
python3 scripts/build_evals.py        # after changing the example candidate or a template
claude plugin eval . --trust-plugin --no-publish --allow-tools Write Edit
```

## No real personal data

Never commit a real person's name, email, phone number, resume or application, including your own. Tests, evals and examples use fictional people, such as the candidate in `examples/candidate/`, and email addresses use reserved domains such as `example.com`.

## Commit messages

Commits follow [Conventional Commits](https://www.conventionalcommits.org/en/v1.0.0/). Release notes and version numbers are generated from them, so the type matters:

```
<type>(<optional scope>): <description>

<optional body: what changed and why>
```

| Type | Use for | Version bump |
|---|---|---|
| `feat` | A new capability for users | minor |
| `fix` | A bug fix | patch |
| `docs` | Documentation only | none |
| `test` | Tests only | none |
| `refactor` | Code changes that don't change behavior | none |
| `perf` | Faster or lighter, same behavior | patch |
| `build`, `ci`, `chore`, `style`, `revert` | Tooling, CI, housekeeping, formatting, reverts | none |

- Keep the subject to 72 characters, without a period at the end.
- Scopes are optional and lowercase, such as `cli`, `tracker`, `boards` or `skills`.
- Mark a breaking change with `!` after the type or scope, and explain it in a `BREAKING CHANGE:` footer.

Examples: `feat(boards): add Ashby adapter`, `fix(tracker): reject a note with no text`, `docs: explain LinkedIn pacing`.

## Pull requests

- One change per pull request. Small ones get reviewed faster.
- Pull requests are squash merged, so the title becomes the commit subject. CI checks that it follows the format above.
- Add or update tests for any behavior change.
- Anything that submits, browses or reads mail must keep the rules described in the README's "How it keeps you in control". Explain in the pull request how your change respects them.

## Adding a job board

Each board is one module in `jobsearch/boards/`, a subclass of `Adapter` from `base.py`, registered with `register()`.

1. Set `name` (as stored in `companies.board`) and `hosts` (the API hosts it calls). Add the hosts to `network.hosts` in `.claude-plugin/plugin.json`.
2. Write `api_url(token)` and `parse(payload, token, company)`, which returns `Job` records:
   - `parse` does no I/O, so it's testable offline.
   - Read the list of postings with `postings()` from `base.py`. It raises `BoardFormatError` for a response that isn't the board's format, so `find` never mistakes it for an empty board and closes every posting. Add where the list sits to `LISTING_KEY` in `tests/test_boards.py`.
   - Prefix `external_id` with the token.
   - Keep every listed location, and fill `workplace` only when the board says.
   - Put structured pay in `pay`, without inventing any.
3. Record one real response, trim it to a handful of varied jobs, and rewrite it as a fictional company. Save it as `tests/fixtures/boards/<name>.json`. The contract test in `tests/test_boards.py` picks it up automatically.
4. Teach `jobsearch/boards/detect.py` the board's URLs, so `jobsearch add-company` can find it.
5. A board that needs several requests per company sets `paged = True` and overrides `fetch`, which also gets the user's titles as `queries` for a listing too big to read whole. A board that rate-limits sets `request_interval`, the seconds between any two requests to its hosts.

Run `scripts/filter_eval.py` afterward if the board changes what the filters see.
