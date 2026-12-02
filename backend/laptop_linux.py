# The laptop itself, on Linux: screen brightness, sleep / shut down / restart, dark mode, the Settings pages,
# connecting a Bluetooth device and reading Bluetooth batteries. The same jobs laptop.py, brightness.py and
# bluetooth.py do on Windows, done with the tools a Linux desktop already has (made for Ubuntu / GNOME first;
# a missing tool gives a plain "can't do that here", never a crash).
import re
import shutil
import subprocess
import threading


def run(*words, wait=8):
    try:
        done = subprocess.run(list(words), capture_output=True, text=True, timeout=wait)
        return done.stdout + done.stderr
    except (OSError, subprocess.SubprocessError):
        return ""


def has(tool):
    return shutil.which(tool) is not None


# ---------- Screen brightness ----------
GNOME_POWER = ("gdbus", "call", "--session", "--dest", "org.gnome.SettingsDaemon.Power",
               "--object-path", "/org/gnome/SettingsDaemon/Power", "--method")
SCREEN = "org.gnome.SettingsDaemon.Power.Screen"


def brightness_get():
    # 0-100, or None when this screen can't change brightness (a desktop PC's monitor, a virtual machine)
    if has("gdbus"):  # GNOME's own slider (works on X11 and Wayland)
        said = re.search(r"int32 (-?\d+)", run(*GNOME_POWER, "org.freedesktop.DBus.Properties.Get", SCREEN, "Brightness"))
        if said and int(said.group(1)) >= 0:
            return int(said.group(1))
    if has("brightnessctl"):
        now, most = run("brightnessctl", "get").strip(), run("brightnessctl", "max").strip()
        if now.isdigit() and most.isdigit() and int(most):
            return round(int(now) * 100 / int(most))
    return None


def brightness_set(percent):
    percent = max(0, min(100, int(percent)))
    if brightness_get() is None:
        return False
    if has("gdbus") and "Error" not in run(*GNOME_POWER, "org.freedesktop.DBus.Properties.Set", SCREEN, "Brightness",
                                           f"<int32 {percent}>"):
        return True
    return has("brightnessctl") and bool(run("brightnessctl", "set", f"{percent}%"))


# ---------- Sleep / shut down / restart ----------
waiting = {"timer": None}


def sleep_now():
    run("systemctl", "suspend")


def power_later(action, seconds):
    # Mind's own countdown (so "Mind, cancel that" can stop it), then the system's own command
    cancel_power()
    job = threading.Timer(seconds, lambda: run("systemctl", "poweroff" if action == "shutdown" else "reboot"))
    job.daemon = True
    job.start()
    waiting["timer"] = job


def cancel_power():
    if waiting["timer"]:
        waiting["timer"].cancel()
        waiting["timer"] = None
        return True
    return False


def screen_off():
    if has("xset") and "unable" not in run("xset", "dpms", "force", "off"):
        return True
    return "rror" not in run("busctl", "--user", "set-property", "org.gnome.Mutter.DisplayConfig",
                             "/org/gnome/Mutter/DisplayConfig", "org.gnome.Mutter.DisplayConfig", "PowerSaveMode", "i", "1")


# ---------- Dark / light mode ----------
def colour_mode(dark):
    if not has("gsettings"):
        return "Can't change dark / light mode on this desktop (no gsettings)."
    run("gsettings", "set", "org.gnome.desktop.interface", "color-scheme", "prefer-dark" if dark else "default")
    # (older apps follow the theme's name: Ubuntu's is Yaru / Yaru-dark)
    theme = run("gsettings", "get", "org.gnome.desktop.interface", "gtk-theme").strip().strip("'")
    if theme:
        plain = re.sub(r"-dark$", "", theme)
        run("gsettings", "set", "org.gnome.desktop.interface", "gtk-theme", plain + "-dark" if dark else plain)
    return f"The desktop is in {'dark' if dark else 'light'} mode now."


# ---------- Settings pages ----------
# Windows' page names (laptop.PAGES) -> the panel of GNOME's Settings app
PANELS = {"bluetooth": "bluetooth", "network-wifi": "wifi", "network-airplanemode": "wifi", "network-mobilehotspot": "wifi",
          "network-vpn": "network", "network-status": "network", "nightlight": "display", "batterysaver": "power",
          "windowsupdate": "", "storagesense": "", "notifications": "notifications", "sound": "sound",
          "display": "display", "personalization-background": "background", "personalization": "background",
          "lockscreen": "privacy", "defaultapps": "default-apps", "startupapps": "applications",
          "appsfeatures": "applications", "signinoptions": "users", "dateandtime": "datetime",
          "regionlanguage": "region", "mousetouchpad": "mouse", "printers": "printers", "privacy": "privacy",
          "about": "info-overview"}


def settings_page(page, name):
    if page == "windowsupdate" and has("update-manager"):
        subprocess.Popen(["update-manager"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        return "Opened the Software Updater."
    if not has("gnome-control-center"):
        return "Can't open the Settings app on this desktop (only GNOME's is known so far)."
    panel = PANELS.get(page, "")
    subprocess.Popen(["gnome-control-center"] + ([panel] if panel else []), stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, start_new_session=True)
    return f"Opened Settings{' on ' + name if panel else ''}. Say that in a few words."


# ---------- Bluetooth ----------
def bluetooth_devices():
    # [(name, address)] of the paired devices
    said = run("bluetoothctl", "devices", "Paired") or ""
    if "Device" not in said:
        said = run("bluetoothctl", "paired-devices") or run("bluetoothctl", "devices")  # (older versions)
    return [(m.group(2).strip(), m.group(1)) for m in re.finditer(r"Device ([0-9A-F:]{17}) (.+)", said)]


def bluetooth(name, their_words, connect=True):
    import difflib
    if not has("bluetoothctl"):
        return "Bluetooth can't be used from here (bluetoothctl isn't installed)."
    devices = bluetooth_devices()
    if not devices:
        return "No paired Bluetooth devices found (is Bluetooth on?). Pair it once in Settings first."

    def squash(text):
        return re.sub(r"[^a-z0-9]", "", str(text).lower())
    asked = squash(name)
    match = [d for d in devices if asked and (asked in squash(d[0]) or squash(d[0]) in asked)]
    if not match and asked:
        close = difflib.get_close_matches(asked, [squash(d[0]) for d in devices], n=1, cutoff=0.7)
        match = [d for d in devices if close and squash(d[0]) == close[0]]
    if not match:  # (no name passed: a device named in their own words)
        match = [d for d in devices if len(squash(d[0])) >= 3 and squash(d[0]) in squash(their_words)]
    if len(match) != 1:
        return ("Which one? Paired devices: " + ", ".join(d[0] for d in devices) + ". Nothing was "
                + ("connected." if connect else "disconnected."))
    device, address = match[0]
    said = run("bluetoothctl", "connect" if connect else "disconnect", address, wait=20)
    if re.search(r"successful", said, re.I):
        return f"{device} is {'connected' if connect else 'disconnected'}."
    why = re.search(r"Failed to \w+: (.+)", said)
    return (f"Couldn't {'connect' if connect else 'disconnect'} {device}"
            + (f" ({why.group(1).strip()[:60]})" if why else "") + ". Is it switched on and nearby?")


def bluetooth_batteries():
    # {device name: percent} for connected Bluetooth devices that tell the laptop their battery (via upower)
    found = {}
    for block in run("upower", "-d").split("Device: ")[1:]:
        if "bluez" not in block.lower() and "bluetooth" not in block.lower():
            continue
        name = re.search(r"model:\s+(.+)", block)
        level = re.search(r"percentage:\s+(\d+)%", block)
        if name and level:
            found[name.group(1).strip()] = int(level.group(1))
    return found


# ---------- Music keys: play / pause / next / previous / stop ----------
# Linux players (Chrome, Spotify, VLC...) all answer the same remote control, called MPRIS. Talking to it
# directly works on every desktop (Wayland too) and doesn't depend on which window is in front.
MEDIA = {0xB3: "PlayPause", 0xB0: "Next", 0xB1: "Previous", 0xB2: "Stop"}  # Windows' media key numbers


def players():
    said = run("gdbus", "call", "--session", "--dest", "org.freedesktop.DBus", "--object-path",
               "/org/freedesktop/DBus", "--method", "org.freedesktop.DBus.ListNames")
    return re.findall(r"'(org\.mpris\.MediaPlayer2\.[^']+)'", said)


def player_state(name):
    said = run("gdbus", "call", "--session", "--dest", name, "--object-path", "/org/mpris/MediaPlayer2", "--method",
               "org.freedesktop.DBus.Properties.Get", "org.mpris.MediaPlayer2.Player", "PlaybackStatus")
    found = re.search(r"'(Playing|Paused|Stopped)'", said)
    return found.group(1) if found else ""


def media_key(code):
    # True if a player took it
    action = MEDIA.get(code)
    found = players()
    if not action or not found:
        return False
    states = {name: player_state(name) for name in found}
    playing = [n for n in found if states[n] == "Playing"]
    paused = [n for n in found if states[n] == "Paused"]
    # Something playing: that one. Nothing playing: the paused one carries on.
    # ("PlayPause" itself did nothing in Chrome on the test desktop, so it's said plainly: Pause, or Play.)
    if action == "PlayPause":
        action = "Pause" if playing else "Play"
    for name in (playing or paused[-1:] or found[-1:]):
        run("gdbus", "call", "--session", "--dest", name, "--object-path", "/org/mpris/MediaPlayer2", "--method",
            "org.mpris.MediaPlayer2.Player." + action)
    return True
