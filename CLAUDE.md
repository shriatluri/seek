# seek

A personal job-search toolkit: it finds startup roles, the people behind each posting, a
work address with an honest confidence label, and a first-touch draft. It never sends mail.

Everything runs through one CLI, `bin/seek` (Python 3.9+, standard library only, no install).
State is one SQLite file at `data/seek.db`. Run `bin/seek doctor` first in a new checkout.

## Operating it (for an agent doing the job search)

Use the skills in `.claude/skills/`:

- `find-jobs`: scan sources, triage the shortlist, write the digest.
- `reach`: one posting in; recruiter, hiring manager or founder, address and draft out.
- `track`: record what was sent, replies, bounces and application status.

Add `--json` to any command for structured output. List commands omit descriptions on
purpose; `seek show <id> --json` and `seek context <id>` carry the full text.

## Rules that do not bend

1. **Nothing is sent.** No command sends email and no agent may send one on the operator's
   behalf. Drafts are text. The operator sends from their own mailbox, then `seek sent` records it.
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

## Working on the code

- Layout: `seek/sources/` (job sources), `seek/people/` (who to contact), `seek/emails/`
  (address finding and checking), `seek/pipeline.py` (the two workflows), `seek/cli.py`.
- Every source returns postings in the shape documented in `seek/sources/__init__.py`.
  A new source is one module that returns that shape plus a line in `pipeline.scan`.
- A posting that lives on a Greenhouse, Lever, Ashby or Workable page gets the uid
  `<ats>:<board>:<job id>` whichever source found it (`vc.job_uid`). Keep that true in new
  sources, or the same opening is stored twice.
- Respect each site's robots.txt and crawl delay. `seek/sources/vc.py` explains one case where
  that rules out the convenient endpoint.
- Tests: `python3 -m unittest discover -s tests -t .` They run offline; `tests/support.py`
  replaces the network with a function that fails the test.
- No third-party dependencies. If a change seems to need one, find another way.
- Keep to Python 3.9 syntax (the launcher uses whatever `python3` is on the box).
- After changing scoring, run `bin/seek rescore`.
