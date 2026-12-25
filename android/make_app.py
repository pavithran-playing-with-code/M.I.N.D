# Builds the M.I.N.D phone app and puts it where the laptop hands it to the phone.
#   venv\Scripts\python.exe ..\android\make_app.py          (from backend, or anywhere)
# Every build gets the next version number, so the phone can tell a newer one is waiting.
import datetime
import glob
import io
import json
import os
import re
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
GIVE_OUT = os.path.join(HERE, "..", "backend", "app")
RECIPE = os.path.join(HERE, "app", "build.gradle.kts")

def gradle():
    # The Gradle that Android Studio already downloaded (no second copy, no internet needed)
    home = os.path.expanduser("~")
    found = glob.glob(os.path.join(home, ".gradle", "wrapper", "dists", "gradle-*-bin", "*", "gradle-*", "bin",
                                   "gradle.bat" if os.name == "nt" else "gradle"))
    if not found:
        sys.exit("No Gradle found. Open the android folder in Android Studio once, or install Gradle.")
    return sorted(found)[-1]

def next_version():
    text = io.open(RECIPE, encoding="utf-8").read()
    now = int(re.search(r"versionCode = (\d+)", text).group(1)) + 1
    text = re.sub(r"versionCode = \d+", f"versionCode = {now}", text)
    text = re.sub(r'versionName = "[^"]*"', f'versionName = "1.{now}"', text)
    io.open(RECIPE, "w", encoding="utf-8", newline="").write(text)
    return now, f"1.{now}"

def main():
    version, name = next_version()
    print(f"Building the M.I.N.D app, version {name}...")
    run = subprocess.run([gradle(), "--no-daemon", "assembleRelease"], cwd=HERE,
                         capture_output=True, text=True)
    if run.returncode:
        print(run.stdout[-3000:])
        print(run.stderr[-2000:])
        sys.exit("The build failed.")
    made = os.path.join(HERE, "app", "build", "outputs", "apk", "release", "app-release.apk")
    os.makedirs(GIVE_OUT, exist_ok=True)
    shutil.copy2(made, os.path.join(GIVE_OUT, "mind.apk"))
    with io.open(os.path.join(GIVE_OUT, "mind_app.json"), "w", encoding="utf-8") as f:
        json.dump({"version": version, "name": name,
                   "built": datetime.datetime.now().strftime("%Y-%m-%d %H:%M")}, f)
    size = os.path.getsize(made) / 1024 / 1024
    print(f"Ready: version {name}, {size:.1f} MB. Your phone will be offered it the next time the app starts.")

if __name__ == "__main__":
    main()
