#!/usr/bin/env bash
# Starts M.I.N.D on Linux, in the background (what it prints goes to backend/mind.log).
cd "$(dirname "$0")"
if [ -f mind.pid ] && kill -0 "$(cat mind.pid 2>/dev/null)" 2>/dev/null; then
    xdg-open http://localhost:8000 >/dev/null 2>&1   # already on: just show its screen
    exit 0
fi
nohup venv/bin/python main.py >> mind.log 2>&1 &
