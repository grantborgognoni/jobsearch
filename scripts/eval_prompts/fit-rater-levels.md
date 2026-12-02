---
runs: 2
max_turns: 10
allowed_tools: [Agent, Read]
tags: [fit]
---

Use the jobsearch:fit-rater agent to rate these two roles for me. Give it my profile and both postings; it has no files to read. Reply with the agent's JSON lines exactly as it returned them, and nothing else.

## My profile

### Resume
{{file:profile/resume.md}}

### Facts
{{file:profile/facts.md}}

## Role 1

{{file:postings/hooli-payments.md}}

## Role 2

# Staff Research Scientist, Speech

- Company: Globex Labs
- Location: Remote, US

Lead research on speech recognition models. Requires a PhD in machine learning or a related field, a record of first-author publications at top venues, and experience training large acoustic models on GPU clusters.
