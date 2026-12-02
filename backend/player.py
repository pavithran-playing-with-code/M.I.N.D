# Plays a sound file (mp3 / wav) on Linux and Mac, where Windows' built-in player isn't there.
# The file is read with PyAV (already installed for hearing) and sent to the speakers with PyAudio
# (already installed for the mic), so nothing new has to be installed. Used by voice.py for the old voice
# and the fixed lines ("Mind online."). On Windows voice.py keeps using Windows' own player.
import threading
import time

RATE = 24000   # what the speakers are opened at (voices are 24 kHz)
PIECE = 2400   # 0.1 s of sound at a time, so stop / pause act at once

now = {"thread": None, "stop": False, "paused": False, "position": 0, "end": 0, "playing": False}


class Speakers:
    # Where the sound goes. Linux: `paplay` (the sound system's own player, a separate small program), because
    # sending sound through PyAudio while the mic is being read through it made both wait on each other
    # forever (Mind froze right after "Mind online"). Elsewhere (Mac): PyAudio.
    def __init__(self):
        import shutil
        import subprocess
        self.tool = self.stream = None
        if shutil.which("paplay"):
            self.tool = subprocess.Popen(["paplay", "--raw", f"--rate={RATE}", "--format=s16le", "--channels=1",
                                          "--latency-msec=60", "--client-name=mind-voice"],
                                         stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        else:
            import pyaudio
            import ears
            self.stream = ears.mic.open(format=pyaudio.paInt16, channels=1, rate=RATE, output=True)

    def write(self, piece):
        if self.tool:
            self.tool.stdin.write(piece)
            self.tool.stdin.flush()
        else:
            self.stream.write(piece)

    def close(self, at_once):
        try:
            if self.tool:
                if at_once:
                    self.tool.kill()  # (stopped: cut the sound now)
                else:
                    self.tool.stdin.close()  # (finished: let the last bit play out)
            else:
                self.stream.stop_stream()
                self.stream.close()
        except Exception:
            pass


def run(path, me):
    import av
    out = None
    try:
        out = Speakers()
        sound = av.open(path)
        to_speakers = av.AudioResampler(format="s16", layout="mono", rate=RATE)
        started = time.time()
        waited = 0.0  # time spent paused
        for frame in sound.decode(audio=0):
            for part in to_speakers.resample(frame):
                data = part.to_ndarray().tobytes()
                for start in range(0, len(data), PIECE * 2):
                    while now["paused"] and not now["stop"] and now["thread"] is me:
                        time.sleep(0.05)
                        waited += 0.05
                    if now["stop"] or now["thread"] is not me or now["position"] >= now["end"]:
                        return
                    piece = data[start:start + PIECE * 2]
                    out.write(piece)
                    now["position"] += len(piece) / 2 / RATE * 1000
                    # Never more than 0.15 s ahead of real time (so stop / pause act at once, and "is it
                    # still playing?" is true while you can still hear it)
                    ahead = now["position"] / 1000 - (time.time() - started - waited) - 0.15
                    if ahead > 0:
                        time.sleep(ahead)
        sound.close()
        time.sleep(0.15)
    except Exception as problem:
        print(f"(Couldn't play its voice: {str(problem)[:80]})")  # e.g. no speakers: Mind carries on in text
    finally:
        mine = now["thread"] is me
        if mine:
            now["playing"] = False
        if out:
            out.close(at_once=not mine or now["stop"])


def play(path, end_ms):
    stop()
    me = threading.Thread(target=lambda: run(path, me), daemon=True)
    now.update(thread=me, stop=False, paused=False, position=0, end=end_ms, playing=True)
    me.start()


def playing():
    return now["playing"] and now["position"] < now["end"]


def stop():
    now["stop"] = True
    now["playing"] = False
    now["thread"] = None


def pause():
    now["paused"] = True


def resume():
    now["paused"] = False
