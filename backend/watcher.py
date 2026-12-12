# Watches your AI prompts: Claude Code (VS Code / terminal), and Claude / ChatGPT / Gemini in Chrome.
# "Mind, is that prompt done?" -> prompt_status(), and it says by itself "Your Claude Code prompt
# in myshop is done" when a long one finishes while you're looking at something else.
#  - Claude Code writes each session to ~/.claude/projects/<project>/<session>.jsonl; a finished turn
#    ends with stop_reason "end_turn", a working one with "tool_use" (VS Code hides its screen from
#    the screen-reader API, so the file is the only way to know).
#  - Web chats: the M.I.N.D Chrome extension reports every tab (even hidden ones). Without it, only the
#    tab in front of each Chrome window can be read (a "Stop" button = still writing); Claude's own
#    "reply finished" notification covers a hidden Claude tab (notices.py -> from_notification).
import os
import sys
import re
import glob
import json
import time
import threading
import win32gui
from memory import profile, call_me
import state

SESSIONS = os.path.expanduser(r"~\.claude\projects")
RECENT_HOURS = 6        # Claude Code sessions touched within this time are watched
TAIL_BYTES = 3_000_000  # only the end of a session file is read (they get big)
STUCK_SECONDS = 75      # one step this long = it may be waiting for your OK
LONG_RUN = 3           # prompts that ran at least this long are announced when you're on another tab
CHAT_SITES = {"claude.ai": "Claude", "chatgpt.com": "ChatGPT", "chat.openai.com": "ChatGPT",
              "gemini.google.com": "Gemini"}
STOP_BUTTON = re.compile(r"^stop( (response|responding|streaming|generating))?$", re.I)
ANSWER_BUTTONS = re.compile(r"^(copy|copy response|retry|good response|bad response|read aloud|regenerate|"
                            r"more actions|share|edit)$", re.I)
PAGE_JUNK = re.compile(r"can make mistakes|double-check|messages left|reset in|add files|"
                       r"voice mode|session:|notifications|scroll to bottom|finished the response", re.I)

# ---------- Claude Code ----------
cache = {}  # file -> (modified time, parsed status), so unchanged files aren't read again

def first_words(text, words=30):
    # The start of a reply, without markdown, for speaking
    text = re.sub(r"```.*?```", " ", text, flags=re.S)
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)  # [file.py](path) -> file.py
    text = re.sub(r"[*_`#>|]", "", text)
    # Labels the page reads out but you don't need: "Claude responded:", file cards "MyShop v2 Code · HTML", "Shared a file,"
    text = re.sub(r"^\s*(Claude|ChatGPT|Gemini) (responded|said)\s*:\s*", "", text, flags=re.I)
    text = re.sub(r"\S[^.·\n]{0,60}\bCode\s*·\s*\w+\b|\bShared (a|\d+) files?,?", " ", text, flags=re.I)
    text = " ".join(text.split())
    cut = text.split()
    if len(cut) <= words:
        return text
    # Stop at the end of a sentence when there is one in reach ("Yes, add it. And don't remove it later — on..."
    # was read out with the half sentence and "dot dot dot"; now it's "Yes, add it.")
    start = " ".join(cut[:words])
    ends = [m.end() for m in re.finditer(r"[.!?](?=\s|$)", start)]
    if ends and len(start[:ends[-1]].split()) >= 3:
        return start[:ends[-1]]
    return start + "..."

opened = {}  # session file -> the folder that session was opened in

def opened_in(path):
    # The folder the Claude Code session was OPENED in = the VS Code window you see. (Its commands move around:
    # a session opened in "Workspace" ran `cd apps/myshop`, and Mind announced "Claude Code in myshop".)
    if path not in opened:
        found = ""
        try:
            with open(path, "rb") as f:
                for line in f.read(400_000).decode("utf-8", "ignore").splitlines():
                    if '"cwd"' not in line:
                        continue
                    try:
                        found = json.loads(line).get("cwd", "")
                    except Exception:
                        continue
                    if found:
                        break
        except OSError:
            pass
        if not found:
            return ""  # (not written yet: looked at again next time)
        opened[path] = found
    return opened[path]

def read_session(path):
    # {"title", "project", "status": running/done/stopped/error, "prompt", "reply", "since"}
    size = os.path.getsize(path)
    with open(path, "rb") as f:
        f.seek(max(0, size - TAIL_BYTES))
        lines = f.read().decode("utf-8", "ignore").splitlines()
    info = {"title": "", "project": "", "status": "", "prompt": "", "reply": "", "since": 0.0}
    started = {}  # steps started that have no result yet: id -> how long that kind of step may take
    asks = {}     # question boxes it showed you: id -> the question
    for line in lines:
        try:
            entry = json.loads(line)
        except Exception:
            continue  # (the first line is usually cut in half)
        kind = entry.get("type")
        if kind == "ai-title":
            info["title"] = entry.get("aiTitle", "")
        elif kind == "last-prompt":
            info["prompt"] = entry.get("lastPrompt", "")
        if entry.get("isSidechain") or kind not in ("user", "assistant"):
            continue
        info["project"] = project_name(opened_in(path) or entry.get("cwd", "")) or info["project"]
        info["inside"] = project_name(entry.get("cwd", "")) or info.get("inside", "")  # (where it's working now)
        message = entry.get("message", {})
        content = message.get("content", [])
        if kind == "user":
            for part in content if isinstance(content, list) else []:
                if part.get("type") == "tool_result":
                    started.pop(part.get("tool_use_id"), None)  # (that step is finished)
            texts = [content] if isinstance(content, str) else [c.get("text", "") for c in content if c.get("type") == "text"]
            if not texts or entry.get("isMeta") or entry.get("isCompactSummary"):
                continue  # tool results and system notes aren't you typing
            if any("[Request interrupted" in t for t in texts):
                info["status"] = "stopped"
                continue
            info.update(status="running", reply="", since=stamp(entry))
            started.clear()
        else:
            words = " ".join(c.get("text", "") for c in content if c.get("type") == "text").strip()
            if words:
                info["reply"] = words
            for part in content if isinstance(content, list) else []:
                if part.get("type") == "tool_use":
                    started[part.get("id")] = step_time(part)
                    if part.get("name") == "AskUserQuestion":  # its question box (asks[id] = the first question)
                        asks[part.get("id")] = first_question(part.get("input") or {})
            if entry.get("isApiErrorMessage"):
                info["status"] = "error"
            elif message.get("stop_reason") in ("end_turn", "stop_sequence"):
                info["status"] = "done"
            else:
                info["status"] = "running"
    # Only a step that STARTED and has no result yet can be waiting for your OK. Between steps Claude is just
    # thinking ("Mulling..."), which can take minutes; that used to be called "stuck" (gameroom, 3 Nov).
    info["patience"] = max(started.values()) if started else None
    # A question box with no answer yet = it's ASKING you, right now (it used to count as a long step: only
    # after 75 s, and never while its window was in front, so a admin-panel question on 16 Nov went unnoticed)
    waiting_on = [asks[i] for i in started if i in asks]
    if waiting_on and info["status"] == "running":
        info["status"], info["question"] = "asking", waiting_on[-1] or "a question"
    return info

def first_question(ask):
    # The first question of an AskUserQuestion step, as one short line ("Ticket rule: what should the badge count?")
    questions = ask.get("questions") or []
    if not questions or not isinstance(questions[0], dict):
        return ""
    q = questions[0]
    more = f" (and {len(questions) - 1} more)" if len(questions) > 1 else ""
    return (q.get("question") or q.get("header") or "").strip()[:160] + more

LONG_TOOLS = {"Agent", "Task", "Workflow"}  # helpers that run for many minutes by design

SHELL_TOOLS = {"Bash", "PowerShell"}
SHELL_LIMIT = 120  # a command with no time limit of its own may run this long

def step_time(part):
    # How long this one step may run before "it might need your OK" (a long test isn't a question)
    ask = part.get("input") or {}
    if part.get("name") in LONG_TOOLS:
        return 15 * 60
    if part.get("name") in SHELL_TOOLS and not ask.get("run_in_background"):
        limit = ask["timeout"] / 1000 if isinstance(ask.get("timeout"), (int, float)) else SHELL_LIMIT
        return limit + 15
    return STUCK_SECONDS

INNER_FOLDERS = {"backend", "frontend", "src", "app", "server", "client", "api", "web"}

def project_name(folder):
    # "...\M.I.N.D\backend" -> "M.I.N.D" (Claude Code often runs in a project's inner folder)
    parts = [p for p in re.split(r"[\\/]", folder) if p]
    for depth in range(len(parts), 1, -1):  # the project's main folder (has .git): "...\M.I.N.D\extension" -> M.I.N.D
        if os.path.isdir(os.path.join(os.sep.join(parts[:depth]) + os.sep, ".git")):
            return parts[depth - 1]
    while len(parts) > 1 and parts[-1].lower() in INNER_FOLDERS:
        parts.pop()
    return parts[-1] if parts else ""

def stamp(entry):
    # The entry's time as seconds (Claude Code writes "2026-10-28T09:15:02.123Z")
    try:
        import calendar
        return min(time.time(), calendar.timegm(time.strptime(entry["timestamp"][:19], "%Y-%m-%dT%H:%M:%S")))
    except Exception:
        return time.time()

def claude_code_sessions():
    # Every Claude Code session used recently, newest first
    found = []
    for path in glob.glob(os.path.join(SESSIONS, "*", "*.jsonl")):
        try:
            modified = os.path.getmtime(path)
        except OSError:
            continue
        if time.time() - modified > RECENT_HOURS * 3600:
            continue
        if path not in cache or cache[path][0] != modified:
            try:
                cache[path] = (modified, read_session(path))
            except Exception:
                continue
        info = dict(cache[path][1], key=path, where="Claude Code", modified=modified)
        if info["status"] == "running" and info.get("patience") and time.time() - modified > info["patience"]:
            info["status"] = "waiting"  # one step for a long time: likely asking for your OK
        if info["status"]:
            found.append(info)
    return sorted(found, key=lambda s: -s["modified"])

# ---------- Claude / ChatGPT / Gemini in Chrome ----------
def page_address(hwnd):
    import pc
    uia = pc.automation()  # first: it rebuilds the helper below if a Windows update broke it
    from comtypes.gen.UIAutomationClient import IUIAutomationValuePattern
    bar = uia.ElementFromHandle(hwnd).FindFirst(4, uia.CreatePropertyCondition(30003, 50004))  # 50004 = edit box
    try:
        return bar.GetCurrentPattern(10002).QueryInterface(IUIAutomationValuePattern).CurrentValue  # 10002 = value
    except Exception:
        return ""

def web_chats(with_reply=False):
    # Chats from the M.I.N.D Chrome extension (every tab, even in the background), plus
    # chats in front of Chrome windows read with the screen-reader API (profiles without the extension)
    import pc
    import browser
    chats = [{"key": c["key"], "where": c.get("site", "Claude"), "hwnd": None, "ext": True,
              "title": c.get("title", ""), "project": "", "active": c.get("active"),
              "status": "running" if c.get("running") else "done",
              "prompt": c.get("prompt", ""), "reply": c.get("reply", ""),
              "question": c.get("question", "")} for c in browser.chats()]
    known = {c["title"] for c in chats}
    for hwnd in pc.chrome_windows():
        title = win32gui.GetWindowText(hwnd)
        if not title or title in pc.MIND_WINDOWS:
            continue
        if re.sub(r"\s*-\s*(Claude|ChatGPT|Gemini|Google Chrome).*$", "", title) in known:
            continue  # the extension already reports this one
        address = page_address(hwnd).lower()
        site = next((name for host, name in CHAT_SITES.items() if host in address), "")
        if not site:
            continue
        try:
            buttons = [name for *_, name, kind, _ in pc.clickables(hwnd, unique=False)]
        except Exception:
            continue
        running = any(STOP_BUTTON.match(name) for name in buttons)
        chat = {"key": f"web:{hwnd}:{address.split('?')[0]}", "where": site, "hwnd": hwnd,
                "title": re.sub(r"\s*-\s*(Claude|ChatGPT|Gemini|Google Chrome).*$", "", title),
                "project": "", "status": "running" if running else "done", "prompt": "", "reply": ""}
        if with_reply and not running:
            chat["reply"] = last_answer_text(hwnd)
        chats.append(chat)
    return chats

def last_answer_text(hwnd):
    # The end of the latest answer: the last long line above the latest answer's buttons
    # (Copy / Retry / Good response...). Below those is the box you type in, which isn't the answer.
    import pc
    try:
        lines = [" ".join(l.split()) for l in pc.page_text(hwnd).splitlines()]
    except Exception:
        return ""
    buttons = [i for i, l in enumerate(lines) if ANSWER_BUTTONS.match(l)]
    if buttons:
        end = buttons[-1]
        while end - 1 in buttons or (end > 0 and not lines[end - 1]):  # go to the first button of that row
            end -= 1
        lines = lines[:end]
    lines = [l for l in lines if len(l) >= 40 and not PAGE_JUNK.search(l)]
    return lines[-1] if lines else ""

# ---------- The prompt_status tool ----------
def ago(seconds):
    minutes = int(seconds // 60)
    return "just now" if minutes < 1 else f"{minutes} min ago" if minutes < 60 else f"{minutes // 60} h ago"

def describe(job):
    name = job["where"] + (f" in {job['project']}" if job.get("project") else "")
    name += f" ('{job['title'][:50]}')" if job.get("title") else ""
    line = f"{name}: "
    status = job["status"]
    if status == "running":
        line += "still running" + (f", for {ago(time.time() - job['since']).replace(' ago', '')}" if job.get("since") else "")
    elif status == "waiting":
        line += f"stuck on one step for {ago(time.time() - job['modified']).replace(' ago', '')}, probably waiting for their OK"
    elif status == "asking":
        line += f"ASKING them a question (waiting for their answer): {job.get('question', '')}"
    elif status == "done":
        line += "done" + (f" {ago(time.time() - job['modified'])}" if job.get("modified") else "")
    elif status == "stopped":
        line += "they stopped it"
    else:
        line += "it hit an error"
    if job.get("prompt"):
        line += f". Prompt: {first_words(job['prompt'], 15)}"
    if job.get("reply") and status != "running":
        line += f". Reply starts: {first_words(job['reply'])}"
    return line

def prompt_status(where=""):
    # where: "", "claude code"/"vs code", "claude", "chatgpt", "gemini", or a project/chat name
    want = re.sub(r"\b(cloud|clawed|clod|claud)\b", "claude", where.lower().strip())  # how Whisper hears "Claude"
    jobs = []
    code = any(w in want for w in ("code", "vs", "terminal"))
    site = any(w in want for w in ("claude", "chat", "gpt", "gemini"))
    if not want or code or not site:  # "Claude" alone = the website, "Claude Code"/"VS Code" = the editor
        jobs += claude_code_sessions()[:4]
    if not want or not code:
        jobs += web_chats(with_reply=True)
    if want:
        words = [w for w in want.replace("vs code", "claude code").split() if not (code and w == "claude")]
        named = [j for j in jobs if any(w in (j["where"] + " " + j.get("project", "") + " " + j.get("title", "")).lower()
                                        for w in words)]
        if not named:  # a misheard name: watch everything rather than nothing
            jobs = claude_code_sessions()[:4] + web_chats(with_reply=True)
        else:
            jobs = named
    if not jobs:
        return ("No AI prompts found: no Claude Code session in the last few hours, and no Claude/ChatGPT/Gemini "
                "chat found (a chat in a hidden tab is only seen in Chrome profiles with the M.I.N.D extension).")
    # Finished long ago = old news (it once mixed "done 38 min ago" into a running chat's answer)
    fresh = [j for j in jobs if j["status"] in ("running", "waiting", "asking")
             or time.time() - j.get("modified", time.time()) < 15 * 60]
    jobs = fresh or jobs[:1]
    jobs.sort(key=lambda j: j["status"] not in ("running", "waiting", "asking"))  # running ones first
    busy = [j for j in jobs if j["status"] in ("running", "waiting")]
    for job in busy:
        asked.add(job["key"])  # you asked: say it when it finishes, even if you're looking at it
    asking = [j for j in jobs if j["status"] == "asking"]
    # (Live once turned "running for 4 min" into "should be done in about four minutes": no one knows that)
    verdict = ("STILL RUNNING (not done yet). I'll say it out loud when it finishes. Nobody knows WHEN it will "
               "finish: never guess a time (a 'running for X min' below is how long it has run so far)." if busy
               else "WAITING FOR THEIR ANSWER (it asked a question)." if asking else "DONE (nothing is running).")
    return verdict + "\n" + "\n".join(describe(j) for j in jobs[:5])

# ---------- Saying it by itself ----------
seen = {}      # job key -> (status, when it started running)
asked = set()  # prompts you asked about while running: always told when they finish
seen_question = {}  # job key -> the question box already told about
announced = []  # the last announcements (newest last): which chat, so the live brain can go back to it

def recent_announcements(hours=2):
    # [{at, line, where, title, project}] said in the last few hours, newest last (at most 5)
    since = time.time() - hours * 3600
    return [a for a in announced if a["at"] >= since][-5:]

def looking_at(job):
    # True if that chat/project is the window in front right now (then you can see it yourself)
    front = win32gui.GetForegroundWindow()
    if job.get("hwnd"):
        return front == job["hwnd"]
    if job.get("ext"):  # a chat tab: in front of its window, and that window in front
        return bool(job.get("active")) and bool(job["title"]) and job["title"].lower() in win32gui.GetWindowText(front).lower()
    title = win32gui.GetWindowText(front).lower()
    return bool(job.get("project")) and job["project"].lower() in title and "visual studio code" in title

def check(first=False):
    jobs = claude_code_sessions()[:6]
    try:
        jobs += web_chats()
    except Exception:
        pass
    for job in jobs:
        key, status = job["key"], job["status"]
        old_status, started = seen.get(key, ("", 0.0))
        if status == "running" and old_status != "running":
            started = job.get("since") or time.time()
        seen[key] = (status, started)
        if status == "asking":
            # A question box: always told (voice + phone), even while you look at that window, and at once.
            # Once per question (the same question isn't repeated every check).
            if not first and seen_question.get(key) != job.get("question"):
                seen_question[key] = job.get("question")
                tell(job)
            continue
        seen_question.pop(key, None)
        if first or old_status not in ("running", "waiting", "asking") or status == old_status or status == "running":
            continue
        if old_status == "asking" and status != "done":
            continue  # (you answered: it carries on working, nothing to say)
        if job["key"] in asked:
            asked.discard(job["key"])
        elif time.time() - started < LONG_RUN or (looking_at(job) and job.get("where") != "Claude Code"):
            # (Claude Code is ALWAYS told, even with its VS Code window in front: the owner works in that window
            # all day, so "you're looking at it" kept every finished run silent, 2026-11-20. Website chats you're
            # looking at stay quiet: the answer is right there on the page.)
            continue
        tell(job)

def tell(job):
    name = "Claude Code" + (f" in {job['project']}" if job.get("project") else "") if job["where"] == "Claude Code" else job["where"]
    if job["status"] == "waiting":
        line = f"{call_me()}, {name} has been on one step for a while. It might need your OK."
    elif job["status"] == "asking":
        line = f"{call_me()}, {name} is asking you something: {job.get('question') or 'a question'}"
    elif job["status"] == "done":
        if job.get("hwnd"):
            job["reply"] = last_answer_text(job["hwnd"])
        reply = (job.get("reply") or "").strip()
        question = (job.get("question") or "").strip()
        asked_about = question if question and question != "a question" else first_words(reply, 12) if reply.endswith(("?", ":")) else ""
        if asked_about:
            # it stopped to ask you something (a question box, or "...before I search:")
            line = f"{call_me()}, {name} is asking you something: {asked_about}"
        else:
            line = f"{call_me()}, {name} is done."
            if reply:
                line += " It says: " + first_words(reply, 10)
            if job["where"] != "Claude Code":
                # Its answer gives steps (download this, paste that into the project...)? Plan them now and offer.
                try:
                    import chores
                    steps = chores.offer_from_chat(job)
                except Exception as error:
                    steps = ""
                    print(f"(Couldn't read the steps in that answer: {error})")
                if steps:
                    line += f" It has {steps}. (ASK: Want me to set it up?)"
    else:
        return  # stopped by you, or an error (it shows on screen)
    print("(Prompt watcher)", line)
    try:  # open the live voice's connection NOW, so it's ready when main.py hands it the line (saves ~1-2 s)
        import live_brain
        live_brain.noticed["at"] = time.time()
        live_brain.warm()
    except Exception:
        pass
    chime()  # a little sound first, so it doesn't get missed
    state.alerts.append(line)
    # Remembered for the live brain: "continue in that chat you just told me about" (it opened a new
    # Claude chat instead, because it never heard this announcement)
    announced.append({"at": time.time(), "line": line, "where": job["where"],
                      "title": job.get("title", ""), "project": job.get("project", "")})
    del announced[:-20]  # (only the last few matter)
    # Always on the phone too (the owner missed a spoken one without headphones): who, done or asking, what it said
    import phone
    reply = (job.get("reply") or "").strip()
    if job["status"] == "waiting":
        title, body = f"⏳ {name} may need your OK", "It has been on one step for a while."
    elif "asking you something" in line:
        title, body = f"❓ {name} is asking you", line.split("asking you something: ", 1)[-1]
    else:
        title, body = f"✅ {name} is done", first_words(reply, 45) if reply else "Finished your prompt."
    phone.notify(body, title)

def from_notification(texts):
    # A Chrome notification from claude.ai/chatgpt.com/gemini (title, message, site): the reply
    # finished in a tab you can't see (another tab is showing), so the screen reading missed it
    site = next((t for t in texts[::-1] if t and re.search(r"claude\.ai|chatgpt\.com|openai\.com|gemini\.google", t, re.I)), "")
    named = (site or " ".join(texts)).lower()  # (the site line is often hidden: then the AI's name in the text)
    where = next((name for host, name in CHAT_SITES.items() if host.split(".")[0] in named
                  or name.lower() in named), "Claude")
    body = [t for t in texts if t and t != site]
    title = body[0] if body and body[0].lower() != where.lower() else ""
    reply = " ".join(body[1:]) if len(body) > 1 else ""
    if re.fullmatch(r"\s*(\w+ )?(responded|replied|is done|finished)\.?\s*", reply or "x", re.I):
        reply = ""  # just "Claude responded": nothing worth reading out
    # Already said by the screen reading in the last 20 s (same chat): don't say it twice
    if any(a["where"] == where and time.time() - a["at"] < 20 for a in announced):
        return
    tell({"where": where, "status": "done", "title": title, "reply": reply})

def chime():
    if sys.platform.startswith("linux"):
        # (the desktop's own "new message" sound)
        import shutil
        import subprocess
        for words in (("canberra-gtk-play", "-i", "message-new-instant"),
                      ("paplay", "/usr/share/sounds/freedesktop/stereo/message-new-instant.oga")):
            if shutil.which(words[0]):
                subprocess.Popen(words, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                return
        return
    try:
        import winsound
        winsound.PlaySound("SystemNotification", winsound.SND_ALIAS | winsound.SND_ASYNC)
    except Exception:
        pass

def check_extension():
    # Says once (every 6 h at most) if the M.I.N.D extension got turned off in a Chrome profile
    import browser
    for folder, name, on in browser.installed():
        if not on and time.time() - warned.get(folder, 0) > 6 * 3600:
            warned[folder] = time.time()
            line = f"{call_me()}, the Mind extension is turned off in your {name} Chrome. Want me to open the extensions page?"
            print("(Prompt watcher)", line)
            state.alerts.append(line)

warned = {}  # profile folder -> when we last said its extension is off
poke = threading.Event()  # set by server.py when the extension reports a chat change: look right away

def loop():
    first = True
    extension_checked = 0.0
    while True:
        if time.time() - extension_checked > 300:  # every 5 minutes
            extension_checked = time.time()
            try:
                check_extension()
            except Exception as error:
                print("(Extension check problem:", error, ")")
        # "watch_prompts": "off" in profile.json (or "Mind, stop telling me about prompts") turns it off
        if str(profile.get("watch_prompts", "on")).lower() not in ("off", "no", "false"):
            try:
                check(first)
                first = False
            except Exception as error:
                print("(Prompt watcher problem:", error, ")")
        poke.wait(4)
        poke.clear()

def start():
    threading.Thread(target=loop, daemon=True).start()

# ---------- Handing text to Claude Code ("Mind, put what Claude said into myshop's Claude Code") ----------
# Claude Code's own VS Code link (vscode://anthropic.claude-code/open?session=..&prompt=..) opens that session with
# the text already in its box. It is NOT sent: you read it and press Enter yourself. Nothing is typed into your code.
PASTE_INTRO = re.compile(r"\b(paste|copy|send|give)\b.*(claude code|this|below|message|prompt)|:\s*$", re.I)
AFTER_BLOCK = ("when it", "when you", "once it", "once you", "after it", "after that", "then send", "let me know")
LINK_LIMIT = 1900  # longer links may not open: then it goes on the clipboard instead

def block_to_paste(page):
    # From a chat page's text: the lines after the last "Paste this to Claude Code ...:" line,
    # up to "When it reports..." (the words meant for you, not for Claude Code)
    lines = [l.strip() for l in page.splitlines() if l.strip()]
    starts = [i for i, l in enumerate(lines) if PASTE_INTRO.search(l) and re.search(r"\bpaste\b", l, re.I)]
    if not starts:
        return ""
    picked = []
    for line in lines[starts[-1] + 1:]:
        if line.lower().startswith(AFTER_BLOCK) or line.lower() in ("copy", "retry", "edit", "reply"):
            break
        picked.append(line)
    return "\n".join(picked).strip()

def session_for(project):
    # The newest Claude Code session of that project: (session id, its title, the project's real name)
    import difflib
    sessions = [s for s in claude_code_sessions() if s.get("project")]
    names = {s["project"].lower(): s["project"] for s in sessions}
    close = difflib.get_close_matches(project.lower().replace(" ", ""), names, n=1, cutoff=0.6)
    wanted = close[0] if close else next((n for n in names if project.lower() in n), "")
    if not wanted:  # named by the folder it's working in right now ("Claude Code in myshop", opened in Workspace)
        wanted = next((s["project"].lower() for s in sessions if s.get("inside", "").lower() == project.lower()), "")
    for s in sessions:
        if s["project"].lower() == wanted:
            return os.path.basename(s["key"]).removesuffix(".jsonl"), s.get("title", ""), s["project"]
    return None

def vscode_window(project):
    # That project's VS Code window ("main.py - myshop - Visual Studio Code")
    found = []
    def check(hwnd, _):
        title = win32gui.GetWindowText(hwnd)
        if win32gui.IsWindowVisible(hwnd) and title.endswith("Visual Studio Code") and project.lower() in title.lower():
            found.append(hwnd)
    win32gui.EnumWindows(check, None)
    return found[0] if found else 0

def open_sessions():
    # Session ids open in Claude Code right now (each running Claude Code writes ~/.claude/sessions/<pid>.json)
    import psutil
    found = set()
    for path in glob.glob(os.path.join(os.path.expanduser("~"), ".claude", "sessions", "*.json")):
        try:
            with open(path, encoding="utf-8") as f:
                info = json.load(f)
            if psutil.pid_exists(int(info.get("pid", 0))):
                found.add(info.get("sessionId", ""))
        except (OSError, ValueError, TypeError):
            pass
    return found

def claude_tab_showing(window, title):
    # VS Code's window title starts with the tab in front: "Admin coverage audit for… - myshop - Visual Studio Code".
    # True only when that tab is this Claude Code session (so a paste can never land in a code file)
    tab = win32gui.GetWindowText(window).split(" - ")[0].rstrip("…. ").lower()
    return bool(tab and title) and title.lower().startswith(tab)

def palette(command, then=""):
    # Runs a VS Code command by name in the VS Code window in front (Ctrl+Shift+P), optionally typing a pick after
    import pc
    pc.press_keys("ctrl+shift+p")
    time.sleep(0.5)
    pc.type_text(command)
    time.sleep(0.4)
    pc.press_keys("enter")
    time.sleep(0.35)
    if then:
        pc.type_text(then)
        time.sleep(0.6)
        pc.press_keys("enter")
        time.sleep(0.6)

# "Tell Claude to go", "send it", "reply ok": only then is Enter pressed (else they check it and press Enter)
# ("do that" / "go with it" / "run it": said about a suggestion on screen, they mean send it too)
SEND_WORDS = re.compile(r"\b(tell|send|reply|answer|say|submit|enter|ask|run (it|that|this)|go with|go ahead with|"
                        r"do (it|that|this|what|the)|give (it|that))\b", re.I)

def wants_sent(send):
    # send=true from the brain counts only if THEIR own words asked for it
    import state
    return send in (True, "true", "yes") and bool(SEND_WORDS.search(state.last_user_text or ""))

def paste_into_open(window, session, title, name, text, send=False):
    # Works only inside that project's own VS Code window (a vscode:// link goes to whichever window VS Code
    # picks: in a test it opened a different project's window). Every step is checked by the window title,
    # so the paste can't land in a code file; if anything is off, the text is just left on the clipboard.
    import pc
    pc.set_clipboard(text)
    problem = reach_box(window, title, name)
    if problem:
        return problem
    return put_in_box(window, title, name, text, send)

def reach_box(window, title, name):
    # Brings that project's VS Code forward, shows its Claude Code tab and puts the cursor in its box.
    # Returns None when the box is ready, else what to tell them (nothing was pasted).
    import pc
    copied = (f"It's copied: tell them to click {name}'s Claude Code box ('{title}'), press Ctrl+V, check it, "
              "then Enter. Not sent.")
    in_front = lambda: win32gui.GetForegroundWindow() == window
    if not in_front():
        pc.bring_to_front(window)
        for _ in range(6):  # (as soon as it's in front, up to 0.6 s)
            if in_front():
                break
            time.sleep(0.1)
    if not in_front():
        return f"Couldn't bring {name}'s VS Code to the front, so nothing was pasted. " + copied
    if not claude_tab_showing(window, title):
        # Its Claude Code tab is open but behind: pick it from VS Code's list of open tabs by its title
        palette("View: Show All Editors By Appearance", title[:40])
    if not in_front() or not claude_tab_showing(window, title):
        pc.press_keys("esc")  # (closes the list if it's still open)
        return f"Couldn't show the Claude Code tab ('{title}') in {name}, so nothing was pasted. " + copied
    palette("Claude Code: Focus input")
    if not in_front() or not claude_tab_showing(window, title):
        return "The Claude Code tab moved away, so nothing was pasted. " + copied
    return None

def put_in_box(window, title, name, text, send=False):
    # The cursor is in the Claude Code box (reach_box): the text replaces what's there
    import pc
    in_front = lambda: win32gui.GetForegroundWindow() == window
    # Ctrl+A first: the new text REPLACES what's in the box (2026-11-26: "go", then "go bro" twice, became
    # "gogo brogo bro" because each paste was added to the end)
    pc.press_keys("ctrl+a")
    pc.press_keys("ctrl+v")
    if send:
        time.sleep(0.3)
        if in_front() and claude_tab_showing(window, title):
            pc.press_keys("enter")
            return f"Sent to {name}'s Claude Code ('{title}'): {first_words(text, 12)}"
        return f"Put it in {name}'s Claude Code box but the window moved, so NOT sent. It says: {first_words(text, 12)}"
    return (f"Put into {name}'s Claude Code box ('{title}'), replacing what was there, NOT sent: they check it and "
            f"press Enter. The box now says: {first_words(text, 12)}")

PLACEHOLDERS = re.compile(r"queue another message|ask claude|type a message|message claude|reply to claude|"
                          r"describe what|ctrl ?\+|@ to|esc to", re.I)
FIND_SUGGESTION = ("This is a screenshot of VS Code with a Claude Code chat panel. The chat's message box at the bottom "
                   "may show grey suggested text: a suggested next prompt for the user. Reply with exactly that "
                   "text and nothing else. If the box is empty, or only shows a hint like 'Queue another message...', "
                   "reply NONE.")

def suggestion_in(picture):
    # The grey suggested prompt in a Claude Code box, read from a picture of its window ("" = none)
    import io, live_brain
    picture.thumbnail((1920, 1920))
    buffer = io.BytesIO()
    picture.convert("RGB").save(buffer, "JPEG", quality=85)
    client = live_brain.genai.Client(api_key=os.getenv("GEMINI_API_KEY"))
    for model in live_brain.EYES:
        try:
            reply = client.models.generate_content(model=model, contents=[
                live_brain.types.Part.from_bytes(data=buffer.getvalue(), mime_type="image/jpeg"), FIND_SUGGESTION])
            found = (reply.text or "").strip().strip('"\u201c\u201d` ')
            if found:
                return "" if found.upper().startswith("NONE") or PLACEHOLDERS.search(found) or len(found) > 600 else found
        except Exception as e:
            print(f"  (eyes: {model} failed: {str(e)[:80]})")
    return None  # (couldn't look at all)

def send_suggestion(project, send):
    # "Send what Claude is suggesting": ONE step. The suggestion is read from a picture of the window (taken
    # before anything moves) WHILE the window comes forward and the cursor goes to the box, so it takes about
    # as long as the slower of the two (it was look 3 s + paste 3 s, one after the other).
    import live_brain
    from concurrent.futures import ThreadPoolExecutor
    found = session_for(project) if project else None
    window = vscode_window(found[2]) if found else 0
    if not window:
        window = live_brain.named_window("visual studio code")  # (no project said: the VS Code used last)
        tab = win32gui.GetWindowText(window).split(" - ") if window else []
        found = session_for(tab[-2]) if len(tab) >= 3 else None
    if not window or not found:
        return "Couldn't tell which project's Claude Code they mean. Ask which project."
    session, title, name = found
    if win32gui.IsIconic(window) or session not in open_sessions() or not claude_tab_showing(window, title):
        return (f"{name}'s Claude Code chat ('{title}') isn't showing in its VS Code window, so its suggestion "
                "can't be seen. Tell them to open that chat, then ask again.")
    picture = live_brain.picture_of(window)
    if picture is None:
        return f"Couldn't get a picture of {name}'s VS Code window."
    with ThreadPoolExecutor(1) as pool:
        reading = pool.submit(suggestion_in, picture)
        problem = reach_box(window, title, name)
        text = reading.result()
    if text is None:
        return "Couldn't read the screen right now (the picture reader is busy). Nothing was typed. Say so."
    if not text:
        return f"There's no suggestion showing in {name}'s Claude Code box right now. Nothing was typed. Say so."
    if problem:
        return f"The suggestion is: {text}. But: {problem}"
    import pc
    pc.set_clipboard(text)
    return put_in_box(window, title, name, text, wants_sent(send))

def last_reply_of(project):
    # (the whole last answer of that project's Claude Code, its real name), read from its session file
    found = session_for(project)
    if not found:
        return "", project
    session, _, name = found
    for s in claude_code_sessions():
        if os.path.basename(s["key"]).removesuffix(".jsonl") == session:
            return (s.get("reply") or "").strip(), name
    return "", name

def to_claude_code(project="", text="", from_chat=False, send=False, suggestion=False, from_project=""):
    # The send_to_claude_code tool. send: press Enter too ("tell Claude Code to go"), only if their words asked
    import pc
    from urllib.parse import quote
    if str(from_project).strip():
        # "Copy the answer from myshop and paste it in gameroom's Claude": the other project's last
        # Claude Code answer, word for word from its session file (nothing is read off the screen)
        text, source = last_reply_of(str(from_project))
        if not text:
            return (f"No Claude Code answer found for '{from_project}' (only sessions of the last {RECENT_HOURS} "
                    "hours count). Nothing was pasted. Ask which project they meant.")
        if session_for(project) and session_for(project)[2].lower() == source.lower():
            return f"That's the same Claude Code chat ({source}): nothing was pasted. Ask which two they meant."
        from_chat = False
    if suggestion in (True, "true", "yes") and not text.strip():
        return send_suggestion(project, send)
    if from_chat or not text.strip():
        hwnd = pc.target_window()
        text = block_to_paste(pc.page_text(hwnd)) if hwnd else ""
        if not text:
            return "Couldn't find a 'paste this to Claude Code' part in the chat on screen. Ask them which text."
    found = session_for(project)
    if not found:
        return f"No recent Claude Code session for '{project}' (only the last {RECENT_HOURS} hours count)."
    session, title, name = found
    window = vscode_window(name)
    if not window:
        return f"{name} isn't open in VS Code. Open it first (open_folder), then try again."
    if session in open_sessions():
        # Claude Code ignores a link's prompt when that session's tab is already open ("Session is already
        # open. Your prompt was not applied"): show its tab, focus its box and paste instead
        return paste_into_open(window, session, title, name, text, wants_sent(send))
    pc.bring_to_front(window)  # (VS Code opens the link in the window used last)
    time.sleep(0.5)
    link = f"vscode://anthropic.claude-code/open?session={session}&prompt={quote(text)}"
    if len(link) > LINK_LIMIT:
        pc.set_clipboard(text)
        os.startfile(f"vscode://anthropic.claude-code/open?session={session}")
        return (f"Opened {name}'s Claude Code ('{title}'). The text was too long for its box, so it's copied: "
                "tell them to press Ctrl+V there, check it, then Enter. Not sent.")
    os.startfile(link)
    if wants_sent(send):
        # The link only fills the box: wait for its tab, then press Enter in it (checked by the title)
        for _ in range(12):
            time.sleep(0.5)
            if win32gui.GetForegroundWindow() == window and claude_tab_showing(window, title):
                palette("Claude Code: Focus input")
                if win32gui.GetForegroundWindow() == window and claude_tab_showing(window, title):
                    pc.press_keys("enter")
                    return f"Sent to {name}'s Claude Code ('{title}'): {first_words(text, 12)}"
                break
        return f"Put it in {name}'s Claude Code box ('{title}') but couldn't press Enter safely: NOT sent."
    return (f"Put it in {name}'s Claude Code box ('{title}'), NOT sent: they check it and press Enter. "
            f"It starts: {first_words(text, 12)}")
