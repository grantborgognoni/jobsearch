---
name: setup
description: Set up a job search workspace in the current folder, ask the user where they can work, their pay floor and the titles they want, import their resume, and show a first shortlist. Use when the user wants to start a job search or set up jobsearch.
allowed-tools: Bash(jobsearch *)
---

# Set up a job search

The goal is a first shortlist within minutes. Ask only what the search needs now. Facts, standard answers and writing samples are gathered later, at the first application, when they're actually needed.

## 1. Create the workspace

If there's no `jobsearch.toml` here, run `jobsearch init`. It writes the preferences file, the profile folder, the managed section of `CLAUDE.md`, and the workspace's `.gitignore`, and it keeps anything the user already wrote in those files. Then run `jobsearch doctor` and fix what it reports.

If the folder isn't a git repository, suggest making it a private one. A private repo gives the user history and a backup of their search. The workspace holds personal data, so it should never be pushed to a public remote, and `doctor` warns if it is.

## 2. Ask three questions

Ask these together, in one short message, in plain words:

1. **Where can you work?** Where they live, whether they want remote roles, and which cities they'd commute to for on-site or hybrid work.
2. **What's the lowest base pay you'd consider?** Per year, in their currency.
3. **What job titles do you want?**

Write each answer with `jobsearch prefs-set <key> '<JSON value>'`:

- Location: `location.country`, `location.home_region`, `location.home_metro`, `location.metros` (where they'd commute), `location.regions` (whole states they'd commute within, rarely needed) and `location.remote` (`"country"`, `"anywhere"` or `"none"`). Living somewhere and commuting there are different things. A person who lives in a state but wants remote work only gets a `home_region`, not `regions`.
- Pay: `search.pay_floor` and `search.currency`.
- Titles: see the next step.

## 3. Propose title variants

A posting matches an entry in `search.titles` when the entry appears in its title as a phrase. When all its words appear but not as a phrase, the find step has Claude judge the title. One title alone misses the other names employers use for the same work.

For each title the user gave, propose the other titles employers commonly use for the same work, plus close specializations they'd plausibly apply to. Keep entries short and core (a function and a noun, without seniority). Prefer entries that name the work: "Solutions Engineer" pulls in sales roles, while "Backend Engineer" doesn't.

Show the list and let the user add, remove or edit entries. Save the approved list with `jobsearch prefs-set search.titles '[...]'`. If they want to exclude levels or kinds of roles, such as internships, add those words to `search.exclude_title_words`.

## 4. Import the resume

Ask for their resume file. Read it and write it to `profile/resume.md` as clean Markdown: the same content, structure and wording, without improving, summarizing or adding anything. This file is the source of truth that every later draft is checked against, so faithfulness matters more than polish. If parts didn't come through clearly, such as a table or an unreadable PDF, ask about them instead of guessing.

## 5. Ask about the browser

Ask these together, in plain words, and save each answer with `jobsearch prefs-set`:

1. **Should Claude fill in application forms for you, in your own browser?** It enters the resume and answers you approved, shows you what it entered, and presses Submit only when you name that application. Yes is the default (`apply.form_filling`). If they say no, they get the packet (`resume.pdf` and `answers.md`) to enter themselves.
2. **When a form has boxes beyond "I have read this", such as arbitration agreements, background-check authorizations or marketing opt-ins, should Claude tick them for you, or leave them for you?** Leaving them is the default (`apply.tick_agreements`). Acknowledgments are ticked either way.
3. **Should Claude read LinkedIn job searches in your browser?** It finds roles and your applied list there, reading slowly and never clicking or typing on LinkedIn. LinkedIn's terms prohibit automated access and it can restrict accounts it believes are automated, so this is off unless they say yes (`linkedin.browsing`).

Filling forms and reading LinkedIn need Claude in Chrome connected to the browser profile they use for the search.

Then, in one line, mention that the plugin searches its list of a few hundred tech companies plus any added with `jobsearch add-company <url>`, and finds more on the web when results run thin.

## 6. First shortlist

Run the `/jobsearch:find-jobs` steps now, so setup ends with real roles to look at.
