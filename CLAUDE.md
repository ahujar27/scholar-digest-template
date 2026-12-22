# Instructions for Claude Code: set up Scholar Digest

Scholar Digest turns a user's Google Scholar alert emails into a weekly NotebookLM Audio Overview. It runs on
GitHub Actions under a dedicated Google account. **CLOUD.md is the step-by-step guide. Follow it with the user.**
Many users are researchers, not programmers: explain each step in plain words, run the commands yourself, and
tell them exactly what to click when a step happens in their browser.

## First, check which repo this is
Run `gh repo view --json nameWithOwner,isTemplate,visibility` (and `gh auth status` first).
- If this is the **shared template**, or a **public** repo, don't set it up here. Help the user make their own
  private copy: `gh repo create scholar-digest --private --template <OWNER/REPO of the template> --clone`, then work
  in that new folder.
- If this folder isn't a git repo (they downloaded a ZIP), find out where it came from. Either clone their private
  copy, or create one with `gh repo create scholar-digest --private --source . --push`.
- Only continue once `visibility` is PRIVATE and the repo belongs to the user.

## Ground rules
- Never ask for, display, `cat` or echo a password, `token.json`, `credentials.json`, or anything under
  `~/.notebooklm`. Secrets only travel through `cloud/push_secrets.sh`, which pipes them into `gh secret set`.
- Every sign-in that ends up on GitHub belongs to the **digest** account, never the user's main account. The main
  account only appears as `[share] email` in config.toml.
- Don't change any of the user's other repos.
- Before running `git push`, check with `git status --ignored` that no credential files are staged.

## Steps (matching CLOUD.md)
0. Python ≥ 3.11 → `.venv`, `pip install -r requirements.txt`, `playwright install chromium`, `gh auth login` if needed.
1. The user creates the digest Gmail account.
2. The user sets up forwarding, or re-creates their alerts, and forwards a few recent alerts by hand.
3. Google Cloud OAuth client, signed in as the digest account. Wait until `credentials.json` is in the folder, and
   make sure they clicked **Publish app**. If Publish is greyed out, the Branding page is missing the home page or
   privacy policy URL (CLOUD.md step 3.4 lists what to enter; no logo).
4. Create `config.toml` from `config.example.toml`. Ask for: the main Gmail address (`[share] email`), research
   interests, and audio format/length (defaults: deep_dive, long). Leave `output_dir` alone (the workflow passes
   `--output-dir out`). Then run `rm -f token.json && python scholar_digest.py --setup`, telling them to choose the
   DIGEST account and to click "Advanced → Go to …" on the unverified-app screen. Then
   `notebooklm login --master-token --account <digest email>`, `notebooklm auth check`, and
   `python scholar_digest.py --dry-run --days 14`. If no papers show up, check `gmail_query` and that forwarded
   alerts arrived. The dry run lists the alert names: ask whether any interests should be separate episodes, and
   if so add `[[group]]` sections at the END of `config.toml` (see README "Separate episodes"), most important
   first (a paper goes to only one group, ties go to the first). Ask which weekday each group's episode should be
   made, and spread them over different days (free NotebookLM audio limits). Dry-run again to check each alert
   lands in the right group.
5. Commit `config.toml`, push, then `bash cloud/push_secrets.sh`.
6. Ask before triggering a run (it uses one NotebookLM audio generation per episode): `gh workflow run weekly.yml -f days=14`
   (with groups, add `-f group=<one group name>` to test a single episode), then `gh run watch`. When it succeeds,
   show them where the Drive folder and notebook appear in their main account. The workflow runs daily at 11:17 UTC
   and makes only the episodes due that day; ask whether that time suits them, and if not, convert their preferred
   time to UTC and edit `cron:` (remember the weekday in config.toml is the UTC weekday).

If the `notebooklm-py` API has changed (AttributeError or TypeError), inspect the installed signatures with
`inspect` and update `make_audio` to match.
