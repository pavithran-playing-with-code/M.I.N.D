#!/usr/bin/env bash
# M.I.N.D installer for Linux. In a terminal, inside the M.I.N.D folder:   bash install.sh
# It installs what's missing (sound parts, a Chrome-type browser), makes M.I.N.D's own Python 3.10 with the
# exact tested packages, adds M.I.N.D to your apps menu, and starts it. Safe to run again.
#   --test : only the packages (no menu entry, no start). Used to test this installer.
set -u
cd "$(dirname "$0")"
ROOT="$(pwd)"
BACKEND="$ROOT/backend"
TEST=0
[ "${1:-}" = "--test" ] && TEST=1
LOG="$ROOT/install_log.txt"
: > "$LOG"

say()  { printf '\n\033[36m== %s\033[0m\n' "$1"; echo "== $1" >> "$LOG"; }
warn() { printf '\033[33m   (%s)\033[0m\n' "$1"; echo "   ($1)" >> "$LOG"; }
fail() { printf '\n\033[31mSTOPPED: %s\033[0m\nThe details are in install_log.txt\n' "$1"; echo "STOPPED: $1" >> "$LOG"; exit 1; }
have() { command -v "$1" >/dev/null 2>&1; }

[ "$(uname -s)" = "Linux" ] || fail "This installer is for Linux. On Windows, double-click install.bat."
[ -f "$BACKEND/main.py" ] || fail "Run this from inside the M.I.N.D folder (backend/main.py isn't here)."

SUDO=""
if [ "$(id -u)" != "0" ]; then
    have sudo && SUDO="sudo" || warn "No sudo here: system parts can't be installed, only M.I.N.D's own"
fi

# ---------- 1. System parts: sound, a compiler for the microphone library, a browser ----------
say "1/5  System parts (your password may be asked once)"
BROWSER=""
for b in google-chrome google-chrome-stable chromium chromium-browser brave-browser microsoft-edge; do
    have "$b" && BROWSER="$b" && break
done
if have apt-get; then
    PACKS="gcc libc6-dev portaudio19-dev pulseaudio-utils xdg-utils curl ca-certificates libglib2.0-bin"
    $SUDO apt-get update -y >> "$LOG" 2>&1
    $SUDO env DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends $PACKS >> "$LOG" 2>&1 \
        || warn "Some system parts didn't install (see install_log.txt)"
    # The browser: Google Chrome itself. (Ubuntu's own Chromium is a boxed "snap" that can block the
    # microphone and M.I.N.D's folders, so M.I.N.D's voice page may not work in it.)
    if ! have google-chrome && ! have google-chrome-stable && [ "$TEST" = "0" ]; then
        if [ "$(dpkg --print-architecture 2>/dev/null)" = "amd64" ]; then
            echo "   Getting Google Chrome..."
            curl -Ls -o /tmp/mind-chrome.deb https://dl.google.com/linux/direct/google-chrome-stable_current_amd64.deb >> "$LOG" 2>&1 \
                && $SUDO env DEBIAN_FRONTEND=noninteractive apt-get install -y /tmp/mind-chrome.deb >> "$LOG" 2>&1 \
                || warn "Google Chrome didn't install: install Chrome yourself for M.I.N.D's voice"
            rm -f /tmp/mind-chrome.deb
        elif [ -z "$BROWSER" ]; then
            $SUDO env DEBIAN_FRONTEND=noninteractive apt-get install -y chromium >> "$LOG" 2>&1 \
                || $SUDO env DEBIAN_FRONTEND=noninteractive apt-get install -y chromium-browser >> "$LOG" 2>&1 \
                || warn "No browser installed: install Chrome or Chromium for M.I.N.D's voice"
        fi
    fi
elif have dnf; then
    PACKS="gcc portaudio-devel pulseaudio-utils xdg-utils curl"
    [ -z "$BROWSER" ] && PACKS="$PACKS chromium"
    $SUDO dnf install -y $PACKS >> "$LOG" 2>&1 || warn "Some system parts didn't install (see install_log.txt)"
elif have pacman; then
    PACKS="gcc portaudio libpulse xdg-utils curl"
    [ -z "$BROWSER" ] && PACKS="$PACKS chromium"
    $SUDO pacman -S --needed --noconfirm $PACKS >> "$LOG" 2>&1 || warn "Some system parts didn't install (see install_log.txt)"
elif have zypper; then
    PACKS="gcc portaudio-devel pulseaudio-utils xdg-utils curl"
    [ -z "$BROWSER" ] && PACKS="$PACKS chromium"
    $SUDO zypper --non-interactive install $PACKS >> "$LOG" 2>&1 || warn "Some system parts didn't install (see install_log.txt)"
else
    warn "Unknown Linux family: please install gcc, portaudio (dev), pactl, curl and Chrome or Chromium yourself"
fi
have curl || fail "curl is missing. Install curl, then run this again."

# The small desktop tools M.I.N.D uses to work with your windows, keys, clipboard and to read the screen.
# One at a time, so a tool this Linux doesn't have under that name can't stop the others.
if have apt-get; then
    for p in wmctrl xdotool xclip x11-utils xprintidle tesseract-ocr libnotify-bin; do
        $SUDO env DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends "$p" >> "$LOG" 2>&1 || warn "$p didn't install"
    done
elif have dnf; then
    for p in wmctrl xdotool xclip xprop xprintidle tesseract; do $SUDO dnf install -y "$p" >> "$LOG" 2>&1 || warn "$p didn't install"; done
elif have pacman; then
    for p in wmctrl xdotool xclip xorg-xprop xprintidle tesseract tesseract-data-eng; do $SUDO pacman -S --needed --noconfirm "$p" >> "$LOG" 2>&1 || warn "$p didn't install"; done
elif have zypper; then
    for p in wmctrl xdotool xclip xprop xprintidle tesseract-ocr; do $SUDO zypper --non-interactive install "$p" >> "$LOG" 2>&1 || warn "$p didn't install"; done
fi

# ---------- 2. M.I.N.D's own Python 3.10 (never touches the system's Python) ----------
say "2/5  M.I.N.D's own Python"
VENV="$BACKEND/venv"
PY="$VENV/bin/python"
export PATH="$HOME/.local/bin:$HOME/.cargo/bin:$PATH"
if ! have uv; then
    # uv = a small free tool that brings the right Python by itself, whatever this Linux ships
    curl -LsSf https://astral.sh/uv/install.sh 2>> "$LOG" | sh >> "$LOG" 2>&1
    export PATH="$HOME/.local/bin:$HOME/.cargo/bin:$PATH"
fi
have uv || fail "Couldn't get the Python helper (uv). Check the internet and run this again."
if [ ! -x "$PY" ]; then
    uv venv --seed --python 3.10 "$VENV" >> "$LOG" 2>&1 || fail "Couldn't make M.I.N.D's Python folder."
fi

# ---------- 3. The exact tested packages ----------
say "3/5  Python parts (the long step: 5-15 minutes)"
ok=0
for try in 1 2 3; do
    if uv pip install --python "$PY" -r "$BACKEND/requirements-lock.txt" >> "$LOG" 2>&1; then ok=1; break; fi
    warn "A download dropped, trying again ($try of 3)"
    sleep 5
done
[ "$ok" = "1" ] || fail "The Python parts didn't install."
( cd "$BACKEND" && "$PY" prefetch.py >> "$LOG" 2>&1 ) || warn "The wake word model will download at the first start instead"

# ---------- 4. The HUD (the big screen). A release already has it built. ----------
say "4/5  The HUD"
if [ -f "$ROOT/dist/index.html" ]; then
    echo "   Already built."
elif have npm; then
    ( export ELECTRON_SKIP_BINARY_DOWNLOAD=1; npm ci --no-audit --no-fund >> "$LOG" 2>&1 && npm run build >> "$LOG" 2>&1 ) \
        || warn "The HUD didn't build: M.I.N.D still works, without its big screen"
else
    warn "No built HUD and no Node.js: install Node.js and run this again to get the big screen"
fi
[ -f "$BACKEND/.env" ] || cp "$BACKEND/.env.example" "$BACKEND/.env"

if [ "$TEST" = "1" ]; then say "Test install finished."; exit 0; fi

# ---------- 5. Apps menu entry, start with the computer, and go ----------
say "5/5  Adding M.I.N.D to your apps and starting it"
chmod +x "$BACKEND/start_mind.sh" "$BACKEND/stop_mind.sh" 2>/dev/null
mkdir -p "$HOME/.local/share/applications" "$HOME/.config/autostart"
ENTRY="[Desktop Entry]
Type=Application
Name=M.I.N.D
Comment=Your voice assistant
Exec=\"$BACKEND/start_mind.sh\"
Icon=$BACKEND/icons/app-512.png
Terminal=false
Categories=Utility;"
echo "$ENTRY" > "$HOME/.local/share/applications/mind.desktop"
echo "$ENTRY" > "$HOME/.config/autostart/mind.desktop"
"$BACKEND/start_mind.sh"
say "Done. M.I.N.D is starting: its setup page opens in your browser in a few seconds."
echo "   Turn it off:  $BACKEND/stop_mind.sh      Turn it on again: M.I.N.D in your apps menu"
if [ "${XDG_SESSION_TYPE:-}" = "wayland" ]; then
    printf '\n\033[33m   One thing: this desktop runs in "Wayland" mode, which does not let any app move, close or type into\n   other windows. M.I.N.D still talks, answers, plays music, sets reminders and opens apps.\n   For window control too: log out, click your name, click the gear at the bottom right,\n   pick "Ubuntu on Xorg", and log in again.\033[0m\n'
fi
