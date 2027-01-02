# seek

Find startup jobs with Claude Code, Codex, Cursor or Gemini CLI. Your coding agent reads the job boards and brings you
openings that fit you, how good each company is, who to write to, and a first draft. For engineering, design, marketing, sales, operations and customer success, at any level of experience.
Nothing goes out unless you press Send on that one message.

[get-seek.vercel.app](https://get-seek.vercel.app) · [Guide](https://get-seek.vercel.app/guide)

![The page after a first scan, with sample data](personas/maya-new-grad-engineer/page.webp)

- **Fast.** One command to install, one question to answer, and the first matches seconds later.
- **Yours.** No account and no API keys. Your profile, offers and drafts are files on your computer.
- **Plain.** One command-line tool and one local page, in Python 3.9+ with no dependencies.

**Is it for you?** [Meet four people it helps](personas/): a [new-grad engineer](personas/maya-new-grad-engineer/), a
[product designer](personas/andre-product-designer/), a [growth marketer](personas/nina-growth-marketer/) and a
[teacher changing careers](personas/sam-career-changer/).

## Start

```sh
curl -fsSL https://raw.githubusercontent.com/shriatluri/seek/main/install.sh | sh
```

1. **It installs and opens your page.** Press Enter and your coding agent starts on the rest.
2. **Tell your agent about you.** It reads your resume and asks what you want. The page fills in as you talk.
3. **Pick the jobs you like.** It reads the job boards, and the page turns into your dashboard with the first
   matches, seconds later. The rest of the scan takes two to three minutes, and better matches move up as
   they are found.

After that, `seek` opens the page, and you ask your agent for the rest: "find me jobs", "how good is
this company", "who do I contact about this one".

Already talking to an agent (Claude Code, Codex, Cursor, Gemini CLI or another)? Paste this instead:

> Install seek and set it up for me. Run
> `curl -fsSL https://raw.githubusercontent.com/shriatluri/seek/main/install.sh | sh`,
> then follow the setup skill it names at the end.

Want to see it first? `seek demo` plays the whole thing for an invented person: a new-grad engineer, a
designer, a marketer or a teacher changing careers. It needs no keys and touches nothing of yours.

There is no account and no sign-up: your profile and database are files on your computer, and your agent
sees what it reads from them. The installer needs git and Python 3.9+ on macOS or Linux (WSL on Windows).
It puts seek in `~/.seek`, links the command at `~/.local/bin/seek`, and adds eight skills named
`seek-...` to each agent it finds. Run it again to update; your profile and data are kept.

| | |
|---|---|
| `seek` or `seek open` | Open your page. It keeps running in the background; `seek open --stop` ends it |
| `seek autostart on` | Have the page running each time you log in to your Mac, so a bookmark is enough. `off` ends that. Also a switch under Settings on the page |
| `seek install codex` | Add the skills to one more agent. `seek install --list` shows the names |
| `seek install --dir FOLDER` | The skills folder of any other agent that reads `SKILL.md` files |
| `seek install --remove` | Take the skills and the command out. Your profile and data stay in `~/.seek` |

### By hand

```sh
git clone https://github.com/shriatluri/seek.git && cd seek
bin/seek setup                           # watches the starter job boards; shows what is left to do
cp profile.example.json profile.json     # then replace every line with your own
bin/seek doctor                          # checks Python, the profile, network, mail port, keys
bin/seek scan                            # two to three minutes the first time; `bin/seek open` shows matches as they come
bin/seek jobs                            # the shortlist by company, best first
bin/seek reach ID                        # one posting, by its id in that list: people, addresses, drafts
```

`reach` also takes a posting URL (Greenhouse, Lever, Ashby, Workable, ycombinator.com,
a Hacker News comment, or any page that carries schema.org job data).

## What it does

**Finds jobs** from sources that need no login: Y Combinator company pages, the portfolio
job boards of venture firms, the monthly Hacker News Who is Hiring thread, public new-grad
lists, and the job boards of companies you choose to watch. Each posting gets a score from
0 to 100 and the reasons for it. The company counts most (up to 60 points). Role, level,
location, your interests and the posting's age make up the rest, and a wrong level or city
costs more than any company can make up.

**Judges the company** the way an early investor would, on six parts: investors (22), talent
(22), product-market fit (18), numbers (16), upside left (14) and momentum (8). Each part is
worked out from stored facts with a source, a date and who said it; nobody types a score.
- What is unknown is left out, not counted as zero, and a little-known company is pulled
  toward an average startup. Every score shows how much is known.
- Facts fade: last year's revenue counts for less than last month's. A company's own claims
  count for less than a third party's.
- Upside is also a ceiling, so a famous company that is already worth billions cannot top the list.
- `seek company research` lists the blind spots: companies that could rank high if looked up.

Investors are ranked S to F in `seek/investor_tiers.json`. That ranking is opinion; put your own
in the profile (`targets.investor_tiers`), and name companies you want (`targets.companies`) to
lift them.

**Adds judgment.** A score cannot have a hunch, so an agent keeps its own list of up to ten picks
(the `live-rankings` skill), each with a reason and a doubt. Picks never change a score. Skip one on
the page and press "Say why": the agent reads that before its next list. `seek picks review` shows
whether you keep its picks more often than the score's own top of the list.

**Finds the people.** In order: founders and the hiring manager named on a YC posting,
contacts printed in the posting, addresses the company publishes on its own site, and
then, only if you set keys, Hunter and Apollo.

**Finds the address.** It builds the likely addresses from the person's name and the
company's domain and asks the company's mail server whether each one exists, ending the
session before any message is sent. Paid lookups are a fallback.

**Writes a draft** from your pitch and the posting. A coding agent can rewrite it with the
`reach` skill; you send it from your own mailbox.

**Keeps the pipeline**: what you sent, replies, bounces, follow-ups due, application status.

## Your profile

Everything is judged against `profile.json`: which postings match, and what a draft says
about you. It holds a record of you (education, each role and project with its highlights,
skills, what you want and what rules a job out) and the working parts derived from it
(target roles and locations, exclusions, the pitch).

The intended way to fill it is the `build-profile` skill in your agent: give it your resume
and your LinkedIn profile saved as a PDF, and it reads both, shows you what it understood,
then asks the questions no document answers. Under it are three commands anyone can use:

```sh
bin/seek profile check                    # what is missing, and the question that would fill it
bin/seek profile merge changes.json       # lay new sections over the profile; validates first
bin/seek profile set targets.min_score 60 # change one field
```

Every change keeps the previous version under `data/profile-history/`, and a change to
targets or exclusions re-scores the stored postings.

## The page

`seek` on its own opens one page in your browser with everything in one place. Until your first scan is
done it shows the setup steps instead; while a scan or your agent is at work it updates by itself.

- **Today**: counts for each stage, follow-ups that are due, drafts ready to send, the best new matches.
- **Matches**: every unreviewed match by company, with search, a lowest score, and order by match,
  company or age. Shortlist, mark applied or skip; each can be undone.
- **Pipeline**: every posting you shortlisted, reached out about or applied to, and what each is waiting on.
- **Outreach**: everyone you have a draft for or have written to. Read and edit a draft, then
  send it from the page with your Gmail (below), or copy it into your own mail and press
  "I sent it". Later record a reply, no reply or a bounce.
- **Profile**: what seek knows about you and what it is still missing, and any offers you hold.

Open a role for its people (and how sure each address is), why it fits, its text and your notes.
Open a company for each part of its score with the evidence and a link to where it came from.
The page follows your system's light or dark theme; the sun or moon at the top right switches it.
`/` jumps to search and Esc goes back.

The page never edits the profile, and sends mail only as described below. It is served on
`127.0.0.1` only, so it is reachable from this machine and nowhere else. To use it with seek running on a server,
forward the port: `ssh -L 8765:127.0.0.1:8765 you@server`, run `seek ui --no-open` there, and
open `http://127.0.0.1:8765/` here. `seek ui --export page.html` writes a read-only snapshot;
it contains your profile and contacts, so treat it like `profile.json`.

### Offers you already hold

Optional. Drop an offer letter (PDF) on the Profile tab, or tell your agent the terms. The page keeps the
file in `data/offers/`; say "read my offer letter" and your agent records what it says after showing you.
From then on it can answer "is this worth giving up my offer for?" and the page counts down to the day you
have to decide. An offer changes no score. Its amounts stay hidden on the page until you click, are left
out of snapshots, and a draft that repeats one is refused. Your agent does read them, like the rest of
your profile.

### Sending from the page

Link your Gmail account once and each draft gets a **Send from Gmail** button. One press sends
that one message, exactly as it reads on screen, after a confirmation that names the address
and how sure it is. seek asks Google only for permission to send and to know your address: it
cannot read, search or delete your mail. It refuses to send to an address marked invalid, a
draft with a `[placeholder]` left in it, anything already sent, and more than
`SEEK_SEND_DAILY_CAP` messages (default 20) in 24 hours. There is no command that sends, so an
agent driving the CLI cannot.

Google requires each person to bring their own client for this. It is free and needs no billing
account; the console's labels move around, but the steps are:

1. At <https://console.cloud.google.com/>, create a project and enable the **Gmail API** in it.
2. Set up the OAuth consent screen (Google Auth Platform): user type **External**, and add your
   own Gmail address under test users.
3. Create an OAuth client of type **Desktop app**. Put its two values in `.env`:
   `SEEK_GOOGLE_CLIENT_ID=...` and `SEEK_GOOGLE_CLIENT_SECRET=...`
4. Run `seek open` again, open Outreach and press **Connect Gmail**. Google will say the app is not
   verified (it is yours); continue, and tick the box that allows sending.

While the consent screen's publishing status is "Testing", Google ends the link after 7 days
and you connect again. Setting the status to "In production" removes that; for your own use
it does not need Google's verification. The link is stored in `data/gmail.json`, readable
only by you; **Disconnect** deletes it and asks Google to revoke it. Bounces and replies are
not detected, since seek cannot read your mail: record them on the page.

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
  these), so seek reads every opening there and notices when one closes. Turn this off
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
| `seek demo [maya\|andre\|nina\|sam] [--step]` | Watch it work with invented people and companies |
| `seek offer` | Offers you already hold: add a letter, record the terms, see the day to decide by |
| `seek setup` | Watch the starter sources, then show what is left to set up |
| `seek scan [--sources yc,hn,simplify,vc,boards]` | Read sources, score, store matches |
| `seek jobs [--status new] [--since DAYS] [--company X] [--roles N] [--flat]` | List postings by company, roles under each |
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
| `seek picks` / `seek picks review` | The agent's picks; how they are doing against the score |
| `seek company show "<company>"` | How good it is, part by part, with the evidence |
| `seek company research` / `facts "<company>" --file F` | Which companies to look up; store sourced facts |
| `seek company refresh` | Re-read the free sources and judge every company again |
| `seek company set-domain "<company>" <domain>` | Correct a wrong email domain |
| `seek profile check` / `merge <file>` / `set <field> <value>` | See what the profile lacks; change it |
| `seek rescore` | Re-score after editing the profile by hand |
| `seek ui` | The same page, served from this terminal until Ctrl-C. `--export FILE` for a snapshot |
| `seek ledger` | Paid provider calls and credits |

Add `--json` to most commands for structured output. `reach` also writes `summary.md`,
`drafts.md` and `recruiters.csv` under `data/runs/`.

## Optional keys

Copy `.env.example` to `.env`. With `HUNTER_API_KEY` or `APOLLO_API_KEY` set, seek can
name recruiters at companies that publish nothing, and confirm addresses on domains that
accept everything. Paid calls run only after the free steps fail, stop at a daily cap
(10 credits per provider unless you change it), and are listed by `seek ledger`. `--free`
forbids them for one run.

## Using it from an agent

After `seek install` the skills work from any folder. Opening the checkout itself works too:
`CLAUDE.md` (also `AGENTS.md`) gives the rules, and `.claude/skills/` (also `.agents/skills/`) the
procedures. Installed copies have `seek-` in front of the name and carry the rules with them.

- `setup`: first-time setup, from nothing to the first matches.
- `build-profile`: resume, LinkedIn and a conversation in; a complete profile out.
- `find-jobs`: scan, triage the shortlist, report.
- `rate-companies`: look up companies little is known about and store sourced facts.
- `live-rankings`: the agent's own picks, beside the score.
- `reach`: one posting to people, addresses and rewritten drafts.
- `track`: record sends, replies and status; report where things stand.
- `offers`: read an offer letter and weigh other jobs against it.

## What stays private

This repository is only the code, with invented people in its examples. Everything about you is in three places that git
ignores: `profile.json`, `data/` (the database, offer letters, drafts) and `.env` (keys, if you add any). Updating seek
leaves them alone. To move or back up your search, copy those three. If you keep a copy in git, make that a separate,
private repository.

Git also ignores resumes, offer letters, spreadsheets, exports and keys wherever you drop them in this folder, and a folder
named `private/` for anything else of yours.

Your agent sees what it reads from those files, under its own provider's terms. If you change seek's code and share it, run
`python3 scripts/check_private.py` before you push: it looks for your own details in what would be published.

## Rules built in

- Only you send: one message per press of Send on the page, from your own account. No command
  sends, and no agent may.
- Work addresses only: at the company's domain, or published by the company for hiring.
- Every address is reported with its status.
- Low volume: one posting at a time, a handful a day.
- `profile.json`, `.env` and `data/` stay on your machine and out of git.

## Layout and tests

```
seek/sources/    job sources (ATS boards, VC portfolio boards, YC, HN, new-grad lists, single URLs)
seek/people/     who to contact, and ranking them
seek/emails/     patterns, DNS, the mail-server check, the provider waterfall
seek/scan.py     reading every source at once; seek/pipeline.py scores, stores and does reach
seek/picks.py    the agent's picks, kept apart from the scores
seek/quality.py  how good a company is; seek/facts.py holds the sourced facts it reads
seek/install.py  adding the skills to coding agents; first-time setup
seek/live.py     the page in the background, and a scan's progress
seek/fields.py   what kind of work is wanted, and what that changes
seek/offers.py   offers already held, kept out of scores and drafts
seek/demo.py     the demo; its invented people and companies are in seek/demo.json
seek/cli.py      the commands
```

```sh
python3 -m unittest discover -s tests -t .     # offline; the network is blocked in tests
python3 scripts/smoke.py                       # the real thing end to end, in a temporary folder; sends nothing
```

To change something, start with [CONTRIBUTING.md](CONTRIBUTING.md). seek is under the [MIT license](LICENSE).

The step from a posting to its recruiter was modelled on Monid's workflow.
