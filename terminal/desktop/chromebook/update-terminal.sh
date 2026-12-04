#!/usr/bin/env bash
# Update the Global Equity Terminal to the latest version on GitHub (main), then restart it if it was running.
# Your keys (terminal/.env) and data (terminal/data/) aren't tracked by git, so they're never touched.
set -uo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(cd "$HERE/../../.." && pwd)"                      # .../Word2MD
STATE="${XDG_DATA_HOME:-$HOME/.local/share}/global-equity-terminal"
PORT="${GTERM_PORT:-8501}"
mkdir -p "$STATE"
LOG="$STATE/update.log"

notify() {
  command -v notify-send >/dev/null && notify-send "Global Equity Terminal" "$1" 2>/dev/null || true
  echo "$(date '+%F %T') $1" | tee -a "$LOG"
}

cd "$REPO" || { notify "Update failed: can't find the app folder ($REPO)."; exit 1; }

# Stop if code files were edited on this machine: a pull could clash with them.
if [[ -n "$(git status --porcelain --untracked-files=no)" ]]; then
  notify "Not updated: some app files were changed on this Chromebook. Open the Terminal app and run 'cd ~/Word2MD && git status' (or ask for help)."
  git status --short >> "$LOG"
  exit 1
fi

before=$(git rev-parse HEAD)
if ! git pull --ff-only >> "$LOG" 2>&1; then
  notify "Update failed (no internet, or the history changed). Details: $LOG"
  exit 1
fi
after=$(git rev-parse HEAD)

if [[ "$before" == "$after" ]]; then
  notify "Already up to date."
  exit 0
fi

changes=$(git log --oneline "$before..$after" | wc -l | tr -d ' ')
running=0
curl -fs "http://localhost:$PORT/_stcore/health" >/dev/null 2>&1 && running=1
if [[ $running == 1 ]]; then
  "$HERE/stop-terminal.sh" >/dev/null 2>&1
  sleep 2
  notify "Updated ($changes change(s)). Restarting…"
  "$HERE/start-terminal.sh"            # installs any new packages, then reopens the window
else
  notify "Updated ($changes change(s)). Click the icon to open the new version."
fi
