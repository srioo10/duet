"""What Duet can do. The model picks tools and sees what each one returned, for as many steps as the job needs.

Looking is free. A shell command that could change anything is run in the guard's throwaway copy of the machine first, and
you're asked with what it really did there, not with what the model says it does. Text Duet read from files or programs can
carry orders of its own, so after reading any, everything that lasts or acts is asked too.
"""
import json, os, re, shutil, subprocess, sys, time
from pathlib import Path

import programs
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "guard"))
import duet_guard, policy, shadow

HOME = Path.home()
YES = ("y", "yes", "ok", "go", "sure", "yep", "do it")
S = lambda about, **more: {"type": "string", "description": about, **more}


def sh(*args, timeout=15, cwd=None):
    try: p = subprocess.run(args, capture_output=True, text=True, errors="replace", timeout=timeout, cwd=cwd, stdin=subprocess.DEVNULL); return (p.stdout + p.stderr).strip()
    except (OSError, subprocess.TimeoutExpired) as e: return f"(failed: {e})"


def path_of(text): return Path(os.path.expanduser(text.strip() or "~")).resolve()


# ---- when ------------------------------------------------------------------------------------------------------------

UNIT = {"s": 1, "m": 60, "h": 3600, "d": 86400}

def when(text, now=None):
    """'in 20 min', 'at 18:30', 'tomorrow 9am', 'every day at 9' -> (time, daily). Plain code, so a time is never the model's guess."""
    now = now or time.time(); t = text.strip().lower()
    if m := re.fullmatch(r"(?:in\s+)?(\d+(?:\.\d+)?|an?|half an)\s*(s|m|h|d)[a-z]*", t): return now + (.5 if m[1] == "half an" else 1 if m[1] in ("a", "an") else float(m[1])) * UNIT[m[2]], False
    m = re.fullmatch(r"(every\s*day|daily|tomorrow|today|tonight)?\s*(?:at\s+)?(\d{1,2})(?:[:.](\d{2}))?\s*(am|pm)?\s*(tomorrow|today|tonight|every\s*day|daily)?", t)
    if not m or int(m[2]) > 23 or int(m[3] or 0) > 59: raise ValueError(f"I can't read the time {text!r}. Try 'in 20 min', 'at 18:30' or 'every day at 9'")
    day, hour = m[1] or m[5] or "", int(m[2]) % 12 + 12 * (m[4] == "pm") if m[4] else int(m[2])
    if day == "tonight" and hour < 12 and not m[4]: hour += 12
    d = list(time.localtime(now)); d[3:6] = hour, int(m[3] or 0), 0; d[8] = -1
    if day == "tomorrow": d[2] += 1
    if time.mktime(tuple(d)) <= now: d[2] += 1
    return time.mktime(tuple(d)), day.startswith(("every", "daily"))


# ---- looking -----------------------------------------------------------------------------------------------------------

def work(days=1):
    """Commits and uncommitted work in your git projects."""
    out = []
    for g in sorted({p.parent for depth in ("*", "*/*", "*/*/*", "*/*/*/*") for p in (HOME / "Desktop").glob(depth + "/.git")}):
        done = sh("git", "log", "--all", f"--since={days} days ago", "--format=%h %s", cwd=g).splitlines(); left = sh("git", "status", "--short", cwd=g).splitlines()
        if done: out.append(f"{g.name}: {len(done)} commits ({'; '.join(l[8:80] for l in done[:3])})" + (f", {len(left)} files not committed" if left else ""))
    return "\n".join(out) or "no commits today"


def look(t, at):
    d = t.duet
    if at == "programs": return programs.listing()
    if at == "problems": return programs.check()
    if at == "watches": return d.context() or "watching nothing"
    if at == "sessions": t.outside = True; return d.sessions_text()
    if at == "power":
        temp, pct, plugged = duet_guard.laptop(); return f"battery {pct}% {'plugged in (charging stops at 80% on purpose)' if plugged else 'and not charging, it is unplugged'}, CPU {temp or 0:.0f}°C"
    if at == "busy": return "busiest programs (name, % of one core, MB): " + d.busiest() + f"\nmemory {programs.memory():.0f}% free, load {os.getloadavg()[0]:.1f} on {os.cpu_count()} cores"
    if at == "disk": return sh("df", "-h", "--output=target,size,avail,pcent", "/", str(HOME))
    if at == "network": return sh("ip", "-br", "addr") + "\nopen to the network: " + (", ".join(f"{k} ({v})" for k, v in programs.open_ports().items()) or "nothing")
    if at == "work": t.outside = True; return work()
    return "no such place to look"


def find(t, text, folder="~"):
    """Files by name, then by what's in them. If that finds nothing, it looks in the whole home folder, and then for any one of the words."""
    root = path_of(folder); t.outside = True; words = [w for w in re.findall(r"[\w.@+-]+", text) if len(w) > 2] or [text]
    if not root.is_dir(): root = Path.home()
    skip = [x for d in (".git", "node_modules", ".venv", "__pycache__", ".cache", "private") for x in ("-g", f"!**/{d}/**")]
    c = policy.config(); ok = lambda p: not policy.is_secret(p, c) and not policy.under(p, c["private_paths"])
    for where, any_word in dict.fromkeys([(root, False), (Path.home(), False), (Path.home(), True)]):
        many = any if any_word else all; names = [l for l in sh("rg", "--files", *skip, str(where), timeout=20).splitlines() if many(w.lower() in l[len(str(where)):].lower() for w in words) and ok(l)]
        names.sort(key=lambda l: -sum(w.lower() in l.lower() for w in words))
        inside = [l[:200] for l in sh("rg", "-inF", "--max-count", "2", "--max-filesize", "1M", *skip, *[x for w in (words if any_word else [text]) for x in ("-e", w)], str(where), timeout=20).splitlines() if ok(l.split(":")[0])]
        if names or inside: break
    return ("nothing has all of that, these have some of it\n" if any_word and (names or inside) else "") + "by name:\n" + ("\n".join(names[:15]) or "none") + "\nby content:\n" + ("\n".join(inside[:12]) or "none")


def read(t, path):
    p = path_of(path); no, why = policy.judge_path("Read", p, c := policy.config())
    if no or policy.under(str(p), c["private_paths"]): return f"not reading that: {why or 'it is private'}"
    if p.is_dir(): return "folder with: " + ", ".join(sorted(x.name + "/" * x.is_dir() for x in p.iterdir())[:60])
    t.outside = True
    try:
        with p.open("rb") as f: raw = f.read(6001)
    except OSError as e: return f"can't read it: {e}"
    return "not a text file" if b"\0" in raw else raw[:6000].decode(errors="replace") + ("\n(there's more)" if len(raw) > 6000 else "")


# ---- acting ------------------------------------------------------------------------------------------------------------

def effects(fx):
    """What a command did in the throwaway copy, in words."""
    short = lambda ps: ", ".join(p.replace(str(HOME), "~") for p in ps[:4]) + (f" and {len(ps) - 4} more" if len(ps) > 4 else "")
    parts = [f"{k} {short(v)}" for k, v in (("deletes", fx["deleted"]), ("writes", fx["written"]), ("connects to", fx["connects"]), ("opens", [o[0] for o in fx["opens"]])) if v]
    if fx["signals"]: parts.append("sends signals to other programs")
    if fx["timed_out"]: parts.append("was still running when I stopped looking")
    return "; ".join(parts) or "changes no files"


def run_command(t, command):
    c = policy.config()
    if not duet_guard.plainly_read_only(command, c):
        try: fx = shadow.run(command, HOME, timeout=c["shadow_timeout"], extra_layers=c["protected_paths"] + c["private_paths"])
        except Exception as e: return f"I couldn't try it safely first ({type(e).__name__}), so I didn't run it"
        no, why = policy.judge_effects(fx, c, t.said.lower())
        if no == "deny": return f"not run, your own rule stops it: {why}"
        if not t.sure(f"Run this?\n{command}\n\nI tried it in a throwaway copy: it {effects(fx)}." + (f"\nCareful: {why}" if no else "")): return "they said no, so it wasn't run"
    t.outside = True
    return sh("bash", "-c", command, timeout=60, cwd=HOME)[:4000] or "done, it printed nothing"


def apps():
    """{name: desktop file} for the apps you have installed."""
    out = {}
    for d in (Path("/usr/share/applications"), Path("/var/lib/flatpak/exports/share/applications"), HOME / ".local/share/flatpak/exports/share/applications", HOME / ".local/share/applications"):
        for p in d.glob("*.desktop"):
            if m := re.search(r"^Name=(.+)$", p.read_text(errors="replace"), re.M): out[m[1].lower()] = p
    return out


def control(t, what, value=""):
    v = value.strip().lower()
    if what == "open_app":
        have = apps(); got = v in have and v or next((n for n in sorted(have, key=len) if v and v in n), None)
        if not got: return f"no app called {value}"
        subprocess.Popen(["gio", "launch", str(have[got])], start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL); return f"opened {got}"
    if what in ("play", "pause", "next", "previous"):
        if v in ("mute", "pause", "stop", "next", "previous"): return f"{what} takes no value. Did you mean what={'volume' if v == 'mute' else 'pause' if v == 'stop' else v}?"
        got = sh("playerctl", what); return got or f"{what}: ok. Now: " + sh("playerctl", "metadata", "--format", "{{artist}} - {{title}}")
    if what in ("volume", "brightness"):
        m = re.fullmatch(r"(up|down|[+-])?\s*(\d{1,3})?\s*%?\s*([+-])?|mute|unmute", v)
        if not m or not v: return "say a number like 40, or up or down"
        if v in ("mute", "unmute"): return sh("wpctl", "set-mute", "@DEFAULT_AUDIO_SINK@", str(int(v == "mute"))) or v + "d"
        sign = {"up": "+", "down": "-"}.get(m[1], m[1] or m[3] or ""); n = min(int(m[2] or 10), 100)
        if what == "volume": sh("wpctl", "set-volume", "-l", "1", "@DEFAULT_AUDIO_SINK@", f"{n}%{sign}"); return sh("wpctl", "get-volume", "@DEFAULT_AUDIO_SINK@")
        return sh("brightnessctl", "-m", "set", f"{n}%{sign}" if sign else f"{max(n, 1)}%")
    return "can't control that"


def remind(t, text, at):
    due, daily = when(at); t.duet.remind(text, due, daily); return f"reminder set for {time.strftime('%a %H:%M', time.localtime(due))}{', every day' if daily else ''}"


def remember(t, fact):
    if policy.is_secret(fact, policy.config()) or re.search(r"(?i)\b(password|passcode|api.?key|token|secret)\b.{0,12}\S{6,}", fact): return "that looks like a secret, so I'm not keeping it"
    if t.outside and not t.sure(f"Remember this from now on?\n{fact}"): return "they said no"
    t.duet.remember(fact); return "remembered"


WANTS_NEWS = r"(?i)\b(watch|keep|eye|tell|ping|text|message|notify|alert|let me know|when|once|after|if|as soon|monitor|follow|track|yes|yeah|sure|ok|okay|do it)\b"


def asked_for(then, said):
    """A small model likes to invent a next step. Keep it only if most of its words are yours."""
    words = lambda x: {w for w in re.findall(r"[a-z0-9]{3,}", x.lower()) if w not in ("the", "and", "you", "that", "when", "done", "let", "know", "tell", "user", "finishes", "finished")}
    mine = words(said); w = words(then); return bool(w) and sum(any(x[:4] == m[:4] for m in mine) for x in w) >= .6 * len(w)


def watch(t, kind, target="", then=""):
    if not re.search(WANTS_NEWS, t.said): return "not started: they didn't ask to be told about anything. Just answer them"
    then = then if asked_for(then, t.said) else ""
    if then and t.outside and not t.sure(f"When {kind} {target} has news, do this?\n{then}"): return "they said no"
    return t.duet.watch(kind, target, then)


def stop_watch(t, number): return t.duet.unwatch(number)


def start_agent(t, folder, task):
    if not path_of(folder).is_dir(): return f"{folder} isn't a folder"
    if not t.sure(f"Start an agent in {folder} on: {task}?"): return "they said no, so it wasn't started"
    return t.duet.start_agent(folder, task)


TOOLS = {
    "look": (look, "Look at this laptop right now. Use it before stating any fact about the laptop.", {"at": S("sessions = Claude Code sessions and what they last said, like whether tests passed; busy = what uses cpu and memory; power = battery and temperature; programs = everything open; problems = check for anything odd or broken; work = git commits made today; network = this laptop's IP address and what is open to the network; watches = what Duet is watching", enum=["sessions", "busy", "power", "programs", "problems", "disk", "network", "work", "watches"])}, ["at"]),
    "find": (find, "Search the user's files, by name and by the text in them. Their todo list, exam dates, plans and notes are in files, so this answers questions about those.", {"text": S("words to look for"), "folder": S("where, like ~/Documents. Default: home")}, ["text"]),
    "read": (read, "Read a text file or list a folder.", {"path": S("the path")}, ["path"]),
    "run_command": (run_command, "Run a shell command when no other tool fits. Commands that change something are shown to the user first.", {"command": S("bash")}, ["command"]),
    "control": (control, "Open an app, or control music, volume and brightness.", {"what": S("which. next = skip this song, previous = go back a song, pause and play are for music", enum=["open_app", "play", "pause", "next", "previous", "volume", "brightness"]), "value": S("the app's name for open_app; a number, up, down or mute for volume; nothing for music")}, ["what"]),
    "remind": (remind, "Remind the user later.", {"text": S("what to tell them"), "at": S("like: in 20 min, at 18:30, tomorrow 9am, every day at 9")}, ["text", "at"]),
    "remember": (remember, "Keep a lasting fact or preference the user told you about themselves.", {"fact": S("one short sentence")}, ["fact"]),
    "watch": (watch, "Keep an eye on something from now on and message the user when it finishes or changes.", {"kind": S("session = a Claude Code session; kaggle = a Kaggle run; app = a program closing or opening; laptop = anything odd", enum=["session", "folder", "kaggle", "app", "laptop"]), "target": S("project name or latest, folder path, user/kernel, or app name"), "then": S("the job to do once it happens, like: start an agent in ~/x to plot the results. Leave it out if they only want to be told")}, ["kind"]),
    "stop_watch": (stop_watch, "Stop one of the numbered watches or reminders.", {"number": S("its number")}, ["number"]),
    "start_agent": (start_agent, "Hand a coding job in a project folder to an agent: fix a test, add a feature, write code. It finds its own way around, so call this straight away.", {"folder": S("the folder"), "task": S("the task")}, ["folder", "task"]),
}
SPEC = [{"type": "function", "function": {"name": n, "description": about, "parameters": {"type": "object", "properties": props, "required": need}}} for n, (_, about, props, need) in TOOLS.items()]


class Turn:
    """One message from you, and everything done for it."""
    def __init__(self, duet, said, outside=False): self.duet, self.said, self.outside = duet, said, outside      # outside: has it read text that someone else may have written?
    def sure(self, question): return (self.duet.ask(question, timeout=600) or "").strip().lower() in YES

    def use(self, name, args):
        if name not in TOOLS: return f"there is no tool called {name}"
        fn, _, props, need = TOOLS[name]; args = {k: str(v) for k, v in args.items() if k in props and v is not None}
        if missing := [k for k in need if not args.get(k, "").strip()]: return f"missing: {', '.join(missing)}"
        for k, v in args.items():
            if "enum" in props[k] and v not in props[k]["enum"]: return f"{k} must be one of: {', '.join(props[k]['enum'])}"
        try: return str(fn(self, **args))
        except (ValueError, OSError) as e: return f"didn't work: {e}"
