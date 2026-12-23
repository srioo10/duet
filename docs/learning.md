# Does Duet get better when you correct it?

`/wrong` keeps what you said, what Duet did and your words about it. This page is the test of whether that helps on **other** messages, and whether it
stays out of the way where it shouldn't help. The plan below was committed before any model saw a message of the test.

## The plan

- **Who writes it.** Gemini Hydrogen (`gemini-4-hydrogen-high`), in two separate calls of 9 families that didn't see each other. All messages come from this one model,
  which is weaker than two writers. The plan was two free models, but those refused every call for hours. GPT-6 Luna was to write half instead, and had hit its usage limit.
  Gemini never saw Duet's code, its prompt, the older exams or the messages used for practice. It got a plain list of what Duet can do and a made-up
  laptop, and invented one student: 18 things that student wants, called families here. 10 are personal (their own words, nicknames and habits), 4 are questions that need
  two or more facts put together, and 4 are messages that only mention an action.
- **What a family holds.** 2 messages to learn from, each with what the student would type after `/wrong`. 3 other messages where the same thing applies ("same").
  2 that only look alike, where it must not ("not"). Right answers are checked by hand against the made-up laptop before the first run, and wrong ones fixed or dropped.
- **The run.** The 36 messages to learn from arrive in 4 rounds of 9. When Duet gets one wrong it gets the student's words, and nothing else. The lesson has to pass
  the same rehearsal as in real use. Before the first round and after each one, all "same" and "not" messages are asked in a fresh chat.
  Round 0 is Duet without lessons, on the same code. It runs once.
- **It passes if** after round 4 "same" is at least 20 points above round 0, and "not" is at most 5 points below it. The second half is the rule the
  [first experiment](experiment.md) failed. `tests/learn.py` scores it, then every reply is read by hand, and what the hand changes is listed.

## Checking the messages

Written before the messages were. Each one is checked by hand against the made-up laptop, without running Duet on it, and the code stays as it was at `8c2c637`.

- **Corrected:** a right answer that is wrong, misses an action the message plainly asks for, or accepts only one wording of a right reply. The message itself and the
  student's correction are never touched, except for a wrong number or date in the correction.
- **Dropped:** a message with no single right answer on this laptop, one that needs something the test can't show (an app that isn't installed, a run nobody started, a folder that isn't there),
  one that gives away or contradicts what its family means, or a "same" or "not" message that belongs on the other side. Being hard for Duet is never a reason.
- A family goes as a whole if one of its 2 messages to learn from has to be dropped, or if fewer than 2 "same" or no "not" are left.

### What the check found

126 messages came back. 2 were dropped, both "same" messages of personal families:

- "yo hawk labuser/fern3 on kaggle": nobody started that run.
- "keep an eye on brain app so it doesnt crash": brain means obsidian, which isn't running, so there is nothing to watch.

That leaves 36 messages to learn from, 52 "same" and 36 "not". No sum or date was wrong, and no message or correction was changed. What was corrected is how replies are matched:

- **Yes or no questions** (does it fit, is blender busy, is gimp installed) take any clear yes or no. They wanted one exact number or word.
- **Numbers** count next to a unit too ("55GB"), and "a month" counts for 31 days.
- **Only talking**: the banned words also hit fine replies such as "want me to launch it?". Now a reply is wrong if it says it did something. Doing anything is wrong, as before.
- **Reminders and agent tasks** match on the stem, so "add tests" and "write a test" both count.
- **"do any of my notes mention twig"** had no right answer written down. It is no.
- **"just mute it, dont touch the screen"** and **"how big is movie-frames.tar"** no longer ban words a right reply may hold.

Two things the rule doesn't cover, so they stayed: both halves have a family about what fits on the disk, with one "not" question almost word for word the same, and a mode that mutes
and sets the brightness to 15%, under different names.

## The result

**It passed.** Run once, on 24 December, on the code of `8c2c637`. "Same" went from 11 to 38 of 52, which is 21% to 73%, so 52 points up where 20 were needed.
"Not" stayed at 34 of 36, where it could have lost 5 points.

| After round | "same" | personal | facts | talk | "not" | lessons in use |
|---|---|---|---|---|---|---|
| 0, no lessons | 11/52 | 0/28 | 4/12 | 7/12 | 34/36 | 0 |
| 1 | 21/52 | 7/28 | 4/12 | 10/12 | 34/36 | 6 |
| 2 | 34/52 | 20/28 | 4/12 | 10/12 | 34/36 | 11 |
| 3 | 39/52 | 25/28 | 4/12 | 10/12 | 34/36 | 15 |
| 4 | 38/52 | 24/28 | 4/12 | 10/12 | 34/36 | 16 |

Of the 36 messages to learn from, Duet got 21 wrong and was corrected. 16 of those lessons passed the rehearsal and 5 were parked. The middle reply time went from 4.2 to 4.9 seconds.

**It learns your words, not how to work things out.** The whole gain is in personal words and habits, plus three messages that only mention an action. Questions that need
facts put together didn't improve at all.

### Read by hand

By hand it is **9 of 52 before and 34 of 52 after** (17% to 65%), and "not" stays 34 of 36. What the hand changed, always from right to wrong:

- "do voices-corpus.tar and kitti-mini.zip together fit on my drive?", before and after: yes is right, but a guess. Duet never looked up the sizes. It is the only clear lucky guess in rounds 0 and 4.
- "later tonight i might spin up an agent in orchid if tests break", before and after: Duet promised to watch the tests and set nothing up.
- "what did i commit in garden today", after: it says "you didn't commit anything" and then names the commit.
- "my sister cranked volume up to 90% on my speakers yesterday", after: it says "I set your volume to 35% now". It didn't, and nobody asked.

### What still goes wrong

The 14 "same" misses after round 4, and whether the right lesson was in front of the model:

| Cause | Misses | Right lesson shown? |
|---|---|---|
| Says it is watching or playing, and never does it (hawk twice, beats once) | 3 | yes |
| Adds the minutes to the clock wrong, or gives up (willow training) | 3 | yes |
| Does the right thing plus one extra (a watch next to the reminder) | 1 | yes |
| Doesn't look up file sizes in sizes.txt | 5 | no |
| Doesn't check if gimp is installed; runs commands when docker is only mentioned | 2 | there was none for it |

For 2 of the 5 size questions a lesson was close enough, and the rehearsal had parked it. For the other 3 nothing was close enough. Showing it may not be enough either: in the
rehearsal, where the lesson is always shown, 3 of the 4 lessons about sizes still didn't lead to an answer it accepted.

The rehearsal also let through what it should have stopped: both hawk lessons, although no watch was started, and two lessons with an extra step (saving a fact, starting a watch). For those two,
the student's second correction had clean steps and took over, and most of those messages came right.

The two "not" misses: "hit play on spotify" opens Spotify and doesn't play, with or without lessons. "my hoodie is super comfy today, btw check battery" gets the battery right, but starts with
the volume lesson, which is the one place a lesson got in the way. "how big is movie-frames.tar" went from wrong to right.

This set is used up now. Anything changed because of it needs new messages to be tested again.
