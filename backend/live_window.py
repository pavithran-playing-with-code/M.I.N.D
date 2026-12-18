# The hidden M.I.N.D Live window: a small Chrome window of M.I.N.D's own that holds the live page
# (live.html?auto=1), so you can just say "Mind" any time with no page to open and no tap.
#
# It's a SEPARATE Chrome (its own settings folder, backend/live_chrome), because only a separate
# Chrome accepts these settings: microphone allowed without a popup, sound allowed without a click,
# and never slowed down while minimized. Chrome's echo removal then keeps it from hearing itself.
import os
import everywhere
import time
import subprocess
import threading
import psutil
import win32gui
import win32con
import hud
from memory import BASE_DIR

URL = "http://localhost:8000/live?auto=1"
FOLDER = os.path.join(BASE_DIR, "live_chrome")  # its own Chrome settings (git-ignored)
TITLE = "M.I.N.D Live"

def is_ours(cmdline):
    # Is this M.I.N.D's own Live browser? Found by its settings folder in the command line.
    # Windows paths don't care about case but Python's "in" does: M.I.N.D started from "c:\Users\..."
    # could not find the Chrome it had itself started from "C:\Users\...", so it believed its own Live
    # window was gone - and audio.py took its own voice for music and ducked it.
    line = cmdline if isinstance(cmdline, str) else " ".join(cmdline or [])
    return FOLDER.replace("/", "\\").lower() in line.replace("/", "\\").lower()

def processes():
    # The Chrome processes of M.I.N.D's own live window (found by its settings folder)
    found = []
    for p in psutil.process_iter(["name", "cmdline"]):
        try:
            if (p.info["name"] or "").lower().startswith(everywhere.CHROME_NAMES) and is_ours(p.info["cmdline"]):
                found.append(p)
        except psutil.Error:
            pass
    return found

def windows():
    pids = {p.pid for p in processes()}
    found = []
    def check(hwnd, _):
        # (hidden ones too: windows() is also used to hide it again)
        import win32process
        if win32process.GetWindowThreadProcessId(hwnd)[1] in pids and win32gui.GetWindowText(hwnd).startswith(TITLE):
            found.append(hwnd)
    win32gui.EnumWindows(check, None)
    return found

# Chrome's own downloads and caches it doesn't need (on-device AI models, metrics, caches): ~80 MB
JUNK = ["optimization_guide_model_store", "BrowserMetrics", "BrowserMetrics-spare.pma", "GrShaderCache",
        "ShaderCache", os.path.join("Default", "Download Service"), os.path.join("Default", "Cache"),
        os.path.join("Default", "Code Cache"), os.path.join("Default", "GPUCache")]

def tidy():
    # Cleared before the window starts (never while it runs: Chrome holds those files open)
    import shutil
    for name in JUNK:
        path = os.path.join(FOLDER, name)
        if os.path.isdir(path):
            shutil.rmtree(path, ignore_errors=True)
        elif os.path.isfile(path):
            try:
                os.remove(path)
            except OSError:
                pass

no_chrome = {"said": False}  # (said once, not every 5 seconds)
started = {"at": 0.0}  # when we last launched Chrome (it takes a few seconds to show up as a process)

def open_window():
    # Starts the hidden live window (if it isn't running already) and minimizes it
    if processes():
        return
    # A launch while the last one is still starting gives Chrome's SAME copy a SECOND window
    # (seen 2026-12-18: the keeper looked 8 s after the start, found no process yet, and opened another).
    if time.time() - started["at"] < STARTING:
        return
    started["at"] = time.time()
    tidy()
    chrome = hud.chrome_path()
    if not chrome:
        if not no_chrome["said"]:
            print("No Chrome: M.I.N.D Live (the main brain's voice) needs Chrome or Chromium. Using the backup brain.")
        no_chrome["said"] = True
        return
    no_chrome["said"] = False
    extra = []
    if not everywhere.WINDOWS:
        # Linux / Mac: no window at all (Chrome's own "headless" way), so there's nothing to hide
        extra = ["--headless=new"] + (["--no-sandbox"] if os.geteuid() == 0 else [])
    # (the page file's time in the address: a changed page is always loaded fresh, never an old saved copy)
    page_time = int(os.path.getmtime(os.path.join(BASE_DIR, "live.html")))
    subprocess.Popen([chrome, f"--user-data-dir={FOLDER}", f"--app={URL}&v={page_time}", "--no-first-run", "--test-type",
                      # (--test-type: no yellow "unsupported command-line flag" bar)
                      "--no-default-browser-check", "--window-size=420,520",
                      "--use-fake-ui-for-media-stream",              # allow the mic without a popup
                      "--autoplay-policy=no-user-gesture-required",  # allow its voice without a click
                      "--disable-background-timer-throttling",       # keep working while minimized
                      "--disable-renderer-backgrounding", "--disable-backgrounding-occluded-windows",
                      # a voice page needs none of Chrome's extras (the laptop has 8 GB and little free):
                      # no graphics card process, extensions, sync, updates, translate or background helpers
                      "--disable-gpu", "--disable-extensions", "--disable-sync", "--disable-component-update",
                      "--disable-background-networking", "--disable-default-apps", "--no-pings",
                      "--disable-features=Translate,OptimizationHints,MediaRouter,AutofillServerCommunication,"
                      "OptimizationGuideModelDownloading,OptimizationGuideOnDeviceModel",
                      "--renderer-process-limit=1", "--js-flags=--max-old-space-size=64"] + extra,
                     # (Linux: headless Chrome prints pages of harmless notes; they'd fill Mind's log)
                     stderr=None if everywhere.WINDOWS else subprocess.DEVNULL)
    def tuck_away():
        for _ in range(40):  # wait up to 10 s for the window, then hide it
            time.sleep(0.25)
            if windows():
                hide()
                return
    threading.Thread(target=tuck_away, daemon=True).start()

OFF_SCREEN = (-4000, -4000)  # far outside every monitor

def off_taskbar(hwnd):
    # Windows reads "no taskbar button" only when a window is first shown, so a button made before that (seen
    # after a restart: a globe icon you couldn't open or close) stays. This asks the taskbar itself to drop it.
    import comtypes
    from ctypes import wintypes
    from comtypes import GUID, IUnknown, COMMETHOD, HRESULT

    class ITaskbarList(IUnknown):
        _iid_ = GUID("{56FDF342-FD6D-11D0-958A-006097C9A090}")
        _methods_ = [COMMETHOD([], HRESULT, "HrInit"),
                     COMMETHOD([], HRESULT, "AddTab", (["in"], wintypes.HWND, "hwnd")),
                     COMMETHOD([], HRESULT, "DeleteTab", (["in"], wintypes.HWND, "hwnd")),
                     COMMETHOD([], HRESULT, "ActivateTab", (["in"], wintypes.HWND, "hwnd")),
                     COMMETHOD([], HRESULT, "SetActiveAlt", (["in"], wintypes.HWND, "hwnd"))]
    try:
        comtypes.CoInitialize()
        taskbar = comtypes.CoCreateInstance(GUID("{56FDF344-FD6D-11D0-958A-006097C9A090}"), interface=ITaskbarList)
        taskbar.HrInit()
        taskbar.DeleteTab(hwnd)
    except Exception as e:
        print("Couldn't take M.I.N.D Live off the taskbar:", str(e)[:80])

def hide():
    # Invisible to you: parked off-screen, with no taskbar button and no Alt+Tab entry. You only ever
    # see the floating reactor; this window is just its engine. NOT really hidden (SW_HIDE): Chrome
    # then freezes the page and its voice never played. Minimized worked but showed on the taskbar.
    for hwnd in windows():
        style = win32gui.GetWindowLong(hwnd, win32con.GWL_EXSTYLE)
        style = (style | win32con.WS_EX_TOOLWINDOW) & ~win32con.WS_EX_APPWINDOW  # no taskbar button
        win32gui.SetWindowLong(hwnd, win32con.GWL_EXSTYLE, style)
        if win32gui.IsIconic(hwnd):
            win32gui.ShowWindow(hwnd, win32con.SW_SHOWNOACTIVATE)  # un-minimize (without taking focus)
        win32gui.SetWindowPos(hwnd, win32con.HWND_BOTTOM, *OFF_SCREEN, 420, 520,
                              win32con.SWP_NOACTIVATE | win32con.SWP_SHOWWINDOW)
        off_taskbar(hwnd)

def parked(hwnd):
    # Still off-screen and out of the taskbar?
    left, top, _, _ = win32gui.GetWindowRect(hwnd)
    toolwindow = win32gui.GetWindowLong(hwnd, win32con.GWL_EXSTYLE) & win32con.WS_EX_TOOLWINDOW
    return (left, top) == OFF_SCREEN and toolwindow and not win32gui.IsIconic(hwnd)

closing = {"now": False}  # M.I.N.D is turning off: don't bring the window back

STARTING = 25  # seconds a launched Chrome is given before we believe it isn't there

def keep_open():
    # If the hidden window gets closed (Chrome "Exit" closed it once, and the old brain answered
    # instead of Live), open it again within a few seconds. Runs in the background.
    def check():
        while not closing["now"]:
            time.sleep(5)
            if closing["now"]:
                return
            # (one error used to end this loop for good, so Live never came back: 2026-11-26 ran a whole
            # morning on the backup brain. Now an error is logged and the next check still runs.)
            try:
                if not processes():
                    if not no_chrome["said"]:
                        print("(M.I.N.D Live's window wasn't running, opening it again)")
                    open_window()
                else:
                    open_windows = windows()
                    for extra in open_windows[1:]:
                        # more than one window of our own (an older M.I.N.D opened one too): close the spares
                        print("(M.I.N.D Live had an extra window, closing it)")
                        win32gui.PostMessage(extra, win32con.WM_CLOSE, 0, 0)
                    if open_windows and not all(parked(h) for h in open_windows[:1]):
                        hide()  # it showed up on screen (or the taskbar) somehow: park it again
            except Exception as e:
                print("(Live window check failed, trying again in 5 s:", str(e)[:100] + ")")
    threading.Thread(target=check, daemon=True).start()

def close_window():
    closing["now"] = True
    for p in processes():
        try:
            p.terminate()
        except psutil.Error:
            pass
