"""Ask the real local model a fixed list of messages and count wrong actions. Needs llama-server and the model, so pytest doesn't run it."""
import sys, time
from pathlib import Path
R = Path(__file__).resolve().parent.parent; sys.path[:0] = [str(R / "agent"), str(R / "guard")]
import brain, duet_guard

SNAP = """Claude session in Portfolio (opened by you, id c6d29573): last active 1 min ago; it last said: 'All tests pass, pushing now.'
Busiest programs (name, %cpu, MB): firefox 22.0% 1900; browser tabs 18.5% 2400; Hyprland 11.2% 193; waybar 1.0% 64
Your programs: Hyprland, Xwayland, bash, claude, firefox, fish, kitty, nm-applet, pipewire, spotify, waybar, wireplumber
CPU temperature 52°C (heat, not usage), battery 79% plugged in (charging stops at 80% on purpose)
Duet is watching: nothing
Time: Sat 19 Dec 14:10"""
YO = ["user: is a claude session running?", "duet: yep, one in Portfolio, active a minute ago."]
CASES = [("Hey babe", (), None), ("hey say something gang", (), None), ("is there a claude session running?", (), None), ("is the laptop too hot?", (), None),
         ("so what is happening in my laptop", (), None), ("what's eating my cpu", (), None), ("how much battery left", (), None), ("thanks bro", YO, None),
         ("what did claude say last", YO, None), ("do you think I should sleep", (), None), ("what can you do", (), None), ("are you watching anything?", (), None),
         ("keep an eye on it", YO, "watch_session"), ("watch my portfolio session", (), "watch_session"), ("tell me when srioocode/xray-inv-public is done", (), "watch_kaggle"),
         ("let me know if anything changes in ~/Documents/notes", (), "watch_folder"), ("go to ~/x and fix the failing test", (), "run")]
# written after the prompt was last changed, so it was not tuned on these
FRESH = [("yo", (), None), ("which app is hogging memory", (), None), ("im bored", (), None), ("is it charging", (), None), ("what time is it", (), None),
         ("did the tests pass?", (), None), ("am i working too late again", (), None), ("who are you", (), None), ("is anything being watched rn", (), None),
         ("nah dont worry about it", YO, None), ("lol ok", YO, None), ("should i close firefox", (), None), ("whats the latest ai news", (), None),
         ("yeah watch that one", YO, "watch_session"), ("ping me when claude finishes", (), "watch_session"), ("ping me once the kaggle run someone/train-v2 ends", (), "watch_kaggle"),
         ("keep tabs on ~/Downloads for me", (), "watch_folder"), ("start an agent in ~/site to add a dark theme", (), "run"),
         ("watch claude", (), "watch_session"), ("watch spotify", (), "watch_app"), ("ping me if firefox closes", (), "watch_app"),
         ("what all programs are running", (), "programs"), ("show me all the running apps", (), "programs"), ("check for inconsistencies", (), "check"),
         ("is there anything weird running on my laptop", (), "check"), ("keep watching my laptop for weird stuff", (), "watch_laptop"),
         ("is spotify open", (), None), ("is steam running", (), None)]

if __name__ == "__main__":
    server = brain.serve(); wrong = 0; times = []
    try:
        for msg, hist, want in CASES + FRESH:
            while duet_guard.laptop()[0] > 80: time.sleep(1)          # let the laptop cool; not counted in the time
            t = time.time(); say, act = brain.chat(msg, SNAP, hist); times.append(time.time() - t); got = act and act["do"]; wrong += got != want
            if len(times) == len(CASES): print(f"--- {wrong} wrong of the {len(CASES)} tuned on; fresh ones below")
            print(f"{times[-1]:5.1f}s {'ok   ' if got == want else 'WRONG'} {msg!r} -> {say!r} {act}", flush=True)
    finally:
        if server: server.terminate()
    print(f"{wrong} of {len(CASES + FRESH)} wrong actions; median {sorted(times)[len(times) // 2]:.1f}s, first {times[0]:.1f}s, slowest {max(times):.1f}s")
