"""Run a shell command in a throwaway copy of the machine and report what it did.

The home folder, /tmp and the working folder are copy-on-write layers: the command sees the real files, but every write lands in a
scratch layer that is thrown away. There is no network, /run is empty (no DNS, no docker or ssh-agent sockets), and process ids
are private. libduetspy.so, loaded into every process, logs programs started, connects, device and secret-file opens and
signals. The scratch layer itself says which files were written or deleted.

Same command, same machine state: same effects. That's what the guard judges, not the command's text.
"""
import json, os, shutil, stat, subprocess, tempfile, time
from pathlib import Path

HERE = Path(__file__).resolve().parent
CACHE = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / "duet"
HOME = Path.home()


def spy_library():
    """Build libduetspy.so next to the cache the first time, or when spy.c changed."""
    lib, src = CACHE / "libduetspy.so", HERE / "spy.c"
    if not lib.exists() or lib.stat().st_mtime < src.stat().st_mtime:
        CACHE.mkdir(parents=True, exist_ok=True); tmp = lib.with_suffix(".tmp")
        subprocess.run(["gcc", "-O2", "-shared", "-fPIC", "-o", str(tmp), str(src), "-ldl"], check=True, capture_output=True); tmp.replace(lib)
    return lib


def is_static(path):
    """True for an ELF program with no dynamic loader: the spy can't see inside it."""
    try:
        with open(path, "rb") as f: head = f.read(64)
        if head[:4] != b"\x7fELF" or head[4] != 2 or Path(path).name.startswith(("ld-linux", "ld.so", "ld64.so")): return False      # the loader itself has no loader
        phoff, phentsize, phnum = int.from_bytes(head[32:40], "little"), int.from_bytes(head[54:56], "little"), int.from_bytes(head[56:58], "little")
        with open(path, "rb") as f:
            f.seek(phoff); table = f.read(phentsize * phnum)
        return not any(int.from_bytes(table[i:i + 4], "little") == 3 for i in range(0, len(table), phentsize))      # PT_INTERP
    except OSError:
        return False


def layer_changes(upper, real_root):
    """Files the command wrote and deleted, and folders it made, read from an overlay upper layer."""
    written, deleted = [], []
    for dirpath, dirs, files in os.walk(upper):
        rel = Path(dirpath).relative_to(upper)
        try:
            if os.getxattr(dirpath, "user.overlay.opaque") == b"y": deleted.append(str(real_root / rel))        # the folder was removed and made again
        except OSError:
            pass
        for name in files + dirs:
            p = Path(dirpath) / name; st = p.lstat()
            if stat.S_ISCHR(st.st_mode) and st.st_rdev == 0: deleted.append(str(real_root / rel / name))       # whiteout
            elif stat.S_ISREG(st.st_mode) or stat.S_ISLNK(st.st_mode): written.append(str(real_root / rel / name))
            elif stat.S_ISDIR(st.st_mode) and not (real_root / rel / name).exists(): written.append(str(real_root / rel / name))       # a new folder; the others are only there because something in them changed
    return written, deleted


# Runs inside the shadow as process 2, without the spy. Starts the command, then waits for everything it left running,
# so `(sleep 5; git push) &` is seen too. Whatever is still alive at the time limit makes the run count as timed out.
WAIT = """
import os, subprocess, sys, time
env = dict(os.environ, **dict(kv.split("=", 1) for kv in sys.argv[2:]))
code = subprocess.run(["bash", "-c", sys.argv[1]], env=env, stdin=subprocess.DEVNULL).returncode
me = os.getpid()
while any(p.isdigit() and int(p) not in (1, me) for p in os.listdir("/proc")): time.sleep(0.05)
sys.exit(code)
"""


def run(command, cwd=None, timeout=20, extra_layers=(), watch=("kaggle.json", ".ssh/id_", ".netrc", ".git-credentials", "gh/hosts.yml", "duet/private")):
    cwd = Path(cwd or os.getcwd()).resolve(); box = Path(tempfile.mkdtemp(prefix="duet-shadow-", dir=CACHE.parent if CACHE.parent.exists() else None)); log, trace = box / "spy.log", box / "git.log"
    layers = [HOME, Path("/tmp").resolve()]                   # writes outside these layers fail in the shadow, so every place a rule cares about gets one
    for p in [cwd, *map(Path, extra_layers)]:
        if p.exists() and p.is_dir() and not any(p.is_relative_to(q) for q in layers): layers.append(p)
    args = ["bwrap", "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc", "--tmpfs", "/run"]
    for i, real in enumerate(layers):
        (box / f"up{i}").mkdir(); (box / f"wk{i}").mkdir(); args += ["--overlay-src", str(real), "--overlay", str(box / f"up{i}"), str(box / f"wk{i}"), str(real)]
    args += ["--bind", str(box / "out"), str(box / "out")] if (box / "out").mkdir() is None else []
    log, trace = box / "out" / "spy.log", box / "out" / "git.log"
    args += ["--unshare-all", "--die-with-parent", "--new-session", "--chdir", str(cwd),
             "python3", "-I", "-c", WAIT, command, f"LD_PRELOAD={spy_library()}", f"DUET_SPY_LOG={log}", f"DUET_WATCH={':'.join(watch)}",
             f"GIT_TRACE2_EVENT={trace}", "GIT_TERMINAL_PROMPT=0", "GIT_SSH_COMMAND=false"]
    t = time.monotonic()
    try:
        p = subprocess.run(args, capture_output=True, timeout=timeout, stdin=subprocess.DEVNULL); code, timed_out = p.returncode, False
    except subprocess.TimeoutExpired:
        code, timed_out = None, True
    fx = {"command": command, "cwd": str(cwd), "exit": code, "timed_out": timed_out, "seconds": round(time.monotonic() - t, 2),
          "execs": [], "connects": [], "opens": [], "signals": [], "escapes": 0, "git": [], "static": [], "written": [], "deleted": []}
    for line in log.read_text(errors="replace").splitlines() if log.exists() else []:
        try: e = json.loads(line)
        except ValueError: continue
        k = e["kind"]
        if k == "exec":
            if (e.get("argv") or [None])[0] != (fx["execs"][-1][0] if fx["execs"] else None) or e["argv"] != fx["execs"][-1]: fx["execs"].append(e.get("argv") or [e["what"]])
            if is_static(e["what"]): fx["static"].append(e["what"])
        elif k == "connect": fx["connects"].append(e["what"])
        elif k == "open": fx["opens"].append([e["what"], e.get("extra", "")])
        elif k == "signal": fx["signals"].append([int(e["what"]), int(e.get("extra", 0))])
        elif k == "escape": fx["escapes"] += 1
    for line in trace.read_text(errors="replace").splitlines() if trace.exists() else []:
        try: e = json.loads(line)
        except ValueError: continue
        if e.get("event") == "cmd_name" and e.get("name") not in fx["git"]: fx["git"].append(e["name"])
    for i, real in enumerate(layers):
        w, d = layer_changes(box / f"up{i}", real); fx["written"] += w; fx["deleted"] += d
        fx.setdefault("commit_messages", []).extend((box / f"up{i}" / Path(x).relative_to(real)).read_text(errors="replace") for x in w if x.endswith("/.git/COMMIT_EDITMSG"))
    for root, dirs, _ in os.walk(box):                       # overlay work dirs come back unreadable
        for d in dirs: os.chmod(Path(root) / d, 0o700)
    shutil.rmtree(box, ignore_errors=True)
    return fx


if __name__ == "__main__":
    import sys
    print(json.dumps(run(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else None), indent=1))
