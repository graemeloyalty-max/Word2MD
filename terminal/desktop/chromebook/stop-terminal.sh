#!/usr/bin/env bash
# Stop the Global Equity Terminal server (closing the window leaves it running in the background, ready to reopen instantly).
STATE="${XDG_DATA_HOME:-$HOME/.local/share}/global-equity-terminal"
PIDF="$STATE/server.pid"
if [[ -f "$PIDF" ]] && kill "$(cat "$PIDF")" 2>/dev/null; then
  rm -f "$PIDF"
  echo "Stopped."
else
  # fall back to any streamlit we started for Home.py on this machine
  pkill -f "streamlit run Home.py" && echo "Stopped." || echo "Not running."
fi
command -v notify-send >/dev/null && notify-send "Global Equity Terminal" "Stopped" 2>/dev/null || true
