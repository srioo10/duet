#!/usr/bin/env python3
"""Duet: an agent that lives in a terminal, watches what you tell it to, and asks your phone when it has a doubt.

Talk to it in plain words at the prompt or from your phone ("keep an eye on the airlock session", "whats going on").
Words starting with / are exact commands:
    /watch session [name]     follow a Claude Code session live; tell me when it finishes a turn or breaks a rule
    /watch folder PATH        tell me what changes there
    /watch kaggle USER/KERNEL tell me when that run ends
    /watch app NAME           tell me when that app closes or opens
    /watch laptop             check every running program each minute; tell me when something is off
    /programs | /check        everything that's running | anything off right now
    /run DIR: TASK            start a Claude Code agent in DIR on TASK, guarded; doubts come to my phone
    /list | /stop N | /quiet | /loud | /help
    /quit                     from the phone: sleep (model unloaded, watches paused) until /start; in the terminal: exit
Anything else is plain talk: the local model answers with a snapshot of the laptop in view, and can take one of the actions above.

The guard hook asks Duet before it would stop an agent with a question: if the session is watched, Duet asks your phone
and hands your yes or no back to the agent.
"""
import json, os, re, signal, socket, subprocess, sys, threading, time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE)); sys.path.insert(0, str(HERE.parent / "guard"))
import brain, phone, programs

HOME = Path.home()
STATE = HOME / ".local/share/duet"
SOCK = STATE / "duet.sock"
PROJECTS = HOME / ".claude/projects"
GUARD = HERE.parent / "guard" / "duet_guard.py"


def say(*a): print(time.strftime("%H:%M"), *a, flush=True)


TABS = ("Isolated Web Co", "Isolated Servic", "Web Content", "WebExtensions", "Privileged Cont", "RDD Process")      # what Firefox and Zen call their tab processes; ps cuts names at 15 letters

def busiest(ps):
    """The top 8 programs from ps lines of name, %cpu, KB. Names can have spaces; browser tabs count as one program."""
    tot = {}
    for l in ps.splitlines():
        name, cpu, kb = l.rsplit(None, 2); name = "browser tabs" if name.strip() in TABS else name.strip()
        if name in ("llama-server", "ps"): continue      # its own brain and its own look at the list
        c, m = tot.get(name, (0, 0)); tot[name] = c + float(cpu), m + int(kb)
    return "; ".join(f"{n} {c:.1f}% {m // 1024}" for n, (c, m) in sorted(tot.items(), key=lambda x: -x[1][0])[:8])


def snapshot(duet):
    """What Duet can tell Claude about the laptop right now: live Claude sessions, busy apps, power, its own watches."""
    out, now = [], time.time()
    for p in [p for p in sessions() if not headless(p) or duet.watched_session(p.stem)][:6]:
        age = (now - p.stat().st_mtime) / 60
        if age > 60: break
        out.append(f"Claude session in {p.parent.name.split('root-')[-1]} ({'agent Duet started' if headless(p) else 'opened by you'}, id {p.stem[:8]}): "
                   f"last active {age:.0f} min ago; it last said: {last_said(p)[:200]!r}")
    if not out: out.append("No Claude session active in the last hour.")
    ps = subprocess.run(["ps", "-eo", "comm,%cpu,rss", "--sort=-%cpu", "--no-headers"], capture_output=True, text=True).stdout
    out.append("Busiest programs (name, %cpu, MB): " + busiest(ps))
    out.append("Your programs: " + ", ".join(programs.names(programs.scan())))
    try:
        import duet_guard; temp, pct, plugged = duet_guard.laptop()
        out.append(f"CPU temperature {temp:.0f}°C (heat, not usage), battery {pct}% {'plugged in' if plugged else 'on battery'} (charging stops at 80% on purpose)")
    except Exception: pass
    out.append("Duet is watching: " + (duet.context() or "nothing"))
    out.append("Time: " + time.strftime("%a %d %b %H:%M"))
    return "\n".join(out)


def sessions(): return sorted(PROJECTS.glob("*/*.jsonl"), key=lambda p: p.stat().st_mtime, reverse=True)


def headless(path):
    """Started with claude -p (Duet's own calls and agents), not opened by you in a terminal."""
    with path.open("rb") as f: return b'"entrypoint":"sdk-cli"' in f.read(8000)


def last_said(path):
    """The last text the agent wrote in a session file (reads only the tail)."""
    with path.open("rb") as f:
        f.seek(max(0, path.stat().st_size - 200_000)); lines = f.read().decode(errors="replace").splitlines()
    for line in reversed(lines):
        try: j = json.loads(line)
        except ValueError: continue
        c = (j.get("message") or {}).get("content")
        if j.get("type") == "assistant" and isinstance(c, list):
            t = " ".join(b.get("text", "") for b in c if b.get("type") == "text").strip()
            if t: return " ".join(t.split())
    return ""


class Duet:
    def __init__(self, channel):
        self.phone, self.watches, self.n, self.lock, self.loud = channel, {}, 0, threading.Lock(), True
        self.pending = {}                              # question id -> [event, answer]
        self.history = []                              # the last few lines of chat, for brain.chat()
        self.server, self.asleep, self.power = None, False, threading.Lock()

    # ---- talking to you --------------------------------------------------------------------------------------------
    def tell(self, text, urgent=False):
        say("»", text)
        if self.loud or urgent: self.phone.send(text)

    def ask(self, question, timeout=300):
        """Ask your phone (and this terminal); return your answer, or None after timeout. Any channel may answer."""
        with self.lock: self.n += 1; qid = self.n
        ev = threading.Event(); self.pending[qid] = [ev, None]
        say(f"? [{qid}] {question}   (answer here with: {qid} yes / {qid} no / {qid} <text>)")
        self.phone.send(f"Duet asks [{qid}]: {question}\nReply: {qid} yes / {qid} no", buttons=[f"{qid} yes", f"{qid} no"])
        ev.wait(timeout); return self.pending.pop(qid)[1]

    def answered(self, line):
        m = re.match(r"\s*(\d+)\s+(.+)", line)
        if m and int(m[1]) in self.pending:
            slot = self.pending[int(m[1])]; slot[1] = m[2].strip(); slot[0].set(); return True
        if len(self.pending) == 1 and line.strip().lower() in ("y", "yes", "n", "no", "ok", "nope"):     # a bare yes answers the only question
            slot = next(iter(self.pending.values())); slot[1] = line.strip(); slot[0].set(); return True
        return False

    # ---- orders ----------------------------------------------------------------------------------------------------
    def order(self, line, source="terminal"):
        line = line.strip()
        if not line or self.answered(line): return
        if not line.startswith("/"):
            if self.asleep: return self.reply(source, ASLEEP)
            threading.Thread(target=self.talk, args=(line, source), daemon=True).start(); return
        intent = brain.parse(line[1:])
        k = intent.get("do")
        if k == "quit" and source == "phone": return self.reply(source, self.sleep())
        if k == "start": return self.reply(source, self.wake())
        if self.asleep and k != "quit": return self.reply(source, ASLEEP)
        if k == "watch_session": self.add(SessionWatch(self, intent.get("name", "")))
        elif k == "watch_folder": self.add(FolderWatch(self, intent["path"]))
        elif k == "watch_kaggle": self.add(KaggleWatch(self, intent["kernel"]))
        elif k == "watch_laptop": self.add(LaptopWatch(self))
        elif k == "watch_app":
            found = programs.match(intent["name"])
            if not found: raise ValueError(f"nothing called {intent['name']} is running")
            self.add(AppWatch(self, intent["name"].strip().lower()))
        elif k == "programs": self.reply(source, programs.listing())
        elif k == "check": self.reply(source, programs.check())
        elif k == "run": self.add(TaskRun(self, intent["dir"], intent["task"]))
        elif k == "list": self.reply(source, "\n".join(f"[{i}] {w}" + (f"\n   last: {w.recent()[-200:]}" if w.recent() else "") for i, w in self.watches.items()) or "I'm up, watching nothing yet. Try: watch this session")
        elif k == "stop":
            w = self.watches.pop(int(intent["id"]), None)
            if w: w.stopped = True; self.save()
            self.reply(source, f"stopped [{intent['id']}] {w}" if w else "no such watch")
        elif k in ("quiet", "loud"): self.loud = k == "loud"; self.reply(source, f"phone pings {'on' if self.loud else 'only for questions'}")
        elif k == "help": self.reply(source, __doc__.split("\n\n")[1])
        elif k == "quit": raise SystemExit
        else: threading.Thread(target=lambda: self.reply(source, brain.answer(line, self.context())), daemon=True).start()

    def talk(self, line, source):
        """Plain words: Claude answers with the laptop in view, and may pick an action."""
        text, act = brain.chat(line, snapshot(self), self.history[-8:])
        if act and act["do"] in ("programs", "check"):      # send the facts only: the model said "nothing looks off" before the check had run
            text, act = getattr(programs, {"programs": "listing", "check": "check"}[act["do"]])(), None
        self.history += [f"user: {line}", f"duet: {text}"]
        self.reply(source, text)
        if act and act["do"] == "run": return self.confirm_run(act, source)
        if act:
            cmd = {"watch_session": "watch session {name}", "watch_folder": "watch folder {path}", "watch_kaggle": "watch kaggle {kernel}", "watch_app": "watch app {name}", "watch_laptop": "watch laptop", "programs": "programs", "check": "check", "stop": "stop {id}", "list": "list"}[act["do"]]
            try: self.order("/" + cmd.format(**act), source)
            except (KeyError, ValueError) as e: self.reply(source, f"! couldn't do that: {e}")

    def confirm_run(self, intent, source):
        if (self.ask(f"Start an agent in {intent['dir']} on: {intent['task']}?", timeout=600) or "").lower() in ("y", "yes", "ok", "go", "sure", "yep"):
            try: self.add(TaskRun(self, intent["dir"], intent["task"]))
            except ValueError as e: self.reply(source, f"! {e}")
        else: self.reply(source, "ok, not starting it")

    def listen(self):
        for text in self.phone.replies():
            try: self.order(text, "phone")
            except Exception as e: self.reply("phone", f"! {e}")        # this thread must live on: it is what hears /start

    def reply(self, source, text):
        say("»", text)
        if source == "phone": self.phone.send(text)

    def add(self, w):
        with self.lock:
            same = [i for i, x in self.watches.items() if str(x) == str(w)]
            if not same: i = next(k for k in range(1, len(self.watches) + 2) if k not in self.watches); self.watches[i] = w
        if same: return say(f"already watching that: [{same[0]}] {w}")
        say(f"[{i}] {w}"); threading.Thread(target=w.loop, daemon=True).start(); self.save()

    # ---- sleeping, waking and remembering --------------------------------------------------------------------------
    def save(self):
        STATE.mkdir(parents=True, exist_ok=True)
        (STATE / "watches.json").write_text(json.dumps([w.saved for w in list(self.watches.values()) if w.saved]))

    def restore(self):
        """Pick the saved watches back up. Returns the "Duet is up" text."""
        try: saved = json.loads((STATE / "watches.json").read_text())
        except (OSError, ValueError): saved = []
        lost = []
        for kind, arg in saved:
            try:
                if kind == "session" and not any(PROJECTS.glob(f"*/{arg}.jsonl")): raise ValueError("gone")
                self.add(SAVED[kind](self, arg))
            except ValueError: lost.append(f"{kind} {arg}")
        text = "Duet is up."
        if self.watches: text += " Watching: " + "; ".join(f"[{i}] {w}" for i, w in self.watches.items())
        else: text += ' Talk to me normally, like "keep an eye on this session" or "whats going on"'
        return text + (f"\nCouldn't find these any more: {', '.join(lost)}" if lost else "")

    def sleep(self):
        with self.power:
            if self.asleep: return ASLEEP
            self.asleep = True
            for i, w in list(self.watches.items()):
                if w.saved: w.stopped = True; self.watches.pop(i, None)       # not save(): the file is what /start reads
            if self.server: stop(self.server); self.server = None
            text = "Going to sleep: watches paused, " + ("but the model is still loaded, something else started it." if brain.up() else "model unloaded.")
            if self.watches: text += " An agent I started is still working; I'll text you when it's done."
            return text + " Send /start to wake me."

    def wake(self):
        with self.power:
            if not self.asleep: return "I'm already up."
            self.server = brain.serve(); self.asleep = False
            return self.restore() + ("" if brain.up() else "\nMy brain didn't load though, so only / commands work.")

    def context(self):
        return "\n".join(f"[{i}] {w}: {w.recent()}" for i, w in self.watches.items())

    def watched_session(self, sid):
        return sid is not None and any(w.sid == sid for w in self.watches.values())

    # ---- the guard hook's line to Duet -----------------------------------------------------------------------------
    def serve(self):
        STATE.mkdir(parents=True, exist_ok=True)
        if SOCK.exists(): SOCK.unlink()
        s = socket.socket(socket.AF_UNIX); s.bind(str(SOCK)); os.chmod(SOCK, 0o600); s.listen(8)
        while True:
            conn, _ = s.accept(); threading.Thread(target=self.handle, args=(conn,), daemon=True).start()

    def handle(self, conn):
        with conn:
            try: req = json.loads(conn.makefile().readline())
            except ValueError: return
            if not self.watched_session(req.get("session")): out = {"answer": None}
            else:
                ans = self.ask(f"{req.get('where', '')}: {req['why']}\n  {req['what'][:300]}", timeout=req.get("timeout", 300))
                out = {"answer": ans}
            conn.sendall((json.dumps(out) + "\n").encode())


ASLEEP = "I'm asleep. Send /start to wake me."


def stop(server):
    server.terminate()
    try: server.wait(10)
    except subprocess.TimeoutExpired: server.kill(); server.wait()


def running():
    """Is another Duet up? Two would both answer your phone."""
    with socket.socket(socket.AF_UNIX) as s: return s.connect_ex(str(SOCK)) == 0


# ---- watches ---------------------------------------------------------------------------------------------------------

class Watch:
    stopped, sid, saved = False, None, None            # saved: (kind, argument) to pick it up again after a restart
    def recent(self): return ""
    def tell(self, text, urgent=False):
        if not self.stopped: self.duet.tell(text, urgent)


class SessionWatch(Watch):
    """Tails a Claude Code transcript: shows each action, tells you when the agent ends a turn, and what the guard blocked."""
    def __init__(self, duet, name):
        self.duet, self.path = duet, self.find(name); self.sid = self.path.stem; self.last = []; self.where = self.label(); self.saved = ("session", self.sid)

    @staticmethod
    def find(name):
        files = sessions()
        if not files: raise ValueError("no Claude Code sessions found")
        name = name.strip().lower()
        if name in ("", "this", "latest", "last"): return next((p for p in files if not headless(p)), files[0])
        for p in files:
            if p.stem.startswith(name) or name in p.parent.name.lower(): return p
        for p in files[:40]:                            # the slug or first prompt of recent sessions
            if name in p.read_text(errors="replace")[:20000].lower(): return p
        raise ValueError(f"no session matching {name!r}")

    def label(self): return self.path.parent.name.split("-")[-1] + "/" + self.sid[:8]
    def __str__(self): return f"session {self.where}"
    def recent(self): return " | ".join(self.last[-6:])

    def loop(self):
        decisions = STATE / "decisions.jsonl"; dpos = decisions.stat().st_size if decisions.exists() else 0
        with self.path.open(errors="replace") as f:
            f.seek(0, 2); quiet_since = time.time(); said_idle = time.time() - self.path.stat().st_mtime > 900      # already quiet: no news
            while not self.stopped:
                line = f.readline()
                if line:
                    quiet_since, said_idle = time.time(), False; self.event(line)
                else:
                    if time.time() - quiet_since > 900 and not said_idle: self.tell(f"{self}: nothing for 15 min"); said_idle = True
                    if decisions.exists() and decisions.stat().st_size > dpos:
                        with decisions.open() as d:
                            d.seek(dpos); new = d.read(); dpos = decisions.stat().st_size
                        for e in map(json.loads, filter(None, new.splitlines())):
                            if e.get("session") == self.sid and e["decision"] == "deny":
                                self.tell(f"{self}: guard blocked {str((e['input'] or {}).get('command') or (e['input'] or {}).get('file_path'))[:120]} ({e['why']})", urgent=True)
                    time.sleep(1)

    def event(self, line):
        try: j = json.loads(line)
        except ValueError: return
        m = j.get("message") or {}; c = m.get("content")
        if j.get("type") == "assistant" and isinstance(c, list):
            for b in c:
                if b.get("type") == "tool_use":
                    inp = b.get("input") or {}
                    act = f"{b['name']}: {str(inp.get('command') or inp.get('file_path') or inp.get('description') or '')[:100]}".replace("\n", " ")
                    self.last.append(act); say(f"  {self.where}", act)
            if m.get("stop_reason") == "end_turn":
                text = " ".join(b.get("text", "") for b in c if b.get("type") == "text").strip()
                self.tell(f"{self} finished a turn: {brain.summarize(text, self.recent())}")


class FolderWatch(Watch):
    every = 5
    def __init__(self, duet, path):
        self.duet, self.root = duet, Path(path).expanduser().resolve()
        if not self.root.is_dir(): raise ValueError(f"{self.root} isn't a folder")
        self.saved = ("folder", str(self.root))
    def __str__(self): return f"folder {self.root}"

    def snap(self):
        out = {}
        for dp, dirs, files in os.walk(self.root):
            dirs[:] = [d for d in dirs if d not in (".git", "__pycache__", "node_modules", ".venv")]
            for n in files:
                try: out[os.path.join(dp, n)] = os.stat(os.path.join(dp, n)).st_mtime_ns
                except OSError: pass
        return out

    def loop(self):
        # shortcut: polls every few seconds; switch to inotify if you watch huge trees
        before = self.snap()
        while not self.stopped:
            time.sleep(self.every); now = self.snap()
            made = [p for p in now if p not in before]; gone = [p for p in before if p not in now]; changed = [p for p in now if p in before and now[p] != before[p]]
            if made or gone or changed:
                rel = lambda ps: ", ".join(os.path.relpath(p, self.root) for p in ps[:4]) + (f" +{len(ps) - 4}" if len(ps) > 4 else "")
                parts = [f"{k} {rel(v)}" for k, v in (("new", made), ("deleted", gone), ("changed", changed)) if v]
                self.tell(f"{self}: " + "; ".join(parts), urgent=bool(gone))
            before = now


class KaggleWatch(Watch):
    def __init__(self, duet, kernel): self.duet, self.kernel, self.saved = duet, kernel, ("kaggle", kernel)
    def __str__(self): return f"kaggle {self.kernel}"

    def loop(self):
        kaggle = next((p for p in (HOME / ".venvs/kaggle/bin/kaggle", Path("/usr/bin/kaggle")) if p.exists()), "kaggle")
        while not self.stopped:
            out = subprocess.run([str(kaggle), "kernels", "status", self.kernel], capture_output=True, text=True).stdout
            state = (re.search(r'"(?:KernelWorkerStatus\.)?(\w+)"', out) or [None, "unknown"])[1]
            if self.stopped: return
            if state not in ("RUNNING", "QUEUED"):
                self.tell(f"{self} ended: {state}", urgent=True); self.duet.watches = {i: w for i, w in self.duet.watches.items() if w is not self}; self.duet.save(); return
            time.sleep(300)


class AppWatch(Watch):
    every = 10
    def __init__(self, duet, name): self.duet, self.name, self.saved = duet, name, ("app", name)
    def __str__(self): return f"app {self.name}"

    def loop(self):
        was = bool(programs.match(self.name))
        while not self.stopped:
            time.sleep(self.every); now = bool(programs.match(self.name))
            if now != was: self.tell(f"{self.name} {'is open again' if now else 'closed'}", urgent=not now)
            was = now


class LaptopWatch(Watch):
    """Looks at every program once a minute. What was running the first time counts as normal, and it remembers that."""
    every = 60
    def __init__(self, duet, _=""): self.duet, self.saved, self.last = duet, ("laptop", ""), []
    def __str__(self): return "laptop"
    def recent(self): return " | ".join(self.last[-3:])

    def loop(self):
        book, busy, maybe, before, t0 = STATE / "normal.json", {}, set(), [], time.time()
        try: normal = json.loads(book.read_text())
        except (OSError, ValueError): normal = None
        while not self.stopped:
            now, t = programs.scan(), time.time(); strangers, ports = programs.strangers(now), programs.open_ports()
            if normal is None: normal = {"programs": list(strangers), "ports": list(ports), "told": []}
            found = programs.odd(now, programs.failed(), programs.memory())
            for name, pct in programs.cpu(before, now, max(t - t0, 1)).items():
                busy[name] = (busy.get(name, []) + [pct])[-programs.BUSY_FOR:]
            for name in [n for n in busy if n not in {p.name for p in now}]: del busy[name]
            for name, h in busy.items():
                if len(h) == programs.BUSY_FOR and min(h) >= programs.BUSY and name != "llama-server":
                    found[f"busy {name}"] = f"{name} has used {sum(h) / len(h):.0f}% cpu for {programs.BUSY_FOR} minutes (100% is one of {programs.CORES} cores)"
            news = [text for key, text in found.items() if key not in normal["told"]]
            fresh = {k for k in strangers if k not in normal["programs"]}
            for k in fresh & maybe:                    # seen twice, so not just a command passing by
                p = strangers[k]; news.append(f"new program, never seen here before: {p.name}, from {p.exe} (pid {p.pid})"); normal["programs"].append(k)
            maybe = fresh
            for k, port in ports.items():
                if k not in normal["ports"]: news.append(f"{k} now accepts connections from the network (port {port})"); normal["ports"].append(k)
            normal["told"] = list(found)               # once it clears up, it may be told again
            STATE.mkdir(parents=True, exist_ok=True); book.write_text(json.dumps(normal))
            if news: self.last += news; self.tell("laptop: " + "\n".join(news), urgent=True)
            before, t0 = now, t
            for _ in range(self.every):
                if self.stopped: return
                time.sleep(1)


class TaskRun(Watch):
    """A headless Claude Code agent on a task, with the guard on. Its doubts come to your phone through the hook."""
    def __init__(self, duet, d, task):
        self.duet, self.dir, self.task, self.sid, self.last = duet, Path(d).expanduser().resolve(), task, None, []
        if not self.dir.is_dir(): raise ValueError(f"{self.dir} isn't a folder")
        import uuid; self.sid = str(uuid.uuid4())
    def __str__(self): return f"task in {self.dir.name}: {self.task[:60]}"
    def recent(self): return " | ".join(self.last[-6:])

    def loop(self):
        hooks = {"hooks": {"PreToolUse": [{"matcher": "*", "hooks": [{"type": "command", "command": f"python3 {GUARD} hook", "timeout": 600}]}]}}
        p = subprocess.Popen(["claude", "-p", self.task, "--session-id", self.sid, "--settings", json.dumps(hooks), "--permission-mode", "auto", "--output-format", "stream-json", "--verbose"],
                             cwd=self.dir, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        result = ""
        for line in p.stdout:
            if self.stopped: p.terminate(); return
            try: j = json.loads(line)
            except ValueError: continue
            for b in ((j.get("message") or {}).get("content") or []) if j.get("type") == "assistant" else []:
                if b.get("type") == "tool_use": self.last.append(f"{b['name']}: {str((b.get('input') or {}).get('command') or (b.get('input') or {}).get('file_path') or '')[:80]}"); say(f"  task {self.sid[:8]}", self.last[-1])
            if j.get("type") == "result": result = j.get("result") or j.get("subtype", "")
        p.wait(); self.tell(f"{self} done ({'ok' if p.returncode == 0 else f'exit {p.returncode}'}): {brain.summarize(result, self.recent())}", urgent=True)


SAVED = {"session": SessionWatch, "folder": FolderWatch, "kaggle": KaggleWatch, "app": AppWatch, "laptop": LaptopWatch}


def main():
    if sys.argv[1:2] == ["setup-phone"]:
        topic = phone.setup(*sys.argv[2:3])
        sys.exit(f"Install the ntfy app, tap +, subscribe to this topic (keep it secret):\n\n    {topic}\n\nTo send Duet orders from the phone, publish to {topic}-reply (the ntfy web app at ntfy.sh/app can).")
    if running(): sys.exit("Duet is already running, so this would answer your phone twice. To turn that one off: pkill -f agent/duetd.py")
    for sig in (signal.SIGTERM, signal.SIGHUP): signal.signal(sig, lambda *_: sys.exit())     # closing the window also unloads the model
    duet = Duet(phone.channel())
    try:
        duet.server = brain.serve()                    # the local model; stays loaded until Duet sleeps or exits
        up = duet.restore()
        threading.Thread(target=duet.serve, daemon=True).start()
        threading.Thread(target=duet.listen, daemon=True).start()
        say(f"Duet is up. Phone: {duet.phone}. Type /help."); duet.phone.send(up)
        for line in sys.stdin:
            try: duet.order(line)
            except (ValueError, KeyError) as e: say("!", e)
    except (KeyboardInterrupt, SystemExit): pass
    finally:
        if SOCK.exists(): SOCK.unlink()
        if duet.server: stop(duet.server)


if __name__ == "__main__":
    main()
