# Everyday laptop things people ask for in one breath: screen brightness, screen off, sleep / shut down /
# restart, a screenshot, dark mode, a new folder, and the right page of Windows Settings.
# (Mind used to answer "I can't" to every one of these.)
import ctypes
import os
import everywhere
import re
import subprocess
import threading
import time

import state

HOME = os.path.expanduser("~")
STEP = 15  # "brighter" / "dimmer" = this many percent

def said(pattern):
    return bool(re.search(pattern, state.last_user_text or "", re.I))

# ---------- Brightness ----------
def brightness(action, value=None):
    import brightness as screen
    now = screen.get()
    if now is None:
        return "This screen's brightness can't be changed from here (an external monitor has its own buttons)."
    if action == "brightness":
        return f"Brightness is at {now} percent."
    try:
        asked = int(float(value)) if value not in (None, "") else None
    except (TypeError, ValueError):
        asked = None
    if action == "brightness_set" and asked is not None:
        to = asked
    elif action == "brightness_up":
        to = now + (asked or STEP)
    else:
        to = now - (asked or STEP)
    to = max(0, min(100, to))
    screen.set(to)
    return f"Brightness is now {to} percent (it was {now})."

# ---------- Sleep, shut down, restart ----------
POWER_WORDS = {
    "sleep": r"sleep|hibernate|suspend",
    "shutdown": r"shut ?down|switch off|power off|turn off|turn it off",
    "restart": r"restart|reboot",
}
DELAY = 30  # seconds before a shut down / restart really happens ("Mind, cancel that" stops it)

def run_quietly(command):
    subprocess.run(command, creationflags=subprocess.CREATE_NO_WINDOW, capture_output=True, timeout=15)

def go_to_sleep():
    time.sleep(6)  # (time for Mind to say it first)
    if everywhere.LINUX:
        import laptop_linux
        return laptop_linux.sleep_now()
    ctypes.windll.powrprof.SetSuspendState(0, 0, 0)

def power(action):
    # Only when THEIR OWN words ask for it (a guess by the brain must never turn the laptop off),
    # and never when they're talking about Mind itself ("restart yourself", "turn yourself off")
    if said(r"yourself|your ?self") and not said(r"laptop|computer|pc|system"):
        return "Not done: that sounds like it's about Mind itself, not the laptop (restart_mind / end_talk)."
    if not said(POWER_WORDS[action]):
        return f"Not done: only when they clearly ask to {action} the laptop."
    if action == "sleep":
        threading.Thread(target=go_to_sleep, daemon=True).start()
        return "Going to sleep in a few seconds. Say just that, briefly."
    if everywhere.LINUX:
        import laptop_linux
        laptop_linux.power_later(action, DELAY)
    else:
        run_quietly(["shutdown", "/s" if action == "shutdown" else "/r", "/t", str(DELAY)])
    doing = "Shutting down" if action == "shutdown" else "Restarting"
    return (f"{doing} in {DELAY} seconds. Tell them that, and that 'Mind, cancel that' stops it "
            "(unsaved work should be saved now).")

def cancel_power():
    if everywhere.LINUX:
        import laptop_linux
        return "Cancelled: the laptop stays on." if laptop_linux.cancel_power() else "Nothing was waiting to be cancelled."
    run_quietly(["shutdown", "/a"])
    return "Cancelled: the laptop stays on."

# ---------- Dark / light mode ----------
def colour_mode(dark):
    if everywhere.LINUX:
        import laptop_linux
        return laptop_linux.colour_mode(dark)
    import winreg
    key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
                         0, winreg.KEY_SET_VALUE)
    for name in ("AppsUseLightTheme", "SystemUsesLightTheme"):
        winreg.SetValueEx(key, name, 0, winreg.REG_DWORD, 0 if dark else 1)
    winreg.CloseKey(key)
    # Tell open apps the colours changed
    ctypes.windll.user32.SendMessageTimeoutW(0xFFFF, 0x001A, 0, "ImmersiveColorSet", 0x0002, 2000, None)
    return f"Windows is in {'dark' if dark else 'light'} mode now."

# ---------- Screenshot ----------
def screenshot(where=""):
    import chores
    picture, _ = chores.grab("window" if str(where).lower() in ("window", "this window", "app") else "screen")
    folder = os.path.join(place("pictures") or os.path.join(HOME, "Pictures"), "Screenshots")
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, time.strftime("Mind %Y-%m-%d %H.%M.%S.png"))
    picture.save(path)
    try:
        chores.picture_to_clipboard(picture)
        copied = " and copied (Ctrl+V pastes it)"
    except Exception:
        copied = ""
    return f"Screenshot saved in Pictures{os.sep}Screenshots{copied}."

# ---------- A new folder ----------
PLACES = {"desktop": "Desktop", "documents": "Documents", "downloads": "Downloads", "pictures": "Pictures",
          "videos": "Videos", "music": "Music"}

def place(name):
    # The real folder for "desktop", "documents"... (Windows often keeps Desktop/Documents inside OneDrive)
    folder = PLACES.get(str(name).lower().strip().removeprefix("my ").removesuffix(" folder"))
    if not folder:
        return None
    for base in (os.path.join(HOME, "OneDrive"), HOME):
        if os.path.isdir(os.path.join(base, folder)):
            return os.path.join(base, folder)
    return None

def new_folder(name, where=""):
    name = re.sub(r'[<>:"/\\|?*]', "", str(name or "")).strip(" .")
    if not name:
        return "Not made: ask what to call the folder."
    base = place(where or "desktop") or place("desktop") or HOME
    path = os.path.join(base, name)
    if os.path.exists(path):
        return f"There's already a folder called {name} in {os.path.basename(base)}."
    os.mkdir(path)
    os.startfile(path)
    return f"Made the folder {name} in {os.path.basename(base)} and opened it."

# ---------- Windows Settings pages ----------
# Windows doesn't let a program flip Bluetooth / Wi-Fi / night light without extra rights, so Mind opens the
# exact page where the switch is (one click from there).
PAGES = [
    (r"bluetooth|earbud|earphone|headphone|headset|pair|device", "bluetooth", "Bluetooth & devices"),
    (r"wi-?fi|wireless", "network-wifi", "Wi-Fi"),
    (r"air ?plane|flight", "network-airplanemode", "Airplane mode"),
    (r"hotspot", "network-mobilehotspot", "Mobile hotspot"),
    (r"vpn", "network-vpn", "VPN"),
    (r"network|internet|ethernet", "network-status", "Network & internet"),
    (r"night ?light|blue light", "nightlight", "Night light"),
    (r"battery|power saver|energy", "batterysaver", "Battery"),
    (r"update", "windowsupdate", "Windows Update"),
    (r"storage|disk|space|clean", "storagesense", "Storage"),
    (r"notification|focus|do not disturb", "notifications", "Notifications"),
    (r"sound|speaker|microphone|mic|audio", "sound", "Sound"),
    (r"display|resolution|scale|monitor|screen", "display", "Display"),
    (r"wallpaper|background", "personalization-background", "Background"),
    (r"theme|colou?r|personal", "personalization", "Personalization"),
    (r"lock screen", "lockscreen", "Lock screen"),
    (r"default app", "defaultapps", "Default apps"),
    (r"startup", "startupapps", "Startup apps"),
    (r"app|uninstall|program", "appsfeatures", "Installed apps"),
    (r"account|password|sign.?in|pin|fingerprint", "signinoptions", "Sign-in options"),
    (r"time|date|clock", "dateandtime", "Date & time"),
    (r"language|keyboard|typing", "regionlanguage", "Language"),
    (r"mouse|touchpad|cursor", "mousetouchpad", "Mouse"),
    (r"printer|scanner", "printers", "Printers & scanners"),
    (r"camera|privacy|location|permission", "privacy", "Privacy"),
    (r"about|spec|version|system", "about", "About"),
]

def settings_page(what=""):
    for words, page, name in PAGES:
        if re.search(words, str(what), re.I):
            if everywhere.LINUX:
                import laptop_linux
                return laptop_linux.settings_page(page, name)
            os.startfile("ms-settings:" + page)
            return (f"Opened Windows Settings on {name}: the switch is right there (Windows doesn't let an app flip "
                    "it for them). Say that in a few words.")
    if everywhere.LINUX:
        import laptop_linux
        return laptop_linux.settings_page("", "")
    os.startfile("ms-settings:")
    return "Opened Windows Settings."

# ---------- Connect / disconnect a Bluetooth device ----------
# Windows gives programs no plain "connect this earbud" call, but its own Settings page has a Connect button
# for every paired device, and that page can be read and pressed the screen-reader way (no mouse, ~2-3 s).
# So Mind opens that page, presses the device's own Connect / Disconnect, waits for "Connected", closes the page.
def settings_window(longest=8.0):
    import pc
    end = time.time() + longest
    while time.time() < end:
        found = [w for w in pc.open_windows() if w[3] == "Settings" and w[2] in ("ApplicationFrameHost", "SystemSettings")]
        if found:
            return found[0][0]
        time.sleep(0.2)
    return None

def bluetooth_devices(hwnd):
    # [(name, state words, the device's own row)] for every paired device on the Settings page
    import pc
    uia = pc.automation()
    page = uia.ElementFromHandle(hwnd)
    groups = page.FindAll(4, uia.CreatePropertyCondition(30003, 50026))  # (rows are "groups")
    found = []
    for i in range(groups.Length):
        row = groups.GetElement(i)
        said = row.CurrentName or ""
        if ", Category" not in said:
            continue  # (a section title like "Audio")
        name = said.split(", Category")[0].strip()
        state = re.search(r"State ([^,]+)", said)
        found.append((name, state.group(1).strip() if state else "", row))
    return found

def bluetooth(name, connect=True):
    if everywhere.LINUX:
        import laptop_linux
        import state
        return laptop_linux.bluetooth(name, state.last_user_text or "", connect)
    import difflib
    import pc
    mine = pc.target_window()
    os.startfile("ms-settings:bluetooth")
    hwnd = settings_window()
    if not hwnd:
        return "Couldn't open Windows' Bluetooth page."
    # The page fills in bit by bit: read it until the list has stopped growing (it once saw 2 of 12 devices)
    devices, end, same = [], time.time() + 8, 0
    asked = pc.squash(str(name or ""))
    while time.time() < end and same < 2:
        time.sleep(0.4)
        try:
            now = bluetooth_devices(hwnd)
        except Exception:
            now = []
        same = same + 1 if now and len(now) == len(devices) else 0
        devices = now or devices
        if asked and any(asked == pc.squash(d[0]) for d in devices):
            break  # (the one they named is on the page already: no need to wait for the rest)

    def close():
        pc.win32gui.PostMessage(hwnd, 0x0010, 0, 0)  # WM_CLOSE
        pc.give_back(mine)
    names = [d[0] for d in devices]
    if not devices:
        return "No paired Bluetooth device is listed (the Bluetooth page is open: is Bluetooth switched on?)."
    want = pc.squash(str(name or ""))
    if not want:
        # The brain left the name out ("connect to my TWS" came with no value): a paired device named in their
        # OWN words is the one they mean
        said_it = pc.squash(state.last_user_text or "")
        named = [d[0] for d in devices if len(pc.squash(d[0])) >= 3 and pc.squash(d[0]) in said_it]
        if len(named) == 1:
            want = pc.squash(named[0])
    if not want:
        close()
        return f"Which one? Paired devices: {', '.join(names)}. Ask them which (nothing was connected)."
    match = [d for d in devices if want in pc.squash(d[0]) or pc.squash(d[0]) in want]
    if not match:
        scored = sorted(devices, key=lambda d: difflib.SequenceMatcher(None, want, pc.squash(d[0])).ratio(), reverse=True)
        if difflib.SequenceMatcher(None, want, pc.squash(scored[0][0])).ratio() >= 0.7:
            match = [scored[0]]
    if len(match) != 1:
        close()
        which = ", ".join(d[0] for d in match) if match else ", ".join(names)
        return (f"{'Several fit' if match else 'No paired device is called'} '{name}'. Paired devices: {which}. "
                "Ask which one (nothing was connected).")
    device, status, row = match[0]
    already = status.lower().startswith("connected")
    if already == bool(connect):
        close()
        return f"{device} is already {'connected' if connect else 'disconnected'}."
    uia = pc.automation()
    buttons = row.FindAll(4, uia.CreatePropertyCondition(30003, 50000))
    press = "Connect" if connect else "Disconnect"
    button = next((buttons.GetElement(i) for i in range(buttons.Length)
                   if (buttons.GetElement(i).CurrentName or "").strip() == press), None)
    if not button:
        return f"Found {device} on the Bluetooth page but it has no {press} button there (the page is left open)."
    pc.press_element(button)
    # Wait until Windows itself says it (earbuds need a few seconds; switched off = it never does)
    end, now = time.time() + 15, status
    while time.time() < end:
        time.sleep(0.6)
        try:
            now = next((s for n, s, _ in bluetooth_devices(hwnd) if n == device), now)
        except Exception:
            continue
        if now.lower().startswith("connected") == bool(connect) and "connecting" not in now.lower():
            close()
            return f"{device} is {'connected' if connect else 'disconnected'} now."
    close()
    if "connecting" in now.lower():
        return (f"Pressed Connect for {device}; Windows is still trying after 15 seconds. If it's switched on and near, "
                "it will come on in a moment; if not, it's off or out of reach. Say that in one short sentence.")
    return (f"Pressed {press} for {device}, but Windows still says '{now}'. It's probably switched off or out of "
            "reach: say that plainly.")

# ---------- The tool ----------
def laptop(action, value="", where=""):
    action = str(action or "").lower().strip()
    try:
        if action.startswith("brightness"):
            return brightness(action, value)
        if action == "screen_off":
            import phone
            return phone.screen_off()
        if action in POWER_WORDS:
            return power(action)
        if action == "cancel_power":
            return cancel_power()
        if action in ("dark_mode", "light_mode"):
            return colour_mode(action == "dark_mode")
        if action == "screenshot":
            return screenshot(value or where)
        if action == "new_folder":
            return new_folder(value, where)
        if action in ("bluetooth_connect", "bluetooth_disconnect"):
            return bluetooth(value, action == "bluetooth_connect")
        if action == "settings":
            return settings_page(value)
    except Exception as e:
        return f"That didn't work ({str(e)[:80]})."
    return "Unknown action. Use one of: brightness_up, brightness_down, brightness_set, screen_off, sleep, shutdown, restart, cancel_power, dark_mode, light_mode, screenshot, new_folder, bluetooth_connect, bluetooth_disconnect, settings."
