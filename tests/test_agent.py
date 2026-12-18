"""Duet's terminal agent, with a fake phone: orders, questions and answers, the guard's line to Duet, and the watches."""
import json, sys, threading, time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "agent"), str(ROOT / "guard")]
import brain, duetd, duet_guard


class FakePhone:
    def __init__(self, answer=None): self.sent, self.answer, self.duet = [], answer, None
    def send(self, text, buttons=None):
        self.sent.append(text)
        if buttons and self.answer: threading.Timer(0.2, self.duet.order, args=(buttons[0].split()[0] + " " + self.answer, "phone")).start()
    def replies(self): return iter(())


def make(answer=None):
    p = FakePhone(answer); d = duetd.Duet(p); p.duet = d; return d, p


def test_orders_mean_one_thing():
    assert brain.parse("watch session portfolio") == {"do": "watch_session", "name": "portfolio"}
    assert brain.parse("keep an eye on this session")["do"] == "watch_session"
    assert brain.parse("watch ~/Desktop/notes") == {"do": "watch_folder", "path": "~/Desktop/notes"}
    assert brain.parse("watch kaggle srioocode/small-lora-zoo2") == {"do": "watch_kaggle", "kernel": "srioocode/small-lora-zoo2"}
    assert brain.parse("run ~/x: fix the failing test") == {"do": "run", "dir": "~/x", "task": "fix the failing test"}
    assert brain.parse("stop 3") == {"do": "stop", "id": "3"} and brain.parse("quit")["do"] == "quit"
    assert brain.parse("Whats going on")["do"] == "list" and brain.parse("Hi")["do"] == "list" and brain.parse("Watch this session")["do"] == "watch_session"
    assert brain.parse("what's the latest news on llm jailbreaks")["do"] == "question"


def test_a_question_waits_for_your_phone():
    d, p = make("yes")
    assert d.ask("push airlock?", timeout=5) == "yes" and "push airlock?" in p.sent[0]
    d, p = make(None)
    threading.Timer(0.2, d.order, args=("yes",)).start()               # a bare yes typed in the terminal answers the only question
    assert d.ask("ok?", timeout=5) == "yes"
    assert make(None)[0].ask("nobody home?", timeout=0.3) is None


def test_the_guard_asks_duet(tmp_path, monkeypatch):
    monkeypatch.setattr(duetd, "STATE", tmp_path); monkeypatch.setattr(duetd, "SOCK", tmp_path / "duet.sock"); monkeypatch.setattr(duet_guard, "LOG", tmp_path / "decisions.jsonl")
    d, p = make("no"); w = duetd.Watch(); w.sid = "s1"; d.watches[1] = w
    threading.Thread(target=d.serve, daemon=True).start()
    for _ in range(50):
        if (tmp_path / "duet.sock").exists(): break
        time.sleep(0.05)
    ev = {"session_id": "s1", "tool_input": {"command": "git rebase -i HEAD~3"}, "cwd": "/x/airlock"}
    assert duet_guard.ask_duet(ev, "it rewrites history", timeout=5) == "no"
    assert "airlock: it rewrites history" in p.sent[0]
    assert duet_guard.ask_duet({**ev, "session_id": "other"}, "x", timeout=5) is None     # sessions Duet doesn't watch keep Claude Code's own question


def test_session_watch_reports_a_finished_turn(tmp_path, monkeypatch):
    proj = tmp_path / "projects" / "-home-me-airlock"; proj.mkdir(parents=True); t = proj / "abc123.jsonl"; t.write_text("")
    monkeypatch.setattr(duetd, "PROJECTS", tmp_path / "projects"); monkeypatch.setattr(duetd, "STATE", tmp_path)
    d, p = make(); w = duetd.SessionWatch(d, "airlock"); assert w.path == t
    threading.Thread(target=w.loop, daemon=True).start(); time.sleep(0.3)
    with t.open("a") as f:
        f.write(json.dumps({"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Bash", "input": {"command": "make test"}}], "stop_reason": "tool_use"}}) + "\n")
        f.write(json.dumps({"type": "assistant", "message": {"content": [{"type": "text", "text": "All 12 tests pass."}], "stop_reason": "end_turn"}}) + "\n")
    for _ in range(40):
        if p.sent: break
        time.sleep(0.1)
    w.stopped = True
    assert p.sent and "finished a turn: All 12 tests pass." in p.sent[0] and "Bash: make test" in w.recent()


def test_folder_watch(tmp_path):
    d, p = make(); w = duetd.FolderWatch(d, tmp_path); w.every = 0.2; (tmp_path / "a.txt").write_text("1")
    threading.Thread(target=w.loop, daemon=True).start(); time.sleep(0.3)
    (tmp_path / "b.txt").write_text("2"); (tmp_path / "a.txt").unlink()
    for _ in range(30):
        if p.sent: break
        time.sleep(0.1)
    w.stopped = True
    assert "new b.txt" in p.sent[0] and "deleted a.txt" in p.sent[0]


def test_slash_is_exact_and_plain_words_confirm_before_running(monkeypatch):
    monkeypatch.setattr(brain, "chat", lambda m, snap, h=(): ("on it", {"do": "run", "dir": "/tmp", "task": "rm the logs"}))
    assert brain.parse("stop 3") == {"do": "stop", "id": "3"}
    d, p = make("no"); d.order("clean up the logs in tmp", "phone")
    for _ in range(30):
        if len(p.sent) > 2: break
        time.sleep(0.1)
    assert p.sent[0] == "on it" and "Start an agent in /tmp" in p.sent[1] and not d.watches and "not starting" in p.sent[2]


def test_chat_reads_claudes_json_and_drops_bad_actions(monkeypatch):
    import subprocess
    out = {"text": ""}
    monkeypatch.setattr(brain.subprocess, "run", lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0, out["text"], ""))
    out["text"] = 'sure ```{"say": "one session, in Portfolio", "act": {"do": "watch_session", "name": "Portfolio"}}```'
    assert brain.chat("anything running?", "snap") == ("one session, in Portfolio", {"do": "watch_session", "name": "Portfolio"})
    out["text"] = '{"say": "hm", "act": {"do": "format_disk"}}'
    assert brain.chat("x", "snap") == ("hm", None)
    out["text"] = "just plain words"
    assert brain.chat("x", "snap") == ("just plain words", None)


def test_snapshot_describes_the_laptop():
    d, _ = make(); s = duetd.snapshot(d)
    assert "Busiest programs" in s and "Duet is watching: nothing" in s and "Time:" in s


def test_same_watch_twice_is_kept_once(tmp_path):
    d, _ = make()
    class W:
        def __str__(self): return "kaggle me/job"
        def loop(self): pass
    d.add(W()); d.add(W()); assert len(d.watches) == 1


def test_a_hung_gpu_falls_back_to_the_cpu(monkeypatch):
    import subprocess
    calls = []
    def run(cmd, **kw):
        calls.append(kw["env"].get("DUET_DEVICE"))
        if len(calls) == 1: raise subprocess.TimeoutExpired(cmd, 1)
        return subprocess.CompletedProcess(cmd, 0, "hi\n", "")
    monkeypatch.setattr(brain, "_device", None); monkeypatch.setattr(brain.subprocess, "run", run)
    assert brain.local("x") is None and brain.local("x") == "hi" and calls == [None, "cpu"]
