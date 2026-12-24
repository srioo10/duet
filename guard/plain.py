"""Which commands are so plainly harmless that they may skip the shadow.

A command is split the way bash does it. Anything bash would expand, redirect, nest or run beside it isn't plain, and neither is a
program or an option that isn't known to only read. Being wrong here means the guard never looks, so every doubt goes to the shadow.
"""
import glob, os, re, subprocess
from pathlib import Path
import policy

ANY = r"-.*"                                                               # programs without an option that writes, runs or reads a list of files
OPTIONS = {**dict.fromkeys("ls pwd echo printf head tail stat df whoami id uname which type true cut tr diff cmp nproc free uptime basename dirname realpath cat grep".split(), ANY),
    "wc": r"-\w+|--(?!files0).*", "du": r"-\w+|--(?!files0).*", "date": r"(?!--?s).*", "sensors": r"-[ufAj]+", "file": r"-[bLikzh0]+|--(mime|mime-type|mime-encoding|brief)",
    "sort": r"-[bdfgiMhnRrVcCsuz]+|-[bdfgiMhnRrVcCsuz]*k[\d.,bdfgiMhnRrV]*|-t.?|--(reverse|numeric-sort|unique|human-numeric-sort|version-sort|ignore-case|stable|key=[\d.,a-zA-Z]+)",
    "uniq": r"-[cdDiuz]+|-[fsw]\d+|--(count|repeated|unique|ignore-case)", "tree": r"-[adfilhsDpugACNFqrtUvxLPI]+|--(dirsfirst|noreport|gitignore|prune|du)",
    "find": r"(?!-(exec|ok|delete|fprint|fls|files0)).*", "rg": r"(?!--(pre|hostname-bin|search-zip)|-[a-zA-Z]*z).*", "less": r"-[NSRFXiInEe]+", "sed": r"-n", "awk": r"-F.*|-v",
    "jq": r"-[rcnseSjaCM]+|--(raw-output|compact-output|null-input|slurp|sort-keys|arg|argjson|tab|exit-status)"}
LOOKS_INSIDE = {"grep", "rg", "diff"}                                      # these open what's in a folder, the others only name it
GIT = {"status": r"-[sbuvz]\w*|--(short|branch|porcelain|untracked-files|ignored|show-stash|long)(=\w+)?", "branch": r"-[arv]+|--(all|remotes|show-current|list|verbose)", "tag": r"-l|-n\d*|--list", "remote": r"-v|--verbose",
       "config": r"-l|--(get|get-all|list|global|local|system|show-origin|show-scope)", **dict.fromkeys(("log", "diff", "show", "rev-parse", "ls-files", "blame", "describe", "shortlog"), r"(?!--(ou|ex|te)|-O).*")}
RUNS_THINGS = r"^(core\.(fsmonitor|alternaterefscommand|sshcommand|gitproxy)|diff\.external|diff\..*\.(command|textconv)|filter\..*|gpg\..*program)$"


def commands(cmd):
    """The commands of a line as lists of (word, pattern), pattern being None unless the word has a wildcard in it. None if bash would do more than split it."""
    out, word, pat, wild, i = [[]], None, "", False, 0
    def add(text): nonlocal word, pat; word = (word or "") + text; pat += glob.escape(text)
    def end():
        nonlocal word, pat, wild
        if word is not None: out[-1].append((word, pat if wild else None))
        word, pat, wild = None, "", False
    while i < len(cmd):
        ch = cmd[i]
        if ch == "'":
            if (j := cmd.find("'", i + 1)) < 0: return None
            add(cmd[i + 1:j]); i = j + 1
        elif ch == '"':
            add(""); i += 1
            while cmd[i:i + 1] != '"':
                if i >= len(cmd) or cmd[i] in "$`" or cmd[i] == "\\" and cmd[i + 1:i + 2] in ("", "$", "`", "\n"): return None
                if cmd[i] == "\\" and cmd[i + 1] in '"\\': i += 1
                add(cmd[i]); i += 1
            i += 1
        elif ch == "\\":
            if cmd[i + 1:i + 2] in ("", "\n"): return None
            add(cmd[i + 1]); i += 2
        elif ch in " \t": end(); i += 1
        elif ch in ";|&\n":
            two = cmd[i:i + 2]
            if two == "|&" or ch == "&" and two != "&&": return None        # a single & runs what's before it and goes on
            end(); out.append([]); i += 2 if two in ("||", "&&") else 1
        elif ch in "$`<>(){}" or word is None and ch in "#!": return None
        else:
            if ch in "*?[": wild = True
            word, pat, i = (word or "") + ch, pat + ch, i + 1
    end(); return [c for c in out if c]


def expanded(words, base):
    """The words after bash has filled in the wildcards."""
    out = []
    for w, pat in words:
        if pat is None: out.append(w); continue
        if "[^" in pat: return None
        got = glob.glob(os.path.join(base, os.path.expanduser(pat)))
        if len(got) > 2000: return None
        out += [g if os.path.isabs(os.path.expanduser(pat)) else os.path.relpath(g, base) for g in got] or [w]
    return out


def paths(word, base):
    """Every path a word could mean: as it is, or behind = or : or an option's letter."""
    for t in {word, *re.split(r"[=:]", word), word[2:] if word.startswith("-") else word}:
        if t: yield Path(os.path.normpath(os.path.join(base, os.path.expanduser(t))))


def off_limits(p, c):
    try: real = p.resolve()
    except (OSError, RuntimeError, ValueError): return True
    return any(policy.is_secret(x, c) or policy.under(x, c["private_paths"]) for x in (p, real))


def holds_secret(folder, c, most=20000):
    """Whether there's a secret or private file somewhere in a folder. Too big to tell counts as yes."""
    if any(policy.under(p, [str(folder)]) for p in c["private_paths"]): return True
    for at, dirs, files in os.walk(folder):
        for n in dirs + files:
            most -= 1; p = Path(at, n)
            if not most or policy.is_secret(p, c) or p.is_symlink() and off_limits(p, c): return True
    return False


def quiet_repo(at):
    """Whether reading this repository starts nothing but git: its settings and hooks can name programs."""
    git = lambda *a: subprocess.run(["git", "-C", str(at), *a], capture_output=True, text=True, timeout=5)
    where = git("rev-parse", "--show-toplevel", "--git-path", "hooks/post-index-change")
    if where.returncode: return False
    top, hook = where.stdout.splitlines()[:2]
    if (Path(at) / hook).exists() or (Path(top) / ".gitmodules").exists(): return False
    for line in git("config", "--get-regexp", RUNS_THINGS).stdout.splitlines():
        key, _, value = line.partition(" ")
        if not (key == "core.fsmonitor" and value in ("true", "false", "") or key.startswith("filter.lfs.") and re.match(r"git-lfs [\w -]+(%f)?$|true$", value)): return False
    return True


def git_reads(args, base):
    at = Path(base)
    while args[:1] and args[0].startswith("-"):
        if args[0] == "-C" and len(args) > 1: at = at / os.path.expanduser(args[1]); args = args[2:]
        elif args[0] in ("--no-pager", "-P"): args = args[1:]
        else: return False                                                 # -c can name a program to run
    if not args or args[0] not in GIT: return False
    sub, rest = args[0], args[1:]; opts, names = [w for w in rest if w.startswith("-") and w != "--"], [w for w in rest if not w.startswith("-")]
    if not all(re.fullmatch(GIT[sub], o) for o in opts): return False
    if sub in ("branch", "tag") and names and not {"--list", "-l"} & set(opts): return False
    if sub == "remote" and names and (names[0] != "get-url" or opts): return False
    if sub == "config" and not ({"-l", "--list"} & set(opts) and not names or {"--get", "--get-all"} & set(opts) and len(names) == 1): return False
    return quiet_repo(at)


def reads(words, c, base):
    prog, args = words[0], words[1:]
    if any(off_limits(p, c) for w in args for p in paths(w, base)): return False
    if prog == "git": return git_reads(args, base)
    if prog not in OPTIONS: return False
    opts, names = [w for w in args if w.startswith("-") and w not in ("-", "--")], [w for w in args if not w.startswith("-")]
    if not all(re.fullmatch(OPTIONS[prog], o, re.S) for o in opts): return False
    if prog == "uniq" and len(names) > 1: return False                      # the second one is written
    if prog == "less" and any(n.startswith("+") for n in names): return False
    if prog == "date" and names and not names[0].startswith("+") and not opts: return False
    if prog == "sed":
        line = r"(\d+|\$|/[^/]*/)"; return args[:1] == ["-n"] and len(names) > 0 and bool(re.fullmatch(rf"({line}(,(\+?\d+|\$|/[^/]*/))?p;?\s*)+", names[0]))
    if prog == "awk" and re.search(r"system|getline|ARG[VC]|[>@]|\|", " ".join(args).replace("||", "")): return False
    if prog == "jq" and re.search(r"\b(import|include|env)\b|\$ENV", " ".join(args)): return False
    if prog in LOOKS_INSIDE and (prog == "rg" or any(re.match(r"-[a-zA-Z]*[rR]|--(rec|deref|dir)|-d", o) for o in opts)):
        inside = [p for w in args for p in paths(w, base) if p.is_dir()] or [Path(base)]
        return not any(holds_secret(p, c) for p in inside)
    return True


def read_only(cmd, c, cwd=None):
    base = str(cwd or os.getcwd()); split = commands(cmd)
    if split is None: return False
    for part in split:
        try:
            if not (words := expanded(part, base)) or not reads(words, c, base): return False
        except (OSError, ValueError, subprocess.SubprocessError): return False
    return True
