# HUD window: opens M.I.N.D's HUD as its own app window (Chrome "app mode": no tabs,
# no address bar, like a desktop app), reuses it if it's already open, and closes it
# when M.I.N.D turns off. (A web page isn't allowed to close its own tab, but this is.)
import os
import everywhere
import time
import threading
import subprocess
import webbrowser
import winreg
import win32gui
import win32con

URL = "http://localhost:8000"
TITLE = "M.I.N.D"  # the HUD page's title: an app window shows exactly this (a tab adds " - Google Chrome")

def chrome_path():
    if not everywhere.WINDOWS:
        return everywhere.chrome()
    for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        try:
            key = winreg.OpenKey(hive, r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\chrome.exe")
            path = winreg.QueryValue(key, None)
            if os.path.exists(path):
                return path
        except OSError:
            pass
    return None

def hud_windows():
    found = []
    def check(hwnd, _):
        if (win32gui.IsWindowVisible(hwnd) and win32gui.GetWindowText(hwnd) == TITLE
                and win32gui.GetClassName(hwnd).startswith("Chrome_WidgetWin")):
            found.append(hwnd)
    win32gui.EnumWindows(check, None)
    return found

def bring_to_front(hwnd):
    # Windows only lets a program bring a window forward right after a key press, so tap Alt first
    import ctypes
    ctypes.windll.user32.keybd_event(0x12, 0, 0, 0)
    ctypes.windll.user32.keybd_event(0x12, 0, 2, 0)
    if win32gui.IsIconic(hwnd):
        win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)  # it was minimized
    try:
        win32gui.SetForegroundWindow(hwnd)
    except Exception:
        pass

linux_hud = {"window": None}  # the HUD window Mind opened on Linux / Mac (its program, to know if it's still open)

def open_elsewhere():
    # Linux / Mac: the same app window (no tabs, no address bar). Mind can't look at other windows there yet,
    # so it remembers the one it opened: still open = nothing more to open.
    if linux_hud["window"] and linux_hud["window"].poll() is None:
        return
    chrome = chrome_path()
    if not chrome:
        webbrowser.open(URL)  # no Chrome-type browser: a normal tab in the default one
        return
    folder = os.path.join(os.path.dirname(os.path.abspath(__file__)), "hud_chrome")  # its own small settings folder
    linux_hud["window"] = subprocess.Popen(
        [chrome, f"--app={URL}", f"--user-data-dir={folder}", "--start-maximized", "--no-first-run",
         "--no-default-browser-check"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

def open_hud():
    if not everywhere.WINDOWS:
        return open_elsewhere()
    import overlay
    if overlay.running():
        # Jarvis mode is on: it IS the HUD (pictures too). Opening the normal one as well showed everything twice.
        overlay.start()  # (brings it forward)
        return
    windows = hud_windows()
    if windows:
        bring_to_front(windows[0])  # already open (maybe hidden behind other windows): show it
        return
    chrome = chrome_path()
    if chrome:
        # NOT Chrome's start-fullscreen switch: if Chrome wasn't running, the HUD's launch becomes ALL of Chrome,
        # and every window it opened afterwards (links from WhatsApp...) came up full screen (2026-10-29).
        import pc
        folder = pc.default_chrome_folder()  # the Chrome account set in Controls ("Open links in this Chrome")
        expecting.update(until=time.time() + 15, before=chrome_top_windows())  # (its first moment, before its title)
        subprocess.Popen([chrome, f"--app={URL}"] + ([f"--profile-directory={folder}"] if folder else []))
        threading.Thread(target=big_when_open, daemon=True).start()
    else:
        webbrowser.open(URL)  # no Chrome: a normal tab in the default browser

def big_when_open():
    # The HUD window opens maximized: a normal window filling the screen (owner's choice: full screen
    # showed Chrome's "press Esc to exit full screen" popup every time)
    for _ in range(40):  # wait up to 10 s for it
        time.sleep(0.25)
        windows = hud_windows()
        if windows:
            expecting["until"] = 0  # (found it: other new Chrome windows are normal windows again)
            win32gui.ShowWindow(windows[0], win32con.SW_MAXIMIZE)
            time.sleep(0.3)
            bring_to_front(windows[0])  # (a new Chrome window opened by M.I.N.D stayed behind the others)
            return

def close_hud():
    if linux_hud["window"] and linux_hud["window"].poll() is None:
        linux_hud["window"].terminate()
    import floating
    import live_window
    floating.hide()  # the floating reactor too
    live_window.close_window()  # and M.I.N.D Live's hidden window
    import overlay
    overlay.stop()  # and the Jarvis-mode HUD app, if it's on
    for hwnd in hud_windows():
        win32gui.PostMessage(hwnd, win32con.WM_CLOSE, 0, 0)

# ---------- The HUD lives INSIDE the M.I.N.D taskbar icon (owner's ask, 2026-11-16) ----------
# The HUD window gets the same app ID as the pinned M.I.N.D shortcut (taskbar.APP_ID), so Windows groups it
# there, like a WhatsApp window under the WhatsApp icon: hover = its preview, click = show / minimize it.
# (Before, its own taskbar button was removed and the pinned button opened it every time.)
def give_app_id(hwnd):
    import taskbar
    from win32com.propsys import propsys, pscon
    import pythoncom
    try:
        store = propsys.SHGetPropertyStoreForWindow(hwnd, propsys.IID_IPropertyStore)
        if store.GetValue(pscon.PKEY_AppUserModel_ID).GetValue() != taskbar.APP_ID:
            store.SetValue(pscon.PKEY_AppUserModel_ID, propsys.PROPVARIANTType(taskbar.APP_ID, pythoncom.VT_LPWSTR))
            store.Commit()
    except Exception:
        pass  # (the window closed meanwhile)

expecting = {"until": 0.0, "before": set()}  # a HUD window is being opened: new Chrome windows till then are it

def is_hud(hwnd):
    # The HUD window (by its title), or a brand-new Chrome window while M.I.N.D is opening the HUD (its title
    # isn't "M.I.N.D" yet in the first moment, and that's exactly when the taskbar button would flash)
    try:
        if not win32gui.GetClassName(hwnd).startswith("Chrome_WidgetWin") or win32gui.GetParent(hwnd):
            return False
        if win32gui.GetWindowText(hwnd) == TITLE:
            return True
        return time.time() < expecting["until"] and hwnd not in expecting["before"]
    except Exception:
        return False

def chrome_top_windows():
    found = set()
    def check(hwnd, _):
        if win32gui.GetClassName(hwnd).startswith("Chrome_WidgetWin"):
            found.add(hwnd)
    win32gui.EnumWindows(check, None)
    return found

def keep_in_mind_icon():
    # Background thread: the moment a HUD window is shown (or renamed to "M.I.N.D"), Windows tells us
    # (a WinEvent hook) and it gets M.I.N.D's app ID right away, so it never shows as a separate Chrome icon.
    # A slow check every 2 s stays as a backup.
    import ctypes
    from ctypes import wintypes
    import pythoncom
    pythoncom.CoInitialize()
    group = give_app_id
    EVENT_OBJECT_SHOW, EVENT_OBJECT_NAMECHANGE = 0x8002, 0x800C
    Hook = ctypes.WINFUNCTYPE(None, wintypes.HANDLE, wintypes.DWORD, wintypes.HWND, wintypes.LONG,
                              wintypes.LONG, wintypes.DWORD, wintypes.DWORD)
    def on_event(hook, event, hwnd, object_id, child, thread, when):
        if object_id == 0 and hwnd and is_hud(hwnd):  # 0 = the window itself
            group(hwnd)
    callback = Hook(on_event)  # (kept in a variable: Windows calls it as long as the thread runs)
    user32 = ctypes.windll.user32
    user32.SetWinEventHook.restype = wintypes.HANDLE
    for event in (EVENT_OBJECT_SHOW, EVENT_OBJECT_NAMECHANGE):
        user32.SetWinEventHook(event, event, 0, callback, 0, 0, 0)
    message = wintypes.MSG()
    next_check = 0.0
    while True:
        # Hook events arrive while messages are pumped
        while user32.PeekMessageW(ctypes.byref(message), 0, 0, 0, 1):
            user32.TranslateMessage(ctypes.byref(message))
            user32.DispatchMessageW(ctypes.byref(message))
        if time.time() > next_check:
            for hwnd in hud_windows():
                group(hwnd)
            next_check = time.time() + 2
        user32.MsgWaitForMultipleObjects(0, None, False, 100, 0x04FF)  # wait for the next event (max 0.1 s)
    # (no unhooking: this thread runs as long as M.I.N.D, and Windows drops the hooks when it exits)

def hud_button():
    # A double click on the taskbar button (when no HUD window is open yet: then Windows itself shows/minimizes
    # it from the M.I.N.D icon): the HUD comes up; if it's already in front, it's tucked away
    import floating
    import overlay
    windows = hud_windows()
    if overlay.running():
        open_hud()  # (Jarvis mode: brings it forward)
        return
    in_front = windows and (win32gui.GetForegroundWindow() in windows or any(
        not win32gui.IsIconic(w) and floating.hud_on_top(w) for w in windows))
    if in_front:
        for hwnd in windows:
            win32gui.ShowWindow(hwnd, win32con.SW_MINIMIZE)
    else:
        open_hud()
