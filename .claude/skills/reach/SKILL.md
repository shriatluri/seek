---
name: reach
description: Turn one job posting into the people hiring for it, a work email for each with an honest confidence label, and a first-touch draft. Use for "who is hiring for this job", "find the recruiter", "get the hiring manager's email", "reach out about this role", "draft a note to the founder", or when given a job posting URL or a seek job id. Never sends anything.
---

# Reach the people behind a posting

In: a seek job id, or a posting URL (Greenhouse, Lever, Ashby, Workable, ycombinator.com,
Hacker News, LinkedIn, or any page with a schema.org JobPosting). Out: who to write to,
their address and how sure it is, and a draft the operator can send themselves.

## Steps

1. **Run the pipeline.** `seek reach <id-or-url> --json`
   It reads the posting, resolves the company's email domain, finds people (free sources
   first), looks up addresses for the best two, writes drafts, and saves
   `summary.md`, `drafts.md` and `recruiters.csv` under `data/runs/`.
   - `--free` forbids paid providers for this run.
   - `--count 3` looks up more people. Keep it small.
   - A LinkedIn URL can fail with HTTP 429. Then add the posting by hand:
     `seek add --company "<name>" --title "<role>" --url <link>` and reach that id.

2. **Read the result before you say anything.** In the JSON:
   - `company.domain` and `company.domain_source`. If the source is `guess` or
     `name_suggest`, confirm the domain against the company's site. Fix a wrong one with
     `seek company set-domain "<company>" <domain>`, then run reach again.
   - `people[]`: role is `recruiter`, `hiring_manager`, `founder`, `team` or `generic`
     (a shared inbox such as jobs@).
   - `targets[]`: each lookup's `status` and the `steps` that produced it.

3. **Know what each status means, and report it in these words.**

   | Status | Meaning | What to tell the operator |
   |---|---|---|
   | `verified` | A mail server or provider confirmed the mailbox exists | Safe to send |
   | `published` | The company printed this address on its posting or site | Safe to send |
   | `accept_all` | Right pattern, but the domain accepts any address | Likely right; only a send confirms |
   | `guess` | Most likely pattern, nothing checked | May bounce |
   | `unknown` | No address, or one nobody could confirm | Use LinkedIn or the application form |

   Never upgrade a status. Many startup domains are `accept_all`; say so plainly.

4. **If nobody was found** (common for companies that are not in YC and have no keys set):
   - Search the web for the person, for example `"<Company>" recruiter` or
     `"<Company>" "head of engineering"`, and read the company's team or about page.
   - Save who you find: `seek add-person <job-id> --name "Full Name" --title "Their Title"`
     (add `--linkedin <url>` when you have it). Use only names from public professional pages.
   - Then `seek email <person-id>` to look up the address.
   - Tell the operator when a result came from your own search, and from where.

5. **Rewrite the drafts.** The stored draft is a correct template, not a finished note.
   `seek context <job-id>` gives you the posting text, the people, and the operator's pitch.
   For each person, write four or five sentences:
   1. The role by its exact title, and why you are writing to this person in particular.
   2. Who the operator is, in one line.
   3. One thing they built that matches a must-have in the posting, in the posting's own
      words where they fit. Pick from `me.pitch.proof`, or from a highlight under
      `me.experience` or `me.projects` when one fits better; never invent an accomplishment.
   4. One link.
   5. One question that is easy to answer.

   A founder gets a note about the company and the work. A recruiter gets level, start date
   and fit stated up front. Keep it plain: no flattery, no "I hope this finds you well".
   Save it: `seek draft <job-id> <person-id> --subject "..." --body-file <path>`.

6. **Hand back.** Show a short table (person, title, role, address, status), each draft in
   full with its warning line if it has one, the provider calls from `ledger` (or "no paid
   calls"), and the path to `drafts.md`. Close with the next command:
   `seek sent <job-id> <person-id>` once they have sent it.

## Hard limits

- **Never send.** Not through a mail tool, not through an MCP connector, not with the
  operator's say-so inferred from context. If a mail connector is available and the operator
  explicitly asks, you may create a *draft* in their mailbox, never a sent message.
- **Work addresses only.** If the only address you can find is personal, leave it out and
  point to LinkedIn instead.
- **One posting at a time.** Do not batch reach across the shortlist.
- **Spend.** Paid calls stop at the daily caps. If a cap stops a lookup, report that
  instead of working around it.
