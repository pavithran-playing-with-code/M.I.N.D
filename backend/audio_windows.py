# Which apps are making sound right now (the Windows volume mixer, read with comtypes)
# Used to know when a quietly opened song has really started playing.
import ctypes
import threading
import time
from ctypes import POINTER, c_float, c_int, c_void_p, c_wchar_p, HRESULT
from ctypes.wintypes import DWORD
import comtypes
import psutil
import live_window
from comtypes import GUID, IUnknown, COMMETHOD, CLSCTX_ALL

class IAudioMeterInformation(IUnknown):
    _iid_ = GUID("{C02216F6-8C67-4B5B-9D00-D008E73E0064}")
    _methods_ = [COMMETHOD([], HRESULT, "GetPeakValue", (["out"], POINTER(c_float), "peak"))]

class ISimpleAudioVolume(IUnknown):
    _iid_ = GUID("{87CE5498-68D6-44E5-9215-6DA47EF883D8}")
    _methods_ = [COMMETHOD([], HRESULT, "SetMasterVolume", (["in"], c_float), (["in"], c_void_p)),
                 COMMETHOD([], HRESULT, "GetMasterVolume", (["out"], POINTER(c_float)))]

class IAudioSessionControl(IUnknown):
    _iid_ = GUID("{F4B1A599-7266-4319-A8C1-E70ACB11E8CD}")
    _methods_ = [COMMETHOD([], HRESULT, "GetState", (["out"], POINTER(c_int)))]

class IAudioSessionControl2(IAudioSessionControl):
    _iid_ = GUID("{bfb7ff88-7239-4fc9-8fa2-07c950be9c6d}")
    # (methods we don't use still need a place, so the order matches Windows)
    _methods_ = [COMMETHOD([], HRESULT, name) for name in (
        "GetDisplayName", "SetDisplayName", "GetIconPath", "SetIconPath", "GetGroupingParam",
        "SetGroupingParam", "RegisterAudioSessionNotification", "UnregisterAudioSessionNotification")] + [
        COMMETHOD([], HRESULT, "GetSessionIdentifier", (["out"], POINTER(c_wchar_p))),
        COMMETHOD([], HRESULT, "GetSessionInstanceIdentifier", (["out"], POINTER(c_wchar_p))),
        COMMETHOD([], HRESULT, "GetProcessId", (["out"], POINTER(DWORD)))]

class IAudioSessionEnumerator(IUnknown):
    _iid_ = GUID("{E2F5BB11-0570-40CA-ACDD-3AA01277DEE8}")
    _methods_ = [COMMETHOD([], HRESULT, "GetCount", (["out"], POINTER(c_int))),
                 COMMETHOD([], HRESULT, "GetSession", (["in"], c_int), (["out"], POINTER(POINTER(IAudioSessionControl))))]

class IAudioSessionManager2(IUnknown):
    _iid_ = GUID("{77AA99A0-1BD6-484F-8BC7-2C654C9A9B6F}")
    _methods_ = [COMMETHOD([], HRESULT, "GetAudioSessionControl"), COMMETHOD([], HRESULT, "GetSimpleAudioVolume"),
                 COMMETHOD([], HRESULT, "GetSessionEnumerator", (["out"], POINTER(POINTER(IAudioSessionEnumerator))))]

class IMMDevice(IUnknown):
    _iid_ = GUID("{D666063F-1587-4E43-81F1-B948E807363F}")
    _methods_ = [COMMETHOD([], HRESULT, "Activate", (["in"], POINTER(GUID), "iid"), (["in"], DWORD, "ctx"),
                           (["in"], c_void_p, "params"), (["out"], POINTER(POINTER(IUnknown)), "obj"))]

class IMMDeviceEnumerator(IUnknown):
    _iid_ = GUID("{A95664D2-9614-4F35-A746-DE8DB63617E6}")
    _methods_ = [COMMETHOD([], HRESULT, "EnumAudioEndpoints", (["in"], DWORD), (["in"], DWORD), (["out"], POINTER(c_void_p))),
                 COMMETHOD([], HRESULT, "GetDefaultAudioEndpoint", (["in"], DWORD, "flow"), (["in"], DWORD, "role"),
                           (["out"], POINTER(POINTER(IMMDevice)), "dev"))]

SPEAKERS = GUID("{BCDE0395-E52F-467C-8E3D-C4579291692E}")

def sessions():
    # Every app's sound session on the speakers: (session, its id, app name, making sound now?)
    comtypes.CoInitialize()
    devices = comtypes.CoCreateInstance(SPEAKERS, IMMDeviceEnumerator, CLSCTX_ALL)
    speaker = devices.GetDefaultAudioEndpoint(0, 1)  # 0 = output, 1 = multimedia
    manager = speaker.Activate(ctypes.byref(IAudioSessionManager2._iid_), CLSCTX_ALL, None).QueryInterface(IAudioSessionManager2)
    found = manager.GetSessionEnumerator()
    for i in range(found.GetCount()):
        session = found.GetSession(i)
        try:
            control = session.QueryInterface(IAudioSessionControl2)
            pid = control.GetProcessId()
            name = psutil.Process(pid).name().lower() if pid else ""
            if name == "chrome.exe" and live_window.is_ours(psutil.Process(pid).cmdline()):
                name = "mind-live"  # M.I.N.D Live's own voice (its hidden Chrome), not music
            key = control.GetSessionInstanceIdentifier()  # one app can have several sessions
        except Exception:
            continue
        sounding = session.GetState() == 1 and session.QueryInterface(IAudioMeterInformation).GetPeakValue() >= 0.005
        yield session, key, name, sounding

def mic_apps():
    # Names of apps that have the microphone open right now (not M.I.N.D itself), from the sound system
    comtypes.CoInitialize()
    devices = comtypes.CoCreateInstance(SPEAKERS, IMMDeviceEnumerator, CLSCTX_ALL)
    mic = devices.GetDefaultAudioEndpoint(1, 0)  # 1 = input, 0 = console
    manager = mic.Activate(ctypes.byref(IAudioSessionManager2._iid_), CLSCTX_ALL, None).QueryInterface(IAudioSessionManager2)
    found = manager.GetSessionEnumerator()
    names = set()
    for i in range(found.GetCount()):
        session = found.GetSession(i)
        try:
            if session.GetState() != 1:
                continue
            pid = session.QueryInterface(IAudioSessionControl2).GetProcessId()
            if not pid:
                continue
            process = psutil.Process(pid)
            name = process.name().lower()
            if name.startswith("python") or (name == "chrome.exe" and live_window.is_ours(process.cmdline())):
                continue  # (M.I.N.D's own ears and its Live window)
            names.add(name)
        except Exception:
            continue
    return names

def playing_apps():
    # Names of apps that are making sound right now, e.g. {"chrome.exe"}
    return {name for _, _, name, sounding in sessions() if sounding and name}

def chrome_playing():
    try:
        return "chrome.exe" in playing_apps()
    except Exception:
        return False

NOT_MUSIC = ("python", "mind-live", "audiodg")  # M.I.N.D's own voices, and Windows' sound engine (system sounds)

def is_music(name):
    return bool(name) and not name.startswith(NOT_MUSIC)

def music_playing():
    # Is any other app (YouTube in Chrome, Spotify...) making sound?
    try:
        return any(is_music(name) for name in playing_apps())
    except Exception:
        return False

# ---------- Turning the music down while you talk to M.I.N.D ----------
DUCK_TO = 0.25        # other apps play at 25 % of their volume while you talk
DUCK_MAX_SECONDS = 60  # safety: never stays turned down longer than this
ducked = {}           # session id -> its volume before
duck_timer = None

def duck():
    # Turns down every app that's making sound (not M.I.N.D itself), so Whisper hears you
    global duck_timer
    import settings
    if not settings.on("duck_music"):
        return
    try:
        for session, key, name, sounding in sessions():
            if sounding and key not in ducked and is_music(name):
                volume = session.QueryInterface(ISimpleAudioVolume)
                ducked[key] = volume.GetMasterVolume()
                volume.SetMasterVolume(ducked[key] * DUCK_TO, None)
    except Exception as e:
        print("Couldn't turn the music down:", e)
    if ducked and not duck_timer:
        import threading
        duck_timer = threading.Timer(DUCK_MAX_SECONDS, unduck)
        duck_timer.daemon = True
        duck_timer.start()

def unduck():
    # Puts the music back to how loud it was (Windows remembers app volumes, so this must always run)
    global duck_timer
    if duck_timer:
        duck_timer.cancel()
        duck_timer = None
    if not ducked:
        return
    try:
        for session, key, name, sounding in sessions():
            if key in ducked:
                session.QueryInterface(ISimpleAudioVolume).SetMasterVolume(ducked[key], None)
    except Exception as e:
        print("Couldn't turn the music back up:", e)
    ducked.clear()

# ---------- The laptop's main volume (the speaker icon's slider) ----------
class IAudioEndpointVolume(IUnknown):
    _iid_ = GUID("{5CDF2C82-841E-4546-9722-0CF74078229A}")
    _methods_ = [COMMETHOD([], HRESULT, name) for name in (
        "RegisterControlChangeNotify", "UnregisterControlChangeNotify", "GetChannelCount", "SetMasterVolumeLevel")] + [
        COMMETHOD([], HRESULT, "SetMasterVolumeLevelScalar", (["in"], c_float), (["in"], c_void_p)),
        COMMETHOD([], HRESULT, "GetMasterVolumeLevel", (["out"], POINTER(c_float))),
        COMMETHOD([], HRESULT, "GetMasterVolumeLevelScalar", (["out"], POINTER(c_float))),
        COMMETHOD([], HRESULT, "SetChannelVolumeLevel"), COMMETHOD([], HRESULT, "SetChannelVolumeLevelScalar"),
        COMMETHOD([], HRESULT, "GetChannelVolumeLevel"), COMMETHOD([], HRESULT, "GetChannelVolumeLevelScalar"),
        COMMETHOD([], HRESULT, "SetMute", (["in"], c_int), (["in"], c_void_p)),
        COMMETHOD([], HRESULT, "GetMute", (["out"], POINTER(c_int)))]

def endpoint():
    comtypes.CoInitialize()
    devices = comtypes.CoCreateInstance(SPEAKERS, IMMDeviceEnumerator, CLSCTX_ALL)
    speaker = devices.GetDefaultAudioEndpoint(0, 1)  # (render, multimedia)
    return speaker.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None).QueryInterface(IAudioEndpointVolume)

def get_volume():
    # (percent 0-100, muted?)
    volume = endpoint()
    return round(volume.GetMasterVolumeLevelScalar() * 100), bool(volume.GetMute())

def set_volume(percent=None, mute=None):
    volume = endpoint()
    if percent is not None:
        volume.SetMasterVolumeLevelScalar(max(0.0, min(1.0, percent / 100)), None)
        if percent > 0 and volume.GetMute():
            volume.SetMute(0, None)  # (moving the slider up unmutes, like Windows does)
    if mute is not None:
        volume.SetMute(1 if mute else 0, None)

def peak_meter():
    # The laptop's whole output level right now (0-1): what the speakers are playing, all apps together.
    # Keep the returned object and call .GetPeakValue() on it (same thread).
    comtypes.CoInitialize()
    devices = comtypes.CoCreateInstance(SPEAKERS, IMMDeviceEnumerator, CLSCTX_ALL)
    speaker = devices.GetDefaultAudioEndpoint(0, 1)
    return speaker.Activate(IAudioMeterInformation._iid_, CLSCTX_ALL, None).QueryInterface(IAudioMeterInformation)

APP_NAMES = {"chrome": "Chrome", "msedge": "Edge", "firefox": "Firefox", "spotify": "Spotify", "vlc": "VLC",
             "whatsapp": "WhatsApp", "whatsapp.root": "WhatsApp", "zoom": "Zoom", "ms-teams": "Teams",
             "code": "VS Code", "brave": "Brave", "wmplayer": "Media Player", "microsoft.media.player": "Media Player",
             "discord": "Discord", "telegram": "Telegram"}
NOT_AN_APP = ("mind-live", "audiodg", "")  # M.I.N.D's own voice (it has its own slider) and Windows' sound engine

def app_volumes(keep=()):
    # Every app with sound open right now, like the phone's separate volume sliders:
    # [(process name, name to show, volume 0-100, making sound now?)], loudest-in-use first, at most 4.
    # keep: process names that stay listed even when they went quiet (so a row doesn't vanish while you look).
    import os
    apps = {}
    try:
        for session, key, name, sounding in sessions():
            if name.removesuffix(".exe") in NOT_AN_APP:
                continue
            if name.startswith("python") and session.QueryInterface(IAudioSessionControl2).GetProcessId() == os.getpid():
                continue  # (M.I.N.D's backup voice)
            if not (sounding or session.GetState() == 1 or name in keep):  # 1 = its sound is open
                continue
            level = round(session.QueryInterface(ISimpleAudioVolume).GetMasterVolume() * 100)
            was = apps.get(name)
            apps[name] = (max(level, was[0]) if was else level, sounding or bool(was and was[1]))
    except Exception as e:
        print("Couldn't read the apps' volumes:", str(e)[:100])
    found = [(name, shown_name(name), level, sounding) for name, (level, sounding) in apps.items()]
    found.sort(key=lambda a: (not a[3], a[1].lower()))
    return found[:4]

def shown_name(name):
    # "chrome.exe" -> "Chrome": the name to put on the row
    plain = str(name).removesuffix(".exe")
    return APP_NAMES.get(plain, plain[:1].upper() + plain[1:])

def set_app_volume(name, percent):
    # One app's own volume (all its sound sessions), nothing else changes. Returns how many were set.
    share, done = max(0.0, min(1.0, percent / 100)), 0
    try:
        for session, key, app, sounding in sessions():
            if app == name:
                session.QueryInterface(ISimpleAudioVolume).SetMasterVolume(share, None)
                ducked.pop(key, None)  # (you set it yourself: the "music back up" step must not undo it)
                done += 1
    except Exception as e:
        print("Couldn't set that app's volume:", str(e)[:100])
    return done

def set_voice_volume(percent):
    # How loud M.I.N.D's OWN voice is (its Live voice plays through its hidden Chrome, the backup voice through
    # M.I.N.D's own program), as a share of the laptop's volume. Music and everything else stay as they are.
    # Returns how many of its sound sessions were set (0 = it hasn't made a sound yet).
    import os
    share, done = max(0.0, min(1.0, percent / 100)), 0
    try:
        for session, key, name, sounding in sessions():
            mine = name == "mind-live"
            if not mine and name.startswith("python"):
                mine = session.QueryInterface(IAudioSessionControl2).GetProcessId() == os.getpid()
            if mine:
                session.QueryInterface(ISimpleAudioVolume).SetMasterVolume(share, None)
                done += 1
    except Exception as e:
        print("Couldn't set Mind's voice volume:", e)
    return done

def keep_voice_volume():
    # The chosen level is put on Mind's own sound again every 1.5 s (looking costs ~0.01 s): a sound session only
    # exists once that program has made a sound, the Live browser can be reopened, and the system remembers an
    # old level for a session that comes back.
    import time
    from memory import profile
    while True:
        try:
            set_voice_volume(int(profile.get("voice_volume", 100)))
        except Exception as e:
            print("Mind's voice volume keeper:", e)
        time.sleep(1.5)

# ---------- Play / pause ONE app (Windows' own media controls, the same ones the keyboard's play key uses) ----------
# Windows keeps a "media session" per app that is playing something (a YouTube tab, Spotify, VLC). Each one can be
# told to play or pause on its own, so the reactor's hover card gets a button per app instead of one global key.
MEDIA_APPS = ("chrome", "msedge", "firefox", "brave", "opera", "spotify", "vlc", "itunes",
              "groove", "musicbee", "foobar", "winamp", "potplayer", "mpc", "whatsapp", "telegram")

def media_process(app_id):
    # Windows names a session by the app, e.g. "Chrome.UserData.Profile45" or "Spotify.exe": work out the program.
    plain = "".join(c for c in str(app_id).lower() if c.isalnum())
    for known in MEDIA_APPS:
        if known in plain:
            return known + ".exe"
    name = str(app_id).lower().rsplit("\\", 1)[-1]
    return name if name.endswith(".exe") else ""

MEDIA_WAIT = 1.5     # seconds to wait for Windows to say what is playing
MEDIA_REST = 600     # if it never answers, stop asking for this long
media_rest = {"until": 0.0}

def windows_sessions(wait=MEDIA_WAIT):
    # Windows' own "what is playing" service sometimes NEVER answers (seen 2026-12-21: request_async
    # hung for good, and with it the reactor's whole control thread, so volume and brightness went dead).
    # So it is asked in a side thread we can simply walk away from, and then left alone for a while.
    import asyncio
    answer = {}

    def ask_windows():
        try:
            from winrt.windows.media.control import GlobalSystemMediaTransportControlsSessionManager as Manager

            async def ask():
                manager = await Manager.request_async()
                return list(manager.get_sessions())
            answer["sessions"] = asyncio.run(ask())
        except Exception as e:
            answer["error"] = str(e)[:100]
    thread = threading.Thread(target=ask_windows, daemon=True)
    thread.start()
    thread.join(wait)
    if "sessions" in answer:
        media_rest["until"] = 0.0
        return answer["sessions"]
    if "error" in answer:
        raise RuntimeError(answer["error"])
    media_rest["until"] = time.time() + MEDIA_REST
    print("Windows didn't say what's playing; leaving the play buttons for a few minutes.")
    return []

def media_sessions(force=False):
    # [(process name, session, playing?)] for every app Windows knows is playing or paused something
    if not force and time.time() < media_rest["until"]:
        return []
    found = []
    for session in windows_sessions(3.0 if force else MEDIA_WAIT):
        name = media_process(session.source_app_user_model_id)
        if name:
            found.append((name, session, int(session.get_playback_info().playback_status) == 4))  # 4 = playing
    return found

def media_state():
    # {process name: "playing" / "paused"} - which app rows get a play/pause button
    try:
        state = {}
        for name, _session, playing in media_sessions():
            if playing or name not in state:
                state[name] = "playing" if playing else "paused"
        return state
    except Exception as e:
        print("Couldn't read what's playing:", str(e)[:100])
        return {}

def play_pause_app(name):
    # Play / pause just that app. A playing one is paused first (that is what you mean when you press it).
    import asyncio
    try:
        # (force: you just pressed the button, so it is worth waiting a little longer for Windows)
        mine = [(session, playing) for process, session, playing in media_sessions(force=True) if process == name]
        if not mine:
            return False
        session, playing = next((m for m in mine if m[1]), mine[0])
        done = []
        pressing = threading.Thread(target=lambda: done.append(asyncio.run(_toggle(session))), daemon=True)
        pressing.start()
        pressing.join(3.0)
        return bool(done)
    except Exception as e:
        print("Couldn't play/pause", name + ":", str(e)[:100])
        return False

async def _toggle(session):
    await session.try_toggle_play_pause_async()
