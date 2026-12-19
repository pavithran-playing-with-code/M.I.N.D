# Sound on Linux: the same jobs as audio_windows.py (main volume, which apps make sound, turning music down
# while you talk, which apps hold the mic), done with `pactl`: the command that comes with PulseAudio and
# PipeWire, which nearly every Linux desktop has. No pactl = every answer is "nothing", never a crash.
import re
import subprocess

import live_window

SINK = "@DEFAULT_SINK@"  # (the speakers / headphones in use)


def pactl(*words):
    try:
        done = subprocess.run(["pactl", *words], capture_output=True, text=True, timeout=4)
        return done.stdout if done.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        return ""  # (pactl isn't installed, or the sound system isn't running)


def streams(kind="sink-inputs"):
    # Every app's sound stream: [{id, name, corked (paused), volume (0-100), mind}]
    # kind "sink-inputs" = apps playing sound; "source-outputs" = apps listening to the mic
    found = []
    for block in re.split(r"\n(?=(?:Sink Input|Source Output) #)", pactl("list", kind)):
        number = re.match(r"(?:Sink Input|Source Output) #(\d+)", block.strip())
        if not number:
            continue
        name = re.search(r'application\.process\.binary = "([^"]*)"', block) or re.search(r'application\.name = "([^"]*)"', block)
        pid = re.search(r'application\.process\.id = "(\d+)"', block)
        volume = re.search(r"Volume:.*?(\d+)%", block)
        found.append({"id": number.group(1), "name": (name.group(1) if name else "").lower(),
                      "corked": bool(re.search(r"Corked: yes", block)),
                      "volume": int(volume.group(1)) if volume else 100,
                      "mind": is_mind(pid.group(1) if pid else "")})
    return found


def is_mind(pid):
    # Mind's own sound (its Python, its voice player and its hidden Live browser) never counts as music or
    # as a call. The browser's sound comes from one of its helper programs, which doesn't carry the settings
    # folder in its own command line, so the programs that started it are looked at too.
    import psutil
    try:
        process = psutil.Process(int(pid))
        for step in range(6):
            line = " ".join(process.cmdline())
            # Its own Python or voice player; or, for it and the programs that started it, the Live browser.
            # (NOT "started by Mind's Python": Mind also starts the browser a song plays in.)
            if step == 0 and ("python" in line.split(" ")[0] or "--client-name=mind-voice" in line):
                return True
            if live_window.is_ours(line):
                return True
            process = process.parent()
            if process is None or process.pid <= 1:
                break
    except (psutil.Error, ValueError):
        pass
    return False


def sessions():
    # Same shape as on Windows: (the stream, its id, app name, making sound now?)
    return [(s, s["id"], "mind-live" if s["mind"] else s["name"], not s["corked"]) for s in streams()]


def mic_apps():
    # Names of apps that have the microphone open right now (not Mind itself)
    return {s["name"] for s in streams("source-outputs") if s["name"] and not s["mind"] and not s["corked"]}


def playing_apps():
    return {name for _, _, name, sounding in sessions() if sounding and name}


BROWSERS = ("chrome", "chromium", "brave", "firefox", "msedge", "vivaldi", "opera")


def chrome_playing():
    return any(name.startswith(BROWSERS) for name in playing_apps())


NOT_MUSIC = ("python", "mind-live", "speech-dispatcher")  # Mind's own voices, and the screen reader's voice


def is_music(name):
    return bool(name) and not name.startswith(NOT_MUSIC)


def music_playing():
    # Is any other app (YouTube in the browser, Spotify...) making sound?
    return any(is_music(name) for name in playing_apps())


# ---------- Turning the music down while you talk to Mind ----------
DUCK_TO = 0.25         # other apps play at 25 % of their volume while you talk
DUCK_MAX_SECONDS = 60  # safety: never stays turned down longer than this
ducked = {}            # stream id -> its volume before
duck_timer = None


def duck():
    global duck_timer
    import settings
    if not settings.on("duck_music"):
        return
    for stream, key, name, sounding in sessions():
        if sounding and key not in ducked and is_music(name):
            ducked[key] = stream["volume"]
            pactl("set-sink-input-volume", key, f"{max(1, round(stream['volume'] * DUCK_TO))}%")
    if ducked and not duck_timer:
        import threading
        duck_timer = threading.Timer(DUCK_MAX_SECONDS, unduck)
        duck_timer.daemon = True
        duck_timer.start()


def unduck():
    # Puts the music back to how loud it was
    global duck_timer
    if duck_timer:
        duck_timer.cancel()
        duck_timer = None
    for key, volume in list(ducked.items()):
        pactl("set-sink-input-volume", key, f"{volume}%")
    ducked.clear()


# ---------- The main volume ----------
def get_volume():
    # (percent 0-100, muted?)
    said = re.search(r"(\d+)%", pactl("get-sink-volume", SINK))
    if not said:
        raise OSError("the sound system didn't answer (is pactl installed?)")
    return int(said.group(1)), "yes" in pactl("get-sink-mute", SINK).lower()


def set_volume(percent=None, mute=None):
    if percent is not None:
        pactl("set-sink-volume", SINK, f"{max(0, min(100, round(percent)))}%")
        if percent > 0:
            pactl("set-sink-mute", SINK, "0")  # (moving the slider up unmutes)
    if mute is not None:
        pactl("set-sink-mute", SINK, "1" if mute else "0")


class NoMeter:
    # Windows can say how loud the speakers are playing right now; here it's always "quiet"
    # (only the reactor's dancing bars use it)
    def GetPeakValue(self):
        return 0.0


def peak_meter():
    return NoMeter()

def app_volumes(keep=()):
    return []  # (the reactor's hover card isn't on Linux yet)

def shown_name(name):
    plain = str(name).removesuffix(".exe")
    return plain[:1].upper() + plain[1:]

def set_app_volume(name, percent):
    return 0

def set_voice_volume(percent):
    # How loud Mind's OWN voice is (its Live browser, and its own player), not the music
    done = 0
    for stream, key, name, sounding in sessions():
        if stream["mind"]:
            pactl("set-sink-input-volume", key, f"{max(0, min(100, int(percent)))}%")
            done += 1
    return done

def keep_voice_volume():
    # The chosen level is put on Mind's own sound again every 1.5 s (looking costs ~0.01 s): a sound session only
    # exists once that program has made a sound, the Live browser can be reopened, and the system remembers an
    # old level for a session that comes back.
    import time
    from memory import profile
    while True:
        try:
            set_voice_volume(int(profile.get("voice_volume", 100)))
        except Exception as e:
            print("Mind's voice volume keeper:", e)
        time.sleep(1.5)

def media_state():
    # Which app is playing / paused: not read on Linux yet (the reactor's hover card is Windows only so far)
    return {}

def play_pause_app(name):
    return False
