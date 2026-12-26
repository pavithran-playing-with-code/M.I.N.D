# M.I.N.D on your phone: see one laptop window live, tap/scroll/type in it, and talk to M.I.N.D.
# It's its own small web server on 127.0.0.1:8765 (never on your Wi-Fi). Tailscale Funnel (free) gives it a public
# https address, so the phone needs no VPN: tailscale funnel --bg --https=8443 http://127.0.0.1:8765
# Only a paired phone can use it: the first time, the phone asks for a 6-digit code that the laptop shows.
# It can be public (Tailscale Funnel: no VPN on the phone), so three locks: pairing is closed unless you open it
# on the laptop (10 minutes; 5 wrong codes close it), the phone keeps a long secret key, and each time the app
# opens, your fingerprint (a passkey, checked here) gives it a 12-hour pass. The key alone isn't enough.
import everywhere
import asyncio
import ctypes
import hashlib
import hmac
import io
import json
import os
import re
import secrets
import struct
import threading
import time
import wave
import webauthn
from webauthn.helpers import structs as passkey_parts

import psutil
import win32con
import win32gui
from concurrent.futures import ThreadPoolExecutor
from fastapi import FastAPI, Header, HTTPException, Request, WebSocket
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel

import state
from memory import BASE_DIR

PORT = 8765
PAGE = os.path.join(BASE_DIR, "phone.html")
DEVICES = os.path.join(BASE_DIR, "phone_devices.json")  # paired phones (only a hash of each key; git-ignored)
ICONS = os.path.join(BASE_DIR, "icons")  # M.I.N.D's icon in every size (icons.py draws them)
CODE_MINUTES = 5
CODE_TRIES = 5
PASSKEYS = os.path.join(BASE_DIR, "phone_passkeys.json")  # each phone's fingerprint passkey (public half only)
SESSIONS = os.path.join(BASE_DIR, "phone_sessions.json")  # 12-hour passes given after a fingerprint (hashed)
PASS_HOURS = 12
WRONG_LIMIT = 5  # wrong pairing codes in an hour before pairing closes again

app = FastAPI()
user32 = ctypes.windll.user32

# ---------- Pairing: a code on the laptop, a long secret key on the phone ----------
pairing = {"code": "", "qr": "", "until": 0.0, "tries": 0}  # code = 6 digits to type, qr = the secret in the QR code

def load_devices():
    try:
        with open(DEVICES, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}

def save_devices(devices):
    with open(DEVICES, "w", encoding="utf-8") as f:
        json.dump(devices, f, indent=1)

def hashed(key):
    return hashlib.sha256(key.encode()).hexdigest()

def allowed(key):
    if not key:
        return False
    wanted = hashed(key)
    return any(hmac.compare_digest(wanted, known) for known in load_devices())

def read_json(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}

def write_json(path, data):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=1)

def fingerprint_needed():
    import settings
    return settings.on("phone_fingerprint")

def session_device(token):
    # The phone a 12-hour pass belongs to (None if it isn't one, or it ran out)
    if not token:
        return None
    found = read_json(SESSIONS).get(hashed(token))
    if found and found["until"] > time.time() and found["device"] in load_devices():
        return found["device"]
    return None

def old_pass(token):
    # A pass that ran out (12 hours): the app asks for the fingerprint again, it doesn't forget the pairing
    found = read_json(SESSIONS).get(hashed(token)) if token else None
    return bool(found) and found["device"] in load_devices()

def may_use(key):
    # A fingerprint pass, or the phone's own key when fingerprints are switched off
    return bool(session_device(key)) or (allowed(key) and not fingerprint_needed())

def who(key):
    # Which paired phone this is (its saved id), from a pass or its own key
    return session_device(key) or hashed(key)

def why_not(key):
    # Why a live connection is refused. A pass that ran out is "Locked" (fingerprint again), NOT "Not paired":
    # that wrong answer made the phone app delete its own pairing.
    return "Locked" if allowed(key) or old_pass(key) else "Not paired"

def check(key):
    # Every request: a fingerprint pass (or, with fingerprints switched off, the phone's own key)
    if may_use(key):
        stay_awake()
        return
    if why_not(key) == "Locked":
        raise HTTPException(423, "Locked")  # a paired phone without a pass: the app asks for the fingerprint
    raise HTTPException(401, "Not paired")

def stay_awake():
    # While the phone is using it, the laptop doesn't fall asleep on its own (closing the lid still sleeps it)
    ctypes.windll.kernel32.SetThreadExecutionState(0x00000001 | 0x00000002)  # "in use" (system + display), once per request

class Code(BaseModel):
    code: str = ""
    name: str = "Phone"
    app: bool = False   # paired from inside the M.I.N.D app, not a browser

CLOSED = ("Pairing is closed. On the laptop say: Mind, let a new phone pair (or Control Center, "
          "Things it tells me, Let a new phone pair). Then try again.")

def pairing_open():
    from memory import profile
    return bool(profile.get("phone_pairing")) and time.time() < profile.get("phone_pairing_until", 0)

def close_pairing(why=""):
    import settings
    settings.change("phone_pairing", False)
    pairing.update(code="", qr="", until=0.0)
    if why:
        print(f"(Phone pairing closed: {why})")
        state.add_message("mind", f"Phone pairing closed: {why}")
        notify(f"Someone typed wrong pairing codes for M.I.N.D, so pairing is closed again. {why}", "🔒 M.I.N.D security", always=True)

@app.post("/phone/api/pair_start")
def pair_start():
    # The phone asks to pair: a new code shows on the laptop (HUD chat, floating reactor, log).
    # Only while pairing is open (you opened it on the laptop): strangers can't even make a code appear.
    if not pairing_open():
        raise HTTPException(403, CLOSED)
    if time.time() > pairing["until"]:
        pairing.update(code=f"{secrets.randbelow(1000000):06d}", qr="", until=time.time() + CODE_MINUTES * 60, tries=0)
        line = f"Phone pairing code: {pairing['code']} (type it on your phone; it works for {CODE_MINUTES} minutes)."
        print(line)
        state.add_message("mind", line)
    return {"ok": True, "minutes": CODE_MINUTES}

@app.post("/phone/api/pair")
def pair(given: Code):
    if not pairing_open():
        raise HTTPException(403, CLOSED)
    if time.time() > pairing["until"] or pairing["tries"] >= CODE_TRIES:
        raise HTTPException(403, "The code ran out. Ask for a new one.")
    pairing["tries"] += 1
    typed = given.code.strip().encode()
    by_qr = bool(pairing["qr"]) and hmac.compare_digest(typed, pairing["qr"].encode())
    if not by_qr and not (pairing["code"] and hmac.compare_digest(typed, pairing["code"].encode())):
        pairing["wrong"] = [t for t in pairing.get("wrong", []) if t > time.time() - 3600] + [time.time()]
        if len(pairing["wrong"]) >= WRONG_LIMIT:
            pairing["wrong"] = []
            close_pairing(f"{WRONG_LIMIT} wrong codes.")
            raise HTTPException(403, CLOSED)
        raise HTTPException(403, f"Wrong code ({CODE_TRIES - pairing['tries']} tries left).")
    if by_qr:
        # The camera may have opened its own little browser, while the M.I.N.D app on the home screen keeps its
        # own storage and still isn't paired: the 6 digits on the HUD stay good (once) for the app itself
        pairing["qr"] = ""
    else:
        close_pairing()  # one phone per opening
    key = secrets.token_urlsafe(32)
    devices = load_devices()
    devices[hashed(key)] = {"name": given.name[:40], "added": time.strftime("%Y-%m-%d %H:%M"),
                            "app": bool(given.app)}
    save_devices(devices)
    print(f"(Phone paired: {given.name[:40]})")
    state.add_message("mind", "Your phone is paired now.")
    import phone_setup
    phone_setup.paired(by_qr)  # (the QR on the HUD becomes "phone paired")
    return {"key": key}

# ---------- Fingerprint (a passkey): each time the app opens ----------
# The phone's fingerprint sensor signs a fresh challenge with a key that never leaves the phone; the laptop
# checks the signature with the public half it saved the first time. Then the app gets a 12-hour pass.
challenges = {}  # device -> (challenge, until)

class Passkey(BaseModel):
    credential: dict = {}

def where_from(request):
    # The address the phone opened (https://...ts.net:8443): passkeys are tied to it. Only a Tailscale
    # address (or this laptop itself, for tests) is accepted.
    origin = request.headers.get("origin", "")
    host = origin.split("://", 1)[-1].split(":")[0]
    if not ((origin.startswith("https://") and host.endswith(".ts.net")) or host in ("localhost", "127.0.0.1")):
        raise HTTPException(403, "Unknown address")
    return origin, host

def device_of(key):
    if not allowed(key):
        raise HTTPException(401, "Not paired")
    return hashed(key)

@app.post("/phone/api/passkey_start")
def passkey_start(request: Request, x_mind_key: str = Header("")):
    # login (it has a fingerprint passkey) or register (the first time)
    device = device_of(x_mind_key)
    origin, host = where_from(request)
    saved = read_json(PASSKEYS).get(device)
    if saved:
        options = webauthn.generate_authentication_options(
            rp_id=host, user_verification=passkey_parts.UserVerificationRequirement.REQUIRED,
            allow_credentials=[passkey_parts.PublicKeyCredentialDescriptor(id=webauthn.base64url_to_bytes(saved["id"]))])
    else:
        options = webauthn.generate_registration_options(
            rp_id=host, rp_name="M.I.N.D", user_name="M.I.N.D " + load_devices()[device].get("name", "Phone"),
            user_id=device[:32].encode(),
            authenticator_selection=passkey_parts.AuthenticatorSelectionCriteria(
                authenticator_attachment=passkey_parts.AuthenticatorAttachment.PLATFORM,
                resident_key=passkey_parts.ResidentKeyRequirement.DISCOURAGED,
                user_verification=passkey_parts.UserVerificationRequirement.REQUIRED))
    challenges[device] = (options.challenge, time.time() + 120)
    return {"mode": "login" if saved else "register", "options": json.loads(webauthn.options_to_json(options))}

@app.post("/phone/api/passkey_finish")
def passkey_finish(given: Passkey, request: Request, x_mind_key: str = Header("")):
    device = device_of(x_mind_key)
    origin, host = where_from(request)
    challenge, until = challenges.pop(device, (b"", 0))
    if time.time() > until:
        raise HTTPException(403, "Took too long, try again.")
    passkeys = read_json(PASSKEYS)
    try:
        if device in passkeys:
            done = webauthn.verify_authentication_response(
                credential=given.credential, expected_challenge=challenge, expected_rp_id=host, expected_origin=origin,
                credential_public_key=webauthn.base64url_to_bytes(passkeys[device]["public"]),
                credential_current_sign_count=passkeys[device]["count"], require_user_verification=True)
            passkeys[device]["count"] = done.new_sign_count
        else:
            done = webauthn.verify_registration_response(
                credential=given.credential, expected_challenge=challenge, expected_rp_id=host, expected_origin=origin,
                require_user_verification=True)
            passkeys[device] = {"id": webauthn.helpers.bytes_to_base64url(done.credential_id),
                                "public": webauthn.helpers.bytes_to_base64url(done.credential_public_key),
                                "count": done.sign_count, "added": time.strftime("%Y-%m-%d %H:%M")}
            print("(Phone fingerprint set up)")
    except Exception as e:
        print("(Phone fingerprint refused:", str(e)[:120] + ")")
        raise HTTPException(403, "Fingerprint not accepted.")
    write_json(PASSKEYS, passkeys)
    return {"pass": give_pass(device), "hours": PASS_HOURS}

def give_pass(device):
    # A 12-hour pass for this phone (passes that ran out are cleared)
    token = secrets.token_urlsafe(32)
    sessions = {k: v for k, v in read_json(SESSIONS).items() if v["until"] > time.time() - 30 * 86400}  # (old ones: a month)
    sessions[hashed(token)] = {"device": device, "until": time.time() + PASS_HOURS * 3600}
    write_json(SESSIONS, sessions)
    return token

def paired_app(key):
    # Was this key given to the M.I.N.D app itself, rather than to a browser?
    if not key:
        return False
    known = load_devices().get(hashed(key))
    return bool(known and known.get("app"))

@app.post("/phone/api/app_pass")
def app_pass(x_mind_key: str = Header("")):
    # Android's WebView cannot do web fingerprints (passkeys) at all - the page shows
    # "error connecting to the web authentication service". So the M.I.N.D app asks for the fingerprint
    # ITSELF, with Android's own box, and then swaps its key for the same 12-hour pass.
    # Only a key that was paired FROM the app counts. A browser has a different key, which is not one
    # of these, so the browser still has to do the passkey: this opens nothing up for browsers.
    if not paired_app(x_mind_key):
        raise HTTPException(401, "Not paired")
    return {"pass": give_pass(hashed(x_mind_key)), "hours": PASS_HOURS}

def forget_phone(device):
    # Unpairing: its passkey and passes go too
    passkeys = read_json(PASSKEYS)
    passkeys.pop(device, None)
    write_json(PASSKEYS, passkeys)
    write_json(SESSIONS, {k: v for k, v in read_json(SESSIONS).items() if v["device"] != device})

# ---------- The page ----------
page_opens = []  # (when the page was opened lately)

@app.get("/phone")
@app.get("/phone/")
def page(request: Request):
    # A phone stuck reloading itself over and over: answer "too many" (the page still comes along). Its helper then
    # keeps quiet, the reloading stops, and the app gets the moment of rest it needs to update itself.
    status = 200
    if request.headers.get("sec-fetch-mode") == "navigate":
        now = time.time()
        page_opens[:] = [t for t in page_opens if now - t < 25] + [now]
        if len(page_opens) > 3:
            status = 429
    # The page is 158 KB and it was marked "no-store", so EVERY open and every switch back to the app
    # downloaded all of it again through Tailscale's relay in Paris (he, 2026-12-26: "very very fucking
    # slow... after loading it's loading again"). Now it carries a tag: the phone still asks every time,
    # but when nothing changed the answer is an empty 304 instead of 158 KB.
    stamp = os.stat(PAGE)
    tag = '"%x-%x"' % (int(stamp.st_mtime), stamp.st_size)
    fresh = {"Cache-Control": "no-cache", "ETag": tag}
    if status == 200 and request.headers.get("if-none-match") == tag:
        return Response(status_code=304, headers=fresh)
    return FileResponse(PAGE, status_code=status, headers=fresh)

SERVICE_WORKER = """
// Keeps a copy of the phone page, so it still opens (and says the laptop can't be reached) when the laptop is off
const COPY = 'mind-phone-3'  // (a new name wipes the old copies)
self.addEventListener('install', (e) => { self.skipWaiting(); e.waitUntil(caches.open(COPY).then((c) => c.addAll(['/phone']))) })
self.addEventListener('activate', (e) => e.waitUntil(caches.keys().then((all) => Promise.all(all.filter((k) => k !== COPY).map((k) => caches.delete(k)))).then(() => self.clients.claim())))
// A notification from the laptop (alerts, reminders, "Claude is done", things M.I.N.D sends you)
self.addEventListener('push', (e) => {
  let note = { title: 'M.I.N.D', body: '' }
  try { note = e.data.json() } catch (err) { note.body = e.data ? e.data.text() : '' }
  const shown = self.registration.showNotification(note.title || 'M.I.N.D', { body: note.body, icon: '/phone/icon-v2.png', badge: '/phone/icon-v2.png', tag: 'mind-' + Date.now(), vibrate: [200, 100, 200], timestamp: Date.now() })
  // Tells the laptop it arrived (after showing it, never before), so its log has the REAL time each one took
  const seen = note.id ? fetch('/phone/api/push_seen', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ id: note.id }) }).catch(() => {}) : null
  e.waitUntil(Promise.all([shown, seen]))
})
self.addEventListener('notificationclick', (e) => {
  e.notification.close()
  e.waitUntil(self.clients.matchAll({ type: 'window' }).then((open) => open.length ? (open[0].postMessage('mindNotices'), open[0].focus()) : self.clients.openWindow('/phone?notices=1')))
})
self.addEventListener('fetch', (e) => {
  const url = new URL(e.request.url)
  if (e.request.method === 'POST' && url.pathname === '/phone/share') {
    // Shared from another app: keep it on the phone, then open M.I.N.D, which asks what to do with it
    e.respondWith((async () => {
      const form = await e.request.formData()
      const box = await caches.open('mind-shared')
      for (const old of await box.keys()) await box.delete(old)
      const words = { title: form.get('title') || '', text: form.get('text') || '', url: form.get('url') || '', files: [] }
      let n = 0
      for (const file of form.getAll('files')) {
        if (!file || !file.name) continue
        await box.put('/phone/shared/' + n, new Response(file, { headers: { 'X-Name': encodeURIComponent(file.name) } }))
        words.files.push(file.name); n++
      }
      await box.put('/phone/shared/words', new Response(JSON.stringify(words)))
      return Response.redirect('/phone?shared=1', 303)
    })())
    return
  }
  if (e.request.method !== 'GET' || url.pathname.startsWith('/phone/api/')) return  // (live data is never kept)
  if (url.pathname.includes('icon') || url.pathname.endsWith('manifest.json')) return  // (icons always fresh from the laptop)
  // The copy on the phone answers at once (the app opens instantly); a fresh one is fetched in the background
  // for next time. With no copy yet, it waits for the laptop.
  // If the laptop has a NEWER page than the copy, the app is told, and it updates itself (no reinstall).
  // The page has ONE copy, whatever comes after the ? in its address. (Two copies, /phone and /phone?shared=1, once
  // got mixed up: the old one was always shown, always "out of date", and the app reloaded itself forever.)
  const page = url.pathname === '/phone', name = page ? '/phone' : e.request
  const fresh = fetch(e.request).then(async (res) => {
    if (res.ok) {
      const copy = res.clone()
      const box = await caches.open(COPY)
      const old = page ? await box.match(name) : null
      const changed = old && (await old.text()) !== (await res.clone().text())
      await box.put(name, copy)
      if (changed) for (const c of await self.clients.matchAll({ type: 'window' })) c.postMessage({ mindUpdated: true })
    }
    return res
  })
  e.waitUntil(fresh.catch(() => {}))
  e.respondWith(caches.open(COPY).then((box) => box.match(name).then((hit) => hit || fresh.catch(() => box.match('/phone')))))
})
"""

@app.get("/phone/sw.js")
def service_worker():
    return Response(SERVICE_WORKER, media_type="text/javascript", headers={"Cache-Control": "no-store", "Service-Worker-Allowed": "/phone"})

@app.get("/phone/icon-v2.png")
def icon():
    return FileResponse(os.path.join(ICONS, "app-192.png"))

@app.get("/phone/icon-v2-{name}.png")
def icon_size(name: str):
    if name not in ("180", "192", "512", "maskable-512"):
        raise HTTPException(404, "No such icon.")
    return FileResponse(os.path.join(ICONS, f"app-{name}.png"), headers={"Cache-Control": "max-age=86400"})

@app.get("/phone/manifest.json")
def manifest():
    # So "Add to Home screen" makes it open like an app (no address bar)
    return {"name": "M.I.N.D", "short_name": "M.I.N.D", "id": "/phone", "start_url": "/phone", "display": "standalone", "orientation": "any",
            "background_color": "#03070d", "theme_color": "#03070d",
            # "Share" in any phone app (a link, text, a photo, a file) -> M.I.N.D -> the laptop
            "share_target": {"action": "/phone/share", "method": "POST", "enctype": "multipart/form-data",
                             "params": {"title": "title", "text": "text", "url": "url", "files": [{"name": "files", "accept": ["*/*"]}]}},
            "icons": [{"src": "/phone/icon-v2-192.png", "sizes": "192x192", "type": "image/png", "purpose": "any"},
                      {"src": "/phone/icon-v2-512.png", "sizes": "512x512", "type": "image/png", "purpose": "any"},
                      {"src": "/phone/icon-v2-maskable-512.png", "sizes": "512x512", "type": "image/png", "purpose": "maskable"}]}

# ---------- The laptop's windows ----------
def laptop_locked():
    # The lock screen belongs to Windows itself: nothing can click or type there
    return any((p.info["name"] or "").lower() == "logonui.exe" for p in psutil.process_iter(["name"]))

@app.get("/phone/api/windows")
def windows(x_mind_key: str = Header("")):
    check(x_mind_key)
    import overlay
    found = [w for w in overlay.open_list() if w["title"] not in overlay.MIND_TITLES]
    make_thumbs([w["handle"] for w in found if not w["minimized"]])  # (ready by the time the phone asks)
    return {"windows": found, "locked": laptop_locked(), "front": win32gui.GetForegroundWindow()}

THUMB_WIDTH, THUMB_KEEP = 640, 30  # the list's small pictures: this wide, kept this many seconds
thumbs = {}  # handle -> (when, jpeg)
making = set()

def make_thumbs(handles):
    # Makes the small pictures for the list in the background, 4 at a time (one by one took ~1.4 s for 8)
    from concurrent.futures import ThreadPoolExecutor
    def one(handle):
        try:
            image = capture(handle, THUMB_WIDTH)
            if image is not None:
                out = io.BytesIO()
                image.save(out, "JPEG", quality=72)
                thumbs[handle] = (time.time(), out.getvalue())
        finally:
            making.discard(handle)
    todo = [h for h in handles if h not in making and time.time() - thumbs.get(h, (0, b""))[0] > THUMB_KEEP]
    making.update(todo)
    if todo:
        pool = ThreadPoolExecutor(4)
        for h in todo:
            pool.submit(one, h)
        pool.shutdown(wait=False)

def ready_thumb(handle, wait=2.0):
    # The list picture: the one made ahead (waits a moment if it's still being made)
    end = time.time() + wait
    while handle in making and time.time() < end:
        time.sleep(0.05)
    when, jpeg = thumbs.get(handle, (0, b""))
    return jpeg if time.time() - when < THUMB_KEEP else b""

def capture(handle, width):
    import overlay
    try:
        with overlay.real_pixels():  # (the whole window, not just the top-left part, on a scaled screen)
            return capture_now(handle, width)
    except Exception as e:  # (it closed or changed size just then: skip this one picture)
        print("(Phone: couldn't take a picture of a window:", str(e)[:60] + ")")
        return None

def capture_now(handle, width):
    # The window as a picture (PrintWindow: works even when something covers it), shrunk to the phone's width
    import win32ui
    from PIL import Image
    left, top, right, bottom = win32gui.GetWindowRect(handle)
    w, h = right - left, bottom - top
    if w <= 0 or h <= 0 or user32.IsHungAppWindow(handle):
        return None
    window_dc = win32gui.GetWindowDC(handle)
    made = []  # (whatever got made is freed again, even if a step fails halfway)
    try:
        source = win32ui.CreateDCFromHandle(window_dc)
        made.append(source.DeleteDC)
        target = source.CreateCompatibleDC()
        made.append(target.DeleteDC)
        bitmap = win32ui.CreateBitmap()
        bitmap.CreateCompatibleBitmap(source, w, h)
        made.append(lambda: win32gui.DeleteObject(bitmap.GetHandle()))
        target.SelectObject(bitmap)
        user32.PrintWindow(handle, target.GetSafeHdc(), 2)  # 2 = also what's drawn by the graphics card (Chrome)
        info = bitmap.GetInfo()
        image = Image.frombuffer("RGB", (info["bmWidth"], info["bmHeight"]), bitmap.GetBitmapBits(True), "raw", "BGRX", 0, 1)
    finally:
        for free in reversed(made):
            free()
        win32gui.ReleaseDC(handle, window_dc)
    if image.width > width:
        image = image.resize((width, round(image.height * width / image.width)), Image.BILINEAR)
    return image

@app.get("/phone/api/frame")
def frame(handle: int, width: int = 900, known: str = "", x_mind_key: str = Header("")):
    # The newest picture of the window, or 204 if nothing changed since the one the phone has ("known")
    check(x_mind_key)
    if not win32gui.IsWindow(handle):
        raise HTTPException(404, "That window is gone.")
    if win32gui.IsIconic(handle):
        return Response(status_code=204, headers={"X-Minimized": "1"})
    if width <= THUMB_WIDTH + 40 and not known:
        jpeg = ready_thumb(handle)
        if jpeg:
            return Response(jpeg, media_type="image/jpeg", headers={"Cache-Control": "no-store"})
    image = capture(handle, max(240, min(width, 1400)))
    if image is None:
        return Response(status_code=204)
    stamp = hashlib.md5(image.resize((96, 54)).convert("L").tobytes()).hexdigest()[:12]
    if stamp == known:
        return Response(status_code=204, headers={"X-Stamp": stamp})
    out = io.BytesIO()
    image.save(out, "JPEG", quality=55)
    return Response(out.getvalue(), media_type="image/jpeg", headers={"X-Stamp": stamp, "Cache-Control": "no-store"})

# ---------- Live view: ONE connection streams the window to the phone and carries taps/keys back ----------
# (asking for each picture again and again gave ~2-3 pictures a second; this pushes up to ~12 as soon as they change)
FAST, CALM = 0.07, 0.3  # seconds between pictures: while things change or you touch it / after 2 s of no change
IN_FLIGHT = 3           # pictures on their way to the phone at once (a slow connection never piles them up)
STILL = 0.4             # seconds of no change before the sharp, full-size picture
# The live view works like a real remote-desktop app: the window is cut into TILE x TILE squares. When it's
# still, the phone gets the window at its REAL size, sharp. After that only the squares that changed are sent
# (typing, the cursor, a button lighting up): small, fast and still sharp. A big change (scrolling, a new page)
# sends one quick whole picture at the phone's size, and the sharp one follows as soon as it stops.
# (Before, every picture was the whole window, shrunk to the phone and medium quality: blurry text.)
TILE = 128
MAX_W = 2560        # widest picture taken (bigger windows are shrunk to this)
MOVING = 62         # quality of the quick whole picture while things move
CRISP = 82          # quality of the sharp picture and the changed squares (colours kept full: sharp coloured text)
BIG_CHANGE = 0.45   # more than this share of squares changed = a big change: one quick whole picture

def jpeg(image, quality, crisp=False):
    out = io.BytesIO()
    image.save(out, "JPEG", quality=quality, subsampling=0 if crisp else 2)
    return out.getvalue()

def pack(kind, size, parts):
    # One binary message: kind (1 quick whole picture, 2 sharp whole picture, 3 sharp squares), the window's
    # real size, how many pictures, then each picture with its spot: x, y, length, the JPEG
    head = struct.pack("<BHHH", kind, size[0], size[1], len(parts))
    return head + b"".join(struct.pack("<HHI", x, y, len(data)) + data for x, y, data in parts)

class Picture:
    # What the phone already shows of one window, square by square, and what to send it next
    def __init__(self, grabber):
        self.grabber = grabber
        self.phone = None    # the pixels the phone shows SHARP (None = its copy is quick/blurry or missing)
        self.blurry = None   # the pixels of the quick whole picture it shows
        self.changed_at = time.time()

    def forget(self):
        self.phone = self.blurry = None  # (the phone needs everything again)

    @staticmethod
    def changed_squares(now, before):
        # Which TILE x TILE squares differ (a direct pixel compare; fingerprinting
        # every square took ~165 ms and capped the live view at ~5 pictures a second)
        import numpy as np
        h, w = now.shape[:2]
        different = (now != before).reshape(h, w * 3)  # (the 3 colour bytes of a pixel side by side: no per-pixel step)
        rows, cols = -(-h // TILE), -(-w // TILE)
        different = np.pad(different, ((0, rows * TILE - h), (0, (cols * TILE - w) * 3)))
        grid = different.reshape(rows, TILE, cols, TILE * 3).any(axis=(1, 3))
        return [(int(c) * TILE, int(r) * TILE) for r, c in zip(*grid.nonzero())], rows * cols

    def next(self, width):
        # The next message for the phone, or None when it's already up to date
        try:
            image = self.grabber.grab(MAX_W)
        except Exception:
            self.grabber.free()  # (it closed or changed just then: fresh surfaces next time)
            return None
        if image is None:
            return None
        import numpy as np
        from PIL import Image
        now = np.asarray(image)
        w, h = image.size
        if self.phone is not None and self.phone.shape != now.shape or self.blurry is not None and self.blurry.shape != now.shape:
            self.forget()  # (the window changed size)
        if self.phone is not None:
            changed, total = self.changed_squares(now, self.phone)
            if not changed:
                return None
            if len(changed) <= BIG_CHANGE * total:
                parts = [(x, y, jpeg(image.crop((x, y, min(x + TILE, w), min(y + TILE, h))), CRISP, True))
                         for x, y in changed]
                self.phone = now
                return pack(3, image.size, parts)
            self.phone = None  # (a big change: quick whole picture now, the sharp one once it settles)
        if self.blurry is None or not np.array_equal(now, self.blurry):
            self.blurry, self.changed_at = now, time.time()
            small = image.resize((width, round(h * width / w)), Image.BILINEAR, reducing_gap=2.0) if w > width else image
            return pack(1, image.size, [(0, 0, jpeg(small, MOVING))])
        if time.time() - self.changed_at >= STILL:
            self.phone = now
            return pack(2, image.size, [(0, 0, jpeg(image, CRISP, True))])
        return None

class Grabber:
    # Takes pictures of one window again and again; the drawing surfaces are made once and reused (~60 ms, was ~150)
    def __init__(self, handle):
        self.handle, self.size, self.parts = handle, None, None

    def free(self):
        if self.parts:
            window_dc, source, target, bitmap = self.parts
            for step in (target.DeleteDC, source.DeleteDC, lambda: win32gui.DeleteObject(bitmap.GetHandle()),
                         lambda: win32gui.ReleaseDC(self.handle, window_dc)):
                try:
                    step()
                except Exception:
                    pass
        self.parts, self.size = None, None

    def grab(self, width):
        import win32ui
        import overlay
        from PIL import Image
        with overlay.real_pixels():
            left, top, right, bottom = win32gui.GetWindowRect(self.handle)
            size = (right - left, bottom - top)
            if size[0] <= 0 or size[1] <= 0 or user32.IsHungAppWindow(self.handle):
                return None
            if size != self.size:  # (first picture, or the window changed size: new surfaces)
                self.free()
                window_dc = win32gui.GetWindowDC(self.handle)
                source = win32ui.CreateDCFromHandle(window_dc)
                target = source.CreateCompatibleDC()
                bitmap = win32ui.CreateBitmap()
                bitmap.CreateCompatibleBitmap(source, *size)
                target.SelectObject(bitmap)
                self.parts, self.size = (window_dc, source, target, bitmap), size
            target, bitmap = self.parts[2], self.parts[3]
            user32.PrintWindow(self.handle, target.GetSafeHdc(), 2)
            image = Image.frombuffer("RGB", size, bitmap.GetBitmapBits(True), "raw", "BGRX", 0, 1)
        if image.width > width:
            image = image.resize((width, round(image.height * width / image.width)), Image.BILINEAR, reducing_gap=2.0)
        return image

async def close_quietly(ws):
    # Close a phone connection; if the phone already dropped it (app switched, weak signal), that's fine
    try:
        await ws.close()
    except Exception:
        pass

@app.websocket("/phone/api/live")
async def live(ws: WebSocket):
    await ws.accept()
    try:
        hello = json.loads(await ws.receive_text())
        key = str(hello.get("key", ""))
        if not may_use(key):
            await ws.send_text(json.dumps({"error": why_not(key)}))
            return await close_quietly(ws)
        view = {"handle": int(hello["handle"]), "width": max(240, min(int(hello.get("width", 900)), 1600)),
                "sent": 0, "sent_at": 0.0, "busy_until": time.time() + 2}
    except Exception:
        return await close_quietly(ws)
    loop = asyncio.get_running_loop()
    eyes = ThreadPoolExecutor(1)   # (one thread keeps the drawing surfaces)
    hands = ThreadPoolExecutor(1)  # taps/keys in order, without holding up the pictures
    grabber = Grabber(view["handle"])
    picture = Picture(grabber)
    poke = asyncio.Event()
    jobs = {"tap": lambda a: tap(Tap(**a), key), "wheel": lambda a: wheel(Wheel(**a), key), "keys": lambda a: keys(Keys(**a), key),
            "drag": lambda a: drag(Drag(**a), key)}

    def finished(job):
        view["busy_until"] = time.time() + 2  # (the window is about to change: pictures come quickly)
        poke.set()
        problem = job.exception()
        if problem is None and isinstance(job.result(), dict) and "typing" in job.result():
            asyncio.run_coroutine_threadsafe(ws.send_text(json.dumps({"typing": job.result()["typing"]})), loop)
        if problem is not None:
            text = problem.detail if isinstance(problem, HTTPException) else str(problem)[:80]
            asyncio.ensure_future(ws.send_text(json.dumps({"error": text})))

    async def listen():
        while True:
            message = json.loads(await ws.receive_text())
            do, args = message.get("do"), message.get("args") or {}
            if do == "ack":
                view["sent"] = max(0, view["sent"] - 1)
                poke.set()
            elif do == "width":
                view["width"] = max(240, min(int(args.get("width", 900)), 1600))
                poke.set()
            elif do in jobs:
                view["busy_until"] = time.time() + 2
                loop.run_in_executor(hands, jobs[do], args).add_done_callback(finished)

    async def stream():
        said_small = False
        while True:
            handle = view["handle"]
            if not win32gui.IsWindow(handle):
                await ws.send_text(json.dumps({"gone": True}))
                return
            if win32gui.IsIconic(handle):
                if not said_small:
                    await ws.send_text(json.dumps({"minimized": True}))
                    said_small = True
            else:
                said_small = False
                if view["sent"] >= IN_FLIGHT and time.time() - view["sent_at"] > 3:
                    view["sent"] = 0  # (a lost "got it": don't stop forever)
                if view["sent"] < IN_FLIGHT:
                    message = await loop.run_in_executor(eyes, picture.next, view["width"])
                    if message:
                        await ws.send_bytes(message)
                        view["sent"] += 1
                        view["sent_at"] = time.time()
                        view["busy_until"] = max(view["busy_until"], time.time() + 2)
            poke.clear()
            try:
                await asyncio.wait_for(poke.wait(), FAST if time.time() < view["busy_until"] else CALM)
            except asyncio.TimeoutError:
                pass

    tasks = [asyncio.ensure_future(listen()), asyncio.ensure_future(stream())]
    stay_awake()
    try:
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for task in tasks:
            task.cancel()
        eyes.submit(grabber.free)
        eyes.shutdown(wait=False)
        hands.submit(let_go_drag)  # (a selection still being dragged: the button comes up)
        hands.shutdown(wait=False)
        try:
            await ws.close()
        except Exception:
            pass

# ---------- Using the window: it comes to the front on the laptop, then the tap/keys land in it ----------
def to_front(handle):
    import pc
    if not win32gui.IsWindow(handle):
        raise HTTPException(404, "That window is gone.")
    if laptop_locked():
        raise HTTPException(423, "The laptop is locked. Unlock it first.")
    if win32gui.IsIconic(handle):
        win32gui.ShowWindow(handle, win32con.SW_RESTORE)
    if win32gui.GetForegroundWindow() != handle:  # (the Alt trick on a window already in front opens Chrome's menu)
        if not pc.bring_to_front(handle):
            # Windows often refuses a program in the background: "always on top" for a moment always works,
            # then the window takes the keyboard (the phone's taps landed on whatever window was covering it)
            import overlay
            overlay.in_front(handle)
            pc.bring_to_front(handle)

def spot(handle, x, y):
    left, top, right, bottom = win32gui.GetWindowRect(handle)
    point = int(left + max(0.0, min(1.0, x)) * (right - left)), int(top + max(0.0, min(1.0, y)) * (bottom - top))
    under = win32gui.WindowFromPoint(point)
    if under and win32gui.GetAncestor(under, 2) != handle:  # 2 = GA_ROOT: the top window at that spot
        import overlay
        overlay.in_front(handle)  # (still covered: lift it once more, never click a different window)
        under = win32gui.WindowFromPoint(point)
        if under and win32gui.GetAncestor(under, 2) != handle:
            raise HTTPException(409, "Another window is covering that spot on the laptop. Try again.")
    return point

class Offer(BaseModel):
    sdp: str

@app.post("/phone/api/direct")
async def direct_link(offer: Offer, x_mind_key: str = Header("")):
    # The phone asks for a direct link (direct.py); only with the fingerprint pass, like everything else
    check(x_mind_key)
    import direct
    return {"sdp": await direct.answer(offer.sdp, {"live": live, "remote": remote_control, "upload": upload_channel,
                                                   "api": api_channel})}

API_LIMIT = 20 * 1024 * 1024  # bigger answers (files) keep the normal road

async def api_channel(channel):
    # The phone app's normal requests (lists, chat, mail, buttons, window pictures) over the direct link instead of
    # India -> Paris -> India. Each goes to THIS app in-process (same routes, same fingerprint-pass checks), so
    # nothing new is opened. Message in: {"id", "method", "path", "headers", "body"}; out: header JSON, a newline, body.
    import httpx
    client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1:8765", timeout=90)

    async def one(ask):
        path = str(ask.get("path", ""))
        try:
            if not path.startswith("/phone/api/") or path.startswith("/phone/api/direct"):
                raise ValueError("not over the direct link")
            headers = {k: str(v) for k, v in (ask.get("headers") or {}).items() if k.lower() in ("x-mind-key", "content-type")}
            answer = await client.request(ask.get("method", "GET"), path, headers=headers,
                                          content=str(ask.get("body") or "").encode())
            body = answer.content
            if len(body) > API_LIMIT:
                raise ValueError("too big for the direct link")
            head = {"id": ask.get("id"), "status": answer.status_code,
                    "headers": {"Content-Type": answer.headers.get("content-type", "")}}
        except Exception as e:
            # 599 = "use the normal road for this one" (the phone sends it again the usual way)
            head, body = {"id": ask.get("id"), "status": 599, "headers": {}, "why": str(e)[:80]}, b""
        try:
            await channel.send_bytes(json.dumps(head).encode() + bytes([10]) + body)  # (one newline; no await between pieces: never mixed)
        except ConnectionError:
            pass

    try:
        while True:
            ask = json.loads(await channel.receive_text())
            asyncio.ensure_future(one(ask))
    except (ConnectionError, ValueError):
        pass
    finally:
        await client.aclose()

class Pick(BaseModel):
    handle: int

# ---------- Windows tab: open an app / website / new tab, close a window, switch or close a browser tab ----------
class Launch(BaseModel):
    what: str = ""  # an app or website; empty = a new Chrome tab

@app.post("/phone/api/launch")
def launch(ask: Launch, x_mind_key: str = Header("")):
    check(x_mind_key)
    import pc, tools
    what = ask.what.strip()
    if not what:
        return {"said": pc.new_chrome_tab() or "New tab opened."}
    looks_like_site = re.search(r"\.[a-z]{2,}(/|$)|^https?://|^www\.", what, re.I)
    if not looks_like_site:
        said = tools.open_app(what)
        if not said.startswith("No app called"):
            return {"said": said}
    return {"said": tools.open_url(what)}  # a website (no dot = a Google search for it)

@app.post("/phone/api/close_window")
def close_window(pick: Pick, x_mind_key: str = Header("")):
    check(x_mind_key)
    import overlay
    title = win32gui.GetWindowText(pick.handle) if win32gui.IsWindow(pick.handle) else ""
    said = overlay.window_act(pick.handle, "close")
    if said.startswith(("Not ", "That window")):
        raise HTTPException(409, said)
    return {"said": f"Closed {title or 'it'}"}

class TabPick(BaseModel):
    handle: int       # the browser window
    name: str         # the tab's title, as the windows list gave it
    action: str = "show"  # show = make it the visible tab (then the live view shows it) / close

@app.post("/phone/api/tab")
def browser_tab(pick: TabPick, x_mind_key: str = Header("")):
    check(x_mind_key)
    import pc, overlay
    for window, tab, name in pc.browser_tabs():
        if window == pick.handle and name == pick.name:
            if pick.action == "close":
                pc.press_element(tab.FindFirst(2, pc.automation().CreatePropertyCondition(30005, "Close")))
                said = f"Closed: {name}"
            else:
                pc.show_tab(window, name)
                said = f"Showing: {name}"
            threading.Thread(target=overlay.refresh_tabs, daemon=True).start()  # (the list shows it at once)
            return {"said": said}
    raise HTTPException(404, "That tab isn't open any more.")

# ---------- Remote tab: the phone is the laptop's touchpad and keyboard (remote.py) ----------
@app.websocket("/phone/api/remote")
async def remote_control(ws: WebSocket):
    import remote
    await ws.accept()
    try:
        hello = json.loads(await ws.receive_text())
        if not may_use(str(hello.get("key", ""))):
            await ws.send_text(json.dumps({"error": why_not(str(hello.get("key", "")))}))
            return await close_quietly(ws)
    except Exception:
        return await close_quietly(ws)
    print("(Phone remote connected)")
    loop = asyncio.get_running_loop()
    slow = ThreadPoolExecutor(1)  # keys, typing and media buttons, in order (mouse moves never wait for them)
    last_awake = 0.0
    try:
        await ws.send_text(json.dumps({"ok": True, "locked": laptop_locked()}))
        while True:
            message = json.loads(await ws.receive_text())
            if time.time() - last_awake > 20:
                last_awake = time.time()
                stay_awake()
                if laptop_locked():
                    await ws.send_text(json.dumps({"error": "The laptop is locked. Unlock it first."}))
            if any(k in message for k in ("m", "b", "w")):
                remote.handle(message)  # (a few microseconds: right here, so the pointer follows the finger)
            else:
                note = await loop.run_in_executor(slow, remote.handle, message)
                if note:
                    await ws.send_text(json.dumps(note))
    except Exception:
        pass
    finally:
        remote.let_go()  # a drag that was going on: the button is let go
        slow.shutdown(wait=False)
        print("(Phone remote disconnected)")

@app.post("/phone/api/open")
def open_window(pick: Pick, x_mind_key: str = Header("")):
    check(x_mind_key)
    to_front(pick.handle)
    return {"ok": True}

class Tap(BaseModel):
    handle: int
    x: float
    y: float
    kind: str = "click"  # click / double / right / shift (Shift+click: selects from the last click to here)

MOUSE = {"left": (0x0002, 0x0004), "right": (0x0008, 0x0010)}

@app.post("/phone/api/tap")
def tap(touch: Tap, x_mind_key: str = Header("")):
    check(x_mind_key)
    to_front(touch.handle)
    point = spot(touch.handle, touch.x, touch.y)
    print(f"(Phone: {touch.kind} on '{win32gui.GetWindowText(touch.handle)[:40]}', in front: "
          f"{win32gui.GetForegroundWindow() == touch.handle})")  # (so a tap that did nothing can be traced)
    user32.SetCursorPos(*point)
    down, up = MOUSE["right" if touch.kind == "right" else "left"]
    if touch.kind == "shift":
        user32.keybd_event(0x10, 0, 0, 0)  # Shift held for this one click
    try:
        for _ in range(2 if touch.kind == "double" else 1):
            user32.mouse_event(down, 0, 0, 0, 0)
            user32.mouse_event(up, 0, 0, 0, 0)
            time.sleep(0.05)
    finally:
        if touch.kind == "shift":
            user32.keybd_event(0x10, 0, 2, 0)  # (always let go: a stuck Shift would wreck their typing)
    return {"ok": True, "typing": touch.kind not in ("right", "shift") and text_box_focused()}

class Drag(BaseModel):
    handle: int
    x: float
    y: float
    phase: str = "move"  # down / move / up

@app.post("/phone/api/drag")
def drag(move: Drag, x_mind_key: str = Header("")):
    # Hold, then drag on the phone = select text (or drag things) on the laptop: the left button goes down where the
    # finger was held, follows the finger, and comes up when it lifts. Then Copy / Paste / ⌫ work on the selection.
    check(x_mind_key)
    if move.phase == "down":
        to_front(move.handle)
        point = spot(move.handle, move.x, move.y)  # (never presses on a different window)
        user32.SetCursorPos(*point)
        user32.mouse_event(0x0002, 0, 0, 0, 0)
        dragging["down"] = True
        return {"ok": True}
    if not dragging["down"]:
        return {"ok": True}  # (the press didn't happen, e.g. the window was covered: nothing to move)
    left, top, right, bottom = win32gui.GetWindowRect(move.handle)
    user32.SetCursorPos(int(left + max(0.0, min(1.0, move.x)) * (right - left)),
                        int(top + max(0.0, min(1.0, move.y)) * (bottom - top)))
    if move.phase == "up":
        let_go_drag()
    return {"ok": True}

dragging = {"down": False}

def let_go_drag():
    if dragging["down"]:
        dragging["down"] = False
        user32.mouse_event(0x0004, 0, 0, 0, 0)

def text_box_focused():
    # After a tap: did a text box get the keyboard? (then the phone opens its keyboard and types into it live)
    # Edit = inputs, textareas, chat boxes, VS Code's editor; a Document counts only if it can be written in.
    import pc
    time.sleep(0.15)  # (the app needs a moment to move its focus)
    try:
        element = pc.automation().GetFocusedElement()
        kind = element.CurrentControlType
        if kind in (50004, 50003):  # Edit, ComboBox
            return True
        if kind != 50030 and element.GetCurrentPropertyValue(30149):
            return True  # (TextEdit pattern: chat boxes like Claude's / WhatsApp Web's are editable "groups")
        if kind == 50030:  # Document
            from comtypes.gen.UIAutomationClient import IUIAutomationValuePattern
            value = element.GetCurrentPattern(10002)
            return bool(value) and not value.QueryInterface(IUIAutomationValuePattern).CurrentIsReadOnly
    except Exception:
        pass
    return False

class Wheel(BaseModel):
    handle: int
    x: float
    y: float
    dy: float      # how far the finger moved on the phone (+ = down the page), phone pixels
    shown: float   # how wide the picture is on the phone, phone pixels

@app.post("/phone/api/wheel")
def wheel(turn: Wheel, x_mind_key: str = Header("")):
    # Smooth scrolling: the page moves as far as the finger did (Chrome: 120 wheel = 100 px of the page)
    check(x_mind_key)
    if win32gui.GetForegroundWindow() != turn.handle:
        to_front(turn.handle)
    left, top, right, bottom = win32gui.GetWindowRect(turn.handle)
    scale = (user32.GetDpiForWindow(turn.handle) or 96) / 96
    laptop_px = turn.dy * (right - left) * scale / max(turn.shown, 1)  # (M.I.N.D sees the scaled screen)
    delta = int(max(-2400, min(2400, laptop_px * 1.2 / scale)))
    if delta:
        user32.SetCursorPos(*spot(turn.handle, turn.x, turn.y))
        user32.mouse_event(0x0800, 0, 0, -delta, 0)  # 0x0800 = wheel (negative = down the page)
    return {"ok": True}

class Keys(BaseModel):
    handle: int
    text: str = ""   # letters to type
    keys: str = ""   # a shortcut: enter, backspace, ctrl+c, alt+tab...
    back: int = 0    # backspaces first (the phone keyboard changed a word it had guessed)

@app.post("/phone/api/keys")
def keys(press: Keys, x_mind_key: str = Header("")):
    import pc
    check(x_mind_key)
    to_front(press.handle)
    for _ in range(min(press.back, 200)):
        pc.press_keys("backspace")
    if press.text:
        pc.type_text(press.text[:4000])
    if press.keys:
        said = pc.press_keys(press.keys)
        if not said.startswith("Pressed"):
            raise HTTPException(400, said)
    return {"ok": True}

# ---------- Mail on the phone: the same Mail panel as the HUD's (gmail.py), behind the fingerprint pass ----------
class MailAsk(BaseModel):
    view: str = "important"
    words: str = ""
    account: str = ""
    id: str = ""
    action: str = ""
    to: str = ""
    subject: str = ""
    body: str = ""
    reply_id: str = ""
    draft: bool = False

@app.post("/phone/api/mail/{what}")
def phone_mail(what: str, ask: MailAsk, x_mind_key: str = Header("")):
    check(x_mind_key)
    import gmail
    try:
        if what == "list":
            return gmail.panel_list(ask.view, ask.words, ask.account)
        if what == "open":
            return gmail.panel_open(ask.id)
        if what == "act":
            return gmail.panel_act(ask.id, ask.action)
        if what == "send":
            return gmail.panel_send(ask.to, ask.subject, ask.body, ask.reply_id, ask.account, ask.draft)
    except Exception as e:
        return {"problem": f"Gmail didn't answer ({str(e)[:100]})"}
    raise HTTPException(404, "No such mail action")

# ---------- Control Center on the phone: the same settings as the HUD's (settings.py) ----------
@app.get("/phone/api/abilities")
def phone_abilities(x_mind_key: str = Header("")):
    # "What can I say?": the same list as the HUD's "What I can do" panel (apps.ABILITIES)
    import apps
    check(x_mind_key)
    return {"groups": [{"icon": i, "name": n, "say": [apps.theirs(x) for x in s if not x.startswith("(")]} for i, n, s in apps.ABILITIES]}

@app.get("/phone/api/settings")
def phone_settings(x_mind_key: str = Header("")):
    import settings
    check(x_mind_key)
    return {"groups": settings.panel()}

class Change(BaseModel):
    key: str
    value: object = None

@app.post("/phone/api/setting")
def phone_setting(change: Change, x_mind_key: str = Header("")):
    import settings
    check(x_mind_key)
    worked, message = settings.change(change.key, change.value)
    return {"ok": worked, "message": message, "groups": settings.panel()}

@app.post("/phone/api/unpair")
def unpair(x_mind_key: str = Header("")):
    # "Forget this phone": its key stops working (pair again with a new code to come back)
    check(x_mind_key)
    devices = load_devices()
    device = who(x_mind_key)
    devices.pop(device, None)
    save_devices(devices)
    forget_phone(device)
    subs = load_subs()
    subs.pop(device, None)
    with open(PUSH_SUBS, "w", encoding="utf-8") as f:
        json.dump(subs, f)
    print("(A phone was unpaired)")
    return {"ok": True}

# ---------- M.I.N.D's own state: online (listening) or offline (mic off, the core dims) ----------
@app.get("/phone/api/status")
def status(x_mind_key: str = Header("")):
    check(x_mind_key)
    from memory import profile
    import updater
    return {"online": not state.muted, "status": state.status, "locked": laptop_locked(),
            "app_line": app_is_listening(),  # is the M.I.N.D app's instant-alert line really open?
            "version": updater.status(),     # M.I.N.D's version, and which app the laptop has waiting
            "theme": profile.get("theme", "cyan")}  # (the phone app wears the same colour as the HUD)

class Mic(BaseModel):
    on: bool

@app.post("/phone/api/mic")
def mic(switch: Mic, x_mind_key: str = Header("")):
    # The phone's Online / Offline switch: same as double-tapping the core on the laptop
    import settings
    check(x_mind_key)
    settings.set_mic(switch.on)
    print(f"(Phone: M.I.N.D {'online' if switch.on else 'offline'})")
    return {"online": not state.muted}

# ---------- Talking to M.I.N.D (the same Live brain and memory as on the laptop) ----------
class Say(BaseModel):
    text: str = ""

def voice_wav(sound, rate=24000):
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(sound)
    return out.getvalue()

def answer(text="", sound=b""):
    import base64
    import live_brain
    got = live_brain.phone_turn(text, sound)
    if not got:
        return {"heard": text, "said": "My main brain couldn't answer just now. Try again in a bit?", "voice": ""}
    heard, said, voice = got
    return {"heard": heard, "said": said, "voice": base64.b64encode(voice_wav(voice)).decode() if voice else ""}

@app.post("/phone/api/say")
def say(words: Say, x_mind_key: str = Header("")):
    check(x_mind_key)
    if not words.text.strip():
        raise HTTPException(400, "Nothing to say.")
    return answer(text=words.text.strip()[:2000])

@app.get("/phone/api/chat")
def chat(after: int = 0, x_mind_key: str = Header("")):
    # The laptop's conversation (said or typed there) for the phone's Mind tab: one M.I.N.D, one memory.
    # after = the newest id the phone has (the last few come again: a reply grows while it's spoken)
    check(x_mind_key)
    with state.lock:
        talk = [m for m in state.messages if m["who"] in ("you", "mind") and m["id"] > after]
    talk = talk[-(30 if after else 15):]
    return {"messages": [{"id": m["id"], "who": m["who"], "text": m["text"], "time": m["time"]} for m in talk],
            "status": state.status, "online": not state.muted}

@app.post("/phone/api/talk")
async def talk(request: Request, x_mind_key: str = Header("")):
    # A voice clip recorded on the phone (webm / mp4 / ogg): M.I.N.D hears it and answers with its voice
    check(x_mind_key)
    import ears
    clip = await request.body()
    if not clip or len(clip) > 8_000_000:
        raise HTTPException(400, "No voice clip.")
    try:
        sound = ears.from_ogg(clip)  # (PyAV reads any of those formats)
    except Exception as e:
        raise HTTPException(400, f"Couldn't read that clip: {str(e)[:80]}")
    return await __import__("asyncio").to_thread(answer, "", sound)

# ---------- Notifications on the phone (web push: they pop up even when the app is closed) ----------
# The phone's browser gives an address to send to; only messages signed with the laptop's own key are shown.
PUSH_KEY = os.path.join(BASE_DIR, "phone_push_key.pem")       # (git-ignored, made once)
PUSH_SUBS = os.path.join(BASE_DIR, "phone_push.json")         # where each paired phone wants its notifications

def push_keys():
    from py_vapid import Vapid01
    from cryptography.hazmat.primitives import serialization
    import base64
    vapid = Vapid01.from_file(PUSH_KEY) if os.path.exists(PUSH_KEY) else None
    if vapid is None:
        vapid = Vapid01()
        vapid.generate_keys()
        vapid.save_key(PUSH_KEY)
    raw = vapid.public_key.public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")

def load_subs():
    try:
        with open(PUSH_SUBS, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}

@app.get("/phone/api/push_key")
def push_key(x_mind_key: str = Header("")):
    check(x_mind_key)
    return {"key": push_keys()}

@app.post("/phone/api/push_subscribe")
async def push_subscribe(request: Request, x_mind_key: str = Header("")):
    check(x_mind_key)
    sub = await request.json()
    if not isinstance(sub, dict) or not str(sub.get("endpoint", "")).startswith("https://"):
        raise HTTPException(400, "Not a notification address.")
    subs = load_subs()
    new = subs.get(who(x_mind_key)) != sub
    subs = {k: v for k, v in subs.items() if v.get("endpoint") != sub["endpoint"]}  # (paired again: not told twice)
    subs[who(x_mind_key)] = sub  # (one per paired phone)
    with open(PUSH_SUBS, "w", encoding="utf-8") as f:
        json.dump(subs, f)
    if new:
        # A first notification right away, so the phone knows it really works (or sees why not)
        problem = push_one(sub, "M.I.N.D", "Notifications are on. Alerts, reminders and 'Claude is done' will come here.")
        if problem:
            return {"ok": False, "problem": problem}
    return {"ok": True}

def push_one(sub, title, text):
    # Sends one notification; returns "" if the push service accepted it, else why not
    from pywebpush import webpush, WebPushException
    push_keys()
    # id: the phone sends it back the moment it shows the notification (push_seen), so the log has the real delay
    note = secrets.token_hex(8)
    sent[note] = (time.time(), title)
    for old in list(sent)[:-SENT_KEEP]:
        sent.pop(old, None)
    problem = ""
    for attempt in range(2):  # (a dropped or stuck connection: once more right away, not 30 s later)
        try:
            webpush(sub, json.dumps({"title": title, "body": text[:400], "id": note}), vapid_private_key=PUSH_KEY,
                    vapid_claims={"sub": "mailto:mind@localhost.invalid"}, ttl=86400, timeout=6,  # (kept a day: a phone off/dozing gets it later)
                    headers={"Urgency": "high"})  # (normal urgency: Android holds it while the phone dozes = late)
            return ""
        except WebPushException as e:
            code = e.response.status_code if e.response is not None else ""
            return f"push service said {code}: {str(e)[:120]}"  # (the service answered no: asking again won't help)
        except Exception as e:
            problem = str(e)[:150]
    return problem

SENT_KEEP = 60
sent = {}  # {id: (sent at, title)} of the last notifications, until the phone says it showed them

class Seen(BaseModel):
    id: str = ""

@app.post("/phone/api/push_seen")
def push_seen(seen: Seen):
    # No key needed: the phone's background helper has none, and an id nobody was sent does nothing
    was = sent.pop(seen.id, None)
    if was:
        took = time.time() - was[0]
        late = "  <-- LATE: held back on the phone's side" if took > LATE_SECONDS else ""
        print(f"(Phone showed it {took:.0f} s after it was sent: {was[1]}){late}")
    return {"ok": True}

LATE_SECONDS = 20

@app.post("/phone/api/push_unsubscribe")
def push_unsubscribe(x_mind_key: str = Header("")):
    # The phone's Notifications switch turned off: nothing more is sent to this phone
    check(x_mind_key)
    subs = load_subs()
    subs.pop(who(x_mind_key), None)
    with open(PUSH_SUBS, "w", encoding="utf-8") as f:
        json.dump(subs, f)
    return {"ok": True}

RETRY_FOR = 15 * 60  # a notification that couldn't go out (no internet) is tried again for this long
waiting = []          # [(first tried at, owner, title, text)], tried again every 30 s

def notify(text, title="M.I.N.D", always=False):
    # Alerts, reminders, "Claude is done", messages M.I.N.D sends you: a notification on each paired phone.
    # Runs in the background, never makes M.I.N.D wait. With no internet it's kept and sent when it's back
    # (the log had 6 lost in one day while the Wi-Fi dropped).
    # The laptop's switch "Notifications on my phone" (Control Center) turns ALL of these off in one place.
    # always: the few that go out anyway: the laptop guard, a security warning, and things you asked the phone for.
    # Switched off, it's still kept in the phone app's 🔔 list, so nothing is lost: the phone just doesn't buzz.
    text = state.readable(text)
    at = remember_notice(title, text)
    import settings
    if not always and not settings.on("phone_alerts"):
        return

    def push_it():
        deliver([(time.time(), owner, title, text) for owner in load_subs()])
    # The M.I.N.D app's own line gets it first (under a second). Google's push is only the backstop,
    # for a phone with the app closed: measured 2026-12-25, it was up to 27 minutes late through Google.
    if not tell_the_app(title, text, at, missed=push_it):
        threading.Thread(target=push_it, daemon=True).start()

def deliver(jobs):
    subs, gone = load_subs(), []
    for first, owner, title, text in jobs:
        if owner not in subs:
            continue
        problem = push_one(subs[owner], title, text)
        if not problem:
            print(f"(Phone notified: {title})")  # (so the log shows every notification that went out)
        if " 404" in problem or " 410" in problem:
            gone.append(owner)  # (that phone turned notifications off or reinstalled)
            print("(A phone's notification sign-up has expired: open the M.I.N.D app on it once to sign up again)")
        elif problem:
            if time.time() - first < RETRY_FOR:
                if not waiting:
                    print("Couldn't notify the phone (will try again):", problem[:120])
                waiting.append((first, owner, title, text))
                threading.Timer(10 if time.time() - first < 60 else 30, retry_waiting).start()  # (quick at first)
            else:
                print("Gave up on a phone notification:", title)
    if gone:
        subs = {k: v for k, v in load_subs().items() if k not in gone}
        with open(PUSH_SUBS, "w", encoding="utf-8") as f:
            json.dump(subs, f)

# History: every notification is kept (last NOTICES_KEEP), so a missed or cut-short one can be read in the app
# ---------- Handing out the app itself ----------
# The app is built on this laptop (android/, see make_app.py) and handed to the phone from here,
# never from a shop or the internet. So an update is: build it, and the phone is offered it.
APP_HERE = os.path.join(BASE_DIR, "app")                      # (git-ignored)
APP_FILE = os.path.join(APP_HERE, "mind.apk")
APP_ABOUT = os.path.join(APP_HERE, "mind_app.json")

def app_about():
    try:
        with open(APP_ABOUT, encoding="utf-8") as f:
            about = json.load(f)
        about["size"] = os.path.getsize(APP_FILE)
        return about
    except Exception:
        return {}

def check_app(key):
    # The app's own two calls (is there a newer app, give me the app file). The shell has no way to ask
    # for a fingerprint, so its own key counts; a browser sends its pass as usual.
    if paired_app(key):
        return stay_awake()
    check(key)

@app.get("/phone/api/app_version")
def app_version(x_mind_key: str = Header("")):
    # The app asks this when it starts: a bigger "version" here means a newer app is waiting.
    check_app(x_mind_key)
    about = app_about()
    return {"ready": bool(about), "version": about.get("version", 0), "name": about.get("name", ""),
            "size": about.get("size", 0), "built": about.get("built", "")}

@app.get("/phone/app.apk")
def app_download(k: str = ""):
    # The key comes in the address, not a header: Android's own downloader can't send headers.
    check_app(k)
    if not os.path.exists(APP_FILE):
        raise HTTPException(404, "No app has been built on this laptop yet")
    # the version is in the name: a second download can't be mistaken for the old file in Downloads
    name = "mind-%s.apk" % (app_about().get("name") or "app")
    return FileResponse(APP_FILE, media_type="application/vnd.android.package-archive",
                        filename=name, headers={"Cache-Control": "no-store"})

# ---------- The M.I.N.D app's own line (instant alerts, with nobody in the middle) ----------
# A web notification travels through Google and then has to wake Chrome up. On a phone that parks
# Chrome that took up to 27 minutes (measured from the log, 2026-12-25). The app holds this socket
# open instead, so an alert is on the screen in under a second.
APP_ACK_WAIT = 8     # seconds for the app to say it really showed one, else Google's push goes out after all
app_lines = {}       # {line id: (websocket, its event loop)}
app_who = {}         # {line id: which phone} - one phone keeps one line, never two
app_waiting = {}     # {alert id: timer that falls back to the push}
app_lock = threading.Lock()

def app_is_listening():
    with app_lock:
        return len(app_lines)

def tell_the_app(title, text, at, missed=None):
    # Sends one alert down every open app line. False = no app has it, use the push instead.
    # The app answers {"got": id}; if it doesn't within APP_ACK_WAIT the push goes out anyway, so a
    # phone that lost signal mid-sentence still gets told (a socket can accept bytes nobody ever reads).
    with app_lock:
        lines = list(app_lines.items())
    if not lines:
        return False
    note = secrets.token_hex(8)
    said = json.dumps({"id": note, "title": title, "text": text, "at": at})
    try:
        here = asyncio.get_running_loop()   # notify() can be reached from inside a web request
    except RuntimeError:
        here = None                          # (the usual case: an ordinary thread, so we can wait)
    sent_to = 0
    for line_id, (ws, loop) in lines:
        try:
            sending = asyncio.run_coroutine_threadsafe(ws.send_text(said), loop)
            if here is not loop:
                sending.result(3)            # waiting on our own loop would freeze the whole server
            sent_to += 1
        except Exception:
            with app_lock:
                app_lines.pop(line_id, None)
    if not sent_to:
        return False

    def no_answer():
        with app_lock:
            app_waiting.pop(note, None)
        print("(The app never said it showed it: sending it the usual way too)")
        if missed:
            missed()
    timer = threading.Timer(APP_ACK_WAIT, no_answer)
    timer.daemon = True
    with app_lock:
        app_waiting[note] = timer
    timer.start()
    return True

def app_showed_it(note, at):
    # The app says it put the notification on the screen: stop the backstop, and log the real delay.
    with app_lock:
        timer = app_waiting.pop(note, None)
    if not timer:
        return
    timer.cancel()
    took = time.time() - float(at or 0) if at else 0
    print(f"(The app showed it {took:.1f} s after it was sent)")

@app.websocket("/phone/api/alerts")
async def alerts_line(ws: WebSocket):
    # The M.I.N.D app holds this open while it runs. First message: {"key": ..., "since": <time>}.
    # since = the last alert it saw, so anything that happened while it had no signal comes back at once.
    await ws.accept()
    try:
        hello = json.loads(await ws.receive_text())
        key = str(hello.get("key", ""))
        # A background service can't ask for a fingerprint, so the app's own key counts HERE only.
        # This line just carries alerts; it can't run anything on the laptop.
        if not (may_use(key) or paired_app(key)):
            print("(The M.I.N.D app's line was refused: %s)" % why_not(key))
            await ws.send_text(json.dumps({"error": why_not(key)}))
            return await close_quietly(ws)
        since = float(hello.get("since") or 0)
    except Exception:
        return await close_quietly(ws)
    line_id = secrets.token_hex(6)
    older = []
    with app_lock:
        older = [(i, w) for i, (w, _) in app_lines.items() if app_who.get(i) == hashed(key)]
        app_lines[line_id] = (ws, asyncio.get_running_loop())
        app_who[line_id] = hashed(key)
    for i, old_ws in older:   # the same phone opened a new line: drop the stale one
        with app_lock:
            app_lines.pop(i, None)
            app_who.pop(i, None)
        await close_quietly(old_ws)
        print("(The M.I.N.D app opened a second line: the older one was dropped)")
    which = str(hello.get("app") or "")
    print("(The M.I.N.D app is connected%s: its alerts go straight to it)"
          % (" (version %s)" % which if which else " (an old version: it doesn't say which)"))
    try:
        missed = [n for n in load_notices() if float(n.get("at", 0)) > since][-20:] if since else []
        await ws.send_text(json.dumps({"ready": True, "missed": missed}))
        while True:
            back = await ws.receive_text()
            try:
                said = json.loads(back)
            except Exception:
                said = {}
            if "got" in said:
                app_showed_it(str(said["got"]), said.get("at"))
            await ws.send_text(json.dumps({"ok": True}))  # (also the keep-alive answer to "ping")
    except Exception:
        pass
    finally:
        with app_lock:
            app_lines.pop(line_id, None)
            app_who.pop(line_id, None)
        print("(The M.I.N.D app's line closed: alerts go the usual way again)")
    await close_quietly(ws)

NOTICES = os.path.join(BASE_DIR, "phone_notices.json")   # (git-ignored)
NOTICES_KEEP = 100
notices_lock = threading.Lock()

def load_notices():
    try:
        with open(NOTICES, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return []

def remember_notice(title, text):
    at = time.time()
    with notices_lock:
        items = load_notices()[-(NOTICES_KEEP - 1):]
        items.append({"at": at, "title": title, "text": text})
        import memory
        memory.safe_write(NOTICES, json.dumps(items, ensure_ascii=False))
    return at  # (the app asks for everything after the last one it saw)

class NoteAsk(BaseModel):
    action: str = "add"
    id: str = ""
    text: str = ""

@app.get("/phone/api/notes")
def notes_list(x_mind_key: str = Header("")):
    # 📝 the same notes as the HUD Notes card (notes.py)
    check(x_mind_key)
    import notes
    return notes.listed()

@app.post("/phone/api/notes")
def notes_change(ask: NoteAsk, x_mind_key: str = Header("")):
    check(x_mind_key)
    import notes
    result = notes.change(ask.action, ask.id, ask.text)
    return {"ok": result is not None, **notes.listed()}

@app.get("/phone/api/notices")
def notices(x_mind_key: str = Header("")):
    check(x_mind_key)
    return {"items": load_notices()[::-1]}  # (newest first)

def retry_waiting():
    jobs = waiting[:]
    del waiting[:]
    if jobs:
        deliver(jobs)

def connected():
    # Either road counts: the M.I.N.D app's own line, or a browser signed up for web push.
    # (With the app installed and the browser gone, this used to say "no notifications on yet".)
    return bool(load_subs()) or app_is_listening()

# ---------- The inbox: things M.I.N.D sends you (a text, a screenshot, a file), in the Mind tab ----------
INBOX = os.path.join(BASE_DIR, "phone_inbox")   # (git-ignored; the last INBOX_KEEP are kept)
INBOX_KEEP = 30
FILE_LIMIT = 100 * 1024 * 1024

def inbox_list():
    try:
        with open(os.path.join(INBOX, "list.json"), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return []

def to_inbox(kind, text="", name="", data=b""):
    os.makedirs(INBOX, exist_ok=True)
    item = {"id": secrets.token_hex(6), "kind": kind, "text": text, "name": name, "at": time.strftime("%d %b, %I:%M %p")}
    if data:
        with open(os.path.join(INBOX, item["id"]), "wb") as f:
            f.write(data)
    items = inbox_list() + [item]
    for old in items[:-INBOX_KEEP]:
        try:
            os.remove(os.path.join(INBOX, old["id"]))
        except OSError:
            pass
    with open(os.path.join(INBOX, "list.json"), "w", encoding="utf-8") as f:
        json.dump(items[-INBOX_KEEP:], f)
    kept = {i["id"] for i in items[-INBOX_KEEP:]} | {"list.json"}
    for name in os.listdir(INBOX):  # (files no card points to any more: gone)
        if name not in kept:
            try:
                os.remove(os.path.join(INBOX, name))
            except OSError:
                pass
    return item

@app.get("/phone/api/inbox")
def inbox(x_mind_key: str = Header("")):
    check(x_mind_key)
    return {"items": inbox_list()}

class Remove(BaseModel):
    id: str

@app.post("/phone/api/inbox_remove")
def inbox_remove(item: Remove, x_mind_key: str = Header("")):
    # The ✕ on an inbox card
    check(x_mind_key)
    items = [i for i in inbox_list() if i["id"] != item.id]
    try:
        os.remove(os.path.join(INBOX, os.path.basename(item.id)))
    except OSError:
        pass
    with open(os.path.join(INBOX, "list.json"), "w", encoding="utf-8") as f:
        json.dump(items, f)
    return {"ok": True}

# ---------- Files FROM the laptop: the newest files in your usual folders, tap one to get it on the phone ----------
LAPTOP_FOLDERS = ["Downloads", "Desktop", "Documents", "Pictures", "Videos"]
SKIP_DIRS = {"node_modules", "venv", ".git", "__pycache__", "dist", "build", ".next", "site-packages"}

# Every file in your home folder (~40,000 here) is listed in memory by a background scan (~4 s), so search and
# Recent answer instantly. The list is refreshed when it's 2 minutes old (the old one answers meanwhile).
INDEX_SKIP = SKIP_DIRS | {"AppData", "Windows", "$Recycle.Bin", "live_chrome", ".venv", "env", ".cache", ".npm", ".gradle", ".m2", ".nuget"}
index = {"files": [], "at": 0.0, "busy": False}  # files: (name lowered, path, size, modified, is_folder)

def scan_home():
    found, folders = [], [os.path.expanduser("~")]
    while folders:
        folder = folders.pop()
        try:
            with os.scandir(folder) as items:
                for item in items:
                    name = item.name
                    if name.startswith(".") or name in INDEX_SKIP:
                        continue
                    try:
                        if item.is_dir(follow_symlinks=False):
                            folders.append(item.path)
                            found.append((name.lower(), item.path, 0, item.stat().st_mtime, True))
                        elif not name.startswith("~$"):
                            info = item.stat()  # (free on Windows: it came with the folder listing)
                            found.append((name.lower(), item.path, info.st_size, info.st_mtime, False))
                    except OSError:
                        continue
        except OSError:
            continue
    index.update(files=found, at=time.time(), busy=False)

def fresh_index(wait=False, older_than=120):
    # The file list; rescanned in the background when it's older than older_than seconds. wait=True waits for
    # the new scan (a file that just arrived must show up), else the old list answers at once.
    wait = wait or index.get("stale") or not index["files"]
    if not index["busy"] and time.time() - index["at"] > older_than:
        index["busy"], index["stale"] = True, False
        worker = threading.Thread(target=scan_home, daemon=True)
        worker.start()
        index["worker"] = worker
    if wait and index["busy"] and index.get("worker"):
        index["worker"].join(15)
    return index["files"]

def recent_files(limit=40):
    home = os.path.expanduser("~")
    roots = tuple(os.path.join(home, f).lower() + os.sep for f in LAPTOP_FOLDERS)
    home_depth = home.count(os.sep)
    # (files up to 2 folders deep, like Downloads\From M.I.N.D\x.jpg: not code files deep inside projects)
    picks = [f for f in fresh_index(older_than=30) if not f[4] and f[1].lower().startswith(roots)
             and f[1].count(os.sep) - home_depth <= 3 and not f[0].endswith((".tmp", ".crdownload", ".ini", ".lnk"))]
    picks.sort(key=lambda f: -f[3])
    return [(f[3], f[2], f[1], "") for f in picks[:limit]]

HOME = os.path.expanduser("~")
HIDDEN_AT_HOME = {"AppData", "Application Data", "Local Settings", "NTUSER.DAT", "ntuser.ini", "Cookies", "Recent",
                  "SendTo", "Start Menu", "Templates", "NetHood", "PrintHood", "My Documents"}  # (Windows' own clutter)

def rel_of(path):
    return os.path.relpath(path, HOME).replace(os.sep, "/")

def home_path(rel):
    # A path the phone asked for, only if it's inside your home folder (never Windows or other users' files)
    full = os.path.realpath(os.path.join(HOME, (rel or "").replace("/", os.sep)))
    if full != os.path.realpath(HOME) and not full.lower().startswith(os.path.realpath(HOME).lower() + os.sep):
        raise HTTPException(403, "Only files in your own folders.")
    return full

def entry(path, name):
    try:
        info = os.stat(path)
    except OSError:
        return None
    folder = os.path.isdir(path)
    return {"name": name, "rel": rel_of(path), "folder": folder, "size": 0 if folder else info.st_size,
            "at": time.strftime("%d %b %Y, %I:%M %p", time.localtime(info.st_mtime)), "when": info.st_mtime}

def key_from(header, query):
    # Downloads and video playing come from links and <video>, which can't send headers: the key comes in the link
    return header or query

@app.get("/phone/api/files")
def laptop_files(x_mind_key: str = Header("")):
    # The newest files in your usual folders
    check(x_mind_key)
    return {"files": [dict(entry(path, os.path.basename(path)), where=os.path.relpath(os.path.dirname(path), HOME).replace(os.sep, " › "))
                      for when, size, path, folder in recent_files() if entry(path, os.path.basename(path))]}

@app.get("/phone/api/browse")
def browse(rel: str = "", x_mind_key: str = Header("")):
    # One folder's contents: folders first, then files (newest first)
    check(x_mind_key)
    folder = home_path(rel)
    if not os.path.isdir(folder):
        raise HTTPException(404, "That folder isn't there.")
    at_home = os.path.realpath(folder) == os.path.realpath(HOME)
    items = []
    try:
        names = os.listdir(folder)
    except OSError:
        raise HTTPException(403, "Windows doesn't allow opening that folder.")
    for name in names:
        if name.startswith((".", "~$", "desktop.ini")) or (at_home and name in HIDDEN_AT_HOME):
            continue
        item = entry(os.path.join(folder, name), name)
        if item:
            items.append(item)
    items.sort(key=lambda i: (not i["folder"], -i["when"] if not i["folder"] else 0, i["name"].lower()))
    return {"rel": "" if at_home else rel_of(folder), "name": "Your folders" if at_home else os.path.basename(folder), "items": items[:400]}


@app.get("/phone/api/search")
def search(q: str = "", x_mind_key: str = Header("")):
    # Any file or folder in your home folder whose name has these words (any order), newest first (instant: the index)
    check(x_mind_key)
    words = [w for w in q.lower().split() if w]
    if not words:
        raise HTTPException(400, "Type part of a name.")
    hits = [f for f in fresh_index() if all(w in f[0] for w in words)]
    if not hits:  # (maybe it's brand new: look again with a list made just now, ~4 s)
        hits = [f for f in fresh_index(wait=True, older_than=5) if all(w in f[0] for w in words)]
    hits.sort(key=lambda f: -f[3])
    items = []
    for name, path, size, when, folder in hits[:80]:
        item = entry(path, os.path.basename(path))
        if item:
            where = os.path.relpath(os.path.dirname(path), HOME)
            item["where"] = "Home" if where == "." else where.replace(os.sep, " › ")
            items.append(item)
    return {"items": items, "partial": False}

@app.get("/phone/api/file")
def laptop_file(rel: str, k: str = "", download: int = 0, x_mind_key: str = Header("")):
    # Any size: streamed, and videos can jump around (the phone asks for parts of the file)
    check(key_from(x_mind_key, k))
    path = home_path(rel)
    if not os.path.isfile(path):
        raise HTTPException(404, "That file isn't there any more.")
    if download:
        print("(Phone: took", os.path.basename(path), "from the laptop)")
    return FileResponse(path, filename=os.path.basename(path), content_disposition_type="attachment" if download else "inline")

@app.get("/phone/api/inbox/{item_id}")
def inbox_file(item_id: str, x_mind_key: str = Header("")):
    check(x_mind_key)
    item = next((i for i in inbox_list() if i["id"] == item_id), None)
    path = os.path.join(INBOX, item_id)
    if not item or not os.path.exists(path):
        raise HTTPException(404, "That's no longer in the inbox.")
    kind = "image/jpeg" if item["kind"] == "image" else "application/octet-stream"
    return FileResponse(path, media_type=kind, filename=item.get("name") or None)

def screenshot():
    from PIL import ImageGrab
    shot = ImageGrab.grab(all_screens=False)
    shot.thumbnail((1920, 1920))
    out = io.BytesIO()
    shot.convert("RGB").save(out, "JPEG", quality=80)
    return out.getvalue()

def send_to_phone(text="", screenshot_too=False):
    # Tool: "Mind, send this to my phone: ..." / "send a screenshot to my phone"
    if not connected():
        return "Their phone has no notifications on yet: tell them to open the M.I.N.D phone app and tap 'Turn on notifications'."
    said = []
    if text:
        to_inbox("text", text)
        notify(text, always=True)  # ("send this to my phone": asked for)
        said.append("Sent to their phone.")
    if screenshot_too or not text:
        to_inbox("image", "Your screen", "screen.jpg", screenshot())
        notify("Your screen is in the M.I.N.D app.", "Screenshot", always=True)
        said.append("Screenshot sent to their phone.")
    return " ".join(said)

def send_file_to_phone(which):
    # Tool: "send me the PDF I downloaded today" (a number or name from find_files)
    import pc
    if not connected():
        return "Their phone has no notifications on yet: tell them to open the M.I.N.D phone app and tap 'Turn on notifications'."
    path, problem = pc.pick_file(which)
    if problem:
        return problem
    if os.path.getsize(path) > FILE_LIMIT:
        return f"{os.path.basename(path)} is too big to send (over 100 MB)."
    with open(path, "rb") as f:
        to_inbox("file", os.path.basename(path), os.path.basename(path), f.read())
    notify(os.path.basename(path) + " is in the M.I.N.D app.", "File from your laptop", always=True)
    return f"Sent {os.path.basename(path)} to their phone (it's in the M.I.N.D app's inbox)."

# ---------- A photo from the phone: "what's this?" ----------
@app.post("/phone/api/photo")
async def photo(request: Request, x_mind_key: str = Header(""), x_question: str = Header("")):
    import urllib.parse
    check(x_mind_key)
    picture = await request.body()
    if not picture or len(picture) > 15_000_000:
        raise HTTPException(400, "No photo.")
    question = urllib.parse.unquote(x_question).strip()[:500]
    def look_and_answer():
        import live_brain
        seen = live_brain.read_picture(picture, "a photo they sent from their phone", question or "What is this?")
        return answer(text=f"(They sent a photo{': ' + question if question else ''}. What it shows: {seen}) "
                           + (question or "What's this?"))
    import asyncio
    return await asyncio.to_thread(look_and_answer)

# ---------- The Laptop tab: live status, one-tap buttons, clipboard both ways, files to the laptop ----------
@app.get("/phone/api/laptop")
def laptop(x_mind_key: str = Header("")):
    import pc
    import settings
    import audio
    check(x_mind_key)
    battery = psutil.sensors_battery()
    memory = psutil.virtual_memory()
    try:
        playing = audio.music_playing()
    except Exception:
        playing = False
    return {"battery": round(battery.percent) if battery else None, "charging": bool(battery and battery.power_plugged),
            "cpu": round(psutil.cpu_percent(None)),  # (since the last ask: no waiting)
            "ram_used": round((memory.total - memory.available) / 1024 ** 3, 1),
            "ram_total": round(memory.total / 1024 ** 3, 1), "front": pc.in_front(), "music": playing,
            "mind": state.status, "online": not state.muted, "locked": laptop_locked(),
            "screen_off": screen_is_off(), "stay_awake": str(settings.get("stay_awake")), "kept_awake": should_stay_awake(),
            "top": top_apps(), "guard": __import__("guard").status()}

class GuardSwitch(BaseModel):
    on: bool

@app.post("/phone/api/guard")
def guard_switch(switch: GuardSwitch, x_mind_key: str = Header("")):
    # The phone's Guard switch (behind the fingerprint pass): the only way to turn the guard off besides the PIN
    check(x_mind_key)
    import guard
    return {"said": guard.arm("phone") if switch.on else guard.disarm("phone"), "guard": guard.status()}

memory_users = {"at": 0.0, "list": [], "busy": False}

def top_apps():
    # The 3 apps using the most memory ("Chrome 2.1 GB"), grouped by app. Counting takes ~1.3 s (355 processes),
    # so it runs in the background (at most every 20 s, only while the Laptop tab asks) and this answers at once
    if time.time() - memory_users["at"] > 20 and not memory_users["busy"]:
        memory_users["busy"] = True
        threading.Thread(target=count_memory_users, daemon=True).start()
    return memory_users["list"]

def count_memory_users():
    import sysmap
    try:
        groups = {}
        for p in psutil.process_iter(["name", "memory_info", "cmdline"]):
            info = p.info.get("memory_info")
            if info:
                name = sysmap.friendly(p)[0]  # (Chrome, VS Code, M.I.N.D brain...)
                groups[name] = groups.get(name, 0) + info.rss
        memory_users["list"] = [{"name": n, "gb": round(b / 1024 ** 3, 1)} for n, b in sorted(groups.items(), key=lambda g: -g[1])[:3]]
    except Exception:
        pass
    finally:
        memory_users["at"], memory_users["busy"] = time.time(), False

# One-tap buttons: the same actions M.I.N.D does by voice, done at once (no brain, no waiting)
screen = {"off_at": 0.0}

def screen_off():
    # Turns only the display off (power saving); the laptop keeps working. "Screen on", a key or the mouse wakes it
    screen["off_at"] = time.time()
    if everywhere.LINUX:
        import laptop_linux
        laptop_linux.screen_off()
    else:
        ctypes.windll.user32.PostMessageW(0xFFFF, 0x0112, 0xF170, 2)  # broadcast: monitor power off
    return "Screen off. The laptop keeps working."

def screen_on():
    # A tiny mouse nudge (there and back) is what Windows needs to light the display again
    ctypes.windll.user32.mouse_event(0x0001, 1, 0, 0, 0)
    ctypes.windll.user32.mouse_event(0x0001, -1, 0, 0, 0)
    ctypes.windll.kernel32.SetThreadExecutionState(0x00000002)  # ES_DISPLAY_REQUIRED (once)
    screen["off_at"] = 0.0
    return "Screen on."

def screen_is_off():
    import alerts
    # Off since the button, and nobody has touched the laptop since (a key or the mouse turns it on)
    return bool(screen["off_at"]) and alerts.idle_seconds() >= time.time() - screen["off_at"] - 1

QUICK = {"play_pause": ("media_control", {"action": "play_pause"}), "next": ("media_control", {"action": "next"}),
         "previous": ("media_control", {"action": "previous"}), "volume_up": ("change_volume", {"action": "up"}),
         "volume_down": ("change_volume", {"action": "down"}), "mute": ("change_volume", {"action": "mute"}),
         "lock": ("lock_pc", {})}

class Quick(BaseModel):
    action: str

@app.post("/phone/api/do")
def do(quick: Quick, x_mind_key: str = Header("")):
    import tools
    check(x_mind_key)
    if quick.action == "screen_off":
        return {"said": screen_off()}
    if quick.action == "screen_on":
        return {"said": screen_on()}
    if quick.action not in QUICK:
        raise HTTPException(400, "Unknown button.")
    name, args = QUICK[quick.action]
    result, worked = tools.run_tool(name, args)
    print(f"(Phone button: {quick.action})")
    return {"said": result}

class Clip(BaseModel):
    text: str

@app.get("/phone/api/clipboard")
def get_clipboard(x_mind_key: str = Header("")):
    import pc
    check(x_mind_key)
    return {"text": pc.clipboard_text()[:20000]}

@app.post("/phone/api/clipboard")
def put_clipboard(clip: Clip, x_mind_key: str = Header("")):
    import pc
    check(x_mind_key)
    if not pc.set_clipboard(clip.text[:20000]):
        raise HTTPException(500, "The laptop's clipboard was busy. Try again.")
    print("(Phone: put text on the laptop's clipboard)")
    return {"ok": True}

FROM_PHONE = os.path.join(os.path.expanduser("~"), "Downloads", "From M.I.N.D")

@app.post("/phone/api/upload")
async def upload(request: Request, x_mind_key: str = Header(""), x_name: str = Header("")):
    # A file or photo from the phone, saved in Downloads\From M.I.N.D (never overwrites: "name (2).jpg").
    # Any size: it's written to disk piece by piece while it arrives (a movie used to be read into memory
    # first and refused at 100 MB only AFTER the whole upload). It's "name.part" until it's complete.
    import urllib.parse
    check(x_mind_key)
    name = os.path.basename(urllib.parse.unquote(x_name)).strip(". ") or "from phone"
    name = "".join(c for c in name if c not in '<>:"/|?*\\')[:120] or "from phone"  # (letters Windows won't allow)
    os.makedirs(FROM_PHONE, exist_ok=True)
    stem, ext = os.path.splitext(name)
    path, n = os.path.join(FROM_PHONE, name), 2
    while os.path.exists(path):
        path, n = os.path.join(FROM_PHONE, f"{stem} ({n}){ext}"), n + 1
    part, size = path + ".part", 0
    try:
        with open(part, "wb") as f:
            async for piece in request.stream():
                f.write(piece)
                size += len(piece)
    except Exception:
        try:
            os.remove(part)  # (cancelled or the connection dropped: no half file left behind)
        except OSError:
            pass
        raise HTTPException(400, "The upload stopped before the end.")
    if not size:
        os.remove(part)
        raise HTTPException(400, "No file.")
    os.replace(part, path)
    print("(Phone: sent", os.path.basename(path), f"to the laptop, {size / 1e6:.1f} MB)")
    index["at"], index["stale"] = 0, True  # (in Recent/search right away: the next ask waits for a rescan)
    return {"saved": os.path.basename(path)}

# ---------- Resumable sending (phone -> laptop): pieces, and it carries on after the signal drops ----------
# The phone sends the file in pieces; the laptop keeps what arrived in Downloads\From M.I.N.D\.unfinished\
# (hidden). Signal gone at 2.8 of 3 GB? It asks "how much do you have?" and sends only the rest. Picking the same
# file again later continues too. Cancel = the unfinished piece is deleted. Unfinished ones older than 2 days
# are cleaned away (no junk). Documents/text come gzip-squeezed from the phone and are unpacked here.
UNFINISHED = os.path.join(FROM_PHONE, ".unfinished")
KEEP_UNFINISHED = 2 * 24 * 3600

def unfinished_file(job):
    # job = "name|size|date changed" from the phone: one hidden file per job
    return os.path.join(UNFINISHED, hashlib.sha256(job.encode("utf-8", "ignore")).hexdigest()[:32] + ".part")

def clean_unfinished():
    try:
        for entry in os.scandir(UNFINISHED):
            if time.time() - entry.stat().st_mtime > KEEP_UNFINISHED:
                os.remove(entry.path)
    except OSError:
        pass

def free_name(name):
    import urllib.parse
    name = os.path.basename(urllib.parse.unquote(name)).strip(". ") or "from phone"
    name = "".join(c for c in name if c not in '<>:"/|?*\\')[:120] or "from phone"  # (letters Windows won't allow)
    stem, ext = os.path.splitext(name)
    path, n = os.path.join(FROM_PHONE, name), 2
    while os.path.exists(path):
        path, n = os.path.join(FROM_PHONE, f"{stem} ({n}){ext}"), n + 1
    return path

@app.get("/phone/api/upload_at")
def upload_at(job: str, x_mind_key: str = Header("")):
    # How much of this file the laptop already has (0 = start)
    check(x_mind_key)
    cancelled_jobs.pop(job, None)  # (sending it again after a Cancel: a fresh start)
    part = unfinished_file(job)
    return {"have": os.path.getsize(part) if os.path.exists(part) else 0}

@app.post("/phone/api/upload_piece")
async def upload_piece(request: Request, x_mind_key: str = Header(""), x_job: str = Header(""), x_name: str = Header(""),
                       x_size: int = Header(0), x_offset: int = Header(0), x_gzip: str = Header("")):
    import urllib.parse
    check(x_mind_key)
    x_job = urllib.parse.unquote(x_job)  # (sent encoded in the header: the same name upload_at/cancel see)
    if not x_job or x_size <= 0:
        raise HTTPException(400, "No file.")
    os.makedirs(UNFINISHED, exist_ok=True)
    try:
        ctypes.windll.kernel32.SetFileAttributesW(UNFINISHED, 0x2)  # (hidden: it's not a real file yet)
    except Exception:
        pass
    part = unfinished_file(x_job)
    have = os.path.getsize(part) if os.path.exists(part) else 0
    if x_offset != have:  # (the phone thought something else: tell it where to carry on)
        return Response(json.dumps({"have": have}), status_code=409, media_type="application/json")
    try:
        # The file is opened only for each small write, never held open: so Cancel can always delete it,
        # even while a piece is still on its way (Windows won't delete an open file)
        async for piece in request.stream():
            if x_job in cancelled_jobs:
                break
            with open(part, "ab") as f:
                f.write(piece[:max(0, x_size - have)])
            have += len(piece)
    except Exception:
        pass  # (dropped mid-piece: what arrived is kept, in order; the phone asks how much and carries on)
    if x_job in cancelled_jobs:  # (cancelled: make sure nothing is left)
        try:
            os.remove(part)
        except OSError:
            pass
        raise HTTPException(400, "Cancelled.")
    have = os.path.getsize(part)
    if have < x_size:
        return {"have": have}
    return {"have": have, "saved": finish_upload(part, x_name, x_gzip)}

def finish_upload(part, name, gz):
    # Complete: unpack (if squeezed) or just move it into place; returns the name it got
    path = free_name(name)
    if gz:
        import gzip
        import shutil
        with gzip.open(part, "rb") as packed, open(path, "wb") as out:
            shutil.copyfileobj(packed, out, 1 << 20)
        os.remove(part)
    else:
        os.replace(part, path)
    print("(Phone: sent", os.path.basename(path), f"to the laptop, {os.path.getsize(path) / 1e6:.1f} MB)")
    index["at"], index["stale"] = 0, True  # (in Recent/search right away)
    return os.path.basename(path)

async def upload_channel(ws):
    # The same resumable sending over the direct link (direct.py): no Paris, and on the same Wi-Fi no internet.
    # It writes into the same unfinished file as the normal road, so a send can switch roads and carry on.
    # Messages: {"key"} once; then per piece {"piece": {job, name, size, offset, gz}}, the bytes, {"end": true}.
    import urllib.parse
    try:
        if not may_use((json.loads(await ws.receive_text()) or {}).get("key", "")):
            return await ws.send_text(json.dumps({"error": "Locked"}))
        await ws.send_text(json.dumps({"ok": True}))
        piece, part, have, skip = None, "", 0, False
        while True:
            message = await ws.receive()
            if isinstance(message, bytes):
                if piece and not skip and piece["job"] not in cancelled_jobs:
                    with open(part, "ab") as f:  # (opened per write: Cancel can always delete it)
                        f.write(message[:max(0, piece["size"] - have)])
                    have += len(message)
                continue
            said = json.loads(message)
            if "piece" in said:
                piece = said["piece"]
                piece["job"] = urllib.parse.unquote(piece["job"])
                os.makedirs(UNFINISHED, exist_ok=True)
                part = unfinished_file(piece["job"])
                have = os.path.getsize(part) if os.path.exists(part) else 0
                skip = int(piece["offset"]) != have  # (the phone thought something else: it's told after this piece)
            elif said.get("end") and piece:
                if piece["job"] in cancelled_jobs:
                    try:
                        os.remove(part)
                    except OSError:
                        pass
                    await ws.send_text(json.dumps({"error": "Cancelled."}))
                    continue
                have = os.path.getsize(part) if os.path.exists(part) else 0
                answer = {"have": have}
                if have >= int(piece["size"]):
                    answer["saved"] = await asyncio.get_running_loop().run_in_executor(
                        None, finish_upload, part, piece["name"], piece.get("gz"))
                await ws.send_text(json.dumps(answer))
                piece = None
    except Exception:
        pass  # (the link dropped: what arrived is kept; the phone carries on, by either road)

class Job(BaseModel):
    job: str

cancelled_jobs = {}  # job -> when: a piece still arriving deletes its file when it ends

@app.post("/phone/api/upload_cancel")
def upload_cancel(job: Job, x_mind_key: str = Header("")):
    check(x_mind_key)
    cancelled_jobs[job.job] = time.time()  # (a piece still arriving stops and deletes what it wrote)
    try:
        os.remove(unfinished_file(job.job))
    except OSError:
        pass
    return {"ok": True}

# ---------- Smaller copy of a laptop video for the phone (shrink.py) ----------
VIDEO_KINDS = (".mp4", ".mkv", ".avi", ".mov", ".webm", ".m4v", ".wmv", ".flv", ".ts")

def video_path(rel):
    path = home_path(rel)
    if not os.path.isfile(path) or not path.lower().endswith(VIDEO_KINDS):
        raise HTTPException(400, "Only videos can get a smaller copy.")
    return path

def shrink_answer(path, job):
    out = job.get("out") or ""
    return {"percent": job.get("percent", 0), "done": job.get("done", False), "error": job.get("error", ""),
            "rel": os.path.relpath(out, HOME).replace(os.sep, "/") if out else "", "size": os.path.getsize(out) if out else 0}

@app.get("/phone/api/shrink_guess")
def shrink_guess(rel: str, x_mind_key: str = Header("")):
    import shrink
    check(x_mind_key)
    path = video_path(rel)
    return shrink.guess_sizes(path)

class Shrink(BaseModel):
    rel: str
    height: int = 720

@app.post("/phone/api/shrink")
def shrink_start(ask: Shrink, x_mind_key: str = Header("")):
    import shrink
    check(x_mind_key)
    path = video_path(ask.rel)
    print(f"(Phone: making a {ask.height}p copy of {os.path.basename(path)})")
    return shrink_answer(path, shrink.start(path, ask.height))

@app.get("/phone/api/shrink_status")
def shrink_status(rel: str, x_mind_key: str = Header("")):
    import shrink
    check(x_mind_key)
    path = home_path(rel)
    job = shrink.jobs.get(path)
    return shrink_answer(path, job) if job else {"done": True, "error": "Not being made (M.I.N.D was restarted?). Ask again."}

@app.post("/phone/api/shrink_stop")
def shrink_stop(ask: Shrink, x_mind_key: str = Header("")):
    import shrink
    check(x_mind_key)
    shrink.stop(home_path(ask.rel))
    return {"ok": True}

class Link(BaseModel):
    url: str

@app.post("/phone/api/open_link")
def open_link(link: Link, x_mind_key: str = Header("")):
    # A link shared from the phone opens in the laptop's Chrome (only web links)
    import tools
    check(x_mind_key)
    url = link.url.strip()
    if not url.lower().startswith(("http://", "https://")):
        raise HTTPException(400, "Only web links can be opened.")
    tools.open_page(url)
    print("(Phone: opened a shared link on the laptop)")
    return {"ok": True}

class Opened(BaseModel):
    name: str

@app.post("/phone/api/open_upload")
def open_upload(item: Opened, x_mind_key: str = Header("")):
    check(x_mind_key)
    path = os.path.join(FROM_PHONE, os.path.basename(item.name))
    if not os.path.isfile(path):
        raise HTTPException(404, "That file isn't there any more.")
    os.startfile(path)
    return {"ok": True}

# ---------- Staying awake, so the phone can always reach the laptop ----------
# Asleep, the laptop's Wi-Fi is off (S3 sleep): nothing can reach it, and it can't be woken from a phone over
# Wi-Fi. So while the setting says so, M.I.N.D asks Windows not to sleep. The SCREEN still turns off as usual
# (that's most of the power); a tap in the phone app wakes it. Closing the lid still does what Windows says.
ES_CONTINUOUS, ES_SYSTEM_REQUIRED = 0x80000000, 0x00000001
awake = {"held": False}

def should_stay_awake():
    import settings
    import psutil
    wanted = str(settings.get("stay_awake"))
    if wanted == "always":
        return True
    if wanted == "charging":
        battery = psutil.sensors_battery()
        return battery is None or battery.power_plugged  # (no battery = a desktop: always plugged in)
    return False

def keep_awake():
    # One long-lived thread holds the "stay awake" request (Windows ties it to the thread that asked)
    while True:
        try:
            want = should_stay_awake()
        except Exception:
            want = False
        if want != awake["held"]:
            ctypes.windll.kernel32.SetThreadExecutionState(ES_CONTINUOUS | (ES_SYSTEM_REQUIRED if want else 0))
            awake["held"] = want
            print("(Laptop stays awake for the phone)" if want else "(Laptop may sleep again)")
        time.sleep(30)

def start():
    import icons
    threading.Thread(target=keep_awake, daemon=True).start()
    icons.ensure()  # (the app icon in every size)
    import server
    psutil.cpu_percent(None)  # (the first CPU reading is always 0: take it now)
    threading.Thread(target=fresh_index, daemon=True).start()  # (the file index, ready for the first search)
    clean_unfinished()  # (sends that never finished, older than 2 days)
    open_door()
    port_free()  # (the phone door had this port while M.I.N.D was off: it lets go within ~2 s)
    server.run_in_background(app, PORT)  # (selector loop: keeps accepting after a dropped connection)

def port_free(seconds=20):
    import socket
    end = time.time() + seconds
    while time.time() < end:
        with socket.socket() as probe:
            try:
                probe.bind(("127.0.0.1", PORT))
                return True
            except OSError:
                time.sleep(0.5)
    return False

def open_door():
    # The phone door (phone_door.py) keeps running after M.I.N.D is turned off, so the phone app can turn it
    # back on. Started through a short-lived helper, so stopping M.I.N.D's process tree doesn't stop the door.
    import subprocess
    pythonw = everywhere.PYTHONW
    launcher = ("import subprocess, sys; subprocess.Popen([sys.executable, 'phone_door.py'], "
                f"creationflags={everywhere.ALONE}, start_new_session={not everywhere.WINDOWS})")
    try:
        subprocess.Popen([pythonw, "-c", launcher], cwd=BASE_DIR, creationflags=subprocess.CREATE_NO_WINDOW)
    except OSError as e:
        print("Couldn't start the phone door:", e)
