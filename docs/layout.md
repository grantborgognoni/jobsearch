# Repository layout

| Path | Holds |
|---|---|
| `.claude-plugin/plugin.json` | The plugin manifest |
| `.claude-plugin/marketplace.json` | A one-plugin marketplace, so the repo can be installed directly |
| `skills/<name>/SKILL.md` | Skills, run as `/jobsearch:<name>`. They own the order of steps and the approval points |
| `agents/*.md` | Agents for judgment: rating fit, writing, humanizing and claim tracing. Each has a tool allowlist with no browser, mail or shell access |
| `bin/jobsearch` | The CLI. Claude Code puts `bin/` on the Bash tool's PATH while the plugin is enabled |
| `jobsearch/` | The CLI's Python package. Standard library only, because plugins can't install packages. See [tracker.md](tracker.md) for the data model |
| `jobsearch/migrations/` | Numbered SQL migrations for the tracker database |
| `templates/workspace/` | Files `jobsearch init` writes into a workspace: `jobsearch.toml`, the managed `CLAUDE.md` section and `.gitignore` block, and starter `profile/` files ([profile.md](profile.md)) |
| `templates/resume/` | The print stylesheet `jobsearch render-resume` uses |
| `guides/` | Reference the agents read, such as the showing-value guide |
| `scripts/` | Repository tooling: the commit message check, the eval builder, the filter evaluation and the seed list check |
| `tests/` | pytest suite. Recorded fixtures, no network |
| `evals/` | `claude plugin eval` cases |
| `examples/candidate/` | A fictional candidate's workspace |

`agents/` holds only agent files, because the plugin loader reads every Markdown file there as an agent.
