# Running on your own computer (no GitHub)

Same digest, but it runs on your machine, so it only runs while the computer is on (or when it wakes, on a Mac).
You can use your main Google account here, because the login stays on your computer.

1. **Install** (Python 3.11+):
   ```bash
   python3 -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
   pip install -r requirements.txt && playwright install chromium
   cp config.example.toml config.toml                      # set output_dir, interests, audio style
   ```
2. **Google Cloud:** do step 3 of [CLOUD.md](CLOUD.md), using whichever account gets your alerts.
3. **Sign in:**
   ```bash
   python scholar_digest.py --setup
   notebooklm login && notebooklm auth check
   ```
4. **Test:** `python scholar_digest.py --dry-run --days 7`, then `python scholar_digest.py --days 7`.
5. **Schedule weekly:**
   - **macOS:** put the real folder path in `schedule/com.scholardigest.weekly.plist` (3 places), then
     `cp schedule/com.scholardigest.weekly.plist ~/Library/LaunchAgents/ && launchctl load ~/Library/LaunchAgents/com.scholardigest.weekly.plist`.
     It runs Mondays at 07:00, or when the Mac next wakes if it was asleep.
   - **Windows (PowerShell):**
     ```powershell
     schtasks /Create /SC WEEKLY /D MON /ST 07:00 /TN "Scholar Digest" `
       /TR "\"$HOME\scholar-digest\.venv\Scripts\python.exe\" \"$HOME\scholar-digest\scholar_digest.py\""
     ```
     Then in Task Scheduler → *Scholar Digest → Properties → Settings*, tick *Run task as soon as possible after a scheduled start is missed*.
   - **Linux:** `crontab -e` → `0 7 * * 1 cd ~/scholar-digest && .venv/bin/python scholar_digest.py`

   **Topic groups on different days** (see the README): the script only makes the episodes due today, so schedule
   it **daily** instead: on Linux use `* * *` in place of `* * 1`, on Windows `/SC DAILY` without `/D MON`, and on
   macOS remove the `Weekday` lines from the plist.

If a run fails, a `NEEDS_ATTENTION.txt` file appears in your output folder (and a notification on a Mac) saying what
to do. NotebookLM's browser login expires now and then; fix it with `notebooklm login`.
