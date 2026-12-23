# Scholar Digest 🎧

**Your Google Scholar alerts, turned into a weekly podcast.**

Every Monday it collects the past week's Google Scholar alert emails and removes duplicates and papers you've
already heard about. It loads the papers into a NotebookLM notebook and has NotebookLM's Audio Overview hosts talk
you through them. The MP3 and a linked list of the papers land in Google Drive, and you can chat with that
week's papers in NotebookLM.

It runs free on GitHub Actions, so your computer doesn't need to be on.

> ### ⚠️ Read this first
> - **This is not an official Google tool.** Personal NotebookLM has no public API. Scholar Digest uses the
>   community library [`notebooklm-py`](https://github.com/teng-lin/notebooklm-py), which Google doesn't support.
>   Automating NotebookLM this way may go against Google's Terms of Service, and it can stop working whenever
>   Google changes NotebookLM. Use it at your own risk.
> - **Use a separate Google account for it.** Running without a browser takes a long-lived login token that gives
>   full access to the account it belongs to. Setup has you create a fresh Gmail account just for this, so your
>   real account is never exposed. Please don't skip that step.
> - **Nothing is shared between users.** Your copy runs in your own GitHub account with your own sign-ins. Whoever
>   gave you this link can't see your email, papers or audio.

---

## Quick start (about 30 minutes, once)

### You'll need
- A **GitHub account** (free), to run the weekly job
- A **Google account** for the Google Cloud step (free, no billing needed)
- A computer for the one-time setup: Mac, Windows or Linux, with **Python 3.11+**
- Recommended: **[Claude Code](https://claude.com/claude-code)**, which can do most of the setup for you

### 1. Make your own private copy
At the top of this page, click **Use this template → Create a new repository**. Name it `scholar-digest`, choose
**Private**, and click *Create repository*.

### 2. Download your copy
On *your* new repo's page: **Code → Download ZIP** and unzip it. If you use git:
`git clone https://github.com/YOUR-USERNAME/scholar-digest`.

### 3. Set it up

**With Claude Code (easiest):** open the folder in Claude Code and say:

> Set this up following CLAUDE.md.

It installs everything, asks a few questions (your research interests, the podcast style), and tells
you when to click through things in your browser. You'll do the browser parts yourself: creating the new Gmail,
the Google Cloud step and the sign-ins. Claude Code never needs your passwords.

**By hand:** follow **[CLOUD.md](CLOUD.md)** step by step.

### 4. Done
Each week, a new episode lands in the **Scholar Digests** folder in the digest account's Google Drive. Sign in to that
account to listen, or to chat with the week's papers in NotebookLM.
If a run ever fails, GitHub emails you, and CLOUD.md explains the usual fixes.

---

## Customising
Everything is in `config.toml`. Each `[[group]]` block makes **one podcast**. For a single podcast, keep one block. For
more, copy the whole block and paste it underneath:

```toml
[[group]]
name = "Protein ML"
alerts = ["protein folding", "AlphaFold"]
day = "monday"
research_interests = "I build ML models for protein structure. Emphasise methods papers."
length = "long"
format = "deep_dive"

[[group]]
name = "Everything else"
alerts = ["all"]
day = "wednesday"
research_interests = ""
length = "short"
format = "brief"
```

| Setting | What it does |
|---|---|
| `name` | What the podcast is called |
| `alerts` | `["all"]`, or words from the names of the alerts it should cover |
| `day` | The day it's made: `"tuesday"`, or `["monday", "thursday"]` for twice a week |
| `research_interests` | A sentence or two about what you care about, so the hosts emphasise it |
| `length` | `short`, `default` or `long`. You can't set exact minutes; it also depends on how many papers came in |
| `format` | `deep_dive` (a two-host conversation), `brief`, `critique` or `debate` |
| `instructions` | Optional: replaces the hosts' whole brief, e.g. "Skip review papers. Spend most of the time on the top three." |
| `language` | Optional: `"en"` by default |

To change these later, edit `config.toml` and commit the change. The next run uses the new settings.

### How papers are split between podcasts
- **Matching:** an alert's name is the subject line of its email, e.g. *"protein folding" - new results*. A word or
  phrase from it is enough, and upper or lower case doesn't matter. Run
  `python scholar_digest.py --dry-run --days 14` to list your alerts and see which podcast each one goes to.
- **Everything else:** a group with `alerts = ["all"]` gets whatever the other groups don't list. If none has it,
  leftover papers go to an extra podcast called *Other*, so nothing is lost.
- **No repeats:** a paper is only ever in one podcast. If it fits several, it goes to the one that matched more of its
  alerts, or on a tie to the one listed first.
- **Quiet weeks:** if you have several podcasts, one with fewer than 3 new papers waits and adds them to its next
  episode, for up to 21 days.
- **Use different days:** free NotebookLM only makes a few podcasts a day.
- **Failures:** if one podcast fails, the others are still delivered, and it tries the same papers again next time.
- **Making one now:** on GitHub, *Actions → Weekly Scholar Digest → Run workflow*, and type a podcast's name (or `all`)
  in the *group* box. On your own computer: `python scholar_digest.py --group "Protein ML"`.

### More settings
You don't need these. To change one, add it to the **top** of `config.toml`, above the first `[[group]]`, under its
section heading. For example:

```toml
[digest]
max_papers = 30
```

| Section | Setting | Default | What it does |
|---|---|---|---|
| `[digest]` | `max_papers` | `45` | Most papers in one episode. Free NotebookLM allows 50 sources, so 45 is the limit |
| `[digest]` | `min_papers_per_episode` | `3` | With several podcasts, wait if there are fewer papers than this |
| `[digest]` | `max_wait_days` | `21` | The longest a podcast waits for more papers |
| `[digest]` | `other_group` | `"Other"` | Name of the leftovers podcast; `""` leaves those papers out |
| `[digest]` | `day` | `"monday"` | The day for *Other*, and for any group without a `day` |
| `[digest]` | `skip_seen` | `true` | Skip papers that were in an earlier episode |
| `[digest]` | `first_run_days` | `7` | How far back the very first run looks |
| `[digest]` | `min_words_for_web_source` | `250` | Shorter web pages (paywalls) are replaced by the alert's abstract |
| `[digest]` | `output_dir` | `"~/Scholar Digests"` | Where files are saved when you run it on your own computer |
| `[notebooklm]` | `keep_notebooks` | `4` | Notebooks kept per podcast, for chatting. Older ones are deleted; `0` keeps all |
| `[notebooklm]` | `audio_timeout_minutes` | `30` | How long to wait for the audio |
| `[drive]` | `upload` | `true` | Save episodes to Google Drive |
| `[drive]` | `folder_name` | `"Scholar Digests"` | Name of the Drive folder |
| `[google]` | `gmail_query` | `"from:scholaralerts-noreply@google.com"` | Which emails count as alerts |

### Schedule
The workflow runs every day at 11:17 UTC and makes only the episodes due that day; on other days it stops within a
minute or two. To change the **day** of an episode, edit its `day` in `config.toml`. To change
the **time**, edit the `cron:` line in `.github/workflows/weekly.yml` (times are UTC, and the weekday is the UTC one).

## How it works
1. Reads your Scholar alert emails (read-only Gmail access) since the last run.
2. Pulls out each paper's title, authors, link and snippet, and merges duplicates across alerts.
3. Creates a NotebookLM notebook. Each paper's web page becomes a source. When the page is paywalled or empty, it
   uses the abstract from the alert instead. An index of the whole week is always added.
4. Generates an Audio Overview, then saves the MP3 and paper list to the digest account's Drive.
5. Remembers which papers it covered, so you never hear the same one twice.

## Running it on your own computer instead
You can skip GitHub and run it on a schedule on your own machine. It then runs only while the computer is on.
See **[LOCAL.md](LOCAL.md)**.

## Troubleshooting
See the *Day to day* section of [CLOUD.md](CLOUD.md). The usual causes are an expired sign-in (redo one command and
re-upload the secrets) or a NotebookLM change that needs a newer `notebooklm-py`.

## Credits and license
Built on [`notebooklm-py`](https://github.com/teng-lin/notebooklm-py) (MIT). Scholar Digest is released under the
[MIT License](LICENSE). It isn't affiliated with or endorsed by Google.
