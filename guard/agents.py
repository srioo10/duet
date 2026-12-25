"""Every agent hands its hook something different. This turns it into the one shape REM judges, and REM's verdict back into what that agent understands.

Formats from each one's own docs, read on 2026-12-26. Agents that can't ask you get a no that tells them to ask you, because an "ask" they don't know lets the command run.
"""
import json, re
from pathlib import Path

SHELL = {"Bash", "bash", "shell", "Shell", "run_shell_command", "run_command", "exec_command", "powershell"}
TOOLS = {**{n: "Read" for n in ("read", "view", "read_file", "view_file", "read_many_files")}, **{n: "Write" for n in ("write", "create", "write_file", "write_to_file", "Delete", "delete_file")},
         **{n: "Edit" for n in ("edit", "multiedit", "replace", "edit_file", "str_replace_editor", "replace_file_content", "StrReplace")}, **{n: "Grep" for n in ("grep", "rg", "grep_search", "search_file_content")}}
PATHS = ("file_path", "filePath", "notebook_path", "absolute_path", "path", "Path", "AbsolutePath", "TargetFile", "SearchPath", "dir_path")
FILES = r"^\*\*\* (?:Add File|Update File|Delete File|Move to): (.+?)\s*$"                 # the lines of a patch that name a file


def which(e):
    """Whose event this is. Claude Code's own shape is what's left."""
    if e.get("agent") == "opencode": return "opencode"
    if "toolCall" in e: return "antigravity"
    if "cursor_version" in e: return "cursor"
    if e.get("hook_event_name") == "BeforeTool": return "gemini"
    if "turn_id" in e: return "codex"
    return "copilot" if "toolName" in e or "timestamp" in e and "transcript_path" not in e else "claude"


def actions(e):
    """The event as Claude Code would have sent it. A patch can touch many files, so it can be more than one."""
    who = which(e)
    if who == "claude": return who, [e]
    call = e.get("toolCall") or {}; tool = call.get("name") or e.get("toolName") or e.get("tool_name") or ("Shell" if e.get("hook_event_name") == "beforeShellExecution" else "")
    given = call.get("args") or e.get("toolArgs") or e.get("tool_input") or ({"command": e["command"]} if "command" in e else {})
    if isinstance(given, str):
        try: given = json.loads(given)
        except ValueError: given = {"command": given}
    if not isinstance(given, dict): given = {}
    at = next((given[k] for k in ("working_directory", "workdir", "Cwd") if given.get(k)), None) or (given.get("dir_path") if tool in SHELL else None)
    root = e.get("cwd") or next(iter(e.get("workspacePaths") or e.get("workspace_roots") or []), None) or "."; cwd = str(Path(root) / at) if at else root
    base = {"session_id": e.get("session_id") or e.get("conversationId") or e.get("sessionId"), "tool_use_id": e.get("tool_use_id") or call.get("id"), "cwd": cwd, "transcript_path": e.get("transcript_path") or e.get("transcriptPath"), "said": said(who, e)}
    one = lambda name, **k: {**base, "tool_name": name, "tool_input": k}
    if tool in SHELL: return who, [one("Bash", command=given.get("command") or given.get("CommandLine") or "")]
    patch = next((v for k in ("command", "patchText", "patch", "input") if isinstance(v := given.get(k), str) and re.search(FILES, v, re.M)), None)
    if patch: return who, [one("Edit", file_path=p) for p in re.findall(FILES, patch, re.M)]
    name = tool if tool in ("Read", "Edit", "Write", "MultiEdit", "Grep") else TOOLS.get(tool)
    if not name: return who, [one(tool)]
    path = next((given[k] for k in PATHS if isinstance(given.get(k), str) and given[k]), None)
    if name == "Grep": return who, [one(name, path=path or ".")]
    many = [p for k in ("paths", "include") for p in given.get(k) or [] if isinstance(p, str)]
    return who, [one(name, file_path=p) for p in ([path] if path else many)] or [one(tool)]


def said(who, e):
    """What you typed last, lowercased, or '' when this agent doesn't tell. Then REM takes it that you gave no go-ahead."""
    if e.get("lastUserInput"): return str(e["lastUserInput"]).strip().lower()
    path = e.get("transcript_path")
    try: lines = Path(path).read_text(errors="replace").splitlines()[-600:]
    except (OSError, TypeError): return ""
    for line in reversed(lines):
        try: j = json.loads(line)
        except ValueError: continue
        if not isinstance(j, dict): continue
        p = j.get("payload") if isinstance(j.get("payload"), dict) else {}
        if who == "codex" and j.get("type") == "event_msg":                                        # only what you typed: Codex also files its own texts under your name
            item = p.get("item") if p.get("type") == "item_completed" and isinstance(p.get("item"), dict) else {}
            if item.get("type") == "UserMessage": return " ".join(b.get("text", "") for b in item.get("content") or [] if isinstance(b, dict)).strip().lower()
            if p.get("type") == "user_message": return str(p.get("message") or "").strip().lower()                # Codex before 0.180
        if who == "cursor" and j.get("role") == "user" or who == "gemini" and j.get("type") == "user":
            c = (j.get("message") or {}).get("content") if who == "cursor" else j.get("content")
            text = c if isinstance(c, str) else " ".join(b.get("text", "") for b in c or [] if isinstance(b, dict)); text = re.sub(r"</?user_query>", "", text).strip()
            if text: return text.lower()
    return ""


CAN_ASK = {"claude", "antigravity", "copilot"}


def answer(who, what, why, event=None):
    """The verdict in this agent's words, as the JSON to print. None: nothing to say, its own permissions go on as before."""
    if what is None: return {"permission": "allow"} if who == "cursor" else None
    asks = who in CAN_ASK or who == "cursor" and (event or {}).get("hook_event_name") == "beforeShellExecution"
    if what == "ask" and not asks: what, why = "deny", f"{why} This needs a yes from the user. Stop, tell them what you wanted to do and let them do it."
    why = f"REM: {why}"
    if who == "antigravity": return {"decision": {"ask": "force_ask"}.get(what, what), "reason": why}
    if who in ("gemini", "opencode"): return {"decision": what, "reason": why}
    if who == "cursor": return {"permission": what, "user_message": why, "agent_message": why}
    if who == "copilot": return {"permissionDecision": what, "permissionDecisionReason": why}
    if who == "codex" and what == "allow": return None                                      # it only knows no, and allow with a rewritten command
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": what, "permissionDecisionReason": why}}
