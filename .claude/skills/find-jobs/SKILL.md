---
name: find-jobs
description: Scan job sources for roles that fit the operator's profile and report the best new ones. Use for "find jobs", "scan for roles", "what's new", "job digest", "anything good today", or a scheduled daily run. Reads YC company pages, Hacker News Who is Hiring, new-grad lists and watched company boards, scores them against profile.json, and returns a ranked shortlist with reasons.
---

# Find jobs

All data comes from the `seek` CLI (`bin/seek` in the seek checkout, or `seek` on PATH).
Scanning is free: no keys, no credits.

## Steps

1. **Check the setup once per session.** `seek doctor`. If the profile check fails, stop and
   tell the operator to copy `profile.example.json` to `profile.json` and fill it in.

2. **Scan.** `seek scan --quiet --json`
   - Sources: `yc` (the 250 best-fitting hiring YC companies), `hn` (latest Who is Hiring
     thread), `simplify` (new-grad lists), `boards` (watched company boards). Pick with
     `--sources yc,hn`.
   - A cold scan takes about six minutes, mostly YC pages; later runs the same day use the
     cache and take seconds. `--yc-limit 0` reads every hiring YC company (slow, rarely needed).
   - The result has `new_match_count` and `new_matches`: postings stored for the first time
     at or above the profile's `min_score`.

3. **Read the shortlist.** `seek jobs --status new --since 1 --json` for today's, or
   `seek jobs --status new --limit 40 --json` for everything unreviewed. Each row has a
   score, the reasons behind it, and how many contacts are already known.

4. **Judge the top of the list yourself.** The score is keyword matching; you are the
   backstop. For each candidate worth a closer look, `seek show <id>` prints the description.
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
- A role they found elsewhere: `seek add <posting-url>`, or
  `seek add --company "<name>" --title "<role>" --url <link>` when the page cannot be read.
- Results are off (wrong level, wrong city, noisy titles): edit `profile.json`, then
  `seek rescore`. Tell the operator what you changed and why.

## Do not

- Do not run `seek reach` here. Finding people is a separate step the operator chooses per posting.
- Do not present a score as a judgment. Say what matched.
