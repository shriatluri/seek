# seek

A personal job-search toolkit: it finds startup roles, the people behind each posting, a
work address with an honest confidence label, and a first-touch draft. Mail goes out only
when the operator presses Send on one draft in the local page.

Everything runs through one CLI, `bin/seek` (Python 3.9+, standard library only, no install).
State is one SQLite file at `data/seek.db`. Run `bin/seek setup` first in a new checkout.

## Operating it (for an agent doing the job search)

Use the skills in `.claude/skills/`:

- `setup`: first-time setup, from an empty checkout to the first matches.
- `build-profile`: fill or update `profile.json` from a resume, a LinkedIn export and a conversation.
- `find-jobs`: scan sources, triage the shortlist, write the digest.
- `reach`: one posting in; recruiter, hiring manager or founder, address and draft out.
- `rate-companies`: look up companies little is known about and store sourced facts, so the ranking improves.
- `live-rankings`: the agent's own picks, by judgment, beside the score; runs on a schedule and learns from skips.
- `track`: record what was sent, replies, bounces and application status.
- `offers`: read the offers the operator already holds and weigh other jobs against them.

Add `--json` to any command for structured output. List commands omit descriptions on
purpose; `seek show <id> --json` and `seek context <id>` carry the full text.

## Rules that do not bend

1. **Only the operator sends.** No command sends email and no agent may send one, or cause one
   to be sent, on the operator's behalf. Drafts are text. The operator either sends from their
   own mailbox and `seek sent` records it, or presses Send on one draft in `seek ui`, which sends
   that one message from their linked Gmail account and records it. Never add a command, a
   batch, a schedule or an agent path that sends.
2. **Work addresses only.** Addresses at a company domain, or ones the company published for
   hiring. Never look up or store personal emails or phone numbers.
3. **Say how sure an address is.** Report the status exactly as stored: `verified` and
   `published` are known to exist; `accept_all`, `guess` and `unknown` are not. Never present
   a pattern address as confirmed.
4. **Free first, and count the spend.** Paid providers (Hunter, Apollo) run only when keys are
   set, and stop at `SEEK_HUNTER_DAILY_CREDITS` / `SEEK_APOLLO_DAILY_CREDITS`. Use `--free` to
   forbid them for a run. `seek ledger` shows every paid call.
5. **Low volume.** This is one person's job search. Do not loop `reach` over the whole
   shortlist; work the postings the operator picked, a handful a day.
6. **Personal data stays local.** `profile.json`, `.env` and `data/` are gitignored. Never
   commit them or paste their contents into anything public.
7. **The profile says only what the operator said.** Change it through `seek profile merge`,
   `set` or `answer`, from a document they gave or words they used. Never add a claim, a
   number or a skill that no source supports; drafts repeat it in their name.

## Working on the code

- Layout: `seek/sources/` (job sources), `seek/people/` (who to contact), `seek/emails/`
  (address finding and checking), `seek/scan.py` (reading the sources), `seek/pipeline.py` (scoring, storing, and `reach`), `seek/cli.py`.
  `seek/profile.py` scores postings against the profile, and `seek/investors.py` rates who
  backs the company from `seek/investor_tiers.json`. `seek/quality.py` turns the facts in
  `seek/facts.py` into a company's score (pure: no network, no clock but `now`); an unknown part is
  never a zero, every fact carries a source, and no code path accepts a typed score. Keep that.
  An agent's judgment goes in `seek/picks.py`: an ordered list with reasons that changes no score and no
  status, stored with the score's own list so the two can be compared.
  `seek/profile_doc.py` documents the
  profile's shape, checks it for gaps and is the only code that writes it.
  `seek/track.py` holds the two writes that record progress (a posting's status, what happened
  to a message); the CLI and the page both call it.
- `install.sh` fetches the code; `seek/install.py` copies the skills into other agents' folders as
  `seek-<name>`, adding the command's full path and the rules section above (its heading is looked up, so
  keep it). It replaces and removes only files that hold its mark. Write skills so they read the same
  from any folder, and keep `: ` out of their descriptions. `AGENTS.md` and `.agents/skills` are links.
- `seek/scan.py` reads every source at the same time, each on its own thread. `read` runs on that thread and
  only fetches; everything that touches the database runs on the caller's. Keep that. Speed never comes
  out of the spacing `http` keeps per host: more threads may ask more sites at once, never one site more often. Store a
  posting when it is seen and fetch its text afterwards, so the page has something to show in seconds.
- `seek/live.py` keeps the page running in the background (`seek open`) and passes a scan's progress to it
  through `data/scan.json`. Until a few matches are in, or `last_scan` is set, the page shows the setup steps. An open page asks
  `/api/progress` every few seconds, so keep that cheap; it reloads when `ui.mark` changes.
- The first dashboard opens with a tour (`TOUR` in `seek/ui.html`): each step finds one thing on the page and is passed over if it
  is not there, so renaming a `data-k` can quietly drop a step. `tour_seen` in the database keeps it to once. Settings holds
  what belongs to the page and this computer; what someone is looking for stays in the profile, which the page does not edit.
- `seek/autostart.py` has macOS run `seek open` once at login (`seek autostart on`). It starts the same server and must not
  become a second way to keep one alive: `live.start` replaces an old server, and a keep-alive would fight it.
- `seek/offers.py` holds offers in hand. They are private: they change no score, the page is sent no amount
  until one is opened, a snapshot leaves them out, and `seek draft` refuses a text that repeats an amount.
  Every field is optional; do not make one required.
- `seek/fields.py` decides from the target roles whether engineering-only shortcuts apply. Do not assume an
  engineer or a new graduate anywhere else.
- `seek demo` keeps its data under `data/demo/`, offline, and its people and companies are invented. Keep real
  people, companies and investors out of `seek/demo.json`; the page marks it as sample data. Each of its
  people has a folder in `personas/` that says who seek is for.
- This repository is public. Run `python3 scripts/check_private.py` before a push: it looks for the operator's own
  details in the files and new commits, and says where without repeating them.
  If it is unclear whether a file is private, it is: put it in `private/` or add it to `.gitignore`.
- `seek ui` serves `seek/ui.html`, one page with its data written in by `seek/ui.py`. Postings
  are untrusted text: the page builds elements with its `h()` helper and never assembles HTML
  from data. The server answers on 127.0.0.1 only and takes changes only with the token it
  wrote into the page. Keep both true. It must not grow a way to edit the profile.
  The one file it takes is an offer letter, kept unread in `data/offers/` for an agent to read.
  Lists get a company's scores only; `ui.detail` sends the evidence and the posting's text when one
  is opened. Colors are the tokens at the top of the file, defined for light and dark alike, and the
  typefaces in `seek/fonts/` are written into the page, so it loads nothing from outside.
- `seek/gmail.py` is the only code that can send mail, and `sending.send_draft` is its only
  caller, reached only from the page's Send button. The checks in `seek/sending.py` (stored
  work address, not invalid, still a draft, the text the operator saw, no placeholder, daily
  cap, one at a time) are the reason sending is allowed at all; do not loosen them, and never
  call `gmail.send` from the CLI, the pipeline or a test without a fake.
- Every source returns postings in the shape documented in `seek/sources/__init__.py`.
  A new source is one module that returns that shape plus a `Source` class in `seek/scan.py`.
- A posting that lives on a Greenhouse, Lever, Ashby or Workable page gets the uid
  `<ats>:<board>:<job id>` whichever source found it (`vc.job_uid`). Keep that true in new
  sources, or the same opening is stored twice.
- Respect each site's robots.txt and crawl delay. `seek/sources/vc.py` explains one case where
  that rules out the convenient endpoint.
- Tests: `python3 -m unittest discover -s tests -t .` They run offline; `tests/support.py`
  replaces the network with a function that fails the test.
- `scripts/smoke.py` tries the whole of seek on live data in a temporary folder (`--public` tests the published install
  command). Run it before a release; it must never send or spend.
- `site/` is the public landing page, static files on Vercel. Its colors are copies of the tokens in `seek/ui.html`; a test
  compares them. Keep it brief, with invented people only.
- No third-party dependencies. If a change seems to need one, find another way.
- Keep to Python 3.9 syntax (the launcher uses whatever `python3` is on the box).
- After changing scoring, run `bin/seek rescore`.
