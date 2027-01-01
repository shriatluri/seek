# Maya Torres: new-grad software engineer

You graduate in May. You have one internship, a couple of projects people use, and no idea which of ten thousand startups is worth your first two years.

| | |
|---|---|
| Looking for | software engineer, backend engineer, founding engineer, full stack engineer |
| Experience | New grad or new to the field |
| Where | New York, San Francisco |
| Wants | First engineering job at a startup small enough to own something |
| Rules out | ad tech |

## What makes it hard

- Senior roles drown out the few that want you, and half the "entry level" ones ask for three years.
- You cannot tell a strong startup from a good landing page.
- You apply through the form and hear nothing.

## How seek helps you

- **Keeps what you can get.** It reads the public new-grad lists as well as startup boards, drops internships, and takes 30 points or more off a job that asks for three years.
- **Judges the company like an early investor would**: who backs it, the founders, revenue, how much upside is left. Each part shows where it came from, and what is unknown says unknown.
- **Gets you past the form.** Pick a job and it finds the founder or recruiter, a work address with a label for how sure it is, and a draft that leads with your project closest to that job.

## What you say

> Set up seek for me.

It opens your page and asks for your resume and what you want. You answer once:

> Here's my resume: ~/Documents/resume.pdf. New grad software engineer roles, New York or San Francisco. I can start in June. No ad tech.

Your first matches show up in seconds. While the rest come in, it asks you to approve three lines about your work.

## What you get

![Maya's page: the agent's three picks, each with a reason and a doubt](page.webp)

| Pick | Why | Doubt |
|---|---|---|
| Larkfield | Farms already pay for it, the CEO has done this before, and it is hiring new grads on purpose. | 34 people is small: ask who would mentor you. |
| Oatmint | You would be one of the first engineers, next to two founders who have built together before. | Only 90 customers so far; it is early. |
| Kestrelry | My hunch: the hardest engineering on this list, and the early career title is real. | City contracts move slowly. |

The companies here are invented, like Maya. A real scan with Maya's targets on 1 January 2027 found 626 openings at 250 companies.

## What it will not do

Big companies hire new grads through their own sites, and seek does not read those. Use it next to your campus listings, not instead of them.

## Try it

- Watch it: `seek demo maya`. Nothing real is read, stored or sent.
- See real openings for someone like Maya, kept apart from your own data. From the seek folder (`~/.seek`, or your clone):

  ```sh
  SEEK_PROFILE="$PWD/personas/maya-new-grad-engineer/profile.json" SEEK_DATA=/tmp/seek-maya bin/seek scan
  SEEK_PROFILE="$PWD/personas/maya-new-grad-engineer/profile.json" SEEK_DATA=/tmp/seek-maya bin/seek open
  ```

- Is this you? Tell your agent "set up seek for me" and give it your own resume. [profile.json](profile.json) shows
  what a filled-in profile looks like; do not copy it, because drafts repeat it in your name.
