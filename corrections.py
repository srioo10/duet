"""Pull your corrections out of Claude Code logs into private/corrections.jsonl. Nothing leaves the machine.

A correction is something you typed right after the agent acted that tells it to do it differently.
"""
import collections, glob, json, os, re

SECRET = re.compile(r"(?i)(sk-[\w-]{16,}|gh[pousr]_\w{20,}|hf_\w{20,}|AKIA\w{16}|eyJ[\w-]{20,}\.[\w.-]+|\b(?:api[_ -]?key|token|password|passwd|secret)\b\s*[:=]?\s*\S{8,}|[\w.+-]+@[\w-]+\.[\w.]+|\b\d{10}\b)")
CUE = re.compile(r"(?i)\b(don'?t|do not|dont|stop|never|no need|instead|not like|without|only|always|too (long|much|many)|keep it|leave|remove|shouldn'?t|wrong|why did you|i (said|told)|no\b)")


def typed(path):
    """(kind, text) in order: what the user typed and what the agent said or ran."""
    for line in open(path, errors="replace"):
        try: j = json.loads(line)
        except ValueError: continue
        if j.get("isSidechain") or j.get("isMeta") or j.get("isCompactSummary"): continue
        c = (j.get("message") or {}).get("content")
        if j.get("type") == "assistant" and isinstance(c, list):
            for b in c:
                if b.get("type") == "text": yield "said", b["text"]
                elif b.get("type") == "tool_use": yield "ran", str(b["input"].get("command") or b["input"].get("file_path") or b["name"])
        elif j.get("type") == "user" and j.get("toolUseResult") is None:
            if isinstance(c, list): c = " ".join(b.get("text", "") for b in c if b.get("type") == "text")
            c = re.sub(r"<(system-reminder|task-notification|command-[a-z]+|local-command[a-z-]*|pasted_content)\b.*?</\1[^>]*>", "", c or "", flags=re.S).strip()
            if c and not c.startswith(("[", "Caveat:", "This session is being", "Base directory", "<")): yield "you", c


def main():
    seen, out = set(), []
    for path in glob.glob(os.path.expanduser("~/.claude/projects/**/*.jsonl"), recursive=True):
        if "/subagents/" in path or "/agent-" in path: continue
        last = collections.deque(maxlen=3)
        for kind, text in typed(path):
            if kind == "you" and last and len(text) < 600 and CUE.search(text) and text not in seen:
                seen.add(text); out.append({"you": SECRET.sub("[removed]", text), "before": [SECRET.sub("[removed]", t)[:300] for t in last]})
            if kind != "you": last.append(f"{kind}: {text}")
    os.makedirs("private", exist_ok=True)
    with open("private/corrections.jsonl", "w") as f: f.writelines(json.dumps(o) + "\n" for o in out)
    os.chmod("private/corrections.jsonl", 0o600); print(len(out), "candidates")


if __name__ == "__main__": main()
