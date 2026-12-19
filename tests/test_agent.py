"""Duet's terminal agent, with a fake phone: orders, questions and answers, the guard's line to Duet, and the watches."""
import json, sys, threading, time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "agent"), str(ROOT / "guard")]
import pytest
import brain, duetd, duet_guard


@pytest.fixture(autouse=True)
def own_state(tmp_path, monkeypatch): monkeypatch.setattr(duetd, "STATE", tmp_path / "state")       # never the real watches.json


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


def test_chat_reads_the_json_and_drops_bad_actions(monkeypatch):
    out, seen = {"text": ""}, {}
    def fake(prompt, n=80, system=None, schema=None): seen.update(schema=schema, prompt=prompt); return out["text"]
    monkeypatch.setattr(brain, "local", fake)
    out["text"] = '{"say": "one session, in Portfolio", "act": {"do": "watch_session", "name": "Portfolio"}}'
    assert brain.chat("anything running?", "snap", ["user: yo"]) == ("one session, in Portfolio", {"do": "watch_session", "name": "Portfolio"})
    assert seen["schema"] is brain.REPLY and "snap" in seen["prompt"] and "user: yo" in seen["prompt"]
    out["text"] = '{"say": "hm", "act": {"do": "format_disk"}}'
    assert brain.chat("x", "snap") == ("hm", None)
    out["text"] = '{"say": "hm", "act": {"do": "watch_folder"}}'        # missing its path
    assert brain.chat("x", "snap") == ("hm", None)


def test_snapshot_describes_the_laptop():
    d, _ = make(); s = duetd.snapshot(d)
    assert "llama-server" not in s.split("Busiest programs")[1].splitlines()[0]
    assert "Busiest programs" in s and "Duet is watching: nothing" in s and "Time:" in s


def test_same_watch_twice_is_kept_once(tmp_path):
    d, _ = make()
    class W(duetd.Watch):
        def __str__(self): return "kaggle me/job"
        def loop(self): pass
    d.add(W()); d.add(W()); assert len(d.watches) == 1


def test_no_model_server_means_no_answer_not_a_crash(monkeypatch):
    monkeypatch.setattr(brain, "SERVER", "http://127.0.0.1:9")            # nothing listens there
    assert brain.local("hi") is None and not brain.up()
    assert "brain didn't answer" in brain.chat("hi", "snap")[0]


def test_busiest_keeps_whole_names_and_groups_tabs():
    ps = "spotify          30.0 204800\nIsolated Web Co  20.0 102400\nIsolated Web Co  15.0 102400\nllama-server     90.0 999999\nps              200.0 4096\ntmux: server      1.0 10240\n"
    assert duetd.busiest(ps) == "browser tabs 35.0% 200; spotify 30.0% 200; tmux: server 1.0% 10"


def test_quit_from_the_phone_sleeps_and_start_brings_the_watches_back(tmp_path, monkeypatch):
    up = {"v": True}
    class Server:
        def terminate(self): up["v"] = False
        def wait(self, t=None): pass
    def serve(): up["v"] = True; return Server()
    monkeypatch.setattr(brain, "serve", serve); monkeypatch.setattr(brain, "up", lambda: up["v"])
    proj = tmp_path / "projects" / "-home-me-airlock"; proj.mkdir(parents=True); (proj / "abc123.jsonl").write_text("")
    monkeypatch.setattr(duetd, "PROJECTS", tmp_path / "projects"); folder = tmp_path / "my notes"; folder.mkdir()
    d, p = make(); d.server = serve()
    d.order("/watch session airlock", "phone"); d.add(duetd.FolderWatch(d, folder)); old = list(d.watches.values())
    d.order("/quit", "phone")
    assert "model unloaded" in p.sent[-1] and not up["v"] and not d.watches and all(w.stopped for w in old)
    n = len(p.sent); old[0].tell("late news"); assert len(p.sent) == n                    # a paused watch stays silent
    d.order("whats going on", "phone"); assert "/start" in p.sent[-1]
    d.order("/list", "phone"); assert "/start" in p.sent[-1]
    d.order("/start", "phone")
    assert up["v"] and p.sent[-1].startswith("Duet is up.") and "[1] session airlock/abc123" in p.sent[-1] and "[2] folder" in p.sent[-1]
    d.order("/start", "phone"); assert "already up" in p.sent[-1]
    d2, _ = make(); assert "airlock/abc123" in d2.restore()                              # a fresh Duet remembers too
    i = next(i for i, w in d2.watches.items() if w.saved[0] == "session"); d2.order(f"/stop {i}", "phone")
    d3, _ = make(); assert "airlock" not in d3.restore() and "my notes" in d3.restore()
    folder.rmdir(); assert "Couldn't find" in make()[0].restore()
    with pytest.raises(SystemExit): d3.order("/quit")                                     # in the terminal it exits
    for x in (d, d2, d3):
        for w in x.watches.values(): w.stopped = True


def test_a_second_duet_notices_the_first(tmp_path, monkeypatch):
    monkeypatch.setattr(duetd, "SOCK", tmp_path / "duet.sock"); assert not duetd.running()
    d, _ = make(); threading.Thread(target=d.serve, daemon=True).start()
    for _ in range(50):
        if duetd.running(): break
        time.sleep(0.05)
    assert duetd.running()
