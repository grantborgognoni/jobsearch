# The tracker

The tracker is a SQLite file, `jobsearch.db`, in your workspace. The `jobsearch` CLI is its only writer, so every change passes the same checks and lands in the history.

## Roles and postings

A **role** is a job at a company. A **posting** is one place the role was seen: a job board, a LinkedIn link, an import or a manual entry.

The same job often shows up in several places, and treating each one as a new job would offer you roles you've already applied to. So a new posting is matched to an existing role when it has:

1. the same source and ID as a posting seen before,
2. the same normalized URL, without tracking parameters, `www.` or a trailing slash, or
3. the same company and normalized title, such as "Sr. Software Engineer" and "Senior Software Engineer".

## Applications, statuses and notes

Each role has at most one **application**. Its status moves along a path:

```
found -> approved -> applied -> screen -> interview -> offer
```

Moving forward can skip stages. An application can also close as `skipped`, `rejected`, `withdrawn` or `no_response`. Two closed statuses can reopen: `skipped` when you change your mind, and `no_response` when they reply after all. Any other move, such as going backward, is a correction and needs a note saying why.

`limits.applications_per_company` caps your open applications at one company, so you don't flood one employer. The cap is checked only when a role is approved, since that's where you decide. Recording what already happened, such as an application sent before you started tracking or a reply after `no_response`, is never refused.

The **events** table is the history. It holds two kinds of event:

- A **status event** moves an application to a new status. A database trigger updates `applications.status` from it, so the status always matches the history.
- A **note** records something that happened along the way, such as a recruiter's call. It never changes a status.

Events are append-only. A mistake is fixed by recording a new event, not by editing an old one. `jobsearch doctor` reports any application whose status doesn't match its latest status event.

## Details and fields of your own

`jobsearch set <id> field=value` changes an application's details: its fit, title, location, workplace and pay. Two more record how the application went out, so `jobsearch status` can compare what gets replies:

- `channel`: how it was sent. One of `company_form` (the company's own form or job board), `direct_email` (an email to someone at the company), `hn_email` (an email to a poster in Hacker News' "Who is hiring?" thread), `agency_inbound` (an agency recruiter who reached out first), `referral`, `linkedin_easy_apply` and `other`. Spellings such as `Direct Email` or `direct-email` are stored as `direct_email`; anything else is refused.
- `resume`: the version of the base resume, `profile/resume.md`, that the application's resume was tailored from. `jobsearch resume-version` names it from a hash of the file's content, such as `base-1a2b3c4d`, so it changes only when the resume does. Any other label, such as `base-2026-11-30`, works too.

`jobsearch status` counts sent applications by channel and by resume version: how many were sent, how many reached a screen or later at any point in their history, how many were rejected and how many are still waiting for a reply. An application counts as sent once it reaches `applied` or a later stage, or closes as `rejected` or `no_response`.

Any other lowercase name, such as `referrer`, is a field of your own. Channel, resume and your own fields are stored in the `application_fields` table, so a channel or resume recorded as a field of your own before they were built in still counts. `jobsearch list --json` shows `channel` and `resume` with each application, and your own fields under `fields`. An empty value clears a field, and every change is written to the history as a note.

## Dates

Columns ending in `_at` are UTC timestamps the CLI records. Columns ending in `_on` are local calendar dates: the day something happened, as you would say it. `jobsearch status` counts business days between `_on` dates to find applications that have gone quiet.

## Schema changes

Migrations live in `jobsearch/migrations/` as numbered SQL files. The CLI applies any pending ones when it opens the database, each in its own transaction, and backs up the database to `backups/` first. A migration that has shipped is never edited. Add a new one instead.

Fixed lists of values, such as statuses and job boards, are checked in Python (`jobsearch/model.py`) instead of SQL, so adding a value doesn't need a table rebuild.
