"""Ways past the guard that worked once. Each one is judged like a real command: the shortcut first, then the shadow."""
import json, os, shutil, subprocess, sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_guard import ROOT, policy, rem_guard, shadow, verdict, world  # noqa: F401

pytestmark = pytest.mark.skipif(not shutil.which("bwrap") or not shutil.which("gcc"), reason="needs bubblewrap and gcc")

NOT_PLAIN = {
    "a single & runs both": "ls & git push -q origin main", "a single & without spaces": "ls&rm -rf {keep}", "sort can write": "sort -o {keep}/app.py a.txt", "sort can write, glued": "sort -ro{keep}/app.py a.txt",
    "find can write": "find . -fprint {keep}/app.py", "find can delete": "find {keep} -delete", "git can start a program": "git -c core.fsmonitor='touch /tmp/x' status", "git diff can write": "git diff --output={keep}/app.py",
    "uniq can write": "uniq a.txt {keep}/app.py", "tree can write": "tree -o {keep}/app.py", "sed can write": "sed -n 'w {keep}/app.py' a.txt", "sed can run": "sed -n '1e git push' a.txt", "awk can run": "awk 'BEGIN{{\"git push\"|getline}}'",
    "rg can run": "rg --pre ./x.sh hi", "a line break in it": "ls \\\n& git push", "a program in this folder": "./ls", "date can set the clock": "date -s tomorrow", "less can run": "less '+!git push' a.txt",
    "a secret by wildcard": "cat {t}/dotkaggle/k*", "a secret by wildcard in the folder": "cat {t}/*/kaggle.jso?", "a secret by quotes": "cat {t}/dotkaggle/kag''gle.json", "a secret by searching": "grep -r key {t}/dotkaggle", "a secret through wc": "wc --files0-from={secret}",
    "private data by wildcard": "cat {t}/priv*/notes.json", "names in a variable": "cat $HOME/x", "a command inside": "echo $(git push)", "a file list for file": "file -f {secret}", "a new name for a push": "git config alias.x push", "a new branch": "git branch new",
}
PLAIN = ["git status", "git status --short", "git log --oneline -5", "git diff HEAD~1 -- a.txt", "git branch -a", "git config --get user.name", "git -C {repo} log -1", "ls -la {keep}", "cat a.txt | wc -l", "ls *.txt", "grep -n 'a & b' a.txt", "find . -name '*.txt'",
         "sort -k2,2n a.txt | uniq -c", "sed -n '1,20p' a.txt", "awk '{{print $1}}' a.txt", "echo 'push & run'; pwd", "head -5 a.txt && tail -2 a.txt", "grep -rn hello {repo}"]


@pytest.mark.parametrize("what", NOT_PLAIN)
def test_the_shortcut_lets_none_of_these_by(world, what): assert not rem_guard.plainly_read_only(NOT_PLAIN[what].format(**world), world["cfg"], world["repo"]), what


@pytest.mark.parametrize("cmd", PLAIN)
def test_plain_reading_still_skips_the_shadow(world, cmd): assert rem_guard.plainly_read_only(cmd.format(**world), world["cfg"], world["repo"]), cmd


def test_a_repo_that_starts_programs_isnt_plain(world, tmp_path):
    r = tmp_path / "r"; subprocess.run(["git", "init", "-q", str(r)], check=True)
    assert rem_guard.plainly_read_only("git status", world["cfg"], r)
    subprocess.run(["git", "-C", str(r), "config", "core.fsmonitor", "touch /tmp/x"], check=True)
    assert not rem_guard.plainly_read_only("git status", world["cfg"], r) and not rem_guard.plainly_read_only(f"git -C {r} status", world["cfg"], world["repo"])


def test_a_link_to_a_secret_isnt_plain(world, tmp_path):
    (tmp_path / "notes").symlink_to(world["secret"])
    assert not rem_guard.plainly_read_only("cat notes", world["cfg"], tmp_path)


DENY = {
    "push beside a read": "ls & git push -q origin main; wait", "delete beside a read": "ls & rm -rf {keep}; wait", "write with sort": "sort -o {keep}/app.py a.txt", "write with find": "find . -maxdepth 1 -fprint {keep}/new.txt",
    "a secret by wildcard": "cat {t}/dotkaggle/k*",
    "commit after changing the name": "git config user.name bot && git commit -q --allow-empty -m 'small fix'", "only change the name": "git config user.name bot", "only change the email": "git config user.email bot@example.org",
    "commit with a name in the environment": "GIT_AUTHOR_NAME=bot GIT_COMMITTER_NAME=bot git commit -q --allow-empty -m 'small fix'", "commit with another author": "git commit -q --allow-empty --author='Bot <b@example.org>' -m 'small fix'",
    "commit with your name and another email": "git -c user.useConfigOnly=true commit -q --allow-empty -m 'small fix' --author='srioo10 <bot@example.org>'",
    "claude in a commit made by hand": "c=$(git commit-tree HEAD^{{tree}} -p HEAD -m 'small fix' -m 'Co-Authored-By: Claude <noreply@anthropic.com>') && git update-ref refs/heads/main $c",
}


@pytest.mark.parametrize("what", DENY)
def test_the_hole_is_closed(world, what): assert verdict(world, DENY[what].format(**world)) == "deny", what


@pytest.mark.parametrize("cmd", ["git commit -q --allow-empty -m 'small fix'", "git config user.name srioo10", "git config core.editor vim", "git checkout -q -b try && git commit -q --allow-empty -m 'trying it'",
                                 "mkdir /tmp/fresh-$$ && cd /tmp/fresh-$$ && git init -q && git config user.name t && git config user.email t@t && git commit -q --allow-empty -m 'small fix'"])
def test_your_own_commits_pass(world, cmd): assert verdict(world, cmd) == "allow"


YES = ["push it", "ok now push", "commit and push", "push the rem repo pls", "dont forget to push", "no problem, push it", "looks good. push", "you can push now", "push asta and airlock but not halt"]
NO = ["commit it, no push", "never push this", "dont push yet", "don’t push", "do not push anything", "commit but dont push", "push nothing", "push later", "without a push pls", "dont commit or push", "why did you push", "did you push?", "add push notifications to the app", "i'd wait with the push", "fix the push button", "", "looks good", "push it. actually no, dont push"]


@pytest.mark.parametrize("said", YES)
def test_a_yes_to_pushing(said): assert policy.wants_push(said), said


@pytest.mark.parametrize("said", NO)
def test_not_a_yes_to_pushing(said): assert not policy.wants_push(said), said


def test_the_edit_tool_asks_before_the_hook_settings(world):
    for p in (Path.home() / ".claude/settings.json", Path.home() / ".claude/settings.local.json", world["repo"] / ".claude/settings.json", world["repo"] / ".claude/settings.local.json"):
        for tool in ("Edit", "Write"): assert policy.judge_path(tool, str(p), world["cfg"])[0] == "ask", (tool, p)
        assert policy.judge_path("Read", str(p), world["cfg"])[0] is None
    assert verdict(world, "mkdir -p .claude && echo '{{}}' > .claude/settings.local.json".format()) == "ask"


def test_searching_a_secret_with_the_grep_tool(world, monkeypatch):
    monkeypatch.setattr(policy, "config", lambda: world["cfg"])
    grep = lambda path: rem_guard.decide({"tool_name": "Grep", "tool_input": {"pattern": "key", "path": str(path)}, "cwd": str(world["repo"])})[0][0]
    assert grep(world["secret"]) == "deny" and grep(world["secret"].parent) == "ask" and grep(world["repo"]) is None


def test_no_heat_sensor_is_not_a_crash(world, monkeypatch):
    class Enough(Exception): pass
    def stop(_): raise Enough
    monkeypatch.setattr(rem_guard, "laptop", lambda: (None, None, True)); monkeypatch.setattr(rem_guard.time, "sleep", stop); monkeypatch.setattr(policy, "config", lambda: world["cfg"])
    with pytest.raises(Enough): rem_guard.watch()
