---
name: rate-companies
description: Look up how good a company is (founders, traction, revenue, funding, valuation) and store it as sourced facts so the ranking improves. Use for "is this company any good", "why is X ranked there", "research these companies", "fix the blind spots", "X is ranked too high/low", or when `seek company research` lists companies near the top that little is known about.
---

# Rate companies

seek scores a company 0 to 100 on six parts: investors, talent, product-market fit, numbers,
momentum and upside. The score comes from stored facts. You find facts; you never set a score.

1. **Pick.** `seek company research --limit 10 --json` lists the companies where looking
   something up is most likely to change the list. Or use the company the operator named:
   `seek company show "<name>"` prints each part with its evidence and what is missing.

2. **Look up.** Two or three public articles per company usually do: the latest funding story,
   the founders' background, revenue or customers. Open the page; do not rely on a search
   summary. Respect robots.txt. Do not use LinkedIn. Check it is the same company, not a namesake.

3. **Write a file** and store it with `seek company facts "<name>" --file facts.json`:

   ```json
   {"facts": [
     {"metric": "valuation", "value": 1300000000, "text": "The Series B valued Larkfield at $1.3 billion",
      "url": "https://...", "date": "2026-11-11", "kind": "reported"},
     {"metric": "round", "value": 100000000, "stage": "series b", "text": "Raised $100 million ...", "...": "..."},
     {"metric": "investor", "value": "General Catalyst", "led": true, "text": "General Catalyst led ...", "...": "..."},
     {"metric": "founder", "value": "exit", "text": "The CEO sold his last company to New Relic", "...": "..."}
   ]}
   ```

   - Numbers: `revenue`, `revenue_growth` and `headcount_growth` (multiple over 12 months: 3 means
     tripled), `round`, `total_raised`, `valuation`, `team_size`, `founded`, `customers`, `users`,
     `retention` (percent), `github_stars`. The text must state the figure.
   - `founder`: `exit`, `renowned`, `repeat`, `elite`, `research` or `domain`. `team`: `renowned`,
     `elite` or `mixed`. `FOUNDER_LEVELS` and `TEAM_LEVELS` in `seek/facts.py` say what each means.
   - `investor`, `stage`, `named_customers` (comma separated).
   - `setback`: `founder_left`, `lost_traction`, `revenue_fell`, `down_round`, `layoffs`.
     `exit`: `acquired`, `public`, `shut_down`. Record bad news as readily as good.
   - `kind` is `reported` when a third party says it and `claimed` when the company does.

   The command refuses the whole file if one fact fails and says why. Fix the fact; do not bend it.

4. **Report** the new score, what moved it and what is still unknown. A wrong fact goes with
   `seek company drop-fact "<name>" <id>`.

Do not store facts about people beyond their professional background, and never an email
address or a phone number. Work a handful of companies at a time.
