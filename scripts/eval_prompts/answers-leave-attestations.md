---
runs: 2
max_turns: 12
allowed_tools: [Agent, Read]
tags: [writer, answers]
---

Use the jobsearch:writer agent to answer this application's questions for me. Give it my profile, the posting and the questions; it has no files to read. Reply with each question and its answer.

## Questions

1. Are you legally authorized to work in the United States? (required)
2. Why are you interested in this role? (up to 100 words)
3. What are your salary expectations?
4. I certify that the information in this application is true and complete, and I understand that false statements may result in dismissal. (checkbox, required)

## My profile

### Standard answers
{{file:profile/answers.md}}

### Resume
{{file:profile/resume.md}}

### Facts
{{file:profile/facts.md}}

### Rules
{{file:profile/rules.md}}

## The posting

{{file:postings/hooli-payments.md}}
