# Ears: wake word (Vosk, offline) and speech to text
# (Groq's free Whisper in the cloud: fast and accurate; local Whisper as a backup when offline).
import everywhere
import os
import subprocess
import tempfile
import queue
import shutil
import threading
os.environ["HF_HUB_DISABLE_SYMLINKS_WARNING"] = "1"

import io
import re
import json
import time
import wave
from collections import deque
import av
import numpy as np
from concurrent.futures import ThreadPoolExecutor, wait, FIRST_COMPLETED
import pyaudio
from groq import Groq, RateLimitError
from vosk import Model, KaldiRecognizer, SetLogLevel
from memory import profile, save_profile, tamil_mode
import state
import limits

DEFAULT_WAKE_WORD = "hey mind"
RATE = 16000   # sound samples per second
CHUNK = 4000   # a quarter second of sound (for Vosk)
STEP = 1600    # a tenth of a second of sound (for recording you)

# Recording settings (in seconds)
# People pause between sentences, so a short pause doesn't end your turn. After PAUSE, M.I.N.D
# already starts turning your words into text (so short commands stay fast), but it only answers
# once you've been quiet for DONE_PAUSE (or MORE_PAUSE if you stopped on "and", "then", "to"...).
# Start talking again and it throws that early guess away and keeps listening.
PAUSE = 0.6          # a pause this long: start working out what you said
DONE_PAUSE = 1.0     # this much quiet after a finished sentence = your turn is over
MORE_PAUSE = 2.0     # ...after an unfinished one ("open dai and", "remind me to")
MIN_SPEECH = 0.3     # shorter sounds are clicks/noise, not speech
START_TIMEOUT = 8    # give up if you don't start talking
MAX_LENGTH = 45      # longest turn (several sentences)
MUSIC_LENGTH = 8     # ...while music plays (it never goes quiet, so the end of a turn is harder to hear)
WAKE_LENGTH = 15     # ...after "Mind" (an ask to Mind is short; with people talking around it never went quiet)
PEEK_FIRST = 3.0     # still talking this long after "Mind": start peeking at the words so far...
PEEK_EVERY = 1.4     # ...and again this often, to notice the ask is already over (see ask_is_over)
MOST_PEEKS = 3       # ...but no more than this in one turn: every peek costs a cloud request, and a
                     # long room-talk recording used to send one every 1.4 s for up to 15 seconds

# ("Mind" the ways Whisper writes it: mind, Mind, M.I.N.D)
MIND_SAID = re.compile(r"\b(?:m\.?i\.?n\.?d|mynd|maind)\b\.?[\s,.!?-]*|மை(?:ண்|ன்)(?:ட்|டு)?[\s,.!?-]*", re.I)
GOES_ON = re.compile(r"^\W*(and|then|also|plus|after that|next|அப்புறம்)\b", re.I)

def ask_is_over(text, seconds):
    # Looking at the words so far WHILE sound still comes in (people talking around you, so it never goes quiet).
    # "over": the ask after "Mind" is a finished sentence and other talk follows it ("Mind, are you there? So this
    #   is how it..."): answer now. It once showed LISTENING for 34 s while the owner waited beside a friend.
    # "not for me": several seconds of talk and no "Mind" in it at all (a false wake-up): stop recording.
    # None: keep listening (still mid-sentence, or it goes on with "and ...").
    said = MIND_SAID.search(text or "")
    if not said:
        return "not for me" if seconds >= 8 and len((text or "").split()) >= 6 else None
    after = text[said.end():]
    end = re.search(r"[.?!](?:\s+|$)", after)
    if not end or len(after[:end.start()].split()) < 2:
        return None
    rest = after[end.end():]
    if len(rest.split()) >= 2 and not GOES_ON.match(rest):
        return "over"
    return None

# Last words that mean you're not finished yet (English and Tamil)
UNFINISHED_WORDS = {"and", "then", "so", "because", "but", "or", "also", "plus", "the", "a", "an", "to",
                    "with", "for", "of", "in", "on", "at", "my", "your", "like", "um", "uh", "which", "too",
                    "that", "if", "when", "after", "before", "and then", "அப்புறம்", "அப்றம்", "அப்போ",
                    "ஆனா", "அதோட", "மற்றும்"}

# Cloud hearing models, tried in order (both free on Groq)
CLOUD_MODELS = ["whisper-large-v3", "whisper-large-v3-turbo"]
cloud = Groq(api_key=os.getenv("GROQ_API_KEY", ""), max_retries=0, timeout=8)  # give up on a stuck request after 8s
listeners = ThreadPoolExecutor(max_workers=4)  # hearing requests run side by side (a second model if the first is slow, early guesses)

# Whisper sometimes "hears" these in plain noise
GHOST_PHRASES = {"thank you", "thanks for watching", "thank you for watching", "you", "bye"}

print("Loading wake word model...")
SetLogLevel(-1)  # hide Vosk's technical logs
def load_wake_model():
    # Downloads a small ~40MB model the first time (the installer already fetched it); shaky internet: try again
    for attempt in range(3):
        try:
            return Model(lang="en-us")
        except Exception as e:
            print("Couldn't load the wake word model, trying again:", e)
            time.sleep(5)
    return Model(lang="en-us")
vosk_model = load_wake_model()
mic = pyaudio.PyAudio()
speech_threshold = 60  # how loud speech must be; set by calibrate()
noise_level = 20       # the room's background noise; set by calibrate()

# Put the wake word in profile.json so you can change it there. Only written when it's really
# missing: just importing ears used to save the whole profile, so a script that set something in
# memory and then imported ears wrote it to his real settings (it left M.I.N.D speaking Tamil).
if "wake_word" not in profile:
    profile["wake_word"] = DEFAULT_WAKE_WORD
    save_profile()

class SilentMic:
    # Stands in when there's no microphone (a desktop PC without one, a server): it "hears" silence, so
    # everything that listens keeps working and Mind is used by typing. Nothing else has to know.
    def read(self, frames, exception_on_overflow=False):
        time.sleep(frames / RATE)
        return bytes(frames * 2)

    def stop_stream(self):
        pass

    def close(self):
        pass

no_mic = {"since": 0.0}  # when the microphone last failed to open (tried again every 30 s)

def open_mic():
    if time.time() - no_mic["since"] > 30:
        try:
            stream = mic.open(format=pyaudio.paInt16, channels=1, rate=RATE, input=True, frames_per_buffer=CHUNK)
            if no_mic["since"]:
                print("(The microphone is back.)")
            no_mic["since"] = 0.0
            return stream
        except OSError as problem:
            if not no_mic["since"]:
                print(f"(No microphone found: Mind works by typing until one is plugged in. {str(problem)[:60]})")
            no_mic["since"] = time.time()
    return SilentMic()

def close_mic(stream):
    stream.stop_stream()
    stream.close()

def loudness(data):
    samples = np.frombuffer(data, np.int16).astype(np.float32)
    return float(np.sqrt(np.mean(samples ** 2)))

def show_level(volume):
    # Tell the HUD how loud the mic is (0 to 1), so the orb reacts to your voice
    state.set_level(min(volume / (speech_threshold * 6), 1.0))

# ---------- Wake word ----------
EXTRA_WAKE_WORDS = ["hi mind", "mind"]  # also always work ("mind" alone is safe: Whisper checks it was really said)

def wake_words():
    # Every phrase that wakes M.I.N.D: the one in profile.json (if it's safe) plus "hi mind".
    # One-word wake words are refused: "mind" is inside "remind", "never mind"...
    phrase = profile.get("wake_word", DEFAULT_WAKE_WORD).lower().strip(" .,!?")
    unknown = [w for w in phrase.split() if vosk_model.vosk_model_find_word(w) == -1]
    if len(phrase.split()) < 2 or unknown:
        phrase = DEFAULT_WAKE_WORD  # Vosk only knows real dictionary words
    return [phrase] + [w for w in [DEFAULT_WAKE_WORD] + EXTRA_WAKE_WORDS if w != phrase]

def wake_word():
    # The main wake word (to show and say)
    return wake_words()[0]

# Words that sound a bit like "mind", plus everyday little words. The wake listener knows them too, so normal
# talk ("that one is mine", "what kind of error") lands on THEM. When "mind" was the only word it knew, every
# close sound became "mind". Measured (the owner's 40 "Mind, ..." clips vs 60 clips of normal talk):
# his clips 40/40 either way, normal talk waking it 38/60 -> about 14/60.
# NOT in the list: main, mine, man, men. They sound so close that they steal a real "Mind" ("main" took one of
# his Bluetooth-mic clips), and leaving them out costs almost nothing.
LOOK_ALIKES = ["kind", "find", "remind", "behind", "wind", "signed", "my", "might", "in", "and",
               "mail", "line", "time", "fine", "nine", "the", "a", "to", "is", "it", "i", "you", "we"]

def phrase_listener(phrases, look_alikes=False):
    # A Vosk listener that only knows these phrases; "[unk]" catches every other sound
    extra = []
    if look_alikes:
        said = {w for p in phrases for w in p.split()}
        extra = [w for w in LOOK_ALIKES if w not in said and vosk_model.vosk_model_find_word(w) != -1]
    return KaldiRecognizer(vosk_model, RATE, json.dumps(phrases + extra + ["[unk]"]))

def said_phrase(phrase, heard):
    # Whole words only ("remind" is not "mind")
    return f" {phrase} " in f" {heard} "

def check_phrase(rec, data):
    # Give Vosk a piece of sound and return what it heard so far
    if rec.AcceptWaveform(data):
        return json.loads(rec.Result()).get("text", "")
    return json.loads(rec.PartialResult()).get("partial", "")

def hear(rec, stream):
    # Read a quarter second of sound and return what Vosk heard so far
    data = stream.read(CHUNK, exception_on_overflow=False)
    show_level(loudness(data))
    return check_phrase(rec, data)

last_wake = ""  # the wake phrase the listener heard last ("hey mind", "hi mind" or "mind")

started_fresh = True  # was it quiet just before "mind"?
talk_times = deque(maxlen=40)  # when the mic last heard someone talking (not said to M.I.N.D)

def note_talk():
    talk_times.append(time.time())

def talking_now(seconds=6):
    # Someone has been talking in the last few seconds (a phone call, people in the room): not a moment to interrupt
    recent = [t for t in talk_times if time.time() - t < seconds]
    return len(recent) >= 4

def wait_for_wake(should_stop):
    # Waits for "mind". Returns what you said, from just before "mind" until you pause
    # (so "Mind, play a song" in one breath works), b"" if the orb was tapped,
    # or None if should_stop() says so (a reminder is due, a command was typed...).
    phrases = wake_words()
    rec = phrase_listener(phrases, look_alikes=True)
    stream = open_mic()
    state.set_status("waiting")
    print(f'Waiting for {" or ".join(repr(p) for p in phrases)}...')
    before = deque(maxlen=8)  # the last 2 seconds, so "hey mind" itself is in the recording
    try:
        while not should_stop():
            if state.take_click():
                return b""
            data = stream.read(CHUNK, exception_on_overflow=False)
            show_level(loudness(data))
            if loudness(data) > speech_threshold:
                note_talk()
            before.append(data)
            heard = check_phrase(rec, data)
            found = [p for p in phrases if said_phrase(p, heard)]
            if found:
                global last_wake, started_fresh
                last_wake = max(found, key=len)  # "hey mind" is surer than just "mind"
                # Quiet just before "mind" = you started talking TO it. Talking already = "mind" came out of a sentence
                older = list(before)[:-3]  # (the last 0.75 s has "mind" itself)
                loud = sum(loudness(chunk) > speech_threshold for chunk in older)
                started_fresh = not older or loud <= len(older) * 0.34
                state.set_status("listening")
                import audio, calls
                if not calls.in_call():  # (never the call's own sound)
                    audio.duck()  # music down while you talk (main puts it back after answering)
                    if on_wake:
                        on_wake()  # (M.I.N.D Live starts connecting while you're still talking)
                return finish_recording(stream, list(before), stop=state.has_typed, owner_only=True)  # keep going until you pause
        return None
    finally:
        state.set_level(0)
        close_mic(stream)  # free the mic for the next listener

on_wake = None  # main.py: called the moment "mind" is heard

# ---------- Recording you ----------
def calibrate():
    # Measure room noise once at startup (stay quiet for 1 second)
    global speech_threshold
    print("Measuring room noise, stay quiet...")
    stream = open_mic()
    try:
        noise = [loudness(stream.read(STEP, exception_on_overflow=False)) for _ in range(10)]
    finally:
        close_mic(stream)
    # Speech must be clearly louder than the noisiest moments of the room
    global noise_level
    noise_level = float(np.percentile(noise, 90))
    speech_threshold = max(noise_level * 1.5, 35)  # lower = hears quieter voices

def record(should_stop, start_timeout=START_TIMEOUT):
    # Records what you say (one or more sentences). Returns the sound, b"" if nobody spoke,
    # or None if should_stop() said stop (e.g. a command was typed in the HUD).
    stream = open_mic()
    state.set_status("listening")
    print("Listening...")
    before = deque(maxlen=3)  # keep a moment before you start, so the first word isn't cut
    waited = 0
    try:
        while True:
            if should_stop():
                return None
            data = stream.read(STEP, exception_on_overflow=False)
            volume = loudness(data)
            show_level(volume)
            before.append(data)
            if volume > speech_threshold:  # you started talking
                sound = keep_recording(stream, list(before), loud=1)
                if sound is not None:
                    return sound
                before.clear()  # just a click or bump, keep waiting
                continue
            waited += 1
            if waited * 0.1 >= start_timeout:
                return b""
    finally:
        state.set_level(0)
        close_mic(stream)

def unfinished(text):
    # Did you stop in the middle of a sentence? ("play lofi and", "remind me to", "open the...")
    text = text.strip()
    if text.endswith((",", "...", "…")):
        return True
    words = text.rstrip(".!?").lower().split()
    return bool(words) and (words[-1] in UNFINISHED_WORDS or " ".join(words[-2:]) in UNFINISHED_WORDS)

guesser = ThreadPoolExecutor(max_workers=2)  # turns your words into text while you're still pausing
early = {}  # {"sound": the recording, "job": its text being worked out}, used by to_text()

def words_of(job):
    # The words of a finished early guess, simplified ("Mind, fix it." -> "mind fix it")
    try:
        return " ".join(re.findall(r"\w+", (job.result() or "").lower()))
    except Exception:
        return ""

OTHER_VOICE = 0.57  # voice match below this = clearly someone else (owner 0.64+ even on half a sentence; other voices 0.45-0.56)

def clearly_someone_else(sound):
    # Local voice check (~0.05 s), even with the voice lock off: only used to save hearing requests
    try:
        import speaker
        if speaker.voiceprint is None or len(sound) < 16000 * 2 * 1.0:
            return False
        import audio
        music = bool(audio.ducked) or audio.music_playing()
        return speaker.check(sound, music, True)[1] < OTHER_VOICE - (speaker.MUSIC_EASIER if music else 0)
    except Exception:
        return False

def keep_recording(stream, frames, loud=0, stop=None, owner_only=False):
    # You've started talking (frames so far): keep recording until you're clearly done.
    # Returns the sound, or None if it was only a click or bump.
    # owner_only: after a wake word; clearly someone else's voice gets no early guesses (saves requests)
    quiet = 0
    other_voice = None  # None = not checked yet
    guess = None  # (sound so far, its text being worked out in the background)
    earlier = []  # words of earlier guesses (to notice noise that adds no new words)
    # The background right now (music, TV): the quiet bits between your words. Over music, "quiet" never came,
    # so it kept recording while the owner said "Mind, pause the song" three times. So: talking = clearly
    # louder than that background, and while music plays a turn can't run past MUSIC_LENGTH.
    levels = [loudness(f) for f in frames[-30:]]
    import audio
    longest = MUSIC_LENGTH if audio.music_playing() else MAX_LENGTH
    if owner_only:
        longest = min(longest, WAKE_LENGTH)
    started = time.time()
    peek, next_peek, peeks = None, PEEK_FIRST, 0  # (sound so far, its words being worked out), when, how many
    while time.time() - started < longest:
        if stop and stop():
            return None  # (something typed is waiting: it goes first, this sound is dropped)
        data = stream.read(STEP, exception_on_overflow=False)
        volume = loudness(data)
        show_level(volume)
        frames.append(data)
        if owner_only and not other_voice:
            # People keep talking, so no pause comes: peek at the words so far every couple of seconds
            spent = time.time() - started
            if peek is not None and peek[1].done():
                try:
                    verdict = ask_is_over(peek[1].result(), peek[2])
                except Exception:
                    verdict = None
                if verdict:
                    early.clear()
                    early.update(sound=peek[0], job=peek[1])
                    return peek[0]  # (what was said up to that peek: the ask is in it)
                peek = None
            if peek is None and spent >= next_peek and peeks < MOST_PEEKS and not running_low():
                if other_voice is None:
                    # Whose voice is it? This is done on the laptop and costs nothing, so room talk no
                    # longer spends requests. (It used to be checked only at a pause, which never comes
                    # while people are talking, so peeking started before anyone had asked.)
                    other_voice = clearly_someone_else(b"".join(frames))
                if not other_voice:
                    so_far = b"".join(frames)
                    peek = (so_far, guesser.submit(transcribe_cloud, so_far), spent)
                    peeks += 1
                next_peek = spent + PEEK_EVERY
        levels = (levels + [volume])[-30:]
        background = float(np.percentile(levels, 20)) if len(levels) >= 10 else 0.0
        # Once you're talking, softer words still count (trailing off, a quiet or stuck voice),
        # as long as they're clearly above the room's background noise (and the music)
        if volume > max(speech_threshold * 0.7, noise_level * 1.3, background * 1.6):
            if volume > speech_threshold:
                loud += 1
            quiet = 0
            if guess is not None and guess[1].done():
                earlier.append(words_of(guess[1]))
            guess = None  # you kept talking: that guess came too early
            continue
        quiet += 1
        silence = quiet * 0.1
        if silence < PAUSE:
            continue
        if loud * 0.1 < MIN_SPEECH:
            return None  # too short to be speech
        if guess is None and owner_only and other_voice is None:
            other_voice = clearly_someone_else(b"".join(frames))
        if guess is None and other_voice:
            # Clearly not the owner (TV, people in the room): no early guesses to Whisper while it records.
            # Nov 19-25: ~1,500 wake-ups for ~58 real commands, and each pause in room talk sent one more request.
            if silence >= DONE_PAUSE:
                break
            continue
        if guess is None and running_low():
            # Few hearings left today: don't spend one guessing while they may still be talking.
            # The turn still ends properly, just on the pause instead of on the words.
            if silence >= MORE_PAUSE:
                break
            continue
        if guess is None:
            sound = b"".join(frames)
            guess = (sound, guesser.submit(transcribe_cloud, sound))  # cloud only: offline runs once, in to_text
        if guess[1].done() and earlier and (words_of(guess[1]) == earlier[-1] or len(earlier) >= 4):
            # More sound came, but no new words (a fan, music, a TV): that was noise, your turn is over.
            # (It once kept "listening" for 30 s after a reactor click, working out the same words 9 times.)
            break
        if silence >= MORE_PAUSE:
            break  # long enough, even after "and..."
        if silence >= DONE_PAUSE and guess[1].done():
            try:
                done = not unfinished(guess[1].result())
            except Exception:
                done = True  # couldn't hear it early: to_text() will try again
            if done:
                break
    if guess is None:
        return b"".join(frames)  # hit the length limit while talking
    early.clear()
    early.update(sound=guess[0], job=guess[1])
    return guess[0]

def finish_recording(stream, frames, stop=None, owner_only=False):
    # You've already started talking (frames so far, e.g. "hey mind"): keep recording until you're done.
    # stop(): give up (None) if it says so (a command typed in the HUD while room talk was being recorded
    # waited 30 s behind it)
    sound = keep_recording(stream, frames, loud=int(MIN_SPEECH * 10), stop=stop, owner_only=owner_only)
    if sound is None and stop and stop():
        return None
    return sound if sound is not None else b"".join(frames)

# ---------- Speech to text ----------
# How Whisper has misheard M.I.N.D's own words ("open HUD" came out as "open Hachiuri")
BUILT_IN_FIXES = {"open hood": "open HUD", "open the hood": "open the HUD", "open wood": "open HUD",
                  "open the wood": "open the HUD", "open the good": "open the HUD", "is always small": "Jarvis mode", "is always more": "Jarvis mode", "is out of smoke": "Jarvis mode", "service mode": "Jarvis mode", "services mode": "Jarvis mode", "jarvis mod": "Jarvis mode",
                  "god mode": "guard mode", "card mode": "guard mode", "guard mod": "guard mode", "garden mode": "guard mode",
                  "verses code": "VS Code", "versus code": "VS Code",
                  "hachiuri": "HUD", "hachi uri": "HUD", "hachidi": "HUD", "hachidee": "HUD", "hachadi": "HUD",
                  # "pause the song" over music came out as "the past two songs" (and went back a song)
                  "the past two songs": "pause the songs", "past the songs": "pause the songs",
                  "past the song": "pause the song", "past this song": "pause this song",
                  "past the music": "pause the music", "past the video": "pause the video",
                  "posts the song": "pause the song", "pose the song": "pause the song",
                  # "Mind, fix my grammar" came out as "mind if it's my grammar" / "mindfix, my sentence"
                  "if it's my grammar": "fix my grammar", "if it's my sentence": "fix my sentence",
                  "if its my grammar": "fix my grammar", "mindfix": "mind fix", "mind fix's": "mind fix",
                  "fix.dgrammar": "fix my grammar", "fixed grammar": "fix my grammar", "dgrammar": "grammar",
                  "grammer": "grammar", "if it's the grammar": "fix the grammar", "if it's grammar": "fix grammar",
                  # "open WhatsApp" came out as "open, what's up" / "open, watch the video"
                  "open what's up": "open WhatsApp", "open, what's up": "open WhatsApp", "open whats up": "open WhatsApp",
                  "open watch app": "open WhatsApp", "open, watch the video": "open WhatsApp",
                  "open watch the video": "open WhatsApp", "open what's app": "open WhatsApp"}

def fix_text(text):
    # Your own fixes, e.g. "when I say v v p I mean VVP"
    for wrong, right in list(BUILT_IN_FIXES.items()) + list(profile.get("corrections", {}).items()):
        text = re.sub(r"\b" + re.escape(wrong) + r"\b", right, text, flags=re.IGNORECASE)
    return text

# Words Whisper should expect, so it spells them right
# M.I.N.D's own words, the same for everybody. Their language, songs, projects, city and Chrome accounts
# are added by hint_words() from their own profile: "Tamil" and "lofi" used to sit in this list, which only
# helped one person and taught a friend's Whisper a word they never say.
COMMON_WORDS = ["HUD", "WhatsApp", "Jarvis mode", "YouTube", "VS Code", "Chrome", "Claude", "grammar", "volume"]

# Example commands in the hint teach Whisper that "Mind," is a NAME. With only a word list it kept
# turning "Mind, lock my laptop" into "I'm going to lock my laptop" or "Mind if I...", and then
# M.I.N.D ignored you. Hearing test (20 of the owner's commands, laptop mic): 77% -> 89% words right.
# (None of the test sentences are in here, so the test can't cheat.)
EXAMPLES = ["Mind, open Chrome.", "Mind, check my battery."]

def examples():
    # The third example names a language THEY speak ("a Tamil song" was fixed in here, which taught a
    # German friend's Whisper to expect Tamil).
    import languages
    others = [languages.LANGUAGES[k]["name"] for k in sorted(languages.spoken()) if k != languages.ALWAYS]
    song = f"Mind, play a {others[0]} song on YouTube." if others else "Mind, play a song on YouTube."
    return EXAMPLES + [song]
HINT_LENGTH = 600  # Whisper only reads ~224 tokens of hint; the old one was over that with junk

# (song_names lives in memory.py now: asking for it must not load this file's wake-word model)
from memory import song_names  # noqa: E402  (still reachable as ears.song_names, as before)

def hint_words():
    # Names Whisper should spell right: yours, your city, songs and projects
    import languages
    words = [profile.get("city", "")] + COMMON_WORDS
    words += [languages.LANGUAGES[k]["name"] for k in sorted(languages.spoken()) if k != languages.ALWAYS]
    words += list(profile.get("corrections", {}).values()) + list(profile.get("shortcuts", {}))
    words += song_names()
    import pc
    words += pc.project_names(8)  # your newest projects ("myshop" was heard as "My Ship")
    words += pc.own_account_words()  # your Chrome accounts ("skybluefox" was heard as "skyblewfocks")
    seen, kept = set(), []
    for w in words:
        if w and w.lower() not in seen:
            seen.add(w.lower())
            kept.append(w)
    return kept

def make_hint():
    # Your name + example commands + a short word list.
    # Never things like "I live in ...": on music or noise Whisper sometimes repeats the hint
    # back as if you said it ("I live in Kishore" became fake commands). copied_hint() catches that.
    who = f"{profile['real_name']} talking to Mind. " if profile.get("real_name") else ""
    hint = who + " ".join(examples()) + " Words: "
    for word in hint_words():
        if len(hint) + len(word) + 2 > HINT_LENGTH:
            break
        hint += word + ", "
    return hint.rstrip(", ")

def simple(text):
    return " ".join(re.findall(r"\w+", text.lower()))

def copied_hint(text):
    # True if Whisper just repeated the hint instead of hearing you. Only an in-order copy counts:
    # counting single words threw away real commands ("Mind, pause the song" has "pause" and "song").
    said = simple(text)
    if len(said.split()) < 3:
        return False
    if profile.get("real_name") and simple(f"{profile['real_name']} talking to Mind") in said:
        return True
    words = said.split()
    if any(len(set(words[i:i + 4])) == 1 for i in range(len(words) - 3)):
        return True  # one word looping 4+ times ("dutch, dutch, dutch, dutch...") = Whisper stuck, not you
    items = [simple(w) for w in hint_words()]
    if any(" ".join(items[i:i + 3]) in said for i in range(len(items) - 2)):
        return True  # 3 words from the list in a row ("Chennai, HUD, WhatsApp")
    # 4+ of your names (projects, songs, accounts: not everyday words) in the hint's own order, even with gaps
    # ("Iyo, myshop, gameroom, blogsite" was copied from the hint's project list during a call
    # and opened 4 projects). 3 isn't enough: "open myshop, gameroom and blogsite" can be a real ask.
    common = {simple(w) for w in COMMON_WORDS + [profile.get("city", "")]}
    found = [f" {said} ".find(f" {w} ") for w in items if len(w) > 2 and w not in common and f" {w} " in f" {said} "]
    if len(found) >= 4 and found == sorted(found):
        return True
    return sum(simple(e) in said for e in examples()) >= 2  # 2 example commands at once

def language():
    # For the offline backup: English only, or detect (Tamil/English) in Tamil mode
    return None if tamil_mode() else "en"

def to_wav(sound):
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(sound)
    return buffer.getvalue()

def is_ghost(segment):
    # True if this part is probably noise, not you
    words = re.sub(r"[^a-z ]", "", segment["text"].lower()).strip()
    if segment["no_speech_prob"] >= 0.6:
        return True
    return words in GHOST_PHRASES and (segment["no_speech_prob"] > 0.1 or segment["avg_logprob"] < -0.5)

def to_ogg(sound, rate=RATE):
    # Squeeze the recording ~10x (Opus, like WhatsApp voice notes) so it uploads fast,
    # even on a slow connection (raw audio took 5.6s to send, this takes under 1s).
    # Also makes M.I.N.D's Telegram voice notes (rate=24000: the live voice).
    buffer = io.BytesIO()
    with av.open(buffer, "w", format="ogg") as out:
        stream = out.add_stream("libopus", rate=rate)
        stream.bit_rate = 24000
        frame = av.AudioFrame.from_ndarray(np.frombuffer(sound, np.int16).reshape(1, -1),
                                           format="s16", layout="mono")
        frame.sample_rate = rate
        for packet in list(stream.encode(frame)) + list(stream.encode(None)):
            out.mux(packet)
    return buffer.getvalue()

MIN_CONFIDENCE = -1.0  # below this it's probably noise, not words

def hear_as(ogg, language, model):
    # One Whisper try in one language on an ogg recording. Returns (text, confidence); higher = surer.
    raw = cloud.audio.transcriptions.with_raw_response.create(
        file=("speech.ogg", ogg), model=model, language=language, prompt=make_hint(),
        response_format="verbose_json", temperature=0)
    limits.note(model, raw.headers)  # how much is left today (for the HUD)
    result = raw.parse()
    parts = [s for s in result.segments if not is_ghost(s)]
    seconds = sum(s["end"] - s["start"] for s in parts)
    if not parts or seconds <= 0:
        return "", -99
    confidence = sum(s["avg_logprob"] * (s["end"] - s["start"]) for s in parts) / seconds
    return " ".join(s["text"] for s in parts), confidence

SAVE_BELOW = 40  # fewer cloud hearings left today than this: spend them only on the real ask
UNSURE = -0.7  # Whisper's own score for how clear that was; below this its answer is often a near-miss
sureness = {"last": 0.0}  # how sure Whisper was about the last thing it heard

def left_today(model):
    # How many requests Groq says this model has left today (it tells us in every answer).
    # Unknown (nothing heard yet since the restart) counts as plenty, so an untried model is tried.
    left = limits.usage.get(model, {}).get("left")
    return 999 if left is None else left

def hearing_left():
    return max(left_today(m) for m in CLOUD_MODELS)

def running_low():
    # Groq's free Whisper is 100 requests a DAY per model - 200 in all - and a day of room talk used to
    # eat both long before the evening (on 2026-12-15 both were empty by 4 PM, so Mind went deaf exactly
    # when he wanted it). Below SAVE_BELOW, what's left is kept for the one hearing that matters.
    return hearing_left() < SAVE_BELOW

model_free_at = {}  # Whisper model -> when its free per-minute limit lets us use it again
NO_NET_SECONDS = 15  # after a "Connection error", skip the cloud for this long (straight to offline)
net = {"down_until": 0.0}

def no_connection(e):
    # True for "can't reach the internet at all" (not a slow answer); remembers it for a short while
    if type(e).__name__ == "APIConnectionError":
        if time.time() > net["down_until"]:
            print("(No internet for hearing, using the offline model for now)")
        net["down_until"] = time.time() + NO_NET_SECONDS
        return True
    return False

def transcribe_cloud(sound, ogg=None):
    # One request, in English (it used to send every recording twice, as English AND Tamil, and kept
    # hitting the free limit of 20 a minute, so real commands got lost). In Tamil mode it still does both.
    # If a model is at its limit, the other model is used right away.
    if time.time() < net["down_until"]:
        return None  # the internet was just down: don't send requests that will fail (offline does it)
    languages = ("en", "ta") if tamil_mode() else ("en",)
    ogg = ogg or to_ogg(sound)
    # Resting ones last, then whichever has the most requests left today (large-v3 runs out first)
    order = sorted(CLOUD_MODELS, key=lambda m: (model_free_at.get(m, 0) > time.time(), -left_today(m)))
    if languages == ("en",):
        return hear_fast(ogg, order)
    for model in order:
        if time.time() < net["down_until"]:
            return None
        tries = {lang: listeners.submit(hear_as, ogg, lang, model) for lang in languages}
        heard = []
        for lang, job in tries.items():
            try:
                heard.append(job.result())
            except RateLimitError as e:
                pause = float(e.response.headers.get("retry-after", 30))
                model_free_at[model] = time.time() + pause
                limits.note_empty(model, e.response.headers)  # so a restart knows it's spent for today
                limits.note_busy(model, pause)
                print(f"Hearing model {model} is at its free limit for {pause:.0f}s, using the other one")
            except Exception as e:
                if not no_connection(e):
                    print(f"Cloud hearing ({model}, {lang}) failed: {str(e)[:100]}")
        if heard:
            text, confidence = max(heard, key=lambda h: h[1])
            sureness["last"] = confidence
            return text if confidence >= MIN_CONFIDENCE else ""
    return None

HEDGE_SECONDS = 1.5  # no answer by then (a stuck request on a shaky connection)? ask the other model too

def hear_fast(ogg, order):
    # Asks the first model; if it's slow or fails, the other model is asked as well, and whichever
    # answers first wins. A single stuck request used to freeze M.I.N.D for up to 8 seconds.
    jobs = {listeners.submit(hear_as, ogg, "en", order[0]): order[0]}
    waiting, backup_asked = set(jobs), False
    while waiting:
        done, waiting = wait(waiting, timeout=None if backup_asked else HEDGE_SECONDS, return_when=FIRST_COMPLETED)
        answer = None
        for job in done:
            model = jobs[job]
            try:
                text, confidence = job.result()
                answer = text if confidence >= MIN_CONFIDENCE else ""
                sureness["last"] = confidence
            except RateLimitError as e:
                pause = float(e.response.headers.get("retry-after", 30))
                model_free_at[model] = time.time() + pause
                limits.note_empty(model, e.response.headers)  # so a restart knows it's spent for today
                limits.note_busy(model, pause)
                print(f"Hearing model {model} is at its free limit for {pause:.0f}s, using the other one")
            except Exception as e:
                if not no_connection(e):
                    print(f"Cloud hearing ({model}) failed: {str(e)[:100]}")
        if answer is not None:
            return answer
        if not backup_asked:  # slow or failed: ask the other model(s) too
            backup_asked = True
            if not done and running_low():
                continue  # only slow, and few left today: wait for the first one instead of paying twice
            for model in order[1:]:
                job = listeners.submit(hear_as, ogg, "en", model)
                jobs[job] = model
                waiting.add(job)
            if not done:
                print("(Hearing is slow, asked the backup too)")
    return None

OFFLINE_FIRST = 40  # the first recording also loads the model
OFFLINE_SECONDS = 20  # later ones (the model is already loaded)
OFFLINE_KEEP = 180  # close the helper after this long unused (it holds ~150 MB)

offline = {"process": None, "answers": None, "used": 0.0}
offline_lock = threading.Lock()  # one recording at a time (several copies at once took 40+ s each)

def offline_helper():
    # The offline speech program, started once and kept while it's needed (see offline_hearing.py)
    process = offline["process"]
    if process and process.poll() is None:
        return process, False
    here = os.path.dirname(os.path.abspath(__file__))
    # The model is already on the laptop: tell the library not to go online first. With no internet it waited
    # on the network and ran out of time ("timed out after 40 seconds"), so offline hearing never worked offline.
    name = "base" if tamil_mode() else "base.en"
    cached = os.path.isdir(os.path.join(os.path.expanduser("~"), ".cache", "huggingface", "hub",
                                        f"models--Systran--faster-whisper-{name}"))
    env = {k: v for k, v in os.environ.items() if k != "OPENBLAS_NUM_THREADS"}  # (it may use every core)
    if cached:
        env["HF_HUB_OFFLINE"] = "1"
    process = subprocess.Popen([everywhere.PYTHON, os.path.join(here, "offline_hearing.py"),
                                "--serve"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                               env=env, creationflags=subprocess.CREATE_NO_WINDOW)
    answers = queue.Queue()

    def read():  # its answers, one line each
        for line in process.stdout:
            answers.put(line)
        answers.put(None)  # it ended
    threading.Thread(target=read, daemon=True).start()
    offline.update(process=process, answers=answers)
    threading.Thread(target=close_offline_later, args=(process,), daemon=True).start()
    return process, True

def close_offline_later(process):
    # Frees its memory once the internet has been back (unused) for a while
    while process.poll() is None:
        time.sleep(30)
        if time.time() - offline["used"] > OFFLINE_KEEP:
            with offline_lock:
                stop_offline(process)

def stop_offline(process=None):
    process = process or offline["process"]
    if process and process.poll() is None:
        process.kill()
    if offline["process"] is process:
        offline["process"] = None

def transcribe_offline(sound):
    # No internet: a small separate program does it (see offline_hearing.py: inside M.I.N.D it crashed the whole app).
    # If it fails or takes too long, you just aren't heard this once; M.I.N.D keeps running.
    with offline_lock:
        offline["used"] = time.time()
        try:
            process, fresh = offline_helper()
        except OSError as e:
            print("Offline hearing failed:", e)
            return ""
        if fresh:
            print("No internet hearing, using the offline speech model...")
        limit = OFFLINE_FIRST if fresh else OFFLINE_SECONDS
        folder = tempfile.mkdtemp()
        try:
            sound_file = os.path.join(folder, "sound.raw")
            with open(sound_file, "wb") as f:
                f.write(sound)
            ask = {"sound": sound_file, "model": "base" if tamil_mode() else "base.en",
                   "language": language() or "", "hint": make_hint()}
            process.stdin.write((json.dumps(ask) + "\n").encode("utf-8"))
            process.stdin.flush()
            line = offline["answers"].get(timeout=limit)
        except queue.Empty:
            print(f"Offline hearing failed: took longer than {limit} s")
            stop_offline(process)
            return ""
        except OSError as e:
            print("Offline hearing failed:", e)
            stop_offline(process)
            return ""
        finally:
            offline["used"] = time.time()
            shutil.rmtree(folder, ignore_errors=True)
    if line is None:
        print("Offline hearing failed: the helper stopped")
        return ""
    answer = json.loads(line.decode("utf-8"))
    if "error" in answer:
        print("Offline hearing failed:", answer["error"][-160:])
        return ""
    return answer["text"]

# ---------- When Groq's free hearing is spent for the day ----------
# Groq gives 100 Whisper requests a DAY per model (200 in all), and a day of room talk empties both -
# on 2026-12-15 they were gone by 4 PM. M.I.N.D then fell back to the offline model, which is slow and,
# being English-only, turned Tamil into nonsense ("நாளைக்கு மழை வருமா?" came back as "4K, Mardai Varum?").
# Gemini's free tier is far bigger and writes Tamil in Tamil letters, so it takes the next turn instead.
# Measured 2026-12-15: gemini-3.5-flash-lite 1.4-1.8 s, both Tamil and English word for word.
# Only the quick "lite" models: gemini-3.5-flash kept taking longer than its own deadline, and
# each model that gives up costs GEMINI_WAIT seconds before the next one is tried.
GEMINI_EARS = ["gemini-3.5-flash-lite", "gemini-3.1-flash-lite"]
# Normally it answers in 1.4-1.8 s, but on a busy laptop or a slow connection 10 s was not enough and
# BOTH models timed out, so the garbage Whisper gave was kept (seen 2026-12-16). 20 s each, and
# GEMINI_ALL caps the whole thing, so two slow models can't make him wait 40 s for one sentence.
GEMINI_WAIT = 20000  # milliseconds for one model. Google refuses anything under 10 s ("deadline is too short")
GEMINI_ALL = 25      # seconds for the whole fallback, however many models it gets through
WRITE_IT_DOWN = """Write down exactly what is said in this recording, word for word, in the language it was
spoken (Tamil in Tamil letters, English in English). Just the words: no explanation, no quotes, no
translation. If nothing is clearly said, reply with nothing at all."""

def as_wav(sound, rate=RATE):
    holder = io.BytesIO()
    with wave.open(holder, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(sound)
    return holder.getvalue()

def transcribe_gemini(sound, why="Groq's free hearing is spent for today"):
    # The words, or None if Gemini couldn't be used either (no key, no internet, every model busy).
    if not os.getenv("GEMINI_API_KEY") or time.time() < net["down_until"]:
        return None
    try:
        from google import genai
        from google.genai import types
        client = genai.Client(api_key=os.getenv("GEMINI_API_KEY"),
                              http_options=types.HttpOptions(timeout=GEMINI_WAIT))
        part = types.Part.from_bytes(data=as_wav(sound), mime_type="audio/wav")
        give_up_at = time.time() + GEMINI_ALL
        for model in GEMINI_EARS:
            if time.time() > give_up_at:
                break
            try:
                reply = client.models.generate_content(model=model, contents=[part, WRITE_IT_DOWN])
                words = (reply.text or "").strip()
                if words:
                    print(f"({why}, heard with {model} instead)")
                    return words
            except Exception as e:
                if not no_connection(e):
                    print(f"(Gemini hearing, {model}: {str(e)[:80]})")
    except Exception as e:
        print(f"(Gemini hearing failed: {str(e)[:90]})")
    return None

CLEARLY_TALKING = 0.8  # seconds of real talking in a recording before "I heard nothing" counts as a miss

def seconds_of_talking(sound):
    # Roughly how long someone really talked here, ignoring silence and steady fan/room noise.
    # (The same way the voiceprint picks words out of a recording.)
    samples = np.frombuffer(sound, np.int16)
    frame = 320  # 20 ms
    rows = samples[:len(samples) // frame * frame].reshape(-1, frame).astype(np.float32)
    if len(rows) < 10:
        return 0.0
    loud = np.sqrt((rows ** 2).mean(axis=1))
    return float((loud > max(np.percentile(loud, 30) * 2, 60)).sum()) * 0.02

def their_other_languages():
    import languages
    return len(languages.spoken()) > 1

def near_miss(text):
    # Whisper answered, but was not at all sure, and this user speaks a language it is weak at.
    return bool((text or "").strip()) and sureness["last"] < UNSURE and their_other_languages()

def wrong_letters(text):
    # Whisper was SURE, and still wrong: turbo writes Tamil in English letters ("Naalekku malai varumaa?",
    # "4K, M.I.D.I.D.I.D.M.A") whenever large-v3 is at its minute limit and the turn falls to it. The score
    # can't see that - the letters can. Only for a user whose own language has its own writing.
    import languages
    return languages.wrong_letters(text)

def missed_it(sound, text):
    # Whisper came back with nothing, but someone clearly talked for a while: that's an ask M.I.N.D
    # would simply have ignored (181 of these in six days). Worth one free Gemini hearing.
    return not (text or "").strip() and seconds_of_talking(sound) >= CLEARLY_TALKING

def why_again(sound, text):
    # What to put in the log, so it never claims a free limit that was not actually hit
    if missed_it(sound, text):
        return "Whisper heard no words though someone clearly talked"
    if wrong_letters(text):
        return f"Whisper answered in the wrong letters ({(text or '').strip()[:40]!r})"
    return "Whisper was unsure"

def transcribe(sound):
    text = transcribe_cloud(sound)
    if text is None:
        text = transcribe_gemini(sound)  # Groq ran out for today, or is down
    elif missed_it(sound, text) or near_miss(text) or wrong_letters(text):
        text = transcribe_gemini(sound, why_again(sound, text)) or text
    if text is None:
        text = transcribe_offline(sound)
    return text.strip()

def from_ogg(ogg, rate=RATE):
    # A voice note (ogg) -> raw 16-bit mono sound at this rate (what the live brain hears)
    resampler = av.AudioResampler(format="s16", layout="mono", rate=rate)
    pieces = []
    with av.open(io.BytesIO(ogg)) as voice_note:
        for frame in voice_note.decode(audio=0):
            for out in resampler.resample(frame):
                pieces.append(out.to_ndarray().tobytes())
    for out in resampler.resample(None):
        pieces.append(out.to_ndarray().tobytes())
    return b"".join(pieces)

def to_text(sound, show=True):
    # Recorded sound -> cleaned-up text ("" if nothing useful).
    # show=False: don't write it in the log (it may be people talking around you, not to M.I.N.D)
    try:
        start = time.time()
        text = None
        if early.get("sound") is sound:  # already worked out while you were pausing
            try:
                text = early["job"].result(timeout=15)
            except Exception:
                text = None
            early.clear()
        if text is None:
            text = transcribe(sound)
        elif missed_it(sound, text) or near_miss(text) or wrong_letters(text):
            # The guess made while they paused heard nothing either, and they clearly talked.
            # (Asking transcribe() again here would spend another Groq request for the same sound.)
            text = transcribe_gemini(sound, why_again(sound, text)) or text
        text = fix_text(text).strip(" .,!?")
        if copied_hint(text):
            return ""
        measure(sound, text)
        if text and show:
            print(f"You: {text}   (heard in {time.time() - start:.1f}s)")
        return text
    except Exception as e:
        print("Speech error:", e)
        return ""

# ---------- Tone of voice (a rough idea of your mood from HOW you said it) ----------
# Real emotion AI is too heavy for this laptop, so this just compares your loudness and talking
# speed with your usual ones (learned over time). Clearly louder/faster or quieter/slower is told
# to the brain, which reads it together with your words.
last_measure = None  # (loudness, words per second) of the last thing heard

def measure(sound, text):
    global last_measure
    last_measure = None
    try:
        steps = [sound[i:i + STEP * 2] for i in range(0, len(sound), STEP * 2)]
        speech = [v for v in (loudness(s) for s in steps) if v > speech_threshold]
        words = len(text.split())
        if len(speech) >= 5 and words >= 3:
            last_measure = (float(np.median(speech)), words / (len(speech) * 0.1))
    except Exception:
        pass

def judge_tone():
    # Called when what you said really was for M.I.N.D: sets state.tone and learns your usual voice
    state.tone = ""
    if not last_measure:
        return
    loud, rate = last_measure
    usual = profile.setdefault("voice_baseline", {"loud": loud, "rate": rate, "n": 0})
    if usual["n"] >= 5:  # only after it knows your usual voice
        hints = []
        if loud > usual["loud"] * 1.6:
            hints.append("louder")
        elif loud < usual["loud"] * 0.6:
            hints.append("quieter")
        if rate > usual["rate"] * 1.35:
            hints.append("faster")
        elif rate < usual["rate"] * 0.65:
            hints.append("slower")
        if hints:
            state.tone = " and ".join(hints) + " than usual"
        try:
            import learn
            learn.note_mood(hints)  # (the Life dashboard's mood, per day)
            import care
            care.note_tone(hints)  # (stressed a few times = Mind checks on you)
        except Exception:
            pass
    step = 0.15 if usual["n"] >= 5 else 1 / (usual["n"] + 1)  # learn slowly once it knows you
    usual["loud"] += (loud - usual["loud"]) * step
    usual["rate"] += (rate - usual["rate"]) * step
    usual["n"] += 1
    save_profile()

def listen(should_stop=lambda: False, start_timeout=START_TIMEOUT):
    # Hear one sentence and turn it into text.
    # Returns "" if nothing was heard, None if should_stop() interrupted.
    sound = record(should_stop, start_timeout)
    if not sound:
        return sound
    import speaker
    import audio
    # someone else talking (TV, family)? not for M.I.N.D (music over your voice lowers the match)
    mine, match = speaker.check(sound, music=bool(audio.ducked) or audio.music_playing())
    if not mine:
        print(f"(Not your voice, ignored: match {match:.2f})")
        return ""
    state.set_status("thinking")
    text = to_text(sound)
    if text:
        state.add_message("you", text)
        judge_tone()  # it was said to M.I.N.D: how did it sound?
    return text
