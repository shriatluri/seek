---
name: find-jobs
description: Scan job sources for roles that fit the operator's profile and report the best new ones. Use for "find jobs", "scan for roles", "what's new", "job digest", "anything good today", "check the VC boards", or a scheduled daily run. Reads YC company pages, venture firms' portfolio job boards, Hacker News Who is Hiring, new-grad lists and watched company boards, scores them against profile.json, and returns a ranked shortlist with reasons.
---

# Find jobs

All data comes from the `seek` CLI (`bin/seek` in the seek checkout, or `seek` on PATH).
Scanning is free: no keys, no credits.

## Steps

1. **Check the setup once per session.** `seek doctor`. If the profile check fails, stop
   scanning and use the `setup` skill first.

2. **Scan.** `seek scan --quiet --json`
   - Sources: `yc` (the 250 best-fitting hiring YC companies), `hn` (latest Who is Hiring
     thread), `simplify` (new-grad lists), `vc` (venture firms' portfolio boards), `boards`
     (watched company boards). Pick with `--sources yc,hn`.
   - A cold scan takes two to three minutes: the sources are read at the same time, each at the pace its
     site allows. Matches are stored as they are found, so `seek jobs` and the page have some within
     seconds. Later runs the same day use the cache. `--yc-limit 0` reads every hiring YC company (slow,
     rarely needed).
   - The `vc` result may list `watched`: company boards it added to the watchlist because a
     posting there matched. Mention them in one line; they are read in the same scan.
   - The result has `new_match_count` and `new_matches`: postings stored for the first time
     at or above the profile's `min_score`.

3. **Read the shortlist.** `seek jobs --status new --since 1 --json` for today's, or
   `seek jobs --status new --limit 40 --json` for everything unreviewed. The list is by
   company, best company first: each entry has the company's `score` (its best role), `why`
   (who backs it, with each investor's tier, its stage and how hard it is hiring), its
   `assessment` (six parts, the evidence, and how much is known) and its `roles`, each with a score, the reasons behind it, and how many contacts are already known.
   A company shows its best three roles; `more_roles` counts the rest, and
   `seek jobs --company "<name>"` lists them all. `--flat` gives one row per posting.

   Most of a score is the company. When `coverage` is under about 35%, say that little is known
   about it instead of calling it strong; the `rate-companies` skill fills such gaps. Many postings found through a venture firm's board have no description yet, so
   their level is unknown until you open them.

4. **Judge the top of the list yourself.** The role part of the score is keyword matching; you are
   the backstop. For each candidate worth a closer look, `seek show <id>` prints the description.
   Check three things the scorer cannot:
   - **Level.** A neutral title can hide "5+ years required". The operator's level is in
     `profile.json` (`targets.levels`, `graduation`). A level mismatch is a miss, not a near miss.
   - **What the company does**, against `targets.interests`.
   - **Staleness.** A posting open for many months at a tiny company may be evergreen or dead.
     Say so instead of dropping it.

5. **Clear the misses.** `seek track skipped <id> <id> ...` for the ones you ruled out, so
   they stop appearing. Add `--note "why"` when the reason would help next time.

6. **Report.** Lead with the count, then the best five to eight, each with: role, company,
   one line on what the company does, location, pay if listed, why it fits, the job id, and
   the link. End with what you skipped and why in one line. `seek digest` prints a ready-made
   markdown version if you want a starting point.

## Widening or narrowing

- The operator wants a specific company watched: `seek boards add "<Company>"` finds its
  public board (Greenhouse, Lever, Ashby, Workable). `seek boards list` shows what is watched.
- The operator names a venture firm: `seek vcs add <its job board host>` (for example
  `jobs.accel.com`); `seek vcs list` shows the firms already read. If the command says the
  page is not a board it can read, watch the firm's companies one by one with `boards add`.
- A role they found elsewhere: `seek add <posting-url>`, or
  `seek add --company "<name>" --title "<role>" --url <link>` when the page cannot be read.
- Results are off (wrong level, wrong city, noisy titles): ask, then change the target with
  `seek profile set <field.path> <value>`, which re-scores. Say what you changed and why.

## Do not

- Do not run `seek reach` here. Finding people is a separate step the operator chooses per posting.
- Do not present a score as a judgment. Say what matched.
