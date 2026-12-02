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
# Standard answers

## Work authorization
US citizen. No sponsorship needed, now or later.

## Location
Live in Columbus, OH. Open to remote in the US, or hybrid in Columbus.

## Salary
$170,000 base. When a form asks for a range: $165,000 to $190,000.

## Start date
Three weeks after an offer.

## Relocation
Not looking to relocate.

### Resume
# Avery Quinn
Columbus, OH | avery.quinn@example.com | [github.com/avery-example](https://github.com/avery-example)

## Experience

### Senior Software Engineer, Globex
Mar 2023 to present | Remote

- Led the move of invoicing to an event-driven design, cutting failed invoices 43% in six months
- Built the self-serve billing dashboard, used by 12,480 customer accounts each month
- Designed retry and idempotency rules that ended duplicate charges after their rollout in 2024
- Mentored 3 engineers through their first on-call rotations

### Software Engineer, Initech
Jun 2021 to Feb 2023 | Columbus, OH

- Built the nightly report pipeline in Python and PostgreSQL, serving 40 internal teams
- Added CI checks that took deploys from weekly to three times a week

### Software Engineer, Vandelay Industries
Jul 2020 to May 2021 | Columbus, OH

- Maintained the order intake service in Java

## Education

### B.S. Computer Science, Lakeview State University
2016 to 2020

## Skills

Python, Go, PostgreSQL, Kafka, AWS, Terraform, event-driven systems, payments and billing

### Facts
# Facts

## Globex (Senior Software Engineer, Mar 2023 to present)

- Invoicing redesign: failed invoices down 43%, from 2,310 to 1,317 a month, measured Q1 to Q3 2024. I led it with 4 engineers and 1 designer. I wasn't their manager.
- Billing dashboard: 12,480 customer accounts used it each month, as of October 2025. Accounts, not individual users.
- Duplicate charges: 0 reported after the retry and idempotency rules rolled out in June 2024, down from about 20 a month before.
- Mentoring: 3 engineers through their first on-call rotations, 2024 to 2025.
- On-call: primary for the billing service about one week in six.

## Initech (Software Engineer, Jun 2021 to Feb 2023)

- Report pipeline: served 40 internal teams, nightly.
- CI checks: deploys went from weekly to three times a week, in 2022. The team's change, my design.

## Vandelay Industries (Software Engineer, Jul 2020 to May 2021)

- Maintained the order intake service in Java. No notable numbers.

## Totals

- Professional experience since July 2020, all in backend software.

## Not to claim

- Never managed people directly. Led projects and mentored.
- No Rust or Kubernetes in production.

### Rules
# Rules

- Use American spelling.
- Say "I" for my own work and "we" for team results.
- [resume] Keep it to one page. Cut Vandelay's bullets first.
- [answers] Under 150 words unless the form asks for more.
- [answers] Answer the question asked, then stop.
- [company: Hooli] Don't mention that Initech was a Hooli customer.

## The posting

# Senior Backend Engineer, Payments

- Company: Hooli
- Link: https://jobs.example.com/hooli/payments-123
- Location: Remote, US
- Team: Payments Platform

Hooli's Payments Platform team moves money for 2 million small businesses. We're hiring a senior backend engineer to own reliability for our invoicing and payouts services.

## What you'll do

- Own the reliability of invoicing and payouts, from design reviews to on-call
- Design idempotent APIs and retry strategies for money movement
- Work with finance and support to turn incidents into fixes that stay fixed

## What we're looking for

- 8+ years building backend systems in production
- Experience with payments, billing or other systems where correctness matters
- Python or Go, PostgreSQL, and event-driven architecture
- Kubernetes experience is a plus

## Pay

The base salary range for this role is $175,000 to $215,000 USD.
