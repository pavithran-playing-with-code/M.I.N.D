# Memory: everything M.I.N.D knows about you lives in profile.json, not in code.
# Keys: name, real_name, city, wake_word, facts, corrections, voice, language... (and many settings)
import os
import json
import time
import threading
from dotenv import load_dotenv

BASE_DIR = os.path.dirname(os.path.abspath(__file__))  # the backend folder
PROFILE_FILE = os.path.join(BASE_DIR, "profile.json")
BACKUP_FILE = PROFILE_FILE + ".bak"  # the last good copy (git-ignored)
ENV_FILE = os.path.join(BASE_DIR, ".env")
if not os.path.exists(ENV_FILE) and os.path.exists(ENV_FILE + ".example"):
    import shutil
    shutil.copy(ENV_FILE + ".example", ENV_FILE)  # first run: the keys file to fill in (the setup does it)
load_dotenv(ENV_FILE)  # loads the API keys (Groq, Gemini)
for _name in ("GROQ_API_KEY", "GEMINI_API_KEY"):
    os.environ.setdefault(_name, "")  # (a missing key must not crash the start: the setup asks for it)

def load_profile():
    # profile.json, or if it's damaged, the last good copy (a damaged file used to load as empty, and the next
    # save would have wiped every setting)
    for path in (PROFILE_FILE, BACKUP_FILE):
        try:
            with open(path, "r", encoding="utf-8") as f:
                loaded = json.load(f)
            if path == BACKUP_FILE:
                print("(profile.json was damaged: using the last good copy)")
            return loaded
        except FileNotFoundError:
            continue
        except Exception as e:
            print(f"Couldn't read {os.path.basename(path)}:", str(e)[:80])
    return {}

saving = threading.Lock()

def safe_write(path, text):
    # Saving without ever leaving a half-written file: write a copy, then swap it in. Windows sometimes holds a
    # file for a moment (a reader, antivirus): try again a few times ("Couldn't save the HUD layout" once).
    with saving:
        temp = f"{path}.{threading.get_ident()}.part"
        with open(temp, "w", encoding="utf-8") as f:
            f.write(text)
        for attempt in range(12):  # (up to ~2.5 s)
            try:
                os.replace(temp, path)
                return
            except PermissionError:
                time.sleep(0.03 * (attempt + 1))
        # Still held open by someone: write straight into it (never lose the save, never crash)
        os.remove(temp)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        print(f"({os.path.basename(path)} was busy, saved it directly)")

def save_profile():
    text = json.dumps(profile, indent=2)
    safe_write(PROFILE_FILE, text)
    safe_write(BACKUP_FILE, text)  # (a second good copy, in case the first is ever damaged)

profile = load_profile()

def call_me():
    # What M.I.N.D calls its owner ("Sir", "Boss", their name): set in the first-run setup / Controls
    return profile.get("name") or "Sir"

def tamil_mode():
    # True when the user asked M.I.N.D to talk in Tamil ("language" in profile.json)
    return profile.get("language", "english") == "tamil"

# Words that say nothing about WHICH song it is, so they are left out of the names below
PLAIN_SONG_WORDS = {"song", "songs", "music", "mix", "tamil", "melody", "good", "upbeat", "some", "a", "the", "video"}

def song_names():
    # The names in the songs you played, newest first, without plain words
    # ("good Tamil melody song" adds nothing; "Rathinamo" is the word Whisper needs).
    # It lives here, not in ears.py, because it only reads profile.json: asking for it must never
    # load the wake-word model (418 MB) or open the microphone.
    names = []
    for song in reversed(profile.get("songs", [])):
        name = " ".join(w for w in song.split() if w.lower() not in PLAIN_SONG_WORDS)
        if name and name.lower() not in (n.lower() for n in names):
            names.append(name)
    return names[:8]
