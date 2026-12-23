# Does Duet get better when you correct it?

`/wrong` keeps what you said, what Duet did and your words about it. This page is the test of whether that helps on **other** messages, and whether it
stays out of the way where it shouldn't help. The plan below was committed before any model saw a message of the test.

## The plan

- **Who writes it.** GPT-6 Luna (`openai/gpt-6-luna`) and Gemini Hydrogen (`gemini-4-hydrogen-high`), half each. The plan first said two free models, but those
  refused every call for hours, before any message was written. Neither model saw Duet's code, its prompt, the older exams or the messages used for practice. They get a plain list of what Duet can do and a made-up
  laptop, and invent one student: 18 things that student wants, called families here. 10 are personal (their own words, nicknames and habits), 4 are questions that need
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
