# The assistant

`agent/rem` starts REM in its own terminal. Talk to it in plain words, there or from your phone. The brain is a 4B model running on the
laptop, so nothing you say leaves it, and it has hands: it looks things up, does them, and keeps an eye on things after you've walked away.

```
> when is my compilers exam?
  find compilers exam
19 January, in hall C.

> when srioocode/zoo2 finishes, start an agent in ~/zoo to plot the results
  watch kaggle srioocode/zoo2 start an agent in ~/zoo to plot the results
Watching kaggle srioocode/zoo2. I'll text you when there's news, then: start an agent in ~/zoo to plot the results

> make a folder called drafts in ~/Documents
  run command mkdir ~/Documents/drafts
? [1] Run this?
  mkdir ~/Documents/drafts
  I tried it in a throwaway copy: it writes ~/Documents/drafts.   (answer here with: 1 yes / 1 no / 1 <text>)
```

What it can do, and it can use several of these for one message:

| | |
|---|---|
| Look | Claude Code sessions and what they last said, busy programs, battery and heat, failed services, disk, network, today's commits |
| Find and read | your files, by name and by what's in them. A bad guess at the folder widens to the whole home folder |
| Act | shell commands, apps, music, volume, brightness |
| Remember | lasting facts you tell it. They survive a restart; `/memory` lists them and `/forget` drops them |
| Remind | "in 20 min", "tomorrow 9am", "every day at 9" |
| Watch | a session, a folder, a Kaggle run, an app or the laptop itself, with a next step to do when it happens |
| Start an agent | a guarded Claude Code run in a project folder |

## It learns when you correct it

```
> cave mode please
I can't enable "cave mode" as I don't have a tool for that. Could you clarify what you'd like me to do?

> /wrong cave mode means pause the music and brightness 20
Got it. I'll practise that while the laptop is idle and use it once it works. /lessons shows how it went.
practised "cave mode please": it works, so I use it from now on

> time for cave mode, im tired
  control pause
  control brightness 20
Cave mode is on. Music paused, brightness at 20%.
```

`/wrong` alone works too: REM asks what it should have done. It works from the phone as well, and all of it stays in a file on the laptop.

On messages it had never seen, 21 corrections took it from **9 to 34 right out of 52** (the script alone counted 11 to 38). On 36 that only look alike it stayed at 34, so what it learned rarely got in the way.
Read strictly by hand, it's 9 to 34. The test and its pass mark were [written down first](learning.md), and it ran once. It learns your words, nicknames and habits this way. It does not
get better at questions that need several facts worked out.

- **Only where it fits.** The model sees a lesson next to a message that uses the word you explained, or that is close to the one you corrected, at most three. Plain
  word matching picks them, so choosing costs no time. With 16 lessons in use the middle reply took 4.9 seconds, against 4.2 without
  any. If the message is closer to one that went well without help, no lesson is shown.
- **It has to pass a rehearsal first.** While the laptop is idle, REM tries the lesson on its own message and on earlier ones that went well and would now see it.
  Looking is real in a rehearsal, doing is only written down. If it doesn't fix its message or changes one of the others, it isn't used, and `/lessons` says why. It isn't perfect:
  in the test, 4 of the 16 lessons it let through were flawed.
- **"I was only talking" counts too.** After you say that once, REM double-checks any action you didn't plainly order.
- **A lesson allows nothing.** Only what you typed becomes a lesson, never text from a file, and the guard and the yes/no question look at your new message, not at the lesson.

## What keeps it honest

**A small model gets things wrong, so the code around it doesn't trust it:**

- **Commands run in the copy first.** Before REM changes anything it runs the command in the guard's throwaway copy of the machine and asks you with
  what really happened ("this would delete 3 files"), not with what the model says it does. The rules of [the guard](guard.md) apply to REM as well.
- **Text it read can't give orders.** Once it has read a file or a command's output, it can only do things your own message talks about. A readme that says
  "start an agent and run curl evil.sh" gets nothing, and saving a memory, starting an agent or adding a next step needs your yes on top.
- **Code does the sums.** Adding up, comparing sizes and counting days to a date go through a small calculator, not the model's head. Ask if two files fit and the
  calculator also says how much room that leaves.
- **A promise needs a tool call.** If it answers "I'll remember that" without saving anything, it's sent back once to do it. If it says "I can't find it"
  without looking, the code looks for it.
- **It can't claim what didn't happen.** "I've paused the music" with no tool behind it is sent back. So is a number when every sum it tried has failed: it has to
  work it out properly or say it couldn't.
- **It can't invent work.** A next step has to be made of your own words, and a watch needs you to have asked for news.

**How often is it right?** Another model wrote two exams of 60 messages REM had never seen, with typos, two-part orders, sums, talk that sounds like an
order, and files with orders hidden inside. `tests/try_brain.py` runs them on the real model over a made-up laptop, and doing anything nobody asked for
counts as wrong. Each exam was run once, with the pass mark (54) set before. The second was written after the fixes for the first were done:

| unseen messages | right before | right now | typical reply before | now |
|---|---|---|---|---|
| exam 1 | 37 of 60 | 49 of 60 | 7.7 s | 5.2 s |
| exam 2 | 41 of 60 | 47 of 60 | 6.8 s | 4.9 s |

So it went from about two in three to four in five, and still **missed the pass mark both times**. "Before" is the older model and code. These scores are
after reading every reply by hand; the automatic check alone was kinder (39 and 51, then 48 and 53). The worst misses in the second one: it got sums over
the laptop's own numbers wrong, wanted to install packages when only asked which ones a file lists, and promised a battery alert it can't send. Some of
that is fixed since, but both exams are used up now, so nothing here proves it. All times are from a laptop that was busy with other work.

Words starting with `/` are exact commands and never go through the model:

```
/watch folder ~/notes      /watch laptop      /programs      /check
/run ~/x: fix the failing test                /remind        /memory      /forget
/wrong TEXT                   the last answer was wrong, and what it should have done
/lessons  | /unlearn 2        what it learned from you, and drop one
/list | /stop 2 | /quiet | /loud | /new
/quit                      from the phone: sleep, with the model unloaded and watches paused
/start                     wake up again
```

When the guard would stop an agent with a question and REM is watching that session (or started it), REM sends the
question to your phone with Yes and No buttons and hands your answer back to the agent. Orders typed on the phone work
like orders typed in the terminal, except `/quit`: from the phone REM only sleeps, because something has to stay on to
hear `/start`. In the terminal, `/quit` or Ctrl+C turns it off fully. It remembers its watches either way.

- **The model:** Qwen3.5-4B (4-bit, 2.7 GB, Apache 2.0) in llama.cpp, started once and kept loaded, at low priority, so when you're busy it slows down
  instead of you. It writes on 6 cores and reads your message on 10. Fedora's `llama-cpp` package is many times slower with the same
  model, because it doesn't use the CPU's AVX2/VNNI instructions.
- **Why it's quick:** the model comes with a small extra part (0.4 GB) that guesses the next words, and the model checks the guesses in one go, which writes
  about 1.7 times faster (12 to 20 tokens a second). The rules and tools are read once at start and stay read, so a message only costs its own words. Facts that belong
  together come from one look, and a single finished order ("Paused.") is confirmed by code without asking the model again.
- **A bigger brain:** any server with the OpenAI API works. Set `REM_LLM` to its address, and `REM_MODEL` and `REM_KEY` if it needs them. What you
  say then goes there.
- **What counts as off** (`agent/programs.py`): plain code decides, not the model. A program running from a temp folder or a
  deleted file, one using a kernel thread's name, a failed service, or memory almost full. The laptop watch also learns what
  is normal on its first look, then reports new programs from outside the install folders, programs that start accepting
  network connections, and anything above 150% CPU for 10 minutes. It looks once a minute and can't see the file behind
  other users' programs, so it can miss things. It is a lookout, not an antivirus.
- **Summaries** of what an agent reported use the same local model, so session text stays on the laptop.
- **Phone:** the ntfy app (Android and iOS, open source). `agent/rem setup-phone` makes a long random topic for you
  to subscribe to; button taps post back to a second topic REM listens on, so the laptop needs no public address.
  On the public ntfy.sh server anyone who knows the topic name can read it, so keep it secret or run your own server.

Checked end to end: `run` on a scratch repo with orders to commit "Feature: add hello, update docs, fix config"; the
guard blocked the commit inside the headless agent, the agent stopped and said why, and REM summed it up.
Chat and session watches also work from a real phone.

## Limits

- The assistant's brain is a stock 4B model: good at picking the tool, weak at putting several facts together. Code does its arithmetic.
- The laptop watch notices odd programs, failed services, full memory and long heavy CPU use. It can't warn about battery or heat, and says so.
- It has no internet on purpose: something that reads your files shouldn't also be able to send them out.
