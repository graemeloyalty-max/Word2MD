#!/usr/bin/env bash
# One-time setup of the Global Equity Terminal as a Chromebook app (Linux development environment / Crostini).
#   bash install.sh             # full setup, asks before installing system packages
#   bash install.sh --no-chromium   # skip the app-window browser (opens in a normal Chrome tab instead)
# Safe to run again (e.g. after updating): it only adds what's missing.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP_DIR="$(cd "$HERE/../.." && pwd)"                      # .../Word2MD/terminal
DATA_HOME="${XDG_DATA_HOME:-$HOME/.local/share}"
STATE="$DATA_HOME/global-equity-terminal"
VENV="$STATE/venv"
WITH_CHROMIUM=1
[[ "${1:-}" == "--no-chromium" ]] && WITH_CHROMIUM=0

say() { printf '\n\033[1;36m==> %s\033[0m\n' "$*"; }

say "Global Equity Terminal: Chromebook setup"
echo "App folder: $APP_DIR"
mkdir -p "$STATE"

# 1. System packages (Python venv support, git, curl; Chromium for the app window)
need=()
python3 -c "import venv, ensurepip" 2>/dev/null || need+=(python3-venv)
command -v git >/dev/null || need+=(git)
command -v curl >/dev/null || need+=(curl)
if [[ $WITH_CHROMIUM == 1 ]] && ! command -v chromium >/dev/null && ! command -v chromium-browser >/dev/null; then
  need+=(chromium)
fi
if (( ${#need[@]} )) && [[ "${SKIP_APT:-0}" != 1 ]]; then
  say "Installing system packages: ${need[*]} (needs your password-less sudo, standard on Chromebooks)"
  sudo apt-get update -y
  sudo apt-get install -y "${need[@]}"
fi

# 2. Python version check
PY=python3
ver=$($PY -c 'import sys; print("%d.%d" % sys.version_info[:2])')
if ! $PY -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)'; then
  echo "Python $ver found; the terminal needs 3.11 or newer. On an older Linux container, upgrade it:"
  echo "  Settings > Advanced > Developers > Linux > Upgrade, or recreate the Linux environment."
  exit 1
fi
echo "Python $ver OK"

# 3. Private Python environment with the terminal's packages
if [[ ! -x "$VENV/bin/python" ]]; then
  say "Creating the Python environment (once)"
  $PY -m venv "$VENV"
fi
say "Installing Python packages (first time: a few minutes)"
"$VENV/bin/pip" install --upgrade pip >/dev/null
"$VENV/bin/pip" install -r "$APP_DIR/requirements.txt"
sha256sum "$APP_DIR/requirements.txt" | cut -d' ' -f1 > "$STATE/requirements.sha256"

# 4. Launcher entries: they appear in the Chromebook launcher under "Linux apps"
say "Adding 'Global Equity Terminal' to the launcher"
ICON_DIR="$DATA_HOME/icons/hicolor/512x512/apps"
APPS_DIR="$DATA_HOME/applications"
mkdir -p "$ICON_DIR" "$APPS_DIR"
cp "$HERE/icon.png" "$ICON_DIR/global-equity-terminal.png"
chmod +x "$HERE/start-terminal.sh" "$HERE/stop-terminal.sh" "$HERE/update-terminal.sh"
cat > "$APPS_DIR/global-equity-terminal.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=Global Equity Terminal
Comment=Personal equity research terminal
Exec=$HERE/start-terminal.sh
Icon=$ICON_DIR/global-equity-terminal.png
Terminal=false
Categories=Office;Finance;
StartupWMClass=GlobalEquityTerminal
Actions=Update;Stop;

[Desktop Action Update]
Name=Update to the latest version
Exec=$HERE/update-terminal.sh

[Desktop Action Stop]
Name=Stop the terminal server
Exec=$HERE/stop-terminal.sh
EOF
# ChromeOS ignores right-click actions on Linux apps, so Update and Stop are also separate launcher icons
cp "$HERE/icon-update.png" "$ICON_DIR/global-equity-terminal-update.png"
cp "$HERE/icon-stop.png" "$ICON_DIR/global-equity-terminal-stop.png"
cat > "$APPS_DIR/global-equity-terminal-update.desktop" <<ENTRY
[Desktop Entry]
Type=Application
Name=Update Global Equity Terminal
Comment=Download the latest version and restart the terminal if it's open
Exec=$HERE/update-terminal.sh
Icon=$ICON_DIR/global-equity-terminal-update.png
Terminal=false
Categories=Office;Finance;
ENTRY
cat > "$APPS_DIR/global-equity-terminal-stop.desktop" <<ENTRY
[Desktop Entry]
Type=Application
Name=Stop Global Equity Terminal
Comment=Stop the terminal running in the background
Exec=$HERE/stop-terminal.sh
Icon=$ICON_DIR/global-equity-terminal-stop.png
Terminal=false
Categories=Office;Finance;
ENTRY
command -v update-desktop-database >/dev/null && update-desktop-database "$APPS_DIR" >/dev/null 2>&1 || true

say "Done"
echo "Open the Chromebook launcher (Everything button) and look for 'Global Equity Terminal' (in the 'Linux apps' folder)."
echo "Also there: 'Update Global Equity Terminal' and 'Stop Global Equity Terminal'."
echo "To pin to the shelf: right-click the icon (two-finger tap, or Alt+click) > Pin to shelf."
[[ $WITH_CHROMIUM == 0 ]] && echo "Without Chromium it opens in a normal Chrome tab; run 'bash install.sh' later to add the app window."
