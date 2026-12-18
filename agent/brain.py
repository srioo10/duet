"""Duet's brain. Commands starting with / go through a fixed grammar, so they always mean the same thing; plain words go
through the grammar, then the local model, then Claude, and an action that starts an agent is confirmed with you first. Summaries of what an agent did
run on a small local model (they stay on the laptop). Questions go to the local model first; anything it can't answer
from what Duet is watching, and anything about the web, goes to Claude Code in headless mode.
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
INTENT_PROMPT = """Turn the user's message to their assistant Duet into one JSON object, nothing else.
Actions:
{"do":"watch_session","name":"<project or session words, or this>"}   follow a Claude Code session
{"do":"watch_folder","path":"<path>"}                                  watch a folder for changes
{"do":"watch_kaggle","kernel":"<user/kernel>"}                         say when a Kaggle run ends
{"do":"run","dir":"<path>","task":"<what to do>"}                      start a coding agent on a task
{"do":"list"}                                                          status, what is going on
{"do":"stop","id":"<number>"}                                          stop watch number N
{"do":"question"}                                                      anything else
Examples:
keep an eye on what claude is doing in airlock -> {"do":"watch_session","name":"airlock"}
tell me when my kaggle job srioocode/zoo2 is done -> {"do":"watch_kaggle","kernel":"srioocode/zoo2"}
any changes in ~/Desktop/notes let me know -> {"do":"watch_folder","path":"~/Desktop/notes"}
go to ~/x and make the tests pass -> {"do":"run","dir":"~/x","task":"make the tests pass"}
how is everything -> {"do":"list"}
drop the second one -> {"do":"stop","id":"2"}
what is new in ai security this week -> {"do":"question"}
Message: """


def understand(line):
    """'/' means an exact command. Anything else is plain words: the grammar first, then the local model, then Claude."""
    s = line.strip()
    if s.startswith("/"): return parse(s[1:])
    got = parse(s)
    if got["do"] != "question": return got
    for ask in (lambda: local(INTENT_PROMPT + s, 60), lambda: claude_raw(INTENT_PROMPT + s)):
        raw = ask() or ""
        m = re.search(r"\{.*?\}", raw, re.S)
        try: d = json.loads(m[0]) if m else None
        except ValueError: d = None
        if d and d.get("do") in KINDS and all(str(d.get(k, "")).strip() for k in KINDS[d["do"]]):
            return {k: str(v).strip() for k, v in d.items()}
    return {"do": "question"}


def claude_raw(prompt):
    try: return subprocess.run(["claude", "-p", prompt], capture_output=True, text=True, timeout=120).stdout
    except (OSError, subprocess.TimeoutExpired): return ""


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
    p = subprocess.run(["claude", "-p", f"You are Duet, the user's assistant. Answer in a few plain sentences.\n\nWhat Duet is watching:\n{context or 'nothing'}\n\nQuestion: {question}",
                        "--allowedTools", "WebSearch,WebFetch"], capture_output=True, text=True, timeout=300)
    return p.stdout.strip() or f"(claude failed: {p.stderr.strip()[:200]})"


WEB = r"\b(news|latest|today|search|look up|price|weather|release|update[sd]?|who is|what happened)\b"


def answer(question, context):
    if not re.search(WEB, question, re.I) and context:
        got = local(f"Answer only from these notes. If they don't contain the answer, reply exactly: DONTKNOW\n\nNotes:\n{context[-3000:]}\n\nQuestion: {question}", 120)
        if got and "DONTKNOW" not in got: return got
    return claude(question, context)


if __name__ == "__main__" and sys.argv[1:2] == ["--local"]:
    from transformers.utils import logging; logging.disable_progress_bar()
    print(_generate(sys.stdin.read(), int(sys.argv[2])))
