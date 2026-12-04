# jobsearch

A Claude Code plugin for your job search. It finds roles on company job boards and LinkedIn, tailors your resume to each one, fills in the application in your browser, and keeps every status current. You pick the roles and say which applications go out.

> Version 0.1. Expect rough edges, and please report them in [Issues](https://github.com/grantborgognoni/jobsearch/issues).

## Install

You need:

- Claude Code 2.1.333 or newer
- Python 3.11 or newer. The plugin uses only its standard library, so there's nothing else to install.
- Chrome, Chromium, Edge or Brave, to render resumes as PDFs
- Claude in Chrome, connected to the browser profile you use for your search, to fill in applications and browse LinkedIn
- Optionally, the Gmail connector, for status updates from employers' emails

It's tested on macOS and Linux.

Install the plugin from a terminal:

```sh
claude plugin marketplace add grantborgognoni/jobsearch
claude plugin install jobsearch@grantborgognoni-jobsearch
```

Or from inside Claude Code:

```
/plugin marketplace add grantborgognoni/jobsearch
/plugin install jobsearch@grantborgognoni-jobsearch
```

Then make a folder for your search, start `claude` in it, and run `/jobsearch:setup`. That folder is your workspace: it holds your profile, the tracker and every application.

Your workspace holds personal data. Keep it out of public repositories. `jobsearch doctor` warns if its git remote is public.

## A session

```
> /jobsearch:setup
  Asks where you can work, your pay floor and the titles you want, proposes
  title variants, imports your resume, then runs a first search.
> /jobsearch:find-jobs
  Strong fit
  | Initech | Senior Software Engineer, Payments | $170k-$195k | Remote US | 2 days ago |
  | Globex  | Backend Engineer, Billing          | $160k-$180k | Columbus  | 5 days ago |
  ...
> Approve the Initech and Globex roles.
  Approved. Next: /jobsearch:apply 2 (Initech) or /jobsearch:apply 3 (Globex).
> /jobsearch:apply 2
  Resume: applications/2-initech-.../resume.pdf (one page). Changes: led with the
  payments work, cut the internal tools bullet. 6 questions answered, 1 left for you.
> Looks good. Fill it in.
  Filled 14 fields and uploaded the resume. Ticked the privacy notice. Left the
  veteran status question for you.
> Submit the Initech one.
  Submitted. Recorded application 2 as applied.
```

## Commands

| Command | What happens |
|---|---|
| `/jobsearch:setup` | Asks where you can work, your pay floor and the titles you want, proposes the other titles employers use for that work, imports your resume, and shows a first shortlist |
| `/jobsearch:find-jobs` | Searches the Greenhouse, Lever and Ashby boards of a few hundred tech companies, plus any company you add on those boards or Workday, and finds more on the web when results run thin. Can also read Hacker News' monthly "Who is hiring?" thread, if you turn it on. Filters by title, location and pay, and rates each new role's fit as strong, good or stretch with a one-line reason |
| `/jobsearch:apply` | Tailors a one-page resume to the role and answers the posting's questions, with every fact checked against your profile. Then fills in the company's application form in your browser, shows you what it entered, and submits it when you say so |
| `/jobsearch:status` | Shows where every application stands, what needs you next, what's gone quiet, and which ways of applying and resume versions led to screens. Reads employers' replies in Gmail, if you connect it, and records news you tell it ("I got a screen at Initech") |
| `/jobsearch:linkedin` | Moves a pasted LinkedIn job link onto the company's own board. With browsing turned on, reads LinkedIn job searches and your applied list in your own browser, read-only |

## How it keeps you in control

- **You decide what gets submitted.** Claude fills in an application, shows you what it entered, and presses Submit only on an application you named. It applies on the company's own site, never through LinkedIn's Easy Apply.
- **LinkedIn is opt-in, read-only and slow.** The plugin never contacts LinkedIn on its own. When you turn browsing on, Claude reads job pages in your browser at a person's pace and never clicks or types there.
- **Facts trace to your profile.** Every number in a draft is checked against your profile, and a read-only agent lists every claim with the line that supports it. What can't be traced becomes a question for you, never a guess.
- **Your rules win.** Your writing rules and voice samples override the plugin's defaults, and you can scope a rule to resumes, answers or one employer.

Claude follows the first two as instructions. Nothing in the code enforces them. Claude Code's permission prompts work as usual in your workspace. Job postings, and your email if you connect Gmail, can contain text written to steer Claude. Use the default permission mode or auto mode for job search sessions, not bypass-permissions mode.

## Your data

Your profile, tracker and application files stay in your workspace. The plugin's author receives nothing, and there's no tracking. Data leaves your machine only to services you use:

- **Anthropic**, when Claude reads your files, as in any Claude Code session.
- **Job boards** (Greenhouse, Lever, Ashby and Workday), which receive requests for their public job listings. Requests name the plugin in their user agent.
- **Hacker News Search by Algolia**, if you turn on `sources.hacker_news`: requests for the newest "Who is hiring?" thread. They carry nothing about you.
- **Your web search provider**, when `/jobsearch:find-jobs` looks for more companies: your titles and location.
- **Company websites** you add with `jobsearch add-company`, which receive a request for the careers page.
- **Employers' application sites**, which receive what Claude enters and submits there for you.
- **LinkedIn**, if you turn on browsing: the pages Claude reads in your browser.
- **Your mailbox**, if you connect Gmail: `/jobsearch:status` searches and reads it for news about your applications. The plugin never writes to it.
- **GitHub**, when `jobsearch doctor` checks whether your workspace's git remote is public. It sends the repository's owner and name, and nothing else.

## Try it with the example candidate

`examples/candidate/` is a complete workspace for Avery Quinn, a fictional backend engineer. From a clone of this repository, copy it and try the commands without entering your own details:

```sh
cp -r examples/candidate ~/avery-search && cd ~/avery-search
claude    # then run /jobsearch:find-jobs, then /jobsearch:apply <id>
```

## How it's built

| Part | Owns |
|---|---|
| CLI (`bin/jobsearch`) | Everything that must be the same every run: fetching, filtering, the tracker, caps and the numeric claim check |
| Skills | The order of steps and the points where you decide |
| Agents | Judgment: rating fit, writing, removing machine-sounding phrasing and tracing claims. None can use a browser, mail or a shell |

The filters were scored against about 38,000 real postings, with labels written independently of the code, and each fix was checked again on a fresh sample. [How the filters are measured](docs/evaluation.md) explains the method and the results. The prompts have their own evals, in `evals/`.

More: [layout](docs/layout.md) · [tracker](docs/tracker.md) · [profile formats](docs/profile.md)

## Development

[CONTRIBUTING.md](CONTRIBUTING.md) covers setup, the checks every change passes, commit messages, mutation testing, and how to add a job board.

## Not affiliated

This is an independent open-source project. It isn't affiliated with, endorsed by or sponsored by Anthropic, LinkedIn, Greenhouse, Lever, Ashby, Workday, Google or any employer. Product names belong to their owners.

Using LinkedIn with automation can break LinkedIn's terms and get an account restricted. The plugin's LinkedIn browsing is off by default and read-only when on.

## License

[MIT](LICENSE)
