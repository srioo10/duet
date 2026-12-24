"""What REM learned from being corrected. /wrong keeps the message, what REM did and your words about it. When a later message is like
that one, the model sees the lesson next to it. Before a lesson is ever used it has to pass a rehearsal: it must fix its own message and
change nothing about earlier messages that went well.

A lesson is only your words. What REM read in a file or a command's output never gets in, and a lesson can't allow anything: every check in
tools.py looks at the message you just sent, not at the lesson.
"""
import json, re

import brain, tools
from brain import PLAIN, split, stem

KNOWN = {stem(w) for w in split(brain.RULES + json.dumps(tools.SPEC))}          # words REM has its own meaning for, so they say little about a lesson


def weigh(text):
    """The words that say what a message is about, and how much each one does."""
    return {stem(w): .5 if stem(w) in KNOWN else 1 for w in split(text) if w not in PLAIN}


def alike(a, b):
    """0 to 1: how much of the two messages is the same words."""
    a, b = weigh(a), weigh(b); both = sum(a[w] for w in a.keys() & b.keys())
    return both / (sum(a.values()) * sum(b.values())) ** .5 if both else 0


def own_words(lesson):
    """Words of yours the correction explains: "zap means pause and mute", "when i say cozy", "birdhouse is my pebble folder"."""
    said, wrong = split(lesson["said"]), " ".join(split(lesson["wrong"])); found = []
    for n in (3, 2, 1):
        for run in (" ".join(said[i:i + n]) for i in range(len(said) - n + 1)):
            if all(w in PLAIN for w in run.split()) or any(run in f for f in found): continue
            if re.search(rf"\b{re.escape(run)} (?:(?:\w+ ){{0,3}}(?:means?|meant)\b|(?:\w+ )?(?:is (?:my|what|how|when|short|a|the|for|\w+[./_-]\S+)|= ))|\bfor {re.escape(run)} i\b|\bmy {re.escape(run)} (?:\w+ )?(?:is|are)\b|\b(?:say|call|calls|called|mention|write|type)(?: \w+){{0,2}} {re.escape(run)}\b", wrong) or re.search(rf"\b{re.escape(run)}\s*[:=]", lesson["wrong"].lower()): found.append(run)
    yours = [f for f in found if any(w not in PLAIN and stem(w) not in KNOWN for w in f.split())]; return yours or found          # in "chill the volume" the word that needed explaining is chill


def has_own_word(message, lesson): plain = lambda text: f" {' '.join(stem(w) for w in split(text))} "; return any(plain(w) in plain(message) for w in own_words(lesson))


# "my reminders are always at 9" is about every reminder, whatever the words around it.
ALWAYS = r"\b(?:always|every time|each time|by default|default|usually|usual|unless|whenever|from now on|(?:no|skip the|without a|dont (?:say|give) (?:you )?a) time)\b"
ABOUT = {"remind": r"remind|nudge|forget|alarm|wake me", "watch": r"watch|eye on|let me know|ping me|track|follow", "start_agent": r"agent|coder", "volume": r"volume|sound|louder|quieter", "brightness": r"bright|dim|dark|screen"}


def habit(message, lesson):
    if not re.search(ALWAYS, " ".join(split(lesson["wrong"]))): return False
    return any(re.search(rf"(?i)\b(?:{ABOUT[k]})", message) for n, a in lesson.get("steps", ()) if (k := a.get("what") if n == "control" else n) in ABOUT)


ENOUGH = .34          # measured on made-up messages, see tests/learn.py


def fits(message, lessons, good=()):
    """The lessons worth showing for this message, best first, at most 3. If the message is closer to one that went well without a lesson, it needs none."""
    lessons = [l for l in lessons if not l.get("off")]
    fine = max((alike(message, g["said"]) for g in good), default=0); out = []
    for l in lessons:
        near = alike(message, l["said"]); far = max((alike(message, m) for m in l.get("not_for", ())), default=0)
        if far >= max(near, .01): continue
        if own_words(l): has_own_word(message, l) and out.append((1 + near, l))          # a lesson about your word "zap" is about nothing else
        elif near >= ENOUGH and near > fine or habit(message, l): out.append((near, l))
    return [l for _, l in sorted(out, key=lambda x: -x[0])[:3]]


def steps_in_words(steps): return ", then ".join(f"{n} {' '.join(str(v) for v in a.values())}".strip() for n, a in steps)


def parts(lessons):
    """How many things the lessons say to do. One that wasn't practised yet may be two."""
    return max((len(l["steps"]) if l["state"] == "kept" else 2 for l in lessons), default=1)


def told(lesson):
    """Your words. If they're about working something out, the numbers are left out: they were right for that question on that day, and the model would hand them to the next one."""
    return lesson["wrong"] if lesson["did"] or lesson.get("steps") or own_words(lesson) or lesson["state"] != "kept" and re.search("|".join(ABOUT.values()), lesson["said"].lower()) else re.sub(r"\b\d[\d.,]*\d\b|\b\d\b", "N", lesson["wrong"])


def hint(lessons):
    """What the model sees with the message."""
    if not lessons: return ""
    return "[They corrected you before. Use this if they mean the same thing now, not if it only sounds alike:\n" + "\n".join(
        f'- They said "{l["said"]}" and you got it wrong. They told you: "{told(l)}"' + (f" (that was: {steps_in_words(l['steps'])})" if l.get("steps") else "") for l in lessons) + "]\n"


ORDER = r"""(?ix)^\W*(?:(?:yo|hey|ok|okay|so|now|just|and|btw|rem|duet|bro|pls|please|can|could|would|will|you|u|go|quickly)\W+)*
    (?:open|launch|start|fire|play|resume|pause|stop|skip|next|previous|mute|unmute|volume|brightness|turn|set|crank|bump|drop|dim|lower|raise|put|make|remind|ping|wake|alert|tell|let|watch|keep|follow|track|monitor|remember|note|save|run|kill|cancel|get|spin|send|ask|have|add|do)\b"""


def meant(message, name, args, lessons, good=()):
    """You once said "don't, I was only talking" about an action. From then on, an action you didn't plainly order is checked with the model first, with your own messages as the examples."""
    off = [l for l in lessons if l.get("off")]
    if not off or any(has_own_word(message, l) for l in lessons if not l.get("off")) or re.search(ORDER, message) or re.search(tools.PLEA, message): return True
    same = lambda x: any(d.startswith(name) for d in x["did"]); asked = sorted((g for g in good if g["did"]), key=lambda g: not same(g))[:3]
    shown = [(l["said"], "talk") for l in sorted(off, key=lambda l: not same(l))[:4]] + [(g["said"], "order") for g in asked] + [("pause the music", "order"), ("music off please", "order")][len(asked):]
    got = brain.local("A student writes to their laptop assistant. Is the message an order to do something right now, or are they only talking (a wish, a plan, a story, a question)?\n\n" + "\n".join(f'- "{m}": {k}' for m, k in shown) + f'\n\nNow this one: "{message}"\nAnswer with one word, order or talk.', 4)
    return not (got and "talk" in got.lower())


def prepare(turn, lessons, good=()):
    """Gives one message the lessons that fit it. Returns them, and what the model sees of them."""
    turn.meant = lambda name, args: meant(turn.said, name, args, lessons, good); used = fits(turn.said, lessons, good); turn.recall = lambda args: recall(args, used); return used, hint(used)


def recall(args, used):
    """For a try that failed on a word you explained: your explanation once more, because the model forgets it and goes looking for the word."""
    return "".join(f'\n(They told you: "{l["wrong"]}". Try again with what they meant.)' for l in used if has_own_word(" ".join(args.values()), l))


# ---- the rehearsal -----------------------------------------------------------------------------------------------------

class Hurry(Exception): """You said something, so the rehearsal stops and the laptop is yours."""


class Rehearsal(tools.Turn):
    """A message once more, with every check in place, where looking is real and doing is only written down."""
    def __init__(self, rem, said, hurry=lambda: False): super().__init__(rem, said); self.hurry, self.level = hurry, "40"
    def sure(self, question): return True
    def launch(self, app): pass
    def sh(self, *args, **k):
        if args[0] not in ("playerctl", "wpctl", "brightnessctl"): return tools.sh(*args, **k) if args[0] != "bash" or tools.rem_guard.plainly_read_only(args[2], tools.policy.config(), tools.HOME) else ""
        n = (re.findall(r"\d+", args[-1]) or [self.level])[0]
        if "set-volume" in args: self.level = n
        return {"get-volume": f"Volume: {int(self.level) / 100:.2f}", "metadata": "a song", "-m": f"x,backlight,1,{n}%,1"}.get(args[1], "")
    def use(self, name, args):
        if self.hurry(): raise Hurry
        return super().use(name, args)


def acts(steps):
    """What was done, in a form two runs can be compared by."""
    plain = lambda n, a: " ".join([n, *(re.sub(r"[^a-z0-9~/._ -]", "", str(a[k]).lower()).strip() for k in sorted(a) if k not in ("text", "fact", "task", "then"))])
    return sorted(plain(n, a) for n, a, did in steps if did)


def in_words(steps): return "; ".join(f"{n.replace('_', ' ')} {' '.join(a.values())}" for n, a, did in steps if did) or "nothing, only an answer"


def right_steps(steps, words):
    """The steps that worked, for the hint. A value that isn't made of your own words (it may come from a file) is left out."""
    mine = set(split(words)) | PLAIN | {"day", "daily"}; ok = lambda n, k, v: "enum" in tools.TOOLS[n][2][k] or k == "at" or all(w in mine for w in split(v)) or k in ("folder", "target") and v.rstrip("/").split("/")[-1].lower() in mine and tools.path_of(v).is_dir()
    return [[n, {k: v for k, v in a.items() if ok(n, k, v)}] for n, a, did in steps if did]


# What you'd write when you want each of these. The first is enough to allow it, the second (if there is one) means it has to happen.
SAYS = {"play": (r"play|resume|music|song", r"\bplay(?:ing)?\b"), "pause": (r"paus|stop|quiet", r"\bpaus"), "next": (r"next|skip", r"\bskip (?:the |this )?(?:song|track)"), "previous": (r"prev|back|last|before", r"\bprevious"), "mute": (r"mut|silen|quiet|sound off", r"\bmut(?:e|ing)\b"),
        "unmute": (r"unmut|sound", r"\bunmut"), "open_app": (r"open|launch|start|app|fire|bring|pop", r"\b(?:open|launch)\b"), "volume": (r"vol|sound|loud|quiet|speaker", r"\bvol\w* (?:\w+ ){0,3}\d"),
        "brightness": (r"bright|dim|dark|screen|display|light", r"\bbrightness (?:\w+ ){0,3}\d"), "start_agent": (r"", r"\bagent\b"), "stop_watch": (r"", r"\bstop (?:the |that )?watch")}


def missing(lesson, steps, reply):
    """What a try still gets wrong about your correction, or ''. What was done is checked by code: only things you named, all of them, with your numbers. An answer gets a yes or no from the model."""
    done = [(a["what"] if n == "control" else n, a) for n, a, d in steps if d]; values = " ".join(str(v) for _, a in done for v in a.values()).lower(); words = (lesson["said"] + " " + lesson["wrong"]).lower()
    want = re.sub(r"\b(?:not|dont|no|without|instead of|never|rather than)\b(?: \w+){1,3}", "", " ".join(split(lesson["wrong"]))); number = lambda text: {int(n) for n in re.findall(r"\d+", text)}
    for k, a in done:
        if k in SAYS and not re.search(SAYS[k][0], words): return f"they never said {k}"
        if k == "open_app" and not set(split(a.get("value", ""))) & set(split(words)): return f"they never said {a.get('value')}"
    for k, (_, must) in SAYS.items():
        if re.search(must, want) and k not in [x for x, _ in done]: return f"{k} is missing"
    if done and number(want) and not number(want) & number(values + " " + reply): return "the number is not the one they said"
    if "remind" in dict(done) and re.search(r"\b(?:daily|every ?day)\b", want) and "every" not in reply + values and "daily" not in values: return "they said every day"
    if (at := next((a["at"] for k, a in done if k == "remind"), "")) and (day := re.search(r"\b(mon|tue|wed|thu|fri|sat|sun|tomorrow)(?:[a-z]*day)?\b", want)):
        due, now = tools.time.localtime(tools.when(at)[0]), tools.time.localtime()
        if day[1] != tools.time.strftime("%a", due).lower() if day[1] != "tomorrow" else due.tm_yday == now.tm_yday: return "that is the wrong day"
    if done: return ""
    got = brain.local(f'A user told their assistant: "{lesson["said"]}"\nIt got that wrong once, and the user explained: "{lesson["wrong"]}"\nThis time the assistant answered: "{reply[:400]}"\n\nIs that what the user explained they want? Answer with one word, yes or no.', 4)
    return "" if got and got.lower().startswith("yes") else "that isn't what they told you"


def rehearse(lesson, kept, good, dry, now, facts=(), hurry=lambda: False):
    """Tries a new lesson on its own message and on earlier ones that went well. Returns (kept or parked, why, the steps that were right, is it a "don't")."""
    def go(message, book, always=None, more=""):
        if hurry(): raise Hurry
        t = Rehearsal(dry(), message, hurry); used = [always] if always else prepare(t, book, good)[0]; t.recall = lambda args: recall(args, used); return t.steps, brain.chat(message, t, tools.SPEC, now, facts=facts, taught=hint(used) + more, parts=parts(used))
    def wrong(): return "that's the same as before" if acts(steps) == lesson["did"] and (lesson["did"] or reply[:600] == lesson["reply"] or alike(reply, lesson["reply"]) > .8) else "" if lesson.get("off") else missing(lesson, steps, reply)
    if lesson["did"] and not own_words(lesson) and re.search(DONT, " ".join(split(lesson["wrong"]))):
        steps, reply = go(lesson["said"], [{**lesson, "off": True}]); lesson = {**lesson, "off": not acts(steps)}
    if not lesson.get("off"):
        steps, reply = go(lesson["said"], [], lesson); named = "".join(f", and call {t}" for t in ("start_agent", "remind", "watch") if re.search(ABOUT[t], lesson["wrong"].lower()))
        if no := wrong(): steps, reply = go(lesson["said"], [], lesson, f"[You just tried this one and did: {in_words(steps)}. That was wrong: {no}. Do every part of what they told you{named}.]\n")
    if no := wrong(): return "parked", f"with it I did this: {in_words(steps)} ({no})", [], False
    right = right_steps(steps, lesson["said"] + " " + lesson["wrong"]); lesson = {**lesson, "steps": right, "state": "kept"}
    for g in near_ones(lesson, good):
        steps, _ = go(g["said"], [*kept, lesson])
        if acts(steps) != g["did"]: return "parked", f'it changed what I do for "{g["said"][:60]}"', [], False
    return "kept", "", right, lesson.get("off", False)


DONT = r"\b(?:dont|do not|didnt ask|not asking|never)\b|\b(?:only|just|was|were|im)(?: \w+){0,2} (?:talking|chatting|asking|asked|thinking|saying|venting|mention\w*|wonder\w*|joking|kidding|moaning)\b"          # how you say it should have done nothing


def near_ones(lesson, good, most=4):
    """Earlier messages that went well and would see this lesson. All others get exactly what they got before, so they can't break."""
    seen = (lambda g: g["did"] and not re.search(ORDER, g["said"]) and not re.search(tools.PLEA, g["said"])) if lesson.get("off") else lambda g: fits(g["said"], [lesson], [x for x in good if x is not g])
    return sorted((g for g in good if seen(g) and not (g["did"] == lesson["did"] and has_own_word(g["said"], lesson))), key=lambda g: -alike(g["said"], lesson["said"]))[:most]
