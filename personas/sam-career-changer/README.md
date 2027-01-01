# Sam Okafor: teacher moving into customer success

You have taught middle school for five years. You explain hard things to tired people for a living, and no startup resume says so.

| | |
|---|---|
| Looking for | customer success |
| Experience | New grad or new to the field |
| Where | Chicago, Remote |
| Wants | A first startup job where teaching people is the work |
| Rules out | nothing |

## What makes it hard

- Your resume has none of the words a job board searches for.
- You do not know which startups need patience more than a software background.
- Nobody you know works at one.

## How seek helps you

- **Starts from a conversation.** Hand over the resume you have. Your agent asks what you did, keeps your words, and never adds a claim you did not make.
- **Counts you as new to the field.** Jobs that ask for no experience, or a year or two, rank higher.
- **Turns teaching into proof.** "I trained 40 teachers to use a new grading system" goes into the draft to the company that has to train clinics.

## What you say

> Set up seek for me.

It opens your page and asks for your resume and what you want. You answer once:

> I don't have a tech resume, just ~/Documents/sam-teaching.pdf. I've taught middle school for five years and want to move into customer success. Chicago or remote.

Your first matches show up in seconds. While the rest come in, it asks you to approve three lines about your work.

## What you get

![Sam's page: the agent's three picks, each with a reason and a doubt](page.webp)

| Pick | Why | Doubt |
|---|---|---|
| Oatmint | Clinics need patient training, and you would write how it is done. | You would be the whole team at first. |
| Larkfield | An associate role in your city, teaching farmers a product. That is your job already. | Harvest season will be busy. |
| Tidewell | The founders ran a care agency and say they hire for patience. | Remote, so ask how they train new people. |

The companies here are invented, like Sam. A real scan with Sam's targets on 1 January 2027 found 30 openings at 18 companies.

## What it will not do

This is the thinnest list of the four: startup boards carry far more engineering than customer success. Add companies you like with `seek boards add` so their openings are read too.

## Try it

- Watch it: `seek demo sam`. Nothing real is read, stored or sent.
- See real openings for someone like Sam, kept apart from your own data. From the seek folder (`~/.seek`, or your clone):

  ```sh
  SEEK_PROFILE="$PWD/personas/sam-career-changer/profile.json" SEEK_DATA=/tmp/seek-sam bin/seek scan
  SEEK_PROFILE="$PWD/personas/sam-career-changer/profile.json" SEEK_DATA=/tmp/seek-sam bin/seek open
  ```

- Is this you? Tell your agent "set up seek for me" and give it your own resume. [profile.json](profile.json) shows
  what a filled-in profile looks like; do not copy it, because drafts repeat it in your name.
