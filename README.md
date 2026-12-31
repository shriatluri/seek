# seek

A job-search toolkit for one person looking for startup roles. It finds postings that fit
your profile, the people behind each one, a work address with a label saying how sure it
is, and a first-touch draft. It never sends anything.

It is a single command-line tool with no dependencies (Python 3.9+, standard library),
built to be driven by you or by a coding agent. Everything works without API keys.

## Start

```sh
git clone https://github.com/shriatluri/seek.git && cd seek
cp profile.example.json profile.json     # then fill it in: roles, level, cities, pitch
bin/seek doctor                          # checks Python, the profile, network, mail port, keys
bin/seek boards seed                     # watch a starter list of startup job boards
bin/seek vcs seed                        # watch 70 venture firms' portfolio job boards
bin/seek scan                            # about ten minutes the first time
bin/seek jobs                            # the shortlist, best match first
bin/seek reach ID                        # one posting: people, addresses, drafts
```

`reach` also takes a posting URL (Greenhouse, Lever, Ashby, Workable, ycombinator.com,
a Hacker News comment, or any page that carries schema.org job data).

## What it does

**Finds jobs** from sources that need no login: Y Combinator company pages, the portfolio
job boards of venture firms, the monthly Hacker News Who is Hiring thread, public new-grad
lists, and the job boards of companies you choose to watch. Each posting gets a score from
0 to 100 and the reasons for it: role, level, location, your interests, company stage, age.

**Finds the people.** In order: founders and the hiring manager named on a YC posting,
contacts printed in the posting, addresses the company publishes on its own site, and
then, only if you set keys, Hunter and Apollo.

**Finds the address.** It builds the likely addresses from the person's name and the
company's domain and asks the company's mail server whether each one exists, ending the
session before any message is sent. Paid lookups are a fallback.

**Writes a draft** from your pitch and the posting. A coding agent can rewrite it with the
`reach` skill; you send it from your own mailbox.

**Keeps the pipeline**: what you sent, replies, bounces, follow-ups due, application status.

## Venture firms' portfolio boards

Most venture firms publish their portfolio companies' openings on a hosted board
(jobs.accel.com, jobs.sequoiacap.com, portfoliojobs.a16z.com and so on). `seek vcs seed`
watches 70 of them; `seek vcs add <host>` adds another and works out its platform.

- These boards hold tens of thousands of postings, so each is asked a few narrow questions
  built from your profile (engineering roles, your level, early-stage companies) instead of
  being read in full.
- A posting there is usually a link to the company's own Greenhouse, Lever, Ashby or Workable
  page. seek stores it under that page's identity, so one opening listed by three investors
  and by the company itself is one row, marked "backed by" all three.
- When a posting fits, the company's own board joins your watchlist (`seek boards list` marks
  these), so later scans read every opening there and notice when one closes. Turn this off
  with `SEEK_AUTO_WATCH=0`; a board you remove is not added back.

What it does not see: boards on the Getro platform return only the 20 newest matches per
question, so an older opening there is found only if it is still among those. Firms that
keep a hand-built page (Greylock, Initialized) or put the board behind a sign-in (First
Round) are not read; watch the companies you care about there with `seek boards add`.

## How sure is an address

Every address carries one status, and seek never rounds up.

| Status | Meaning |
|---|---|
| `verified` | The mail server or a provider confirmed the mailbox exists |
| `published` | The company printed the address on its posting or site |
| `accept_all` | The pattern is plausible but the domain accepts any address; only a send confirms it |
| `guess` | The most common pattern, not checked |
| `unknown` | No address found, or none that could be checked |
| `invalid` | The server rejected it, or it bounced |

Many startups on Google Workspace accept every address, so `accept_all` is common. The mail
server check needs outbound port 25, which most home connections allow and most cloud
hosts block; `seek doctor` reports which you have. Without it, pattern addresses stay `guess`.

## Commands

| | |
|---|---|
| `seek scan [--sources yc,hn,simplify,vc,boards]` | Read sources, score, store matches |
| `seek jobs [--status new] [--since DAYS] [--company X]` | List postings |
| `seek show <id>` | One posting with its people and outreach |
| `seek add <url>` or `seek add --company X --title Y` | Add a posting yourself |
| `seek reach <id-or-url> [--free] [--count N]` | People, addresses and drafts for one posting |
| `seek add-person <job> --name "..." --title "..."` | Add a contact you found yourself |
| `seek email <person-id>` / `seek verify <address>` | Find or check one address |
| `seek context <job>` / `seek draft <job> [<person> --subject .. --body-file ..]` | Read or rewrite drafts |
| `seek sent <job> <person>` / `seek outcome <job> <person> replied` | Record what happened |
| `seek track applied <job>` | Set a posting's status |
| `seek digest [--all]` | Markdown summary: new matches, in progress, follow-ups due |
| `seek boards add "<company>"` | Watch a company's job board |
| `seek vcs list` / `seek vcs add <host>` | The venture firms' portfolio boards being read |
| `seek company set-domain "<company>" <domain>` | Correct a wrong email domain |
| `seek rescore` | Re-score after editing the profile |
| `seek ledger` | Paid provider calls and credits |

Add `--json` to most commands for structured output. `reach` also writes `summary.md`,
`drafts.md` and `recruiters.csv` under `data/runs/`.

## Optional keys

Copy `.env.example` to `.env`. With `HUNTER_API_KEY` or `APOLLO_API_KEY` set, seek can
name recruiters at companies that publish nothing, and confirm addresses on domains that
accept everything. Paid calls run only after the free steps fail, stop at a daily cap
(10 credits per provider unless you change it), and are listed by `seek ledger`. `--free`
forbids them for one run.

## Using it from Claude Code

Open the checkout in Claude Code. `CLAUDE.md` gives the rules, and three skills in
`.claude/skills/` carry the procedures:

- `find-jobs`: scan, triage the shortlist, report.
- `reach`: one posting to people, addresses and rewritten drafts.
- `track`: record sends, replies and status; report where things stand.

## Rules built in

- Nothing is sent, by the tool or by an agent using it.
- Work addresses only: at the company's domain, or published by the company for hiring.
- Every address is reported with its status.
- Low volume: one posting at a time, a handful a day.
- `profile.json`, `.env` and `data/` stay on your machine and out of git.

## Layout and tests

```
seek/sources/    job sources (ATS boards, VC portfolio boards, YC, HN, new-grad lists, single URLs)
seek/people/     who to contact, and ranking them
seek/emails/     patterns, DNS, the mail-server check, the provider waterfall
seek/pipeline.py scan and reach
seek/cli.py      the commands
```

```sh
python3 -m unittest discover -s tests -t .     # offline; the network is blocked in tests
```
