# "Open my usual tabs" / "open yesterday's tabs": M.I.N.D really knows these, it never guesses.
# - Usual = what you use most over the last 2 weeks, learned from time spent: apps and VS Code projects (learn.py
#   counts those), and websites per Chrome account (note_site, only the site's name, never the page).
#   "Remember these as my usual" saves what's open now instead, and that list wins.
# - Yesterday = what Chrome itself had open when it last closed (its session files, per Chrome account).
# Saved in knowledge.json / profile.json (personal, git-ignored).
import os
import everywhere
import re
import glob
import time
import struct
import datetime
import subprocess
import threading
from urllib.parse import urlparse
from memory import profile, save_profile

CHROME_DATA = everywhere.chrome_data()
DAYS = 14         # "usual" looks at the last two weeks
MOST_TABS = 6     # never more at once: 8 GB of memory, and Chrome is already the biggest user
MOST_APPS = 3
MOST_PROJECTS = 2
YESTERDAY_PROJECTS = 4  # (yesterday = everything they worked on, not just the top two)
NOT_USUAL_APPS = {"file explorer", "snippingtool", "notepad", "chrome", "taskmgr", "searchhost", "shellexperiencehost",
                  "applicationframehost", "lockapp", "pickerhost", "code", "electron", "python", "pythonw", "cmd", "powershell",
                  "shellhost", "vs code", "visual studio code", "explorer", "systemsettings", "windowsterminal"}
SKIP_ADDRESS = re.compile(r"^(chrome|edge|about|data|file|devtools|chrome-extension|view-source):|//(localhost|127\.)", re.I)
# Yesterday's tabs keep their own dev pages (localhost:3000...), only M.I.N.D's own pages and empty home pages go
SKIP_YESTERDAY = re.compile(r"^(chrome|edge|about|data|file|devtools|chrome-extension|view-source):"
                            r"|//(localhost|127\.0\.0\.1):(8000|8765|5173)\b|^https?://(www\.)?google\.[a-z.]+/?$", re.I)
# Sites counted before websites were noted by address: their names in the time counts
KNOWN_SITES = {"youtube": "www.youtube.com", "claude": "claude.ai", "chatgpt": "chatgpt.com", "gmail": "mail.google.com",
               "inbox": "mail.google.com", "gemini": "gemini.google.com", "whatsapp": "web.whatsapp.com",
               "groqcloud": "console.groq.com", "instagram": "www.instagram.com", "github": "github.com"}

# ---------- Which site you're on, in which Chrome account (every 30 s, from learn.count_time) ----------
def window_profile(hwnd):
    # The Chrome account of a window: its toolbar has a button with the profile's name. Several profiles can share
    # a name ("Arjun"), then it's the one Chrome used last.
    import pc
    profiles = pc.chrome_profiles()
    names = {name.lower() for _, name, *_ in profiles}
    uia = pc.automation()
    buttons = uia.ElementFromHandle(hwnd).FindAll(4, uia.CreatePropertyCondition(30003, 50000))
    for i in range(min(buttons.Length, 120)):
        name = (buttons.GetElement(i).CurrentName or "").strip().lower()
        if name in names:
            same = [folder for folder, n, *_ in profiles if n.lower() == name]
            return max(same, key=last_used)
    return ""

def last_used(folder):
    files = glob.glob(os.path.join(CHROME_DATA, folder, "Sessions", "Session_*"))
    return max((os.path.getmtime(f) for f in files), default=0)

def note_site(day_sites, hwnd):
    # +0.5 minute for the site showing in this Chrome window: {"Profile 2|mail.google.com": minutes}
    import watcher
    address = watcher.page_address(hwnd)
    if not address or SKIP_ADDRESS.search(address):
        return
    host = urlparse(address if "//" in address else "https://" + address).netloc.lower()
    if host and "." in host:
        key = f"{window_profile(hwnd)}|{host}"
        day_sites[key] = day_sites.get(key, 0) + 0.5

# ---------- What's usual ----------
def learned():
    # {"apps": [...], "projects": [...], "tabs": [{"url", "profile"}]}: most used first, from the time counts
    import learn
    since = (datetime.date.today() - datetime.timedelta(days=DAYS)).isoformat()
    apps, projects, sites = {}, {}, {}
    for day, used in learn.book["usage"].items():
        if day < since:
            continue
        for kind, minutes in used.items():
            if kind.startswith("VS Code: "):
                projects[kind[9:]] = projects.get(kind[9:], 0) + minutes
            elif kind.startswith("Chrome: "):
                # (older counts only have the page's site name: known sites still count)
                word = re.sub(r"^\(\d+\)\s*", "", kind[8:]).split()[0].lower() if kind[8:].strip() else ""
                if word in KNOWN_SITES:
                    key = "|" + KNOWN_SITES[word]
                    sites[key] = sites.get(key, 0) + minutes
            elif kind != "Chrome" and kind.lower() not in NOT_USUAL_APPS:
                apps[kind] = apps.get(kind, 0) + minutes
    for day, used in learn.book.get("sites", {}).items():
        if day >= since:
            for key, minutes in used.items():
                sites[key] = sites.get(key, 0) + minutes
    # A site counted with its account beats the same site without one
    hosts = {}
    for key, minutes in sites.items():
        folder, host = key.split("|", 1)
        have = hosts.setdefault(host, {"profile": "", "minutes": 0, "best": 0})
        have["minutes"] += minutes
        if folder and minutes > have["best"]:
            have["profile"], have["best"] = folder, minutes
    top = lambda found, least: [k for k, v in sorted(found.items(), key=lambda x: -x[1]) if v >= least]
    tabs = sorted(hosts.items(), key=lambda x: -x[1]["minutes"])
    return {"apps": top(apps, 5)[:MOST_APPS], "projects": top(projects, 10)[:MOST_PROJECTS],
            "tabs": [{"url": "https://" + host + "/", "profile": v["profile"]} for host, v in tabs if v["minutes"] >= 3][:MOST_TABS]}

def my_usual():
    return profile.get("usual") or learned()  # (what they told M.I.N.D wins over what it learned)

# ---------- Yesterday: Chrome's own session files ----------
def session_tabs(path):
    # The tabs in one Chrome session file: [address]. The file is a list of small records ("SNSS"):
    # 6 = a tab's page, 7 = which page of the tab is showing, 0 = its window, 16 = tab closed, 17 = window closed.
    with open(path, "rb") as f:
        data = f.read()
    if data[:4] != b"SNSS":
        return []
    tabs, closed_windows, pos = {}, set(), 8
    def tab(number):
        return tabs.setdefault(number, {"pages": {}, "showing": None, "window": None, "closed": False})
    while pos + 2 <= len(data):
        size = struct.unpack("<H", data[pos:pos + 2])[0]
        pos += 2
        if not size or pos + size > len(data):
            break
        kind, body = data[pos], data[pos + 1:pos + size]
        pos += size
        try:
            if kind == 6:
                number, index, length = struct.unpack("<iii", body[4:16])
                tab(number)["pages"][index] = body[16:16 + length].decode("utf-8", "ignore")
            elif kind == 7:
                number, index = struct.unpack("<ii", body[:8])
                tab(number)["showing"] = index
            elif kind == 0:
                window, number = struct.unpack("<ii", body[:8])
                tab(number)["window"] = window
            elif kind == 16:
                tab(struct.unpack("<i", body[:4])[0])["closed"] = True
            elif kind == 17:
                closed_windows.add(struct.unpack("<i", body[:4])[0])
        except struct.error:
            pass
    alive = [t for t in tabs.values() if t["pages"] and not t["closed"]]
    # (closing the last window is how Chrome is closed: then its tabs are still "the last session")
    showing = [t for t in alive if t["window"] not in closed_windows] or alive
    return [t["pages"].get(t["showing"], t["pages"][max(t["pages"])]) for t in showing]

def yesterdays_tabs():
    # [{"url", "profile"}]: each Chrome account's newest session from before today (today's is locked while
    # Chrome runs), from the last 3 days only
    today = datetime.datetime.combine(datetime.date.today(), datetime.time()).timestamp()
    found = []
    for folder in glob.glob(os.path.join(CHROME_DATA, "*", "Sessions")):
        files = sorted(glob.glob(os.path.join(folder, "Session_*")), key=os.path.getmtime, reverse=True)
        for path in files:
            when = os.path.getmtime(path)
            if when >= today:
                continue
            if when < today - 3 * 86400:
                break
            try:
                urls = [u for u in session_tabs(path) if u and not SKIP_YESTERDAY.search(u)]
            except OSError:
                continue  # (in use)
            found += [{"url": u, "profile": os.path.basename(os.path.dirname(folder)), "when": when} for u in urls]
            if urls:
                break
    seen, tabs = set(), []
    for t in sorted(found, key=lambda t: -t["when"]):
        if t["url"] not in seen:
            seen.add(t["url"])
            tabs.append({"url": t["url"], "profile": t["profile"]})
    return tabs[:MOST_TABS * 2]

END_HOURS = 3  # "yesterday's work" = what was in front in the last 3 hours of that day

def yesterday():
    # What they worked on the last day before today: its VS Code projects and apps (from the time counts)
    # + the exact Chrome tabs open at the end of it (Chrome's session files)
    import learn
    today = datetime.date.today().isoformat()
    days = sorted(d for d in learn.book["usage"] if d < today)
    used = learn.book["usage"][days[-1]] if days else {}
    # Only what they were still using near the END of that day (2026-11-27: a project used only in the morning was
    # opened too): last in front within END_HOURS of the day's last activity. Days from before this was recorded
    # (2026-11-27) have no times, so everything that day counts.
    seen = learn.book.get("last_seen", {}).get(days[-1], {}) if days else {}
    if seen:
        finish = max(seen.values())
        used = {k: m for k, m in used.items() if seen.get(k, 0) >= finish - END_HOURS * 3600}
    # (low bars: blogsite had 8.5 min and Docker 3 min in front, both missed with 10/5; Docker mostly runs behind)
    projects = [k[9:] for k, m in sorted(used.items(), key=lambda x: -x[1]) if k.startswith("VS Code: ") and m >= 3]
    apps = [k for k, m in sorted(used.items(), key=lambda x: -x[1])
            if not k.startswith(("VS Code", "Chrome")) and k.lower() not in NOT_USUAL_APPS and m >= 2]
    day = datetime.date.fromisoformat(days[-1]).strftime("%A") if days else "yesterday"
    return {"day": day, "date": days[-1] if days else "", "apps": apps[:MOST_APPS], "projects": projects[:YESTERDAY_PROJECTS],
            "tabs": yesterdays_tabs(), "exact": True}

# ---------- Opening them ----------
def is_open_already(url):
    # Is a tab of that site open? (by the site's main word in the tab titles: "youtube", "claude")
    import pc
    host = urlparse(url).netloc.lower().replace("www.", "")
    try:  # the Chrome extension knows every tab's real address (Claude tab titles are just the chat's name)
        import browser
        for entry in list(browser.profiles.values()):
            if time.time() - entry.get("seen", 0) < 150 and any(
                    urlparse(t.get("url", "")).netloc.lower().replace("www.", "") == host for t in entry.get("tabs", [])):
                return True
    except Exception:
        pass
    word = {"mail.google.com": "inbox", "web.whatsapp.com": "whatsapp"}.get(host, host.split(".")[0])
    try:
        return any(word in t[2].lower() for t in pc.browser_tabs())
    except Exception:
        return False

def open_addresses():
    # The addresses showing in every Chrome window now (each window's active tab)
    import pc
    import watcher
    found = set()
    for hwnd, pid, app, title in pc.open_windows():
        if app.lower() == "chrome":
            try:
                address = watcher.page_address(hwnd) or ""
            except Exception:
                continue
            found.add(address.split("://")[-1].split("?")[0].rstrip("/").lower())
    return found

def page_open(url, showing):
    return url.split("://")[-1].split("?")[0].rstrip("/").lower() in showing

def open_tab(url, folder=""):
    import hud
    chrome = hud.chrome_path()
    if chrome:
        subprocess.Popen([chrome] + ([f"--profile-directory={folder}"] if folder else []) + [url])
        time.sleep(0.4)  # (a moment between tabs, or Chrome can drop one)

FRIENDLY = {"youtube.com": "YouTube", "claude.ai": "Claude", "chatgpt.com": "ChatGPT", "mail.google.com": "Gmail",
            "web.whatsapp.com": "WhatsApp", "github.com": "GitHub", "gemini.google.com": "Gemini"}

def friendly(url):
    # "youtube.com" -> "YouTube", "localhost:3000" -> "localhost:3000"
    host = name_of(url)
    return FRIENDLY.get(host, host)

def still_closed(found):
    # Of yesterday's things, the ones NOT open now (looks only, opens nothing). Returns (closed, open) names.
    import pc
    closed, opened = [], []
    windows = pc.open_windows()
    for project in found.get("projects", []):
        is_open = any(project.lower() in w[3].lower() and "visual studio code" in w[3].lower() for w in windows)
        (opened if is_open else closed).append(project)
    showing = open_addresses() if found.get("exact") else set()
    for tab in found.get("tabs", []):
        is_open = page_open(tab["url"], showing) or is_open_already(tab["url"])
        (opened if is_open else closed).append(friendly(tab["url"]))
    return list(dict.fromkeys(closed)), list(dict.fromkeys(opened))

def name_of(url):
    return urlparse(url).netloc.replace("www.", "") or url[:30]

def open_all(found):
    # Decides what to open here (that part takes about a third of a second), then opens it in the
    # background. The answer used to wait for VS Code, WhatsApp and Chrome to actually come up - 23
    # seconds of silence before M.I.N.D said a word.
    import tools
    import pc
    from concurrent.futures import ThreadPoolExecutor
    jobs, already = [], []
    for app in found.get("apps", []):
        if pc.find_windows(app):
            already.append(app)
        else:
            jobs.append((app, "open_app", {"name": app}))
    for project in found.get("projects", []):
        if any(project.lower() in w[3].lower() and "visual studio code" in w[3].lower() for w in pc.open_windows()):
            already.append(project)
        else:
            jobs.append((f"{project} in VS Code", "open_folder", {"name": project}))
    showing = open_addresses() if found.get("exact") else set()
    tabs = []
    for tab in found.get("tabs", []):
        if page_open(tab["url"], showing) if found.get("exact") else is_open_already(tab["url"]):
            already.append(name_of(tab["url"]))
        else:
            tabs.append(tab)
    rest = ("Already open: " + ", ".join(already) + ".") if already else ""
    coming = [name for name, _, _ in jobs] + [name_of(tab["url"]) for tab in tabs]
    if not coming:
        return "Nothing new to open. " + rest

    def open_them():
        # Apps and projects side by side (one at a time took 34 s on 2026-11-27: each waits for its window)
        missed = []
        try:
            if jobs:
                with ThreadPoolExecutor(max(1, len(jobs))) as pool:
                    results = list(pool.map(lambda job: tools.run_tool(job[1], job[2])[1], jobs))
                missed = [name for (name, _, _), worked in zip(jobs, results) if not worked]
            for tab in tabs:
                open_tab(tab["url"], tab.get("profile", ""))
        except Exception as e:
            missed.append(str(e)[:60])
        if missed:  # he isn't waiting on the answer any more, so a failure has to find him
            import state
            state.alerts.append("Heads up: I couldn't open " + ", ".join(missed) + ".")
    threading.Thread(target=open_them, daemon=True).start()
    return "Opening now: " + ", ".join(coming) + ". " + rest

# ---------- What's open now ("remember these as my usual") ----------
def open_now():
    import pc
    import watcher
    apps, projects, tabs = [], [], []
    for hwnd, pid, app, title in pc.open_windows():
        if title in pc.MIND_WINDOWS:
            continue
        if app.lower() == "chrome":
            address = watcher.page_address(hwnd)
            if address and not SKIP_ADDRESS.search(address):
                url = address if "//" in address else "https://" + address
                tabs.append({"url": url, "profile": window_profile(hwnd)})
        elif app == "Code":
            parts = [p.strip() for p in re.split(r"\s+[-–—]\s+", title)]
            if len(parts) >= 2:
                projects.append(parts[-2])
        else:
            nice = {"WhatsApp.Root": "WhatsApp"}.get(app, app)
            if nice.lower() not in NOT_USUAL_APPS and nice not in apps:
                apps.append(nice)
    return {"apps": apps[:MOST_APPS * 2], "projects": projects[:MOST_PROJECTS], "tabs": tabs[:MOST_TABS]}

def describe(found):
    parts = list(found.get("apps", [])) + [f"{p} (VS Code)" for p in found.get("projects", [])]
    parts += [name_of(t["url"]) for t in found.get("tabs", [])]
    return ", ".join(parts)

def open_usual(action="open", what=""):
    # Tool. open = their usual things; yesterday = Chrome's tabs from last time; list = just say what's usual;
    # save = remember what's open now as their usual; remove = take 'what' out of it; forget = back to learning
    if action == "yesterday":
        found = yesterday()
        if not any(found.get(k) for k in ("apps", "projects", "tabs")):
            return "Nothing known from yesterday (no time counted, and Chrome kept no tabs). Say so; don't guess."
        return "From " + found["day"] + ": " + open_all(found)
    if action == "save":
        found = open_now()
        if not any(found.values()):
            return "Nothing is open to remember."
        profile["usual"] = found
        save_profile()
        return "Remembered as their usual: " + describe(found)
    if action == "forget":
        profile.pop("usual", None)
        save_profile()
        return "Forgot the saved list; usual is learned from what they use again."
    found = my_usual()
    if action == "remove":
        word = what.lower().replace(" ", "")
        found = {"apps": [a for a in found["apps"] if word not in a.lower().replace(" ", "")],
                 "projects": [p for p in found["projects"] if word not in p.lower().replace(" ", "")],
                 "tabs": [t for t in found["tabs"] if word not in t["url"].lower()]}
        profile["usual"] = found
        save_profile()
        return "Took that out. Their usual now: " + describe(found)
    if not any(found.values()):
        return ("Not enough known yet about what they usually open. Don't guess: say so, and offer 'remember these as "
                "my usual' once their things are open.")
    if action == "list":
        return "Their usual: " + describe(found)
    return open_all(found)
