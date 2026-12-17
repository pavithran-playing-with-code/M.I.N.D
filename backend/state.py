# State: what M.I.N.D is doing right now, shared with the HUD (the web page).
# The HUD reads it through server.py, and sends typed commands and orb clicks back.
import re
import sys
import time
import types
import threading
import contextvars
from collections import deque

lock = threading.Lock()
status = "starting"           # starting / waiting / listening / thinking / speaking / offline
level = 0.0                   # how loud the mic is right now, 0 to 1 (makes the orb react)
messages = deque(maxlen=100)  # the chat log
next_id = 0
typed = deque()               # commands typed in the HUD, waiting to be handled
heard = deque()               # things you said while M.I.N.D was talking, waiting to be handled
clicked = threading.Event()   # the orb was clicked
location = None               # {"lat", "lon", "name"} from the HUD (your browser's location)
muted = False                 # "offline": mic off (double-tap the core to switch)
live = False                  # a M.I.N.D Live talk is on (live_brain.py): the old ears wait
tone = ""                     # how your last words sounded, e.g. "louder and faster than usual"
# state.last_user_text = what you last asked: sending, deleting, risky clicks... only happen when YOUR OWN words
# say so. Each talk has its OWN copy (the laptop talk, a phone message, the backup brain): it used to be one shared
# value, so "send it" on the phone could have let a laptop talk send something too. Use it like a normal variable.
# Anywhere outside a talk (a new thread, a button) it is empty, so a risky action there is refused, not allowed.
_your_words = contextvars.ContextVar("last_user_text", default="")
class _State(types.ModuleType):
    @property
    def last_user_text(self):
        return _your_words.get()
    @last_user_text.setter
    def last_user_text(self, words):
        _your_words.set(words or "")
sys.modules[__name__].__class__ = _State
ears_heard = ""               # what the wake-up ears heard you say to M.I.N.D, and when
ears_heard_at = 0.0
learn_voice = False           # "learn my voice" was asked: main.py runs it after the reply
alerts = deque()              # things M.I.N.D wants to say by itself (low battery, rain...)
showcase = None               # pictures/info shown on the HUD (showcase.py)
screen_view = None            # Jarvis mode: {"id", "name"} or {"id", "close"}: show that window live in the HUD
screen_result = {}            # ...and the HUD's answer: {"id", "shown", "open"}
offer = None                  # a fix with Copy / Replace buttons on the floating reactor (writing.py)
controls_open = 0             # goes up by one for each "open settings": the HUD opens its Controls panel
controls_open_at = 0.0        # ...and when (a HUD that's only just opening still opens the panel if this is fresh)
guide = {"n": 0, "tab": "controls", "find": "", "at": 0.0}  # "Mind, help": the HUD opens the Mind Guide

def set_status(new_status):
    global status
    status = new_status

def set_level(new_level):
    global level
    level = new_level

def readable(text):
    # "(ASK: Want me to do it?)" is a note for the live brain; on screen and on the phone it's just the question
    return re.sub(r"\(ASK: (.*?)\)", r"\1", text or "")

def add_message(who, text):
    # who: "you", "mind" or "tool". Returns the message's id (so it can grow while M.I.N.D is speaking it)
    global next_id
    text = readable(text)
    with lock:
        next_id += 1
        messages.append({"id": next_id, "who": who, "text": text,
                         "time": time.strftime("%I:%M %p")})
        return next_id

edits = 0  # how many times a message's text changed (the HUD sees it in the stamp)
read_now = 0.0  # when a tapped announcement was turned into text to read (the reactor keeps it up longer)

def update_message(message_id, text):
    # M.I.N.D's reply grows word by word as it speaks, so the text and the voice go together
    global edits
    with lock:
        for m in reversed(messages):
            if m["id"] == message_id:
                m["text"] = readable(text)
                edits += 1
                return

def remove_message(message_id):
    # A turn that turned out not to be for M.I.N.D (family talk, TV): its started reply goes away
    global edits
    with lock:
        for m in list(messages):
            if m["id"] == message_id:
                messages.remove(m)
                edits += 1
                return

def notes_version():
    try:
        import notes
        return notes.version["v"]
    except Exception:
        return 0

def snapshot():
    import settings
    import workspace
    with lock:
        return {"status": status, "level": round(level, 3), "messages": list(messages), "muted": muted,
                "showcase": showcase, "workspace": workspace.data, "screen_view": screen_view,
                "look": settings.look(), "controls_open": controls_open,
                "controls_fresh": time.time() - controls_open_at < 20,
                "guide": dict(guide, fresh=time.time() - guide["at"] < 20), "notes_v": notes_version()}

def pulse():
    # The tiny version, asked a few times a second: the status, the mic level, and a stamp that
    # changes whenever anything in snapshot() did (only then the HUD asks for all of it)
    import settings
    import workspace
    with lock:
        last = messages[-1]["id"] if messages else 0
    shown = (showcase or {}).get("id"), (showcase or {}).get("page"), id(showcase)
    stamp = f"{last}|{len(messages)}|{edits}|{workspace.data['v']}|{shown}|{(screen_view or {}).get('id')}|{controls_open}|{guide['n']}|{notes_version()}|{muted}|{settings.look()}"
    return {"status": status, "level": round(level, 3), "muted": muted, "stamp": stamp, "build": hud_build()}

def hud_build():
    # When the HUD page was built last: an open HUD reloads itself when this changes
    import os
    try:
        return int(os.path.getmtime(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "dist", "index.html")))
    except OSError:
        return 0

# ---------- From the HUD ----------
def type_command(text):
    typed.append(text)

def has_typed():
    return bool(typed)

def take_typed():
    return typed.popleft() if typed else None

def has_input():
    # Is anything (typed or said over M.I.N.D) waiting to be handled?
    return bool(typed or heard)

def take_heard():
    return heard.popleft() if heard else None

def click():
    clicked.set()

def take_click():
    # True once per click
    if clicked.is_set():
        clicked.clear()
        return True
    return False
