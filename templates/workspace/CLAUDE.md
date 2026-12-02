## Job search workspace

This folder is a job search run with the jobsearch plugin. Its skills run as `/jobsearch:<skill>`.

- **The tracker changes only through the `jobsearch` CLI.** Use its commands to record roles, statuses and notes, and its `--json` output to read them. Don't open `jobsearch.db` with other tools, so every change goes through the same checks.
- **The user decides what gets submitted.** Claude fills application forms and presses Submit only on one the user names.
- **Facts come from `profile/`, framing is open.** Employers, dates, titles, numbers and tools must trace to the profile. How they're worded for each role is a choice. When a fact isn't there, ask, and save the answer to the profile.
- **The user's own rules win.** Rules written outside this section, and in `profile/rules.md`, override the plugin's general defaults.
