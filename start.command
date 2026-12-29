#!/bin/bash
# Double-click on a Mac. Sets up a private Python environment the first time, then opens the app.
cd "$(dirname "$0")" || exit 1
if ! command -v python3 >/dev/null; then echo "Install Python 3 from python.org, then run this again."; read -r; exit 1; fi
if ! cmp -s requirements.txt .venv/ready; then
  echo "Setting up (about a minute, first run only)..."
  python3 -m venv .venv && .venv/bin/python -m pip install -q --upgrade pip && .venv/bin/python -m pip install -q -r requirements.txt && cp requirements.txt .venv/ready || { echo "Setup failed. See the message above."; read -r; exit 1; }
fi
exec .venv/bin/python server.py
