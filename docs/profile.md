# The profile

Every application is written from your profile. It lives in `profile/` in your workspace, as five Markdown files you edit by hand. Your profile and rules win over the plugin's defaults.

| File | Holds |
|---|---|
| `resume.md` | Your base resume. Each application tailors a copy. |
| `facts.md` | Stories, numbers and details beyond the resume, with what each number counts. |
| `answers.md` | Standard answers: work authorization, location, salary, start date. |
| `voice.md` | Writing samples, approved wording and words to avoid. |
| `rules.md` | Writing rules, each with where it applies. |

Text inside HTML comments (`<!-- ... -->`) is ignored everywhere: by `jobsearch context`, by the claim check and by the resume renderer. The starter files keep their guidance and a fictional example in comments, so the example never counts as yours. A file with only headings and comments counts as not filled in yet.

## Facts and framing

Facts must trace to `resume.md`, `facts.md` or `answers.md`. Employers, titles, dates, numbers, degrees, tools, team sizes and user counts are all facts. Framing is open: which facts lead, the wording, rounding a number toward the less impressive figure ("12,480 users" becomes "12K+ users", but 310 ms never becomes "under 300 ms"), and describing the same work at a higher or lower level.

Two checks run on every draft:

- `jobsearch check-claims`, the numeric check described below.
- The claim tracer agent, which checks everything else, such as titles, tools and whether a number counts what the draft says it counts.

An untraced claim goes to you as a question. Your answer is saved to the profile, usually to `facts.md`, so the next draft can use it.

## File formats

### resume.md

Plain Markdown in the subset the renderer reads:

```markdown
# Avery Quinn
Columbus, OH | avery.quinn@example.com | [github.com/avery-example](https://github.com/avery-example)

## Experience

### Senior Software Engineer, Globex
Mar 2021 to present | Remote

- Grew the self-serve dashboard to 12,480 monthly active users
```

- `#` is your name, on the first line. The paragraph under it is the contact line.
- `##` starts a section, `###` a role or degree, and `####` a sub-heading such as a team.
- The line right under a `###` holds dates and place.
- Bullets start with `-`, `*` or `+`. One level of nesting works: indent the inner bullets.
- Inline: `**bold**`, `*italic*`, `***both***`, `[links](https://example.com)` and `<https://example.com>`. Links other than `http`, `https`, `mailto` and `tel` are kept as plain text.
- Two trailing spaces or a trailing backslash make a line break. `---` is a horizontal rule.

### facts.md

Group facts under a heading per job or project, one fact per bullet. Say what each number counts, and where and when it was measured:

```markdown
## Globex (Senior Software Engineer, Mar 2021 to present)

- Self-serve dashboard: 12,480 monthly active users in Oct 2024, from product analytics.
- Billing redesign: failed invoices down 43%, from 2,310 to 1,317 a month.

## Not to claim

- Never managed people directly; I led projects.
```

A "Not to claim" section tells the claim tracer what to stop.

### answers.md

One heading per question, with the answer under it:

```markdown
## Work authorization
Authorized to work in the US. No sponsorship needed, now or later.

## Salary
$165,000 base. When a form asks for a range: $160,000 to $185,000.
```

Numbers here count as facts, so a salary in an answer traces to this file.

### voice.md

Optional. Drafts read as plain, direct writing without it. Three headings: `## Samples` for things you wrote and liked, to match your tone, `## Approved wording` for phrases drafts can reuse as written, and `## Avoid` for words you never want in your name.

### rules.md

One rule per list item. A rule can start with a scope in square brackets. A rule with no scope applies everywhere.

```markdown
- Use American spelling.
- [resume] Keep it to one page.
- [answers] Under 150 words unless the form asks for more.
- [resume, answers] Say "I", not "we", for my own work.
- [company: Initech] Don't mention the Globex acquisition talks.
- [answers, company: Initech] Mention the Initech conference talk.
```

The scope is a comma-separated list:

- **Kinds of writing:** `resume` or `answers`. Common variants work too: `cv`, `application`, `questions`, `forms`, and a trailing `only`, as in `[resume only]`.
- **Employers:** `company: NAME` or `employer: NAME`. Repeat it for more than one employer. Names match the way the tracker matches companies, so `Initech, Inc.` matches `Initech`. Write a name without commas.
- **Everywhere:** `all` or `everywhere`, the same as no scope.

A rule applies when its kinds include the writing being done (or it names none) and its employers include the one being written to (or it names none). `[answers, company: Initech]` is for answers to Initech's questions only.

A scope with a word the parser doesn't know, such as `[cover letters]`, applies everywhere, and `jobsearch context` warns about it with its line number. Applying a rule too widely is safer than dropping it.

Indented lines under a rule continue it. A paragraph outside a list is a rule too, so nothing you write is dropped. A rule that starts with a link, `[text](url)`, has no scope.

## Commands

### jobsearch context

```sh
jobsearch context --for resume|answers [--company NAME] [--json]
```

Assembles the profile into one block for a writing agent. It starts with a precedence note saying your profile and rules win over the plugin's defaults, then lists the rules that apply, then the files for that kind of writing:

| `--for` | Files, in order |
|---|---|
| `resume` | resume, facts, voice |
| `answers` | answers, resume, facts, voice |

Each rule shows where it applies. Warnings list missing files, files not filled in yet and scopes the parser didn't understand. With `--json`, the output has `precedence`, `rules` (text, `applies_to`, line), `sections` (name, path, `filled`, text) and `warnings`.

### jobsearch prepare

```sh
jobsearch prepare <application-id> [--refresh] [--json]
```

Creates `applications/<id>-<company>-<title>/`, records it in `applications.folder`, and writes:

- `posting.md`: a copy of the posting text that `jobsearch find` saved under `postings/`. Without a saved copy, the text comes from the board and is saved under `postings/` too.
- `questions.md`: the posting's application questions, each with its label, required flag, type and options, grouped into application, location, compliance and demographic sections.

What each board exposes:

| Board | Questions |
|---|---|
| Greenhouse | Yes. The public job endpoint with `questions=true` returns the whole form. |
| Lever | No. Its postings API documentation lists custom questions among what it doesn't expose. |
| Ashby | No. Its public job posting API has no form fields. |

For Lever, Ashby and postings on other sites, `questions.md` says the questions weren't read and links to the application form, rather than guessing.

Running `prepare` again is safe. Files already in the folder are kept, because you or the apply skill may have edited them, and nothing is fetched. `--refresh` fetches the posting again and rewrites both files. A failed fetch never replaces a file that's already there.

### jobsearch check-claims

```sh
jobsearch check-claims <draft-file> [--for resume|answers] [--posting FILE] [--json]
```

Checks that every number in a draft traces to a number in `resume.md`, `facts.md` or `answers.md`. Without `--json` it prints a summary of the untraced numbers. With `--json` it prints:

- `untraced`: each number that didn't trace, with its line, kind, the line's text and the three closest profile numbers of the same kind, each with its file and line.
- `traced`: each number that did, with the profile number it matched.
- `ignored`: numbers skipped as structure, each with a reason.
- `missing`: profile files that don't exist.
- `ok`: true when nothing is untraced.

Untraced numbers are questions for you, not errors, so the command exits with 0 either way. `--posting` adds a file whose numbers also count as traced, such as a posting an answer cites. It can be given more than once.

How numbers match:

- **Rounding down.** A draft number traces when it equals a profile number, or rounds one down to a multiple of a power of ten, or of 5 or 25 times one, and stays within 25% of it. "12K+" and "10K" trace to 12,480. "15K", "12.5K" and "11K" don't. "45+" traces to 47, but "2" doesn't trace to 3.
- **Rounding up a little.** After "nearly", "almost", "close to", "just under" or "approaching", rounding up by less than 10% is allowed: "nearly 13K" traces to 12,480. "About" and "around" don't say which way, so they're held to rounding down.
- **Suffixes.** `K`, `M`, `MM`, `B`, `bn`, "thousand", "million" and "billion" scale a number. A `+` doesn't change it.
- **Kinds.** Percentages match percentages ("40%" traces to "43%"), and multiples match multiples: "3x", "3 times", "3-fold", "threefold" and "tripled" are all 3x. "Halved" is 50%. A percentage never traces to a count.
- **Words.** Number words from "two" to "ninety-nine", with an optional scale ("two million"), are numbers. "One" isn't, because it's rarely a claim.
- **Dates.** Years match exactly. Ranges such as "2019–2023", "2019 - 2023" and "2019-23" give both years. A month and year, written "Mar 2021", "March 2021", "03/2021" or "2021-03", needs that month and year in the profile. A year alone traces to any date in that year.

What's ignored, with the reason in the output:

- List numbering at the start of a line, such as `1.` or `2)`.
- Numbers in links, URLs and email addresses.
- Phone numbers: runs with ten or more digits.
- Names with digits, such as S3, EC2, K8s, Q3, 2FA and 5G.
- Idioms: 24/7, 1:1, 1-on-1, 401(k), two-factor and similar.
- Times of day ("2pm", "10:30") and dates without a year ("Dec 9", "the 11th"), which are scheduling, not claims.

The check knows that a number exists in the profile, not what it counts. "12K users" traces to "12,480 users", and it would also trace to "12,480 reports". The claim tracer agent checks the meaning.

### jobsearch render-resume

```sh
jobsearch render-resume <resume.md> --out <file.pdf> [--paper letter|a4] [--css FILE] [--json]
```

Converts the resume to HTML with the print stylesheet in `templates/resume/`, writes the HTML next to the PDF, and prints it to PDF with a headless Chromium-based browser, without a header or footer. It reports the page count and warns when the resume runs past one page.

The browser is the first found of:

1. The `JOBSEARCH_BROWSER` environment variable.
2. Chrome, Chromium, Edge or Brave in the usual places: `/Applications` and `~/Applications` on macOS, the `PATH` and `/snap/bin` on Linux, and the program folders on Windows.

With no browser, the command writes the HTML and tells you to open it and print it to PDF with headers and footers off.

The paper defaults to Letter in the US and Canada and A4 elsewhere, from `location.country`. The stylesheet is one column of plain text in standard fonts, with no tables, icons or generated text, so applicant tracking systems read it as written. To use your own, such as one with smaller type that keeps a long resume on one page, save it as `profile/resume.css`: every render uses it. `--css` picks a different file for one render.
