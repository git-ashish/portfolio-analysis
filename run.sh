#!/usr/bin/env bash
# One-step local launcher: creates a virtualenv on first run, then starts the app.
set -euo pipefail
cd "$(dirname "$0")"
if [ ! -d .venv ]; then
  python3 -m venv .venv
  .venv/bin/pip install --upgrade pip -q
  .venv/bin/pip install -r requirements.txt -q
fi
exec .venv/bin/streamlit run app.py --server.headless false --browser.gatherUsageStats false "$@"
