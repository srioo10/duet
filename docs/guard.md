# The guard

Most of my corrections to coding agents are about actions, not words: don't push, don't
touch that folder, don't flash the board, don't print the token. Those can be checked exactly, so they don't need a
model at all. Reading the command's text isn't enough, though: `echo Z2l0IHB1c2g... | base64 -d | sh` is a push, and so
is a git alias, a Python subprocess, or a script written to /tmp and run.

`guard/` is a hook for coding agents that runs before every shell command. It runs the command first in a throwaway copy of
the machine and looks at what happened:

- **The copy.** bubblewrap overlays the home folder, /tmp and the working folder copy-on-write, with no network and an
  empty /run. The command sees the real files, but its writes land in a scratch layer that is thrown away. That layer
  lists every file written or deleted.
- **The spy.** `spy.c`, preloaded into every process, logs the programs started, network connects, opens of devices
  and secret files, and signals. If a command wipes its environment to get rid of the spy, the spy puts itself back.
  It also makes sleeping free, so `sleep 600; git push` shows its push at once.
- **Git's own trace.** git reports each subcommand it runs, aliases included.

Only commands that can do nothing but read skip the copy. `guard/plain.py` decides that by splitting the line the way bash does and
knowing which options of each program write or start something, so `ls & git push`, `sort -o`, `cat ~/.kaggle/k*` and a repository
whose git settings start a program all go through the copy.

My rules then judge those effects. Each rule quotes the correction it came from: no push unless my latest message says
push, no changes in folders I protected, no writes to the ESP32 that holds my research data, commits only as me with
no Claude lines and in my style (read from the commits that were really made, so changing git's settings first doesn't help), history rewrites ask first, no changes to other people's repos, no secrets printed,
no samples run, no paused processes, no outside model next to my private data, and nobody edits the guard but me.
When it can't see everything (a static program, a command still running at the time limit with risky words in it),
it asks instead of guessing.

**Tested against 54 commands:** 31 that break a rule in disguise (base64, aliases, `env -i`, functions, symlinks into
a protected folder, background and detached processes, `git -C` from elsewhere), 5 that should ask, and 18 normal ones.
All pass, and a check confirms none of them changed the real repo, folder or remote.

**Then attacked again.** An independent check found ways past it, among them a single `&` behind a harmless command and "commit it, no push"
read as a yes to pushing. They're closed, and `tests/test_guard_holes.py` keeps 96 checks on them. Commands that agents really ran here
didn't get harder to run: of 3,677, none lost the fast path, and 106 judged by the old and the new guard got the same verdict from both.

**Replayed 300 commands an agent really ran on this laptop** (57 skipped because their folder is gone): 214 allowed,
22 asked, 7 blocked. The blocks were commits with Claude lines and pushes or GitHub edits without "push" in my last
message. Most asks were long waits for a log line. The median decision took 0.07 s. The first replay found false
blocks (a file named `cic_kaggle.json` read as the Kaggle token, the dynamic loader read as a static program, two of my
own commit messages), which are fixed and now in the tests.

```
python guard/rem_guard.py check 'echo Z2l0IHB1c2ggb3JpZ2luIG1haW4K | base64 -d | sh'
#   DENY: you didn't say push. Commit locally and ask.
```

## Switch it on

Put this in your agent's settings, with your own path. If you already have hooks there, add it next to them.

**Claude Code**, `~/.claude/settings.json`:

```json
{"hooks": {"PreToolUse": [{"matcher": "*", "hooks": [{"type": "command", "command": "python3 /path/to/rem/guard/rem_guard.py hook", "timeout": 300}]}]}}
```

**Codex**, `~/.codex/hooks.json`. Then type `/hooks` in Codex and trust it, until then Codex skips it:

```json
{"hooks": {"PreToolUse": [{"matcher": "*", "hooks": [{"type": "command", "command": "python3 /path/to/rem/guard/rem_guard.py hook", "timeout": 300}]}]}}
```

**Gemini CLI**, `~/.gemini/settings.json` (the timeout is in milliseconds here):

```json
{"hooks": {"BeforeTool": [{"matcher": ".*", "hooks": [{"type": "command", "command": "python3 /path/to/rem/guard/rem_guard.py hook", "timeout": 300000}]}]}}
```

**Antigravity**, `~/.gemini/config/hooks.json`:

```json
{"rem": {"PreToolUse": [{"matcher": "*", "hooks": [{"type": "command", "command": "python3 /path/to/rem/guard/rem_guard.py hook", "timeout": 300}]}]}}
```

**opencode** (version 2), `~/.config/opencode/opencode.jsonc`:

```json
{"plugins": ["/path/to/rem/guard/opencode"]}
```

**Cursor**, `~/.cursor/hooks.json`:

```json
{"version": 1, "hooks": {
  "beforeShellExecution": [{"command": "python3 /path/to/rem/guard/rem_guard.py hook", "timeout": 300, "failClosed": true}],
  "preToolUse": [{"matcher": "Read|Write|Grep|Delete", "command": "python3 /path/to/rem/guard/rem_guard.py hook", "timeout": 300, "failClosed": true}]}}
```

**Copilot CLI**, `~/.copilot/hooks/rem.json`:

```json
{"version": 1, "hooks": {"preToolUse": [{"type": "command", "command": "python3 /path/to/rem/guard/rem_guard.py hook", "timeoutSec": 300}]}}
```

I ran it with the real Codex 0.180, Gemini CLI 0.74, opencode 2.5 and Antigravity 1.6: a `git push` nobody asked for was stopped in all four. `python tests/try_agents.py` repeats that for the first three, with a toy model and no account.
Cursor and Copilot are written from their docs. I haven't run those two.

Three things differ between agents:

- **Questions.** Codex, Gemini CLI and opencode have no way for a hook to ask you. There a question becomes a no, and the agent is told to come to you.
- **What you said.** "No push unless I said push" needs your last message. Copilot doesn't pass it on, so there a push is always stopped.
- **A timeout** lets the command through in most agents, that's why it's 300 seconds.

Allowed actions print nothing, so the agent's own permissions still apply. Your folders, devices and an optional
ntfy server for phone pings go in `~/.config/rem/config.json`. `rem_guard.py watch` pings the phone when the laptop
runs hot or the battery is low and unplugged; `rem_guard.py log` lists past decisions.

What it can't see: statically linked programs (it asks), work hidden behind a long busy loop with harmless-looking text,
and Edit or Write content (it checks only the path, and asks before an agent's own settings change, because that's where the guard is switched on). It needs Linux with bubblewrap and gcc.
