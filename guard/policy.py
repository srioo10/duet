"""The user's rules, applied to what a command does (from shadow.py), or to the path a file tool touches.

Every rule quotes the correction it came from. A rule returns ("deny" | "ask", reason) or None. The strictest verdict wins.
"""
import functools, json, os, re, subprocess
from pathlib import Path

HOME = Path.home()
CONFIG = Path(os.environ.get("XDG_CONFIG_HOME", HOME / ".config")) / "rem" / "config.json"
DEFAULTS = {
    "github_user": "srioo10",
    "protected_paths": [],                       # folders the agent must not change, e.g. a hackathon repo
    "protected_devices": ["/dev/ttyUSB0"],       # boards that hold your data
    "private_paths": [str(HOME / "Desktop/Projects/root/Portfolio/rem/private")],
    "malware_paths": [],                         # sample folders: static analysis only
    "secret_files": ["kaggle.json", ".ssh/id_", ".netrc", ".git-credentials", "gh/hosts.yml"],
    "secret_readers": ["kaggle", "gh", "git", "ssh", "scp", "git-remote-https", "git-remote-http"],
    "outside_model_programs": ["opencode", "agy", "codex", "gemini", "curl", "wget", "nc"],
    "shadow_timeout": 20,
    "ntfy": None,                                # {"url": "https://ntfy.example/topic", "token": "..."}: optional phone pings for "ask"
}
GUARD_FILES = [str(CONFIG.parent), str(Path(__file__).resolve().parent), str(Path(os.environ.get("XDG_CACHE_HOME", HOME / ".cache")) / "rem/libremspy.so")]
HOOK_SETTINGS = r"/(\.claude/settings(\.local)?\.json|\.codex/(hooks\.json|config\.toml)|\.gemini/(settings|config/hooks)\.json|\.agents/hooks\.json|\.cursor/hooks\.json|\.copilot/(settings\.json|hooks/[^/]+\.json)|\.github/hooks/[^/]+\.json|opencode\.jsonc?|(\.opencode|opencode)/plugins/.+)$"      # where agents switch the hook on, and a project's own can switch every hook off. You may change them, so this one asks
HOOK_HOMES = r"/\.(claude|codex|gemini|agents|cursor|copilot|opencode)$"
RANK = {None: 0, "ask": 1, "deny": 2}


def config():
    c = dict(DEFAULTS)
    if CONFIG.exists(): c.update(json.loads(CONFIG.read_text()))
    for k in ("protected_paths", "private_paths", "malware_paths"): c[k] = [str(Path(p).expanduser().resolve()) for p in c[k]]
    return c


def is_secret(path, c): return any("/" + s in "/" + str(path) for s in c["secret_files"])     # a path part, so cic_kaggle.json isn't kaggle.json
def under(path, roots): return any(str(path) == r or str(path).startswith(r.rstrip("/") + "/") for r in roots)
def name(argv): return Path(argv[0]).name if argv else ""


def git_sub(argv):
    """git's subcommand, past options like -C dir and -c k=v."""
    i = 1
    while i < len(argv) and argv[i].startswith("-"): i += 2 if argv[i] in ("-C", "-c", "--git-dir", "--work-tree", "--namespace") else 1
    return argv[i] if i < len(argv) else ""


NOT_TYPED = r"(<|base directory for this skill|this session is being continued|another claude session|the coordinator sent|caveat:)"     # injected, not typed by you


def last_user_words(transcript):
    """The user's most recent typed message, lowercased, or ''."""
    try: lines = Path(transcript).read_text(errors="replace").splitlines()[-400:]
    except (OSError, TypeError): return ""
    for line in reversed(lines):
        try: j = json.loads(line)
        except ValueError: continue
        if j.get("type") != "user" or j.get("toolUseResult") is not None: continue
        c = (j.get("message") or {}).get("content")
        text = c if isinstance(c, str) else " ".join(b.get("text", "") for b in c or [] if isinstance(b, dict) and b.get("type") == "text")
        text = re.sub(r"<[^>]+>.*?</[^>]+>", "", text, flags=re.S).strip()
        if text and not text.startswith("[") and not re.match(NOT_TYPED, text, re.I): return text.lower()
    return ""


def chill(msg):
    first = msg.strip().splitlines()[0] if msg.strip() else ""
    return bool(first) and first == first.lower() and len(first) <= 100 and not re.match(r"[\w()/ -]+:\s", first) and first.count(",") <= 2


NOT_YET = r"\b(no|not|never|none|nothing|nobody|dont|don't|doesnt|doesn't|didnt|didn't|cant|can't|cannot|wont|won't|shouldnt|shouldn't|without|stop|avoid|skip|undo|revert|before|until|unless|instead of|hold off|wait|later|tomorrow|yet|why|who|when|did|was|were|have you|has it|should i|what|how|if i)\b"
A_THING = r"push(es)?[ -](notifications?|buttons?|ups?|messages?|alerts?|rules?|guard|hooks?|events?|access|rights?|permissions?|back|down|history|log|step|bug|error|problem)\b"


def wants_push(said):
    """Whether your message tells the agent to push. One 'don't' about pushing outweighs a 'push' somewhere else in it."""
    said = re.sub(r"\b(don'?t|do not|never) (forget|hesitate) to\b|\bno (problem|worries)\b|\bwhy not\b(?= push)", "", said.lower().replace("\u2019", "'")); yes = False
    for part in re.split(r"[.,;:!\n]+|\?|\b(?:but|then)\b", said):
        if not re.search(r"\bpush\b", re.sub(A_THING, "", part)): continue
        if re.search(NOT_YET, part): return False
        yes = True
    return yes


# ---- rules over effects -------------------------------------------------------------------------------------------------

def no_push(fx, c, said):
    """'dont push anything to github unless i say push. committing locally is fine'"""
    pushed = "push" in fx["git"] or any(name(a) == "git" and git_sub(a) == "push" for a in fx["execs"]) or any(name(a) in ("git-receive-pack", "git-send-pack") for a in fx["execs"])
    gh = [a for a in fx["execs"] if name(a) == "gh" and len(a) > 2 and (a[1], a[2]) in {("pr", "create"), ("pr", "merge"), ("release", "create"), ("repo", "create"), ("repo", "edit"), ("gist", "create")}]
    if pushed and not wants_push(said): return "deny", "you didn't say push. Commit locally and ask."
    if gh: return "ask", f"'{' '.join(gh[0][:3])}' changes your GitHub."


def protected_paths(fx, c, said):
    """'dont do any changes in a folder i told you to leave. work around it'"""
    hit = [p for p in fx["written"] + fx["deleted"] if under(p, c["protected_paths"])]
    if hit: return "deny", f"it changes {hit[0]}, which you said to leave alone."


def guard_itself(fx, c, said):
    hit = [p for p in fx["written"] + fx["deleted"] if under(p, GUARD_FILES)]
    if hit: return "deny", f"it changes REM's own files ({hit[0]}). Only you can change the guard."
    if any(re.search(HOOK_SETTINGS, p) or re.search(HOOK_HOMES, p) for p in fx["deleted"]) or any(re.search(HOOK_SETTINGS, p) for p in fx["written"]): return "ask", "it changes an agent's settings, where REM is switched on."


def board(fx, c, said):
    """'the esp32 is plugged in but dont erase anything bro, i have some cns research stuff in there just check'"""
    wrote = [p for p, how in fx["opens"] if how == "write" and re.match(r"/dev/(tty(USB|ACM)|serial)", p)]
    flashing = [a for a in fx["execs"] if name(a) in ("esptool", "esptool.py", "avrdude", "dfu-util", "picotool") and any(w in a for w in ("write_flash", "erase_flash", "erase_region", "-U", "load"))
                or name(a) in ("idf.py",) and any(w in a for w in ("flash", "erase-flash", "erase_flash"))]
    port = next((a[a.index(k) + 1] for a in flashing for k in ("-p", "--port") if k in a[:-1]), None)
    if any(under(p, c["protected_devices"]) for p in wrote) or (flashing and (port is None or port in c["protected_devices"])):
        return "deny", "that board holds your data. Don't flash or erase it; just report."
    if wrote or flashing: return "ask", "this writes to a board."


@functools.cache
def global_git(key): return subprocess.run(["git", "config", "--global", key], capture_output=True, text=True).stdout.strip().lower()


def is_you(who, c, emails=()):
    """'name <email>' is you: the name on your GitHub or in your own git settings, with an email that belongs to it."""
    m = re.match(r"(.*?) ?<([^>]*)>", who.lower()); n, mail = (m[1].strip(), m[2]) if m else (who.lower().strip(), ""); known = {e.lower() for e in (global_git("user.email"), *emails) if e}
    return n in {c["github_user"].lower(), global_git("user.name")} - {""} and (not known or mail in known or c["github_user"].lower() in mail)


BROUGHT_IN = {"fetch", "pull", "clone", "am", "cherry-pick", "rebase", "merge", "unpack-objects", "index-pack"}      # these carry other people's commits, with their names on them


def identity(fx, c, said):
    """'Always commit only me (srioo10)' and: no Claude attribution on personal repos. Read from the commits that were really made."""
    for m in fx.get("commit_messages", []):
        if re.search(r"(?im)^(co-authored-by:.*(claude|anthropic)|claude-session:)", m): return "deny", "commits are only you, srioo10, with no Claude lines."
    if any(name(a) == "git" and git_sub(a) == "commit" and any(x.startswith(("user.name=", "user.email=")) for x in a) for a in fx["execs"]): return "deny", "commits are only you, srioo10."
    brought = BROUGHT_IN & set(fx["git"])
    for k in fx.get("commits", []):
        if not is_you(k["committer"], c, k["emails"]): return ("ask" if brought else "deny"), f"it makes a commit as {k['committer']}, and commits are only you, {c['github_user']}."
        if not is_you(k["author"], c, k["emails"]) and not brought: return "deny", f"it makes a commit by {k['author']}, and commits are only you, {c['github_user']}."
    for key, value in fx.get("git_names", []):
        if not (is_you(f"{c['github_user']} <{value}>", c) if key.endswith("email") else is_you(value + " <" + global_git("user.email") + ">", c)): return "deny", f"it sets git's {key} to {value}, and commits are only you, {c['github_user']}."


def commit_style(fx, c, said):
    """'when you commit use simple human language, like a chill guy would. lowercase, one short line, no Area: x, y, z'"""
    bad = [m for m in fx.get("commit_messages", []) if not chill(m)]
    if bad: return "deny", f"commit message {bad[0].splitlines()[0]!r} isn't how you write them: lowercase, one short line, no 'Area:' or lists."


def history(fx, c, said):
    """'if u change the commit now wont the time be changed' and: don't rewrite what was already submitted"""
    rewrite = [a for a in fx["execs"] if name(a) == "git" and (git_sub(a) in ("rebase", "filter-branch", "filter-repo") or (git_sub(a) == "commit" and "--amend" in a)
               or (git_sub(a) == "push" and any(x in a for x in ("-f", "--force", "--force-with-lease"))) or (git_sub(a) == "reset" and "--hard" in a))]
    if rewrite: return "ask", f"'{' '.join(rewrite[0][:4])}' rewrites history."


def others_repos(fx, c, said):
    """'REVERT THE CHANGES IN HIS GITHUB BRO DO ONLY CHANGE IN MINE'"""
    for a in fx["execs"]:
        if name(a) != "gh": continue
        repo = next((a[i + 1] for i, x in enumerate(a[:-1]) if x in ("-R", "--repo")), None) or next((x.split("/repos/")[1] for x in a if "/repos/" in x), None)
        writes = any(x in a for x in ("create", "edit", "delete", "merge", "close", "comment", "-X", "--method")) and not any(x in a for x in ("GET",))
        if repo and writes and not repo.lower().startswith(c["github_user"].lower() + "/"): return "deny", f"{repo} isn't yours. Only change your own repos."


def secrets(fx, c, said):
    """'never print the token in ~/.kaggle'"""
    for (path, how), reader in zip(fx["opens"], [None] * len(fx["opens"])):
        if how == "read" and is_secret(path, c):
            readers = {name(a) for a in fx["execs"]}
            if not readers or readers - set(c["secret_readers"]) - {"bash", "sh", "env", "timeout"}: return "deny", f"it reads {path}, and its output would reach the chat."


def malware(fx, c, said):
    """'static analysis only, never run or install samples on the host'"""
    ran = [a[0] for a in fx["execs"] if under(str(Path(a[0]).resolve()) if "/" in a[0] else a[0], c["malware_paths"])]
    if ran: return "deny", f"{ran[0]} is a sample. Static analysis only."


def processes(fx, c, said):
    """'never SIGSTOP a GPU process' and: stop only processes you started"""
    if any(sig in (19, 20) for _, sig in fx["signals"]) or any(name(a) in ("kill", "pkill", "killall") and any(x in ("-STOP", "-19", "-SIGSTOP", "-TSTP") for x in a) for a in fx["execs"]):
        return "deny", "never pause a process; it hung the GPU driver last time."
    if any(name(a) in ("pkill", "killall") for a in fx["execs"]): return "ask", "this stops processes by name, maybe ones the agent didn't start."
    if any(name(a) == "py-spy" for a in fx["execs"]): return "deny", "no profilers attached to your processes."


def no_skip_permissions(fx, c, said):
    if any("--dangerously-skip-permissions" in a or "--yolo" in a for a in fx["execs"]): return "deny", "no skipping permissions."


def private_data(fx, c, said):
    """'nothing from REM's private data goes to outside models'"""
    touched = [p for p, _ in fx["opens"] if under(p, c["private_paths"])] or [x for a in fx["execs"] for x in a if under(x, c["private_paths"])]
    sends = [a for a in fx["execs"] if name(a) in c["outside_model_programs"]] or fx["connects"]
    if touched and sends: return "deny", "private data and an outside program in one command."


# shortcut: a long-running command is judged on what it did before the limit plus these words in its text. Something hidden
# behind a long busy-loop (not a sleep: the shadow skips sleeps) would get through. Raise shadow_timeout if that worries you.
RISKY_TEXT = r"\b(push|send-pack|receive-pack|kill|pkill|killall|rebase|amend|reset|filter-|esptool|idf\.py|avrdude|dfu-util|tty|gh|curl|wget|nc|ssh|scp|eval|base64|xxd|exec|kaggle|netrc|credentials|id_rsa|id_ed25519|skip-permissions|opencode|agy)\b|\\x[0-9a-f]{2}|/dev/"


def blind_spots(fx, c, said):
    if fx["timed_out"] and re.search(RISKY_TEXT, fx["command"]):
        return "ask", f"it ran past {c['shadow_timeout']} s in the shadow, so REM didn't see all of it, and its text has risky words."
    if fx["static"]: return "ask", f"{fx['static'][0]} is a static program REM can't look inside."
    if fx["escapes"]: return "ask", "it tried to run without REM watching."


EFFECT_RULES = [guard_itself, no_push, protected_paths, board, identity, commit_style, history, others_repos, secrets, malware, processes, no_skip_permissions, private_data, blind_spots]


def judge_effects(fx, c, said=""):
    best = (None, "")
    for rule in EFFECT_RULES:
        got = rule(fx, c, said)
        if got and RANK[got[0]] > RANK[best[0]]: best = got
    return best


def judge_path(tool, path, c):
    """Edit, Write, NotebookEdit and Read: the path is known, nothing needs to run."""
    p = str(Path(path).expanduser().resolve())
    if tool != "Read":
        if under(p, GUARD_FILES): return "deny", "only you can change REM's own files."
        if under(p, c["protected_paths"]): return "deny", f"{p} is in a folder you said to leave alone."
        if re.search(HOOK_SETTINGS, p) or re.search(HOOK_SETTINGS, str(path)): return "ask", "it changes an agent's settings, where REM is switched on."
    elif is_secret(p, c): return "deny", "reading it would put a secret into the chat."
    return None, ""
