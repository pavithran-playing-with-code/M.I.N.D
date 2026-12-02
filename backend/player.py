# Plays a sound file (mp3 / wav) on Linux and Mac, where Windows' built-in player isn't there.
# The file is read with PyAV (already installed for hearing) and sent to the speakers with PyAudio
# (already installed for the mic), so nothing new has to be installed. Used by voice.py for the old voice
# and the fixed lines ("Mind online."). On Windows voice.py keeps using Windows' own player.
import threading
import time

RATE = 24000   # what the speakers are opened at (voices are 24 kHz)
PIECE = 2400   # 0.1 s of sound at a time, so stop / pause act at once

now = {"thread": None, "stop": False, "paused": False, "position": 0, "end": 0, "playing": False}


def run(path, me):
    import av
    import pyaudio
    import ears
    out = None
    try:
        out = ears.mic.open(format=pyaudio.paInt16, channels=1, rate=RATE, output=True)
        sound = av.open(path)
        to_speakers = av.AudioResampler(format="s16", layout="mono", rate=RATE)
        for frame in sound.decode(audio=0):
            for part in to_speakers.resample(frame):
                data = part.to_ndarray().tobytes()
                for start in range(0, len(data), PIECE * 2):
                    while now["paused"] and not now["stop"] and now["thread"] is me:
                        time.sleep(0.05)
                    if now["stop"] or now["thread"] is not me or now["position"] >= now["end"]:
                        return
                    piece = data[start:start + PIECE * 2]
                    out.write(piece)
                    now["position"] += len(piece) / 2 / RATE * 1000
        sound.close()
    except Exception as problem:
        print(f"(Couldn't play its voice: {str(problem)[:80]})")  # e.g. no speakers: Mind carries on in text
    finally:
        if now["thread"] is me:
            now["playing"] = False
        if out:
            try:
                out.stop_stream()
                out.close()
            except Exception:
                pass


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
