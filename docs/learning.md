# Does Duet get better when you correct it?

`/wrong` keeps what you said, what Duet did and your words about it. This page is the test of whether that helps on **other** messages, and whether it
stays out of the way where it shouldn't help. The plan below was committed before any model saw a message of the test.

## The plan

- **Who writes it.** Two free models that never saw Duet's code, its prompt or the older exams. They get a plain list of what Duet can do and a made-up
  laptop, and invent one student: 18 things that student wants, called families here. 10 are personal (their own words, nicknames and habits), 4 are questions that need
  two or more facts put together, and 4 are messages that only mention an action.
- **What a family holds.** 2 messages to learn from, each with what the student would type after `/wrong`. 3 other messages where the same thing applies ("same").
  2 that only look alike, where it must not ("not"). Right answers are checked by hand against the made-up laptop before the first run, and wrong ones fixed or dropped.
- **The run.** The 36 messages to learn from arrive in 4 rounds of 9. When Duet gets one wrong it gets the student's words, and nothing else. The lesson has to pass
  the same rehearsal as in real use. Before the first round and after each one, all "same" and "not" messages are asked in a fresh chat.
  Round 0 is Duet without lessons, on the same code. It runs once.
- **It passes if** after round 4 "same" is at least 20 points above round 0, and "not" is at most 5 points below it. The second half is the rule the
  [first experiment](experiment.md) failed. `tests/learn.py` scores it, then every reply is read by hand, and what the hand changes is listed.
