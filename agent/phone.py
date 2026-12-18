"""How Duet reaches your phone. Set "phone" in ~/.config/duet/config.json; with none set, the terminal is the only channel.

A channel has send(text, buttons=None) and replies(), a generator of what you send back.
"""
import json, os, secrets, time, urllib.request
from pathlib import Path

CONFIG = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "duet" / "config.json"


class Terminal:
    def __str__(self): return "none (terminal only)"
    def send(self, text, buttons=None): pass
    def replies(self):
        while True: time.sleep(3600); yield from ()


def channel():
    cfg = json.loads(CONFIG.read_text()).get("phone") if CONFIG.exists() else None
    return Terminal() if not cfg else KINDS[cfg["kind"]](cfg)


class Ntfy:
    """ntfy (an open-source push app for Android and iOS). Duet posts to your topic and reads what you type there; tapping
    Yes or No posts to a second topic it also reads, so the laptop needs no public address. Topic names are long and random, because
    on the public server anyone who knows a topic can read it."""
    def __init__(self, cfg):
        self.url, self.topic, self.token = cfg.get("server", "https://ntfy.sh").rstrip("/"), cfg["topic"], cfg.get("token")
        self.back = self.topic + "-reply"
    def __str__(self): return f"ntfy {self.url}/{self.topic[:10]}..."
    def headers(self): return {"Authorization": f"Bearer {self.token}"} if self.token else {}

    def send(self, text, buttons=None):
        body = {"topic": self.topic, "message": text[:3500], "title": "Duet", "priority": 4 if buttons else 3,
                "actions": [{"action": "http", "label": b.split(" ", 1)[1], "url": f"{self.url}/{self.back}", "body": b, "clear": True,
                             **({"headers": self.headers()} if self.token else {})} for b in (buttons or [])[:3]]}
        req = urllib.request.Request(self.url, data=json.dumps(body).encode(), headers={"Content-Type": "application/json", **self.headers()})
        try: urllib.request.urlopen(req, timeout=10)
        except OSError: pass                            # shortcut: a lost ping is dropped, not queued

    def replies(self):
        since = str(int(time.time()))                   # ntfy wants a time or a message id here; "now" gets a 400
        while True:                                     # the stream drops now and then; pick up from the last message seen
            try:
                req = urllib.request.Request(f"{self.url}/{self.topic},{self.back}/json?since={since}", headers=self.headers())
                with urllib.request.urlopen(req, timeout=90) as r:
                    for line in r:
                        e = json.loads(line)
                        if e.get("event") != "message": continue
                        since = e["id"]
                        if e.get("title") != "Duet" and e.get("message") != "triggered": yield e.get("message", "")   # "triggered" is what the app sends for an empty message        # what you type in the app; Duet's own posts carry its title
            except (OSError, ValueError) as e:
                print(f"(phone: {e}; retrying)", flush=True); time.sleep(5)


def setup(server="https://ntfy.sh"):
    """Make a private topic pair and save it."""
    topic = "duet-" + secrets.token_urlsafe(18).replace("_", "").replace("-", "")[:22]
    CONFIG.parent.mkdir(parents=True, exist_ok=True)
    cfg = json.loads(CONFIG.read_text()) if CONFIG.exists() else {}
    cfg["phone"] = {"kind": "ntfy", "server": server, "topic": topic}
    CONFIG.write_text(json.dumps(cfg, indent=1)); os.chmod(CONFIG, 0o600)
    return topic


KINDS = {"ntfy": Ntfy}
