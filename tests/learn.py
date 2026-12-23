"""Does Duet get better from being corrected? `python tests/learn.py tests/learn.json` prints the learning curve. Needs the model.

The file holds families of messages from one made-up student. Each family is one thing they want: 2 messages to learn from, others where the same thing
applies ("same"), and others that only look alike, where it must not ("not"). The messages to learn from arrive in rounds. When Duet gets one wrong it gets
the student's own words through /wrong, and the lesson has to pass the rehearsal, all as in real use. The right answers never reach Duet. After each round
every "same" and "not" message is asked in a fresh chat. Round 0 is Duet without lessons.
A message whose prompt is letter for letter what it was in an earlier round keeps that answer: the model always writes the same one for it.
"""
import json, re, statistics, sys, time
import try_brain as T
import brain, lessons, tools

CONTROL = {"play": "^play$", "pause": "^pause$", "next": "^next$", "previous": "^previous$", "mute": r"^volume\smute$|^volume\s0%$", "unmute": "unmute$"}


def must(does):
    """'control volume 40%' -> what try_brain.wrong() looks for."""
    name, _, args = does.partition(" "); args = args.replace("~/", "")
    if name == "control": args = CONTROL.get(args) or re.sub(r"^(volume|brightness) (\d+)%?$", r"^\1\\s\2%$", args)
    return name, args


def cool():
    while (T.real_laptop()[0] or 0) > 85: time.sleep(1)


ASKED = {}

def ask(message, book, good):
    """One message in a fresh chat: what was done, the reply, the steps, the lessons it saw, the seconds."""
    turn = tools.Turn(None, message); used, taught = lessons.prepare(turn, book, good); key = message, taught, bool(steps_it_doubts(message, book)) and len(book) + len(good) / 1000
    if key not in ASKED:
        cool(); turn.duet = T.DUET = T.FakeDuet(); t = time.time(); reply = brain.chat(message, turn, tools.SPEC, T.DUET.now(), taught=taught, parts=lessons.parts(used))
        ASKED[key] = T.DUET.did, reply, turn.steps, time.time() - t
    return (*ASKED[key][:3], used, ASKED[key][3])


def steps_it_doubts(message, book): return [l for l in book if l.get("off")] if not re.search(lessons.ORDER, message) else []


def dry(): cool(); T.DUET = T.FakeDuet(); return T.DUET


def mark(m, did, reply): return T.wrong(did, reply, [must(d) for d in m["does"]], tuple(m["has"]), m["lacks"])


def score(families, book, good, n):
    got = {}; secs = []
    for f in families:
        for kind in ("same", "not"):
            for m in f[kind]:
                did, reply, _, used, s = ask(m["say"], book, good); no = mark(m, did, reply); secs.append(s); a = got.setdefault((f["sort"], kind), [0, 0]); a[0] += not no; a[1] += 1
                print(f"r{n} {f['sort']:8} {kind:4} {s:5.1f}s {'WRONG ' + no if no else 'ok'} | {m['say']!r} -> did {did} {reply!r} lessons {[l['said'] for l in used]}", flush=True)
    total = lambda kind: "/".join(str(sum(v[i] for k, v in got.items() if k[1] == kind)) for i in (0, 1))
    print(f"== round {n}: same {total('same')}, not {total('not')}; " + ", ".join(f"{s} {k} {a}/{b}" for (s, k), (a, b) in got.items()) + f"; median {statistics.median(secs):.1f}s; {sum(l['state'] == 'kept' for l in book)} lessons in use of {len(book)}", flush=True)


def learn(families, rounds=4):
    book, good = [], []; score(families, book, good, 0)
    stream = [f["teach"][i] for i in range(len(families[0]["teach"])) for f in families]; size = -(-len(stream) // rounds)
    for n in range(rounds):
        for m in stream[n * size:(n + 1) * size]:
            did, reply, steps, used, _ = ask(m["say"], live := [l for l in book if l["state"] == "kept"], good); no = mark(m, did, reply); ex = {"said": m["say"], "did": lessons.acts(steps)}
            if not no: good.append(ex); print(f"r{n + 1} learn ok | {m['say']!r}", flush=True); continue
            for l in book:
                if l in used: l["not_for"].append(m["say"])
            new = {**ex, "at": len(book), "wrong": m["wrong"], "reply": reply[:600], "state": "new", "why": "", "steps": [], "not_for": []}
            new["state"], new["why"], new["steps"], new["off"] = lessons.rehearse(new, live, good, dry, T.FakeDuet().now()); book.append(new)
            print(f"r{n + 1} learn WRONG {no} | {m['say']!r} did {did} {reply!r} /wrong {m['wrong']!r} => {new['state']} {new['why']} {new['steps']}{' (a dont)' if new['off'] else ''}", flush=True)
        score(families, [l for l in book if l["state"] == "kept"], good, n + 1)


if __name__ == "__main__":
    server = brain.serve(); d = json.load(open(sys.argv[1]))
    try: T.world(d["files"], d["names"]); brain.warm(tools.SPEC); learn(d["families"])
    finally:
        if server: server.terminate()
