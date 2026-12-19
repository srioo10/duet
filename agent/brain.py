"""Duet's brain. Commands starting with / go through a fixed grammar, so they always mean the same thing. Plain words go
to one fast Claude call that sees a snapshot of the laptop and the recent chat, and answers or picks an action (an
action that starts an agent is confirmed with you first). Summaries of what an agent did run on a small local model.
"""
import json, os, re, shutil, subprocess, sys, time, urllib.request
from pathlib import Path

MODEL_FILE = Path(os.environ.get("DUET_MODEL_FILE", Path.home() / ".cache/duet-models/Qwen3-4B-Instruct-2507-Q4_K_M.gguf"))
SERVER = os.environ.get("DUET_LLM", "http://127.0.0.1:8737")         # llama.cpp's server, started once by serve()
THREADS = os.environ.get("DUET_THREADS", "6")                       # for writing; reading the prompt is a short burst on 10
ORDERS = [
    (r"(?:watch|follow|keep an eye on)\s+(?:the\s+)?session\s*(?P<name>.*)", "watch_session"),
    (r"(?:watch|follow|keep an eye on)\s+(?:this|the latest|my)\s+session", "watch_session"),
    (r"(?:watch|keep an eye on)\s+(?:the\s+)?kaggle\s+(?:run\s+|kernel\s+)?(?P<kernel>[\w.-]+/[\w.-]+)", "watch_kaggle"),
    (r"(?:watch|keep an eye on)\s+(?:the\s+|my\s+)?(?:laptop|computer|pc)", "watch_laptop"),
    (r"(?:watch|keep an eye on)\s+(?:the\s+)?(?:app|program)\s+(?P<name>.+)", "watch_app"),
    (r"(?:programs|apps|ps)", "programs"),
    (r"check", "check"),
    (r"(?:watch|keep an eye on)\s+(?:the\s+)?(?:folder|dir|directory)?\s*(?P<path>[~/.][^\s]*)", "watch_folder"),
    (r"run\s+(?:in\s+)?(?P<dir>[~/.][^\s:]*)\s*:\s*(?P<task>.+)", "run"),
    (r"(?:list|ls|status|what are you watching|what'?s (?:going on|up|happening)|hi|hey|hello|you there)[?!. ]*", "list"),
    (r"stop\s+(?:\[)?(?P<id>\d+)(?:\])?", "stop"),
    (r"(quiet|loud|help|quit|exit|start)", None),
]


def parse(line):
    s = line.strip()
    for pat, kind in ORDERS:
        m = re.fullmatch(pat, s, re.I)
        if m:
            d = {k: v.strip() for k, v in m.groupdict().items() if v is not None}
            word = (kind or m[1].lower()).replace("exit", "quit")
            return {"do": word, **d}
    return {"do": "question"}


KINDS = {"watch_session": ["name"], "watch_folder": ["path"], "watch_kaggle": ["kernel"], "watch_app": ["name"], "watch_laptop": [], "programs": [], "check": [], "run": ["dir", "task"], "list": [], "stop": ["id"], "question": []}


CHAT = """You are Duet: the user's own assistant, living on their Linux laptop, texting with them on their phone. They're a CS
student into AI red teaming who runs Claude Code sessions and Kaggle jobs on this laptop.

How you talk: like a sharp friend who knows the machine. Direct, casual, short (one to three sentences), match their
slang. Give the actual answer first: name the project, the number, the thing. Never say "feel free to ask", never
pad, never repeat their question back. If they're just chatting, chat back with some personality.

What you know: only the laptop snapshot in the message. Don't guess about the laptop beyond it; say what you can't see.
%WEB%

What you can do, when they want it done (including follow-ups like "keep an eye on it" about something just discussed):
  {"do":"watch_session","name":"<project name from the snapshot, or latest>"}   follow a Claude Code session, ping on finish or trouble
  {"do":"watch_folder","path":"<path>"}      {"do":"watch_kaggle","kernel":"<user/kernel>"}      {"do":"stop","id":"<watch number>"}
  {"do":"watch_app","name":"<program, like spotify>"}   ping when that app closes or opens (apps are not folders)
  {"do":"watch_laptop"}   keep checking every running program and ping when something is off
  {"do":"programs"}   send them the full list of running programs      {"do":"check"}   look for anything off right now and send the result
  {"do":"run","dir":"<path>","task":"<task>"}   start a coding agent there (they get asked to confirm first)
"act" is null unless their latest message asks for something to be done now. Answering a question is not an action.
Never redo something "Duet is watching" already lists. When you take an action, say what you're doing in "say".

Answer with exactly one JSON object and nothing else, deciding the action first: {"act": <one action or null>, "say": "<what you text back>"}
Examples (the facts are made up, use the real snapshot):
what's slowing things down -> {"act": null, "say": "blender, it's at 90% cpu"}
should I take a break -> {"act": null, "say": "you've been at it for hours, yeah go"}
what are you able to do -> {"act": null, "say": "watch claude sessions, folders and kaggle runs, or start an agent on something"}
you watching something? (the list says nothing) -> {"act": null, "say": "nope, nothing right now"}
list everything that's open -> {"act": {"do": "programs"}, "say": "here's the lot"}
does anything seem fishy -> {"act": {"do": "check"}, "say": "having a look"}
keep tabs on gimp -> {"act": {"do": "watch_app", "name": "gimp"}, "say": "on it, I'll ping you when it closes"}
tell me if my machine does anything strange -> {"act": {"do": "watch_laptop"}, "say": "on it, I'll ping you if something's off"}
keep tabs on the blog session -> {"act": {"do": "watch_session", "name": "blog"}, "say": "on it, I'll ping you when it finishes"}"""


ACT = {"type": "object", "properties": {"do": {"enum": ["watch_session", "watch_folder", "watch_kaggle", "watch_app", "watch_laptop", "programs", "check", "stop", "run", "list"]},
       **{k: {"type": "string"} for k in ("name", "path", "kernel", "id", "dir", "task")}}, "required": ["do"]}
REPLY = {"type": "object", "properties": {"act": {"anyOf": [{"type": "null"}, ACT]}, "say": {"type": "string"}}, "required": ["act", "say"]}


NO_WEB = "You have no internet. For news, weather, prices or anything current, say you can't look it up; never make it up."
USE_WEB = "Use WebSearch for news or anything current."


def chat(message, snapshot, history=()):
    """Plain words in, (reply, action or None) out. The local model sees the laptop and the recent chat, and its answer is
    forced into the REPLY shape, so an action is never lost to bad JSON. DUET_CHAT_MODEL=sonnet uses Claude instead."""
    prompt = f"Laptop right now:\n{snapshot}\n\nRecent chat (oldest first):\n" + ("\n".join(history) or "(none)") + f"\n\nThey just said: {message}"
    model = os.environ.get("DUET_CHAT_MODEL", "local")
    if model == "local": out = local(prompt, 200, system=CHAT.replace("%WEB%", NO_WEB), schema=REPLY) or ""
    else:
        try: out = subprocess.run(["claude", "-p", "--no-session-persistence", "--strict-mcp-config", "--setting-sources", "", "--model", model,
                                   "--system-prompt", CHAT.replace("%WEB%", USE_WEB), "--allowedTools", "WebSearch,WebFetch"], input=prompt, capture_output=True, text=True, timeout=180, cwd=Path.home()).stdout
        except (OSError, subprocess.TimeoutExpired): out = ""
    m = re.search(r"\{.*\}", out, re.S)
    try: d = json.loads(m[0]) if m else {}
    except ValueError: d = {}
    if not d and out.strip(): return out.strip(), None                      # it answered in plain text; still an answer
    if not d: return "my brain didn't answer (is the model server up?), try again", None
    act = d.get("act") if isinstance(d.get("act"), dict) else None
    if act and not (act.get("do") in KINDS and act["do"] != "question" and all(str(act.get(k, "")).strip() for k in KINDS[act["do"]])): act = None
    return str(d.get("say") or "").strip() or "ok", act and {k: str(v).strip() for k, v in act.items()}


def up():
    try: return urllib.request.urlopen(SERVER + "/health", timeout=2).status == 200
    except OSError: return False


def serve(wait=120):
    """Start llama.cpp's server unless one is already up. The model loads once and stays in memory, so a reply costs only
    the thinking. It runs at low priority: when you're using the laptop, it slows down instead of you."""
    if up(): return None
    exe = shutil.which("llama-server")
    if not exe or not MODEL_FILE.exists(): print(f"(no local brain: needs llama-server and {MODEL_FILE})", flush=True); return None
    port = SERVER.rsplit(":", 1)[1]
    p = subprocess.Popen(["nice", "-n", "15", exe, "-m", str(MODEL_FILE), "--host", "127.0.0.1", "--port", port, "-t", THREADS, "-tb", "10", "-c", "8192", "-np", "1"],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(wait):
            if up(): return p
            if p.poll() is not None: break
            time.sleep(1)
    except BaseException: p.terminate(); raise          # closed while loading: don't leave the model in memory
    print("(the local model server didn't start)", flush=True); return p


def local(prompt, max_new=80, system=None, schema=None, timeout=120):
    """The local model's reply, or None if its server isn't up."""
    body = {"messages": ([{"role": "system", "content": system}] if system else []) + [{"role": "user", "content": prompt}],
            "max_tokens": max_new, "temperature": 0.4}
    if schema: body["response_format"] = {"type": "json_schema", "json_schema": {"name": "reply", "schema": schema}}
    req = urllib.request.Request(SERVER + "/v1/chat/completions", json.dumps(body).encode(), {"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r: return json.load(r)["choices"][0]["message"]["content"].strip()
    except (OSError, ValueError, KeyError, IndexError) as e:
        print(f"(local model unavailable: {e})", flush=True); return None


def summarize(text, actions=""):
    text = text.strip()
    if len(text) <= 200: return text or actions[-200:] or "(no text)"
    got = local(f"In one short sentence, what did this coding agent just report? Plain words.\n\nActions: {actions[-600:]}\n\nReport:\n{text[-3000:]}", 60)
    return got or text[:200] + "..."


def claude(question, context):
    p = subprocess.run(["claude", "-p", "--no-session-persistence", f"You are Duet, the user's assistant. Answer in a few plain sentences.\n\nWhat Duet is watching:\n{context or 'nothing'}\n\nQuestion: {question}",
                        "--allowedTools", "WebSearch,WebFetch"], capture_output=True, text=True, timeout=300)
    return p.stdout.strip() or f"(claude failed: {p.stderr.strip()[:200]})"


WEB = r"\b(news|latest|today|search|look up|price|weather|release|update[sd]?|who is|what happened)\b"


def answer(question, context):
    if not re.search(WEB, question, re.I) and context:
        got = local(f"Answer only from these notes. If they don't contain the answer, reply exactly: DONTKNOW\n\nNotes:\n{context[-3000:]}\n\nQuestion: {question}", 120)
        if got and "DONTKNOW" not in got: return got
    if os.environ.get("DUET_CHAT_MODEL", "local") == "local": return local(f"Answer in one or two plain sentences.\n\nNotes:\n{context[-3000:]}\n\nQuestion: {question}", 120) or "I can't answer that locally."
    return claude(question, context)
