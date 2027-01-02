---
name: setup
description: First-time setup of seek, the startup job-search toolkit - create the person's profile with them, run the first scan and bring them to their page of matches. Also opens that page later. Use for "set up seek", "open seek", "open my job page", "get me started with seek", "create my seek account", "finish setting up seek", right after seek was installed, or when `seek doctor` says the profile is missing.
---

# Set up seek

The operator answers one message; you do everything else. Aim for matches on their screen within two minutes
of that answer. Their page shows three steps (you, the job boards, your matches) and turns into their
dashboard on its own as soon as the first matches are in. There is no account to sign up for: theirs is
a profile and a database on this computer.

If they only asked to open seek, run `seek open`, say where the page is, and stop.

Otherwise `seek setup` shows each step and what is next. Start at the first one not done; never redo one.
Everything you need is on this page: do not read seek's code or other files to work out the format.

1. **Open the page and ask.** `seek open`, then ask for everything in one message, in about this shape:

   > Your page is open and fills in as we go. To start I need two things:
   > 1. Your resume: a file path, or paste it. (LinkedIn saved as a PDF helps too, if you have it.)
   > 2. What you want: which roles (any kind: engineering, design, marketing, sales, operations), your
   >    level or years of experience, which cities or remote, when you can start, and anything that
   >    rules a job out.
   >
   > It all stays on this computer, apart from what I read to help you.

   If they already told you some of it, ask only for the rest. If they have no resume at hand, just talk; the
   scan needs only a name, roles, a level and places. Do not search their files for a resume.

2. **Save the profile.** One command, with what they gave you in this shape. Leave out what they did not
   say, and never fill a gap with a guess:

   ```sh
   seek profile merge - <<'END'
   {
     "name": "...", "location": "City, ST", "graduation": "May 2027", "start_date": "2027-06",
     "work_authorization": "US citizen", "headline": "...", "links": {"site": "", "github": "", "linkedin": ""},
     "education": [{"school": "...", "degree": "...", "field": "...", "end": "2027-05"}],
     "experience": [{"company": "...", "title": "...", "kind": "full_time", "start": "2024-03", "end": "2026-08",
                     "highlights": [{"text": "their words, number kept", "skills": ["..."], "tags": ["..."]}]}],
     "projects": [{"name": "...", "summary": "...", "highlights": [{"text": "...", "tags": ["..."]}]}],
     "skills": {"languages": ["Python"], "tools": ["Figma"]},
     "targets": {"roles": ["product designer", "founding designer"], "levels": ["experienced"], "years": 4,
                 "locations": ["New York", "NYC", "Brooklyn"], "remote_ok": true, "us_only": true,
                 "interests": ["healthcare"], "skills": ["Figma"]},
     "exclude": {"title": [], "companies": [], "keywords": []},
     "preferences": {"summary": "what they want, in their words"},
     "sources": [{"kind": "resume", "ref": "resume.pdf", "read_on": "2027-01-01"}]
   }
   END
   ```

   - `roles`: lower-case phrases found in job titles. Give the usual names for the same job too (`backend
     engineer`, `software engineer`, `founding engineer`), only for work they asked for.
   - `levels`: `intern`, `new_grad`, `experienced`; `years` is a whole number and goes with `experienced`.
   - `locations`: how postings write the city, short forms included (`San Francisco`, `SF`, `Bay Area`).
   - `us_only`: false only if they want jobs abroad. `interests` are words from a company's description.
   - `exclude`: what they ruled out. For `new_grad` or `intern`, also put the titles above their level in
     `title` (`senior`, `staff`, `principal`, `lead`, `manager`, `director`, `head`, `vp`) and tell them so.
     Under about six years of experience, offer to leave out `staff`, `principal`, `head` and `director`.
   - `skills` groups: `languages`, `frameworks`, `infrastructure`, `ml`, `tools`; anything else goes in `tools`.
   - `kind`: `internship`, `full_time`, `part_time`, `founder`, `research`, `contract`, `other`.

3. **Scan at once.** Do not wait for more answers. Start `seek scan --quiet --json` in the background and say
   so in one line: the page opens on the first matches in under a minute, and the whole scan takes a few. If
   you cannot run things in the background, or long commands are cut off, go one source at a time:
   `seek scan --sources simplify,hn`, then `yc`, then `vc,boards`.

4. **While it runs, finish the profile.** Show them three lines on their best work, in the resume's own words,
   and ask for a yes; drafts use these in their name, so merge them only after it, as
   `{"pitch": {"intro": "I am ...", "proof": [{"text": "I ...", "tags": ["..."]}]}}`. Then ask what
   `seek profile check` still has, three questions at most in a message. Stop when they have had enough; a
   profile with gaps works.

5. **Hand over.** When the scan is done, name the best three matches, each with why it fits and one honest
   doubt, as the `find-jobs` skill says, and ask if the order looks right. If not, fix the targets. Then
   close with what they can do, in a few lines:
   - On the page: a short tour shows where to click. Shortlist what they like, skip what they don't.
     `seek` in a terminal, or asking you to "open seek", brings it back. On a Mac, Settings on the page can
     have it start at login; that is theirs to turn on.
   - To you: "find me jobs", "how good is <company>", "who do I contact about <posting>".
   - One offer, not done unasked: your own picks every weekday morning (the `live-rankings` skill), if you
     can run on a schedule.

## If something does not work

`seek doctor` checks Python, the profile, the database and the network; lines marked `off` are optional, so do
not bring them up now. If a command cannot reach the network or write its files, your own sandbox is probably
blocking it; ask the operator to allow network access and writes to the seek folder.

## Do not

- Do not invent a profile to get past a step, and do not copy `profile.example.json`: its text is made up.
- Do not run `seek reach` or look anyone up during setup.
- Do not ask for an API key or a password, and do not sign them up for anything. The optional keys and
  sending from their own Gmail are in the README, for later, if they ask.
