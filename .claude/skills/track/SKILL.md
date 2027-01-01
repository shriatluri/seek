---
name: track
description: Keep the job-search pipeline current. Use when the operator says they sent a message, got a reply or a bounce, applied, got an interview, an offer or a rejection, wants to skip postings, or asks "where do things stand", "what's in progress", "who do I need to follow up with".
---

# Track the pipeline

State lives in `data/seek.db`; change it only through the `seek` CLI.

## Recording what happened

| The operator says | Command |
|---|---|
| "I sent it to Jane" | `seek sent <job-id> <person-id>` (sets a follow-up 5 days out; `--follow-up N` to change, `--channel linkedin` if it was not email) |
| "She replied" | `seek outcome <job-id> <person-id> replied` |
| "It bounced" | `seek outcome <job-id> <person-id> bounced` (also marks the address invalid) |
| "No reply, moving on" | `seek outcome <job-id> <person-id> no_reply` |
| "I applied" | `seek track applied <job-id>` |
| "Got an interview" / "offer" / "rejected" | `seek track interviewing <job-id>`, `offer`, `rejected` |
| "Not interested in these" | `seek track skipped <id> <id> ...` |

Add `--note "..."` to `seek track` for anything worth remembering (who they spoke to,
what the next step is, the date). Notes are appended with the day's date.

For an offer, also use the `offers` skill to keep its terms and the day to decide by, if they want to.

If you do not know the ids, find them first: `seek jobs --company "<name>" --min-score 0` (every role at that company),
then `seek show <job-id>` for the person ids. Do not guess an id.

## Reporting where things stand

- `seek digest --all` for new matches, postings in progress, and follow-ups that are due.
- `seek outreach` for every draft and sent message with its status.
- `seek jobs --status interviewing --min-score 0 --flat` (or any status) for one stage.

When asked for a status, answer in this order: anything needing action today (follow-ups
due, replies to answer), then interviews and offers, then what is waiting on someone else.

## After a bounce

A bounce means the pattern was wrong. `seek company show "<company>"` shows the pattern in
use. Try the next person at the company, or run `seek email <person-id>` again with a
provider key set. Do not resend to a variation of the same guess more than once.

## Do not

- Do not mark something sent, applied or replied unless the operator told you it happened.
- A message the operator sent with the Send button in `seek ui` is recorded already (`seek
  outreach` shows it as sent). Only replies and bounces to it still need recording.
- Do not delete rows from the database to tidy up; use `skipped`.
