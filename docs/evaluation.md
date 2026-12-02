# How the filters are measured

`jobsearch find` drops most of the roles it fetches. A role dropped by mistake never shows up, so nobody notices it's missing. Unit tests only prove the code does what its authors meant. They can't show what the authors didn't think of. So the filters are also measured against real postings.

## The method

`scripts/filter_eval.py` does the measuring. It needs the network and isn't run in CI.

1. **Collect.** Fetch every board in the seed list, about 38,000 postings, and keep only their titles, locations and pay lines. Posting text isn't kept, so no real person's name ends up in the corpus. The corpus lives in a gitignored folder.
2. **Sample.** Draw random titles, locations and pay lines, plus groups of titles that the duplicate check would merge into one role.
3. **Label independently.** Separate agents label the samples without seeing the code. They judge each title against eight varied search profiles (software, data science, ML, SRE, engineering management, product, design and sales), and each location against four people in different places with different remote rules. They work out each posting's yearly base pay. When a careful person couldn't decide, the label is "unsure" and the item isn't scored.
4. **Score.** Compare the code with the labels. Report recall (the share of wanted roles kept) and precision (the share of kept roles that were wanted), and list every disagreement.
5. **Fix causes, then measure on fresh data.** Fixes target general causes, never strings from the sample. The final numbers come from a second sample the fixes never saw.

## What it found, and what changed

| Area | Before | After, on the fresh sample |
|---|---|---|
| Titles, recall | 79% with one title per search | 91% to 100% with title variants |
| Locations, recall / precision (person in New York) | 98% / 77% | 100% / 91% |
| Locations, recall / precision (remote, US) | 77% / 49% | 97% / 88% |
| Pay, yearly figure within 2% | 94% | 97% |
| Duplicate merges that hid a different role | 11 of 80 | 1 of 80 |

The lessons became design rules:

- **Lists of domain knowledge in code don't scale.** An abbreviation list for titles (SWE, SRE, TPM) changed nothing measurable, because the misses were real synonyms ("iOS Engineer" for a software engineer), not abbreviations. Titles now match a list of variants that Claude proposes at setup and the user approves. The code only normalizes spelling.
- **When the rules can't tell, ask, don't guess.** No city table covers the world. A location the rules don't recognize is now marked uncertain, and Claude judges each distinct one, instead of the code keeping or dropping it silently.
- **Normalization must keep every script.** Stripping non-Latin text made different Korean and Japanese titles look identical, so one of them was hidden as a duplicate.
- **Misses cost more than extra roles.** An extra role costs Claude a moment to rate it. A missed role is invisible. The filters are tuned for recall.

## Doubt, answered once

The first round left a pattern. Wherever a filter lacks knowledge, it still has to keep or drop, and Claude's judgments were made each run and then forgotten. So the filters now share one mechanism: **the CLI flags doubt mechanically, Claude answers a small question, and the stored answer applies from then on.** Roles in doubt are held out of the shortlist and asked about, never dropped.

- **Titles.** An entry found in a title as a phrase is a match. All of its words present but not as a phrase is a check, which Claude judges from the title alone. Across 700 labeled titles, phrase matches were 95% right (189 of 198) and loose matches 27% right (17 of 63), yet loose matches held 84% of the wrong keeps. Titles Claude rejects are recorded as skipped, so they don't return. An entry written as `"=Platform Engineer"` matches only as a phrase, for entries whose loose matches are rarely wanted.
- **Locations.** "Uncertain" mixed two questions: real places the tables lack, which are concentrated (three town names carried 77% of one profile's uncertain jobs), and remote roles that don't say where, best answered by where the company's other postings are. Claude records facts, not verdicts: a place's country, state and metro, or a company's remote countries. The CLI checks them against the tables and keeps them in the workspace's `learned.toml`, where the user can read and correct them.
- **Pay.** A figure is marked doubtful when the ranges in the user's currency give more than one distinct yearly figure, or when it was read as yearly from text with a shorter period word. A doubtful figure below the floor holds the role, and Claude records the figure it reads. The tier word lists are frozen: each new list entry fixed one posting.

Pay is scored by decisions, not figures: a misread figure costs something only when it drops a wanted role without asking. Title precision is reported two ways: with Claude's judgments of the loose matches, and with every loose match kept, as the code did before.

| Measure | First sample | Second sample | Third sample |
|---|---|---|---|
| Titles, recall | 94% | 95% | not drawn |
| Titles, precision with checks judged / all kept (before) | 96% / 82% | 96% / 75% | not drawn |
| Pay, figures flagged as doubtful | 14% (34 of 250) | 15% (23 of 150) | 18% (27 of 150) |
| Pay, unflagged figures right | 100% | 100% | 99% (122 of 123) |
| Pay, wanted roles dropped without a flag, at 100k, 150k and 200k | 0, 0, 0 | 0, 0, 0 (without flags: 0, 1, 0) | 0, 0, 0 (without flags: 0, 1, 2) |
| Pay, roles asked about at 100k, 150k and 200k | 3, 6, 22 of 221 | 2, 5, 11 of 134 | 1, 8, 17 of 138 |

The pay signals were chosen after reading the second sample's misses, so the third sample was drawn fresh, excluding both earlier ones. Its labels were written by the person implementing the signals, so they aren't independent. It found two mechanical grammar bugs, now fixed: a period after each amount of a range ("$24.50/hr - $33/hr") and a comma before "to". Its flag rate is above the 15% target, mostly from postings listing several tiers or both base and OTE, but a flag costs a question only when the figure falls below the floor.

Asking costs little. On a first search of the whole corpus, six simulated users had 43 to 388 title checks, about 37 tokens each, and then 1 to 16 places, companies or pay readings to answer, under 4,000 tokens in all. The fit rater reads a whole posting for each role, a median of 6,300 characters, so a title rejected early saves more than its question costs. A later search asks only about new postings.

## Running it

```sh
python3 scripts/filter_eval.py collect
python3 scripts/filter_eval.py sample
python3 scripts/filter_eval.py profiles   # what labelers judge against
# write labels to .eval/labels/*.jsonl
python3 scripts/filter_eval.py score --variants path/to/variants.json
```

To draw a fresh sample that leaves out earlier ones, point `JOBSEARCH_EVAL_DIR` at a new gitignored folder holding a copy of `jobs.jsonl`, and pass `--exclude` for each earlier folder.

Rerun it after changing title, location or pay rules. Add each real miss you fix as a regression test, written with fictional names.
