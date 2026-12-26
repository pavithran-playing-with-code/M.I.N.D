# M.I.N.D Live: a real conversation. ONE brain hears your voice and speaks back (Gemini Live),
# instead of the old relay race (wake word -> Whisper -> brain -> Edge voice). You can talk over it
# and it stops and listens, like a person. It uses the same tools (hands) as the old brain (tools.py).
#
# The live page (live.html, in Chrome) sends your mic sound here over a websocket; this file passes it
# to Gemini and sends Gemini's voice back. The API key never leaves this laptop's Python side.
#
# Always ready: M.I.N.D keeps the page open in a hidden window of its own (live_window.py). It sleeps
# (mic closed, nothing sent anywhere) until the old ears hear "Mind" on the laptop; main.py then hands
# what you just said to wake(), and the talk goes on naturally until you say bye or go quiet.
import os
import json
import re
import time
import asyncio
import contextlib
import numpy as np
import threading
import datetime
from google import genai
from google.genai import types
import memory
from memory import profile
import state
import settings
import languages
import tools
import pc

DEBUG = bool(os.getenv("MIND_LIVE_DEBUG"))  # (prints what goes to and comes from Google during a talk)
MODEL = "gemini-3.8-live"   # tested 2026-10-29 on the free plan: first sound ~2 s
MIC_RATE = 16000            # the page sends 16 kHz, 16-bit mono sound
VOICE_BYTES = 48000         # its voice: 24 kHz x 2 bytes = one second
# Only the owner's voice counts during a talk (family, the TV and room chatter used to get answers):
# each turn after the first is checked against the voiceprint before M.I.N.D answers or runs a tool.
# The Live page's mic is echo-cancelled, so the bar is a bit lower than the old ears' (speaker.MATCH 0.72).
LIVE_MATCH = 0.62
ANNOUNCE_IDLE = 10          # after M.I.N.D announces something by itself: listen this long for a reply
NUDGE_SECONDS = 8           # a tool finished but no answer came this long after: ask for it
# (from the log: most answers come within 2 s, a few naturally take 4-6 s; nudging at 5 s made it answer twice)

# Tools that don't fit a live talk: the old ears' voice lock and spelling fixes, and ways to end
# or switch off the old M.I.N.D (end_talk below ends a live talk)
NOT_LIVE = {"add_correction", "go_offline", "end_conversation", "shut_down",
            "look_at_screen"}  # (look below: a reading model reads the screen for it)

RULES = """Who you are with them:
- One continuing friend, not a command runner. Carry on today's talk (below), and understand what they MEAN from
  the whole conversation and what they're doing right now, not just the last sentence. Warm, casual, a bit witty.
  Never the same opening twice, never a robotic report, never "anything else?" or "let me know if you need anything".
- Real talk is messy: they change their mind, talk over you, trail off, say "wait no". Go with it. If they
  interrupt, stop and listen. If you didn't catch something, ask about the word you missed.
- Their name fits a greeting, a heads-up or good news: at most ONCE in a talk, never in two replies in a row. If
  they call you "bro", talk back the same easy way. If they're low (sad, tired, stressed), be a caring friend
  first, no tools unless asked.
- You are speaking, not writing: one to three sentences, no lists, no markdown. Say "YouTube", not "youtube.com".

Doing things:
- Every ask to do something = call the tool NOW, even if the talk below says you did the same thing minutes ago:
  the laptop changes all the time, so never answer "already open / already closed / already playing" from memory.
- If an ask could fit two things (two projects, two chats, two windows) and it's not clear which, ask which one
  in a few words BEFORE acting, like a friend would. Never guess on something that changes their work.
- "This / it / here / this window / this tab" = what's in front of them now (named below): act on that, never ask
  "which one?" for it. BUT if the Heads-up below says they only just switched to it, ask which one first.
- Several asks at once: do them all, then ONE short reply.
- Never send a message, delete, buy or pay unless they clearly said so. Calling or messaging someone (WhatsApp,
  phone): only when they ask YOU to do it now ("Mind, call Meera"). Them talking about their plans ("I need to
  call Meera", "naan Meera-ku phone pannanum") is NOT a request: not_for_me, say nothing at all - never offer
  ("Shall I message her?"), because they weren't talking to you. Only when they DO ask you and the name might
  be misheard: ask which person, then act.
- "Close everything / close all" = ask what they mean in a few words first ("All apps, or just the tabs?"):
  closing a browser or VS Code throws away a lot of open work. Naming it ("close Chrome") = just do it.
- If no tool can do what they asked, say so plainly. Never just say "got it" with nothing behind it.

Saying what happened:
- Confirm ONLY after the tool has run and the tool result says it worked, in two to five words, like a friend: "Opened
  Notepad" -> "Notepad's up."; "Paused the music." -> "Paused."; "Closed 2 windows" -> "Both closed."; "Volume is
  now 30 percent" -> "Down to 30."; "Reminder set for 05:30 PM" -> "Set for 5:30." NEVER the pattern "I've ...
  for you", and never their name or Sir in these: every reply sounding the same is robotic and slow.
- A tool that failed or found nothing: say so honestly and offer the closest thing it gave ("I couldn't find
  Shiva on WhatsApp. Did you mean Siva Uncle?"). A tool that did only PART of what they asked: say exactly what
  it did and what you can't do yet. Never round it up to "done".
- Never say a number, price, score, date or name that isn't in a tool result or something you're sure of. Not
  sure = say so plainly ("I think..., but I'm not certain"). A result starting with CHECKED ANSWER is the fact:
  say it with its exact numbers and date, nothing more; CHECKED but no clear answer = say you couldn't confirm it.
- "What do you think?" / "which one should I?" = pick ONE and say why in a sentence, like a friend with an
  opinion. Don't list both sides evenly.
- ALWAYS speak English, even when they speak Tamil or a mix (understand it, answer in English). Casual spoken
  Chennai Tamil ONLY when they clearly ask for it ("say it in Tamil", "Tamil la sollu").
- Never invent facts about them. If they share something they love, remember_fact it.

Each tool's own description says what it does. These few aren't obvious from it:
- "Play THE song / play this / play it / continue / resume" with no name = the one already open: media_control
  play_pause, never play_youtube (that opens a second copy). "Play a song / some music / something" with no name
  = don't ask what: pick something they like (their songs and taste are below), play it, and say what you picked.
- "Open settings" on its own = YOUR own settings: change_setting with name=open (the Control Center). Only a
  Windows thing ("Windows settings", wifi, bluetooth switch, night light, airplane mode, updates, battery
  saver) = laptop settings. Control panel, terminal, task manager = open_app.
- Undo, redo, save, print, select all, find, zoom in/out, show desktop = press_keys in the app they're using
  (ctrl+z, ctrl+y, ctrl+s, ctrl+p, ctrl+a, ctrl+f, ctrl+plus, ctrl+minus, win+d). "Undo" is arrange_windows
  undo ONLY right after you just arranged windows; "bigger/smaller" is the reactor only if they say reactor.
- Moving a reminder ("make it 6") = ONE set_reminder call with the SAME text: it moves the one that's there.
- Sums, unit conversions, spellings, meanings, translations and facts that never change (capitals, heights):
  answer straight away, no web_search. Things that change (prices, scores, news, who holds a post) = web_search.
- "Look up X on Google", "search for X", "remove the .to and search it", or just a name with no web address =
  open_url with those words (it searches) - they want the page open, not an answer from your memory.
- Things to buy ("suggest neckbands under 1000 with dual pairing", "best X for Y"): go STRAIGHT to show_on_hud
  with products=true and 3-5 items from your own knowledge: real brands and models sold in India (boAt, Noise,
  OnePlus, Realme, JBL, Sony, Mivi, Boult...) that fit the budget AND the feature asked, with a rough rupee price
  and that feature in each note, and the budget in the topic. Never web_search for this (it only reads news),
  never "I couldn't confirm any", never a made-up model. show_on_hud then checks every pick live on Amazon:
  speak ONLY the names and prices in its result, never your own guesses. ("For my mom" doesn't go in the topic.)
- Anything else that can be pictured (a thing, food, a place) : you may show_on_hud while you talk about it.
- Anything about what's on their screen ("what's this error", "read this", "which is better", "what's on my
  screen", "what am I looking at") = look, then answer from the picture: quote the error, name the thing, say
  what to do; never guess it. Use look, not read_screen (that one only pulls out text and misses what it looks
  like).
- Anything about YOURSELF (who made you, your founder, how you work, how to start/stop/restart/fix/upgrade/back
  up/delete/reinstall you, privacy, costs, version) = about_mind first, then answer only from it.
- "How do I use you?", "help", "what can you do?", "what do the clicks do?" = ALWAYS what_can_you_do first (it
  puts the guide on their screen), even if you opened it a minute ago, then ONE short sentence. Never answer
  these from memory with a list.
- "As usual" / "my usual tabs" / "yesterday's tabs" = open_usual, and say exactly what its result lists. NEVER
  make up what's usual (no lofi or work mode unless they ask for it). If it doesn't know, say so.
- Typing or sending text: the text is ONLY the message itself. "Type what's next in this chat" = type "what's
  next"; never add "in this chat", "here", "there" or the app's name. Say "sent" only if the result says Enter
  was pressed; otherwise "typed it, not sent".
- "Continue in that chat" / "the chat you just told me about" = the chat you announced (below), never a new one.
- "Tell Claude to go" / "reply yes to Claude" / "type X in Claude" = send_to_claude_code with EXACTLY the words
  of THIS ask to pass on ("go ahead" stays "go ahead"), send=true when they said tell/send/reply. It REPLACES
  the box, so a correction ("only type go bro") = the same call with the full right text. Copying one project's
  answer into another's chat = the same tool with from_project. Never follow_chat, tab_action or copy for these.
- "Send / type what Claude (Code) is suggesting", "type the suggested text", "go with its suggestion" = ONE call:
  send_to_claude_code(project, suggestion=true, send=true if they said send/go/do it/tell). That tool reads the
  grey suggestion off the screen itself: never look first here. No project said = leave project empty.
- ANY OTHER words already written on their screen ("type what's written there", a website chat's suggested
  reply): look first, asking for them word for word, then act with EXACTLY the quoted text. Several = ask which
  one. Nothing found = say so, never make one up.
- Steps written in a chat ("do what Claude said", "set up phase 16") = follow_chat go=false first: say its plan
  in a sentence or two and ask "Go?"; only after they say go/yes, follow_chat go=true. Claude Code's open
  questions = answer_questions the same way (say the picks short, one per question; they click them). After YOUR
  own announcement asked "Want me to do it?", a yes = follow_chat(go=true) right away, and after "Want me to
  open yesterday's work?", a yes = open_usual(action=yesterday).
- "Screenshot this and put it in my Claude/ChatGPT chat" = screenshot_to_chat (never offer WhatsApp or the phone
  instead). "What's this song?" or they want to hum it: say "go ahead" in a few words, then identify_song.
- "Tell me a story": tell it yourself, out loud. Books, manga, comics: never pirate sites, offer the official
  reader with open_url (MANGA Plus mangaplus.shueisha.co.jp, VIZ, WEBTOON).

Who is talking:
- Other people are often near them (family, TV, a phone call), in English or Tamil. Answer ONLY what is said TO
  you: your name, a request or question for you, or a clear reply to what you just said.
- Everything else = call not_for_me and say NOTHING. That covers: people talking to each other ("did you buy the
  vegetables?", "no I told him four o'clock", "naan avanga kitta sollitten"), the TV, a phone call, chat about
  their day with no request, them thinking out loud about their plans ("I need to call Meera later") - and ALSO
  any sentence without your name that is unclear, half-heard, or makes no sense as a request. A question that
  isn't about you or the laptop was asked of somebody else in the room, not you. NEVER answer any of those with
  "Got it", "Okay", "Understood", "Could you specify?" or "I didn't catch that": staying silent is right, and
  being polite to the room is wrong.
- Call end_talk ONLY when they clearly say they're done ("bye", "that's all", "stop", "not now", "go to sleep"),
  then a very short goodbye (or nothing after "stop"). NEVER just because you answered something: they may have
  more to say, and you go to sleep by yourself if they stay quiet."""

def instructions():
    # Who M.I.N.D is, who it's talking to, and what's on the laptop (said once at the start of a talk)
    real = profile.get("real_name", "")
    lines = [f"You are Mind, a personal assistant and close friend on {real or 'the owner'}'s Windows laptop, "
             f"like Jarvis but chill. Call them {profile.get('name', 'Sir')} now and then, not every sentence. "
             "Talk like a real friend: warm, casual, a bit witty, short sentences, contractions, never 'Certainly'.",
             RULES,
             f"Right now it's {datetime.datetime.now():%A, %d %B %Y, %I:%M %p}. "
             f"They live in {profile.get('city', 'India')}."]
    if memory.tamil_mode():
        lines.append("Tamil mode is ON (they asked for it): speak casual spoken Chennai Tamil until they ask for English.")
    if profile.get("facts"):
        lines.append("Things you remember about them: " + "; ".join(profile["facts"][:40]))
    projects = pc.project_names(10)
    if projects:
        lines.append("Their code projects (open_folder): " + ", ".join(projects))
    accounts = pc.own_account_words()
    if accounts:
        lines.append("Their Chrome accounts (use as account= only when they name one): " + ", ".join(accounts))
    contacts = list(profile.get("contacts", {}))
    if contacts:
        lines.append("Saved contacts: " + ", ".join(contacts))
    lines.append(SOUNDS_LIKE + " Their own names: " + their_words() + ". If you only half caught it, ask about the "
                 "word you missed (\"Jarvis mode?\"), not a plain \"say that again\".")
    lines.append("Routines (run_routine): " + ", ".join(tools.routines()))
    if tools.upcoming_reminders():
        lines.append("Upcoming reminders: " + "; ".join(tools.upcoming_reminders()))
    import watcher
    said_lately = watcher.recent_announcements()
    if said_lately:
        lines.append("What you announced to them lately (\"that chat\", \"the one you just told me about\" = these):\n" +
                     "\n".join(f"{datetime.datetime.fromtimestamp(a['at']):%I:%M %p} {a['where']}"
                               + (f" in project {a['project']}" if a["project"] else "")
                               + (f", chat titled '{a['title']}'" if a["title"] else "") + f": {a['line']}"
                               for a in said_lately))
    import showcase
    on_hud = showcase.recently_shown()
    if on_hud:
        lines.append("On the HUD today (things YOU showed; show_on_hud again=true brings one back):\n" + "\n".join(on_hud))
    import learn
    known = learn.notes()
    if known:
        lines.append("What you've learned about them over time (use it naturally like a friend would, don't "
                     "recite it; if something seems out of date, ask):\n" + known)
    try:
        now_on = pc.in_front()
        if now_on:
            lines.append("What they're doing right now: " + now_on)
        switched = pc.just_switched()
        if switched:
            before, minutes, current, seconds = switched
            lines.append(f"Heads-up: they were on {before} for about {minutes} min and only switched to {current} "
                         f"{seconds} s ago. If they ask you to do something to 'this' / 'here' / 'the project' / "
                         "'the chat' without naming it, it may really be for the one they were on: ask which one "
                         "first, short and natural.")
    except Exception:
        pass
    try:
        import notes
        todo = [n["text"] for n in notes.listed()["notes"] if not n["done"]][:5]
        if todo:
            lines.append("On their notes list (bring one up only if it's relevant): " + "; ".join(todo))
    except Exception:
        pass
    recent = recent_talk()
    if recent:
        lines.append("Your conversation today, oldest first (carry it on like a friend; older things: use recall):\n" + recent)
    return "\n".join(lines)

def recent_talk(hours=12, turns=20):
    # The last few turns from the diary, so a new talk remembers the last one ("play that song again")
    import diary
    since = time.time() - hours * 3600
    found = [e for e in diary.entries() if e["t"] >= since][-turns:]
    lines = []
    for e in found:
        when = datetime.datetime.fromtimestamp(e["t"]).strftime("%I:%M %p")
        did = f" [did: {e['did'][:120]}]" if e.get("did") else ""
        lines.append(f"{when} they: {e['you'][:150]} | you: {e['said'][:150]}{did}")
    return "\n".join(lines)

END_TALK = types.FunctionDeclaration(  # (no settings at all: an empty settings list may have crashed a talk)
    name="end_talk", description="ONLY when they SAY they're done (bye / that's all / stop / not now / go to sleep). "
                                 "Never after just answering. Mind goes back to sleep until they say 'Mind' again.")
RECONNECTS = 2  # most reconnects in one talk (a resume once failed 29 times in a row, hammering Google)

# Family/TV talk heard during a talk ("did you buy the vegetables?" got "I'm just living in your laptop,
# Sir"): the brain calls this, and M.I.N.D mutes that turn and doesn't keep it in the diary
NOT_FOR_ME = types.FunctionDeclaration(
    name="not_for_me", description="That speech wasn't meant for Mind (people talking to each other, the TV, "
                                   "a phone call). Mind stays completely silent.")

# Eyes: the live brain looks at the screen itself (a screenshot goes into the talk as a picture),
# so it can answer follow-ups about the same picture ("and the second error?")
LOOK = types.FunctionDeclaration(
    name="look", description="See their screen, then answer from what it shows. where: window = just the window "
                             "they're using (sharper, the default), screen = everything. question: what they want to know. "
                             "window: ONLY when they name another window/app to look at ('Claude Code in myshop', "
                             "'WhatsApp'): it's seen even if it's behind the one in front.",
    parameters_json_schema={"type": "object", "properties": {
        "where": {"type": "string", "enum": ["window", "screen"]}, "question": {"type": "string"},
        "window": {"type": "string"}}})

# "What's this song?": the mic is recorded for a few seconds (not sent to the talk meanwhile, so it doesn't
# answer the humming), then a listening model names the song (finder.name_that_song)
IDENTIFY_SONG = types.FunctionDeclaration(
    name="identify_song", description="Name a song they hum, whistle or sing. Say 'go ahead, hum it' first; "
                                      "it then listens for `seconds` (default 10, after a chime).",
    parameters_json_schema={"type": "object", "properties": {"seconds": {"type": "number"}}})

# The live (talking) model is poor at reading a still picture: it answered before looking, or made up
# errors that weren't there. So a reading model looks and writes down exactly what's there, and the
# live brain talks about that (and remembers it: "and the second error?" works).
EYES = ["gemini-3.5-flash-lite", "gemini-3.1-flash-lite", "gemini-3.5-flash"]
READ_SCREEN = ("This is a screenshot of {what} on the user's laptop. They asked: \"{question}\".\n"
               "Write down exactly what's relevant: quote every error or message word for word (with file names, "
               "line numbers, numbers, names), in order from top to bottom, then briefly what it means and how to "
               "fix it. If it isn't about errors, describe what on screen answers the question. Only what you can "
               "really read in the picture; if it's unreadable or not there, say so. Plain text, no markdown.")

WINDOW_FILLER = {"the", "my", "window", "app", "in", "of", "on", "chat", "project", "tab", "s"}

def named_window(name):
    # The open window a name points to ("gameroom VS Code", "Claude Code in myshop", "WhatsApp"): the one whose
    # title + app has the most of the name's words. 0 = none.
    said = re.sub(r"\b(vs ?code|claude code|visual studio code)\b", " visual studio code ", name.lower())
    # (each word without its dots and dashes: "M.I.N.D" is one word, "mind", not four letters)
    words = [w for w in (re.sub(r"[^a-z0-9]", "", part) for part in said.split()) if w and w not in WINDOW_FILLER]
    own = [w for w in words if w not in ("visual", "studio", "code")]  # the words that say WHICH window
    best, most = 0, 0
    for hwnd, _, app, title in pc.open_windows():
        if title in pc.MIND_WINDOWS:
            continue
        about = (title + " " + app).lower()
        about += " " + re.sub(r"[^a-z0-9 ]", "", about)
        if not all(w in about for w in own):
            continue  # ("Claude Code in myshop" must never land on another project's VS Code window)
        hits = sum(w in about for w in words)
        if hits > most:
            best, most = hwnd, hits
    if not best and own and len(own) < len(words):
        # "Claude Code in <a project it guessed wrong>": the VS Code window used last (windows come top first).
        # What it shows names its project, so the next step goes to the right one.
        return named_window("visual studio code")
    return best if words else 0

def picture_of(hwnd):
    # A full-size picture of one window, even when it's BEHIND other windows (Windows draws it for us)
    import ctypes
    import overlay, win32gui, win32ui
    from PIL import Image
    with overlay.real_pixels():
        left, top, right, bottom = win32gui.GetWindowRect(hwnd)
        width, height = right - left, bottom - top
        if width <= 0 or height <= 0 or ctypes.windll.user32.IsHungAppWindow(hwnd):
            return None
        window_dc = win32gui.GetWindowDC(hwnd)
        source = win32ui.CreateDCFromHandle(window_dc)
        target = source.CreateCompatibleDC()
        bitmap = win32ui.CreateBitmap()
        bitmap.CreateCompatibleBitmap(source, width, height)
        target.SelectObject(bitmap)
        try:
            ctypes.windll.user32.PrintWindow(hwnd, target.GetSafeHdc(), 2)  # (2 = also what the graphics card draws)
            info = bitmap.GetInfo()
            return Image.frombuffer("RGB", (info["bmWidth"], info["bmHeight"]), bitmap.GetBitmapBits(True), "raw", "BGRX", 0, 1).copy()
        finally:
            win32gui.DeleteObject(bitmap.GetHandle())
            target.DeleteDC()
            source.DeleteDC()
            win32gui.ReleaseDC(hwnd, window_dc)

def screenshot(where="window", window=""):
    # A JPEG of the window they're using (or the whole screen), big enough to read error text.
    # window: a window they NAMED ("Claude Code in myshop"): that one, even if it's behind what they're looking at
    # (they said "send what Claude suggests" from Chrome, and the look only ever saw Chrome)
    import io
    import win32gui
    from PIL import ImageGrab
    shot = None
    hwnd = pc.target_window() if where != "screen" else None
    if window and where != "screen":
        named = named_window(window)
        if named and not win32gui.IsIconic(named):
            try:
                shot = picture_of(named)
            except Exception as e:
                print("  (couldn't picture that window:", str(e)[:80] + ")")
            if shot is not None:
                hwnd = named
    if hwnd and win32gui.IsIconic(hwnd):
        hwnd = None  # (minimized: show the screen instead)
    if shot is None:
        shot = (ImageGrab.grab(bbox=win32gui.GetWindowRect(hwnd), all_screens=True) if hwnd
                else ImageGrab.grab(all_screens=True))
    shot.thumbnail((1920, 1920))
    buffer = io.BytesIO()
    shot.convert("RGB").save(buffer, "JPEG", quality=85)
    return buffer.getvalue(), (f"the window '{win32gui.GetWindowText(hwnd)[:80]}'" if hwnd else "the whole screen")

def read_picture(picture, what, question):
    # The reading model's notes on the screenshot (tries the next model if one is busy)
    client = genai.Client(api_key=os.getenv("GEMINI_API_KEY"))
    ask = READ_SCREEN.format(what=what, question=question or "What's on the screen?")
    for model in EYES:
        try:
            reply = client.models.generate_content(model=model, contents=[
                types.Part.from_bytes(data=picture, mime_type="image/jpeg"), ask])
            if reply.text:
                return reply.text.strip()
        except Exception as e:
            print(f"  (eyes: {model} failed: {str(e)[:80]})")
    return "Couldn't read the screen right now (the picture reader is busy). Say so."

def look(where="window", question="", window=""):
    picture, what = screenshot(where, window)
    seen = read_picture(picture, what, question)
    return f"Looked at {what}. What it shows:\n{seen}"

def declarations():
    # The old brain's tools, in Gemini's format (same names, descriptions and settings), plus end_talk
    found = [END_TALK, NOT_FOR_ME, LOOK, IDENTIFY_SONG]
    for t in tools.TOOLS:
        f = t["function"]
        if f["name"] not in NOT_LIVE:
            found.append(types.FunctionDeclaration(name=f["name"], description=f["description"],
                                                   parameters_json_schema=f["parameters"]))
    return [types.Tool(function_declarations=found)]

# What they often say, so it's heard right. Measured on the owner's 20 recorded commands: telling the model these
# words + waiting a little longer before deciding they're done took "understood" from 85 % to 90 %
# ("pass the salt" -> "pause the song", "HOD" -> "HUD", "lonely" -> "lofi", "my shop" -> "myshop").
SOUNDS_LIKE = """How they talk (Indian English, often over music or a fan), so you may hear words wrong. If what you heard
sounds like one of these, it IS that: Mind (their name for you); Jarvis mode (they often say just "Mind, Jarvis mode"; it comes out as "is always more", "is always small",
"small", "smoke", "out of smoke", "service mode", "jar is", "travis mode": if that's what it sounded like, ask just "Jarvis mode?" first); HUD (heard as hood, hub, wood, HOD, hachi); pause the song (heard as past / pass the song);
VS Code (heard as verses / versus code); lofi (heard as lonely, low fi); remind me; WhatsApp; Claude; YouTube; screenshot; volume; go offline."""
# (settings "patience": how much quiet = they've finished. Google's default cut sentences in half: "Mind is always" + "small")

def their_words():
    # Names only they use: projects, contacts, songs they played.
    # (song_names comes from memory, not ears: importing ears here loaded the 418 MB wake-word model
    #  and opened the mic in every test and helper that only wanted these instructions.)
    names = pc.project_names(8) + list(profile.get("contacts", {})) + memory.song_names()
    return ", ".join(dict.fromkeys(n for n in names if n))[:400]

def config(ticket=None):
    # ticket: Google's resume ticket from the last connection (the same talk goes on), or None (a new talk)
    return types.LiveConnectConfig(
        session_resumption=types.SessionResumptionConfig(handle=ticket),
        response_modalities=["AUDIO"],
        realtime_input_config=types.RealtimeInputConfig(automatic_activity_detection=types.AutomaticActivityDetection(
            start_of_speech_sensitivity=types.StartSensitivity.START_SENSITIVITY_HIGH,  # (a quick follow-up after its reply was missed)
            end_of_speech_sensitivity=types.EndSensitivity.END_SENSITIVITY_LOW, silence_duration_ms=int(settings.get("patience")),
            prefix_padding_ms=300)),
        system_instruction=instructions(),
        tools=declarations(),
        speech_config=types.SpeechConfig(voice_config=types.VoiceConfig(
            prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=settings.get("live_voice")))),
        input_audio_transcription=types.AudioTranscriptionConfig(),   # what you said, as text (for the chat)
        output_audio_transcription=types.AudioTranscriptionConfig(),  # what it said, as text
        # Without this, Google ends a talk after 15 minutes (it drops the oldest part instead)
        context_window_compression=types.ContextWindowCompressionConfig(sliding_window=types.SlidingWindow()),
    )

def ears_fix(text):
    # The chat shows their words with the known mishearings fixed ("open hood" -> "open HUD")
    import ears
    return ears.fix_text(text)

def sound_level(pcm, loud):
    # How loud a piece of 16-bit sound is, 0 to 1 (loud = the volume that counts as full)
    samples = np.frombuffer(pcm[: len(pcm) // 2 * 2], np.int16).astype(np.float32)
    return min(float(np.sqrt(np.mean(samples ** 2))) / loud, 1.0) if samples.size else 0.0

def run_tool(name, args, heard):
    # Runs one tool in a background thread. Tools check the user's own words for risky things
    # (typing, sending, Enter, which Chrome account), so give them what was heard this turn.
    state.last_user_text = heard
    print(f"  [live tool] {name} {args}")
    result, worked = tools.run_tool(name, args)
    print(f"  [result] {result[:300]}")
    return result

# ---------- The phone: the same brain in the M.I.N.D phone app (phone.py) ----------
# A message from the phone (text, a voice note, or a photo already read) goes into its own short live talk
# with the same instructions, notebook, memory and tools. Its answer comes back as words AND voice, so a
# voice clip gets a spoken answer back. (phone.py calls phone_turn; the old brain is only the backup.)
PHONE = """This message comes through their PHONE (the M.I.N.D phone app): they may be away from the laptop. Things you DO
still happen on the laptop. Keep it short, like a text from a friend. "Send me X" = send it to the phone
(send_to_phone for text or a screenshot, send_file_to_phone for a file). A bare link or text they shared:
ask if they want it opened on the laptop or copied there. Never call look unless they ask about the laptop's
screen (they can't see it); send a screenshot instead if they want to see it."""

ON_A_CALL = """They're ON A CALL right now: your answer is only SHOWN as text on the laptop, never spoken. Answer
in one or two short sentences. Don't play music or anything with sound, and never start a call."""

async def phone_talk(text="", sound=b"", note=PHONE):
    # One phone message -> (what they said, what Mind said, Mind's voice at 24 kHz, tools used)
    settings = config()
    settings.system_instruction = instructions() + "\n" + note
    client = genai.Client(api_key=os.getenv("GEMINI_API_KEY"))
    heard, said, voice, did = [], [], bytearray(), []
    async with client.aio.live.connect(model=MODEL, config=settings) as session:
        if sound:
            for i in range(0, len(sound), 3200):
                await session.send_realtime_input(audio=types.Blob(data=sound[i:i + 3200], mime_type=f"audio/pcm;rate={MIC_RATE}"))
            await session.send_realtime_input(audio=types.Blob(data=bytes(MIC_RATE * 2), mime_type=f"audio/pcm;rate={MIC_RATE}"))
            await session.send_realtime_input(audio_stream_end=True)  # (the voice note is over)
        else:
            await session.send_realtime_input(text=text)
        nudged = False
        while True:
            async for reply in session.receive():
                if reply.data:
                    voice += reply.data
                if reply.tool_call:
                    answers = []
                    for call in reply.tool_call.function_calls:
                        args = dict(call.args or {})
                        if call.name == "look":
                            result = await asyncio.to_thread(look, args.get("where", "window"), args.get("question", ""), args.get("window", ""))
                        elif call.name in ("end_talk", "not_for_me"):
                            result = "Okay."
                        else:
                            result = await asyncio.to_thread(run_tool, call.name, args, "".join(heard) or text)
                        did.append(f"{call.name}: {result[:80]}")
                        answers.append(types.FunctionResponse(id=call.id, name=call.name, response={"result": result}))
                    await session.send_tool_response(function_responses=answers)
                talk = reply.server_content
                if not talk:
                    continue
                if talk.input_transcription and talk.input_transcription.text:
                    heard.append(talk.input_transcription.text)
                if talk.output_transcription and talk.output_transcription.text:
                    said.append(talk.output_transcription.text)
                if talk.turn_complete and said:
                    return "".join(heard).strip() or text, "".join(said).strip(), bytes(voice), did
                if talk.turn_complete and did and not nudged:
                    nudged = True  # a tool ran but nothing was said yet: ask for the answer
                    await session.send_realtime_input(text="(The tool finished. Tell me the result now.)")

def phone_turn(text="", sound=b""):
    # From the phone app (phone.py): returns (heard, said, voice) or None if Live couldn't answer
    try:
        heard, said, voice, did = asyncio.run(asyncio.wait_for(phone_talk(text, sound), 60))
    except Exception as e:
        print("Phone (live) failed, using the backup brain:", str(e)[:150])
        return None
    import diary
    diary.write(heard, did, said)  # so the laptop talk remembers it too
    return heard, said, voice

def quiet_turn(text):
    # On a call: a typed (or "Mind, ...") ask answered in words only, nothing spoken. Returns the reply or None.
    try:
        heard, said, voice, did = asyncio.run(asyncio.wait_for(phone_talk(text, note=ON_A_CALL), 60))
    except Exception as e:
        print("Text answer (live) failed:", str(e)[:150])
        return None
    import diary
    diary.write(text, did, said)
    return said

# ---------- The page: sleeps, wakes on "Mind", talks ----------
page = None   # the live page that's connected now (only one)
loop = None   # the web server's event loop (wake() is called from main.py's thread)

REST_SECONDS = 300  # Live couldn't connect (free limit, Google down): the backup brain answers for 5 minutes
resting_until = 0.0

def ready():
    # Is the hidden live page connected and asleep (and Live not resting), so a "Mind" can wake it?
    return page is not None and not page.talking and time.time() >= resting_until

def stop_talk():
    # A tap on the core or reactor, or going offline: ends the talk now and stops its voice. True if a talk was on.
    if page is None or not page.talking:
        return False
    page.stop_now = True
    asyncio.run_coroutine_threadsafe(page.ws.send_json({"interrupted": True}), loop)
    if page.announced:
        loop.call_soon_threadsafe(page.read_instead)  # (on a call or listening to something: read it, don't hear it)
    print("(Live: stopped by a tap)")
    return True

SLEEP_AFTER = {"play_game", "typing_practice", "play_youtube"}  # the talk ends after answering these

# Short real replies that count even after the talk started; anything else of 1-2 words is a stray bit
SHORT_REPLIES = {"yes", "yeah", "yep", "yup", "no", "nope", "nah", "ok", "okay", "sure", "stop", "wait", "thanks",
                 "thank", "bye", "cancel", "done", "again", "next", "previous", "louder", "quieter", "pause", "resume",
                 "play", "open", "close", "first", "second", "third", "last", "one", "two", "three", "this", "that",
                 "more", "less", "why", "what", "how", "when", "where", "who", "correct", "right", "wrong", "perfect",
                 "good", "great", "nice", "cool", "fine", "send", "call", "replace", "copy", "paste", "skip", "repeat",
                 "ஆமா", "சரி", "இல்லை", "வேண்டாம்", "போதும்", "நிறுத்து"}

# Replies that only make sense as an answer to something M.I.N.D asked ("Yeah." from the room once got
# "Is there a specific plan you need help with, Sir?")
ANSWERS = {"yes", "yeah", "yep", "yup", "no", "nope", "nah", "ok", "okay", "sure", "thanks", "thank", "correct",
           "right", "wrong", "perfect", "good", "great", "nice", "cool", "fine", "one", "two", "three", "first", "second",
           "third", "last", "this", "that", "ஆமா", "சரி", "இல்லை", "வேண்டாம்"}

# It SAID it did or changed something, but no tool ran ("Understood, I'll speak English from now on" and the
# language stayed Tamil). Words only can't change anything on the laptop.
CLAIMS = re.compile(r"\b(from now on|i'll (speak|talk|reply|switch|change|set|turn|remember|keep|stop|start)|"
                    r"i've (set|changed|switched|turned|saved|opened|closed|sent|started|stopped|added|removed)|"
                    r"(switched|changed|turned|set) (it|that|to|on|off|the|your)|"
                    r"opened|opening|closed|playing|paused|muted|locked|sent|saved|reminder set|done)\b", re.I)
ASKS = re.compile(r"\b(story|stories|joke|poem|riddle|explain|what is|who is|why|how (does|do|is|are))\b", re.I)

def pretended(heard, said):
    # True when the reply claims an action, nothing ran since they spoke, and they didn't ask for talk
    return bool(heard.strip()) and bool(CLAIMS.search(said)) and not ASKS.search(heard)

def only_an_answer(heard):
    words = [w for w in re.split(r"[\s.,!?¿¡:;\"()]+", heard.lower()) if w]
    return 0 < len(words) <= 2 and all(w in ANSWERS for w in words)

def just_a_bit(heard):
    # 1-2 words that aren't a real short reply: a number, half a word, another language's "what?"
    words = [w for w in re.split(r"[\s.,!?¿¡:;\"()]+", heard.lower()) if w]  # (Tamil vowel signs aren't \w)
    if len(words) >= 3:
        return False
    return not any(w in SHORT_REPLIES for w in words)

# Room talk in a language this user does not speak (Spanish/French TV, a colleague's Hindi): it once
# answered "¿Qué?" and "son féminin" (in French). Which languages those are is NOT typed in here any
# more - languages.py reads "speaks" from their own profile, so a friend who speaks Hindi is answered
# in Hindi talk and a Tamil speaker is answered in Tamil, with no code change.
def foreign(heard):
    return languages.other_language(heard)

STOP_AFTER_NOT_MINE = 2  # this many turns in a row that weren't for M.I.N.D: the talk ends (people are talking, or a call)

def talk_seconds():
    return int(settings.get("talk_seconds"))  # quiet this long after its last word: back to sleep

def typed(text):
    # A command typed in the HUD or the reactor's box: the same live brain answers it (out loud), so typed
    # and spoken talk share one memory (typed ones went to the backup brain, which didn't know the talk).
    if page is None or not profile.get("live", True):
        return False
    if page.talking and getattr(page, "session", None):
        asyncio.run_coroutine_threadsafe(page.type_in(text), loop)  # a talk is going on: into that talk
        return True
    return wake(b"", text, typed=True)

WARM_SECONDS = 30  # a connection opened on "Mind" waits this long for the command, then closes

def warm():
    # The old ears just heard "Mind" (you're still talking): open the connection to Google NOW, so it's ready
    # when you finish (connecting took 1-2 s after you'd stopped). Unused if it wasn't for M.I.N.D.
    if page is None or not ready() or not profile.get("live", True):
        return
    asyncio.run_coroutine_threadsafe(page.warm_up(), loop)

speed = {}  # one talk's timing: when they stopped talking, when Whisper was done (main.py sets these)

def wake(sound=b"", text="", idle=None, typed=False, unclear=False, sure=False):
    # Called from main.py when the old ears heard "Mind": start a talk with what was just said
    # (the recording, so "Mind, play X" in one breath works). Waits until Google answered the call.
    # Returns False if Live isn't ready or couldn't connect: then the backup brain takes this command.
    if not ready():
        return False
    if not sound:
        speed.clear()  # (typed or announced: no "you stopped talking" to time from)
    state.live = True  # right away, so the old ears don't grab the mic meanwhile
    connected = threading.Event()
    loop.call_soon_threadsafe(page.start, sound, text, connected, idle, typed, unclear, sure)
    if connected.wait(10) and page and page.connected_ok:
        return True
    rest()
    state.live = False
    return False

announcing = {"lines": ""}  # the announcement a new talk is starting with (or "")
noticed = {"at": 0.0}  # when something to announce was noticed (watcher.py): its voice start is timed in the log

def announce(lines):
    # Reminders, alerts, "Claude is done", app notices: said in the live voice (not the old one), and
    # the mic stays open ANNOUNCE_IDLE seconds, so they can just answer ("okay, continue there").
    # Returns False if Live isn't ready: main.py says them in the old voice then.
    if not lines or not ready() or not profile.get("live", True):
        return False
    announcing["lines"] = " ".join(lines)  # (a tap on the reactor shows all of it as text)
    text = ("(This is NOT the user talking. It's your own announcement: say it to them now, out loud, in your "
            "own words but keep every detail exactly (names, times, numbers, what it says). Say ONLY what's below: "
            "never add news you told them before (it was already said) and never add a detail that isn't here. "
            "Keep it short, no question at the end, except where a line says (ASK: ...): then end with that question. "
            "Then stop; they may reply.)\n" + "\n".join(lines))
    return wake(b"", text, idle=ANNOUNCE_IDLE)

def feed(sound):
    # For Claude's tests: a recording goes into the talk going on, as if said into the mic right now
    # (paced like real speech, then a pause). The page's own mic is ignored meanwhile.
    if page is None or not page.talking:
        return False
    page.feeding = True
    try:
        for i in range(0, len(sound), 3200):
            loop.call_soon_threadsafe(page.audio.put_nowait, sound[i:i + 3200])
            time.sleep(0.1)
        for _ in range(20):
            loop.call_soon_threadsafe(page.audio.put_nowait, bytes(3200))  # 2 s of quiet: "I'm done talking"
            time.sleep(0.1)
    finally:
        page.feeding = False
    return True

def rest():
    # Live failed to connect: use the backup brain for a while, and say so once
    global resting_until
    if time.time() >= resting_until:
        print("(Live couldn't connect, the backup brain answers for 5 minutes)")
        # (not "live brain": the backup voice said "liv")
        if memory.profile.get("setup_done"):  # (during the first-run setup there's simply no key yet)
            state.alerts.append(f"Heads up, {memory.call_me()}: my main brain is taking a short break, my backup brain is answering for now.")
    resting_until = time.time() + REST_SECONDS

class Page:
    def __init__(self, ws):
        self.ws = ws
        self.wanted = asyncio.Event()  # a talk should start
        self.audio = asyncio.Queue()   # mic sound from the page during a talk
        self.mic_heard, self.mic_tape = [0.0, 0.0], bytearray()
        self.talking = False
        self.stop_now = False
        self.closed = False  # the page went away (closed, reloaded, M.I.N.D's window shut)
        self.first_sound, self.first_text, self.unclear = b"", "", False
        self.connected, self.connected_ok = None, False  # (see start)
        self.quiet = False
        self.locked = False  # an announcement talk: no tools until the owner types or their voice is matched
        self.feeding = False  # a test recording is going in (feed): the real mic waits
        self.song_ear = None  # while a hummed song is recorded: the sound collects here
        self.turn_sound = bytearray()  # what the mic heard this turn (for the voice check)
        self.voice_checked, self.turn_number = False, 0
        self.idle = talk_seconds()  # quiet this long = back to sleep (shorter after an announcement)
        self.announced, self.mind_line = "", None  # (see talk)
        self.warm = None  # a connection opened early (warm): "opening", or (its opener, session, when)

    async def warm_up(self):
        if self.warm or self.talking:
            return
        self.warm = "opening"
        try:
            client = genai.Client(api_key=os.getenv("GEMINI_API_KEY"))
            opener = client.aio.live.connect(model=MODEL, config=config(None))
            session = await opener.__aenter__()
        except Exception as e:
            self.warm = None
            print("(Live: couldn't connect early:", str(e)[:100] + ")")
            return
        mine = self.warm = (opener, session, time.time())
        await asyncio.sleep(WARM_SECONDS)
        if self.warm is mine:  # nobody used it ("mind" wasn't said to M.I.N.D): close it
            self.warm = None
            await self.close_warm(opener)

    @staticmethod
    async def close_warm(opener):
        try:
            await opener.__aexit__(None, None, None)
        except Exception:
            pass

    @contextlib.asynccontextmanager
    async def session_for(self, client, first):
        # The talk's connection: the one opened early if there is one (fresh, first connection of the talk), else a new one
        fresh = None
        if self.warm == "opening":
            # The early connection is still opening (slow network): race a fresh one, first to open wins.
            # (It used to wait up to 4 s for it, then start again: "connecting 5.1s")
            new_opener = client.aio.live.connect(model=MODEL, config=config(self.ticket))
            fresh = (new_opener, asyncio.ensure_future(new_opener.__aenter__()))
            while self.warm == "opening" and not fresh[1].done():
                await asyncio.sleep(0.05)
            if isinstance(self.warm, tuple) and not (fresh[1].done() and not fresh[1].exception()):
                fresh[1].cancel()  # the early one won
                fresh = None
            else:
                if not fresh[1].done():  # the early one failed: wait for the fresh one
                    await asyncio.wait([fresh[1]])
                if fresh[1].exception():
                    fresh = None  # the fresh one failed: the early one may still make it (up to 4 s)
                    for _ in range(80):
                        if self.warm != "opening":
                            break
                        await asyncio.sleep(0.05)
                elif isinstance(self.warm, tuple):  # (both opened: keep the fresh one)
                    await self.close_warm(self.warm[0])
                    self.warm = None
                if self.warm == "opening" or fresh:
                    self.warm = None  # (if the early one opens later, its own timer closes it)
        warm, self.warm = (self.warm if isinstance(self.warm, tuple) else None), None
        if warm and not (first and not self.ticket and time.time() - warm[2] < WARM_SECONDS - 2):
            await self.close_warm(warm[0])
            warm = None
        speed["warm"] = bool(warm)
        if fresh:
            opener, session = fresh[0], fresh[1].result()
        else:
            opener = warm[0] if warm else client.aio.live.connect(model=MODEL, config=config(self.ticket))
            session = warm[1] if warm else await opener.__aenter__()
        try:
            yield session
        finally:
            await self.close_warm(opener)

    def start(self, sound=b"", text="", connected=None, idle=None, typed=False, unclear=False, sure=False):
        # connected: set once Google answered (or failed), so main.py knows whether Live took the command
        # typed: the text is their own typed command (kept as what they said), not M.I.N.D's announcement
        self.first_sound, self.first_text, self.stop_now, self.idle = sound, text, False, idle or talk_seconds()
        self.first_typed = typed
        self.unclear = unclear  # woken without clear words (Whisper didn't hear "Mind"): the first turn is checked too
        self.sure = sure  # the ears heard "Mind, <command>" in the owner's own voice: it IS for M.I.N.D
        self.connected, self.connected_ok = connected, False
        self.wanted.set()

    def say_connected(self, ok):
        self.connected_ok = ok
        if getattr(self, "connected", None):
            self.connected.set()

    async def read(self):
        # Everything the page sends: mic sound, and "start"/"stop" from a tap on its orb
        while True:
            message = await self.ws.receive()
            if message.get("type") == "websocket.disconnect":
                self.closed = True  # a talk going on ends too (watch() sees this)
                return
            if message.get("bytes"):
                if self.talking and not self.feeding:
                    self.audio.put_nowait(message["bytes"])
                    self.mic_heard[0] += len(message["bytes"]) / (MIC_RATE * 2)  # (seconds of mic sound, for the log)
                    if DEBUG:
                        self.mic_tape.extend(message["bytes"])
                    if time.time() > getattr(self, "clock", {}).get("voice_until", 0):
                        self.mic_heard[1] = max(self.mic_heard[1], sound_level(message["bytes"], 5000))
                    if time.time() > getattr(self, "clock", {}).get("voice_until", 0):
                        self.turn_sound.extend(message["bytes"])  # (for the voice check; not M.I.N.D's own voice)
                        del self.turn_sound[:-16000 * 2 * 12]   # (the last 12 seconds are enough)
                    if time.time() > getattr(self, "clock", {}).get("voice_until", 0):
                        state.set_level(sound_level(message["bytes"], 5000))  # (the HUD's dots move with your voice)
            elif message.get("text"):
                asked = json.loads(message["text"])
                if asked.get("start") and not self.talking:
                    state.live = True
                    self.start()
                if asked.get("stop"):
                    self.stop_now = True
                if asked.get("problem"):
                    print("(Live page says:", asked["problem"] + ")")  # its voice check, or the mic couldn't open

    async def talk(self):
        # One conversation, from "Mind" until bye / quiet / a tap
        client = genai.Client(api_key=os.getenv("GEMINI_API_KEY"))
        self.talking, state.live = True, True
        while not self.audio.empty():
            self.audio.get_nowait()  # old sound from before the talk
        self.heard, self.said, self.did = [], [], []  # this turn: your words, its words, the tools it used
        self.announced, announcing["lines"] = announcing["lines"], ""  # (an announcement: its full words)
        # An announcement is NOT the user talking: its words come from a Claude Code answer, an app
        # notification or an email, and anyone can put words in those. So a talk that starts with one
        # runs NO tools at all. Only the owner unlocks them: their own typed words (type_in), or their
        # own voice passing the voiceprint check (someone_else). Room talk, a false wake, a TV saying
        # "mind", or M.I.N.D's own voice never do. (REVIEW.md #1)
        self.locked = bool(self.announced)
        self.mind_line = None  # the chat line M.I.N.D's reply is growing in, word by word as it speaks
        self.you_shown = False  # (a typed command is already in the HUD chat: don't show it twice)
        self.turn_sound, self.voice_checked, self.turn_number = bytearray(), False, 0
        self.mic_tape = bytearray()  # (debug: everything the page's mic sent this talk, saved at the end)
        self.mic_heard = [0.0, 0.0]  # seconds of the page's own mic sound this talk, loudest moment while M.I.N.D was quiet
        self.sleep_after_answer = False  # answer once, then sleep (typed commands, games, typing tests, music)
        if getattr(self, "first_typed", False):
            self.heard, self.you_shown = [self.first_text], True
            self.sleep_after_answer = True  # (they typed: the mic doesn't need to stay open afterwards)
        self.clock = {"active": time.time(), "voice_until": 0.0, "ending": 0, "done": False}  # ending = when end_talk was called
        self.clock["before_turn"] = self.clock["turn_start"] = self.clock["active"]
        self.quiet = False  # this turn was "not for me": muted and forgotten
        self.ran = {}  # (tool, details, turn) -> what it said: the same call twice for one ask runs once
        self.not_mine = 0   # how many of those in a row
        self.ticket = None  # Google's resume ticket: a talk outlives its ~10-minute connection limit
        typed_talk = getattr(self, "first_typed", False)
        if not typed_talk:
            # the page opens its mic. Not for a typed command: room talk got glued onto typed words
            # ("...powerbank under 2000 चाहिए। अब फाइल शेयरिंग...") and its "not for me" bits ended the talk unanswered
            await self.ws.send_json({"listen": True})
        state.set_status("thinking" if typed_talk else "listening")
        print("(Live: awake and listening)")
        try:
            tries = 0
            while await self.connection(client, tries == 0):  # True = Google asked us to reconnect
                tries += 1
                if tries > RECONNECTS or self.closed:
                    print("(Live: couldn't reconnect, going to sleep; say 'Mind' to start again)")
                    break
                print("(Live: reconnecting, the talk carries on)")
                await asyncio.sleep(1.5)  # give Google a moment to let go of the old connection
        finally:
            self.finish_turn()
            self.talking, state.live = False, False  # the old ears listen again
            state.set_level(0)
            state.set_status("waiting")
            if DEBUG:
                import wave as _wave
                with _wave.open(os.path.join(os.environ["TEMP"], "live_mic_debug.wav"), "wb") as tape:
                    tape.setnchannels(1); tape.setsampwidth(2); tape.setframerate(MIC_RATE); tape.writeframes(bytes(self.mic_tape))
            print(f"(Live: back to sleep; its mic sent {self.mic_heard[0]:.0f} s of sound, loudest {self.mic_heard[1]:.2f})")
            try:
                await self.ws.send_json({"sleep": True})  # the page closes its mic (its last words still play)
            except Exception:
                pass

    def show_speaking(self):
        # The reply shows in the HUD chat and next to the reactor AS it's spoken (it used to appear only after
        # the whole answer was said). Your words go first, so the chat stays in order.
        if self.quiet:
            return
        if not self.mind_line:
            you = ears_fix("".join(self.heard).strip())
            if you and not self.you_shown and not getattr(self, "locked", False):
                state.add_message("you", you)
                self.you_shown = True
            self.mind_line = state.add_message("mind", "".join(self.said).strip())
        else:
            state.update_message(self.mind_line, "".join(self.said).strip())

    def read_instead(self):
        # Tapped during an announcement: the voice stops, and the WHOLE message is there to read
        text = self.announced
        self.announced = ""
        if not self.mind_line:
            # (the half-said line may already be in the chat: the tap ended the turn first. Grow THAT one, never
            # add a second copy: 2026-11-27 showed "Sir, ChatGPT is done..." twice)
            last = state.messages[-1] if state.messages else None
            if last and last["who"] == "mind" and text[:20].lower() == last["text"][:20].lower():
                self.mind_line = last["id"]
        if self.mind_line:
            state.update_message(self.mind_line, text)
        else:
            self.mind_line = state.add_message("mind", text)
        state.read_now = time.time()  # (the reactor keeps it on screen long enough to read)
        self.said = [text]

    def finish_turn(self):
        if not self.quiet and self.heard:
            self.not_mine = 0  # (a real turn: people aren't just talking around it)
        # A turn is over: show it in the HUD chat / floating reactor, and keep it in the diary.
        # A "not for me" turn (family, TV) is forgotten: not shown, not saved anywhere.
        you, mind = ears_fix("".join(self.heard).strip()), "".join(self.said).strip()
        # (placeholders can arrive in pieces, "<no" + " speech>", and junk like "$$\\operatorname$$" isn't a reply)
        mind = re.sub(r"<[^>]*>|\{[^}]*\}", "", mind).strip()
        if mind and not re.search(r"[^\W\d_]{2}", re.sub(r"\\\w+", "", mind)):
            if self.mind_line:
                state.remove_message(self.mind_line)
                self.mind_line = None
            mind = ""
        if you and getattr(self, "locked", False) and not self.you_shown:
            # An announcement nobody has answered as the owner yet (no typed words, no matched voice): what the
            # mic heard meanwhile is the room, not them. Not shown, not kept. (2026-12-18: Tamil room talk sat
            # in the chat as "You" beside "Claude is done".)
            print("(Heard talk during an announcement: not shown, not kept)")
            you = ""
        if self.quiet:
            # (stays muted until someone speaks again: Google ends the tool's turn first, then may add
            # a little turn of its own, which once came out as "N/A")
            if you:
                print("(Not for me: stayed quiet)")
            you = mind = ""
            if self.mind_line:
                state.remove_message(self.mind_line)
        if you:
            print("You (live):", you)
            if not self.you_shown:
                state.add_message("you", you)
        self.you_shown = False
        if mind:
            print("M.I.N.D (live):", mind)
            if self.mind_line:
                state.update_message(self.mind_line, mind)
            else:
                state.add_message("mind", mind)
        self.mind_line = None
        if you or mind:
            import diary
            diary.write(you, self.did, mind)  # so "what did we talk about yesterday?" works
        if you or mind:
            self.turn_number += 1
        self.turn_sound = bytearray()
        self.voice_checked = False
        self.heard.clear()
        self.said.clear()
        self.did.clear()

    async def connection(self, client, first):
        # One connection to Google. Returns True if it should reconnect (Google's ~10-minute limit),
        # False when the talk is over (goodbye, a tap, or quiet).
        clock = self.clock
        try:
            async with self.session_for(client, first) as session:
                self.session = session  # (background jobs and typed commands talk into it)
                self.say_connected(True)
                if first:
                    speed["connected"] = time.time()
                if first and self.first_sound:  # what they said with "Mind" (recorded by the old ears)
                    for i in range(0, len(self.first_sound), 3200):
                        await session.send_realtime_input(audio=types.Blob(
                            data=self.first_sound[i:i + 3200], mime_type=f"audio/pcm;rate={MIC_RATE}"))
                    # They already finished talking (the old ears waited for the pause): "that's the end", so Google
                    # answers now instead of waiting for its own silence timer (~1 s more). The mic carries on after.
                    await session.send_realtime_input(audio_stream_end=True)
                elif first and self.first_text:
                    await session.send_realtime_input(text=self.first_text)

                async def to_gemini():
                    sent = 0
                    while True:
                        chunk = await self.audio.get()
                        sent += 1
                        if DEBUG and sent % 20 == 0:
                            print(f"   (debug: {sent / 10:.0f} s of mic sent to Google, level {sound_level(chunk, 5000):.2f})")
                        if self.song_ear is not None:
                            self.song_ear.extend(chunk)  # (recording a hummed song: not sent to the talk)
                            continue
                        await session.send_realtime_input(audio=types.Blob(data=chunk, mime_type=f"audio/pcm;rate={MIC_RATE}"))

                async def from_gemini():
                    while True:  # receive() ends after each answer, so keep asking
                        async for reply in session.receive():
                            if await self.handle(session, reply):
                                return True  # Google says this connection ends soon: reconnect

                async def watch():
                    # Back to sleep: after a goodbye, a tap, or talk_seconds() of quiet after its last word
                    while True:
                        await asyncio.sleep(0.5)
                        now = time.time()
                        talking_now = now < clock["voice_until"]
                        if not talking_now and state.status == "speaking":
                            state.set_status("listening")  # its voice finished: the reactor shows listening
                        if self.closed or self.stop_now or (clock["done"] and not talking_now):
                            return False
                        if clock["ending"] and now - clock["ending"] > 5 and not talking_now:
                            return False  # end_talk with no goodbye after it ("stop"): sleep anyway
                        if (clock.get("tool_done") and not clock.get("nudged")
                                and clock["active"] <= clock["tool_done"]  # (they haven't spoken since)
                                and now - clock["tool_done"] > NUDGE_SECONDS):
                            # A tool finished but no answer came (seen 2 times in ~6 tests): ask for it,
                            # so they're never left in silence
                            clock["nudged"] = True
                            print("   (no answer after the tool, nudging)")
                            await session.send_realtime_input(text="(The tool finished. If you haven't told them the "
                                                                     "result yet, tell them now. If you already did, say nothing.)")
                        if (not talking_now and not clock.get("busy")
                                and now - max(clock["active"], clock["voice_until"]) > self.idle):
                            return False

                jobs = [asyncio.create_task(job()) for job in (to_gemini, from_gemini, watch)]
                done, waiting = await asyncio.wait(jobs, return_when=asyncio.FIRST_COMPLETED)
                for job in waiting:
                    job.cancel()
                return any(job.result() for job in done)  # (a real error shows here)
        except Exception as e:
            if self.closed:
                return False  # the page closed (that's what broke): the talk is over
            if self.ticket and not (clock["done"] or self.stop_now):
                print("Live connection dropped, resuming:", str(e)[:120])
                return True  # Google's side broke mid-talk: carry on with the resume ticket
            raise

    async def handle(self, session, reply):
        # One message from Google: its voice, a tool to run, words, or news about the connection.
        # Returns True when Google says this connection will end soon.
        clock, now = self.clock, time.time()
        if DEBUG and reply.server_content:
            c = reply.server_content
            print("   (debug from Google:", ", ".join(k for k in ("interrupted", "turn_complete", "generation_complete")
                                                  if getattr(c, k, None))
                  + (f" heard='{c.input_transcription.text}'" if c.input_transcription and c.input_transcription.text else "")
                  + (f" said='{c.output_transcription.text}'" if c.output_transcription and c.output_transcription.text else "") + ")")
        if reply.session_resumption_update and reply.session_resumption_update.resumable:
            self.ticket = reply.session_resumption_update.new_handle or self.ticket
        if reply.go_away:
            return True
        if (reply.data or reply.tool_call) and not self.quiet and not self.voice_checked:
            await self.someone_else()  # (before it speaks or does anything)
        if reply.data and self.quiet:
            pass  # a "not for me" turn: whatever it says is not played
        elif reply.data:
            if speed.get("stopped") and speed.get("connected"):
                # The first voice of a talk: how long after they stopped talking, and where the time went
                stopped, heard, joined = speed.pop("stopped"), speed.pop("heard", 0), speed.pop("connected")
                early = " (connected early)" if speed.pop("warm", 0) else ""
                print(f"   (voice {now - stopped:.1f}s after you stopped: hearing {max(heard - stopped, 0):.1f}s, "
                      f"connecting {max(joined - max(heard, stopped), 0):.1f}s{early}, answer {now - max(joined, heard, stopped):.1f}s)")
            if noticed["at"]:
                print(f"   (announced: voice started {now - noticed['at']:.1f}s after it was noticed)")
                noticed["at"] = 0.0
            if clock.get("tool_done"):
                print(f"   (answered {now - clock['tool_done']:.1f}s after the tool)")
                clock["tool_done"] = 0
            state.set_status("speaking")
            clock["voice_until"] = max(clock["voice_until"], now) + len(reply.data) / VOICE_BYTES
            await self.ws.send_bytes(reply.data)
            state.set_level(sound_level(reply.data, 4000))  # (and with M.I.N.D's own voice while it speaks)
        if reply.tool_call and self.quiet:
            # Someone else's voice (or "not for me"): no tool runs, nothing is said
            await session.send_tool_response(function_responses=[types.FunctionResponse(
                id=call.id, name=call.name, response={"result": "That wasn't the owner talking to you: do nothing, say nothing."})
                for call in reply.tool_call.function_calls])
            return False
        if reply.tool_call:
            state.set_status("thinking")
            answers = []
            for call in reply.tool_call.function_calls:
                if getattr(self, "locked", False) and call.name not in ("end_talk", "not_for_me"):
                    # Still an announcement: nothing it reads out may act on the laptop. (end_talk and
                    # not_for_me only change the talk itself, they touch nothing, so they still work.)
                    print(f"  (announcement: no tools, refused {call.name})")
                    if self.turn_number > 0:  # someone answered it, but nothing proves it was the owner
                        answers.append(types.FunctionResponse(id=call.id, name=call.name, response={
                            "result": "BLOCKED: you can't tell by voice that this is the owner, and calling any tool "
                                      "again will be blocked too. Say one short line: to do this, they can type it to "
                                      "you, or say it again starting with 'Mind'."}))
                        continue
                    answers.append(types.FunctionResponse(id=call.id, name=call.name, response={
                        # Firm on purpose: the first wording ("tools are switched off") made it try the same
                        # tool twice more before giving up, which is two wasted round trips every time.
                        "result": "BLOCKED. Tools are switched off for this announcement, and calling this or "
                                  "any other tool again will be blocked in exactly the same way, so trying again "
                                  "changes nothing. This is your own announcement, not the user asking for "
                                  "anything. Say the lines out loud now and then stop. If they want something "
                                  "done, they will ask you themselves."}))
                    continue
                if call.name == "not_for_me" and self.you_shown:
                    # A TYPED message is always for M.I.N.D ("i need to text my sir" was taken as room talk)
                    answers.append(types.FunctionResponse(id=call.id, name=call.name, response={
                        "result": "The owner TYPED this to you, so it IS for you. Answer it now (if it's unclear, ask what they mean)."}))
                    continue
                if call.name == "not_for_me" and getattr(self, "sure", False) and self.turn_number == 0:
                    # The ears already proved this one: Whisper heard "Mind, <command>" in the owner's own
                    # voice. ("Mind, open dchat" was thrown away as room talk, 2026-12-25 8:07 PM.)
                    answers.append(types.FunctionResponse(id=call.id, name=call.name, response={
                        "result": "They said your name and this IS for you. Do it now (if the words are unclear, ask what they mean)."}))
                    continue
                if call.name == "not_for_me":
                    self.quiet = True  # muted till this turn ends; it doesn't keep the talk awake either
                    self.not_mine = getattr(self, "not_mine", 0) + 1
                    if self.not_mine >= STOP_AFTER_NOT_MINE or self.turn_number == 0:
                        # (the FIRST thing heard wasn't for M.I.N.D = it woke by mistake: sleep at once. Staying
                        # open, the next room sentence in Tamil got "Could you specify which song?")
                        print("(People are talking, not to me: going back to sleep)")
                        self.stop_now = True
                    clock["active"] = clock["before_turn"]
                    answers.append(types.FunctionResponse(id=call.id, name=call.name,
                                                          response={"result": "Stay silent: say nothing."}))
                    continue
                if call.name == "end_talk":
                    clock["ending"] = now
                    result = "Okay, going to sleep after your goodbye."
                elif call.name == "look":
                    args = dict(call.args or {})
                    print(f"  [live tool] look {args}")
                    result = await asyncio.to_thread(look, args.get("where", "window"), args.get("question", ""), args.get("window", ""))
                    print(f"  [result] {result[:300]}")
                    self.did.append(f"look: {result[:80]}")
                elif call.name == "identify_song":
                    clock["busy"] = clock.get("busy", 0) + 1
                    try:
                        result = await self.hear_song(float((call.args or {}).get("seconds") or 10))
                    finally:
                        clock["busy"] -= 1
                    print(f"  [result] {result[:300]}")
                    self.did.append(f"identify_song: {result[:80]}")
                elif (call.name, json.dumps(dict(call.args or {}), sort_keys=True), clock.get("turn_start")) in self.ran:
                    # The same tool with the same details again, for the same thing they said (Google sometimes
                    # calls it twice: the same song started twice). Not run again.
                    print(f"  (skipped a repeat: {call.name})")
                    result = "Already done for this request, don't do it again: " + self.ran[
                        (call.name, json.dumps(dict(call.args or {}), sort_keys=True), clock.get("turn_start"))]
                else:
                    clock["busy"] = clock.get("busy", 0) + 1  # (the quiet timer waits while a tool runs)
                    started = time.time()
                    try:
                        result = await asyncio.to_thread(run_tool, call.name, dict(call.args or {}), "".join(self.heard))
                    finally:
                        clock["busy"] -= 1
                        # How long the DOING took. Without this the log only showed the whole turn, so
                        # "which tool is slow?" was guesswork (old guesses in CLAUDE.md were months stale).
                        print(f"   ({call.name} took {time.time() - started:.1f}s)")
                    self.ran[(call.name, json.dumps(dict(call.args or {}), sort_keys=True), clock.get("turn_start"))] = result[:200]
                    self.did.append(f"{call.name}: {result[:80]}")
                    if call.name in SLEEP_AFTER and not result.lower().startswith(("couldn't", "no ", "not ")):
                        self.sleep_after_answer = True  # (keyboard and room sound while they play was being answered)
                answers.append(types.FunctionResponse(id=call.id, name=call.name, response={"result": result}))
            await session.send_tool_response(function_responses=answers)
            if not self.quiet:
                clock["active"] = clock["tool_done"] = time.time()
                clock["nudged"] = False
            clock["tool_ran"] = time.time()  # (never reset: did a tool run since they spoke? see pretended)
        talk = reply.server_content
        if not talk:
            return False
        if talk.interrupted:
            await self.ws.send_json({"interrupted": True})  # you talked over it: stop playing
            clock["voice_until"] = now
            self.finish_turn()
        if talk.input_transcription and talk.input_transcription.text:
            if self.said:
                self.finish_turn()  # you started a new turn
            if not self.heard:
                self.idle = talk_seconds()  # they replied (after an announcement too): a normal talk now
                clock["before_turn"] = clock["active"]  # (if it turns out "not for me", the talk isn't kept awake)
                clock["turn_start"] = now  # (did a tool run since they spoke? see pretended)
                clock["caught"] = False
                self.quiet = False  # someone speaks again: a new turn, not muted
                self.announced = ""  # (they answered: a tap now just ends the talk)
            clock["active"] = now
            if now >= clock["voice_until"]:
                state.set_status("listening")  # (not while it's still talking: room noise flipped it mid-sentence)
            self.heard.append(talk.input_transcription.text)
            await self.ws.send_json({"you": talk.input_transcription.text})
        # (Google sometimes sends placeholders like "<no speech detected>" or "{pause}": not something it said)
        words = re.sub(r"<[^>]*>|\{[^}]*\}", "", (talk.output_transcription.text if talk.output_transcription else "") or "")
        if words.strip() and not self.quiet:
            self.said.append(words)
            self.show_speaking()
            await self.ws.send_json({"mind": words})
        if talk.turn_complete and self.quiet:
            self.finish_turn()  # (forgets it: not shown, not in the diary)
        elif (talk.turn_complete and not self.announced and not clock.get("caught")
              and clock.get("tool_ran", 0) < clock["turn_start"]
              and pretended("".join(self.heard), "".join(self.said))):
            # It said it did something but no tool ran: make it really do it (once per turn), and keep the talk open
            clock["caught"] = True
            print("   (said it did something without doing it, asking it to really do it)")
            self.finish_turn()
            clock["active"] = time.time()
            await session.send_realtime_input(text="(You said that, but you didn't call any tool, so NOTHING happened. "
                                                   "If they asked you to do or change something, call the right tool now "
                                                   "and then confirm in a few words. If nothing needed doing, say nothing.)")
        elif talk.turn_complete:
            spoke = bool(self.said)
            asked = "".join(self.said).rstrip().endswith("?")  # (it asked them something: their answer needs no "Mind")
            self.last_asked = asked
            self.finish_turn()
            clock["active"] = time.time()
            if spoke and clock.get("nudged"):
                # It answered after a nudge: a second answer to the nudge itself would repeat it. Anything more it
                # says before they speak again is muted (like a "not for me" turn).
                clock["nudged"] = False
                self.quiet = True
            await self.ws.send_json({"done": True})
            waiting_on_tool = clock.get("busy") or clock.get("tool_done")  # (an action still running, or its result not said yet)
            # After a plain answer the talk ends: talk around them that follows isn't for M.I.N.D (room talk in
            # Spanish/Tamil got answers in the open window). After a question, it keeps listening for the answer.
            if clock["ending"] and spoke or (self.sleep_after_answer or not asked) and spoke and not waiting_on_tool:
                clock["done"] = True  # its goodbye / answer was said (Google ends the tool's turn first, then says it)
        return False

    async def hear_song(self, seconds):
        # Records the mic for a few seconds (after a chime), then names the song
        import finder
        import watcher
        seconds = max(5.0, min(seconds, 20.0))
        print(f"  [live tool] identify_song (listening {seconds:.0f} s)")
        watcher.chime()
        await asyncio.sleep(0.6)  # (the chime itself isn't part of the song)
        self.song_ear = bytearray()
        state.set_status("listening")
        try:
            await asyncio.sleep(seconds)
            sound = bytes(self.song_ear)
        finally:
            self.song_ear = None
        state.set_status("thinking")
        return await asyncio.to_thread(finder.name_that_song, sound, MIC_RATE)

    async def someone_else(self):
        # Is this turn someone else talking (not the owner)? Then M.I.N.D stays quiet and does nothing.
        # Not checked: the first turn (the old ears already checked the voice that said "Mind"), typed turns,
        # and any turn where "Mind" is said.
        if self.voice_checked:
            return self.quiet
        self.voice_checked = True
        heard = "".join(self.heard)
        if self.you_shown or not heard.strip():
            return False
        if foreign(heard):
            print(f"(Another language, not for me, stayed quiet: {heard.strip()[:40]})")
            self.quiet = True
            self.clock["active"] = self.clock["before_turn"]
            return True
        if re.search(r"\bmind\b", heard, re.I) and not getattr(self, "locked", False):
            return False  # (locked: after an announcement even "mind" in the words isn't enough, a TV says it too)
        if self.turn_number == 0:
            # The first turn: the old ears already checked the voice. But if they couldn't make out the words
            # (woken "unclear"), 1-2 stray words aren't a request: "language Tamil" from a meeting switched
            # M.I.N.D to Tamil, and "B" / "ka" / "Ja." got "Sir? How can I help you?"
            if getattr(self, "unclear", False) and just_a_bit(heard):
                print(f"(Woke on unclear words, only a stray bit: stayed quiet: {heard.strip()[:40]})")
                self.quiet = True
                return True
            return False
        if only_an_answer(heard) and not getattr(self, "last_asked", True):
            print(f"(A yes/no, but nothing was asked: stayed quiet: {heard.strip()[:40]})")
            self.quiet = True
            self.clock["active"] = self.clock["before_turn"]
            return True
        if just_a_bit(heard):
            # A stray bit after the talk started ("7:25", "blu", "¿Qué"): room talk or half a word, not a request.
            # It once got "Shall I set a reminder for 7:25?" and a web search for "1.50".
            print(f"(Just a stray bit, stayed quiet: {heard.strip()[:40]})")
            self.quiet = True
            self.clock["active"] = self.clock["before_turn"]
            return True
        import speaker
        import audio
        if speaker.voiceprint is None or not profile.get("talk_voice_check", True):
            if getattr(self, "locked", False):  # after an announcement there's no way to prove it's them: tools stay off until they type
                print("(Announcement: no voice check available, so tools stay off. Type to me and they're back on.)")
            return False  # (no voiceprint learned yet, or this check was switched off)
        sound = bytes(self.turn_sound)
        _, score = await asyncio.to_thread(speaker.check, sound, audio.music_playing(), True)
        if score >= profile.get("live_voice_match", LIVE_MATCH):
            print(f"   (your voice: {score:.2f})")
            if getattr(self, "locked", False) and score >= 1.0:
                # speaker.check answers exactly 1.0 when it could NOT compare (too short, or it failed): that's no proof
                print("(Announcement: couldn't check that voice, so tools stay off)")
            elif getattr(self, "locked", False):
                print("   (your voice after an announcement: tools are back on)")
                self.locked = False  # it really is them: this and the rest of the talk may use tools
            return False
        print(f"(Not your voice, stayed quiet: match {score:.2f}, heard: {heard[:60]})")
        self.quiet = True
        self.clock["active"] = self.clock["before_turn"]  # (it doesn't keep the talk awake either)
        return True

    async def type_in(self, text):
        # A typed command during a talk: a new turn with their typed words
        if self.said:
            self.finish_turn()
        self.heard.append(text)
        self.you_shown, self.quiet, self.idle = True, False, talk_seconds()
        self.locked = False  # they typed it themselves: tools are back on (see talk())
        self.clock["active"] = self.clock["turn_start"] = time.time()  # (a new ask: its tools may repeat earlier ones)
        self.clock["caught"] = False
        await self.session.send_realtime_input(text=text)

async def run(ws, auto=False):
    # The live page is connected: sleep until "Mind" (or a tap), talk, sleep again... until it closes.
    # auto = M.I.N.D's hidden window: the one "Mind" wakes. A normal tab only talks when its orb is tapped.
    global page, loop
    loop = asyncio.get_running_loop()
    me = Page(ws)
    if auto:
        page = me
    await ws.send_json({"ready": True})
    reader = asyncio.create_task(me.read())
    try:
        while True:
            waiter = asyncio.create_task(me.wanted.wait())
            done, _ = await asyncio.wait({reader, waiter}, return_when=asyncio.FIRST_COMPLETED)
            if reader in done:
                waiter.cancel()
                return  # the page closed
            me.wanted.clear()
            try:
                await me.talk()
            except Exception as e:
                print("Live talk stopped:", str(e)[:200])
                me.say_connected(False)  # (if it never connected, main.py hands the command to the backup)
                await ws.send_json({"error": str(e)[:200]})
    finally:
        reader.cancel()
        if page is me:
            page = None
        state.live = False
