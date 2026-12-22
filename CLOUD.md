# Setup guide (cloud, GitHub Actions)

Your computer is only needed **once**, for these steps. After that, GitHub runs the digest every Monday.
If you're using Claude Code, it walks you through all of this (see CLAUDE.md).

```
your main Gmail ──(forwarding filter)──► digest Gmail account
                                              │
GitHub Actions (weekly, your private repo) ───┤ reads alerts
                                              ▼
                  NotebookLM (digest account) ──► MP3 + paper list ──► Drive folder shared with your main account
                                                               └──► notebook shared with your main account
```

**Why a separate account?** Running without a browser takes a long-lived NotebookLM login token, which the library
describes as full access to the account it belongs to. So everything stored on GitHub belongs to a throwaway account
that holds nothing but your alerts and digests. Your main account's logins never leave your computer.

---

## 0. Get the code
Make your own **private** copy: on the shared repo's page, click **Use this template → Create a new repository → Private**.
Then clone it, or download the ZIP of *your* copy, and open a terminal in that folder.

Install Python 3.11+ and the [GitHub CLI](https://cli.github.com), then:
```bash
python3 -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt
playwright install chromium
gh auth login
```

## 1. Create the digest account
Make a new free Gmail account, e.g. `yourname.digest@gmail.com`, and open <https://notebooklm.google.com> with it once.

## 2. Get your Scholar alerts into it
Pick one:
- **Forward them (keeps your existing alerts).** In your **main** Gmail: ⚙️ → *See all settings* → *Forwarding and
  POP/IMAP* → *Add a forwarding address* → the digest address. Confirm with the code that arrives in the digest
  account. Then create a filter: search `from:scholaralerts-noreply@google.com` → *Create filter* →
  *Forward it to* the digest address.
- **Or** re-create your alerts at <https://scholar.google.com/scholar_alerts> while signed in as the digest account.

Forwarding only applies to new emails. Forward a few recent alerts by hand so your first test run has something to work with.

## 3. Let the tool read Gmail and write to Drive (Google Cloud, ~10 min)
Do this **signed in as the digest account**. It's free and needs no billing.
1. Open <https://console.cloud.google.com/> → project picker → **New project** (name it `scholar-digest`).
2. **APIs & Services → Library**: enable **Gmail API**, then **Google Drive API**.
3. **Google Auth Platform** → *Get started*: give the app a name (e.g. "Scholar Digest"), pick the digest email,
   choose *Audience: External*, and finish.
4. **Branding**: Google won't let you publish until this page has an app name, a support email, a **home page** and
   a **privacy policy** link. They just need to be public pages (your own repo is private, so use the shared
   template's page):
   - *User support email* and *Developer contact information*: the digest address
   - *Application home page*: <https://github.com/ahujar27/scholar-digest-template>
   - *Application privacy policy link*: <https://github.com/ahujar27/scholar-digest-template#readme>
   - *Authorized domains* → *Add domain*: `github.com`
   - Leave *App logo* empty: uploading one makes Google require a full app review.

   Click **Save** at the bottom.
5. **Clients → Create client → Desktop app → Create → Download JSON.** Rename the file to `credentials.json` and put it
   in the project folder. `.gitignore` keeps it out of git.
6. **Audience → Publish app → Confirm** (reload the page first if the button is greyed out). The status should say
   *In production*. If Google mentions verification, ignore it and don't submit anything: it only means you'll
   click past a "Google hasn't verified this app" screen in step 4. Without publishing, Google expires the sign-in
   every 7 days.

The tool only asks for **read-only** Gmail access and access to **Drive files it creates itself**.

## 4. Sign the digest account in
```bash
cp config.example.toml config.toml          # then edit: set [share] email = your MAIN Gmail address
python scholar_digest.py --setup            # browser opens. Choose the DIGEST account.
                                            # On "Google hasn't verified this app": Advanced → Go to Scholar Digest
notebooklm login --master-token --account yourname.digest@gmail.com
notebooklm auth check
python scholar_digest.py --dry-run --days 14   # should list papers from the forwarded alerts
```
While you're in `config.toml`, add a sentence to `research_interests` and pick a `format` and `length`.

## 5. Upload the sign-ins to your repo as encrypted secrets
```bash
git add config.toml && git commit -m "My config" && git push
bash cloud/push_secrets.sh                  # Windows: run in Git Bash
```

## 6. Test it
```bash
gh workflow run weekly.yml -f days=14 && sleep 5 && gh run watch
```
Or on GitHub: **Actions → Weekly Scholar Digest → Run workflow**, with `14` in "days". A run takes about 10–20 minutes. Then check:
- **Google Drive → Shared with me → Scholar Digests** in your *main* account (drag it into My Drive to keep it handy),
- the notebook is shared with your main account in NotebookLM,
- the run page on GitHub shows the paper list, and the MP3 is attached to the run for 30 days.

You're done. It runs every Monday at 11:17 UTC. To change that, edit `cron:` in `.github/workflows/weekly.yml`.
You can now delete the local `token.json` and the `~/.notebooklm` folder; GitHub keeps the encrypted copies.

---

## Day to day
- **When something breaks,** GitHub emails you that the run failed. Open the run log to see why:
  - *NotebookLM auth error:* `notebooklm login --master-token --account …`, then `bash cloud/push_secrets.sh`
  - *Gmail/Drive auth error:* `rm token.json && python scholar_digest.py --setup` (as the digest account), then `bash cloud/push_secrets.sh`
  - *Library broke after a NotebookLM update:* check the original template for an update, or bump `notebooklm-py`
    in `requirements-cloud.txt`, then push and re-run
  - *Google security prompt on the digest account:* sign in to it in a browser, clear the prompt, and redo the NotebookLM sign-in
- **Get fixes from the shared version:** compare your copy with the template repo and copy over changed files.
  `scholar_digest.py`, `requirements-cloud.txt` and `.github/workflows/weekly.yml` are the ones that matter.
- **Pause it:** Actions → *Weekly Scholar Digest* → ⋯ → *Disable workflow*.
- **Remove it completely:** delete your repo and the digest Google account.

## Costs and limits
- Free. It uses about 80 of the 2,000 free GitHub Actions minutes a month for private repos.
- Free NotebookLM allows 50 sources per notebook (the tool uses at most 45 papers plus an index) and a few audio
  generations a day.
- Each run commits `state.json`, the list of papers already covered, back to your repo. That also keeps GitHub
  from pausing the schedule for inactivity.
