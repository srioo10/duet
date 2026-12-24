"""The program list and the checks, on made-up programs and one real one started from a temp folder."""
import shutil, subprocess, sys, time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "agent"), str(ROOT / "guard")]
import pytest
import brain, remd, programs, tools
from programs import Prog


@pytest.fixture(autouse=True)
def own_state(tmp_path, monkeypatch): monkeypatch.setattr(remd, "STATE", tmp_path / "state")


def prog(name="x", exe="/usr/bin/x", pid=1, comm=None, ticks=0, mb=10): return Prog(name, pid, True, mb, ticks, exe, comm or name)


def test_names_say_what_it_is_without_leaking_arguments():
    assert programs.nice_name("claude", "/home/me/.local/share/claude/versions/2.1.353", ["claude"]) == "claude"
    assert programs.nice_name("python3", "/usr/bin/python3.14", ["python3", "/x/remd.py", "--token", "hunter2"]) == "python remd.py"
    assert programs.nice_name("python3", "/usr/bin/python3.14", ["python3", "-m", "http.server"]) == "python http.server"
    assert programs.nice_name("python3", "/usr/bin/python3.14", ["python3", "-c", "password=1"]) == "python"


def test_odd_things_are_named_and_normal_things_are_not(tmp_path):
    here = tmp_path / "app"; here.write_text("")
    fine = [prog(), prog("zen", "/home/me/Applications/zen/zen"), prog("old", "/usr/bin/old (deleted)"), prog("updated", f"/proc/self/exe (deleted)"), prog("root", "", comm="[fake")]
    assert programs.odd(fine) == {}
    bad = programs.odd([prog("miner", "/tmp/.x/miner"), prog("ghost", "/home/me/nope/ghost (deleted)"), prog("kworker", "/home/me/evil", comm="kworker/0:1")], ["a.service"], 3)
    assert {k.split()[0] for k in bad} == {"temp", "gone", "mask", "failed", "memory"}


def test_cpu_is_what_was_used_between_two_looks():
    use = programs.cpu([prog(pid=1, ticks=100), prog(pid=2, ticks=0)], [prog(pid=1, ticks=100 + programs.TICK), prog(pid=2, ticks=programs.TICK), prog(pid=3, ticks=999999)], 1)
    assert round(use["x"]) == 200


def test_only_ports_open_to_others_count():
    text = '''LISTEN 0 512 127.0.0.1:8737 0.0.0.0:* users:(("llama-server",pid=1,fd=3))
LISTEN 0 10 0.0.0.0:57621 0.0.0.0:* users:(("spotify",pid=2,fd=1))
LISTEN 0 4096 127.0.0.53%lo:53 0.0.0.0:*
LISTEN 0 4096 [::1]:631 [::]:*
LISTEN 0 4096 [::]:5355 [::]:*'''
    assert programs.parse_ports(text) == {"spotify": "57621", "port 5355": "5355"}


def test_orders():
    assert brain.parse("watch laptop")["do"] == brain.parse("watch my laptop")["do"] == "watch_laptop"
    assert brain.parse("watch app spotify") == {"do": "watch_app", "name": "spotify"}
    assert brain.parse("programs")["do"] == "programs" and brain.parse("check")["do"] == "check"


def test_the_model_sees_the_check_before_it_speaks(monkeypatch):
    seen, left = [], [("", [{"id": "a", "name": "look", "args": '{"at": "problems"}'}]), ("a.service is down", [])]
    monkeypatch.setattr(brain, "stream", lambda talk, *a, **k: seen.append(talk[-1]["content"]) or left.pop(0)); monkeypatch.setattr(programs, "check", lambda: "a.service has failed")
    phone = Phone(); remd.REM(phone).talk("anything weird?", "phone")
    assert seen[1] == "a.service has failed" and phone.sent == ["a.service is down"]


class Phone:
    def __init__(self): self.sent = []
    def send(self, text, buttons=None): self.sent.append(text)


def wait(ok, seconds=10):
    for _ in range(seconds * 20):
        if ok(): return True
        time.sleep(0.05)


def test_a_real_program_in_a_temp_folder_is_seen_and_an_app_closing_is_told(tmp_path, monkeypatch):
    exe = tmp_path / "remtestapp"; shutil.copy("/usr/bin/bash", exe); monkeypatch.setattr(programs, "TEMP", (str(tmp_path) + "/",)); monkeypatch.setattr(remd.AppWatch, "every", 0.1)
    p = subprocess.Popen([str(exe), "-c", "read"], stdin=subprocess.PIPE); phone = Phone(); d = remd.REM(phone)
    try:
        assert wait(lambda: programs.match("remtestapp"))
        assert "remtestapp is running from a temp folder" in programs.check() and "remtestapp" in programs.listing()
        d.order("/watch app remtestapp", "phone"); time.sleep(0.3)
        with pytest.raises(ValueError): d.order("/watch app nosuchappatall", "phone")
    finally: p.kill(); p.wait()
    try: assert wait(lambda: "remtestapp closed" in phone.sent)
    finally:
        for w in d.watches.values(): w.stopped = True


def test_the_laptop_watch_learns_first_then_tells_each_thing_once(monkeypatch):
    world = {"progs": [prog("zen", "/home/me/zen")], "ports": {"spotify": "1"}, "failed": []}; ticks = []
    monkeypatch.setattr(programs, "scan", lambda: list(world["progs"])); monkeypatch.setattr(programs, "open_ports", lambda: dict(world["ports"]))
    monkeypatch.setattr(programs, "failed", lambda: list(world["failed"])); monkeypatch.setattr(programs, "memory", lambda: 50)
    phone = Phone(); d = remd.REM(phone); w = remd.LaptopWatch(d); w.every = 1
    real, steps = time.sleep, iter([
        lambda: world.update(progs=world["progs"] + [prog("tool", "/home/me/tool", pid=9)], ports={"spotify": "2", "python": "8000"}, failed=["a.service"]),
        lambda: None, lambda: None, lambda: world.update(failed=[]), lambda: world.update(failed=["a.service"]), lambda: None])
    def step(_):
        ticks.append(len(phone.sent)); f = next(steps, None)
        if f: f()
        else: w.stopped = True
    monkeypatch.setattr(remd.time, "sleep", step); w.loop(); monkeypatch.setattr(remd.time, "sleep", real)
    text = "\n".join(phone.sent)
    assert ticks[0] == 0                                                  # what's there at first is normal
    assert text.count("never seen here before: tool") == 1 and text.count("python now accepts connections") == 1 and "spotify" not in text
    assert text.count("a.service has failed") == 2                         # told again only after it cleared up


def test_a_look_that_failed_is_not_all_clear(monkeypatch):
    world = {"ports": None, "failed": ["a.service"]}; monkeypatch.setattr(programs, "scan", lambda: []); monkeypatch.setattr(programs, "open_ports", lambda: world["ports"]); monkeypatch.setattr(programs, "failed", lambda: world["failed"]); monkeypatch.setattr(programs, "memory", lambda: 50)
    phone = Phone(); d = remd.REM(phone); w = remd.LaptopWatch(d); w.every = 1
    steps = iter([lambda: world.update(failed=None, ports={"sshd": "22"}), lambda: world.update(failed=["a.service"]), lambda: None, lambda: world.update(ports={"sshd": "22", "python": "8000"}), lambda: None])
    def step(_):
        if f := next(steps, None): f()
        else: w.stopped = True
    monkeypatch.setattr(remd.time, "sleep", step); w.loop(); monkeypatch.undo(); text = "\n".join(phone.sent)
    assert text.count("a.service has failed") == 1 and "sshd" not in text and text.count("python now accepts") == 1          # not told twice, and the first ports it could see are the normal ones


def test_it_says_what_it_couldnt_ask(monkeypatch):
    def gone(*a, **k): raise FileNotFoundError
    monkeypatch.setattr(programs.subprocess, "run", gone); assert programs.failed() is None and programs.open_ports() is None
    monkeypatch.setattr(programs, "scan", lambda: []); monkeypatch.setattr(programs, "memory", lambda: 50); got = programs.check(); assert "no failed services" not in got and "couldn't ask about services" in got
    monkeypatch.setattr(tools, "sh", lambda *a, **k: ""); assert "nothing" not in tools.see(tools.Turn(None, "x"), "network")
