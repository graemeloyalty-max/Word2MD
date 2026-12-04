#!/usr/bin/env bash
# Start the Global Equity Terminal (if it isn't running) and open it in its own app window.
# Used by the launcher icon; you can also run it from the Linux terminal.
set -uo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP_DIR="$(cd "$HERE/../.." && pwd)"
STATE="${XDG_DATA_HOME:-$HOME/.local/share}/global-equity-terminal"
VENV="$STATE/venv"
PORT="${GTERM_PORT:-8501}"
URL="http://localhost:$PORT"
LOG="$STATE/server.log"

notify() {  # a desktop notification if available, otherwise the log
  command -v notify-send >/dev/null && notify-send "Global Equity Terminal" "$1" 2>/dev/null || true
  echo "$(date '+%F %T') $1" >> "$LOG"
}

if [[ ! -x "$VENV/bin/streamlit" ]]; then
  notify "Not set up yet: run 'bash install.sh' in $HERE"
  echo "Not set up yet. Run: bash \"$HERE/install.sh\""
  exit 1
fi

up() { curl -fs "$URL/_stcore/health" >/dev/null 2>&1; }

if ! up; then
  # packages changed since setup (after a git pull)? install the new ones first
  want=$(sha256sum "$APP_DIR/requirements.txt" | cut -d' ' -f1)
  if [[ "$want" != "$(cat "$STATE/requirements.sha256" 2>/dev/null)" ]]; then
    notify "Updating Python packages after an update…"
    "$VENV/bin/pip" install -q -r "$APP_DIR/requirements.txt" >> "$LOG" 2>&1 && echo "$want" > "$STATE/requirements.sha256"
  fi
  notify "Starting…"
  cd "$APP_DIR"
  # localhost only: nobody else on your network can reach it
  nohup "$VENV/bin/streamlit" run Home.py --server.headless true --server.address 127.0.0.1 --server.port "$PORT" \
        --browser.gatherUsageStats false >> "$LOG" 2>&1 &
  echo $! > "$STATE/server.pid"
  for _ in $(seq 1 90); do up && break; sleep 1; done
  if ! up; then
    notify "Didn't start within 90 s: see $LOG"
    exit 1
  fi
fi

[[ "${GTERM_NO_BROWSER:-0}" == 1 ]] && { echo "Running at $URL"; exit 0; }

# Open in an app window (own window and shelf icon, no tabs or address bar) with Linux Chromium if installed;
# otherwise a normal Chrome tab via the Chromebook's link handler.
BROWSER=""
for b in chromium chromium-browser; do command -v "$b" >/dev/null && BROWSER="$b" && break; done
if [[ -n "$BROWSER" ]]; then
  nohup "$BROWSER" --app="$URL" --class=GlobalEquityTerminal --user-data-dir="$STATE/browser-profile" \
        --no-first-run --no-default-browser-check >/dev/null 2>&1 &
else
  xdg-open "$URL" >/dev/null 2>&1 || garcon-url-handler "$URL" >/dev/null 2>&1 || echo "Open $URL in Chrome"
fi
