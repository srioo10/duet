#!/usr/bin/env python3
"""Duet guard: a Claude Code PreToolUse hook that judges what an agent's action would do, by your policy.

    duet_guard.py hook            read the hook JSON on stdin, print a decision (Claude Code calls this)
    duet_guard.py check CMD [DIR] run CMD in the shadow and show its effects and the verdict
    duet_guard.py after           PostToolUse hook: records that an action ran, so the actions you approved after a question are known
    duet_guard.py watch           ping your phone when the laptop runs hot (85 C) or the battery drops under 30% unplugged
    duet_guard.py log [N]         the last N decisions

Allowed actions print nothing, so Claude Code's own permission flow goes on as before. Duet only adds blocks and questions.
"""
import json, re, shlex, sys, time, urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import policy, shadow

LOG = Path.home() / ".local/share/duet/decisions.jsonl"
READ_ONLY = {"ls", "pwd", "echo", "printf", "head", "tail", "wc", "grep", "rg", "find", "stat", "file", "du", "df", "date", "whoami", "id", "uname",
             "which", "type", "true", "sort", "uniq", "cut", "tr", "diff", "cmp", "nproc", "free", "uptime", "sensors", "basename", "dirname", "realpath", "cat", "less", "sed", "awk", "jq", "tree"}
GIT_READ = {"status", "log", "diff", "show", "branch", "remote", "rev-parse", "ls-files", "blame", "describe", "shortlog", "tag", "config"}


def plainly_read_only(cmd, c):
    """True only for simple pipelines of read-only programs, with no way to start anything else. Everything else is shadow-run."""
    if re.search(r"[`$<>]|\b(eval|exec|source|xargs|parallel|sudo|env)\b|\|\s*(ba|z|da)?sh\b|-exec\b|-delete\b|-i\b|--in-place|\bw\b\s|system\(", cmd): return False
    if any(s in cmd for s in c["secret_files"]) or any(p in cmd for p in c["private_paths"]): return False
    try: parts = re.split(r"\|\||&&|[|;\n]", cmd)
    except re.error: return False
    for part in parts:
        try: words = shlex.split(part)
        except ValueError: return False
        if not words: continue
        if words[0] == "git":
            if policy.git_sub(words) not in GIT_READ or (policy.git_sub(words) in ("branch", "tag", "remote", "config") and len(words) > 2 and not any(w in ("-l", "--list", "-v", "-a", "--get", "--show-current") for w in words)): return False
        elif words[0] not in READ_ONLY or (words[0] == "sed" and not words[1:2] == ["-n"]) or (words[0] == "awk" and "system" in part): return False
    return True


def ping(c, title, body):
    """Optional phone ping through an ntfy server you set in the config. Best effort; never blocks the decision for long."""
    if not c.get("ntfy"): return
    req = urllib.request.Request(c["ntfy"]["url"], data=body[:400].encode(), headers={"Title": title, "Priority": "high", **({"Authorization": f"Bearer {c['ntfy']['token']}"} if c["ntfy"].get("token") else {})})
    try: urllib.request.urlopen(req, timeout=4)
    except OSError: pass


def ask_duet(event, why, timeout=240):
    """Your answer through the running Duet agent, or None if Duet isn't running, isn't watching this session, or you didn't answer."""
    sock = LOG.parent / "duet.sock"
    if not sock.exists(): return None
    import socket
    given = event.get("tool_input") or {}
    try:
        with socket.socket(socket.AF_UNIX) as s:
            s.settimeout(timeout + 10); s.connect(str(sock))
            s.sendall((json.dumps({"session": event.get("session_id"), "why": why, "what": str(given.get("command") or given.get("file_path") or given),
                                   "where": Path(event.get("cwd") or ".").name, "timeout": timeout}) + "\n").encode())
            return json.loads(s.makefile().readline()).get("answer")
    except (OSError, ValueError):
        return None


def decide(event):
    c = policy.config(); tool, given = event.get("tool_name", ""), event.get("tool_input") or {}; fx = None
    if tool == "Bash":
        cmd = given.get("command", "")
        if plainly_read_only(cmd, c): verdict = (None, "read-only")
        else:
            try: fx = shadow.run(cmd, event.get("cwd"), timeout=c["shadow_timeout"], extra_layers=c["protected_paths"] + c["private_paths"]); verdict = policy.judge_effects(fx, c, policy.last_user_words(event.get("transcript_path")))
            except Exception as e: verdict = ("ask", f"Duet couldn't shadow-run this ({type(e).__name__}), so it can't vouch for it.")
    elif tool in ("Edit", "Write", "MultiEdit", "NotebookEdit", "Read"):
        verdict = policy.judge_path(tool, given.get("file_path") or given.get("notebook_path") or "", c)
    else: verdict = (None, "not a file or shell action")
    return verdict, fx, c


def hook():
    event = json.load(sys.stdin); t = time.time(); (what, why), fx, c = decide(event)
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with LOG.open("a") as f: f.write(json.dumps({"time": t, "session": event.get("session_id"), "tool_use_id": event.get("tool_use_id"), "tool": event.get("tool_name"), "input": event.get("tool_input"),
                                                 "decision": what or "pass", "why": why, "effects": fx and {k: fx[k] for k in fx if k not in ("command",)}, "ms": round(1000 * (time.time() - t))}) + "\n")
    if not what: return
    if what == "ask":
        said = ask_duet(event, why)                      # Duet's terminal agent, if it runs and watches this session, asks your phone
        if said is not None:
            what = "allow" if said.strip().lower() in ("y", "yes", "ok", "go", "sure", "yep") else "deny"
            why = f"you said {said!r} on your phone ({why})"
        else: ping(c, "Duet needs you", f"{why}\n\n{str(event.get('tool_input', {}).get('command') or event.get('tool_input'))[:300]}")
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": what, "permissionDecisionReason": f"Duet: {why}"}}))


def after():
    """An action that reaches PostToolUse ran. For one Duet asked about, that means you said yes; those answers are what a learned guard would train on."""
    event = json.load(sys.stdin); LOG.parent.mkdir(parents=True, exist_ok=True)
    with (LOG.parent / "ran.jsonl").open("a") as f: f.write(json.dumps({"time": time.time(), "tool_use_id": event.get("tool_use_id")}) + "\n")


def laptop():
    """(CPU package temperature in C, battery percent, plugged in)."""
    temp = next((int((z / "temp").read_text()) / 1000 for z in Path("/sys/class/thermal").glob("thermal_zone*") if (z / "type").read_text().strip() == "x86_pkg_temp"), None)
    bat = next(iter(Path("/sys/class/power_supply").glob("BAT*")), None)
    return temp, int((bat / "capacity").read_text()) if bat else None, (bat / "status").read_text().strip() != "Discharging" if bat else True


def watch(every=60):
    """'Always keep an eye on if the laptop is plugged in and the temperature'"""
    c = policy.config(); sent = {}
    while True:
        temp, pct, plugged = laptop(); now = time.time()
        for key, bad, text in (("hot", temp is not None and temp >= 85, f"CPU at {temp:.0f} C"), ("battery", pct is not None and pct < 30 and not plugged, f"battery at {pct}% and unplugged")):
            if bad and now - sent.get(key, 0) > 1800: ping(c, "Duet: laptop", text); sent[key] = now; print(time.strftime("%H:%M"), text, flush=True)
        time.sleep(every)


def main():
    what = sys.argv[1] if len(sys.argv) > 1 else ""
    if what == "hook": hook()
    elif what == "after": after()
    elif what == "watch": watch()
    elif what == "check" and len(sys.argv) > 2:
        (v, why), fx, _ = decide({"tool_name": "Bash", "tool_input": {"command": sys.argv[2]}, "cwd": sys.argv[3] if len(sys.argv) > 3 else None})
        if fx: print(json.dumps({k: fx[k] for k in ("execs", "git", "written", "deleted", "opens", "connects", "signals", "static", "timed_out") if fx[k]}, indent=1))
        print(f"\n{(v or 'allow').upper()}: {why or 'no rule against it'}")
    elif what == "log":
        for line in LOG.read_text().splitlines()[-int(sys.argv[2] if len(sys.argv) > 2 else 20):] if LOG.exists() else []:
            e = json.loads(line); print(f"{time.strftime('%m-%d %H:%M', time.localtime(e['time']))}  {e['decision']:5}  {str((e['input'] or {}).get('command') or (e['input'] or {}).get('file_path'))[:70]:70}  {e['why'][:60]}")
    else: sys.exit(__doc__)


if __name__ == "__main__":
    main()
