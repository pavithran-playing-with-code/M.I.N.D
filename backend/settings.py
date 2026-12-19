# Settings: everything you can change in the HUD's Controls panel (or by voice, the change_setting tool).
# Each entry is one real switch: the code that it controls asks settings.on("...") or reads profile.json.
import time
import difflib
import state
import workspace
from memory import profile, save_profile

OFF_WORDS = ("off", "no", "false", "0", "disabled", "hide", "hidden")

def toggle(key, label, default=True, hint=""):
    return {"key": key, "label": label, "kind": "toggle", "default": default, "hint": hint}

def choice(key, label, default, options, hint=""):
    # options: [(saved value, what the panel shows)]
    return {"key": key, "label": label, "kind": "choice", "default": default, "hint": hint,
            "options": [{"value": v, "label": l} for v, l in options]}

def words(key, label, hint=""):
    return {"key": key, "label": label, "kind": "text", "default": "", "hint": hint}

def amount(key, label, default, low, high, hint=""):
    return {"key": key, "label": label, "kind": "number", "default": default, "low": low, "high": high, "hint": hint}

GROUPS = [
    ("Widgets", [
        toggle("hud_info", "All info cards"),
        toggle("card_weather", "Weather"),
        toggle("card_internet", "Internet"),
        toggle("card_laptop", "Laptop"),
        toggle("card_limits", "Free limits"),
        toggle("hud_chat", "Conversation"),
        toggle("show_clock", "Local clock"),
        toggle("show_brand", "M.I.N.D logo"),
        toggle("show_windows", "Windows strip", hint="Jarvis mode: everything that's open"),
    ]),
    ("Look", [
        choice("theme", "Colour", "cyan", [("cyan", "Arc cyan"), ("gold", "Iron gold"), ("green", "Matrix green"),
                                          ("violet", "Violet"), ("white", "Ice white")]),
        choice("text_size", "Text size", "normal", [("small", "Small"), ("normal", "Normal"), ("large", "Large")]),
        toggle("aura", "Light orbits around the core"),
        toggle("motion", "Animations", hint="Off = spinning rings stop, easier on the laptop"),
        toggle("clock_24", "24-hour clock", default=False),
        toggle("clock_seconds", "Seconds on the clock"),
        choice("grid_size", "Grid squares", "16", [("8", "Tiny"), ("16", "Small"), ("24", "Medium"), ("40", "Big")], hint="Widgets snap to these when you drag them"),
        toggle("show_grid", "Show the grid", hint="It always lights up while you drag"),
    ]),
    ("Floating reactor", [
        toggle("floating", "Show the reactor"),
        toggle("reactor_hide", "Hide it while the HUD is in front", default=False),
        amount("reactor_size", "Size", 100, 50, 200, hint="Percent. Or scroll the mouse wheel over the reactor"),
        toggle("reactor_controls", "Quick controls when the mouse rests on it", hint="Volume, brightness and mic sliders"),
        choice("reactor_controls_delay", "Show them after", "0.25", [("0.25", "A moment"), ("0.6", "Half a second"), ("1.2", "A second")]),
        toggle("reactor_controls_brightness", "Brightness slider in them"),
        toggle("reactor_controls_mic", "Mic button in them"),
        toggle("reactor_controls_voice", "Mind's voice slider in them", hint="Only Mind's own voice, not the music"),
        toggle("reactor_controls_apps", "Each app's own volume in them", hint="A slider per app that's playing: Chrome, Spotify, a game..."),
        toggle("reactor_controls_health", "Laptop health in them", hint="Processor, memory and internet in use, live"),
        toggle("reactor_controls_replies", "My last 3 replies in them", hint="What Mind said last, to read again"),
    ]),
    ("Listening", [
        toggle("mic", "Microphone", hint="Off = offline, same as double-tapping the core"),
        toggle("call_quiet", "Quiet during laptop calls", hint="No listening or talking while an app uses the mic for a call"),
        toggle("duck_music", "Turn music down when I say Mind"),
        toggle("voice_lock", "Wake only for my voice", hint="Other people saying Mind are ignored"),
        toggle("talk_voice_check", "In a talk, answer only my voice", hint="Room talk and TV stay unanswered"),
        choice("patience", "Wait after I stop talking", "900", [("600", "Short"), ("900", "Normal"), ("1500", "Long")],
               hint="Longer = it cuts you off less, but answers later"),
        choice("talk_seconds", "Keep listening after a reply", "10",  # (25 s picked up room talk as follow-ups)
               [("10", "10 s"), ("25", "25 s"), ("45", "45 s"), ("90", "90 s")], hint="No need to say Mind during this time"),
        words("wake_word", "Extra wake phrase", hint="Two words or more. Hey Mind always works"),
    ]),
    ("Voice and brain", [
        amount("voice_volume", "Mind's voice volume", 100, 0, 100,
               hint="Only Mind's own voice. Music and other apps stay as loud as they are"),
        choice("live_voice", "Live voice", "Charon", [("Charon", "Charon (deep)"), ("Puck", "Puck (lively)"),
                                                      ("Fenrir", "Fenrir (strong)"), ("Orus", "Orus (firm)"),
                                                      ("Kore", "Kore (female)"), ("Aoede", "Aoede (female)")]),
        toggle("live", "Live brain", hint="Off = the slower backup brain does everything"),
        choice("language", "Language", "english", [("english", "English"), ("tamil", "Tamil")],
               hint="English = English even when you speak Tamil; it speaks Tamil only when you ask"),
        # What you SPEAK is a different thing from what it REPLIES in (he speaks Tamil and wants English
        # back). M.I.N.D stays quiet when it hears a language you don't speak, so this list decides who it
        # thinks is the room talking. Getting it wrong on a friend's laptop muted every ask they made.
        words("speaks", "Languages I speak",
              hint="Comma separated. English is always included. It ignores talk in any other language"),
    ]),
    ("Things it tells me", [
        choice("notifications", "App notifications", "full",
               [("full", "Read them out"), ("sender", "Only who it's from"), ("off", "Off")]),
        toggle("watch_prompts", "When an AI finishes my prompt", hint="Claude, ChatGPT, Gemini, Claude Code"),
        toggle("alert_battery", "Low battery"),
        toggle("alert_unplug", "Unplug the charger"),
        toggle("alert_bluetooth", "Bluetooth device battery low", hint="Earbuds, headphones, a mouse: at 20 percent, and again at 10"),
        amount("battery_full_at", "Unplug reminder at (%)", 90, 0, 100, "0 = never remind me"),
        toggle("alert_terminal", "A long terminal command finishes", hint="Builds, installs, deploys (15 s or longer)"),
        toggle("alert_mail", "New important Gmail", hint="Who it's from and the subject"),
        toggle("water_reminder", "Drink water"),
        toggle("alert_break", "Take a break"),
        toggle("wake_hint", "Tell me when I wasn't heard",
               hint="You said something but the word 'Mind' was missed: a line by the reactor, never spoken"),
        toggle("alert_care", "Check on me", hint="Rough patch, lunch, end-of-day 'nice work' (max 3 a day)"),
        toggle("alert_late", "It's getting late"),
        toggle("alert_morning", "Good morning"),
        toggle("alert_rain", "Rain coming"),
        toggle("alert_internet", "Internet down"),
        toggle("alert_wifi", "Weak Wi-Fi"),
        toggle("alert_memory", "Memory full"),
        toggle("alert_cpu", "CPU working too hard"),
        toggle("alert_disk", "Disk almost full"),
        toggle("night_quiet", "Quiet at night (11 PM to 7 AM)", hint="Urgent battery alerts still speak"),
        toggle("auto_update", "Update Mind by itself", hint="When you've been away a few minutes; it tells you after. Off = it only tells you a new version is waiting"),
        toggle("phone_alerts", "Notifications on my phone",
               hint="Off = the phone doesn't buzz for alerts, reminders, mail or 'Claude is done' (they stay in the app's 🔔 list). The laptop guard still gets through"),
        toggle("phone_pairing", "Let a new phone pair (10 minutes)", default=False,
               hint="Closed the rest of the time, so nobody on the internet can even ask for a code"),
        toggle("phone_fingerprint", "Fingerprint to open the phone app",
               hint="Off = the phone's saved key alone is enough (only if your phone can't do fingerprints)"),
        choice("stay_awake", "Laptop stays awake for my phone", "charging",
               [("charging", "While charging"), ("always", "Always"), ("off", "Off")],
               hint="It never falls asleep, so the phone can always reach it. The screen still turns off"),
    ]),
    ("Browser", [
        {"key": "chrome_account", "label": "Open links in this Chrome", "kind": "choice", "default": "", "options": None,
         "hint": "The HUD, songs and every link. Saying another account still works"},
    ]),
    ("About me", [
        words("name", "What it calls me"),
        words("city", "My city", hint="For weather when my location isn't known"),
    ]),
]
EVERY = {s["key"]: s for _, group in GROUPS for s in group}
LOOK = ("aura", "motion", "theme", "text_size", "clock_24", "clock_seconds", "grid_size", "show_grid", "voice_volume",
        "reactor_size", "floating")  # what the HUD itself needs to draw
# Switches that show or hide widgets (their state lives in the layout, workspace.py)
WIDGET_SWITCHES = {"hud_info": workspace.INFO_CARDS, "card_weather": ["weather"], "card_internet": ["internet"], "card_laptop": ["laptop"],
                   "card_limits": ["limits"], "hud_chat": ["chat"], "show_clock": ["clock"], "show_brand": ["brand"], "show_windows": ["windows"]}

def is_on(value):
    return str(value).strip().lower() not in OFF_WORDS

def get(key):
    if key in WIDGET_SWITCHES:
        return any(workspace.mode_of(name) != "hidden" for name in WIDGET_SWITCHES[key])
    if key == "mic":
        return not state.muted
    if key == "phone_pairing":  # (shows off again by itself once its 10 minutes are over)
        import time
        return bool(profile.get(key)) and time.time() < profile.get("phone_pairing_until", 0)
    spec = EVERY[key]
    value = profile.get(key)
    if value in (None, "") and spec["kind"] != "text":
        value = spec["default"]
    if spec["kind"] == "toggle":
        return is_on(value)
    return "" if value is None else str(value) if spec["kind"] != "number" else value

def on(key):
    return bool(get(key))

def options_for(spec):
    if spec["key"] != "chrome_account":
        return spec.get("options")
    import pc
    found = [{"value": folder, "label": f"{name} ({email})" if email else name} for folder, name, email in pc.chrome_profiles()]
    return [{"value": "", "label": "The Chrome I used last"}] + sorted(found, key=lambda o: o["label"].lower())

def panel():
    # What the Controls panel shows
    groups = []
    for title, group in GROUPS:
        items = [{**{k: v for k, v in s.items() if k != "default"}, "options": options_for(s), "value": get(s["key"])}
                 for s in group]
        groups.append({"title": title, "items": items})
    return groups

def look():
    return {key: get(key) for key in LOOK}

def change(key, value):
    # Saves one setting and makes it take effect now. Returns (worked?, what happened).
    spec = EVERY.get(key)
    if not spec:
        return False, f"There's no setting called {key}."
    if spec["kind"] == "toggle":
        value = is_on(value)
    elif spec["kind"] == "choice":
        allowed = [o["value"] for o in options_for(spec)]
        said = str(value).strip().lower()
        for o in options_for(spec):
            if said in (o["value"].lower(), o["label"].lower()) or (said and said in o["label"].lower()):
                value = o["value"]
                break
        if value not in allowed:
            return False, f"{spec['label']} can't be {value}."
    elif spec["kind"] == "number":
        try:
            value = int(float(value))
        except (TypeError, ValueError):
            return False, f"{spec['label']} needs a number."
        if not spec["low"] <= value <= spec["high"]:
            return False, f"{spec['label']} must be between {spec['low']} and {spec['high']}."
    else:
        value = str(value).strip()
        if not value:
            return False, f"{spec['label']} can't be empty."
    refused = apply(key, value)
    if refused:
        return False, refused
    save_profile()
    return True, f"{spec['label']}: {describe(spec, value)}."

def describe(spec, value):
    if spec["kind"] == "toggle":
        return "on" if value else "off"
    for o in options_for(spec) or []:
        if o["value"] == value:
            return o["label"]
    return str(value)

def apply(key, value):
    # The settings that need more than saving. Returns a message if it was refused.
    if key in WIDGET_SWITCHES:
        workspace.set_mode(WIDGET_SWITCHES[key], "open" if value else "hidden")
    elif key == "mic":
        set_mic(value)
    elif key == "floating":
        import floating
        floating.window_tool("show" if value else "hide")
    elif key == "reactor_size":
        import floating
        floating.set_size(value)
    elif key == "voice_volume":
        profile[key] = value
        import audio
        import threading
        threading.Thread(target=audio.set_voice_volume, args=(value,), daemon=True).start()  # (now, not at the next check)
    elif key == "phone_pairing":
        import time
        profile[key] = value
        profile["phone_pairing_until"] = time.time() + 600 if value else 0  # (it closes by itself after 10 minutes)
    elif key == "wake_word" and len(value.split()) < 2:
        return "A wake phrase needs at least two words, or it wakes up by accident."
    elif key == "speaks":
        # A typo ("Spainish") would silently mute that language, so say which words weren't understood
        import languages
        import re as _re
        said = [w.strip() for w in _re.split(r"[,/]|\band\b", value) if w.strip()]
        known = {k for k in languages.LANGUAGES} | {a["name"].lower() for a in languages.LANGUAGES.values()}
        unknown = [w for w in said if w.lower() not in known]
        if unknown:
            return (f"I don't know {', '.join(unknown)}. I know: " + ", ".join(languages.known_names()))
        profile[key] = value
        languages._cache.clear()   # the next thing heard is judged by the new list, not the old one
    else:
        profile[key] = value
    return None

def set_mic(on_now):
    # Mic on/off. Going offline also ends a Live talk: its mic is separate, and it used to keep listening.
    state.muted = not on_now
    if state.muted:
        import live_brain
        live_brain.stop_talk()

def alert_on(key):
    # alerts.py's alert names ("battery_15", "wifi_weak", "battery_full") -> their switch here
    if key == "battery_full":
        return on("alert_unplug")
    setting = "alert_" + key.split("_")[0]
    return on(setting) if setting in EVERY else True

def names():
    return [key for key in EVERY]

def find(name):
    # A setting from what was said ("the weather card", "dark mode"): its key, label, or something close
    said = name.strip().lower().replace(" ", "_")
    if said in EVERY:
        return said
    labels = {s["label"].lower(): key for key, s in EVERY.items()}
    close = difflib.get_close_matches(name.strip().lower(), labels, n=1, cutoff=0.6)
    return labels[close[0]] if close else None

def change_setting(name, value=""):
    # Tool: "Mind, hide the weather card", "turn off water reminders", "make it gold", "open settings"
    if name.strip().lower() in ("open", "controls", "settings", "panel"):
        open_panel()
        return "Controls panel opened on the HUD."
    key = find(name)
    if not key:
        return f"No setting called {name}. They are: " + ", ".join(names())
    return change(key, value)[1]

def open_panel():
    import hud
    state.controls_open += 1
    state.controls_open_at = time.time()
    hud.open_hud()
