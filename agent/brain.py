"""Duet's brain. Commands starting with / go through a fixed grammar, so they always mean the same thing. Plain words go
to one fast Claude call that sees a snapshot of the laptop and the recent chat, and answers or picks an action (an
action that starts an agent is confirmed with you first). Summaries of what an agent did run on a small local model.
"""
import json, os, re, subprocess, sys
from pathlib import Path

LOCAL = os.environ.get("DUET_LOCAL_MODEL", "Qwen/Qwen2.5-1.5B-Instruct")      # runs on the CPU unless DUET_DEVICE says otherwise
ORDERS = [
    (r"(?:watch|follow|keep an eye on)\s+(?:the\s+)?session\s*(?P<name>.*)", "watch_session"),
    (r"(?:watch|follow|keep an eye on)\s+(?:this|the latest|my)\s+session", "watch_session"),
    (r"(?:watch|keep an eye on)\s+(?:the\s+)?kaggle\s+(?:run\s+|kernel\s+)?(?P<kernel>[\w.-]+/[\w.-]+)", "watch_kaggle"),
    (r"(?:watch|keep an eye on)\s+(?:the\s+)?(?:folder|dir|directory)?\s*(?P<path>[~/.][^\s]*)", "watch_folder"),
    (r"run\s+(?:in\s+)?(?P<dir>[~/.][^\s:]*)\s*:\s*(?P<task>.+)", "run"),
    (r"(?:list|ls|status|what are you watching|what'?s (?:going on|up|happening)|hi|hey|hello|you there)[?!. ]*", "list"),
    (r"stop\s+(?:\[)?(?P<id>\d+)(?:\])?", "stop"),
    (r"(quiet|loud|help|quit|exit)", None),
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


KINDS = {"watch_session": ["name"], "watch_folder": ["path"], "watch_kaggle": ["kernel"], "run": ["dir", "task"], "list": [], "stop": ["id"], "question": []}


CHAT = """You are Duet: the user's own assistant, living on their Linux laptop, texting with them on their phone. They're a CS
student into AI red teaming who runs Claude Code sessions and Kaggle jobs on this laptop.

How you talk: like a sharp friend who knows the machine. Direct, casual, short (one to three sentences), match their
slang. Give the actual answer first: name the project, the number, the thing. Never say "feel free to ask", never
pad, never repeat their question back. If they're just chatting, chat back with some personality.

What you know: only the laptop snapshot in the message, plus the web (use WebSearch for news or anything current).
Don't guess about the laptop beyond the snapshot; say what you can't see.

What you can do, when they want it done (including follow-ups like "keep an eye on it" about something just discussed):
  {"do":"watch_session","name":"<project name from the snapshot, or latest>"}   follow a Claude Code session, ping on finish or trouble
  {"do":"watch_folder","path":"<path>"}      {"do":"watch_kaggle","kernel":"<user/kernel>"}      {"do":"stop","id":"<watch number>"}
  {"do":"run","dir":"<path>","task":"<task>"}   start a coding agent there (they get asked to confirm first)
When you take an action, say what you're doing in "say".

Answer with exactly one JSON object and nothing else: {"say": "<what you text back>", "act": <one action or null>}"""


def chat(message, snapshot, history=()):
    """Plain words in, (reply, action or None) out. One lean Claude call (no hooks, plugins or MCP, so it starts in about
    two seconds) that sees the laptop; the local model if Claude fails."""
    prompt = f"Laptop right now:\n{snapshot}\n\nRecent chat (oldest first):\n" + ("\n".join(history) or "(none)") + f"\n\nThey just said: {message}"
    model = os.environ.get("DUET_CHAT_MODEL", "local")                     # "local" = never call Claude; "sonnet"/"haiku" = opt in
    try: out = "" if model == "local" else subprocess.run(["claude", "-p", "--no-session-persistence", "--strict-mcp-config", "--setting-sources", "",
                               "--model", model, "--system-prompt", CHAT,
                               "--allowedTools", "WebSearch,WebFetch"], input=prompt, capture_output=True, text=True, timeout=180, cwd=Path.home()).stdout
    except (OSError, subprocess.TimeoutExpired): out = ""
    m = re.search(r"\{.*\}", out, re.S)
    try: d = json.loads(m[0]) if m else {}
    except ValueError: d = {}
    if not d and out.strip(): return out.strip(), None                      # it answered in plain text; still an answer
    if not d: return local(f"You are Duet, a laptop assistant. Reply in one or two plain sentences.\n\nLaptop:\n{snapshot}\n\nUser: {message}", 120) or "Claude didn't answer and the local model failed; try again?", None
    act = d.get("act") if isinstance(d.get("act"), dict) else None
    if act and not (act.get("do") in KINDS and act["do"] != "question" and all(str(act.get(k, "")).strip() for k in KINDS[act["do"]])): act = None
    return str(d.get("say") or "").strip() or "ok", act and {k: str(v).strip() for k, v in act.items()}


_device = os.environ.get("DUET_DEVICE") or "cpu"     # the Arc GPU hung twice; DUET_DEVICE=xpu tries it, and a hang falls back here


def local(prompt, max_new=80, timeout=90):
    """The local model's reply, or None. It runs in its own process: the GPU is free again the moment it ends, and a hung
    GPU driver (the laptop's Arc has hung before) only costs one timeout, after which Duet uses the CPU."""
    global _device
    env = dict(os.environ, **({"DUET_DEVICE": _device} if _device else {}))
    try: p = subprocess.run([sys.executable, __file__, "--local", str(max_new)], input=prompt, capture_output=True, text=True, timeout=timeout, env=env)
    except subprocess.TimeoutExpired:
        print("(local model hung; using the CPU from now on)", flush=True); _device = "cpu"; return None
    if p.returncode: print(f"(local model unavailable: {p.stderr.strip()[-300:]})", flush=True); return None
    return p.stdout.strip()


def _generate(prompt, max_new):
    import torch
    from transformers import AutoModelForCausalLM, AutoTokenizer
    tok = AutoTokenizer.from_pretrained(LOCAL, local_files_only=True)
    dev = os.environ.get("DUET_DEVICE") or ("xpu" if hasattr(torch, "xpu") and torch.xpu.is_available() else "cuda" if torch.cuda.is_available() else "cpu")
    model = AutoModelForCausalLM.from_pretrained(LOCAL, local_files_only=True, dtype=torch.bfloat16).eval().to(dev)
    ids = tok(tok.apply_chat_template([{"role": "user", "content": prompt}], add_generation_prompt=True, tokenize=False), return_tensors="pt").input_ids.to(dev)
    with torch.no_grad(): out = model.generate(ids, attention_mask=torch.ones_like(ids), max_new_tokens=max_new, do_sample=False)
    return tok.decode(out[0, ids.shape[1]:], skip_special_tokens=True).strip()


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


if __name__ == "__main__" and sys.argv[1:2] == ["--local"]:
    from transformers.utils import logging; logging.disable_progress_bar()
    print(_generate(sys.stdin.read(), int(sys.argv[2])))
