"""Duet's brain. Orders are parsed by a fixed grammar, so they always mean the same thing. Summaries of what an agent did
run on a small local model (they stay on the laptop). Questions go to the local model first; anything it can't answer
from what Duet is watching, and anything about the web, goes to Claude Code in headless mode.
"""
import os, re, subprocess, threading
from pathlib import Path

LOCAL = os.environ.get("DUET_LOCAL_MODEL", "Qwen/Qwen2.5-1.5B-Instruct")      # runs on the GPU when torch sees one (Intel XPU or CUDA), else the CPU
ORDERS = [
    (r"(?:watch|follow|keep an eye on)\s+(?:the\s+)?session\s*(?P<name>.*)", "watch_session"),
    (r"(?:watch|follow|keep an eye on)\s+(?:this|the latest|my)\s+session", "watch_session"),
    (r"(?:watch|keep an eye on)\s+(?:the\s+)?kaggle\s+(?:run\s+|kernel\s+)?(?P<kernel>[\w.-]+/[\w.-]+)", "watch_kaggle"),
    (r"(?:watch|keep an eye on)\s+(?:the\s+)?(?:folder|dir|directory)?\s*(?P<path>[~/.][^\s]*)", "watch_folder"),
    (r"run\s+(?:in\s+)?(?P<dir>[~/.][^\s:]*)\s*:\s*(?P<task>.+)", "run"),
    (r"(?:list|ls|status|what are you watching)\??", "list"),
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


_model, _load = None, threading.Lock()


def local(prompt, max_new=80):
    """The local model's reply, or None if it can't load (no torch, no weights)."""
    global _model
    try:
        with _load:
            if _model is None:
                import torch
                from transformers import AutoModelForCausalLM, AutoTokenizer
                tok = AutoTokenizer.from_pretrained(LOCAL, local_files_only=True)
                dev = "xpu" if hasattr(torch, "xpu") and torch.xpu.is_available() else "cuda" if torch.cuda.is_available() else "cpu"
                _model = (tok, AutoModelForCausalLM.from_pretrained(LOCAL, local_files_only=True, dtype=torch.bfloat16).eval().to(dev))
            tok, model = _model
            import torch
            ids = tok(tok.apply_chat_template([{"role": "user", "content": prompt}], add_generation_prompt=True, tokenize=False), return_tensors="pt").input_ids.to(model.device)
            with torch.no_grad(): out = model.generate(ids, attention_mask=torch.ones_like(ids), max_new_tokens=max_new, do_sample=False)
            return tok.decode(out[0, ids.shape[1]:], skip_special_tokens=True).strip()
    except Exception as e:
        print(f"(local model unavailable: {type(e).__name__}: {e})", flush=True)       # say it once per call, don't hide it
        return None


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
