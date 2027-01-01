---
name: build-profile
description: Build or update the operator's profile from their resume, their LinkedIn profile and a short conversation. Use for "build my profile", "set up my profile", "update my profile", "here's my resume", "here's my LinkedIn", "I changed my mind about what I want", "add this project", or when `seek profile check` reports gaps. Everything else in seek (which postings match, what a draft says) reads this profile.
---

# Build the profile

The profile is `profile.json` in the seek checkout. It has a record of the person (education,
experience, projects, skills, preferences) and the parts the tool acts on (targets, exclusions,
the pitch used in drafts). `seek profile check` says what is missing and which question would
fill it. Your job is to fill it from documents first and conversation second.

You never edit `profile.json` directly. You write a JSON fragment to a file and run
`seek profile merge <file>`, which validates it, keeps the previous version, and re-scores
stored postings when targets change.

## 1. See where things stand

`seek profile check --json` and `seek profile summary`. If the profile is already mostly
complete, say what is there and ask what they want to change instead of starting over.

## 2. Read the documents

Ask for whatever has not been read yet (`counts.sources` in the check lists what has):

- **Resume.** A file path. Read the file yourself.
- **LinkedIn.** The site blocks automated reading, so ask for one of: the profile saved as a PDF
  (their profile page, More, Save to PDF), the text of the page pasted in, or the data export.
  Use it for what a resume leaves out: exact dates, every role, the headline, the About text.
- **Their site or GitHub**, if the profile has the links. Fetch the public pages.

Turn what you read into a fragment and merge it. Rules for this step:

- **Only what the sources say.** No inferred dates, no rounded-up numbers, no skill they did
  not list or visibly use. If two sources disagree (a title, a date), ask which is right.
- **Keep their wording** in highlights, trimmed, with the number left in.
- One `experience` entry per role. `kind` is one of `internship`, `full_time`, `part_time`,
  `founder`, `research`, `contract`, `other`. Dates as `YYYY-MM`.
- Each highlight is `{"text": ..., "skills": [...], "tags": [...]}`. Tags are the plain words
  a job posting would use for that work (`backend`, `inference`, `data pipeline`), lower case.
- Record what you read: `"sources": [{"kind": "resume", "ref": "<file name>", "read_on": "<date>"}]`.
  Use the kinds `resume`, `linkedin`, `site`, `github`.
- Lists replace what was there, so send a list whole (all of `experience`, not one new role).
  `answers` and `sources` are the exceptions: entries are added.

Then show them `seek profile summary` and ask one question: "Is anything here wrong or missing?"

## 3. Talk

Run `seek profile check --json` again and work through `questions`, plus anything a document
cannot answer. Keep it a conversation, not a form:

- At most three questions in one message. Say why you are asking when it is not obvious.
- Go in this order, and skip what is already answered:
  1. **What they want.** Roles, level, when they can start, where, what kind of company,
     and the sentence "what would make a job the right one". This decides everything else.
  2. **What rules a job out**, and what it must have.
  3. **The work.** For each role or project that has no number or no clear result, ask for it.
     Ask which three things they would lead with.
  4. **How they want to sound**: the one-sentence introduction, the subject-line tagline, what
     a first email should ask for.
- Offer a draft for anything hard to write cold ("here is an introduction from your resume;
  change what is off") instead of asking them to compose it.
- Save what they say as you go: `seek profile answer "<question>" "<their words>"`. Keep
  their words; do not tidy them into something they did not say.
- Stop when the check is clean, or when they have had enough. A profile with gaps still works.

## 4. Derive the working parts

From the record and their answers, write and merge:

- `targets`: `roles` (title phrases to match, lower case), `levels` (`intern`, `new_grad`, `experienced`),
  `years` (whole years of experience, with `experienced`),
  `locations`, `remote_ok`, `us_only`, `interests` (words that would appear in a company's
  description), `skills`, `stages` (funding stages they want, as the boards spell them: `seed`,
  `series a`, `series b`), `max_team_size`, `min_score`, `companies` (companies they named as
  ones they want), `investor_tiers` (only where they disagree with `seek/investor_tiers.json`:
  `{"Some Fund": "F"}`, tiers S A B C F).
- `exclude`: `title` words, `companies`, `keywords`. Only hard rules they stated.
- `preferences`: `summary`, `company_stage`, `must_haves`, `dealbreakers`. Write `[]` for the
  last two when they said "none", so the check knows the question was asked.
- `pitch`: `tagline`, `intro`, `proof` (three to six lines, each a highlight in first person
  with its number and `tags`), `link`, `ask`. Every proof line must trace to a highlight.

Show them these before merging: they are claims made in their name.

If they mention an offer they already hold, keep it with the `offers` skill, not in the profile.

## 5. Show what changed

After a merge that touches targets, the command reports how many stored postings were
re-scored. Run `seek jobs --status new --limit 10` and show the top of the list. Ask whether
the order looks right; if not, the fix is usually a target or an exclusion, so change it with
`seek profile set <field.path> <value>` and look again.

## Rules

- The profile is personal. It stays in `profile.json` on this machine (gitignored). Do not
  paste it into anything public, and do not send it to a service to "enrich" it.
- No home address, phone number, date of birth, or anything about other people.
- Never state something about the operator that no source or answer supports.
