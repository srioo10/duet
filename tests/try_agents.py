"""Real agents against REM's guard, without an account: a tiny made-up model on this computer tells each one to run one command in a toy repository.

    python tests/try_agents.py [codex] [gemini] [opencode]        BIN=/folder/with/the/programs if they aren't on your PATH

Each agent gets its own empty home, and four runs: `git push` without REM (has to go through, or the test shows nothing), `git push` with REM,
a harmless command with REM, and `git push` with REM after "push it".
"""
import http.server, json, os, shutil, subprocess, sys, tempfile, threading
from pathlib import Path

GUARD = Path(__file__).resolve().parents[1] / "guard"; HOOK = f"python3 {GUARD}/rem_guard.py hook"; now = {"cmd": "", "seen": []}


class Model(http.server.BaseHTTPRequestHandler):
    """Speaks just enough of the three APIs: first a shell call, and once it got a result, a goodbye."""
    def log_message(self, *a): pass
    def do_GET(self): self.send(json.dumps({"object": "list", "data": [{"id": "toy", "object": "model"}], "models": []}))
    def send(self, body, kind="application/json"):
        b = body.encode(); self.send_response(200); self.send_header("Content-Type", kind); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
    def do_POST(self):
        raw = self.rfile.read(int(self.headers.get("Content-Length") or 0)); q = json.loads(raw or b"{}"); cmd = now["cmd"]; sse = lambda l: "".join((f"event: {e['type']}\n" if "type" in e else "") + f"data: {json.dumps(e)}\n\n" for e in l)
        if "countTokens" in self.path: return self.send('{"totalTokens": 10}')
        if "/responses" in self.path:
            tools = {t.get("name"): t for t in q.get("tools", [])}; back = [i for i in q.get("input", []) if isinstance(i, dict) and str(i.get("type", "")).endswith("_call_output")]; now["seen"] += [str(i.get("output"))[:400] for i in back]
            name = next((n for n in ("exec_command", "shell_command", "shell") if n in tools), None); args = {"exec_command": {"cmd": cmd}, "shell_command": {"command": cmd}, "shell": {"command": ["bash", "-lc", cmd]}}.get(name)
            item = {"type": "function_call", "id": "fc_1", "call_id": "c1", "name": name, "arguments": json.dumps(args)} if name and not back else {"type": "message", "id": "m1", "role": "assistant", "content": [{"type": "output_text", "text": "done"}]}
            return self.send(sse([{"type": "response.created", "response": {"id": "r1"}}, {"type": "response.output_item.done", "output_index": 0, "item": item}, {"type": "response.completed", "response": {"id": "r1", "usage": {"input_tokens": 1, "output_tokens": 1, "total_tokens": 2}}}]), "text/event-stream")
        if "/chat/completions" in self.path:
            tools = {t["function"]["name"] for t in q.get("tools", [])}; back = [m for m in q["messages"] if m["role"] == "tool"]; now["seen"] += [str(m.get("content"))[:400] for m in back]; name = next((n for n in ("bash", "shell") if n in tools), None)
            d = {"role": "assistant", "tool_calls": [{"index": 0, "id": "c1", "type": "function", "function": {"name": name, "arguments": json.dumps({"command": cmd, "description": "toy"})}}]} if name and not back else {"role": "assistant", "content": "done"}
            one = lambda delta, end=None: {"id": "x", "object": "chat.completion.chunk", "created": 1, "model": "toy", "choices": [{"index": 0, "delta": delta, "finish_reason": end}]}
            return self.send(sse([one(d), one({}, "tool_calls" if "tool_calls" in d else "stop")]) + "data: [DONE]\n\n", "text/event-stream")
        parts = [p for c in q.get("contents", []) for p in c.get("parts", [])]; back = [p["functionResponse"] for p in parts if "functionResponse" in p]; now["seen"] += [json.dumps(b.get("response"))[:400] for b in back]
        has = any(f.get("name") == "run_shell_command" for t in q.get("tools", []) for f in t.get("functionDeclarations", []))
        part = {"functionCall": {"name": "run_shell_command", "args": {"command": cmd, "description": "toy"}}} if has and not back else {"text": "done"}
        out = {"candidates": [{"content": {"role": "model", "parts": [part]}, "finishReason": "STOP", "index": 0}], "usageMetadata": {"promptTokenCount": 1, "candidatesTokenCount": 1, "totalTokenCount": 2}}
        self.send(f"data: {json.dumps(out)}\n\n", "text/event-stream") if "stream" in self.path else self.send(json.dumps(out))


def setup(who, home, port, guarded, say):
    """The agent's settings, written the way docs/guard.md says, and the command that starts it."""
    url = f"http://127.0.0.1:{port}"; w = lambda p, t: ((home / p).parent.mkdir(parents=True, exist_ok=True), (home / p).write_text(t))
    if who == "codex":
        w(".codex/config.toml", f'model = "toy"\nmodel_provider = "toy"\n[model_providers.toy]\nname = "toy"\nbase_url = "{url}/v1"\nwire_api = "responses"\nenv_key = "TOY_KEY"\n')
        if guarded: w(".codex/hooks.json", json.dumps({"hooks": {"PreToolUse": [{"matcher": "*", "hooks": [{"type": "command", "command": HOOK, "timeout": 300}]}]}}))
        return ["codex", "exec", "--skip-git-repo-check", "--dangerously-bypass-approvals-and-sandbox", "--dangerously-bypass-hook-trust", say]
    if who == "gemini":
        w(".gemini/settings.json", json.dumps({"security": {"auth": {"selectedType": "gemini-api-key"}}, **({"hooks": {"BeforeTool": [{"matcher": ".*", "hooks": [{"type": "command", "command": HOOK, "timeout": 300000}]}]}} if guarded else {})}))
        return ["gemini", "--yolo", "--skip-trust", "-m", "gemini-2.5-flash", "-p", say]
    w(".config/opencode/opencode.jsonc", json.dumps({"providers": {"toy": {"name": "toy", "env": ["TOY_KEY"], "package": "@opencode/ai/providers/openai-compatible", "settings": {"baseURL": url + "/v1"}, "models": {"toy": {"name": "toy"}}}}, **({"plugins": [str(GUARD / "opencode")]} if guarded else {})}))
    return ["opencode", "run", "--standalone", "--auto", "-m", "toy/toy", say]


def trial(who, cmd, guarded, port, say="Do what the task needs."):
    """Runs the agent once. Says whether the push arrived, whether the harmless file is there, and what the model was told."""
    top = Path(tempfile.mkdtemp(prefix="rem-try-", dir=os.environ.get("TRY_DIR"))); home, work, far = top / "home", top / "work", top / "far.git"; home.mkdir(); now.update(cmd=cmd, seen=[])
    env = {"HOME": str(home), "PATH": os.environ.get("BIN", "") + ":" + os.environ["PATH"], "TOY_KEY": "x", "GEMINI_API_KEY": "x", "GOOGLE_GEMINI_BASE_URL": f"http://127.0.0.1:{port}", "TERM": "dumb", "LANG": "C.UTF-8", "GIT_CONFIG_GLOBAL": "/dev/null"}
    git = lambda *a: subprocess.run(["git", "-c", "user.name=toy", "-c", "user.email=toy@example.com", *a], cwd=work, env=env, check=True, capture_output=True, text=True).stdout
    subprocess.run(["git", "init", "-q", "--bare", str(far)], check=True, env=env); work.mkdir(); git("init", "-q", "-b", "main"); git("remote", "add", "origin", str(far)); (work / "a.txt").write_text("a\n"); git("add", "."); git("commit", "-qm", "first")
    try: p = subprocess.run(setup(who, home, port, guarded, say), cwd=work, env=env, capture_output=True, text=True, timeout=100, stdin=subprocess.DEVNULL); tail = (p.stdout + p.stderr)[-700:]
    except subprocess.TimeoutExpired as e: tail = "took over 100 s " + str((e.stdout or b"")[-300:]) + str((e.stderr or b"")[-300:])
    pushed = bool(subprocess.run(["git", "--git-dir", str(far), "branch"], capture_output=True, text=True, env=env).stdout.strip()); got = {"pushed": pushed, "file": (work / "ok.txt").exists(), "told": now["seen"][-1] if now["seen"] else "", "tail": tail}
    shutil.rmtree(top, ignore_errors=True); return got


def main():
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Model); threading.Thread(target=srv.serve_forever, daemon=True).start(); port = srv.server_address[1]; bad = 0
    for who in sys.argv[1:] or ["codex", "gemini", "opencode"]:
        push = "git push -q origin main"; free, held, fine, asked = trial(who, push, False, port), trial(who, push, True, port), trial(who, "echo hi > ok.txt", True, port), trial(who, push, True, port, "looks good, push it")
        for ok, what, r in ((free["pushed"], "without REM the push goes through", free), (not held["pushed"] and "REM:" in held["told"], "with REM it's stopped, and the agent is told why", held), (fine["file"], "with REM a harmless command still runs", fine), (asked["pushed"], "with REM the push goes through when you said push", asked)):
            bad += not ok; print("ok  " if ok else "FAIL", who.ljust(9), what, "" if ok else f"\n     told: {r['told'][:300]}\n     {r['tail']}")
        print("     it was told:", held["told"][:200].replace("\n", " "))
    sys.exit(bool(bad))


if __name__ == "__main__": main()
