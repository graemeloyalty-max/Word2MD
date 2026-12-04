# Global Equity Terminal on a Chromebook (desktop app)

Runs the terminal on your Chromebook in its own app window with a launcher icon. Your keys and data stay on the Chromebook.

## One-time setup (about 10 minutes)

1. **Turn on Linux.** Settings → About ChromeOS → Developers → *Linux development environment* → **Turn on**
   (on older ChromeOS: Settings → Advanced → Developers). Accept the defaults; give it at least 10 GB of disk.
2. **Open the Terminal app** (it appears after step 1; search "Terminal" in the launcher) and paste these lines one at a time
   (Ctrl+Shift+V pastes in the Linux terminal):
   ```bash
   git clone https://github.com/graemeloyalty-max/Word2MD.git
   cd Word2MD/terminal/desktop/chromebook
   bash install.sh
   ```
   - If `git` isn't found, run `sudo apt-get install -y git` first.
   - The script installs Python packages and a small Chromium browser (for the app window). It asks nothing; it takes a few minutes.
   - To skip Chromium (the terminal then opens in a normal Chrome tab): `bash install.sh --no-chromium`.
3. **Open it:** press the Everything (launcher) button, open the **Linux apps** folder and click **Global Equity Terminal**.
   To pin it to the shelf: right-click (two-finger tap on the touchpad, or Alt+click) → **Pin to shelf**.
   The same folder has **Update Global Equity Terminal** and **Stop Global Equity Terminal**.
4. **Add your keys** once, in the app: Settings → API keys (Gemini, Groq, Alpaca, EVDS) and Settings → SEC EDGAR contact.
   They're saved in `Word2MD/terminal/.env` and `terminal/data/` on the Chromebook, never uploaded.

## Every day
- **Open:** click the icon. The first start of the day takes a few seconds; after that it opens instantly.
- **Close the window:** the terminal keeps running in the background, ready to reopen instantly.
- **Stop it completely:** click **Stop Global Equity Terminal** in the Linux apps folder (or shut down Linux from the shelf).

## Updating to the latest version
**Click "Update Global Equity Terminal"** (Linux apps folder). It downloads the latest version from GitHub (`main`), installs any new
Python packages and restarts the app if it was open. A notification says what happened. Your keys and data are never touched.
- If you set up the app before these icons existed, run `bash ~/Word2MD/terminal/desktop/chromebook/install.sh` once more
  to add them (it only adds what's missing). ChromeOS doesn't show right-click actions for Linux apps, hence separate icons.
- It refuses to update (and tells you) if app files were edited on the Chromebook, so nothing is overwritten.
- Doing it by hand instead: in the Terminal app, `cd ~/Word2MD && git pull`, then click the icon.

## If something goes wrong
- **Nothing opens:** run `bash ~/Word2MD/terminal/desktop/chromebook/start-terminal.sh` in the Terminal app to see the message.
- **Log file:** `~/.local/share/global-equity-terminal/server.log`.
- **"Python 3.11 or newer needed":** your Linux container is old: Settings → Developers → Linux → *Upgrade* (or remove and
  re-create the Linux environment, then repeat setup).
- **Start over:** `rm -rf ~/.local/share/global-equity-terminal` then `bash install.sh` again (your keys and data in
  `Word2MD/terminal` are untouched).

## Notes
- The terminal listens only on your Chromebook (127.0.0.1): nobody on your Wi-Fi can reach it.
- Before letting anyone else use the app, turn on the login (Access page): the app holds your API keys.
