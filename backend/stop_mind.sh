#!/usr/bin/env bash
# Turns M.I.N.D off on Linux (the same proper "off" as its power button).
cd "$(dirname "$0")"
curl -s -m 5 -X POST http://127.0.0.1:8000/api/power_off >/dev/null 2>&1
sleep 3
# (still there? end it by its saved process number)
if [ -f mind.pid ] && kill -0 "$(cat mind.pid 2>/dev/null)" 2>/dev/null; then
    kill "$(cat mind.pid)" 2>/dev/null
fi
rm -f mind.pid
echo "Mind is off."
