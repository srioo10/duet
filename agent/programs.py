"""What is running on the laptop, and what looks off. Plain code reads /proc and decides; the model never guesses here.

It looks once a minute, so it can miss a program that lives for seconds. It is a lookout, not an antivirus.
"""
import collections, os, re, subprocess, time

INSTALLED = ("/usr/", "/app/", "/opt/", "/nix/", "/snap/", "/var/lib/")
TEMP = ("/tmp/", "/var/tmp/", "/dev/shm/")
KERNEL = re.compile(r"\[|kworker|ksoftirqd|kthreadd|kswapd|migration/|rcu_")
TICK, CORES = os.sysconf("SC_CLK_TCK"), os.cpu_count()
BUSY, BUSY_FOR = 150, 10                                # % of one core, minutes
Prog = collections.namedtuple("Prog", "name pid mine mb ticks exe comm")


def nice_name(comm, exe, args):
    base = os.path.basename(exe) or comm
    if re.fullmatch(r"v?[\d.]+", base): return comm                               # .../versions/2.1.353 is "claude"
    if re.match(r"(python|node|perl|ruby)", base):                                # say which script; never the rest of the arguments
        base = re.match(r"[a-z]+", base)[0]
        if args[1:2] == ["-m"] and len(args) > 2: return f"{base} {args[2]}"
        if len(args) > 1 and args[1] and not args[1].startswith("-"): return f"{base} {os.path.basename(args[1])}"
    return base


def scan(proc="/proc"):
    """Every program except kernel threads."""
    out, me = [], os.getuid()
    for pid in filter(str.isdigit, os.listdir(proc)):
        d = f"{proc}/{pid}"
        try:
            args = open(f"{d}/cmdline", "rb").read().decode(errors="replace").rstrip("\0").split("\0")
            if args == [""]: continue
            st = open(f"{d}/stat", errors="replace").read(); comm, rest = st[st.index("(") + 1:st.rindex(")")], st[st.rindex(")") + 2:].split()
            mb = int(open(f"{d}/statm").read().split()[1]) * os.sysconf("SC_PAGE_SIZE") / 2**20; mine = os.stat(d).st_uid == me
        except (OSError, ValueError): continue           # it ended while we looked
        try: exe = os.readlink(f"{d}/exe")
        except OSError: exe = ""                         # another user's program: only its name is visible
        out.append(Prog(nice_name(comm, exe.replace(" (deleted)", ""), args), int(pid), mine, mb, int(rest[11]) + int(rest[12]), exe, comm))
    return out


def cpu(before, after, seconds):
    """% of one core per program name between two scans."""
    old, use = {p.pid: p.ticks for p in before}, collections.Counter()
    for p in after:
        if p.pid in old: use[p.name] += max(0, p.ticks - old[p.pid]) / TICK / seconds * 100
    return use


def listing():
    """Everything that's running, as a text message."""
    a, t = scan(), time.time(); time.sleep(0.5); b = scan(); use = cpu(a, b, time.time() - t)
    mb, mine = collections.Counter(), {p.name for p in b if p.mine}
    for p in b: mb[p.name] += p.mb
    top = [n for n, _ in mb.most_common() if n in mine][:10]
    size = lambda m: f"{m / 1024:.1f} GB" if m >= 1024 else f"{m:.0f} MB"
    return (f"{len(mb)} programs running.\nBiggest of yours: " + ", ".join(f"{n} {size(mb[n])}" + (f" ({use[n]:.0f}% cpu)" if use[n] >= 1 else "") for n in top)
            + "\n\nAlso yours: " + ", ".join(sorted(mine - set(top))) + "\n\nSystem: " + ", ".join(sorted(set(mb) - mine)))


def names(progs): return sorted({p.name for p in progs if p.mine and not p.exe.startswith("/usr/libexec/")})


def match(name):
    """Running programs with this in their name."""
    return sorted({p.name for p in scan() if name.strip().lower() in p.name.lower()})


def failed():
    """Services that have failed, or None if nothing would say."""
    out, asked = [], False
    for who in (["--user"], []):
        try: p = subprocess.run(["systemctl", *who, "--failed", "--no-legend", "--plain"], capture_output=True, text=True, timeout=10)
        except (OSError, subprocess.TimeoutExpired): continue
        asked = asked or not p.returncode; out += [l.split()[0] for l in p.stdout.splitlines() if l.split()]
    return out if asked else None


def memory():
    m = {l.split(":")[0]: int(l.split()[1]) for l in open("/proc/meminfo")}
    return m["MemAvailable"] / m["MemTotal"] * 100


def odd(progs, broken=(), free=100):
    """{key: what's wrong} for things that are off whatever is normal on this laptop."""
    out = {}
    for p in progs:
        path = p.exe.replace(" (deleted)", "")
        if path.startswith(TEMP): out[f"temp {path}"] = f"{p.name} is running from a temp folder: {path} (pid {p.pid})"
        elif p.exe.endswith(" (deleted)") and not path.startswith(INSTALLED) and not os.path.exists(path):      # still there = it was just updated
            out[f"gone {path}"] = f"{p.name} is running but its file was deleted: {path} (pid {p.pid})"
        if p.exe and KERNEL.match(p.comm): out[f"mask {path}"] = f"{path} calls itself {p.comm!r}, which is a kernel name (pid {p.pid})"
    for u in broken or (): out[f"failed {u}"] = f"the service {u} has failed"
    if free < 8:
        mb = collections.Counter()
        for p in progs: mb[p.name] += p.mb
        n, m = mb.most_common(1)[0]; out["memory"] = f"memory is almost full ({free:.0f}% free), {n} uses the most ({m / 1024:.1f} GB)"
    return out


def check():
    found = odd(scan(), broken := failed(), memory()); blind = "" if broken is not None else "\nI couldn't ask about services: systemctl didn't answer."
    return ("Something's off:\n" + "\n".join(f"- {t}" for t in found.values()) if found else f"Nothing odd: no programs from temp folders or deleted files, no fake kernel names, {'' if blind else 'no failed services, '}memory is fine.") + blind


def strangers(progs):
    """{path: program} for your programs that didn't come from an install folder. Version numbers are dropped, so updates aren't news."""
    return {re.sub(r"\d+(\.\d+)+", "N", p.exe): p for p in progs if p.exe and "(deleted)" not in p.exe and not p.exe.startswith(INSTALLED + TEMP)}


def open_ports():
    """{program or port: port} for what accepts connections from outside this laptop, or None if it couldn't look."""
    try: p = subprocess.run(["ss", "-Htlnp"], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired): return None
    return None if p.returncode else parse_ports(p.stdout)


def parse_ports(text):
    out = {}
    for l in text.splitlines():
        addr, port = l.split()[3].rsplit(":", 1)
        if addr.startswith(("127.", "[::1]", "[::ffff:127.")): continue
        who = re.search(r'\(\("([^"]+)"', l); out[who[1] if who else f"port {port}"] = port
    return out
