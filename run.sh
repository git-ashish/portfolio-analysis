#!/usr/bin/env bash
# One-step local launcher: creates a virtualenv on first run, then starts the app.
set -euo pipefail
cd "$(dirname "$0")"
if [ ! -d .venv ]; then
  python3 -m venv .venv
  .venv/bin/pip install --upgrade pip -q
  .venv/bin/pip install -r requirements.txt -q
fi
# Streamlit's AI-agent skill (symlinks into .venv, git-ignored); re-linked if .venv was recreated
if [ ! -e .claude/skills/developing-with-streamlit ]; then
  mkdir -p .claude  # anchors the install here (Streamlit picks the nearest dir with .claude)
  .venv/bin/streamlit skills --yes >/dev/null 2>&1 || true
fi
exec .venv/bin/streamlit run app.py --server.headless false --server.showEmailPrompt false \
  --browser.gatherUsageStats false "$@"
