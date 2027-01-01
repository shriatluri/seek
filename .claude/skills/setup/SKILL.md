---
name: setup
description: First-time setup of seek, the startup job-search toolkit - create the person's profile with them, run the first scan and bring them to their page of matches. Also opens that page later. Use for "set up seek", "open seek", "open my job page", "get me started with seek", "create my seek account", "finish setting up seek", right after seek was installed, or when `seek doctor` says the profile is missing.
---

# Set up seek

The operator answers a few questions in one message or two; you do everything else. They watch it happen
on their page, which shows three steps (you, the job boards, your matches) and turns into their
dashboard when the first scan is done. There is no account to sign up for: theirs is a profile and a
database on this computer.

If they only asked to open seek, run `seek open`, say where the page is, and stop.

Otherwise `seek setup` shows each step and what is next. Start at the first one not done; never redo one.

1. **Open the page.** `seek open`, then `seek doctor`. Python, the database and the network must pass. The
   profile fails until step 2, and lines marked `off` are optional: do not bring them up now. If a command
   cannot reach the network or write its files, your own sandbox is probably blocking it; ask the operator
   to allow network access and writes to the seek folder.

2. **Create the profile.** Ask for everything in one message, in about this shape, and wait:

   > Your page is open and fills in as we go. To start I need two things:
   > 1. Your resume: a file path, or paste it. (LinkedIn saved as a PDF helps too, if you have it.)
   > 2. What you want: which roles (any kind: engineering, design, marketing, sales, operations), your
   >    level or years of experience, which cities or remote, when you can start, and anything that
   >    rules a job out.
   >
   > It all stays on this computer, apart from what I read to help you.

   Then follow the `build-profile` skill, but only as far as a first scan needs: name, roles, level,
   cities, and three lines on their best work in the resume's own words. Merge what the resume says as
   soon as you have read it, so the page shows it. Show the three lines and ask for a yes before you
   merge them, and ask only about what is still missing. If they have no resume at hand, just talk.
   Do not search their files for one.

3. **Scan.** As soon as the profile step is done, start `seek scan --quiet --json` in the background and
   say so in one line: the page shows its progress, all of it takes several minutes, and the first
   matches appear within a few. If you cannot run things in the background, or long commands are cut
   off, go one source at a time: `seek scan --sources simplify`, then `hn`, `yc`, `vc`, `boards`.
   While it runs, go on with the questions `seek profile check` still has, three at most in a message. Stop
   when they have had enough; a profile with gaps works.

4. **Hand over.** When the scan is done, `seek open`. Name the best three matches, each with why it fits and
   one honest doubt, as the `find-jobs` skill says, and ask if the order looks right. If not, fix the
   targets. Then close with what they can do, in a few lines:
   - On the page: shortlist what they like, skip what they don't. `seek` in a terminal, or asking you to
     "open seek", brings it back.
   - To you: "find me jobs", "how good is <company>", "who do I contact about <posting>".
   - One offer, not done unasked: your own picks every weekday morning (the `live-rankings` skill), if you
     can run on a schedule.

## Do not

- Do not invent a profile to get past a step, and do not copy `profile.example.json`: its text is made up.
- Do not run `seek reach` or look anyone up during setup.
- Do not ask for an API key or a password, and do not sign them up for anything. The optional keys and
  sending from their own Gmail are in the README, for later, if they ask.
