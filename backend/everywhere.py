# One Mind for every system. Mind was built on Windows, and many of its files use Windows' own helpers
# (win32gui, comtypes, winreg, ctypes.windll...), which don't exist on Linux or Mac: those files couldn't
# even be loaded there.
#
# This file is imported FIRST (top of main.py). On Windows it does nothing at all. On Linux / Mac it puts
# harmless stand-ins where the Windows helpers would be: every call answers "nothing" (0, "", an empty
# list), so every file loads and Mind starts. Each ability then gets its real Linux way, one by one, in the
# code that needs it (look for `everywhere.LINUX`). An ability with no Linux way yet simply does nothing
# instead of crashing.
import ctypes
import importlib
import importlib.abc
import importlib.machinery
import os
import sys
import types

WINDOWS = os.name == "nt"
LINUX = sys.platform.startswith("linux")
MAC = sys.platform == "darwin"
NAME = "Windows" if WINDOWS else "Linux" if LINUX else "Mac" if MAC else sys.platform


# Mind's own Python (it starts helper programs with it), and how a helper is started "on its own, no window"
HERE = os.path.dirname(os.path.abspath(__file__))
if WINDOWS:
    PYTHON = os.path.join(HERE, "venv", "Scripts", "python.exe")
    PYTHONW = os.path.join(HERE, "venv", "Scripts", "pythonw.exe")  # (no black window)
else:
    PYTHON = PYTHONW = next((p for p in (os.path.join(HERE, "venv", "bin", "python"),) if os.path.exists(p)), sys.executable)
ALONE = 0x08000000 | 0x00000008 if WINDOWS else 0  # Windows' flags for "no window + detached"
# The main disk, for "how much space is free". Windows almost always boots from C:, but not always:
# SystemDrive is whatever this PC really booted from, so a friend on D: gets the right number.
DISK = (os.environ.get("SystemDrive", "C:") + "\\") if WINDOWS else "/"
# Chrome's names on Linux / Mac (Chromium, Brave and Edge are the same engine and take the same switches)
BROWSERS = ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "brave-browser",
            "microsoft-edge", "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
CHROME_NAMES = ("chrome.exe",) if WINDOWS else ("chrome", "chromium", "chromium-browser", "brave", "msedge",
                                                "google chrome")


def chrome_data():
    # The folder where Chrome keeps its profiles ("User Data" on Windows)
    if WINDOWS:
        return os.path.join(os.environ.get("LOCALAPPDATA", ""), "Google", "Chrome", "User Data")
    home = os.path.expanduser("~")
    places = [os.path.join(home, "Library", "Application Support", "Google", "Chrome")] if MAC else [
        os.path.join(home, ".config", "google-chrome"), os.path.join(home, ".config", "chromium"),
        os.path.join(home, "snap", "chromium", "common", "chromium"), os.path.join(home, ".config", "BraveSoftware", "Brave-Browser")]
    return next((p for p in places if os.path.isdir(p)), places[0])


def chrome():
    # Where Chrome (or a browser built on it) is on Linux / Mac; None = not installed
    import shutil
    for name in BROWSERS:
        found = shutil.which(name) or (name if os.path.isabs(name) and os.path.exists(name) else None)
        if found:
            return found
    return None


class Nothing:
    # Stands in for any Windows thing: can be called, asked for any part, counted, looped over, compared.
    # It always behaves like "nothing there" and never raises.
    def __call__(self, *args, **kwargs):
        return Nothing()

    def __getattr__(self, name):
        if name.startswith("__") and name.endswith("__"):
            raise AttributeError(name)
        return Nothing()

    def __getitem__(self, key):
        return Nothing()

    def __setitem__(self, key, value):
        pass

    def __iter__(self):
        return iter(())

    def __len__(self):
        return 0

    def __bool__(self):
        return False

    def __int__(self):
        return 0

    __index__ = __int__

    def __float__(self):
        return 0.0

    def __str__(self):
        return ""

    def __repr__(self):
        return "<not on this system>"

    def __hash__(self):
        return 0

    def __eq__(self, other):
        return isinstance(other, Nothing) or other in (0, "", None, False)

    def __ne__(self, other):
        return not self.__eq__(other)

    def __lt__(self, other):
        return False

    __gt__ = __le__ = __ge__ = __lt__

    def __enter__(self):
        return self

    def __exit__(self, *problem):
        return False

    def number(self, other=0):  # (flags like win32con.A | win32con.B, sizes, counts)
        return 0

    __or__ = __ror__ = __and__ = __rand__ = __xor__ = __rxor__ = number
    __add__ = __radd__ = __sub__ = __rsub__ = __mul__ = __rmul__ = number
    __lshift__ = __rshift__ = __floordiv__ = __mod__ = number
    __neg__ = __invert__ = __pos__ = number


class NotHere(Exception):
    # What "except pywintypes.error:" and "except comtypes.COMError:" catch on Linux (it never happens)
    pass


class Blank:
    # A real (empty) class for "class X(comtypes.IUnknown)" and "GUID('{...}')": takes anything, does nothing
    def __init__(self, *args, **kwargs):
        pass

    def __getattr__(self, name):
        if name.startswith("__") and name.endswith("__"):
            raise AttributeError(name)
        return Nothing()


ERRORS = {"error", "com_error", "COMError"}
# Classes other code builds on ("class X(comtypes.IUnknown)") must be real classes
BASES = {"IUnknown", "COMObject", "CoClass", "IDispatch", "Structure", "GUID"}


class StandIn(types.ModuleType):
    # A whole Windows module that isn't there: anything asked from it is Nothing
    __path__ = []  # (so "import win32com.client" and "from comtypes.gen import X" work too)

    def __bool__(self):
        return False  # ("if winreg:" in a library that's checking for Windows says no)

    def __getattr__(self, name):
        if name.startswith("__") and name.endswith("__"):
            raise AttributeError(name)
        if name in ERRORS:
            return NotHere
        if name in BASES:
            return type(name, (Blank,), {})
        return Nothing()


WINDOWS_ONLY = ("win32gui", "win32con", "win32api", "win32process", "win32clipboard", "win32com", "win32event",
                "win32file", "win32ui", "win32print", "pythoncom", "pywintypes", "comtypes", "winreg", "msvcrt",
                "winsound", "winrt", "wmi")


def asked_by_mind():
    # Is it one of Mind's OWN files asking for the Windows helper? Only those get a stand-in. Python's own
    # libraries also try "import winreg" to find out whether they're on Windows, and a stand-in fooled
    # them: the file-type lookup then looped forever and no web page of Mind ever loaded.
    frame = sys._getframe(1)
    while frame:
        file = frame.f_code.co_filename
        if not file.startswith("<frozen") and os.path.abspath(file) != os.path.abspath(__file__):
            return os.path.dirname(os.path.abspath(file)) == HERE
        frame = frame.f_back
    return False


class StandIns(importlib.abc.MetaPathFinder, importlib.abc.Loader):
    def find_spec(self, name, path=None, target=None):
        if name.split(".")[0] in WINDOWS_ONLY and asked_by_mind():
            return importlib.machinery.ModuleSpec(name, self, is_package=True)
        return None  # (everyone else gets the honest "not installed")

    def create_module(self, spec):
        if DESK and spec.name in DESK.MODULES:
            return DESK.MODULES[spec.name](spec.name)  # (the real Linux way: desk_linux.py)
        return StandIn(spec.name)

    def exec_module(self, module):
        pass


DESK = None  # desk_linux, when this is a Linux desktop where windows / keys / clipboard can be used


class WinDll(Nothing):
    # ctypes.windll on Linux: user32 (keys, mouse, lock) is real, everything else is "nothing"
    def __getattr__(self, name):
        if name == "user32" and DESK:
            return DESK.User32()
        return Nothing.__getattr__(self, name)


def make_it_load():
    # Called once, on Linux / Mac only
    # Python's own libraries that ask "is winreg / msvcrt there?" to learn whether this is Windows are loaded
    # FIRST, while the honest answer is still "no". (Once one of Mind's files has loaded a stand-in, everyone
    # gets it: the file-type lookup then believed it and looped forever, and no page of Mind ever opened.)
    for name in ("getpass", "platform", "subprocess", "urllib.request"):
        importlib.import_module(name)
    import mimetypes
    mimetypes.init()
    sys.meta_path.insert(0, StandIns())
    ctypes.windll = Nothing()
    global DESK
    if LINUX:
        sys.path.insert(0, HERE)
        import desk_linux
        if desk_linux.usable():
            # A Linux desktop that lets apps work with windows (X11): windows, keys, mouse and clipboard are real
            DESK = desk_linux
            ctypes.windll = WinDll()
    ctypes.oledll = Nothing()
    ctypes.WinDLL = lambda *args, **kwargs: Nothing()
    ctypes.WINFUNCTYPE = ctypes.CFUNCTYPE
    ctypes.WinError = lambda *args, **kwargs: OSError("not on this system")
    ctypes.get_last_error = lambda: 0
    ctypes.set_last_error = lambda value=0: 0
    ctypes.HRESULT = ctypes.c_long
    ctypes.FormatError = lambda *args: ""
    # Folders Windows names in the environment: their usual Linux / Mac places (code reads os.environ["APPDATA"]...)
    home = os.path.expanduser("~")
    for name, place in (("APPDATA", os.path.join(home, ".config")), ("LOCALAPPDATA", os.path.join(home, ".local", "share")),
                        ("USERPROFILE", home), ("TEMP", "/tmp"), ("TMP", "/tmp"), ("PROGRAMFILES", "/opt"),
                        ("PROGRAMFILES(X86)", "/opt"), ("PROGRAMDATA", "/var/lib"), ("SYSTEMROOT", "/"),
                        ("WINDIR", "/"), ("COMPUTERNAME", os.uname().nodename), ("USERNAME", os.path.basename(home))):
        os.environ.setdefault(name, place)
    if not hasattr(os, "startfile"):
        os.startfile = open_with_system  # (Windows' "open this with its usual app")
    import subprocess
    start = subprocess.Popen.__init__

    def start_here(self, *args, **kwargs):
        # Windows-only ways of starting a program don't exist here: "detached" becomes its own session,
        # "no window" needs nothing (there's no black window on Linux anyway)
        flags = kwargs.pop("creationflags", 0) or 0
        kwargs.pop("startupinfo", None)
        if flags & 0x00000008:
            kwargs.setdefault("start_new_session", True)
        return start(self, *args, **kwargs)
    subprocess.Popen.__init__ = start_here
    for name, value in (("CREATE_NO_WINDOW", 0), ("DETACHED_PROCESS", 0), ("CREATE_NEW_PROCESS_GROUP", 0),
                        ("BELOW_NORMAL_PRIORITY_CLASS", 0), ("IDLE_PRIORITY_CLASS", 0), ("SW_HIDE", 0),
                        ("STARTF_USESHOWWINDOW", 0)):
        if not hasattr(subprocess, name):
            setattr(subprocess, name, value)  # (flags only Windows has: 0 = "no special flag")


def open_with_system(path, *ignored):
    # Opens a file, folder or link with whatever the system uses for it
    import subprocess
    opener = "open" if MAC else "xdg-open"
    try:
        subprocess.Popen([opener, str(path)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError as problem:
        print(f"(Couldn't open {path}: {problem})")


def has(program):
    # Is this program installed here? ("pactl", "wmctrl", "xdotool"...)
    import shutil
    return shutil.which(program) is not None


if not WINDOWS:
    make_it_load()
