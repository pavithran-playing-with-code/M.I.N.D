# Tools: things M.I.N.D can DO.
# We don't hardcode sentences like "open X". The brain reads the descriptions
# in TOOLS (bottom of this file) and decides by itself which tool to use.
# To teach M.I.N.D a new skill: write a function, then add it to TOOLS, FUNCTIONS and a TOOL_GROUPS entry.
import os
import everywhere
import re
import json
import inspect
import random
import time
import ctypes
import difflib
import datetime
import threading
import subprocess
import html
import email.utils
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import quote_plus
from memory import profile, save_profile, BASE_DIR, call_me
import pc
import hud
import floating
import diary
import watcher
import phone
import info
import state
import settings
import workspace
import calls
import notes
import layouts
import showcase
import apps
import selfknow
import finder
import overlay
import usual
import writing
import sysmap
import chores
import phone_setup
import updater
import feedback

from pc import squash  # "Chat GPT" -> "chatgpt", so spaces and dots don't matter

# ---------- Websites ----------
def said_account(account):
    # The account only if they really said it. The backup brain once made one up: it put the owner's
    # name in for "open a new tab", and five Chrome profiles have the owner's name, so it asked which.
    said = squash(state.last_user_text or "")
    if not account or not said or pc.PICKED.match(account):
        return account  # (typed by them / a number from the "Which Chrome?" list)
    if pc.last_choices["folders"] and time.time() - pc.last_choices["at"] < 180:
        return account  # answering "Which Chrome?": the brain may name the one they picked
    words = [w for w in re.findall(r"[a-z0-9]+", account.lower()) if len(w) >= 3 and w not in ("gmail", "com", "mail")]
    # the start of a word is enough: speech mangles the end ("skyblewfocks" for "skybluefox")
    if any(w[:4] in said for w in words):
        return account
    print(f"(Ignored the account '{account}': they didn't say it)")
    return ""

def open_page(url, account="", quiet=False):
    # Opens a page in the browser used last, or in a Chrome account's own window
    # ("open YouTube with my skybluefo mail"). Returns None, or why it couldn't.
    # quiet: music opens without disturbing your work (a tab in that account's window, or a small corner window)
    account = said_account(account) or profile.get("chrome_account", "")
    if quiet:
        folder = ""
        if account:
            found = pc.find_chrome_profile(account)
            if isinstance(found, str):
                return found
            folder = found[0]
        import hud
        if hud.chrome_path():
            # Chrome needs 2-3 s to show the tab and give your window back: that runs behind, the answer
            # ("Playing X") comes at once (speed pass)
            threading.Thread(target=pc.open_quietly, args=(url, folder), daemon=True).start()
            return None
    return pc.open_in_browser(url, account)  # in Chrome (not Windows' default browser, Edge)

BLANK_TAB = re.compile(r"^(https?://)?(about:?blank|blank|new ?tab|chrome://newtab/?)$", re.I)

def open_url(url, account=""):
    url = url.strip()
    if BLANK_TAB.match(url):  # "a new tab": Chrome's real New Tab page (Ctrl+T)
        account = said_account(account) or profile.get("chrome_account", "")
        folder = ""
        if account:
            found = pc.find_chrome_profile(account)
            if isinstance(found, str):
                return found  # "Which Chrome? 1. ... 2. ..."
            folder = found[0]
        return pc.new_chrome_tab(folder) or "Opened a new tab"
    # Just a word or words, no ".com/.to" ("animesuge", "remove the .to and search it"): search it, like the
    # address bar does. (It used to become https://animesuge/ , a page that doesn't exist.)
    bare = re.sub(r"^https?://", "", url).strip("/ ")
    if bare and "." not in bare.split("/")[0] and not bare.startswith(("localhost", "about:", "chrome:")):
        problem = open_page("https://www.google.com/search?q=" + quote_plus(bare), account)
        return problem or f"Searched Google for '{bare}' (no web address given)"
    if not re.match(r"https?://", url):
        url = ("http://" if bare.startswith("localhost") else "https://") + url
    problem = open_page(url, account)
    return problem or f"Opened {url}"

# ---------- WhatsApp, typing, tabs and the phone ----------
def whatsapp_chat(name, message="", send=False, paste_copied=False):
    # Uses the saved number if there is one (exact), otherwise searches the name in WhatsApp.
    # paste_copied: puts what was copied (a link, Claude's answer...) into the chat with Ctrl+V
    # (typing it could press Enter at a new line and send half of it)
    contacts = {k.lower(): v for k, v in profile.get("contacts", {}).items()}
    phone = contacts.get(name.lower().strip(), "")
    mine = pc.target_window()  # the window you were working in
    if paste_copied in (True, "true", "yes"):
        opened = pc.whatsapp_chat(name, "", False, phone)
        if not opened.startswith("Opened"):
            return opened  # the chat didn't open: paste nothing anywhere
        time.sleep(1)
        result = opened + " " + pc.paste("whatsapp")
    else:
        result = pc.whatsapp_chat(name, message, send in (True, "true", "yes"), phone)
    if "sent the message" in result or "pressed Enter" in result:
        # Let the message go out, then put your work back in front (not sent = WhatsApp stays in front so
        # you can check it). In the background: the answer doesn't wait a second for it.
        threading.Timer(1.0, pc.give_back, args=(mine,)).start()
    return result

# Where to type is not part of the message: "type what's next in this chat" typed "What's next in this chat"
WHERE_TO_TYPE = re.compile(r"\s+(?:in|into|on)\s+(?:this|that|the|my)\s+(?:[\w.]+\s+)?"
                           r"(?:chat|box|window|tab|text box|message box|field|conversation)\s*[.!?]?\s*$", re.I)

def just_the_message(text):
    return WHERE_TO_TYPE.sub("", text.strip()) or text

def type_text(text, wait_seconds=0, press_enter=False):
    return pc.type_text(just_the_message(text), wait_seconds, press_enter)

def type_into(box="", text=""):
    return pc.type_into(box, just_the_message(text))

def save_contact(name, phone):
    phone = re.sub(r"[^0-9]", "", phone)
    if len(phone) == 10:
        phone = "91" + phone  # an Indian number without the country code
    profile.setdefault("contacts", {})[name.strip()] = phone
    save_profile()
    return f"Saved {name}'s number."

def tab_action(action, name=""):
    # One tool for browser tabs: list them, or act on one, or close all with a word in the title
    if action == "list":
        return pc.list_tabs()
    if action == "close_all":
        return pc.close_tab(name)
    if action in TAB_KEYS or (action == "close" and this_one(name)):
        return tab_keys("close_this" if action == "close" else action)
    return pc.tab_action(name, action)

# "This tab", "the tab", "it" = the one showing in the browser they're using
def this_one(name):
    return str(name or "").lower().strip(" .") in ("", "this", "this one", "it", "current", "the tab", "this tab",
                                                    "this window", "that", "the window", "here", "active")

TAB_KEYS = {"close_this": ("ctrl+w", "Closed the tab that was showing"), "reopen": ("ctrl+shift+t", "Reopened the tab closed last"),
            "new": ("ctrl+t", "Opened a new tab"), "next": ("ctrl+tab", "Went to the next tab"),
            "previous": ("ctrl+shift+tab", "Went to the tab before"), "back": ("alt+left", "Went back a page"),
            "forward": ("alt+right", "Went forward a page"), "refresh": ("f5", "Refreshed the page")}

def browser_window():
    # The browser window they're using (the one in front if it's a browser, else the first one open)
    windows = {w[0]: w for w in pc.open_windows() if w[2].lower() in pc.BROWSERS and w[3] not in pc.MIND_WINDOWS}
    mine = pc.target_window()
    return mine if mine in windows else next(iter(windows), None)

def tab_keys(action):
    hwnd = browser_window()
    if not hwnd:
        return "No browser window is open."
    if pc.win32gui.GetForegroundWindow() != hwnd:
        pc.bring_to_front(hwnd)
        time.sleep(0.3)
    if pc.win32gui.GetForegroundWindow() != hwnd:
        return "Not done: the browser didn't come to the front."
    keys, done = TAB_KEYS[action]
    pc.press_keys(keys)
    return done + "."

# "Close this", "minimize it", "maximize this window" = the window they're using, no name needed
def window_action(name="", action="focus"):
    if not this_one(name):
        if action in ("close", "restore"):
            return close_app(name) if action == "close" else pc.window_action(name, "focus")
        return pc.window_action(name, action)
    hwnd = pc.target_window()
    if not hwnd:
        return "No window of theirs is in front. Ask which one."
    app = next((w[2] for w in pc.open_windows() if w[0] == hwnd), "")
    title = pc.win32gui.GetWindowText(hwnd)[:60]
    if action == "close":
        if app.lower() in pc.BROWSERS:
            return tab_keys("close_this")  # (a browser: "close this" = this tab, never every tab)
        pc.win32gui.PostMessage(hwnd, 0x0010, 0, 0)  # WM_CLOSE (the app asks about unsaved work itself)
        return f"Closed {title}."
    if action == "minimize":
        pc.win32gui.ShowWindow(hwnd, 6)
        return f"Minimized {title}."
    if action == "maximize":
        pc.win32gui.ShowWindow(hwnd, 3)
        return f"Maximized {title}."
    if action == "restore":
        pc.win32gui.ShowWindow(hwnd, 9)
        return f"Back to its normal size: {title}."
    pc.bring_to_front(hwnd)
    return f"Switched to {title}."

# "Open my pictures / documents / downloads" = the folder in File Explorer (never VS Code, never the HUD)
def open_folder(name, open_with="vscode"):
    import laptop
    spot = laptop.place(name)
    if spot:
        os.startfile(spot)
        return f"Opened the {os.path.basename(spot)} folder."
    return pc.open_folder(name, open_with)

def mind_extension(action="status", profile=""):
    # The M.I.N.D Chrome extension (../extension): is it on, reload it, or open chrome://extensions
    import browser
    if action == "reload":
        return browser.reload_all()
    if action == "open":
        return browser.open_extensions_page(profile)
    return browser.status()

def send_to_phone(text="", screenshot=False):
    # Tool: a text and/or a screenshot to the user's own phone (the M.I.N.D phone app's inbox + a notification)
    return phone.send_to_phone(text, screenshot in (True, "true", "yes") or not text)

def remember_song(query):
    # Keep the last 15 songs you played: they're hints for hearing song names right next time
    songs = [s for s in profile.get("songs", []) if s.lower() != query.lower()]
    profile["songs"] = (songs + [query])[-15:]
    save_profile()

def whatsapp_call(name, video=True):
    # Opens the chat and presses WhatsApp's call button, only if the user said "call" themselves.
    # Never pretends: if there's no call button (WhatsApp Web may not have one), it says so.
    # Only when they asked for a call themselves, or said yes when M.I.N.D just asked "Shall I call her?"
    # (a "Yep" used to be refused 6 times in a row)
    asked_first = any(m["who"] == "mind" and "call" in m["text"].lower() for m in list(state.messages)[-2:])
    said_yes = re.search(r"\b(yes|yeah|yep|yup|ok|okay|sure|go ahead|do it|please)\b|ஆமா|சரி", state.last_user_text, re.I)
    if not (re.search(r"\bcall", state.last_user_text, re.I) or (asked_first and said_yes)):
        return "Not called: only call when the user clearly asks to call (or says yes when you asked)."
    video = video in (True, "true", "yes")
    opened = whatsapp_chat(name)
    if not opened.startswith("Opened"):
        return opened + " Nothing was called."  # wrong or no chat: never call someone else
    time.sleep(1.5)
    want = "video call" if video else "voice call"
    windows = pc.find_windows("whatsapp")
    buttons = []
    for hwnd, *_ in windows:
        buttons += [x for x in pc.clickables(hwnd, unique=False)
                    if want in x[2].lower() or (not video and x[2].lower() in ("call", "audio call"))]
    if not buttons:
        return f"{opened} But there's no {want} button I can press here (WhatsApp Web may not have calls). Nothing was called."
    top, left, button, kind, element = buttons[0]
    try:
        from comtypes.gen.UIAutomationClient import IUIAutomationInvokePattern
        element.GetCurrentPattern(10000).QueryInterface(IUIAutomationInvokePattern).Invoke()
    except Exception:
        box = element.CurrentBoundingRectangle
        pc.mouse_click(((box.left + box.right) // 2, (box.top + box.bottom) // 2))
    return f"Started a {want} with {name}."

def voice_lock(action="learn"):
    # Only listen to the owner's voice: learn it, or turn the lock on/off
    import speaker
    if action == "learn":
        state.learn_voice = True
        if state.live:  # a live talk: it must end first, then M.I.N.D reads the lines with them (main.learn_voice)
            return ("Voice learning starts when this talk ends: tell them in one sentence they'll read 5 short lines "
                    "after you, then call end_talk right away.")
        return "Voice learning starts right after your reply: say you'll read out a few short lines with them."
    if action == "on" and speaker.voiceprint is None:
        state.learn_voice = True
        return "Your voice isn't learned yet: learning starts right after your reply."
    profile["voice_lock"] = action == "on"
    save_profile()
    return "Now only listening to your voice." if action == "on" else "Now listening to everyone."

def go_offline(offline=True):
    # Mic off (like double-tapping the core). "Go online" works from the phone or the orb.
    settings.set_mic(not offline)
    return "Offline: mic is off." if state.muted else "Online: listening again."

def my_day(when="today"):
    import learn  # (imported here: learn.py is loaded after tools)
    return learn.my_day(when)

# ---------- Music and videos ----------
# "Mind, play the song" / "play this" / "continue the music" names NO song: they mean the one that's already
# open (paused), not a new one. (It opened the same song again in a new tab next to the paused one.)
CALLING_MIND = re.compile(r"^(?:(?:hey|hi|ok|okay) )?(?:mind|m i n d)\b ?")
JUST_PLAY = re.compile(r"^(?:to )?(?:play|resume|continue|start|unpause|put on)(?: (?:the|this|that|it|my|current))?"
                       r"(?: (?:song|music|video|track|one|playback))?(?: (?:now|back|on))?$")

def means_what_is_open(words):
    said = re.sub(r"[^a-z ]", " ", (words or "").lower())
    said = re.sub(r" (?:please|bro|da|man|sir|can you|could you|will you|for me)(?= |$)", " ", " " + said)
    said = CALLING_MIND.sub("", " ".join(said.split()))
    return bool(JUST_PLAY.match(said))

def resume_music():
    # Gets the song that's already open going again. None = nothing here to carry on with.
    import audio
    if audio.music_playing():
        return "It's already playing: nothing new was opened."

    def started(seconds=2.0):
        end = time.time() + seconds
        while time.time() < end:
            if audio.music_playing():
                return True
            time.sleep(0.2)
        return False

    press_key(MEDIA_KEYS["play_pause"])  # (the play key carries on the song that was paused last)
    if started():
        return "Pressed play: the song that was already open goes on. Nothing new was opened."
    try:
        open_song = bool(pc.matching_tabs("youtube"))
    except Exception:
        open_song = False
    if open_song:
        result = pc.tab_action("youtube", "play")  # its tab comes up and YouTube's own play key is pressed
        if started():
            return result.replace("Play:", "Playing the one already open:") + ". Nothing new was opened."
    return None

def play_youtube(query, account=""):
    # Finds the top YouTube result and opens it, so it starts playing (no key needed)
    if means_what_is_open(state.last_user_text):
        going = resume_music()
        if going:
            return going
    page = urllib.request.Request(
        "https://www.youtube.com/results?search_query=" + quote_plus(query),
        headers={"User-Agent": "Mozilla/5.0", "Accept-Language": "en", "Accept-Encoding": "gzip"})
    html = ""
    for _ in range(2):  # (a dropped request on a shaky connection used to fail the whole ask: try twice)
        try:
            with urllib.request.urlopen(page, timeout=5) as answer:
                raw = answer.read()
                if answer.headers.get("Content-Encoding") == "gzip":  # (squeezed: a much smaller download)
                    import gzip
                    raw = gzip.decompress(raw)
            html = raw.decode("utf-8", "ignore")
            break
        except OSError:
            pass
    # Each result: its video id and title, top first
    results = re.findall(r'"videoId":"([\w-]{11})","thumbnail".*?"title":\{"runs":\[\{"text":"((?:[^"\\]|\\.)*)"', html)
    if not results:
        results = [(v, query) for v in dict.fromkeys(re.findall(r'"videoId":"([\w-]{11})"', html))]
    if not results:
        open_url("https://www.youtube.com/results?search_query=" + quote_plus(query))
        return f"Couldn't find a video to play, so opened the search for {query}."
    # "play a different / another / some song": skip what was played lately
    # (the same search gave the same top song twice)
    played = profile.get("played", [])
    video, title = results[0]
    if re.search(r"\b(different|another|other|new|else|some|any|next)\b", state.last_user_text, re.I):
        video, title = next(((v, t) for v, t in results if v not in played), results[0])
    try:
        title = json.loads(f'"{title}"')  # (decodes \u0026 and friends: "\u0026" -> "&")
    except ValueError:
        pass
    remember_song(query)
    profile["played"] = ([v for v in played if v != video] + [video])[-30:]
    profile["last_song"] = title  # ("replay it" finds this song's tab, also after a restart)
    save_profile()
    problem = open_page("https://www.youtube.com/watch?v=" + video, account, quiet=True)
    if problem:
        return problem
    last_song["title"] = title
    return f"Playing on YouTube: {title}"

last_song = {"title": ""}  # the song played last (so "replay it" finds its tab)

def song_tab():
    # (window, tab, title, is it making sound) of the song/video open on YouTube, or a sentence saying there's none.
    # Several open: the one making sound now, else the one M.I.N.D played last, else the first.
    try:
        tabs = pc.matching_tabs("youtube")
    except Exception as e:
        return f"Couldn't read the browser tabs ({str(e)[:60]})."
    songs = [t for t in tabs if re.sub(r"^\(\d+\)\s*", "", t[2]).strip().lower() != "youtube"]  # (not YouTube's home page)
    if not songs:
        return "No song or video is open on YouTube."
    start = (last_song["title"] or profile.get("last_song", ""))[:15].lower()

    def sounding(t):
        try:
            return "audio playing" in (t[1].CurrentName or "").lower()
        except Exception:
            return False
    songs.sort(key=lambda t: (not sounding(t), not (start and start in t[2].lower())))
    hwnd, tab, title = songs[0]
    return hwnd, tab, re.sub(r"^\(\d+\)\s*|\s*-\s*YouTube$", "", title), sounding(songs[0])

# YouTube's own keys (the video's tab must be showing): l / j = 10 s on / back, arrows = 5 s,
# shift+. / shift+, = faster / slower, c = subtitles, f = full screen
SHIFT, DOT, COMMA = 0x10, 0xBE, 0xBC

def full_screen_window():
    # "Make YouTube full screen" with no video playing means the browser WINDOW (F11).
    # (It used to answer "No song or video is open. Nothing was done." twice, 2026-12-25 8:11 PM.)
    hwnd = browser_window()
    if not hwnd:
        return "No browser window is open."
    if pc.win32gui.GetForegroundWindow() != hwnd:
        pc.bring_to_front(hwnd)
        time.sleep(0.3)
    if pc.win32gui.GetForegroundWindow() != hwnd:
        return "Not done: the browser didn't come to the front."
    pc.press_keys("f11")
    return "Switched full screen for the browser window."

def youtube_keys(action, seconds=0):
    found = song_tab()
    if isinstance(found, str):
        if action == "fullscreen":
            return full_screen_window()  # no video: they mean the window itself
        return found + " Nothing was done."
    hwnd, tab, title, _ = found
    before = pc.win32gui.GetForegroundWindow()
    pc.select_tab(hwnd, tab)
    time.sleep(0.5)
    try:
        seconds = abs(int(float(seconds or 0))) or 10
    except (TypeError, ValueError):
        seconds = 10
    if action in ("forward", "back"):
        big, small = (0x4C, 0x27) if action == "forward" else (0x4A, 0x25)  # l, right / j, left
        for _ in range(min(seconds // 10, 60)):
            pc.tap(big)
            time.sleep(0.05)
        for _ in range((seconds % 10) // 5):
            pc.tap(small)
            time.sleep(0.05)
        seconds = max(5, seconds - seconds % 5)
        done = f"Went {'forward' if action == 'forward' else 'back'} {seconds} seconds"
    elif action in ("faster", "slower"):
        pc.tap_keys(SHIFT, DOT if action == "faster" else COMMA)
        done = f"Playing one step {action}"
    elif action == "captions":
        pc.tap(0x43)
        done = "Switched the subtitles (on if they were off, off if on)"
    else:
        pc.tap(0x46)
        return f"Switched full screen for: {title}"  # (it stays in front: they want to watch it)
    if before and before != hwnd:
        pc.give_back(before)  # back to the window they were in
    return f"{done}: {title}"

def replay_song():
    # "Replay the song" = the same song from its START: its YouTube tab comes up, "0" jumps to the beginning
    # (YouTube's own key), and it's started if it was paused or had ended. (It only paused it and said "Resumed".)
    import audio
    found = song_tab()
    if isinstance(found, str):
        return found + " Ask which song, then play_youtube."
    hwnd, tab, title, _ = found
    before = pc.win32gui.GetForegroundWindow()
    pc.select_tab(hwnd, tab)
    time.sleep(0.5)
    pc.tap(0x30)  # "0"
    end = time.time() + 1.5
    while time.time() < end and not audio.music_playing():
        time.sleep(0.2)
    if not audio.music_playing():
        pc.tap(0x4B)  # "k": play (it was paused or over)
    if before and before != hwnd:
        pc.give_back(before)  # back to the window they were in
    return f"Replaying from the start: {title}"

# Keyboard media keys work with YouTube in the browser, Spotify, and most players
MEDIA_KEYS = {"play_pause": 0xB3, "next": 0xB0, "previous": 0xB1, "stop": 0xB2}

def media_control(action, seconds=0):
    if action == "replay":
        return replay_song()
    if action in ("forward", "back", "faster", "slower", "captions", "fullscreen"):
        return youtube_keys(action, seconds)
    if action == "what":  # "which song is this?": the title of the tab that's playing (never from memory)
        found = song_tab()
        if isinstance(found, str):
            return found
        return f"{'Playing now' if found[3] else 'Open (not making sound right now)'}: {found[2]}"
    if action == "play_pause" and re.search("replay|again|from the (start|beginning|top)|start over|once more|restart the (song|video)",
                                            state.last_user_text or "", re.I):
        return replay_song()  # (the brain used play_pause for "replay the song", which PAUSED it)
    playing = False
    if action == "play_pause":
        import audio
        playing = audio.music_playing()  # so the answer says "Paused" or "Playing again"
        if playing and means_what_is_open(state.last_user_text):
            return "It's already playing."  # ("play the song" while it plays would have PAUSED it)
        if means_what_is_open(state.last_user_text):
            return resume_music() or "Nothing is open to carry on with. Ask which song they want."
    press_key(MEDIA_KEYS[action])
    if action == "play_pause":
        return "Paused the music." if playing else "Pressed play: the music goes on."
    return f"Pressed the {action.replace('_', '/')} media key."

# ---------- Apps (any app in your Start menu, found automatically) ----------
installed = {}  # app name -> Windows app id

APP_FOLDERS = ("/usr/share/applications", "/usr/local/share/applications", "~/.local/share/applications",
               "/var/lib/snapd/desktop/applications", "/var/lib/flatpak/exports/share/applications",
               "~/.local/share/flatpak/exports/share/applications")

def load_linux_apps():
    # Linux keeps one small ".desktop" file per app in the apps menu: its name and how to start it
    for folder in APP_FOLDERS:
        folder = os.path.expanduser(folder)
        if not os.path.isdir(folder):
            continue
        for file in os.listdir(folder):
            if not file.endswith(".desktop"):
                continue
            try:
                text = open(os.path.join(folder, file), encoding="utf-8", errors="ignore").read()
            except OSError:
                continue
            main_part = text.split("[Desktop Entry]", 1)[-1].split("\n[", 1)[0]  # (not its extra "actions")
            name = re.search(r"^Name=(.+)$", main_part, re.M)
            start = re.search(r"^Exec=(.+)$", main_part, re.M)
            if name and start and not re.search(r"^(NoDisplay|Hidden)=true", main_part, re.M):
                installed.setdefault(name.group(1).strip(), os.path.join(folder, file))

def start_linux_app(desktop_file):
    import shlex
    import shutil
    if shutil.which("gio"):
        subprocess.Popen(["gio", "launch", desktop_file], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         start_new_session=True)
        return
    text = open(desktop_file, encoding="utf-8", errors="ignore").read()
    start = re.search(r"^Exec=(.+)$", text, re.M).group(1)
    words = [w for w in shlex.split(start) if not w.startswith("%")]  # (%U, %f...: "the file to open", none here)
    subprocess.Popen(words, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)

def load_apps():
    if not everywhere.WINDOWS:
        return load_linux_apps()
    # Ask Windows for every app in the Start menu (takes about a second)
    command = ("[Console]::OutputEncoding = [Text.Encoding]::UTF8; "
               "Get-StartApps | ConvertTo-Json -Compress")
    try:
        out = subprocess.run(["powershell", "-NoProfile", "-Command", command],
                             capture_output=True, text=True, encoding="utf-8", errors="ignore", timeout=30,
                             creationflags=subprocess.CREATE_NO_WINDOW).stdout  # (it flashed a black window at start)
        apps = json.loads(out)
        if isinstance(apps, dict):  # only one app
            apps = [apps]
        installed.update({a["Name"]: a["AppID"] for a in apps})
    except Exception as e:
        print("Couldn't list apps:", e)

threading.Thread(target=load_apps, daemon=True).start()  # load in the background

def find_app(name):
    # Best matching installed app name, or None
    if not installed:
        load_apps()
    keys = {squash(n): n for n in installed}
    want = squash(name)
    if want in keys:
        return keys[want]
    if len(want) >= 3:
        # "chrome" -> "Google Chrome" (the shortest name that contains it)
        inside = sorted((k for k in keys if want in k), key=len)
        if inside:
            return keys[inside[0]]
    close = difflib.get_close_matches(want, list(keys), n=1, cutoff=0.75)
    return keys[close[0]] if close else None

def open_app(name):
    app = find_app(name)
    if not app:
        keys = {squash(n): n for n in installed}
        similar = difflib.get_close_matches(squash(name), list(keys), n=5, cutoff=0.4)
        if similar:
            return f"No app called {name}. Similar installed apps: {', '.join(keys[s] for s in similar)}."
        return f"No app called {name} is installed. Maybe open a website instead."
    # Only apps from your Start menu (Linux: your apps menu) can be opened, nothing else
    if not everywhere.WINDOWS:
        try:
            start_linux_app(installed[app])
        except Exception as problem:
            return f"Couldn't open {app}: {str(problem)[:80]}"
        return f"Opened {app}"
    subprocess.Popen(["explorer.exe", "shell:AppsFolder\\" + installed[app]])
    threading.Thread(target=pc.check_app, args=(app, app_trouble), daemon=True).start()  # is it OK?
    return f"Opened {app}"

def app_trouble(problem):
    # An app opened badly (black screen, frozen...): tell the user, like a friend would
    line = f"Heads up, {call_me()}: {problem}. Want me to restart it, or open its repair page?"
    print("(App problem)", problem)
    state.alerts.append(line)
    import brain
    brain.history.append({"role": "assistant", "content": line})  # so "yes, restart it" makes sense
    brain.save_history()

def copy(what="last_answer", words="", text="", project=""):
    # The copy tool. A chat's last answer is taken from wherever that chat really is: a Claude Code chat in
    # VS Code has no "Copy" button to press, so its whole answer is read from Claude Code's own file.
    # (2026-12-18: "copy the dchat response" looked for a Copy button twice and gave up.)
    def from_claude_code(name):
        reply, real = watcher.last_reply_of(name)
        if not reply:
            return ""
        pc.set_clipboard(reply)
        return f"Copied Claude Code's whole last answer in {real} ({len(reply)} characters): {reply[:150]}"
    if str(project).strip() and what in ("", "last_answer"):
        return from_claude_code(str(project)) or (
            f"No Claude Code answer found for '{project}' (only chats of the last {watcher.RECENT_HOURS} hours "
            "count). Nothing was copied. Ask which chat they meant.")
    result = pc.copy(what or "last_answer", words, text)
    if result.startswith("No 'Copy' button"):
        # No button on screen: was it a Claude Code chat they meant? The VS Code window in front, or a
        # project named in their own words.
        said = (state.last_user_text or "").lower()
        hwnd = pc.target_window()
        title = pc.win32gui.GetWindowText(hwnd).lower() if hwnd else ""
        names = {s["project"] for s in watcher.claude_code_sessions() if s.get("project")}
        named = [n for n in names if re.search(r"(?<!\w)" + re.escape(n.lower()) + r"(?!\w)", said)]
        if not named and title.endswith("visual studio code"):
            named = [n for n in names if n.lower() in title]
        if len(named) == 1:
            return from_claude_code(named[0]) or result
        if len(named) > 1:
            return "Which Claude Code chat: " + ", ".join(sorted(named)) + "? Nothing was copied yet."
    return result

def paste(where=""):
    # Paste into an app; if it isn't open yet but is installed (Notepad...), open it first
    if where and not pc.find_windows(where) and find_app(where):
        open_app(where)
        time.sleep(1.5)
    return pc.paste(where)

restart_asked = {"at": 0.0}

def fix_app(name, action="restart"):
    # Restart a misbehaving app, or open Windows' Repair page for it
    app = find_app(name)
    if not app:
        return f"No app called {name}."
    if action == "repair":
        return pc.repair_app(app, installed[app])
    # Closing an app can lose what you were typing (it once lost a long message in VS Code), so it must be asked for
    said = (state.last_user_text or "").lower()
    agreed = time.time() - restart_asked["at"] < 90 and re.search(r"\b(yes|yeah|yep|ok|okay|sure|go ahead|do it)\b|ஆமா|சரி", said)
    if not agreed and not re.search(r"\b(restart|reopen|re-open|relaunch)\b|close (it|and)", said):
        restart_asked["at"] = time.time()
        return (f"NOT restarted: closing {app} can lose unsaved work. Ask them first: \"Restart {app}? "
                "Anything unsaved in it would be lost.\" Only call this again if they say yes.")
    closed = pc.close_app(app)
    time.sleep(2)
    subprocess.Popen(["explorer.exe", "shell:AppsFolder\\" + installed[app]])
    threading.Thread(target=pc.check_app, args=(app, app_trouble), daemon=True).start()
    return f"Restarted {app} ({closed}). I'll check it opens properly."

# Apps that hold a lot of open work: closing one closes every tab / every file in it
HOLDS_WORK = {"chrome": r"chrome|browser", "msedge": r"edge|browser", "edge": r"edge|browser", "firefox": r"firefox|browser",
              "brave": r"brave|browser", "browser": r"browser|chrome|edge", "code": r"vs ?code|visual studio|code\b",
              "vscode": r"vs ?code|visual studio|code\b", "visualstudiocode": r"vs ?code|visual studio|code\b"}
close_asked = {"at": 0.0}

def close_app(name):
    # "Close everything" once closed ALL of Chrome at once. A browser or VS Code is only closed when they NAMED
    # it ("close Chrome"), or said yes after being asked.
    said = (state.last_user_text or "").lower()
    their_name = HOLDS_WORK.get(re.sub(r"[^a-z]", "", name.lower()))
    if their_name and not re.search(their_name, said):
        agreed = time.time() - close_asked["at"] < 90 and re.search(r"\b(yes|yeah|yep|ok|okay|sure|go ahead|do it|close it)\b|ஆமா|சரி", said)
        if not agreed:
            close_asked["at"] = time.time()
            return (f"NOT closed: they didn't name {name}, and closing it closes ALL its tabs and windows. Ask them "
                    f"first in a few words (\"Close all of {name} too?\"). Only call this again after a yes.")
    return pc.close_app(name)

# ---------- Weather (Open-Meteo, free, no key) ----------
def weather_words(code):
    # Open-Meteo gives a number; turn it into words
    if code == 0: return "clear sky"
    if code <= 3: return "partly cloudy"
    if code <= 48: return "foggy"
    if code <= 57: return "drizzle"
    if code <= 67: return "rain"
    if code <= 77: return "snow"
    if code <= 82: return "rain showers"
    return "thunderstorms"

def fetch(url, timeout=8):
    # Download a web page; tries twice, because the internet sometimes drops a request
    page = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    for attempt in range(2):
        try:
            with urllib.request.urlopen(page, timeout=timeout) as resp:
                return resp.read()
        except OSError:
            if attempt == 1:
                raise

def get_json(url):
    return json.loads(fetch(url))

def weather_now():
    # The same weather as numbers, for the HUD's card: Open-Meteo first, wttr.in if it refuses
    spot = state.location or {}
    near = {"lat": spot["lat"], "lon": spot["lon"], "name": spot.get("name") or profile.get("city", "")} if spot.get("lat") else None
    city = profile.get("city", "")
    try:
        if near:
            lat, lon, name = near["lat"], near["lon"], near["name"]
        else:
            top = get_json("https://geocoding-api.open-meteo.com/v1/search?count=1&name=" + quote_plus(city))["results"][0]
            lat, lon, name = top["latitude"], top["longitude"], top["name"]
        where = f"latitude={lat}&longitude={lon}&timezone=auto"
        data = get_json("https://api.open-meteo.com/v1/forecast?" + where + "&forecast_days=1"
                        "&current=temperature_2m,apparent_temperature,relative_humidity_2m,wind_speed_10m,weather_code"
                        "&daily=temperature_2m_max,temperature_2m_min,precipitation_probability_max,sunrise,sunset,uv_index_max")
        now, day = data["current"], data["daily"]
        try:
            aqi = get_json("https://air-quality-api.open-meteo.com/v1/air-quality?" + where + "&current=us_aqi")["current"]["us_aqi"]
        except Exception:
            aqi = None  # (extra: the weather still shows)
        clock = lambda iso: datetime.datetime.fromisoformat(iso).strftime("%I:%M %p").lstrip("0")
        return {"place": name, "temp": round(now["temperature_2m"]), "feels": round(now["apparent_temperature"]),
                "desc": weather_words(now["weather_code"]).capitalize(), "humidity": now["relative_humidity_2m"], "wind": round(now["wind_speed_10m"]),
                "high": round(day["temperature_2m_max"][0]), "low": round(day["temperature_2m_min"][0]), "rain": day["precipitation_probability_max"][0],
                "sunrise": clock(day["sunrise"][0]), "sunset": clock(day["sunset"][0]), "uv": round(day["uv_index_max"][0]), "aqi": aqi}
    except (OSError, KeyError, IndexError, ValueError) as e:
        print("Open-Meteo weather failed, using wttr.in:", e)
    place = f"{near['lat']},{near['lon']}" if near else city
    data = get_json(f"https://wttr.in/{quote_plus(place)}?format=j1")
    now, day = data["current_condition"][0], data["weather"][0]
    return {"place": (near or {}).get("name") or city, "temp": int(now["temp_C"]), "feels": int(now["FeelsLikeC"]),
            "desc": now["weatherDesc"][0]["value"].strip().capitalize(), "humidity": int(now["humidity"]), "wind": int(now["windspeedKmph"]),
            "high": int(day["maxtempC"]), "low": int(day["mintempC"]), "rain": max(int(h.get("chanceofrain", 0)) for h in day["hourly"]),
            "sunrise": day["astronomy"][0]["sunrise"].lstrip("0"), "sunset": day["astronomy"][0]["sunset"].lstrip("0"), "uv": int(now.get("uvIndex", 0)), "aqi": None}

def get_weather(city=""):
    # Open-Meteo first; wttr.in if it fails. On a phone hotspot thousands of people share one internet
    # address, so Open-Meteo answered "429 Too Many Requests" all day on 2026-10-29 (wttr.in still worked).
    try:
        return open_meteo_weather(city)
    except OSError as e:
        print("Open-Meteo weather failed, using wttr.in:", e)
        return wttr_weather(city)

def wttr_weather(city=""):
    # Backup weather from wttr.in (free, no key): the same kind of report
    city = city.strip() or (state.location or {}).get("name") or profile.get("city", "")
    if not city:
        return "The user's city is unknown. Ask them which city."
    data = get_json(f"https://wttr.in/{quote_plus(city)}?format=j1")
    now = data["current_condition"][0]
    report = (f"{city} now: {now['temp_C']}°C (feels like {now['FeelsLikeC']}), "
              f"{now['weatherDesc'][0]['value'].strip().lower()}, humidity {now['humidity']}%, "
              f"wind {now['windspeedKmph']} km/h.")
    for label, day in zip(["Today", "Tomorrow"], data["weather"][:2]):
        rain = max(int(hour.get("chanceofrain", 0)) for hour in day["hourly"])
        report += f" {label}: {day['mintempC']} to {day['maxtempC']}°C, {rain}% chance of rain."
    return report

def open_meteo_weather(city=""):
    city = city.strip()
    if not city and state.location:
        # Your exact spot, from the HUD (browser location)
        place = {"name": state.location["name"] or "your area",
                 "latitude": state.location["lat"], "longitude": state.location["lon"]}
    else:
        city = city or profile.get("city", "")
        if not city:
            return "The user's city is unknown. Ask them which city."
        found = get_json("https://geocoding-api.open-meteo.com/v1/search?count=1&name=" + quote_plus(city))
        if not found.get("results"):
            return f"Couldn't find a place called {city}."
        place = found["results"][0]
    data = get_json(
        "https://api.open-meteo.com/v1/forecast?timezone=auto&forecast_days=2"
        "&current=temperature_2m,apparent_temperature,relative_humidity_2m,wind_speed_10m,weather_code"
        "&daily=temperature_2m_max,temperature_2m_min,weather_code,precipitation_probability_max"
        f"&latitude={place['latitude']}&longitude={place['longitude']}"
    )
    now, day = data["current"], data["daily"]
    report = (f"{place['name']} now: {round(now['temperature_2m'])}°C (feels like {round(now['apparent_temperature'])}), "
              f"{weather_words(now['weather_code'])}, humidity {now['relative_humidity_2m']}%, "
              f"wind {round(now['wind_speed_10m'])} km/h.")
    for i, label in enumerate(["Today", "Tomorrow"]):
        report += (f" {label}: {round(day['temperature_2m_min'][i])} to {round(day['temperature_2m_max'][i])}°C, "
                   f"{weather_words(day['weather_code'][i])}, {day['precipitation_probability_max'][i]}% chance of rain.")
    return report

# ---------- News (Google News, free, no key) ----------
def get_news(topic="", count=5):
    # Top headlines in India, or headlines about a topic
    base = "https://news.google.com/rss"
    url = (f"{base}/search?q={quote_plus(topic)}&" if topic.strip() else f"{base}?") + "hl=en-IN&gl=IN&ceid=IN:en"
    items = ET.fromstring(fetch(url)).findall("./channel/item")
    titles = [item.findtext("title", "").rsplit(" - ", 1)[0][:120] for item in items[:int(count)]]
    return "Headlines: " + " | ".join(titles) if titles else "Couldn't find any news on that."

# ---------- Web search (live facts: scores, prices, holidays...) ----------
# Google Search inside Gemini isn't free on this account (quota 0, tested 2026-10-30), so M.I.N.D looks
# things up in open feeds made for programs: Bing News RSS (each story with a short summary, which has the
# numbers: "24K at Rs 1,42,260 per 10g"), Google News RSS (more headlines, with dates), Wikipedia and
# DuckDuckGo's Instant Answer API, plus the most relevant lines of the newest story's own page.
# Search pages that show "are you a robot?" checks are never used.
def plain(markup):
    markup = re.sub(r"(?is)<(script|style|noscript|svg)[^>]*>.*?</\1>", " ", markup)
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", markup)).split())

def when_of(item):
    try:
        return email.utils.parsedate_to_datetime(item.findtext("pubDate", ""))
    except (TypeError, ValueError):
        return None

def bing_news(query, count=5):
    # [(time, "30 Oct 2026: title. summary", story link)] newest first
    feed = ET.fromstring(fetch("https://www.bing.com/news/search?format=rss&q=" + quote_plus(query)))
    stories = []
    for item in feed.findall("./channel/item")[:count]:
        link = item.findtext("link", "")
        link = urllib.parse.parse_qs(urllib.parse.urlparse(link).query).get("url", [link])[0]
        when = when_of(item)
        line = f"{item.findtext('title', '')[:160]}. {plain(item.findtext('description', ''))[:300]}"
        stories.append((when.timestamp() if when else 0, (f"{when:%d %b %Y}: " if when else "") + line, link))
    return sorted(stories, reverse=True)

def google_news(query, count=6):
    feed = ET.fromstring(fetch(f"https://news.google.com/rss/search?q={quote_plus(query)}&hl=en-IN&gl=IN&ceid=IN:en"))
    stories = []
    for item in feed.findall("./channel/item")[:count]:
        when = when_of(item)
        title = item.findtext("title", "").rsplit(" - ", 1)[0][:160]
        stories.append((when.timestamp() if when else 0, (f"{when:%d %b %Y}: " if when else "") + title, ""))
    return sorted(stories, reverse=True)

def page_lines(url, query):
    # The lines of a story's page that share the most words with the question (numbers count extra)
    page = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0", "Accept-Language": "en-IN,en"})
    with urllib.request.urlopen(page, timeout=6) as resp:
        text = plain(resp.read(800_000).decode("utf-8", "ignore"))
    words = set(important_words(query))
    lines = [s for s in re.split(r"(?<=[.!?])\s+", text) if 30 < len(s) < 350]
    best = sorted(lines, key=lambda s: -(sum(w in s.lower() for w in words) + bool(re.search(r"\d", s))))[:5]
    return " ".join(best)[:1000]

def important_words(text):
    return [w for w in re.findall(r"\w+", text.lower()) if len(w) > 2 and w not in diary.FILLER
            and w not in {"today", "tomorrow", "latest", "now", "last", "current", "is", "are", "will", "how", "much"}]

def matching_wikipedia(query):
    # Wikipedia only when its page is really about the question (it gave a Chennai expressway for gold prices)
    try:
        found = showcase.wikipedia(query)
    except (OSError, ValueError, KeyError):
        return ""  # Wikipedia busy or refusing (429): the search still answers from the news
    words = important_words(query)
    title = found.get("title", "").lower()
    if found and words and sum(w in title for w in words) >= max(1, (len(words) + 1) // 2):  # most of the words
        return found["text"]
    return ""

def quick_answer(query):
    # DuckDuckGo's Instant Answer API: a short fact or definition, "" if it has none
    found = get_json("https://api.duckduckgo.com/?format=json&no_html=1&skip_disambig=1&q=" + quote_plus(query))
    return (found.get("Answer") or found.get("AbstractText") or "")[:600]

def web_search(query):
    parts = [f"Today is {datetime.date.today():%d %b %Y}. Looked up '{query}':"]
    with ThreadPoolExecutor(5) as pool:  # all at once: ~1-2 s
        jobs = {name: pool.submit(job, query) for name, job in
                (("bing", bing_news), ("google", google_news), ("wiki", matching_wikipedia), ("quick", quick_answer))}
        def result(name, wait=8):
            try:
                return jobs[name].result(timeout=wait)
            except Exception:
                return None
        stories = (result("bing") or []) + (result("google") or [])
        seen, news = set(), []
        for when, line, link in sorted(stories, key=lambda s: -s[0]):
            key = line.split(": ", 1)[-1][:50].lower()
            if key not in seen:
                seen.add(key)
                news.append(line)
        if news:
            parts.append("News, newest first (the dates matter: older = maybe out of date):\n" + "\n".join(news[:7]))
        newest = next((link for when, line, link in sorted(stories, key=lambda s: -s[0]) if link), "")
        if newest:
            jobs["page"] = pool.submit(page_lines, newest, query)
            lines = result("page", 6)
            if lines:
                parts.append(f"From the newest story ({urllib.parse.urlparse(newest).netloc}): {lines}")
        # Wikipedia and the quick answer are extras - the news IS the answer - so they get a short
        # wait. A slow one used to hold the whole search up to 8 s with nothing added at the end.
        for name, title in (("wiki", "Wikipedia"), ("quick", "Quick answer")):
            extra = result(name, 2)
            if extra:
                parts.append(f"{title}: {extra}")
    if len(parts) == 1:
        return "Couldn't find anything on that right now (no internet, or nothing matched). Say so."
    found = "\n".join(parts)
    checked = checked_answer(query, found)
    return (checked + "\n\nThe sources it came from:\n" + found) if checked else found

CHECK_RULES = """You check facts for a voice assistant. Answer the question using ONLY the sources given, nothing you
remember. Copy numbers, names, scores and dates exactly as the sources write them. If sources disagree, say
which says what. If they don't clearly answer the question (wrong topic, too old, only a guess), say it's not found.
Reply in exactly this form, short:
ANSWER: <one or two sentences, or "not found">
FROM: <which source and its date, e.g. "Bing News, 31 Oct 2026">
SURE: <yes / partly / no>"""

def checked_answer(query, found):
    # A second model reads the sources and answers ONLY from them (a voice brain answering straight from
    # 7 headlines sometimes mixed up numbers or dates). Quick models, a few seconds; skipped if they're busy.
    import brain
    try:
        said = brain.write(CHECK_RULES, f"Question: {query}\n\nSources:\n{found[:6000]}", seconds=6,
                           writers=brain.QUICK_WRITERS[:2])
    except Exception:
        return ""
    said = " ".join((said or "").split())
    if "ANSWER:" not in said:
        return ""
    if re.search(r"ANSWER:\s*not found", said, re.I):
        return ("CHECKED: the sources do NOT clearly answer this. Tell them you couldn't confirm it (say what the "
                "nearest thing you found was, if useful), never guess. Checker said: " + said)
    return ("CHECKED ANSWER (say this, keep its numbers and dates exactly; if SURE is partly/no, say you're not "
            "fully sure): " + said)


# ---------- Volume (presses the keyboard's volume keys) ----------
VOLUME_UP, VOLUME_DOWN, VOLUME_MUTE = 0xAF, 0xAE, 0xAD

def press_key(key, times=1):
    if everywhere.LINUX and key in (0xB0, 0xB1, 0xB2, 0xB3):
        import laptop_linux
        if laptop_linux.media_key(key):  # (music keys: straight to the player, on any Linux desktop)
            return
    for _ in range(times):
        ctypes.windll.user32.keybd_event(key, 0, 0, 0)  # key down
        ctypes.windll.user32.keybd_event(key, 0, 2, 0)  # key up

def change_volume(action, percent=10):
    # The laptop's real volume (exact, and it can say what it is now). The old way pressed the volume keys:
    # "set" went down to 0 first (the music dipped), and "what's the volume?" had no answer.
    try:
        import audio
        percent = float(percent)
        now, muted = audio.get_volume()
        if action == "get":
            return f"The volume is {now} percent" + (", and it's muted." if muted else ".")
        if action in ("mute", "unmute"):
            mute = action == "mute" and not muted  # ("mute" again = sound back on, like the key)
            audio.set_volume(mute=mute)
            return "Muted." if mute else f"Sound is back on, at {now} percent."
        target = percent if action == "set" else now + (percent if action == "up" else -percent)
        target = max(0, min(100, round(target)))
        audio.set_volume(percent=target)
        return f"Volume is now {audio.get_volume()[0]} percent (it was {now})."
    except Exception as problem:
        if action == "get":
            return f"Couldn't read the volume ({str(problem)[:60]})."
    # (the sound system didn't answer: the volume keys still work. Each press moves about 2 percent)
    presses = max(1, round(float(percent) / 2))
    if action == "mute":
        press_key(VOLUME_MUTE)  # the mute key switches mute on/off
        return "Mute switched."
    if action == "set":
        press_key(VOLUME_DOWN, 50)  # go to 0 first
        press_key(VOLUME_UP, presses)
        return f"Volume set to about {presses * 2} percent."
    press_key(VOLUME_UP if action == "up" else VOLUME_DOWN, presses)
    return f"Volume {action} by about {presses * 2} percent."

# ---------- Reminders (saved in reminders.json, so they survive restarts) ----------
REMINDERS_FILE = os.path.join(BASE_DIR, "reminders.json")

def load_reminders():
    try:
        with open(REMINDERS_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return []

reminders = load_reminders()  # list of {"due": time, "text": what to remind}

def save_reminders():
    with open(REMINDERS_FILE, "w", encoding="utf-8") as f:
        json.dump(reminders, f, indent=2)

def nice_time(timestamp):
    return datetime.datetime.fromtimestamp(timestamp).strftime("%I:%M %p on %A")

def reminder_time(seconds_from_now, now=None):
    # The brain only knows the time to the minute ("12:58"), so "at 5:30 pm" came out up to 59 s late.
    # For anything an hour or more away, count from the start of this minute: it lands on 5:30:00.
    now = time.time() if now is None else now
    seconds = float(seconds_from_now)
    return (now - now % 60 if seconds >= 3600 else now) + seconds

def set_reminder(seconds_from_now, text):
    due = reminder_time(seconds_from_now)
    # The same reminder again = they changed its time ("actually make it 6"): it MOVES, it doesn't pile up twice
    same = [r for r in reminders if r["text"].strip().lower() == text.strip().lower()]
    if same:
        was = nice_time(same[0]["due"])
        reminders[:] = [r for r in reminders if r not in same]
        reminders.append({"due": due, "text": text})
        save_reminders()
        return f"Moved the reminder '{text}' from {was} to {nice_time(due)}."
    reminders.append({"due": due, "text": text})
    save_reminders()
    return f"Reminder set for {nice_time(due)}: {text}"

def upcoming_reminders():
    return [f"{r['text']} at {nice_time(r['due'])}" for r in reminders]

def reminder_due():
    return any(r["due"] <= time.time() for r in reminders)

def time_left(seconds):
    seconds = max(0, int(seconds))
    if seconds < 90:
        return f"{seconds} seconds"
    if seconds < 5400:
        return f"{round(seconds / 60)} minutes"
    return f"{seconds // 3600} h {seconds % 3600 // 60} min"

def cancel_reminder(which="", everything=False, show=False):
    # Removes the reminder that best matches 'which' (its text or time), or all of them; show = just list them
    if not reminders:
        return "There are no reminders or timers set."
    if show in (True, "true", "yes"):
        return "Set right now: " + "; ".join(
            f"{r['text']} at {nice_time(r['due'])} (in {time_left(r['due'] - time.time())})"
            for r in sorted(reminders, key=lambda r: r["due"])) + "."
    if everything and not re.search(r"\b(all|every|everything)\b", state.last_user_text or "", re.I) and len(reminders) > 1:
        # ("cancel the timer" came in as "cancel everything", which would have wiped every reminder)
        everything, which = False, which or (state.last_user_text or "")
    if everything:
        count = len(reminders)
        reminders.clear()
        save_reminders()
        return f"Cancelled all {count} reminders."
    described = [f"{r['text']} at {nice_time(r['due'])}".lower() for r in reminders]
    scores = [difflib.SequenceMatcher(None, which.lower(), d).ratio() + (which.lower() in d)
              for d in described]
    best = max(range(len(reminders)), key=lambda i: scores[i])
    if scores[best] < 0.3:
        return "No reminder matches that. Reminders: " + "; ".join(described)
    gone = reminders.pop(best)
    save_reminders()
    return f"Cancelled: {gone['text']} at {nice_time(gone['due'])}"

def due_reminders():
    # Removes and returns the reminders whose time has come
    due = [r for r in reminders if r["due"] <= time.time()]
    for r in due:
        reminders.remove(r)
    if due:
        save_reminders()
    return [r["text"] for r in due]

# ---------- Notes (notes.py, saved in my_notes.json) ----------
def save_note(text):
    # (Kept for old routines: notes now live in notes.py, shown on the HUD Notes card)
    return notes.tool("add", text)

# ---------- Routines: one command, many actions ----------
# Each step is a tool and its settings, so a routine runs straight away without asking the brain.
DEFAULT_ROUTINES = {
    "work mode": [  # = pick up where you left off yesterday (projects, apps, the exact Chrome tabs)
        {"tool": "open_usual", "args": {"action": "yesterday"}},
    ],
    "good night": [
        {"tool": "media_control", "args": {"action": "stop"}},
        {"tool": "change_volume", "args": {"action": "set", "percent": 20}},
        {"tool": "lock_pc", "args": {}},
    ],
    "movie time": [
        {"tool": "change_volume", "args": {"action": "set", "percent": 70}},
        {"tool": "open_url", "args": {"url": "https://www.youtube.com"}},
    ],
}
NOT_IN_ROUTINES = {"run_routine", "save_routine", "shut_down", "end_conversation"}

def routines():
    # Built-in routines plus yours from profile.json (yours win; None = deleted)
    merged = dict(DEFAULT_ROUTINES)
    merged.update(profile.get("routines", {}))
    return {name: steps for name, steps in merged.items() if steps}

def find_routine(name):
    names = list(routines())
    match = difflib.get_close_matches(name.lower().strip(), names, n=1, cutoff=0.5)
    return match[0] if match else None

def run_routine(name):
    found = find_routine(name)
    if not found:
        return f"No routine called {name}. Routines: {', '.join(routines())}."
    done = []
    for step in routines()[found]:
        result, worked = run_tool(step["tool"], dict(step.get("args", {})))
        done.append(result if worked else f"{step['tool']} failed")
        time.sleep(0.8)  # give each app a moment to open
    return f"Ran {found}: " + "; ".join(done)

def save_routine(name, steps=None):
    # steps: [{"tool": "play_youtube", "args": {"query": "..."}}, ...]; no steps = delete the routine
    if not steps:
        return delete_routine(name)
    if isinstance(steps, str):
        steps = json.loads(steps)
    clean = []
    for step in steps:
        tool_name = step.get("tool", "")
        if tool_name not in FUNCTIONS or tool_name in NOT_IN_ROUTINES:
            return f"Can't use '{tool_name}' in a routine."
        clean.append({"tool": tool_name, "args": step.get("args") or {}})
    if not clean:
        return "A routine needs at least one step."
    profile.setdefault("routines", {})[name.lower().strip()] = clean
    save_profile()
    return f"Saved routine '{name}' with {len(clean)} steps: " + ", ".join(s["tool"] for s in clean)

def delete_routine(name):
    found = find_routine(name)
    if not found:
        return f"No routine called {name}."
    profile.setdefault("routines", {})[found] = None  # None also hides a built-in one
    save_profile()
    return f"Deleted routine '{found}'."

# ---------- Your laptop, your settings, and what M.I.N.D remembers ----------
def system_info(include_apps=False, speed_test=False):
    if speed_test in (True, "true", "yes"):
        return info.internet_speed()
    result = pc.system_info(include_apps)
    try:
        import socket
        link = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        link.connect(("8.8.8.8", 80))  # (nothing is sent: it only tells which address the laptop uses)
        result += f" IP address on this network: {link.getsockname()[0]}."
        link.close()
    except OSError:
        pass
    try:
        import bluetooth
        levels = bluetooth.batteries()  # (connected earbuds / headphones / mouse that report their battery)
        if levels:
            result += " Bluetooth: " + ", ".join(f"{name} {level}%" for name, level in levels.items()) + "."
        else:
            result += " No connected Bluetooth device is reporting its battery right now."
    except Exception as e:
        print("(Bluetooth batteries couldn't be read:", str(e)[:80] + ")")
    return result

def update_profile(field, value):
    value = value.strip()
    if field == "wake_word" and len(value.split()) < 2:
        return "Not changed: a wake word needs at least two words (like 'hey jarvis'), or it wakes up by accident."
    if field == "language":
        value = "tamil" if "tamil" in value.lower() else "english"
    profile[field] = value
    save_profile()
    if field == "wake_word":
        return f"Wake word changed to {value}. It works after this conversation ends."
    if field == "language":
        return f"Language is now {value}. Reply in {value} from now on."
    return f"Saved {field}: {value}"

def remember_fact(fact, forget=False):
    if forget in (True, "true", "yes"):
        return forget_fact(fact)
    facts = profile.setdefault("facts", [])
    if fact not in facts:
        facts.append(fact.strip())
        save_profile()
    return "Remembered."

def forget_fact(fact):
    import learn
    learned = learn.forget(fact)  # also from the notebook M.I.N.D learned by itself (learn.py)
    facts = profile.get("facts", [])
    close = difflib.get_close_matches(fact, facts, n=1, cutoff=0.4)
    if not close:
        return f"Forgot: {'; '.join(learned)}" if learned else "No matching memory found."
    facts.remove(close[0])
    save_profile()
    return f"Forgot: {close[0]}"

def add_correction(heard, meant):
    profile.setdefault("corrections", {})[heard.lower().strip()] = meant.strip()
    save_profile()
    return f"From now on '{heard}' will be heard as '{meant}'."

# ---------- Ending ----------
def end_conversation():
    return "The conversation will end after your reply. Say a short goodbye."

HUD_PARTS = ("info", "chat")  # the left cards and the conversation panel

def open_hud(part="", show=True, open_window=True):
    # Opens the HUD, or hides/shows a panel on it ("hide the chat", "show everything")
    if part == "window" and show not in (True, "true", "yes"):
        # "Close / hide the HUD": its window is tucked away (it comes back at once from the M.I.N.D icon)
        import win32con
        import win32gui
        windows = hud.hud_windows()
        for hwnd in windows:
            win32gui.ShowWindow(hwnd, win32con.SW_MINIMIZE)
        return "Tucked the HUD away." if windows else "The HUD isn't open."
    if part == "pictures":
        state.showcase = None if not show else state.showcase
        return "Cleared the pictures." if not show else "Nothing to bring back; ask me to show something."
    if part in HUD_PARTS or part == "all":
        names = list(workspace.INFO_CARDS) * (part != "chat") + ["chat"] * (part != "info")
        workspace.set_mode(names, "open" if show in (True, "true", "yes") else "hidden")
        if open_window:
            hud.open_hud()
        return f"{'Showing' if show in (True, 'true', 'yes') else 'Hid'} {'everything' if part == 'all' else 'the ' + part + ' panel'}."
    hud.open_hud()
    return "HUD opened."

def shut_down():
    return "M.I.N.D will shut down after your reply. Say a short goodbye."

# ---------- Tool list the brain reads ----------
def tool(tool_name, description, required=(), **params):
    return {"type": "function", "function": {
        "name": tool_name, "description": description,
        "parameters": {"type": "object", "properties": params, "required": list(required)}}}

def text(description="", choices=None):
    t = {"type": "string"}
    if description:
        t["description"] = description
    if choices:
        t["enum"] = choices
    return t

def number(description=""):
    return {"type": "number", "description": description} if description else {"type": "number"}

# Kept short on purpose: this whole list is sent with every request, and Groq's free
# limit is 8000 tokens a minute (long descriptions = fewer requests = waiting).
BOOL = {"type": "boolean"}
def project_terminal(action="list", project="", command="", where=""):
    # runner.py: run a project's own script / stop what runs in it (like Ctrl+C) / list what runs
    import runner
    if action == "run":
        return runner.run(project, command, where, heard=state.last_user_text or "")
    if action == "stop":
        return runner.stop(project, where)
    return runner.running(project, where)

TOOLS = [
    tool("play_youtube", "Play a song/video now (opens YouTube itself; typing in a search box = type_into).",
         ["query"], query=text("e.g. 'Rathinamo Saurav Srisan'"), account=text("")),
    tool("media_control", "What's playing: play_pause, next, previous, stop, replay (from its start), forward/back "
         "(seconds), faster/slower, captions, fullscreen, what (its title).",
         ["action"], action=text("", ["play_pause", "next", "previous", "stop", "replay", "forward", "back", "faster",
                                      "slower", "captions", "fullscreen", "what"]), seconds=number("")),
    tool("laptop", "The laptop itself: screen brightness, screen off, sleep/shutdown/restart (cancel_power stops it), "
         "Windows dark/light mode, screenshot (saved + copied), new_folder (value=name, where=desktop...), "
         "bluetooth_connect / bluetooth_disconnect (value = the device's name AS THEY SAID IT: TWS, Airdopes, "
         "Ozone...; none said = it lists them), "
         "settings (value=what: wifi, night light, updates... opens that Windows Settings page).",
         ["action"], action=text("", ["brightness_up", "brightness_down", "brightness_set", "brightness", "screen_off",
                                      "sleep", "shutdown", "restart", "cancel_power", "dark_mode", "light_mode",
                                      "screenshot", "new_folder", "bluetooth_connect", "bluetooth_disconnect",
                                      "settings"]), value=text(""), where=text("")),
    tool("open_url", "Open a website/search in Chrome (account: a Chrome account they named, or their number from 'Which "
         "Chrome?'). New tab: 'about:blank'. Ask ChatGPT: https://chatgpt.com/?q=..., Claude: https://claude.ai/new?q=...",
         ["url"], url=text(""), account=text("")),
    tool("type_text", "Type into the app in front. After opening an app, wait ~3s.",
         ["text"], text=text(""), wait_seconds=number(""), press_enter=BOOL),
    tool("press_keys", "ANY keyboard shortcut in the app in front: ctrl+c, ctrl+v, shift+enter, alt+tab, win+d, "
         "ctrl+shift+p, ctrl+/, ctrl+` , F5, pageup, numpad1. Names: ctrl shift alt win enter tab esc space "
         "backspace delete insert arrows home end pageup pagedown F1-F24, punctuation by its symbol. "
         "times = press it again and again (e.g. down 5 times).",
         ["keys"], keys=text(""), times=number("")),
    tool("floating_window", "Floating reactor: show/hide/move (corner or nudge a side; far=a lot). size: bigger, smaller or a percent 50-200.", ["action"], action=text("", ["show", "hide", "move"]),
         position=text("", ["top-left", "top-right", "bottom-left", "bottom-right", "up", "down", "left", "right"]),
         far=BOOL, size=text("")),
    tool("open_hud", "Open the HUD ('hub', 'dashboard'), close it (part=window show=false) or hide/show a part.", part=text("", ["info", "chat", "pictures", "all", "window"]), show=BOOL),
    tool("show_on_hud", "Pictures+facts on the HUD ('show me X', 'what is X'). items: your own 3-5 picks "
         "with a note each. products=true: to buy. hide=clear. again=true: again.",
         topic=text(""), hide=BOOL, again=BOOL, products=BOOL,
         items={"type": "array", "items": {"type": "object", "properties": {"name": text(""), "note": text("")}}}),
    tool("shop_links", "Open/send to phone the HUD picks' shop pages.",
         [], store=text("", ["amazon", "flipkart"]), which=text("all/1/2/name"), to_phone=BOOL),
    tool("fix_grammar", "Fix grammar/spelling of their writing (reads the highlighted text or their text box "
         "itself; never read_screen). replace=true when they say replace/yes to replacing.", [], text=text(""), replace=BOOL),
    tool("find_video", "A video they can only describe (about).", ["about"], about=text("")),
    tool("jarvis_mode", "Jarvis mode HUD app: on/off; show = a window to show live in it, only if they named one.", [],
         on=BOOL, show=text(""), close_view=BOOL),
    tool("do_not_disturb", "They're on a call or busy ('I'm on a call', 'don't disturb me for an hour'): no listening or talking for this long. off=true ends it early.", [], minutes=number(""), off=BOOL),
    tool("hud_widget", "HUD widgets: add_clock (city, hours 12/24), remove_clock, hide/show/minimize (weather, internet, laptop, limits, chat, clock, logo, windows, a city clock), reset.", ["action"], action=text("", ["add_clock", "remove_clock", "hide", "show", "minimize", "reset"]), name=text(""), city=text(""), hours=text("")),
    tool("change_setting", "Change a setting / show-hide a HUD card (plain words: 'weather card', 'water reminder', 'colour'/'theme' (cyan/gold/green/violet/white), 'phone pairing'; wrong name = the list back); name=open = Controls panel.", ["name"], name=text(""), value=text("")),
    tool("open_usual", "Their usual apps/tabs ('as usual'); yesterday = yesterday's projects, apps and exact tabs (also 'work mode', 'where I left off'); save = what's open now.", [],
         action=text("", ["open", "yesterday", "list", "save", "remove", "forget"]), what=text("")),
    tool("my_day", "How was my day / where did my time go / how long did I code (today or yesterday).", [], when=text("", ["today", "yesterday"])),
    tool("about_mind", "About M.I.N.D itself: founder, how it works, restart, fix, upgrade, uninstall, reinstall. show=true: HUD.",
         [], question=text(""), show=BOOL),
    tool("restart_mind", "Restart M.I.N.D itself.", []),
    tool("update_mind", "M.I.N.D updates: check = is a new version out; install = update now (only when they ask).", ["action"],
         action=text("", ["check", "install"])),
    tool("send_feedback", "Report a bug / give an idea about M.I.N.D to VVP (its maker): text = their own words.", ["text"], text=text(""), kind=text("", ["bug", "idea"])),
    tool("setup_phone", "Set up/pair their phone (phone app): steps + QR code on the HUD.", []),
    tool("what_can_you_do", "Opens the Mind Guide on the HUD. What M.I.N.D can do / features / commands: topic = an area or empty. How to USE M.I.N.D (help, getting started, how do I use you): topic='guide'; a tour / show me around / tutorial: 'tour'; clicks/taps/keys: 'controls'. The phone app: 'phone'. Hide it: 'close'.", [], topic=text("")),
    tool("play_game", "A game ON THE HUD (not YouTube).", [], game=text("", ["snake", "2048", "tictactoe"])),
    tool("typing_practice", "Typing practice on the HUD. seconds=30/60/120: timed test.", [], level=text("", ["easy", "medium", "hard"]), topic=text(""), seconds=number("")),
    tool("tab_action", "Browser tabs: list; switch/pause/play/close one by a title word (close with no name = the tab "
         "showing); close_all; reopen (closed last), new, next, previous, back/forward (a page), refresh.", ["action"],
         action=text("", ["list", "switch", "pause", "play", "close", "close_all", "reopen", "new", "next", "previous",
                          "back", "forward", "refresh"]), name=text("Word in the tab title")),
    tool("open_folder", "Open a code project in VS Code, or a folder (downloads, documents, pictures, desktop).",
         ["name"], name=text("e.g. mind, downloads"), open_with=text("", ["vscode", "explorer"])),
    tool("fix_app", "Fix a misbehaving app (black screen, frozen, won't open): restart it, or open "
         "Windows' Repair page for it (keeps data).", ["name"], name=text(""), action=text("", ["restart", "repair"])),
    tool("find_files", "Find files by name words, kind and/or when.", [], name=text(""),
         kind=text("", ["pdf", "document", "sheet", "slides", "image", "video", "audio", "zip"]),
         when=text("", ["today", "yesterday", "this week", "last week", "this month"])),
    tool("screen_items", "List what can be clicked in the window in front, numbered (kind=videos: just videos).", [], kind=text("", ["all", "videos"])),
    tool("click", "Click a link/button in the window in front: a screen_items number or its name ('Skip ad').", ["which"], which=text("")),
    tool("scroll", "Scroll the window they use. YouTube: row = next row, page = next unseen videos (default). Tell "
         "them briefly what's now in view.", [],
         direction=text("", ["down", "up", "top", "bottom"]), amount=text("", ["row", "page", "little", "lot"])),
    tool("copy", "Copy: last_answer (a chat's whole last reply; a Claude Code chat in VS Code: give project, "
         "e.g. 'copy myshop's response'), words (screen text with them), link, selection, text.",
         [], what=text("", ["last_answer", "words", "link", "selection", "text"]), words=text(""), text=text(""),
         project=text("")),
    tool("paste", "Paste the clipboard into an app/window/tab by name (opens the app if needed) or the one in "
         "front (WhatsApp: whatsapp_chat paste_copied). Sends only if asked.",
         [], where=text("")),
    tool("voice_lock", "Only hear the owner's voice: learn ('learn my voice'), on ('only listen to me'), off.", [], action=text("", ["learn", "on", "off"])),
    tool("type_into", "Type into a box by its name ('Search', 'Message'...) in the window in front "
         "('search lofi in the YouTube search box'). Enter only if they said search/send.",
         ["text"], box=text(""), text=text("")),
    tool("read_screen", "Text of the page/app in front, to read out or answer about (about = topic).",
         [], about=text("")),
    tool("mind_extension", "Their M.I.N.D Chrome extension: status, reload, or open its page.", ["action"], action=text("", ["status", "reload", "open"]), profile=text("")),
    tool("send_to_claude_code", "Text into a project's Claude Code box (replaces it). send: on tell/send/reply. "
         "from_chat: the 'paste this' part on screen. suggestion: its grey suggested prompt. from_project: copy "
         "that OTHER project's last Claude Code answer into this one.",
         [], project=text(""), text=text(""), from_chat=BOOL, send=BOOL, suggestion=BOOL, from_project=text("")),
    tool("follow_chat", "Do the steps the AI chat on screen gives (file, zip, Claude Code prompt). go=false: plan; go=true after 'go'.", [], go=BOOL, project=text("")),
    tool("answer_questions", "Ask their Claude chat to answer Claude Code's waiting questions. go: as in follow_chat.", [],
         project=text(""), chat=text(""), go=BOOL),
    tool("screenshot_to_chat", "Screenshot pasted into their Claude/ChatGPT chat (chat = its name).", [],
         chat=text(""), where=text("", ["window", "screen"]), note=text("")),
    tool("prompt_status", "Is their Claude Code/Claude/ChatGPT prompt done? Trust its first word (STILL RUNNING/DONE). where = site/project.",
         [], where=text("")),
    tool("open_file", "Open a file: a number from the last find_files list, or a file name.", ["which"], which=text("")),
    tool("send_file_to_phone", "Send a laptop file to their phone (M.I.N.D phone app): a find_files number or a file name "
         "(find_files first if needed).", ["which"], which=text("")),
    tool("close_app", "Close a whole app (WhatsApp, Notepad; Chrome = all tabs). A website (YouTube) = tab_action close.",
         ["name"], name=text("")),
    tool("window_action", "Switch to/minimize/maximize/restore/close an open window. No name = the one they're using "
         "('close this', 'minimize it').",
         [], name=text(""), action=text("", ["focus", "minimize", "maximize", "restore", "close"])),
    tool("life_dashboard", "Life dashboard on the HUD ('my week/month', 'my dashboard/stats/report/progress').",
         days=number("1, 7 or 30")),
    tool("guard_laptop", "Guard/protect/security/watch mode ('keep an eye on my laptop', 'I'm stepping out'): anyone "
         "touching it = photo + lock + phone alert. Can't be turned off by voice.",
         on=BOOL),
    tool("mail_action", "Mail: draft (to+body, or reply: which+body) then ask 'send it?'; send; delete (to Trash); mark_read.",
         ["action"], action=text("", ["draft", "send", "delete", "mark_read"]), which=text(), to=text(),
         subject=text(), body=text(), account=text()),
    tool("check_mail", "Their Gmail: no search_words = unread important; or Gmail search ('from:penny newer_than:7d', 'in:spam'). "
         "which = read one ('2'); open_it = open in Gmail; account = a word of one address; show = the Mail panel on "
         "the HUD ('open my mail'). Never make up mail.", search_words=text(), which=text(), open_it=BOOL, account=text(),
         show=BOOL),
    tool("project_terminal", "Project terminal: run its script/npm install/docker compose up|down; stop = Ctrl+C what runs there.",
         action=text("", ["run", "stop", "list"]), project=text(), command=text("as said"), where=text("backend, frontend...")),
    tool("arrange_windows", "Place windows: 'VS Code left, Claude right', 'side by side', "
         "'WhatsApp top right'; save/restore a named setup ('save this as coding'); swap; "
         "undo = puts back the windows YOU just moved (a plain 'undo that' is press_keys ctrl+z).",
         action=text("", ["arrange", "save", "restore", "undo", "swap", "list", "delete"]),
         windows={"type": "array", "items": {"type": "object", "properties": {
             "name": {"type": "string"}, "spot": {"type": "string", "enum": [
                 "left", "right", "top", "bottom", "top_left", "top_right", "bottom_left", "bottom_right", "full", "center",
                 "left_third", "middle_third", "right_third", "left_two_thirds", "right_two_thirds"]}}, "required": ["name"]}},
         layout=text("setup name")),
    tool("open_app", "Open an installed app (not found: try a suggestion or a website).",
         ["name"], name=text("")),
    tool("show_laptop_map", "A live map on the HUD of what uses the RAM, CPU (heat) and storage.", []),
    tool("system_info", "Battery (laptop + Bluetooth earbuds/headphones), CPU, RAM, disk; speed_test=true: internet speed test (~10s).",
         include_apps=text("Also biggest memory apps (for slowness)", ["yes", "no"]), speed_test=BOOL),
    tool("look_at_screen", "Look at the screen (only when asked about it).",
         question=text("")),
    tool("lock_pc", "Lock the PC, only when clearly asked."),
    tool("get_news", "News headlines, optionally about a topic. Summarise only what they say.",
         topic=text(""), count=number("")),
    tool("web_search", "Search the web for live facts: scores, prices, opening hours, holidays, releases, people, "
         "'latest'/'today' things. Answer from results only, say how recent; unsure = say so. Not for shopping picks.",
         ["query"], query=text("")),
    tool("get_weather", "Weather now, today and tomorrow. Empty city = user's location.", city=text("")),
    tool("change_volume", "Volume: change it, or get = what it is now.", ["action"], action=text("", ["up", "down", "mute", "unmute", "set", "get"]),
         percent=number("Amount, or level for set (default 10)")),
    tool("set_reminder", "Reminder or timer. Work out seconds from now. Same text again = moves it.",
         ["seconds_from_now", "text"], seconds_from_now=number(""), text=text("")),
    tool("cancel_reminder", "Cancel a reminder/timer (which = its words; everything only if they said all). "
         "show=true: list them with the time left.", which=text("Words or time"), everything=BOOL, show=BOOL),
    tool("notes", "Their notes/list (HUD card + phone). add ('note: X', 'jot down'); a time in it = also "
         "remind_in_seconds from now. list ('what's on my list', 'anything I wanted to do'). done/undo/pin/delete/edit/remind/clear_done; "
         "which = words or number. 'Still on your list?' + done = done.", ["action"],
         action=text("", ["add", "list", "done", "undo", "pin", "delete", "edit", "remind", "clear_done"]),
         text=text("The note (add/edit)"), which=text("Which note"), remind_in_seconds=number("")),
    tool("recall", "Look back: past chats ('which song yesterday?'), notes=true, or activity=true (what was on screen).", [], about=text(""),
         when=text("", ["today", "yesterday", "this week", "last week", "this month"]), notes=BOOL, activity=BOOL),
    tool("update_profile", "Change a setting only when clearly asked. name = what to call them ('call me boss'). wake_word: 2+ words. voice: an Edge "
         "id or orpheus-austin. language: tamil/english.",
         ["field", "value"], field=text("", ["name", "real_name", "city", "wake_word", "voice", "language", "chrome_account", "battery_full_at", "water_reminder", "watch_prompts", "notifications"]),
         value=text("")),
    tool("remember_fact", "Remember (or forget) a lasting fact about the user.", ["fact"], fact=text(""), forget=BOOL),
    tool("add_correction", "User says you mishear a word: save heard -> meant.",
         ["heard", "meant"], heard=text(""), meant=text("")),
    tool("whatsapp_chat", "Open a WhatsApp chat; message = their EXACT words only (copied things: paste_copied); "
         "send only if clearly asked.",
         ["name"], name=text(""), message=text(""), send=BOOL, paste_copied=BOOL),
    tool("whatsapp_call", "WhatsApp voice/video call (only if they say call). Never claim a call unless this says so.", ["name"], name=text(""), video=BOOL),
    tool("save_contact", "Save someone's phone number (for exact WhatsApp chats).",
         ["name", "phone"], name=text(""), phone=text("with country code")),
    tool("send_to_phone", "Send something to the USER'S OWN phone (M.I.N.D phone app), e.g. 'send this to my phone'. "
         "Messages to other people = whatsapp_chat.", text=text(""), screenshot=BOOL),
    tool("go_offline", "Turn your mic off (offline) or back on (online).", offline=BOOL),
    tool("run_routine", "Run a saved routine (several actions at once), e.g. work mode, good night.",
         ["name"], name=text("")),
    tool("save_routine", "Create/change a routine ('when I say X, do A and B'); steps=tool calls, none=delete.", ["name"], name=text(""),
         steps={"type": "array", "items": {"type": "object", "properties": {
             "tool": {"type": "string"}, "args": {"type": "object"}}, "required": ["tool"]}}),
    tool("end_conversation", "User is done (bye, that's all, thanks)."),
    tool("shut_down", "Fully close M.I.N.D."),
]

# After these tools, the conversation ends (so playing music isn't heard as you talking)
ENDS_CONVERSATION = {"play_youtube"}

FUNCTIONS = {
    "play_youtube": play_youtube, "media_control": media_control,
    "open_url": open_url,
    "type_text": type_text, "press_keys": pc.press_keys, "close_app": close_app,
    "tab_action": tab_action, "floating_window": floating.window_tool, "change_setting": settings.change_setting, "hud_widget": workspace.hud_widget, "do_not_disturb": calls.do_not_disturb, "window_action": window_action, "laptop": __import__("laptop").laptop, "arrange_windows": layouts.arrange_windows, "project_terminal": project_terminal, "check_mail": __import__("gmail").check_mail, "mail_action": __import__("gmail").mail_action, "guard_laptop": __import__("guard").guard_laptop, "life_dashboard": __import__("life").life_dashboard, "open_hud": open_hud, "show_on_hud": showcase.show_on_hud,
    "shop_links": showcase.shop_links,
    "find_video": finder.find_video, "jarvis_mode": overlay.jarvis_mode, "open_usual": usual.open_usual, "typing_practice": apps.typing_practice, "play_game": apps.play_game, "what_can_you_do": apps.what_can_you_do, "setup_phone": phone_setup.setup_phone, "update_mind": updater.update_mind, "send_feedback": feedback.send_feedback, "about_mind": selfknow.about_mind, "restart_mind": selfknow.restart_mind, "my_day": my_day,
    "fix_grammar": writing.fix_grammar, "open_folder": open_folder,
    "system_info": system_info, "show_laptop_map": sysmap.show_laptop_map, "lock_pc": pc.lock_pc, "look_at_screen": pc.look_at_screen,
    "get_news": get_news, "web_search": web_search,
    "open_app": open_app, "get_weather": get_weather,
    "change_volume": change_volume, "set_reminder": set_reminder, "cancel_reminder": cancel_reminder,
    "notes": notes.tool, "recall": diary.recall,
    "update_profile": update_profile, "remember_fact": remember_fact, "add_correction": add_correction,
    "end_conversation": end_conversation, "shut_down": shut_down,
    "whatsapp_chat": whatsapp_chat, "save_contact": save_contact,
    "send_to_phone": send_to_phone,
    "go_offline": go_offline,
    "run_routine": run_routine, "save_routine": save_routine,
    "fix_app": fix_app, "find_files": pc.find_files, "open_file": pc.open_file,
    "send_file_to_phone": phone.send_file_to_phone,
    "screen_items": pc.screen_items, "click": pc.click, "scroll": pc.scroll,
    "copy": copy, "paste": paste, "voice_lock": voice_lock, "whatsapp_call": whatsapp_call,
    "type_into": type_into, "read_screen": pc.read_screen, "prompt_status": watcher.prompt_status, "send_to_claude_code": watcher.to_claude_code, "follow_chat": chores.follow_chat, "answer_questions": chores.answer_questions, "screenshot_to_chat": chores.screenshot_to_chat, "mind_extension": mind_extension,
}

# ---------- Sending the brain only the tools it may need ----------
# The full tool list is ~85% of every request. Most requests only need one group ("play X" = music),
# so the brain gets just those groups: requests are 3-4x smaller, faster, and the free limit lasts
# much longer. If no group matches ("yes", "do it", Tamil...), the brain gets ALL tools, like before.
TOOL_GROUPS = [
    # (words that point to this group, its tools)
    (r"song|music|play|pause|resume|next|previous|skip|volume|louder|quieter|softer|mute|sound|lofi|video|youtube|track",
     ["play_youtube", "media_control", "change_volume", "tab_action"]),
    (r"open|search|google|website|site|tab|tabs|chatgpt|claude|gmail|browser|chrome|account|mail|url|\.com|reopen",
     ["open_url", "tab_action", "open_app", "open_folder", "press_keys"]),
    (r"open|close|app|apps|window|minimi[sz]e|maximi[sz]e|switch|type|write|press|shortcut|key|keys|enter|paste|quit|exit",
     ["open_app", "close_app", "window_action", "press_keys", "type_text", "tab_action"]),
    (r"side by side|split|arrange|layout|setup|left|right|half|corner|snap|tile|undo|swap|put|move|place|screen",
     ["arrange_windows", "window_action", "open_app"]),
    (r"terminal|npm|pnpm|yarn|script|server|backend|frontend|docker|compose|ctrl|running|stop",
     ["project_terminal"]),
    (r"mail|mails|email|emails|gmail|inbox|unread|important|e-mail|mailed|sent me|wrote|spam|draft|reply|compose",
     ["check_mail", "mail_action", "open_url"]),
    (r"dashboard|my week|my month|this week|this month|how was my|life|stats|statistics|report|progress|summary|"
     r"overview|insights|hours did i|how much did i|how much time|how long did i",
     ["life_dashboard", "my_day"]),
    (r"guard|guarding|protect|protection|security|secure|watch my laptop|watch mode|keep an eye|anyone touches|"
     r"someone touches|intruder|stranger|thief|leaving|walking away|stepping out|going out|be right back|brb|"
     r"lock it if|safe mode",
     ["guard_laptop", "lock_pc"]),
    (r"brightness|brighter|bright|dim|dimmer|dark|light mode|screenshot|screen ?shot|capture|sleep|hibernate|shut ?down|"
     r"power off|switch off|restart|reboot|bluetooth|wi-?fi|night light|airplane|flight mode|hotspot|battery saver|"
     r"new folder|create a folder|make a folder|windows settings|control panel|updates?|screen off|turn off the screen|"
     r"earbuds?|headphones?|connect|disconnect|pair",
     ["laptop"]),
    (r"project|projects|folder|folders|code|vs|downloads|documents|desktop",
     ["open_folder", "open_app", "find_files", "open_file"]),
    (r"file|files|pdf|pdfs|doc|docx|document|documents|excel|sheet|spreadsheet|ppt|slides|resume|cv|photo|photos|"
     r"picture|pictures|image|images|video|videos|zip|download|downloaded|saved|find|where|first|second|third|last one",
     ["find_files", "open_file", "open_folder", "send_file_to_phone"]),
    (r"fix|repair|reset|restart|broken|black|blank|frozen|stuck|hang|hanging|crash|crashed|crashing|issue|problem|"
     r"working|responding|error",
     ["fix_app", "open_app", "close_app", "system_info"]),
    (r"battery|cpu|ram|memory|disk|storage|heat|hot|map|slow|speed|internet|wifi|laptop|pc|computer|system|charge|charging|bluetooth|earbuds?|earphones?|headphones?|headset|buds|airdopes|neckband",
     ["system_info", "show_laptop_map"]),
    (r"weather|rain|raining|temperature|hot|cold|umbrella|forecast|news|headlines",
     ["get_weather", "get_news"]),
    (r"search|google|who|won|score|match|price|cost|rate|open|closed|holiday|when|latest|today|release|released|"
     r"happened|happening|live|result|results|winner|election|stock|gold|petrol|movie",
     ["web_search", "get_news"]),
    (r"copy|copied|paste|clipboard|response|answer|reply|replied|said|link|url|selected|selection|notepad|text",
     ["copy", "paste", "open_app", "whatsapp_chat", "tab_action", "window_action"]),
    (r"scroll|scrolling|click|tap|press|select|choose|pick|button|link|links|video|videos|watch|skip|ad|ads|like|one|"
     r"subscribe|first|second|third|fourth|fifth|top|bottom|down|up|page|next|back|showing|options|menu",
     ["screen_items", "click", "scroll", "press_keys"]),
    (r"type|write|search|box|field|fill|enter|input|read|reading|article|page|says|say|summari[sz]e|summary|"
     r"explain|about|this|what's|whats",
     ["type_into", "read_screen", "look_at_screen"]),
    (r"show|picture|pictures|photo|photos|image|images|look|looks|what|who|suggest|recommend|best|good|buy|under|"
     r"hud|clear|hide",
     ["show_on_hud"]),
    (r"amazon|flipkart|link|links|buy|price|order|shop|shopping",
     ["shop_links", "show_on_hud", "send_to_phone"]),
    (r"grammar|grammer|grammatical|spelling|spell|mistake|mistakes|correct|correction|proofread|rephrase|english|"
     r"sentence|sentences|message|mail|email|wrote|written|writing|check|highlighted|selected|replace",
     ["fix_grammar", "paste", "copy"]),
    (r"typing|type faster|wpm|manga|comic",
     ["typing_practice", "open_url"]),
    (r"(set ?up|pair|connect|link|add|install|qr)\b.*\b(phone|mobile)|phone app|mobile app|qr code",
     ["setup_phone"]),
    (r"updat|upgrade|new version|latest version|feedback|report|bug|suggest|idea for (you|mind)|complain|tell (vvp|your (maker|creator|developer))",
     ["update_mind", "send_feedback"]),
    (r"what can you do|what you can do|help|features|abilities|commands|what can i say|how do i use|tour|show me around|tutorial|walk me through",
     ["what_can_you_do"]),
    (r"\b(you|yourself|your|mind|m\.i\.n\.d)\b.*\b(made|make|built|build|creat|founder|owner|invent|born|birthday|old|"
     r"history|story|name|stand|work|restart|reboot|start|stop|turn (on|off)|shut|fix|repair|broken|crash|error|upgrade|"
     r"update|improve|delete|uninstall|remove|install|setup|backup|files|privacy|safe|data|cost|free|limit|version|brain)"
     r"|who (made|built|created) you|your (founder|creator|maker|version|code)|about yourself|restart yourself",
     ["about_mind", "restart_mind"]),
    (r"my day|today|yesterday|time|how long|hours|spent|productive|coding|worked",
     ["my_day", "recall"]),
    (r"game|games|snake|2048|tic|tac|toe|noughts|bored|let's play|play with me",
     ["play_game"]),
    (r"usual|always|every ?day|yesterday|last time|my tabs|same tabs|restore|reopen",
     ["open_usual", "tab_action", "recall"]),
    (r"jarvis|show my|in the hud|inside the hud|live view|screen view|my screen|show .* (window|screen|code)",
     ["jarvis_mode", "open_hud"]),
    (r"video|videos|clip|youtube|find|that one|where (a|the|some)|remember|describ|forgot|what was it|song|hum|humming|sing",
     ["find_video", "play_youtube", "open_url"]),
    (r"hide|show|panel|panels|info|cards|chat|conversation|everything|hud|clean|cleaner",
     ["open_hud", "show_on_hud"]),
    (r"extension|extensions|plugin|addon|add-on",
     ["mind_extension"]),
    (r"prompt|prompts|claude code|paste|claude|chatgpt|gpt|gemini|done|finished|complete|completed|running|ready|reply|replied|answered",
     ["prompt_status", "send_to_claude_code", "follow_chat", "answer_questions"]),
    (r"zip|unzip|download|said|says|told|steps|instructions|question|questions|asking|answers|options",
     ["follow_chat", "answer_questions"]),
    (r"screenshot|screen shot|snip|capture",
     ["screenshot_to_chat"]),
    (r"screen|see|look|showing|watching|reading",
     ["look_at_screen", "recall"]),
    (r"remind|reminder|reminders|timer|alarm|minutes|hours|tomorrow|tonight|cancel",
     ["set_reminder", "cancel_reminder"]),
    (r"note|notes|remember|recall|yesterday|earlier|before|ago|did|doing|was|were|last|history|told",
     ["notes", "recall", "remember_fact"]),
    (r"note|notes|jot|list|to-?do|todo|tick|pin|pending|wanted to",
     ["notes", "set_reminder"]),
    (r"forget|call|name|voice|wake|live|city|mishear|misheard|correction|language|default|always|setting",
     ["remember_fact", "update_profile", "add_correction"]),
    (r"whatsapp|message|text|send|phone|contact|number|screenshot|chat|call|calling|video",
     ["whatsapp_chat", "whatsapp_call", "save_contact", "send_to_phone", "send_file_to_phone"]),
    (r"routine|routines|mode|night|movie|when",
     ["run_routine", "save_routine"]),
    (r"voice|voices|learn|recognise|recognize|only|everyone|everybody|anyone|family|tv",
     ["voice_lock", "update_profile"]),
    (r"lock|offline|online|mic|floating|reactor|hud|hub|dashboard|shut|bye|goodbye|stop|quiet|thanks|that's",
     ["lock_pc", "go_offline", "floating_window", "open_hud", "shut_down", "end_conversation"]),
    (r"setting|settings|control|controls|customi[sz]e|theme|colou?r|card|cards|alert|alerts|notification|notifications|"
     r"water|hide|show|turn off|turn on|switch|enable|disable|text size|clock|animation|animations|voice|pair|pairing|fingerprint",
     ["change_setting"]),
    (r"call|calls|calling|meeting|disturb|busy|quiet|silent",
     ["do_not_disturb"]),
    (r"widget|widgets|clock|clocks|london|singapore|tokyo|dubai|new york|time in|minimi[sz]e|hide|show|layout|reset|card|cards|hud",
     ["hud_widget"]),
]
TOOL_GROUPS = [(re.compile(r"\b(" + words + r")\b", re.I), names) for words, names in TOOL_GROUPS]
# Feelings: just talk like a friend (maybe offer a song), so a weak backup brain can't wander off
# into files or apps (it once searched files for "I'm mood off today")
MOOD = re.compile(r"\b(mood|sad|upset|tired|bored|boring|stressed|stress|angry|lonely|depressed|happy|excited|"
                  r"feel|feeling|feels|cry|crying|frustrated|annoyed|worried|anxious|sleepy|exhausted|"
                  r"miss|love|hate|rough|bad day|good day)\b", re.I)
ALWAYS = ["end_conversation"]  # cheap, and "that's all" can come with anything

def tools_for(text):
    # The tools the brain gets for this request (all of them if nothing points anywhere)
    if re.search(r"[஀-௿]", text):
        return TOOLS  # Tamil words aren't in the groups yet: send everything
    wanted = set(ALWAYS)
    if MOOD.search(text):
        wanted.add("play_youtube")  # cheering up with a song is fine
    for words, names in TOOL_GROUPS:
        if words.search(text):
            wanted.update(names)
    routine_names = [r for r in routines() if r.lower() in text.lower()]
    if routine_names:
        wanted.add("run_routine")
    if wanted == set(ALWAYS):
        return TOOLS  # nothing matched: send everything
    return [t for t in TOOLS if t["function"]["name"] in wanted]

def run_tool(name, args):
    # Runs the tool the brain picked. Returns (result text for the brain, True if it worked).
    func = FUNCTIONS.get(name)
    if not func:
        return f"There is no tool called {name}.", False
    # Ignore settings the tool doesn't have (the brain sometimes adds extra ones)
    known = inspect.signature(func).parameters
    args = {k: v for k, v in args.items() if k in known}
    try:
        return str(func(**args)), True
    except Exception as e:
        print(f"Tool {name} failed:", e)
        return f"The tool failed: {e}", False

# ---------- Quick replies ----------
# For simple actions the brain doesn't need to see the result, so M.I.N.D answers
# right away with a short line instead of asking the brain again.
# (About a second faster, and half the free-limit use. Same lines = cached voice = instant.)
OKAYS = ["Done!", "Got it.", "Sure thing.", "All set.", "There you go.", "Sorted.", "All yours."]

def pick(*lines):
    return random.choice(lines)

def song_name(result):
    # "Playing on YouTube: Rathinamo (Female Version) Lyric Video | Saurav" -> "Rathinamo"
    title = result.split(":", 1)[-1]
    return re.split(r"[|(\[\-–]", title)[0].strip()[:60]

QUICK = {
    "change_volume": lambda a, r: {"up": pick("Turning it up.", "Louder it is."),
                                   "down": pick("Turning it down.", "Bringing it down a bit.")}.get(a.get("action")),
    "media_control": lambda a, r: {"next": pick("Next one coming up.", "Skipping!"), "previous": "Going back one.", "replay": "From the top.",
                                   "stop": "Stopped.",
                                   "play_pause": "Paused." if r.startswith("Paused") else "Playing again."}.get(a.get("action")),
    "play_youtube": lambda a, r: pick(f"Here's {song_name(r)}, enjoy!", f"Playing {song_name(r)}.")
                                 if r.startswith("Playing") else None,
    "set_reminder": lambda a, r: pick("Got it, I'll remind you.", "Done, I'll give you a shout."),
    "go_offline": lambda a, r: "Going offline. Double-tap the core to wake me." if a.get("offline", True)
                  else "I'm back online.",
    "open_app": lambda a, r: app_line(r[7:].strip(" .")) if r.startswith("Opened ") else None,
    "open_folder": lambda a, r: pick(f"Here's {a.get('name', 'it')}. Let's build something!",
                                     f"{a.get('name', 'It')}'s open, happy coding.", f"Opened {a.get('name', 'it')} for you.")
                                if r.startswith("Opened") else None,
    "close_app": lambda a, r: (pick("Closed it.", "Gone!", "Closed, one less thing on screen.") if r.startswith("Closed")
                              else pick("Closed that tab.", "Tab's gone.") if r.startswith("Close:") else None),
    "floating_window": lambda a, r: floating_line(a, r),
    "copy": lambda a, r: pick("Copied it.", "Got it copied.") if r.startswith("Copied") else None,
    "type_into": lambda a, r: (pick("Searched it.", "Done, search is in.") if "pressed Enter" in r
                               else pick("Typed it in.", "It's in the box.")) if r.startswith("Typed") else None,
    "paste": lambda a, r: (pick("Pasted.", "Done, pasted it.") + (" Sent too." if "Enter" in r else ""))
                          if r.startswith("Pasted") else None,
    # Still running = a fixed line (the brain once read "still running" as "just finished")
    "mind_extension": lambda a, r: ("Reloading it, give it a minute." if r.startswith("Told") else
                                    "Here's the extensions page." if r.startswith("Opened") else None),
    "prompt_status": lambda a, r: f"Okay {call_me()}." if r.startswith("STILL RUNNING") else None,
    "open_file": lambda a, r: pick("Here it is.", "Opening it now.") if r.startswith("Opened") else None,
    "tab_action": lambda a, r: None if a.get("action") == "list" or r.startswith("No") else {
        "pause": pick("Paused.", "Paused it for you."), "play": pick("Playing again.", "And we're back."),
        "close": pick("Closed that tab.", "Tab's gone."), "close_all": "Closed them all.",
        "switch": pick("There it is.", "Switched.")}.get(a.get("action"), "Done."),
    "window_action": lambda a, r: None if r.startswith(("No", "Not")) else {
        "minimize": pick("Tucked it away.", "Minimized."), "maximize": pick("Made it big.", "Full size now."),
        "focus": pick("There it is.", "Brought it up.")}.get(a.get("action"), "Done."),
    "whatsapp_chat": lambda a, r: (None if not r.startswith("Opened")  # not found: the brain asks who
                                   else ("Sent it." if "Enter" in r else "Pasted it in the chat, not sent yet.")
                                   if a.get("paste_copied") in (True, "true", "yes") and "Pasted" in r
                                   else None if a.get("paste_copied") in (True, "true", "yes")
                                   else pick("WhatsApp's ready.", "Chat's open.")),
    "run_routine": lambda a, r: pick("All set!", "Done, all set.") if r.startswith("Ran") else None,
    "save_routine": lambda a, r: (pick("Got it, routine saved.", "Saved! Just say the name.") if r.startswith("Saved")
                                  else "Deleted." if r.startswith("Deleted") else None),
    "remember_fact": lambda a, r: ("Forgotten." if a.get("forget") else pick("Got it, I'll remember that.", "Noted, I won't forget."))
                                  if not r.startswith("No") else None,
    "update_profile": None, "add_correction": None,
    "press_keys": None, "open_hud": lambda a, r: (pick("There you go.", "Here's the big screen.") if r == "HUD opened."
                              else pick("Done, cleaner now.", "Sorted.") if r.startswith("Hid")
                              else pick("It's back.", "There you go.")),
    "fix_grammar": lambda a, r: grammar_line(r),
    "shop_links": lambda a, r: (None if not r.startswith(("Opened", "Sent")) else
                                pick("Sent the links to your phone.", "Links are on your phone.") if r.startswith("Sent")
                                else pick("Opened them for you. Happy shopping!", "There you go, the shop pages are open.")),
    "lock_pc": lambda a, r: pick("Locking up. See you soon!", "Locked. Take a break!"), "open_url": None, "type_text": None,
    "end_conversation": lambda a, r: pick("Alright, I'm here if you need me.", "Cool, catch you later."),
    "shut_down": lambda a, r: "Shutting down. See you!",
}

def grammar_line(result):
    # Short spoken line after a grammar fix (the details are on the HUD and the floating reactor)
    if result.startswith("Fixed"):
        if (state.offer or {}).get("replace"):
            return pick("Fixed it and copied it. Want me to replace your text?",
                        "Done, it's copied. Should I replace yours with it?")
        return pick("Fixed it and copied it, ready to paste.", "Done, the better version is copied.")
    if result.startswith("Replaced"):
        return pick("Replaced it. Have a look before you send.", "Swapped it in, not sent.")
    if result.startswith("Checked"):
        return pick("Looks good already!", "That's already correct.")
    return None  # it couldn't: the brain explains

def app_line(app):
    return pick(f"{app}'s up.", f"Here's {app}.", f"{app}, coming right up.")

def floating_line(args, result):
    if not result.startswith("Floating"):
        return None
    if args.get("action") == "hide":
        return pick("Hiding. Just ask if you want me back.", "Okay, out of your way.")
    if args.get("size"):
        return pick("There you go, that's its size now.", "Resized. It'll stay like that.")
    way = args.get("position")
    if way in ("up", "down", "left", "right"):
        if args.get("far"):
            return pick(f"Moved it way {way}.", f"Pushed it well {way}. Better?")
        return pick(f"Moved it {way} a bit.", f"Nudged {way}. Better?")
    if args.get("action") == "move":
        return pick("Moved over there.", "New spot, nice.")
    return pick("I'm right here in the corner.", "Floating and ready.")

def quick_reply(name, args, result):
    # The line to say for a quick tool, or None if the brain should answer instead
    if str(result).startswith("Which Chrome?"):
        return result  # the numbered question itself (the brain once said "All set." here, and nothing opened)
    if name not in QUICK:
        return None
    make = QUICK[name]
    if make is None:
        if str(result).startswith(("Could", "Couldn't", "No ", "Say ", "Pick ", "Sorry")):
            return None  # it didn't work: the brain explains
        return random.choice(OKAYS)  # a simple action with no special line
    return make(args, result)  # None = it didn't work: the brain explains (it used to say "Done!" anyway)
