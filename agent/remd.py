#!/usr/bin/env python3
"""REM: an agent that lives in a terminal, watches what you tell it to, and asks your phone when it has a doubt.

Talk to it in plain words at the prompt or from your phone ("keep an eye on the airlock session", "whats going on").
Words starting with / are exact commands:
    /watch session [name]     follow a Claude Code session live; tell me when it finishes a turn or breaks a rule
    /watch folder PATH        tell me what changes there
    /watch kaggle USER/KERNEL tell me when that run ends
    /watch app NAME           tell me when that app closes or opens
    /watch laptop             check every running program each minute; tell me when something is off
    /programs | /check        everything that's running | anything off right now
    /run DIR: TASK            start a Claude Code agent in DIR on TASK, guarded; doubts come to my phone
    /remind TIME: TEXT        in 20 min, at 18:30, tomorrow 9am, every day at 9
    /memory | /forget N       what you told me to remember
    /wrong TEXT               the last answer was wrong, and what it should have done; it practises that while the laptop is idle
    /lessons | /unlearn N     what it learned from you, and drop one
    /list | /stop N | /quiet | /loud | /new (forget this chat) | /help
    /quit                     from the phone: sleep (model unloaded, watches paused) until /start; in the terminal: exit
Anything else is plain talk: a local model works it out with the tools in tools.py. It can look around, find and read files, run
commands (you see what one would change before it runs), open apps, play music, set reminders, and do a next step when a watch fires.

The guard hook asks REM before it would stop an agent with a question: if the session is watched, REM asks your phone
and hands your yes or no back to the agent.
"""
import collections, copy, json, os, re, shutil, signal, socket, subprocess, sys, threading, time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE)); sys.path.insert(0, str(HERE.parent / "guard"))
import brain, lessons, phone, programs, tools

HOME = Path.home()
STATE = HOME / ".local/share/rem"
SOCK = STATE / "rem.sock"
PROJECTS = HOME / ".claude/projects"
GUARD = HERE.parent / "guard" / "rem_guard.py"


DIM, BLUE, OFF = ("\033[2m", "\033[1;34m", "\033[0m") if sys.stdout.isatty() else ("", "", ""); PROMPT = "› "; TYPING = threading.RLock(); SAVING = threading.Lock()


def store(name, data):
    """Writes a state file whole or not at all, so a restart halfway never finds an empty one. `data` is called once it's this writer's turn."""
    with SAVING: at = STATE; at.mkdir(parents=True, exist_ok=True); new = at / (name + ".new"); new.touch(0o600); new.write_text(json.dumps(data(), indent=1)); os.replace(new, at / name)


def above(text, end="\n"):
    """Print without tearing up the line you're typing: clear it, print, then put it back."""
    with TYPING:
        if not (sys.stdin.isatty() and DIM): print(text, end=end, flush=True); return
        import readline
        print("\r\033[K" + text + ("\n" + PROMPT + readline.get_line_buffer() if end else ""), end="", flush=True)


def say(*a): above(f"{DIM}{time.strftime('%H:%M')}{OFF} " + " ".join(str(x) for x in a))


TABS = ("Isolated Web Co", "Isolated Servic", "Web Content", "WebExtensions", "Privileged Cont", "RDD Process")      # what Firefox and Zen call their tab processes; ps cuts names at 15 letters

def busiest(ps):
    """What uses the most cpu and the most memory, from lines of name, %cpu, KB. Names can have spaces; browser tabs count as one program."""
    tot = {}
    for l in ps.splitlines():
        name, cpu, kb = l.rsplit(None, 2); name = "browser tabs" if name.strip() in TABS else name.strip()
        if name in ("llama-server", "ps"): continue      # its own brain and its own look at the list
        c, m = tot.get(name, (0, 0)); tot[name] = c + float(cpu), m + int(kb)
    size = lambda kb: f"{kb / 2**20:.1f} GB" if kb >= 2**20 else f"{kb // 1024} MB"
    return ("most cpu (100% is one core): " + ", ".join(f"{n} {c:.0f}%" for n, (c, m) in sorted(tot.items(), key=lambda x: -x[1][0])[:5]) + "\nmost memory: " + ", ".join(f"{n} {size(m)}" for n, (c, m) in sorted(tot.items(), key=lambda x: -x[1][1])[:4]))


def sessions(): return sorted(PROJECTS.glob("*/*.jsonl"), key=lambda p: p.stat().st_mtime, reverse=True)


def headless(path):
    """Started with claude -p (REM's own calls and agents), not opened by you in a terminal."""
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


class REM:
    def __init__(self, channel):
        self.phone, self.watches, self.n, self.lock, self.loud = channel, {}, 0, threading.Lock(), True
        self.pending = {}                              # question id -> [event, answer]
        self.history = []                              # the chat so far, for brain.chat()
        self.thinking = threading.Lock()               # one message at a time, in the order they came
        self.server, self.asleep, self.power = None, False, threading.Lock()
        self.last, self.asked_why = None, None         # the last message you typed and what came of it; the one it asked "what was wrong?" about
        self.heard, self.waiting, self.studying = time.time(), 0, threading.Lock()

    # ---- talking to you --------------------------------------------------------------------------------------------
    def tell(self, text, urgent=False):
        say("»", text)
        if self.loud or urgent: self.phone.send(text)

    def ask(self, question, timeout=300):
        """Ask your phone (and this terminal); return your answer, or None after timeout. Any channel may answer."""
        with self.lock: self.n += 1; qid = self.n
        ev = threading.Event(); self.pending[qid] = [ev, None]
        say(f"? [{qid}] {question}   (answer here with: {qid} yes / {qid} no / {qid} <text>)")
        self.phone.send(f"REM asks [{qid}]: {question}\nReply: {qid} yes / {qid} no", buttons=[f"{qid} yes", f"{qid} no"])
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
        self.heard = time.time(); about, self.asked_why = self.asked_why, None
        if not line.startswith("/"):
            if about: return self.reply(source, "OK, never mind." if re.fullmatch(r"(?i)(?:no|nvm|never ?mind|nothing|cancel|forget it)[.! ]*", line) else self.learn(about, line))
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
            self.reply(source, self.unwatch(intent["id"]))
        elif k in ("quiet", "loud"): self.loud = k == "loud"; self.reply(source, f"phone pings {'on' if self.loud else 'only for questions'}")
        elif k == "remind": self.remind(intent["text"], *tools.when(intent["at"]))
        elif k == "memory": self.reply(source, "\n".join(f"{i}. {f}" for i, f in enumerate(self.facts(), 1)) or "nothing yet")
        elif k == "forget":
            facts = self.facts(); i = int(intent["id"]); gone = facts.pop(i - 1) if 0 < i <= len(facts) else None
            if gone: self.keep(facts)
            self.reply(source, f"forgot: {gone}" if gone else "no such memory, /memory lists them")
        elif k == "wrong":
            if not self.last: self.reply(source, "Nothing to correct yet. Say it right after an answer I got wrong.")
            elif intent.get("text"): self.reply(source, self.learn(self.last, intent["text"]))
            else: self.asked_why = self.last; self.reply(source, f'What should I have done with "{self.last["said"][:80]}"?')
        elif k == "lessons": self.reply(source, self.lessons_text())
        elif k == "unlearn": self.reply(source, self.unlearn(int(intent["id"])))
        elif k == "new": self.history = []; self.reply(source, "fresh start")
        elif k == "help": self.reply(source, __doc__.split("\n\n")[1])
        elif k == "quit": raise SystemExit
        else: self.reply(source, "I don't know that command, /help lists them")

    def talk(self, line, source, outside=False):
        """Plain words. The answer shows up in the terminal while it's being written, and goes to the phone whole."""
        self.waiting += 1
        with self.thinking:
            self.waiting -= 1; fresh = [True]
            def show(text, tool):
                if tool: say(f"{DIM}  · {text}{OFF}"); fresh[0] = True
                elif not sys.stdin.isatty(): pass                       # no terminal to write in; reply() prints it
                else:
                    with TYPING: print(("\r\033[K" + f"{BLUE}rem{OFF} " if fresh[0] else "") + text, end="", flush=True); fresh[0] = False
            turn = tools.Turn(self, line, outside); used, taught = ([], "") if outside else lessons.prepare(turn, [l for l in self.lessons() if l["state"] == "kept"], self.good()); text = brain.chat(line, turn, tools.SPEC, now := self.now(), self.history, self.facts(), show, taught=taught, parts=lessons.parts(used))
            if self.last: self.went_well(self.last)              # you went on without a /wrong
            self.last = None if outside else {"said": line, "did": lessons.acts(turn.steps), "reply": text[:600], "used": [l["at"] for l in used]}          # a next step carries a watch's news, which isn't your words
            self.history += [{"role": "user", "content": brain.sent(line, now)}, {"role": "assistant", "content": text[:1500]}]
            if len(self.history) > 20: self.history = self.history[-10:]          # cut rarely: the model has read this far already, and a cut makes it read the chat again
            if fresh[0]: return self.reply(source, text)
            with TYPING: print("\n" + PROMPT, end="", flush=True)
            if source == "phone": self.phone.send(text)

    def now(self): return f"{time.strftime('%A %d %B %H:%M')}; REM is watching: " + ("; ".join(f"[{i}] {w}" for i, w in self.watches.items()) or "nothing")

    # ---- what the tools in tools.py need -----------------------------------------------------------------------------
    def busiest(self):
        """Over half a second, now. ps would give each program's average since it started."""
        a, t = programs.scan(), time.time(); time.sleep(0.5); b = programs.scan(); use = programs.cpu(a, b, time.time() - t); kb = collections.Counter()
        for p in b: kb[p.name] += int(p.mb * 1024)
        return busiest("\n".join(f"{n} {use[n]:.1f} {m}" for n, m in kb.items()))


    def sessions_text(self):
        out, now = [], time.time()
        for p in [p for p in sessions() if not headless(p) or self.watched_session(p.stem)][:6]:
            age = (now - p.stat().st_mtime) / 60
            if age < 60: out.append(f"{p.parent.name.split('root-')[-1]} ({'agent REM started' if headless(p) else 'opened by you'}, id {p.stem[:8]}): last active {age:.0f} min ago, last said: {last_said(p)[:500]!r}")
        return "\n".join(out) or "no Claude session active in the last hour"

    def facts(self):
        try: return json.loads((STATE / "memory.json").read_text())
        except (OSError, ValueError): return []

    # ---- learning from /wrong ----------------------------------------------------------------------------------------
    def book(self, name):
        try: return json.loads((STATE / name).read_text())
        except (OSError, ValueError): return []

    def lessons(self): return self.book("lessons.json")
    def good(self): return self.book("good.json")

    def went_well(self, ex):
        if tools.secret(ex["said"]): return
        with self.studying: store("good.json", lambda: [g for g in self.good() if g["said"] != ex["said"]][-59:] + [{k: ex[k] for k in ("said", "did")}])

    def learn(self, ex, words):
        """Keeps your correction. It isn't used until it has passed the rehearsal."""
        if tools.secret(words) or tools.secret(ex["said"]): return "that has something that looks like a secret in it, so I'm not keeping it"
        new = {"at": time.time(), "said": ex["said"][:500], "wrong": words[:500], "did": ex["did"], "reply": ex["reply"], "state": "new", "why": "", "steps": [], "not_for": []}
        with self.studying:
            old = [l for l in self.lessons() if l["said"] != ex["said"]]
            for l in old:
                if l["at"] in ex["used"]: l["not_for"] = l["not_for"][-9:] + [ex["said"]]          # that lesson was used here and shouldn't have been
            store("lessons.json", lambda: old[-199:] + [new])
        if self.history and self.history[-1]["content"] == ex["reply"][:1500]: del self.history[-2:]          # or it copies its own mistake
        if self.last is ex: self.last = None
        return "Got it. I'll practise that while the laptop is idle and use it once it works. /lessons shows how it went."

    def unlearn(self, n):
        with self.studying:
            all_ = self.lessons(); gone = all_.pop(n - 1) if 0 < n <= len(all_) else None
            if gone: store("lessons.json", lambda: all_)
        return f'dropped: "{gone["said"]}"' if gone else "no such lesson, /lessons lists them"

    def lessons_text(self):
        how = {"kept": lambda l: "in use", "new": lambda l: "waiting for a quiet moment to practise", "parked": lambda l: f"not used: {l['why']}"}
        return "\n".join(f'{i}. "{l["said"][:80]}": {l["wrong"][:160]}\n   {how[l["state"]](l)}' for i, l in enumerate(self.lessons(), 1)) or "nothing yet. When I get something wrong, say /wrong and what I should have done"

    def study(self):
        """Rehearse one new lesson. A message from you ends it at the model's next step, and the lesson is tried again later."""
        all_ = self.lessons(); new = next((l for l in all_ if l["state"] == "new"), None)
        if not new: return False
        with self.thinking:
            try: state, why, steps, off = lessons.rehearse(new, [l for l in all_ if l["state"] == "kept"], self.good(), lambda: Dry(self), self.now(), self.facts(), lambda: self.waiting or self.asleep)
            except lessons.Hurry: return False
            finally: self.waiting or self.asleep or brain.warm(tools.SPEC, self.facts(), self.history)          # so your next message doesn't pay for this
        with self.studying: store("lessons.json", lambda: [{**l, "state": state, "why": why, "steps": steps, "off": off} if l["at"] == new["at"] else l for l in self.lessons()])
        say(f'practised "{new["said"][:60]}": {"it works, so I use it from now on" if state == "kept" else "not used, " + why}'); return True

    def practise(self):
        while True:
            time.sleep(5)
            if not self.asleep and time.time() - self.heard > 60 and os.getloadavg()[0] < programs.CORES / 2 and brain.up():
                try: self.study()
                except Exception as e: say("!", f"couldn't practise: {e}")

    def keep(self, facts): store("memory.json", lambda: facts)
    def remember(self, fact): self.keep([f for f in self.facts() if f != fact][-29:] + [fact])      # the newest 30, all of them are read with every message
    def remind(self, text, due, daily=False): self.add(Reminder(self, json.dumps([text, due, daily])))

    def watch(self, kind, target="", then=""):
        if kind == "app" and not programs.match(target): return f"nothing called {target} is running"
        if kind == "kaggle" and not re.fullmatch(r"[\w.-]+/[\w.-]+", target): return "a Kaggle run is written user/name"
        if kind != "laptop" and not target.strip(): return "watch which one?"
        w = SAVED[kind](self, target.strip().lower() if kind == "app" else target); w.then = then.strip(); got = self.add(w)
        if got is None and w.then:                          # it's already being watched, so that watch gets the next step
            next(x for x in self.watches.values() if str(x) == str(w)).then = w.then; self.save(); return f"already watching that, and when it has news: {w.then}"
        return ("already watching that" if got is None else f"watching it as [{got}]") + (f", and then: {w.then}" if w.then and got else "")

    def unwatch(self, i):
        w = self.watches.pop(int(i), None) if str(i).strip().isdigit() else None
        if w: w.stopped = True; self.save()
        return f"stopped [{i}] {w}" if w else "no such watch"

    def start_agent(self, folder, task): return f"started as [{self.add(TaskRun(self, folder, task))}]"

    def next_step(self, news, then):
        """A watch had a next step and it just fired. The news may hold someone else's words, so anything it leads to is asked first."""
        threading.Thread(target=self.talk, args=(f"This just happened: {news}\nEarlier I told you to do this when it does: {then}\nDo it now.", "phone", True), daemon=True).start()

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
        if same: say(f"already watching that: [{same[0]}] {w}"); return None
        say(f"[{i}] {w}"); threading.Thread(target=w.run, daemon=True).start(); self.save(); return i

    # ---- sleeping, waking and remembering --------------------------------------------------------------------------
    def save(self): store("watches.json", lambda: [[*w.saved, w.then] for w in list(self.watches.values()) if w.saved])

    def restore(self):
        """Pick the saved watches back up. Returns the "REM is up" text."""
        try: saved = json.loads((STATE / "watches.json").read_text())
        except (OSError, ValueError): saved = []
        lost = []
        for kind, arg, *then in saved:
            try:
                if kind == "session" and not any(PROJECTS.glob(f"*/{arg}.jsonl")): raise ValueError("gone")
                w = SAVED[kind](self, arg); w.then = (then or [""])[0]; self.add(w)
            except ValueError as e: lost.append(f"{kind} {arg}" + (f" ({e})" if kind == "kaggle" else ""))
        text = "REM is up."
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
            if any(not w.finished for w in self.watches.values()): text += " An agent I started is still working; I'll text you when it's done."
            return text + " Send /start to wake me."

    def wake(self):
        with self.power:
            if not self.asleep: return "I'm already up."
            self.server = brain.serve(); self.asleep = False; self.warm()
            return self.restore() + ("" if brain.up() else "\nMy brain didn't load though, so only / commands work.")

    def warm(self): threading.Thread(target=brain.warm, args=(tools.SPEC, self.facts()), daemon=True).start()

    def context(self):
        return "\n".join(f"[{i}] {w}: {w.recent()}" for i, w in self.watches.items())

    def watched_session(self, sid):
        return sid is not None and any(w.sid == sid for w in self.watches.values())

    # ---- the guard hook's line to REM -----------------------------------------------------------------------------
    def serve(self):
        STATE.mkdir(parents=True, exist_ok=True)
        new = SOCK.with_suffix(".new"); new.unlink(missing_ok=True)      # it gets its real name once it's private and listening
        s = socket.socket(socket.AF_UNIX); s.bind(str(new)); os.chmod(new, 0o600); s.listen(8); os.replace(new, SOCK)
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


class Dry(REM):
    """REM for a rehearsal: it sees the same laptop and watches, and every change stays in here."""
    def __init__(self, real): super().__init__(phone.Terminal()); self.watches = {i: copy.copy(w) for i, w in list(real.watches.items())}; [setattr(w, "rem", self) for w in self.watches.values()]
    def ask(self, question, timeout=300): return "yes"
    def tell(self, text, urgent=False): pass
    def keep(self, facts): pass
    def save(self): pass
    def add(self, w):
        if any(str(x) == str(w) for x in self.watches.values()): return None
        i = next(k for k in range(1, len(self.watches) + 2) if k not in self.watches); self.watches[i] = w; return i
    def unwatch(self, i): w = self.watches.pop(int(i), None) if str(i).strip().isdigit() else None; return f"stopped [{i}] {w}" if w else "no such watch"


ASLEEP = "I'm asleep. Send /start to wake me."


def stop(server):
    server.terminate()
    try: server.wait(10)
    except subprocess.TimeoutExpired: server.kill(); server.wait()


def running():
    """Is another REM up? Two would both answer your phone."""
    with socket.socket(socket.AF_UNIX) as s: return s.connect_ex(str(SOCK)) == 0


# ---- watches ---------------------------------------------------------------------------------------------------------

class Watch:
    stopped, finished, sid, saved = False, False, None, None            # saved: (kind, argument) to pick it up again after a restart
    def recent(self): return ""
    then = ""                                          # a next step in plain words, done once when there's news
    def tell(self, text, urgent=False, news=True):
        if self.stopped: return
        self.rem.tell(text, urgent)
        if news and self.then: then, self.then = self.then, ""; self.rem.save(); self.rem.next_step(text, then)
    def drop(self):
        if self.stopped: return                        # asleep: the saved list is what /start reads
        with self.rem.lock: self.rem.watches = {i: w for i, w in self.rem.watches.items() if w is not self}
        self.rem.save()
    def run(self):
        """A watch that breaks says so and goes. It never stays in the list looking busy."""
        try: self.loop()
        except Exception as e: self.tell(f"{self}: I had to stop watching this, it broke: {e}", urgent=True, news=False); self.drop()


class SessionWatch(Watch):
    """Tails a Claude Code transcript: shows each action, tells you when the agent ends a turn, and what the guard blocked."""
    def __init__(self, rem, name):
        self.rem, self.path = rem, self.find(name); self.sid = self.path.stem; self.last = []; self.where = self.label(); self.saved = ("session", self.sid)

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
                    if time.time() - quiet_since > 900 and not said_idle: self.tell(f"{self}: nothing for 15 min", news=False); said_idle = True
                    if decisions.exists() and decisions.stat().st_size > dpos:
                        with decisions.open() as d:
                            d.seek(dpos); new = d.read(); dpos = decisions.stat().st_size
                        for e in map(json.loads, filter(None, new.splitlines())):
                            if e.get("session") == self.sid and e["decision"] == "deny":
                                self.tell(f"{self}: guard blocked {str((e['input'] or {}).get('command') or (e['input'] or {}).get('file_path'))[:120]} ({e['why']})", urgent=True, news=False)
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
    def __init__(self, rem, path):
        self.rem, self.root = rem, Path(path).expanduser().resolve()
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
        os.scandir(self.root).close()                  # a folder that's gone or locked looks empty to os.walk; this makes it an error
        return out

    def loop(self):
        # shortcut: polls every few seconds; switch to inotify if you watch huge trees
        before, lost = self.snap(), False
        while not self.stopped:
            time.sleep(self.every)
            try: now = self.snap()
            except OSError:                            # moved, deleted or unplugged: what was in it can't be known
                if not lost: self.tell(f"{self} can't be read any more. It was moved, deleted or unplugged. I'll go on when it's back", urgent=True, news=False)
                lost = True; continue
            lost = False
            made = [p for p in now if p not in before]; gone = [p for p in before if p not in now]; changed = [p for p in now if p in before and now[p] != before[p]]
            if made or gone or changed:
                rel = lambda ps: ", ".join(os.path.relpath(p, self.root) for p in ps[:4]) + (f" +{len(ps) - 4}" if len(ps) > 4 else "")
                parts = [f"{k} {rel(v)}" for k, v in (("new", made), ("deleted", gone), ("changed", changed)) if v]
                self.tell(f"{self}: " + "; ".join(parts), urgent=bool(gone))
            before = now


def kaggle_program(): return next((str(p) for p in (HOME / ".venvs/kaggle/bin/kaggle", HOME / ".local/bin/kaggle") if p.exists()), None) or shutil.which("kaggle")


class KaggleWatch(Watch):
    OVER = ("COMPLETE", "ERROR", "CANCELACKNOWLEDGED")          # Kaggle's other states (QUEUED, RUNNING, CANCEL_REQUESTED, NEW_SCRIPT) can still change
    def __init__(self, rem, kernel):
        self.rem, self.kernel, self.saved = rem, kernel, ("kaggle", kernel)
        if not kaggle_program(): raise ValueError("I can't watch Kaggle runs, the kaggle program isn't installed")
    def __str__(self): return f"kaggle {self.kernel}"

    def look(self):
        """Its state, or None if the check failed, and the last thing the kaggle program said."""
        try: p = subprocess.run([kaggle_program() or "kaggle", "kernels", "status", self.kernel], capture_output=True, text=True, timeout=60)
        except subprocess.TimeoutExpired: return None, "no answer in a minute"
        m = re.search(r'has status "(?:KernelWorkerStatus\.)?(\w+)"', p.stdout); return m and m[1], ((p.stdout + p.stderr).strip().splitlines() or ["it said nothing"])[-1][:200]

    def loop(self):
        failed = 0
        while not self.stopped:
            state, said = self.look()
            if self.stopped: return
            if state and state.upper().replace("_", "") in self.OVER: self.tell(f"{self} ended: {state}", urgent=True); self.drop(); return
            failed = 0 if state else failed + 1
            if failed == 3: self.tell(f"{self}: I can't check it, {failed} tries over half an hour failed ({said}). I'm still trying", news=False)
            time.sleep(min(300 * 2 ** failed, 1800))


class AppWatch(Watch):
    every = 10
    def __init__(self, rem, name): self.rem, self.name, self.saved = rem, name, ("app", name)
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
    def __init__(self, rem, _=""): self.rem, self.saved, self.last = rem, ("laptop", ""), []
    def __str__(self): return "laptop"
    def recent(self): return " | ".join(self.last[-3:])

    def loop(self):
        book, busy, maybe, before, t0 = STATE / "normal.json", {}, set(), [], time.time()
        try: normal = json.loads(book.read_text())
        except (OSError, ValueError): normal = None
        while not self.stopped:
            now, t = programs.scan(), time.time(); strangers, ports = programs.strangers(now), programs.open_ports()
            if normal is None: normal = {"programs": list(strangers), "ports": None, "told": []}
            if normal["ports"] is None and ports is not None: normal["ports"] = list(ports)
            found = programs.odd(now, broken := programs.failed(), programs.memory())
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
            for k, port in (ports or {}).items():
                if k not in normal["ports"]: news.append(f"{k} now accepts connections from the network (port {port})"); normal["ports"].append(k)
            normal["told"] = list(found) + [k for k in normal["told"] if broken is None and k.startswith("failed ")]               # once it clears up, it may be told again. Services that couldn't be asked about haven't cleared up
            store("normal.json", lambda: normal)
            if news: self.last += news; self.tell("laptop: " + "\n".join(news), urgent=True)
            before, t0 = now, t
            for _ in range(self.every):
                if self.stopped: return
                time.sleep(1)


class TaskRun(Watch):
    """A headless Claude Code agent on a task, with the guard on. Its doubts come to your phone through the hook."""
    def __init__(self, rem, d, task):
        self.rem, self.dir, self.task, self.sid, self.last = rem, Path(d).expanduser().resolve(), task, None, []
        if not self.dir.is_dir(): raise ValueError(f"{self.dir} isn't a folder")
        if not (exe := shutil.which("claude")): raise ValueError("I can't start agents, the claude program isn't installed")
        self.exe = exe; import uuid; self.sid = str(uuid.uuid4())
    def __str__(self): return f"task in {self.dir.name}: {self.task[:60]}{' (finished)' if self.finished else ''}"
    def recent(self): return " | ".join(self.last[-6:])

    def loop(self):
        hooks = {"hooks": {"PreToolUse": [{"matcher": "*", "hooks": [{"type": "command", "command": f"python3 {GUARD} hook", "timeout": 600}]}]}}
        p = subprocess.Popen([self.exe, "-p", self.task, "--session-id", self.sid, "--settings", json.dumps(hooks), "--permission-mode", "auto", "--output-format", "stream-json", "--verbose"],
                             cwd=self.dir, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        result = ""
        for line in p.stdout:
            if self.stopped: p.terminate(); return
            try: j = json.loads(line)
            except ValueError: continue
            for b in ((j.get("message") or {}).get("content") or []) if j.get("type") == "assistant" else []:
                if b.get("type") == "tool_use": self.last.append(f"{b['name']}: {str((b.get('input') or {}).get('command') or (b.get('input') or {}).get('file_path') or '')[:80]}"); say(f"  task {self.sid[:8]}", self.last[-1])
            if j.get("type") == "result": result = j.get("result") or j.get("subtype", "")
        p.wait(); name = str(self); self.finished = True; self.tell(f"{name} done ({'ok' if p.returncode == 0 else f'exit {p.returncode}'}): {brain.summarize(result, self.recent())}", urgent=True)


class Reminder(Watch):
    def __init__(self, rem, arg): self.rem, self.saved = rem, ("reminder", arg); self.text, self.due, self.daily = json.loads(arg)
    def __str__(self): return f"reminder {time.strftime('%a %H:%M' if tools.days_to(self.due) < 7 else '%a %-d %b %Y %H:%M', time.localtime(self.due))}{' daily' if self.daily else ''}: {self.text}"

    def loop(self):
        while not self.stopped:
            if time.time() < self.due: time.sleep(min(1, max(0, self.due - time.time()))); continue
            late = time.time() - self.due > 300; self.tell(f"⏰ {self.text}" + (f" (was due {time.strftime('%a %H:%M', time.localtime(self.due))})" if late else ""), urgent=True)
            if not self.daily: self.drop(); return
            while self.due <= time.time(): self.due = tools.when(time.strftime("tomorrow %H:%M", time.localtime(self.due)), self.due)[0]
            self.saved = ("reminder", json.dumps([self.text, self.due, True])); self.rem.save()


SAVED = {"reminder": Reminder, "session": SessionWatch, "folder": FolderWatch, "kaggle": KaggleWatch, "app": AppWatch, "laptop": LaptopWatch}


def lines():
    """What you type: with history and arrow keys in a terminal, plain lines when piped."""
    if not sys.stdin.isatty(): yield from sys.stdin; return
    import readline                                    # input() uses it once it's loaded
    while True:
        try: yield input(PROMPT)
        except EOFError: return


def main():
    if sys.argv[1:2] in (["-h"], ["--help"]): sys.exit(print(__doc__.strip()))
    if sys.argv[1:2] == ["setup-phone"]:
        topic = phone.setup(*sys.argv[2:3])
        sys.exit(f"Install the ntfy app, tap +, subscribe to this topic (keep it secret):\n\n    {topic}\n\nTo send REM orders from the phone, publish to {topic}-reply (the ntfy web app at ntfy.sh/app can).")
    if running(): sys.exit("REM is already running, so this would answer your phone twice. To turn that one off: pkill -f agent/remd.py")
    for sig in (signal.SIGTERM, signal.SIGHUP): signal.signal(sig, lambda *_: sys.exit())     # closing the window also unloads the model
    rem = REM(phone.channel())
    try:
        rem.server = brain.serve()                    # the local model; stays loaded until REM sleeps or exits
        rem.warm(); up = rem.restore()
        threading.Thread(target=rem.serve, daemon=True).start()
        threading.Thread(target=rem.listen, daemon=True).start()
        threading.Thread(target=rem.practise, daemon=True).start()
        say(f"REM is up. Phone: {rem.phone}. Type /help."); rem.phone.send(up)
        for line in lines():
            try: rem.order(line)
            except (ValueError, KeyError) as e: say("!", e)
    except (KeyboardInterrupt, SystemExit): pass
    finally:
        if SOCK.exists(): SOCK.unlink()
        if rem.server: stop(rem.server)


if __name__ == "__main__":
    main()
