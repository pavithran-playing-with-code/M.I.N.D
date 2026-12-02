# The Linux desktop, spoken in Windows' words.
#
# Mind's code asks Windows things like "which window is in front?", "minimize this window", "press Ctrl+W",
# "what's on the clipboard?" through win32gui / win32clipboard / user32. Instead of rewriting hundreds of
# places, this file answers the SAME questions on Linux with the desktop's own small tools:
#   wmctrl  = list / move / close windows        xdotool = keys, typing, mouse, the window in front
#   xclip   = the clipboard                      xprop   = a window's state (minimized, maximized)
# everywhere.py hands these out as "win32gui", "win32clipboard"... when Mind runs on a Linux desktop that
# allows it (X11). On Wayland the desktop itself forbids apps from touching other apps' windows, so there
# these tools aren't used and those abilities stay off.
import os
import re
import shutil
import subprocess
import time
import types

TOOLS = ("wmctrl", "xdotool", "xclip", "xprop")


def usable():
    # An X11 desktop with the tools installed?
    return bool(os.environ.get("DISPLAY")) and os.environ.get("XDG_SESSION_TYPE", "x11") != "wayland" \
        and all(shutil.which(t) for t in TOOLS)


def run(*words, give=None, wait=4):
    # Runs one small desktop tool and returns what it printed ("" if it failed)
    try:
        done = subprocess.run(list(words), input=give, capture_output=True, timeout=wait,
                              text=not isinstance(give, bytes))
        out = done.stdout
        return out if isinstance(out, str) else out.decode("utf-8", "ignore")
    except (OSError, subprocess.SubprocessError):
        return ""


# ---------- The open windows (asked at most 5 times a second) ----------
seen = {"at": 0.0, "windows": {}, "front_at": 0.0, "front": 0}


def windows(fresh=False):
    # {id: {"title", "pid", "class", "rect": (left, top, right, bottom)}} of every normal window
    if not fresh and time.time() - seen["at"] < 0.2:
        return seen["windows"]
    found = {}
    for line in run("wmctrl", "-l", "-p", "-G").splitlines():
        # 0x01400003  0 1234   10 50 800 600  hostname Untitled 1 - Mousepad
        parts = line.split(None, 8)  # id, workspace, pid, x, y, width, height, computer, title
        if len(parts) < 8:
            continue
        try:
            number, pid = int(parts[0], 16), int(parts[2])
            x, y, w, h = (int(v) for v in parts[3:7])
        except ValueError:
            continue
        found[number] = {"title": parts[8] if len(parts) > 8 else "", "pid": pid, "class": "", "host": parts[7],
                         "rect": (x, y, x + w, y + h)}
    for line in run("wmctrl", "-l", "-x").splitlines():
        # 0x01400003  0 mousepad.Mousepad  hostname Untitled 1 - Mousepad   (the class can have spaces in it)
        parts = line.split(None, 2)
        about = found.get(int(parts[0], 16)) if len(parts) == 3 and parts[0].startswith("0x") else None
        if about:
            about["class"] = parts[2].split(" " + about["host"] + " ")[0].split("  " + about["host"])[0].strip()
            if parts[1] == "-1" and "desktop" in about["class"].lower():
                found.pop(int(parts[0], 16))  # (the desktop background itself)
    seen.update(at=time.time(), windows=found)
    return found


def changed():
    seen["at"] = 0.0
    seen["front_at"] = 0.0


def state_of(hwnd):
    # Words like "_NET_WM_STATE_HIDDEN" (minimized), "_NET_WM_STATE_MAXIMIZED_VERT"
    return run("xprop", "-id", str(int(hwnd)), "_NET_WM_STATE")


def screen_size():
    out = run("xdotool", "getdisplaygeometry").split()
    return (int(out[0]), int(out[1])) if len(out) == 2 else (1920, 1080)


def work_area():
    # The screen minus panels / docks: (left, top, right, bottom)
    said = re.search(r"=\s*(\d+),\s*(\d+),\s*(\d+),\s*(\d+)", run("xprop", "-root", "_NET_WORKAREA"))
    if said:
        x, y, w, h = (int(v) for v in said.groups())
        return (x, y, x + w, y + h)
    w, h = screen_size()
    return (0, 0, w, h)


class Problem(Exception):
    pass


# ---------- win32con: the numbers Mind's code compares with ----------
class Numbers(types.ModuleType):
    SW_HIDE, SW_SHOWNORMAL, SW_SHOWMINIMIZED, SW_MAXIMIZE, SW_SHOWMAXIMIZED = 0, 1, 2, 3, 3
    SW_SHOWNOACTIVATE, SW_SHOW, SW_MINIMIZE, SW_SHOWMINNOACTIVE, SW_RESTORE, SW_FORCEMINIMIZE = 4, 5, 6, 7, 9, 11
    WM_CLOSE, WM_SYSCOMMAND, SC_MONITORPOWER, SC_CLOSE = 0x0010, 0x0112, 0xF170, 0xF060
    HWND_TOP, HWND_BOTTOM, HWND_TOPMOST, HWND_NOTOPMOST, HWND_BROADCAST = 0, 1, -1, -2, 0xFFFF
    SWP_NOSIZE, SWP_NOMOVE, SWP_NOZORDER, SWP_NOACTIVATE, SWP_SHOWWINDOW = 0x0001, 0x0002, 0x0004, 0x0010, 0x0040
    GWL_EXSTYLE, GWL_STYLE, WS_EX_TOOLWINDOW, WS_EX_APPWINDOW, WS_EX_TOPMOST = -20, -16, 0x80, 0x40000, 0x8
    WS_MAXIMIZE, WS_MINIMIZE, WS_VISIBLE = 0x01000000, 0x20000000, 0x10000000
    CF_UNICODETEXT, CF_TEXT, CF_DIB = 13, 1, 8
    GA_ROOT, SM_CXSCREEN, SM_CYSCREEN = 2, 0, 1
    MONITOR_DEFAULTTONEAREST = 2

    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)
        return 0  # (a number Mind doesn't need here)


MINIMIZE = (2, 6, 7, 11)
MAXIMIZE = (3,)
RESTORE = (1, 4, 5, 9)


# ---------- win32gui ----------
class Gui(types.ModuleType):
    error = Problem

    def EnumWindows(self, each, extra):
        for hwnd in list(windows(fresh=True)):
            each(hwnd, extra)

    def GetWindowText(self, hwnd):
        return windows().get(int(hwnd or 0), {}).get("title", "")

    def GetClassName(self, hwnd):
        name = windows().get(int(hwnd or 0), {}).get("class", "").lower()
        # (Mind tells browser-type windows apart by Windows' name for them)
        if any(word in name for word in ("chrom", "brave", "edge", "code.", "vivaldi", "opera", "electron")):
            return "Chrome_WidgetWin_1"
        if "firefox" in name:
            return "MozillaWindowClass"
        return name

    def IsWindow(self, hwnd):
        return int(hwnd or 0) in windows()

    def IsWindowVisible(self, hwnd):
        return int(hwnd or 0) in windows()

    def IsIconic(self, hwnd):
        return "_NET_WM_STATE_HIDDEN" in state_of(hwnd)

    def GetForegroundWindow(self):
        if time.time() - seen["front_at"] > 0.1:
            said = run("xdotool", "getactivewindow").strip()
            seen.update(front=int(said) if said.isdigit() else 0, front_at=time.time())
        return seen["front"]

    def SetForegroundWindow(self, hwnd):
        run("wmctrl", "-i", "-a", hex(int(hwnd)))  # (also un-minimizes and goes to its workspace)
        changed()

    BringWindowToTop = SetActiveWindow = SetForegroundWindow

    def ShowWindow(self, hwnd, how):
        number = hex(int(hwnd))
        if how in MINIMIZE or how == 0:
            run("xdotool", "windowminimize", str(int(hwnd)))
        elif how in MAXIMIZE:
            if self.IsIconic(hwnd):
                run("wmctrl", "-i", "-a", number)
            run("wmctrl", "-i", "-r", number, "-b", "add,maximized_vert,maximized_horz")
        elif how in RESTORE:
            if self.IsIconic(hwnd):
                run("wmctrl", "-i", "-a", number)  # minimized: back to how it was
            elif how in (1, 9):
                run("wmctrl", "-i", "-r", number, "-b", "remove,maximized_vert,maximized_horz")
        changed()

    def PostMessage(self, hwnd, message, a=0, b=0):
        if message == Numbers.WM_CLOSE or (message == Numbers.WM_SYSCOMMAND and a == Numbers.SC_CLOSE):
            run("wmctrl", "-i", "-c", hex(int(hwnd)))  # (asks nicely, like clicking its X)
            changed()

    SendMessage = PostMessage

    def GetWindowRect(self, hwnd):
        about = windows().get(int(hwnd or 0))
        if not about:
            raise Problem("no such window")
        return about["rect"]

    GetClientRect = GetWindowRect

    def SetWindowPos(self, hwnd, after, x, y, w, h, flags=0):
        number = hex(int(hwnd))
        if not flags & Numbers.SWP_NOMOVE or not flags & Numbers.SWP_NOSIZE:
            run("wmctrl", "-i", "-r", number, "-b", "remove,maximized_vert,maximized_horz")
            place = ",".join(str(int(v)) for v in (
                -1 if flags & Numbers.SWP_NOMOVE else x, -1 if flags & Numbers.SWP_NOMOVE else y,
                -1 if flags & Numbers.SWP_NOSIZE else w, -1 if flags & Numbers.SWP_NOSIZE else h))
            run("wmctrl", "-i", "-r", number, "-e", "0," + place)
        if after == Numbers.HWND_TOPMOST:
            run("wmctrl", "-i", "-r", number, "-b", "add,above")
        elif after == Numbers.HWND_NOTOPMOST:
            run("wmctrl", "-i", "-r", number, "-b", "remove,above")
        changed()

    def MoveWindow(self, hwnd, x, y, w, h, repaint=True):
        self.SetWindowPos(hwnd, 0, x, y, w, h, 0)

    def GetWindowPlacement(self, hwnd):
        now = state_of(hwnd)
        show = 2 if "HIDDEN" in now else 3 if "MAXIMIZED_VERT" in now else 1
        return (0, show, (-1, -1), (-1, -1), self.GetWindowRect(hwnd))

    def SetWindowPlacement(self, hwnd, placement):
        left, top, right, bottom = placement[4]
        self.SetWindowPos(hwnd, 0, left, top, right - left, bottom - top, 0)
        if placement[1] == 3:
            self.ShowWindow(hwnd, 3)

    def GetCursorPos(self):
        said = re.search(r"x:(\d+) y:(\d+)", run("xdotool", "getmouselocation"))
        return (int(said.group(1)), int(said.group(2))) if said else (0, 0)

    def WindowFromPoint(self, point):
        x, y = point
        for hwnd in reversed(stacking()):  # the top-most window that covers the point
            about = windows().get(hwnd)
            if about and about["rect"][0] <= x < about["rect"][2] and about["rect"][1] <= y < about["rect"][3]:
                return hwnd
        return 0

    def GetAncestor(self, hwnd, kind=2):
        return hwnd

    GetParent = lambda self, hwnd: 0  # noqa: E731

    def GetWindowLong(self, hwnd, which):
        now = state_of(hwnd)
        return (Numbers.WS_MINIMIZE if "HIDDEN" in now else 0) | (Numbers.WS_MAXIMIZE if "MAXIMIZED_VERT" in now else 0) \
            | Numbers.WS_VISIBLE

    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)
        return lambda *a, **k: 0  # (anything else Windows-only: quietly nothing)


def frame_extents(hwnd):
    # How much the desktop adds around a window: (left, right, top, bottom) = borders and the title bar
    said = re.search(r"=\s*(\d+),\s*(\d+),\s*(\d+),\s*(\d+)", run("xprop", "-id", str(int(hwnd)), "_NET_FRAME_EXTENTS"))
    return tuple(int(v) for v in said.groups()) if said else (0, 0, 0, 0)


def tuck_behind(hwnd):
    # Stays open (so what it plays keeps playing) but under every other window, out of the way
    number = hex(int(hwnd))
    run("wmctrl", "-i", "-r", number, "-b", "remove,above")
    run("wmctrl", "-i", "-r", number, "-b", "add,below")
    changed()


def stacking():
    # Window ids from the bottom-most to the top-most
    said = run("xprop", "-root", "_NET_CLIENT_LIST_STACKING")
    return [int(v, 16) for v in re.findall(r"0x[0-9a-f]+", said.split("#", 1)[-1])]


class Process(types.ModuleType):
    def GetWindowThreadProcessId(self, hwnd):
        return (0, windows().get(int(hwnd or 0), {}).get("pid", 0))

    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)
        return lambda *a, **k: 0


class Api(types.ModuleType):
    def GetSystemMetrics(self, which):
        return screen_size()[1 if which == 1 else 0]

    def MonitorFromWindow(self, hwnd, how=2):
        return 1

    MonitorFromPoint = MonitorFromWindow

    def GetMonitorInfo(self, monitor):
        w, h = screen_size()
        return {"Monitor": (0, 0, w, h), "Work": work_area(), "Flags": 1}

    def GetCursorPos(self):
        return Gui("win32gui").GetCursorPos()

    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)
        return lambda *a, **k: 0


# ---------- The clipboard ----------
class Clipboard(types.ModuleType):
    CF_UNICODETEXT, CF_TEXT, CF_DIB = 13, 1, 8
    error = Problem

    def OpenClipboard(self, *a):
        pass

    CloseClipboard = EmptyClipboard = OpenClipboard

    def IsClipboardFormatAvailable(self, kind):
        return bool(get_text()) if kind in (1, 13) else False

    def GetClipboardData(self, kind=13):
        return get_text()

    def SetClipboardText(self, text, kind=13):
        set_text(text)

    def SetClipboardData(self, kind, data):
        if isinstance(data, str):
            return set_text(data)
        set_picture(data)  # (a picture, in Windows' "DIB" form)


def get_text():
    return run("xclip", "-selection", "clipboard", "-o")


def give_clipboard(data, kind=None):
    # xclip stays running in the background to hand the content to whoever pastes: don't wait for it
    words = ["xclip", "-selection", "clipboard"] + (["-t", kind] if kind else [])
    try:
        tool = subprocess.Popen(words, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        tool.stdin.write(data)
        tool.stdin.close()
    except OSError:
        pass


def set_text(text):
    give_clipboard((text or "").encode("utf-8"))


def set_picture(dib):
    # Windows' picture-without-its-first-14-bytes -> a normal PNG, which Linux apps paste
    import io
    import struct
    from PIL import Image
    header = b"BM" + struct.pack("<IHHI", 14 + len(dib), 0, 0, 14 + struct.unpack("<I", dib[:4])[0])
    out = io.BytesIO()
    Image.open(io.BytesIO(header + dib)).save(out, "PNG")
    give_clipboard(out.getvalue(), "image/png")


# ---------- Keys, typing and the mouse (what user32 does on Windows) ----------
# Windows' key numbers -> the X11 names xdotool knows
KEYS = {0x08: "BackSpace", 0x09: "Tab", 0x0D: "Return", 0x10: "shift", 0x11: "ctrl", 0x12: "alt", 0x1B: "Escape",
        0x20: "space", 0x21: "Prior", 0x22: "Next", 0x23: "End", 0x24: "Home", 0x25: "Left", 0x26: "Up",
        0x27: "Right", 0x28: "Down", 0x2C: "Print", 0x2D: "Insert", 0x2E: "Delete", 0x5B: "super", 0x5C: "super",
        0xA0: "shift", 0xA1: "shift", 0xA2: "ctrl", 0xA3: "ctrl", 0xA4: "alt", 0xA5: "alt",
        0xAD: "XF86AudioMute", 0xAE: "XF86AudioLowerVolume", 0xAF: "XF86AudioRaiseVolume",
        0xB0: "XF86AudioNext", 0xB1: "XF86AudioPrev", 0xB2: "XF86AudioStop", 0xB3: "XF86AudioPlay",
        0xBA: "semicolon", 0xBB: "equal", 0xBC: "comma", 0xBD: "minus", 0xBE: "period", 0xBF: "slash",
        0xC0: "grave", 0xDB: "bracketleft", 0xDC: "backslash", 0xDD: "bracketright", 0xDE: "apostrophe"}
KEY_UP, UNICODE = 0x0002, 0x0004
LEFT_DOWN, LEFT_UP, RIGHT_DOWN, RIGHT_UP, WHEEL, MOVE = 0x0002, 0x0004, 0x0008, 0x0010, 0x0800, 0x0001


def key_name(code):
    if code in KEYS:
        return KEYS[code]
    if 0x70 <= code <= 0x7B:
        return f"F{code - 0x6F}"
    if 0x30 <= code <= 0x39 or 0x41 <= code <= 0x5A:
        return chr(code).lower()
    return None


def type_text(text):
    # Whole text in one go (letters, emoji, other languages): much faster than key by key
    for number, line in enumerate(text.split("\n")):
        if number:
            run("xdotool", "key", "--clearmodifiers", "Return")
        if line:
            # (letters outside plain English are borrowed onto spare keys one by one: typed fast, some got lost)
            pace = "6" if line.isascii() else "40"
            run("xdotool", "type", "--clearmodifiers", "--delay", pace, "--", line, wait=120)


class User32:
    def keybd_event(self, code, scan=0, flags=0, extra=0):
        name = key_name(int(code))
        if name:
            run("xdotool", "keyup" if flags & KEY_UP else "keydown", name)

    def SendInput(self, count, pointer, size):
        # One letter in Windows' form (pc.send_letter): type it when the key goes down
        try:
            key = pointer._obj.ki
            if key.dwFlags & UNICODE and not key.dwFlags & KEY_UP:
                run("xdotool", "type", "--clearmodifiers", "--", chr(key.wScan))
            elif not key.dwFlags & UNICODE:
                self.keybd_event(key.wVk, 0, key.dwFlags)
        except Exception:
            pass
        return 1

    def SetCursorPos(self, x, y):
        run("xdotool", "mousemove", str(int(x)), str(int(y)))
        return 1

    SetPhysicalCursorPos = SetCursorPos

    def mouse_event(self, flags, dx=0, dy=0, data=0, extra=0):
        if flags & MOVE:
            run("xdotool", "mousemove_relative", "--", str(int(dx)), str(int(dy)))
        if flags & LEFT_DOWN:
            run("xdotool", "mousedown", "1")
        if flags & LEFT_UP:
            run("xdotool", "mouseup", "1")
        if flags & RIGHT_DOWN:
            run("xdotool", "mousedown", "3")
        if flags & RIGHT_UP:
            run("xdotool", "mouseup", "3")
        if flags & WHEEL:
            data = int(data) - (1 << 32) if int(data) > (1 << 31) else int(data)
            clicks = max(1, abs(data) // 120)
            run("xdotool", "click", "--repeat", str(clicks), "4" if data > 0 else "5")

    def LockWorkStation(self):
        lock_screen()
        return 1

    def IsHungAppWindow(self, hwnd):
        return 0

    def GetForegroundWindow(self):
        return Gui("win32gui").GetForegroundWindow()

    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)
        return lambda *a, **k: 0


def lock_screen():
    for words in (("loginctl", "lock-session"), ("xdg-screensaver", "lock"), ("gnome-screensaver-command", "-l")):
        if shutil.which(words[0]):
            run(*words)
            return True
    return False


def idle_seconds():
    # How long since the last key press or mouse move (xprintidle; else GNOME's own counter)
    said = run("xprintidle").strip()
    if said.isdigit():
        return int(said) / 1000
    said = re.search(r"uint64 (\d+)", run("gdbus", "call", "--session", "--dest", "org.gnome.Mutter.IdleMonitor",
                                          "--object-path", "/org/gnome/Mutter/IdleMonitor/Core",
                                          "--method", "org.gnome.Mutter.IdleMonitor.GetIdletime"))
    return int(said.group(1)) / 1000 if said else 0.0


MODULES = {"win32gui": Gui, "win32con": Numbers, "win32process": Process, "win32api": Api, "win32clipboard": Clipboard}


# ---------- Reading what a window shows (Linux has no one screen-reader door into every app) ----------
# A picture of the window is read by `tesseract`, a free text reader that runs on the laptop itself.
class Box:
    def __init__(self, left, top, right, bottom):
        self.left, self.top, self.right, self.bottom = left, top, right, bottom


class ReadItem:
    # One line of text seen in a window, shaped like Windows' screen-reader items so the same code can use it
    # (it can't be "pressed" directly: a click on it is a real mouse click at its middle)
    CurrentIsOffscreen = False
    CurrentControlType = 0

    def __init__(self, name, box):
        self.CurrentName = name
        self.CurrentBoundingRectangle = box

    def GetCurrentPattern(self, which):
        raise Problem("read from a picture: click it with the mouse")


def can_read():
    return shutil.which("tesseract") is not None


def read_window(hwnd):
    # [ReadItem] for every line of text showing in that window (screen positions), top to bottom
    import io
    from PIL import ImageGrab
    left, top, right, bottom = Gui("win32gui").GetWindowRect(hwnd)
    width, height = screen_size()
    left, top, right, bottom = max(0, left), max(0, top), min(width, right), min(height, bottom)
    if right - left < 20 or bottom - top < 20:
        return []
    picture = ImageGrab.grab(bbox=(left, top, right, bottom))
    grow = 2 if picture.width < 1400 else 1  # (small letters read much better at double size)
    if grow > 1:
        picture = picture.resize((picture.width * grow, picture.height * grow))
    data = io.BytesIO()
    picture.convert("L").save(data, "PNG")
    said = run("tesseract", "stdin", "stdout", "--psm", "11", "tsv", give=data.getvalue(), wait=25)
    # Words on one line that sit close together are one item ("Add to cart"); a wide gap starts a new one
    # (two buttons side by side were read as ONE item, and a click on "Add to cart" hit the other button)
    items, key, text, box = [], None, "", None

    def done():
        if box is not None and len(text) > 1:
            items.append(ReadItem(text, box))
    for row in said.splitlines()[1:]:
        cell = row.split("	")
        if len(cell) < 12 or not cell[11].strip() or cell[0] != "5":
            continue
        try:
            sure = float(cell[10])
            x, y, w, h = (int(v) // grow for v in cell[6:10])
        except ValueError:
            continue
        if sure < 40:
            continue
        line = (cell[2], cell[3], cell[4])  # block, paragraph, line
        x, y = left + x, top + y
        if not re.search(r"\w", cell[11]):
            # a button's edge or a divider read as "|" / "—": it SEPARATES items, and isn't part of a name
            done()
            key, text, box = None, "", None
            continue
        if line != key or box is None or x - box.right > max(14, h * 1.1):
            done()
            key, text, box = line, cell[11].strip(), Box(x, y, x + w, y + h)
        else:
            text += " " + cell[11].strip()
            box = Box(min(box.left, x), min(box.top, y), max(box.right, x + w), max(box.bottom, y + h))
    done()
    items.sort(key=lambda item: (item.CurrentBoundingRectangle.top // 14, item.CurrentBoundingRectangle.left))
    return items
