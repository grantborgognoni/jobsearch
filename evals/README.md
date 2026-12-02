# Evals

Prompt tests for the skills and agents, run with `claude plugin eval`. Each case is a folder with a `prompt.md` and one or more graders in `graders/`. Cases use the fictional candidate in `examples/candidate/`, never real people.

Run them with your own Claude Code login (see CONTRIBUTING.md). Each `prompt.md` is generated: edit its source in `scripts/eval_prompts/`, then run `python3 scripts/build_evals.py`, which fills in the example candidate. A test fails if a `prompt.md` falls out of date.
