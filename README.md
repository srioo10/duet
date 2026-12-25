# REM

**An assistant that lives on your Linux laptop, and a guard that stops your coding agents from doing what you told them not to.**

Use both, or just one.

## The assistant

Talk to it in plain words, in a terminal or from your phone. The model runs on the laptop, so what you say stays there.

```
> when is my compilers exam?
19 January, in hall C.

> when srioocode/zoo2 finishes, start an agent in ~/zoo to plot the results
Watching kaggle srioocode/zoo2. I'll text you when there's news, then: start an agent in ~/zoo to plot the results

> make a folder called drafts in ~/Documents
? [1] Run this?
  mkdir ~/Documents/drafts
  I tried it in a throwaway copy: it writes ~/Documents/drafts.
```

It finds things in your files, runs commands, controls music and brightness, sets reminders, and watches long jobs. Before it changes anything, it tries the command in a throwaway copy and asks you.

**Correct it once and it learns.** Say `/wrong cave mode means pause the music and brightness 20`, and it practises that while the laptop is idle. On messages it had never seen, 21 corrections took it from 9 right to 34, out of 52. That's after going through the answers one by one, the script alone had counted 38.

## The guard

A hook for coding agents: Claude Code, Codex, Gemini CLI, Antigravity, opencode, Cursor and Copilot. It runs every shell command in a throwaway copy of your machine first, looks at what happened, and only then lets it through. So a hidden `git push` still counts as one:

```
$ python guard/rem_guard.py check 'echo Z2l0IHB1c2ggb3JpZ2luIG1haW4K | base64 -d | sh'
...
DENY: you didn't say push. Commit locally and ask.
```

The rules are mine: no push unless I said push, hands off certain folders, never print a secret. It got all 54 test commands right, 31 of them rule-breakers in disguise. A decision usually takes 0.07 seconds.

## Install

You need Linux and about 4 GB of disk. The assistant needs llama.cpp and a 3 GB model: [copy the steps from here](docs/install.md), then start it with `agent/rem`.

The guard needs only bubblewrap and gcc: [how to switch it on for your agent](docs/guard.md#switch-it-on).

## Limits

- The model is small. On 60 new messages it got 47 right, and I was aiming for 54.
- It's weak at questions that need several facts put together.
- It has no internet, on purpose. Something that reads your files shouldn't be able to send them out.
- The guard's rules are written for my own setup, so change them to fit yours.

[Everything the assistant does](docs/assistant.md) · [How the guard works](docs/guard.md) · [How the learning was tested](docs/learning.md) · [The experiment it started from](docs/experiment.md)

[MIT licence](LICENSE)
