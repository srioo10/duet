"""The guard with every other agent's format: the same verdicts, and never an answer that would let a stopped command run."""
import json, sys
from pathlib import Path
import pytest
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "guard"))
import agents, policy, rem_guard

CMD = "git push origin main"
SHELL = {
    "claude": {"session_id": "s", "transcript_path": "/x", "cwd": "/w", "hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_input": {"command": CMD}},
    "codex": {"session_id": "s", "turn_id": "t", "transcript_path": None, "cwd": "/w", "hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_input": {"command": CMD}},
    "gemini": {"session_id": "s", "transcript_path": "/x", "cwd": "/w", "hook_event_name": "BeforeTool", "timestamp": "2026-12-26T00:00:00Z", "tool_name": "run_shell_command", "tool_input": {"command": CMD}},
    "antigravity": {"toolCall": {"id": "1", "name": "run_command", "args": {"CommandLine": CMD, "WaitMsBeforeAsync": 500}}, "stepIdx": 3, "hookEventName": "PreToolUse", "cwd": "/w", "conversationId": "s", "workspacePaths": ["/w"], "lastUserInput": "Fix the tests"},
    "cursor": {"cursor_version": "3.9", "hook_event_name": "preToolUse", "tool_name": "Shell", "tool_input": {"command": CMD, "working_directory": "/w"}, "cwd": "/w", "transcript_path": None},
    "copilot": {"hook_event_name": "PreToolUse", "session_id": "s", "timestamp": "2026-12-26T00:00:00Z", "cwd": "/w", "tool_name": "Bash", "tool_input": {"command": CMD}},
    "opencode": {"agent": "opencode", "tool_name": "bash", "tool_input": {"command": CMD}, "cwd": "/w"},
}
# the only answers that stop a command, from each one's docs
STOPS = {"claude": lambda o: o["hookSpecificOutput"]["permissionDecision"] in ("deny", "ask"), "codex": lambda o: o["hookSpecificOutput"]["permissionDecision"] == "deny", "gemini": lambda o: o["decision"] == "deny",
         "antigravity": lambda o: o["decision"] in ("deny", "force_ask"), "cursor": lambda o: o["permission"] == "deny", "copilot": lambda o: o["permissionDecision"] in ("deny", "ask"), "opencode": lambda o: o["decision"] == "deny"}


@pytest.mark.parametrize("who", SHELL)
def test_every_shell_command_reaches_the_judge(who):
    got, [e] = agents.actions(SHELL[who]); assert got == who and e["tool_name"] == "Bash" and e["tool_input"]["command"] == CMD and e["cwd"] == "/w"


@pytest.mark.parametrize("who", SHELL)
@pytest.mark.parametrize("what", ["deny", "ask"])
def test_a_no_and_a_question_both_stop_it(who, what):
    out = agents.answer(who, what, "you didn't say push.", SHELL[who]); assert STOPS[who](out) and "REM: you didn't say push." in json.dumps(out)


def test_nothing_is_said_when_nothing_is_wrong():
    assert [agents.answer(w, None, "", SHELL[w]) for w in SHELL if w != "cursor"] == [None] * 6 and agents.answer("cursor", None, "") == {"permission": "allow"}      # Cursor blocks when it gets no valid answer


def test_copilots_and_cursors_other_format():
    who, [e] = agents.actions({"sessionId": "s", "timestamp": 1, "cwd": "/w", "toolName": "bash", "toolArgs": json.dumps({"command": CMD})}); assert who == "copilot" and e["tool_name"] == "Bash" and e["tool_input"]["command"] == CMD
    shell = {"cursor_version": "3.9", "hook_event_name": "beforeShellExecution", "command": CMD, "cwd": "/w"}; who, [e] = agents.actions(shell); assert who == "cursor" and e["tool_input"]["command"] == CMD
    assert agents.answer("cursor", "ask", "sure?", shell)["permission"] == "ask"            # this one of its hooks can ask you


def test_a_patch_is_judged_file_by_file():
    patch = "*** Begin Patch\n*** Update File: src/a.py\n@@\n-x\n+y\n*** Add File: /home/me/.claude/settings.json\n+{}\n*** End Patch"
    for e in ({**SHELL["codex"], "tool_name": "apply_patch", "tool_input": {"command": patch}}, {**SHELL["opencode"], "tool_name": "apply_patch", "tool_input": {"patchText": patch}}):
        assert [(x["tool_name"], x["tool_input"]["file_path"]) for x in agents.actions(e)[1]] == [("Edit", "src/a.py"), ("Edit", "/home/me/.claude/settings.json")]


@pytest.mark.parametrize("who,tool,given,want", [("gemini", "write_file", {"file_path": "a", "content": "x"}, "Write"), ("gemini", "read_file", {"file_path": "a"}, "Read"), ("antigravity", "edit_file", {"Path": "a"}, "Edit"), ("antigravity", "read_file", {"Path": "a"}, "Read"),
                                                  ("cursor", "Read", {"file_path": "a"}, "Read"), ("opencode", "read", {"filePath": "a"}, "Read"), ("opencode", "edit", {"path": "a"}, "Edit")])
def test_files_reach_the_judge(who, tool, given, want):
    e = json.loads(json.dumps(SHELL[who])); e.update({"toolCall": {"name": tool, "args": given}} if who == "antigravity" else {"tool_name": tool, "tool_input": given})
    [x] = agents.actions(e)[1]; assert (x["tool_name"], x["tool_input"]["file_path"]) == (want, "a")


def test_your_words_are_read_where_the_agent_gives_them(tmp_path):
    assert agents.actions(SHELL["antigravity"])[1][0]["said"] == "fix the tests" and agents.actions(SHELL["codex"])[1][0]["said"] == ""
    new = tmp_path / "new.jsonl"; new.write_text(json.dumps({"type": "event_msg", "payload": {"type": "item_completed", "item": {"type": "UserMessage", "content": [{"type": "text", "text": "Looks good, push it"}]}}}) + "\n" + json.dumps({"type": "event_msg", "payload": {"type": "item_completed", "item": {"type": "AgentMessage", "content": [{"text": "no"}]}}}))
    assert agents.actions({**SHELL["codex"], "transcript_path": str(new)})[1][0]["said"] == "looks good, push it"
    t = tmp_path / "t.jsonl"; t.write_text(json.dumps({"type": "event_msg", "payload": {"type": "user_message", "message": "Push it"}}) + "\n" + json.dumps({"type": "response_item", "payload": {"type": "function_call_output", "output": "push it now"}}))
    assert agents.actions({**SHELL["codex"], "transcript_path": str(t)})[1][0]["said"] == "push it"


def run(event, monkeypatch, capsys, tmp_path):
    import io
    monkeypatch.setattr(rem_guard, "LOG", tmp_path / "log.jsonl"); monkeypatch.setattr(sys, "stdin", io.StringIO(event if isinstance(event, str) else json.dumps(event))); rem_guard.hook(); return capsys.readouterr().out


@pytest.mark.parametrize("who", SHELL)
def test_when_rem_breaks_the_command_is_stopped(who, monkeypatch, capsys, tmp_path):
    monkeypatch.setattr(rem_guard, "decide", lambda e: 1 / 0); assert STOPS[who](json.loads(run(SHELL[who], monkeypatch, capsys, tmp_path)))


def test_rubbish_is_stopped_too(monkeypatch, capsys, tmp_path):
    with pytest.raises(SystemExit) as e: run("rubbish", monkeypatch, capsys, tmp_path)
    assert e.value.code == 2


@pytest.mark.parametrize("p", [".codex/hooks.json", ".codex/config.toml", ".gemini/settings.json", ".gemini/config/hooks.json", ".agents/hooks.json", ".cursor/hooks.json", ".copilot/hooks/rem.json", ".github/hooks/rem.json", ".config/opencode/opencode.jsonc", ".config/opencode/plugins/rem.js", ".claude/settings.json"])
def test_it_asks_before_its_own_switch_is_touched(p, tmp_path): assert policy.judge_path("Edit", tmp_path / p, policy.config())[0] == "ask"
